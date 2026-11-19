// Skipping an example on the annotation page: the button below the model output, the confirmation, the reason
// dialog, the "Skipped" banner and "Undo skip". Switched on by `skip` in the campaign config.
//
// The page state is `annotation_set[i].skipped` (and `skipReason`), set only by the annotator pressing the button.
// Whether a saved record counts as skipped is decided on the server (annotation_record.py), not here.

const SKIP_WARNING = "Skip this example? What you filled in will be removed.";
const SKIP_DEFAULT_LABEL = "Skip this example";
const SKIP_DEFAULT_REASON_LABEL = "Reason for skipping (optional)";

const exampleSkip = {
    config: null,

    // from metadata.config.skip; does nothing when it is absent
    init(skipConfig) {
        if (!skipConfig) {
            return;
        }
        this.config = skipConfig;

        const button = $('<button>', { type: "button", class: "btn btn-sm btn-outline-secondary", id: "skip-btn" })
            .text(skipConfig.label || SKIP_DEFAULT_LABEL)
            .click(() => this.skip(current_example_idx));

        const banner = $('<div>', { id: "skip-banner", class: "alert alert-secondary py-2", style: "display: none;" });
        banner.append($('<b>').text("Skipped"));
        banner.append($('<div>', { id: "skip-banner-reason", class: "small" }));
        banner.append(
            $('<button>', { type: "button", class: "btn btn-sm btn-outline-secondary mt-2" })
                .text("Undo skip")
                .click(() => this.undo(current_example_idx))
        );
        $("#skip-area").addClass("mt-3 mb-3").append(button, banner);

        // annotating a skipped example removes the skip
        spanAnnotator.addEventListener('annotationAdded', (data) => {
            if (data.objectId === `p${current_example_idx}`) {
                this.undoIfSkipped(current_example_idx);
            }
        });
        $("#checkbox-annotation-box").on("input change", () => this.undoIfSkipped(current_example_idx));
    },

    isSkipped(exampleIdx) {
        return annotation_set[exampleIdx].skipped === true;
    },

    // called by goToAnnotation: the banner or the button for this example
    show(exampleIdx) {
        if (!this.config) {
            return;
        }
        const skipped = this.isSkipped(exampleIdx);
        $("#skip-btn").toggle(!skipped);
        $("#submit-annotation-box .btn-group").toggle(!skipped);
        $("#skip-banner").toggle(skipped);
        $("#skip-banner-reason").text(skipped ? (annotation_set[exampleIdx].skipReason || "") : "");
    },

    // the button: confirm if needed, ask for the reason if enabled, clear, mark, move on
    skip(exampleIdx) {
        const warn = this.hasInput(exampleIdx);
        if (this.config.reason) {
            this.askReason(warn, (reason) => this.apply(exampleIdx, reason));
        } else if (!warn || confirm(SKIP_WARNING)) {
            this.apply(exampleIdx, "");
        }
    },

    apply(exampleIdx, reason) {
        clearExampleLevelFields();
        spanAnnotator.clearAnnotations(`p${exampleIdx}`);

        annotation_set[exampleIdx].skipped = true;
        if (reason) {
            annotation_set[exampleIdx].skipReason = reason;
        } else {
            delete annotation_set[exampleIdx].skipReason;
        }
        markAnnotationAsComplete();
        // stays on this example when it is the last one or when every example is complete
        this.show(current_example_idx);
    },

    askReason(warn, onConfirm) {
        $("#skip-reason-modal").remove();
        const modal = $(`
            <div class="modal fade" id="skip-reason-modal" tabindex="-1" aria-hidden="true">
                <div class="modal-dialog">
                    <div class="modal-content">
                        <div class="modal-body">
                            <p class="skip-warning text-danger"></p>
                            <label for="skip-reason-input" class="form-label"></label>
                            <textarea class="form-control" id="skip-reason-input" rows="3"></textarea>
                        </div>
                        <div class="modal-footer">
                            <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">Cancel</button>
                            <button type="button" class="btn btn-primary skip-confirm"></button>
                        </div>
                    </div>
                </div>
            </div>`);
        modal.find(".skip-warning").text(SKIP_WARNING).toggle(warn);
        modal.find("label").text(this.config.reason_label || SKIP_DEFAULT_REASON_LABEL);
        modal.find(".skip-confirm").text(this.config.label || SKIP_DEFAULT_LABEL).click(() => {
            const reason = ($("#skip-reason-input").val() || "").trim();
            bootstrap.Modal.getInstance(modal[0]).hide();
            onConfirm(reason);
        });
        modal.on("shown.bs.modal", () => $("#skip-reason-input").trigger("focus"));
        modal.on("hidden.bs.modal", () => modal.remove());

        $("body").append(modal);
        new bootstrap.Modal(modal[0]).show();
    },

    // "Undo skip", also called when the annotator starts annotating a skipped example
    undo(exampleIdx) {
        delete annotation_set[exampleIdx].skipped;
        delete annotation_set[exampleIdx].skipReason;

        $(`#page-link-${exampleIdx}`).removeClass("bg-complete").addClass("bg-incomplete");
        // this example is incomplete again, so not every example is complete
        if (!perExampleSaveMode) {
            $("#submit-annotations-btn").hide();
        }
        this.show(exampleIdx);
    },

    undoIfSkipped(exampleIdx) {
        if (this.config && this.isSkipped(exampleIdx)) {
            this.undo(exampleIdx);
        }
    },

    // anything filled in on the page for this example (for the confirmation only)
    hasInput(exampleIdx) {
        const hasSpan = spanAnnotator.getAnnotations(`p${exampleIdx}`).some((a) => a.text);
        const hasFlag = $(".crowdsourcing-flag input[type='checkbox']:checked").length > 0;
        const hasOption = $(".crowdsourcing-option select").filter(function () { return $(this).val(); }).length > 0;
        // the same test as markAnnotationAsComplete: a slider is set when its shown value is not the default
        const hasSlider = $(".slider-crowdsourcing-value").filter(function () {
            return $(this).text() != $(this).attr('data-default-value');
        }).length > 0;
        const hasText = $(".crowdsourcing-text .textbox-crowdsourcing").filter(function () {
            return ($(this).val() || "").trim() !== "";
        }).length > 0;
        return hasSpan || hasFlag || hasOption || hasSlider || hasText;
    },
};

$(document).ready(function () {
    exampleSkip.init(window.metadata?.config?.skip);
});
