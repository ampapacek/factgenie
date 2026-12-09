const annotator_id = window.annotator_id;
const annotator_preferences = window.annotator_preferences || {};
const is_preview = window.is_preview === true;
const metadata = window.metadata;
// redo: the items are the annotator's saved annotations to look at again, saved one by one with Save or Keep
const redoMode = window.redo_mode === true && !is_preview;
// per-example saving: each example is saved when it is marked complete (never in the preview); redo always
const perExampleSaveMode = (metadata?.config?.save_mode === "per_example" || redoMode) && !is_preview;
// opened from "Review saved annotations": no instructions screen, and a fully saved batch opens on its first example
const reviewSaved = window.show_saved_items === true;
var perExampleFinalMessage = "";
// per-example: the content of each saved example as it was saved (`perExample.contentKey`), set when it is opened
var savedContentKeys = {};
const sizes = metadata?.config?.data_view_width
    ? [metadata.config.data_view_width, 100 - metadata.config.data_view_width]
    : [50, 50];

var current_example_idx = 0;
var annotation_set = window.annotation_set;

const total_examples = annotation_set.length;

var examples_cached = {};

// batch mode: work found in the browser backup of this batch (see annotation-backup.js)
var restoredBackup = null;
// the backup is written only once the examples are on the page, so an empty page never replaces it
var backupReady = false;
const backupEnabled = !perExampleSaveMode && !is_preview;

// a width remembered for this campaign wins over the campaign's start width
var splitInstance = PanelDivider.create('#centerpanel', '#rightpanel', {
    sizes: sizes,
    storageKey: "factgenie:panels:annotate:" + metadata.id,
});

function clearExampleLevelFields() {
    // uncheck all checkboxes
    $(".crowdsourcing-flag input[type='checkbox']").prop("checked", false);

    // reset all options to the first value
    $(".crowdsourcing-option select").val("");


    $(".crowdsourcing-slider input[type='range']").each(function () {
        $(this).val($(this).attr('min') || 0);
    });
    $(".slider-crowdsourcing-value").each(function () {
        $(this).text($(this).attr('data-default-value'));
    });
    $(".crowdsourcing-slider").removeClass("slider-unset");

    // clear the values in text inputs
    $(".crowdsourcing-text .textbox-crowdsourcing").val("");
}


function collectFlags() {
    const flags = [];
    $(".crowdsourcing-flag").each(function () {
        const label = $(this).find("label").text().trim();
        const value = $(this).find("input[type='checkbox']").prop("checked");
        flags.push({
            label: label,
            value: value
        });
    });
    return flags;
}

function collectOptions() {
    const options = [];

    $(".crowdsourcing-option").each(function (x) {
        // backwards compatibility with old sliders
        if ($(this).hasClass("option-slider")) {
            const type = "slider";
            const label = $(this).find("label").text();
            const index = $(this).find("input[type='range']").val();
            const value = $(this).find("datalist option")[index].value;
            const optionList = $(this).find("datalist option").map(function () {
                return $(this).val();
            }).get();
            options.push({ type: type, label: label, index: index, value: value, optionList: optionList });
        } else {
            const label = $(this).find("label").text().trim();
            const index = $(this).find("select").val();
            const value = $(this).find("select option:selected").text();

            const optionList = $(this).find("select option").map(function () {
                return $(this).text();
            }).get();
            options.push({ label: label, index: index, value: value, optionList: optionList });
        }
    });
    return options;
}

function collectSliders() {
    const sliders = [];

    $(".crowdsourcing-slider").each(function (x) {
        const myId = $(this).find("input[type='range']").attr('id');
        const sliderValueId = `${myId}-value`;

        if ($(`#${sliderValueId}`).text() == $(`#${sliderValueId}`).attr('data-default-value')) {
            return;
        }

        const label = $(this).find("label").text();
        const value = $(this).find("input[type='range']").val();
        const min = $(this).find("input[type='range']").attr('min');
        const max = $(this).find("input[type='range']").attr('max');
        const step = $(this).find("input[type='range']").attr('step');

        sliders.push({ label: label, value: value, min: min, max: max, step: step });
    });
    return sliders;
}

// Put the saved values back on the sliders with the same label (the first one wins); the others stay unset.
function restoreSliders(sliders) {
    const saved = {};
    for (const slider of Object.values(sliders)) {
        if (!(slider.label in saved)) {
            saved[slider.label] = slider.value;
        }
    }
    $(".crowdsourcing-slider").each(function () {
        const label = $(this).find("label").text();
        if (label in saved) {
            $(this).find("input[type='range']").val(saved[label]);
            $(this).find(".slider-crowdsourcing-value").text(saved[label]);
        }
    });
}

function collectTextFields() {
    const textFields = [];

    $(".crowdsourcing-text").each(function (x) {
        const label = $(this).find("label").text().trim();
        const value = $(this).find(".textbox-crowdsourcing").val();
        textFields.push({ label: label, value: value });
    });
    return textFields;
}


function fetchAnnotation(dataset, split, setup_id, example_idx, annotation_idx) {
    return new Promise((resolve, reject) => {
        $.get(`${url_prefix}/example`, {
            "dataset": dataset,
            "example_idx": example_idx,
            "split": split,
            "setup_id": setup_id,
            // lets a logged-out annotator open the examples assigned to them in a hidden dataset
            "campaign": metadata.id,
            "annotator_id": annotator_id
        }, function (data) {
            $('<div>', {
                id: `out-text-${annotation_idx}`,
                class: `annotate-box`,
                style: 'display: none;'
            }).appendTo('#outputarea');

            if (data.html === null) {
                $("#centerpanel").hide();
                // disable Split.js
                splitInstance.setSizes([0, 100]);
                // center the right panel
                $("#rightpanel").css("width", "50%");
                $("#rightpanel").css("margin", "auto");

            } else {
                $("#examplearea").html(data.html);
            }

            // we have always only a single generated output here
            data.generated_outputs = data.generated_outputs[0];
            examples_cached[annotation_idx] = data;
            resolve();
        }).fail(function () {
            reject();
        });
    });
}


function goToAnnotation(example_idx) {
    $(".page-link").removeClass("bg-active");
    $(`#page-link-${example_idx}`).addClass("bg-active");

    $(".annotate-box").hide();
    $(`#out-text-${example_idx}`).show();

    const data = examples_cached[example_idx];
    $("#examplearea").html(data.html);

    const flags = annotation_set[example_idx].flags;
    const options = annotation_set[example_idx].options;
    const sliders = annotation_set[example_idx].sliders;
    const textFields = annotation_set[example_idx].textFields;

    annotation_set[example_idx]["timeLastAccessed"] = Math.floor(Date.now() / 1000);

    clearExampleLevelFields();

    if (flags !== undefined) {
        $(".crowdsourcing-flag").each(function (i) {
            $(this).find("input[type='checkbox']").prop("checked", flags[i]?.value === true);
        });
    }

    if (options !== undefined) {
        for (const [i, option] of Object.entries(options)) {
            const div = $(`.crowdsourcing-option:eq(${i})`);
            // we can have either a select or a slider (we can tell by `type`)
            // we need to set the option defined by `index`
            div.find("select").val(option.index);

            // backwards compatibility with old sliders
            if (option.type == "slider") {
                div.find("input[type='range']").val(option.index);
            }
        }
    }

    if (sliders !== undefined) {
        restoreSliders(sliders);
    }

    if (textFields !== undefined) {
        for (const [i, textField] of Object.entries(textFields)) {
            $(`.crowdsourcing-text .textbox-crowdsourcing:eq(${i})`).val(textField.value);
        }
    }

    textListsUI.load(annotation_set[example_idx].textLists || []);

    OutputView.show(example_idx);
    exampleSkip.show(example_idx);
    showRedoItem(example_idx);

    // the baseline is read back from the page, so it has the same shape as what the page collects later
    // (a redo item opens with a saved annotation even before it is redone)
    const hasBaseline = annotation_set[example_idx].saved === true || annotation_set[example_idx].redo !== undefined;
    if (perExampleSaveMode && hasBaseline && savedContentKeys[example_idx] === undefined) {
        savedContentKeys[example_idx] = perExample.contentKey({ ...annotation_set[example_idx], ...collectedFields(example_idx) });
    }
}

function goToPage(page) {
    const example_idx = current_example_idx;

    current_example_idx = page;
    current_example_idx = mod(current_example_idx, total_examples);

    saveCurrentAnnotations(example_idx);
    goToAnnotation(current_example_idx);
}

function addPageLink(annotation_idx) {
    const li = $('<li>', { class: "page-item" });
    const a = $('<a>', { class: "page-link bg-incomplete", style: "min-height: 28px;", id: `page-link-${annotation_idx}` }).text(parseInt(annotation_idx) + 1);
    li.append(a);
    $("#nav-example-cnt").append(li);

    // switch to the corresponding example when clicking on the page number
    $(`#page-link-${annotation_idx}`).click(function () {
        goToPage(annotation_idx);
    });
}

function loadAnnotations() {
    $("#dataset-spinner").show();

    const promises = [];
    const annotation_span_categories = metadata.config.annotation_span_categories;

    // prefetch the examples for annotation
    for (const [annotation_idx, example] of Object.entries(annotation_set)) {
        const dataset = example.dataset;
        const split = example.split;
        const example_idx = example.example_idx;
        const setup_id = example.setup_id;

        const promise = fetchAnnotation(dataset, split, setup_id, example_idx, annotation_idx);
        promises.push(promise);
    }
    Promise.all(promises)
        .then(() => {
            // take from metadata if defined, else false
            const annotationOverlapAllowed = metadata.config.annotation_overlap_allowed || false;
            const annotateReason = metadata.config.annotate_reason || false;
            spanAnnotator.init(metadata.config.annotation_granularity, annotationOverlapAllowed, annotation_span_categories, annotateReason);
            OutputView.init(metadata.config, spanAnnotator);

            for (const [annotation_idx, data] of Object.entries(examples_cached)) {
                // the output is shown as stored (text, not HTML); span offsets refer to it
                const p = $('<p>', { id: `out-text-${annotation_idx}-par`, class: 'annotatable-paragraph' });
                $(`#out-text-${annotation_idx}`).append(p);
                // a redo item brings the output its spans were made on
                const generated = { ...(data.generated_outputs || {}) };
                if (typeof annotation_set[annotation_idx].output === "string") {
                    generated.output = annotation_set[annotation_idx].output;
                }
                OutputView.addDocument(annotation_idx, p, generated.output, generated);
                if (Array.isArray(annotation_set[annotation_idx].annotations)) {
                    spanAnnotator.addAnnotations(`p${annotation_idx}`, annotation_set[annotation_idx].annotations);
                }
                spanAnnotator.setCurrentAnnotationType(0);
                addPageLink(annotation_idx);
                if (annotation_set[annotation_idx].saved === true) {
                    markPageLinkSaved(annotation_idx);
                } else if (restoredBackup?.completed.includes(parseInt(annotation_idx))) {
                    $(`#page-link-${annotation_idx}`).removeClass("bg-incomplete").addClass("bg-complete");
                }
            }
            if (restoredBackup && $(".bg-incomplete").length == 0) {
                $("#submit-annotations-btn").show();
            }

            let first = perExampleSaveMode ? perExample.next(unsavedExamples(), -1) : 0;
            if (first === null) {
                if (!reviewSaved) {
                    // everything is saved already: the end screen, with the link to review it
                    $("#overlay-start").hide();
                    showPerExampleEnd();
                    return;
                }
                first = 0;
            }
            if (restoredBackup) {
                first = restoredBackup.current_idx;
            }
            current_example_idx = first;
            goToAnnotation(first);
            backupReady = true;
            if (restoredBackup) {
                showRestoredNote();
            }

            $("#hideOverlayBtn").attr("disabled", false);
            $("#hideOverlayBtn").html("View the annotation page");
        })
        .catch((e) => {
            // Handle errors if any request fails
            console.error("One or more requests failed.");
            // Log the error
            console.error(e);

        })
        .finally(() => {
            // This block will be executed regardless of success or failure
            $("#dataset-spinner").hide();
        });
}

// moving a slider that was reported as unset removes its highlight
$(document).on("input change", ".crowdsourcing-slider input[type='range']", function () {
    $(this).closest(".crowdsourcing-slider").removeClass("slider-unset");
});

// The labels of the page's selects and sliders (every example has the same form).
function requiredAnswerLabels() {
    const label = function () { return $(this).find("label").first().text().trim(); };
    return {
        selects: $(".crowdsourcing-option").not(".option-slider").map(label).get(),
        sliders: $(".crowdsourcing-slider").map(label).get(),
    };
}

// Whether every select and slider of the example on the page is filled in; if not, says which and marks the
// unset sliders. `action` ends the message ("before ...").
function checkRequiredAnswers(skipped, action) {
    // check whether all the selects have been filled (the default value is not selected)
    const allSelectsFilled = $(".crowdsourcing-option").find("select option:selected").filter(function () { return $(this).val() == ""; }).length == 0;

    if (!skipped && !allSelectsFilled) {
        alert(`Please select all the options before ${action}.`);
        return false;
    }

    // a slider whose value still shows its data-default-value has not been set
    const unsetSliders = $(".crowdsourcing-slider").filter(function () {
        const value = $(this).find(".slider-crowdsourcing-value");
        return value.text() == value.attr('data-default-value');
    });

    if (!skipped && unsetSliders.length > 0) {
        unsetSliders.addClass("slider-unset");
        unsetSliders[0].scrollIntoView({ behavior: "smooth", block: "center" });
        const names = unsetSliders.map(function () { return `"${$(this).find("label").text().trim()}"`; }).get();
        alert(`Please set ${names.length == 1 ? "the slider" : "the sliders"} ${names.join(", ")} before ${action}.`);
        return false;
    }
    return true;
}

function markAnnotationAsComplete() {
    const skipped = annotation_set[current_example_idx].skipped === true;
    if (!checkRequiredAnswers(skipped, "marking the annotation as complete")) {
        return;
    }

    if (!textListsUI.validate(skipped)) {
        return;
    }

    if (perExampleSaveMode) {
        saveCurrentExample();
        return;
    }

    $('#page-link-' + current_example_idx).removeClass("bg-incomplete");
    $('#page-link-' + current_example_idx).addClass("bg-complete");
    saveAnnotationsToLocalStorage();

    // if all the examples are annotated, post the annotations
    if ($(".bg-incomplete").length == 0) {
        saveCurrentAnnotations(current_example_idx);

        // show the `submit` button
        $("#submit-annotations-btn").show();

        // scroll to the top
        $('html, body').animate({
            scrollTop: $("#submit-annotations-btn").offset().top
        }, 500);

    } else if (current_example_idx < total_examples - 1) {
        // annotations will be saved automatically
        nextBtn();
    }
}

// what the page shows for an example now (the example must be the one on the page)
function collectedFields(example_idx) {
    return {
        annotations: spanAnnotator.getAnnotations(`p${example_idx}`),
        flags: collectFlags(),
        options: collectOptions(),
        sliders: collectSliders(),
        textFields: collectTextFields(),
        textLists: textListsUI.collect(),
    };
}

function saveCurrentAnnotations(example_idx) {
    Object.assign(annotation_set[example_idx], collectedFields(example_idx));
    annotation_set[example_idx]["timeLastSaved"] = Math.floor(Date.now() / 1000);
}

// Per-example "Save all and finish": whether every unsaved example has its selects and sliders, as "Mark example
// as complete" asks; if not, opens the first one that misses an answer and says what is missing.
function unsavedExamplesAnswered() {
    saveCurrentAnnotations(current_example_idx);
    const labels = requiredAnswerLabels();
    const incomplete = perExample.firstIncomplete(annotation_set, !!metadata.config.skip, labels.selects, labels.sliders);
    if (incomplete === null) {
        return true;
    }
    if (incomplete.index !== current_example_idx) {
        goToPage(incomplete.index);
    }
    checkRequiredAnswers(false, `finishing the batch (example ${incomplete.index + 1})`);
    return false;
}

function submitAnnotations(options) {
    if (perExampleSaveMode && options?.confirmed !== true) {
        if (!unsavedExamplesAnswered()) {
            return;
        }
        if (perExample.unsaved(annotation_set).length === 0) {
            showPerExampleEnd();
            return;
        }
        showPerExampleFinishConfirmation();
        return;
    }

    let submitted = annotation_set;
    if (perExampleSaveMode) {
        if (!unsavedExamplesAnswered()) {
            return;
        }
        // saved examples are not sent again; an empty one is skipped when the campaign has a skip element
        submitted = perExample.remaining(annotation_set, !!metadata.config.skip);
        if (submitted.length === 0) {
            showPerExampleEnd();
            return;
        }
    }

    // the lists of every example must be valid (a skipped example waives the required ones)
    for (const item of submitted) {
        if (textListsUI.errors(item.textLists || [], item.skipped === true).some(Boolean)) {
            goToPage(annotation_set.indexOf(item));
            textListsUI.validate(item.skipped === true);
            return;
        }
    }

    // Save to local storage before attempting submission
    saveAnnotationsToLocalStorage();

    const submissionData = {
        campaign_id: metadata.id,
        annotator_id: annotator_id,
        annotation_set: submitted
    };

    $("#submit-annotations-btn").prop("disabled", true).text(perExampleSaveMode ? "Saving..." : "Submitting...");

    $.post({
        url: `${url_prefix}/submit_annotations`,
        contentType: 'application/json',
        data: JSON.stringify(submissionData),
        timeout: 30000, // 30 second timeout
        success: function (response) {
            console.log(response);
            window.onbeforeunload = null;

            if (response.success !== true) {
                handleSubmissionError(submissionData, response);
            } else {
                // Clear local storage backup on successful submission
                clearAnnotationsFromLocalStorage();
                if (perExampleSaveMode) {
                    submitted.forEach((item) => { item.saved = true; });
                    perExampleFinalMessage = response.message;
                    showPerExampleEnd();
                } else {
                    $("#final-message").html(response.message);
                    $("#overlay-end").show();
                }
            }
        },
        error: function (xhr, textStatus, errorThrown) {
            console.log('Submission error:', xhr, textStatus, errorThrown);

            handleSubmissionError(submissionData);
        }
    });
}

function handleSubmissionError(submissionData, response) {
    $("#submit-annotations-btn").prop("disabled", false).text(submitButtonText());

    // an answer from the server says why; a retry cannot help when the batch is not the annotator's any more
    const notAssigned = !!response && response.reason === "not_assigned";
    const serverMessage = response && response.error ? response.error : "";
    $("#fail-server-message").text(serverMessage).toggle(serverMessage !== "");
    $("#fail-generic-reasons").toggle(!notAssigned);
    $("#retry-btn").toggle(!notAssigned);

    $("#retry-section").show();
    $("#backup-section").show();
    $("#overlay-fail").show();
}

function retrySubmission() {
    // Disable the retry button and show retrying status
    $("#retry-btn").prop("disabled", true).text("Retrying...");

    // Add a brief delay to show the "Retrying..." status and prevent flicker
    setTimeout(() => {
        $("#overlay-fail").hide();
        submitAnnotations({ confirmed: true });
        // Re-enable the button in case of another error
        $("#retry-btn").prop("disabled", false).text("🔄 Retry Now");
    }, 800); // 800ms delay
}

// -- saving after each example

function submitButtonText() {
    return perExampleSaveMode ? "Save all and finish" : "👉️ Submit Annotations";
}

function unsavedExamples() {
    return perExample.unsaved(annotation_set).filter((i) => examples_cached[i]);
}

function markPageLinkSaved(idx) {
    $(`#page-link-${idx}`).removeClass("bg-incomplete").addClass("bg-complete");
}

function setPerExampleStatus(message, level) {
    $("#per-example-status").removeClass("text-muted text-success text-danger").addClass(`text-${level}`)
        .text(message).show();
}

function reviewSavedUrl() {
    const url = new URL(window.location.href);
    url.searchParams.set(redoMode ? "redo" : "show_saved_items", "1");
    return url.toString();
}

// the normal annotation link: new work once no redo item is pending
function continueUrl() {
    const url = new URL(window.location.href);
    url.searchParams.delete("redo");
    url.searchParams.delete("show_saved_items");
    return url.toString();
}

// the end overlay: the final message and a link back to the saved examples
function showPerExampleEnd() {
    window.onbeforeunload = null;
    $("#final-message").html(perExampleFinalMessage);
    if (redoMode) {
        $("#redo-continue-link").attr("href", continueUrl());
        $("#redo-done-box").show();
    }
    $("#review-saved-link").attr("href", reviewSavedUrl());
    // redo has its own link to new work
    $("#continue-new-link").attr("href", continueUrl()).toggle(!redoMode);
    $("#review-saved-box").show();
    $("#overlay-end").show();
}

// after a save: the next unsaved example; the end screen once all are saved, except after changing a saved one
function goToNextUnsavedExample(wasSaved) {
    const next = perExample.next(unsavedExamples(), current_example_idx);
    if (next !== null) {
        goToPage(next);
    } else if (!wasSaved) {
        showPerExampleEnd();
    }
}

// "Mark example as complete" (redo: "Save", or "Keep" with `keep`): the example is posted to the server alone; on
// an error it stays where it is
function saveCurrentExample(keep = false) {
    const idx = current_example_idx;
    const wasSaved = annotation_set[idx]?.saved === true;
    saveCurrentAnnotations(idx);
    saveAnnotationsToLocalStorage();

    let url = `${url_prefix}/save_annotation_item`;
    let payload = { campaign_id: metadata.id, annotator_id: annotator_id, annotation: annotation_set[idx] };
    if (redoMode) {
        url = `${url_prefix}/redo/save_item`;
        payload = {
            campaign_id: metadata.id, annotator_id: annotator_id, redo_id: annotation_set[idx].redo.id,
            item: annotation_set[idx], keep: keep,
        };
    }

    $("#submit-annotations-btn, #mark-complete-btn, #redo-keep-btn").prop("disabled", true);
    setPerExampleStatus("Saving this example...", "muted");
    $.post({
        url: url,
        contentType: 'application/json',
        data: JSON.stringify(payload),
        timeout: 30000,
        success: function (response) {
            $("#submit-annotations-btn, #mark-complete-btn, #redo-keep-btn").prop("disabled", false);
            if (response.success !== true) {
                setPerExampleStatus(response.error || "The example could not be saved.", "danger");
                return;
            }
            annotation_set[idx].saved = true;
            if (keep) {
                // the saved annotation stays; the page shows what is saved again on the next open
                const baseline = savedContentKeys[idx];
                if (baseline !== undefined) {
                    Object.assign(annotation_set[idx], { skipped: undefined, skipReason: undefined }, JSON.parse(baseline));
                    spanAnnotator.clearAnnotations(`p${idx}`);
                    spanAnnotator.addAnnotations(`p${idx}`, annotation_set[idx].annotations || []);
                    goToAnnotation(idx);
                }
            }
            savedContentKeys[idx] = perExample.contentKey(annotation_set[idx]);
            perExampleFinalMessage = response.final_message || perExampleFinalMessage;
            markPageLinkSaved(idx);
            setPerExampleStatus("Saved.", "success");
            goToNextUnsavedExample(wasSaved);
        },
        error: function () {
            $("#submit-annotations-btn, #mark-complete-btn, #redo-keep-btn").prop("disabled", false);
            setPerExampleStatus("The example could not be saved. Your work is still on this page.", "danger");
        }
    });
}

// "Keep": the saved annotation stays as it is; changes made on the page are dropped (after a question)
function keepRedoItem() {
    const idx = current_example_idx;
    const changed = perExample.contentKey({ ...annotation_set[idx], ...collectedFields(idx) }) !== savedContentKeys[idx];
    if (changed && !confirm("Keep the saved annotation and drop your changes to it?")) {
        return;
    }
    saveCurrentExample(true);
}

// the redo note above the form: the shared instruction, one line per match of the admin's filter, and the matches
// marked in the input, the output and the sliders (M9; the old marks are cleared first)
function showRedoItem(idx) {
    const item = annotation_set[idx]?.redo;
    MatchHighlights.clear(document.getElementById("examplearea"));
    MatchHighlights.clear(document.getElementById("outputarea"));
    MatchHighlights.clear(document.getElementById("checkbox-annotation-box"));
    if (!redoMode || !item) {
        $("#redo-box").hide();
        return;
    }
    $("#redo-instruction").text(item.instruction || "").toggle(!!item.instruction);
    // only matches that point at something on this page; conditions on the record itself (state, annotator,
    // setup, split) mark nothing and would read like noise to the annotator
    const shown = (item.matches || []).filter(isRedoContentMatch);
    const list = $("#redo-matches").empty();
    shown.forEach((detail) => {
        list.append($("<li>").text(MatchHighlights.label(detail, window.redo_label_schema, { recordOnly: true })));
        markRedoDetail(idx, detail);
    });
    list.toggle(shown.length > 0);
    $("#redo-matches-title").toggle(shown.length > 0);
    $("#redo-box").show();
}

const REDO_RECORD_FIELDS = ["annotation_state", "annotator"];

function isRedoContentMatch(detail) {
    if (detail.target === "setup" || detail.target === "example") {
        return false;
    }
    return !REDO_RECORD_FIELDS.includes(detail.field);
}

function markRedoDetail(idx, detail) {
    const text = detail.matched_text || "";
    const word = detail.op === "word";
    if ((detail.target === "input" || detail.target === "part") && text) {
        MatchHighlights.mark(document.getElementById("examplearea"), [{ text: text, kind: "text", word: word }]);
    } else if (detail.target === "output" || detail.target === "span") {
        const box = document.getElementById(`out-text-${idx}`);
        const spanText = detail.span_text || text;
        const match = detail.target === "span"
            ? { text: spanText, kind: "span", start: detail.start }
            : { text: text, kind: "text", word: word };
        if (!match.text) {
            return;
        }
        const pieces = MatchHighlights.piecesFromAtoms(box);
        const rawText = spanAnnotator.getDocumentText(`p${idx}`) ?? "";
        MatchHighlights.mark(box, [match], pieces.length ? { rawText: rawText, pieces: pieces } : null);
    } else if (detail.target === "slider") {
        $(".crowdsourcing-slider").filter(function () {
            return $(this).find("label").text().trim() === String(detail.slider_label || "").trim();
        }).each(function () {
            MatchHighlights.mark(this, [{ kind: "slider" }]);
        });
    }
}

function showPerExampleFinishConfirmation() {
    const summary = perExample.finishSummary(annotation_set, !!metadata.config.skip);
    $("#per-example-finish-saved").text(summary.saved);
    $("#per-example-finish-empty").text(summary.empty).toggle(summary.empty !== "");
    $("#per-example-finish-confirm-btn").off("click").on("click", function () {
        bootstrap.Modal.getInstance(document.getElementById("per-example-finish-modal")).hide();
        submitAnnotations({ confirmed: true });
    });
    new bootstrap.Modal(document.getElementById("per-example-finish-modal")).show();
}

function initPerExampleControls() {
    if (!perExampleSaveMode) {
        return;
    }
    if (redoMode) {
        // redo items are saved one by one; there is no batch to finish
        $("#mark-complete-btn").text("Save");
        $("#redo-keep-btn").show();
        $("#per-example-hint").text("Save replaces your earlier annotation with this version. Keep leaves your earlier annotation as it is.").show();
        return;
    }
    $("#submit-annotations-btn").show().text(submitButtonText());
    $("#per-example-hint").show();
    if (reviewSaved) {
        $("#overlay-start").hide();
    }
}

const backupKey = annotationBackup.key(metadata.id, annotator_id);

// Batch mode only: per-example saving keeps the work on the server, and the preview saves nothing.
function saveAnnotationsToLocalStorage() {
    if (!backupEnabled || !backupReady) {
        return;
    }
    try {
        if (examples_cached[current_example_idx]) {
            saveCurrentAnnotations(current_example_idx);
        }
        const completed = [];
        $(".bg-complete").each(function () {
            completed.push(parseInt(this.id.replace("page-link-", "")));
        });
        const backupData = annotationBackup.build(metadata.id, annotator_id, annotation_set, completed, current_example_idx);
        localStorage.setItem(backupKey, JSON.stringify(backupData));
    } catch (error) {
        console.error('Failed to save annotations to local storage:', error);
    }
}

var backupTimer = null;
// after a change on the page (spans, answers); waits for a pause so typing is not slowed down
function saveAnnotationsToLocalStorageSoon() {
    clearTimeout(backupTimer);
    backupTimer = setTimeout(saveAnnotationsToLocalStorage, 1000);
}

// Put the browser backup of this batch back into the examples (before they are shown).
function restoreAnnotationsFromLocalStorage() {
    if (!backupEnabled) {
        return;
    }
    restoredBackup = annotationBackup.restore(
        annotationBackup.read(localStorage, backupKey), metadata.id, annotator_id, annotation_set
    );
}

function showRestoredNote() {
    const note = $('<div>', { class: "alert alert-info alert-dismissible small py-2 px-3 shadow", role: "alert",
        style: "position: fixed; bottom: 1rem; left: 50%; transform: translateX(-50%); z-index: 1050; margin: 0;" })
        .text("Your unsaved work was restored.")
        .append($('<button>', { type: "button", class: "btn-close py-2", "aria-label": "Close" }).click(() => note.remove()));
    $("body").append(note);
    setTimeout(() => note.fadeOut(400, () => note.remove()), 8000);
}

function clearAnnotationsFromLocalStorage() {
    try {
        clearTimeout(backupTimer);
        backupReady = false;
        localStorage.removeItem(backupKey);
        console.log('Local storage backup cleared');
    } catch (error) {
        console.error('Failed to clear local storage:', error);
    }
}

function downloadAnnotationBackup() {
    try {
        const backupData = {
            timestamp: new Date().toISOString(),
            campaign_id: metadata.id,
            annotator_id: annotator_id,
            annotation_set: annotation_set,
            metadata: {
                campaign_name: metadata.name || 'Unknown Campaign',
                total_examples: total_examples,
                user_agent: navigator.userAgent,
                url: window.location.href
            }
        };

        const blob = new Blob([JSON.stringify(backupData, null, 2)], {
            type: 'application/json'
        });

        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `factgenie_backup_${metadata.id}_${annotator_id}_${new Date().toISOString().replace(/[:.]/g, '-')}.json`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);

        console.log('Annotation backup downloaded');
    } catch (error) {
        console.error('Failed to download backup:', error);
        alert('Failed to download backup. Please try again.');
    }
}


$("#hideOverlayBtn").click(function () {
    $("#overlay-start").fadeOut();
});

function applyInstructionPreference() {
    // the preview has no annotator entry, so there is nothing to remember
    if (is_preview) {
        $(".hide-instructions-box").hide();
        return;
    }
    const hidden = annotator_preferences.hide_instructions_next_time === true;
    $(".hide-instructions-next-time").prop("checked", hidden);
    if (hidden) {
        $("#overlay-start").hide();
    }
}

function saveInstructionPreference(hidden) {
    annotator_preferences.hide_instructions_next_time = hidden;
    $(".hide-instructions-next-time").prop("checked", hidden);

    $.post({
        url: `${url_prefix}/annotator/update_preferences`,
        contentType: "application/json",
        data: JSON.stringify({
            campaign_id: metadata.id,
            annotator_id: annotator_id,
            hide_instructions_next_time: hidden,
        }),
        success: function (response) {
            if (response.success !== true) {
                console.error("Failed to update annotator preferences:", response.error);
            }
        },
        error: function () {
            console.error("Failed to update annotator preferences.");
        }
    });
}

$(".hide-instructions-next-time").change(function () {
    saveInstructionPreference(this.checked);
});

$("#undo-button").click(function () {
    // Get current document ID based on current example index
    const currentDocId = `p${current_example_idx}`;
    spanAnnotator.undo(currentDocId);
});

$(".btn-err-cat").change(function () {
    if (this.checked) {
        const cat_idx = $(this).attr("data-cat-idx");
        spanAnnotator.setCurrentAnnotationType(cat_idx);
    }
});

$(".btn-eraser").change(function () {
    if (this.checked) {
        spanAnnotator.setCurrentAnnotationType(-1);
    }
});

$(".btn-select").change(function () {
    if (this.checked) {
        spanAnnotator.setCurrentAnnotationType(-2);
    }
});

$('.btn-check').on('change', function () {
    $('.btn-check').each(function () {
        const label = $(`label[for=${this.id}]`);
        if (this.checked) {
            label.addClass('active');
        } else {
            label.removeClass('active');
        }
    });
});

$(document).ready(function () {
    applyInstructionPreference();
    initPerExampleControls();
    restoreAnnotationsFromLocalStorage();
    loadAnnotations();
    $("#total-examples").html(total_examples - 1);
    enableTooltips();

    // Changes of the page are saved to local storage after a short pause, and every 30 seconds as a fallback
    for (const event of ["annotationAdded", "annotationRemoved", "annotationUndone"]) {
        spanAnnotator.addEventListener(event, saveAnnotationsToLocalStorageSoon);
    }
    $("#checkbox-annotation-box").on("input change click", saveAnnotationsToLocalStorageSoon);

    setInterval(function () {
        if (annotation_set && annotation_set.length > 0) {
            saveAnnotationsToLocalStorage();
        }
    }, 30000);
});

window.onbeforeunload = function () {
    saveAnnotationsToLocalStorage();
    if (perExampleSaveMode) {
        // ask only when something would be lost: an unsaved example with content, or a saved one changed since
        if (annotation_set[current_example_idx] && examples_cached[current_example_idx]) {
            saveCurrentAnnotations(current_example_idx);
        }
        // a redo item counts as saved: it opens with the saved annotation
        const items = redoMode ? annotation_set.map((item) => ({ ...item, saved: true })) : annotation_set;
        if (!perExample.hasUnsavedWork(items, savedContentKeys)) {
            return undefined;
        }
    }
    return "Are you sure you want to reload the page? Your work will be lost.";
}
