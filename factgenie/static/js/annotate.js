const annotator_id = window.annotator_id;
const annotator_preferences = window.annotator_preferences || {};
const is_preview = window.is_preview === true;
const metadata = window.metadata;
// per-example saving: each example is saved when it is marked complete (never in the preview)
const perExampleSaveMode = metadata?.config?.save_mode === "per_example" && !is_preview;
const showSavedItems = window.show_saved_items === true;
var hiddenSavedItems = new Set();
var perExampleFinalMessage = "";
const sizes = metadata?.config?.data_view_width
    ? [metadata.config.data_view_width, 100 - metadata.config.data_view_width]
    : [50, 50];

var current_example_idx = 0;
var annotation_set = window.annotation_set;

const total_examples = annotation_set.length;

var examples_cached = {};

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

    OutputView.show(example_idx);
    exampleSkip.show(example_idx);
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
                OutputView.addDocument(annotation_idx, p, data.generated_outputs.output, data.generated_outputs);
                if (Array.isArray(annotation_set[annotation_idx].annotations)) {
                    spanAnnotator.addAnnotations(`p${annotation_idx}`, annotation_set[annotation_idx].annotations);
                }
                spanAnnotator.setCurrentAnnotationType(0);
                addPageLink(annotation_idx);
                if (annotation_set[annotation_idx].saved === true) {
                    markPageLinkSaved(annotation_idx);
                }
            }

            const first = perExampleSaveMode ? perExample.next(visibleExamples(), -1) : 0;
            if (first === null) {
                // everything is saved already and the saved items are not asked for
                $("#overlay-start").hide();
                showPerExampleEnd();
                return;
            }
            current_example_idx = first;
            goToAnnotation(first);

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

function markAnnotationAsComplete() {
    const skipped = annotation_set[current_example_idx].skipped === true;
    // check whether all the selects have been filled (the default value is not selected)
    const allSelectsFilled = $(".crowdsourcing-option").find("select option:selected").filter(function () { return $(this).val() == ""; }).length == 0;

    if (!skipped && !allSelectsFilled) {
        alert("Please select all the options before marking the annotation as complete.");
        return;
    }

    // check whether no .slider-crowdsourcing-value contains its data-default-value
    const allSlidersFilled = $(".slider-crowdsourcing-value").filter(function () { return $(this).text() == $(this).attr('data-default-value'); }).length == 0;

    if (!skipped && !allSlidersFilled) {
        alert("Please set all the sliders before marking the annotation as complete.");
        return;
    }

    if (perExampleSaveMode) {
        saveCurrentExample();
        return;
    }

    $('#page-link-' + current_example_idx).removeClass("bg-incomplete");
    $('#page-link-' + current_example_idx).addClass("bg-complete");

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

function saveCurrentAnnotations(example_idx) {
    const annotations = spanAnnotator.getAnnotations(`p${example_idx}`);

    annotation_set[example_idx]["annotations"] = annotations;
    annotation_set[example_idx]["flags"] = collectFlags();
    annotation_set[example_idx]["options"] = collectOptions();
    annotation_set[example_idx]["sliders"] = collectSliders();
    annotation_set[example_idx]["textFields"] = collectTextFields();
    annotation_set[example_idx]["timeLastSaved"] = Math.floor(Date.now() / 1000);
}

function submitAnnotations(options) {
    if (perExampleSaveMode && options?.confirmed !== true) {
        showPerExampleFinishConfirmation();
        return;
    }

    let submitted = annotation_set;
    if (perExampleSaveMode) {
        saveCurrentAnnotations(current_example_idx);
        // saved examples are not sent again; an empty one is skipped when the campaign has a skip element
        submitted = perExample.remaining(annotation_set, !!metadata.config.skip);
        if (submitted.length === 0) {
            showPerExampleEnd();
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
                handleSubmissionError(response.error, submissionData);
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

function handleSubmissionError(submissionData) {
    $("#submit-annotations-btn").prop("disabled", false).text(submitButtonText());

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

function visibleExamples() {
    return perExample.visible(annotation_set, showSavedItems, hiddenSavedItems).filter((i) => examples_cached[i]);
}

function markPageLinkSaved(idx) {
    $(`#page-link-${idx}`).removeClass("bg-incomplete").addClass("bg-complete");
    if (!showSavedItems) {
        $(`#page-link-${idx}`).closest(".page-item").hide();
    }
}

function setPerExampleStatus(message, level) {
    $("#per-example-status").removeClass("text-muted text-success text-danger").addClass(`text-${level}`)
        .text(message).show();
}

function reviewSavedUrl() {
    const url = new URL(window.location.href);
    url.searchParams.set("show_saved_items", "1");
    return url.toString();
}

// the end overlay: the final message and a link back to the saved examples
function showPerExampleEnd() {
    window.onbeforeunload = null;
    $("#final-message").html(perExampleFinalMessage);
    $("#review-saved-link").attr("href", reviewSavedUrl());
    $("#review-saved-box").show();
    $("#overlay-end").show();
}

function goToNextVisibleExample() {
    const next = perExample.next(visibleExamples(), current_example_idx);
    if (next === null) {
        showPerExampleEnd();
    } else {
        goToPage(next);
    }
}

// "Mark example as complete": the example is posted to the server alone; on an error it stays where it is
function saveCurrentExample() {
    const idx = current_example_idx;
    saveCurrentAnnotations(idx);
    saveAnnotationsToLocalStorage();

    $("#submit-annotations-btn").prop("disabled", true);
    setPerExampleStatus("Saving this example...", "muted");
    $.post({
        url: `${url_prefix}/save_annotation_item`,
        contentType: 'application/json',
        data: JSON.stringify({ campaign_id: metadata.id, annotator_id: annotator_id, annotation: annotation_set[idx] }),
        timeout: 30000,
        success: function (response) {
            $("#submit-annotations-btn").prop("disabled", false);
            if (response.success !== true) {
                setPerExampleStatus(response.error || "The example could not be saved.", "danger");
                return;
            }
            annotation_set[idx].saved = true;
            perExampleFinalMessage = response.final_message || perExampleFinalMessage;
            markPageLinkSaved(idx);
            setPerExampleStatus("Saved.", "success");
            goToNextVisibleExample();
        },
        error: function () {
            $("#submit-annotations-btn").prop("disabled", false);
            setPerExampleStatus("The example could not be saved. Your work is still on this page.", "danger");
        }
    });
}

function showPerExampleFinishConfirmation() {
    $("#per-example-finish-confirm-btn").off("click").on("click", function () {
        bootstrap.Modal.getInstance(document.getElementById("per-example-finish-modal")).hide();
        submitAnnotations({ confirmed: true });
    });
    new bootstrap.Modal(document.getElementById("per-example-finish-modal")).show();
}

// "Hide saved items" on the review page: the saved examples leave the list
function hideSavedItems() {
    annotation_set.forEach((item, i) => {
        if (item.saved === true) {
            hiddenSavedItems.add(i);
            $(`#page-link-${i}`).closest(".page-item").hide();
        }
    });
    if (hiddenSavedItems.has(current_example_idx)) {
        goToNextVisibleExample();
    }
    setSavedItemsLink(true);
}

function unhideSavedItems() {
    hiddenSavedItems.forEach((i) => $(`#page-link-${i}`).closest(".page-item").show());
    hiddenSavedItems = new Set();
    setSavedItemsLink(false);
}

function setSavedItemsLink(hidden) {
    $("#saved-items-link").text(hidden ? "Show saved items" : "Hide saved items").attr("href", "#")
        .off("click").on("click", function (event) {
            event.preventDefault();
            hidden ? unhideSavedItems() : hideSavedItems();
        });
}

function initPerExampleControls() {
    if (!perExampleSaveMode) {
        return;
    }
    $("#submit-annotations-btn").show().text(submitButtonText());
    $("#per-example-banner").show();
    $("#saved-items-link").show();
    if (showSavedItems) {
        setSavedItemsLink(false);
        return;
    }
    // the review reloads the page (the server sends the saved examples with their content)
    $("#saved-items-link").text("Show saved items").attr("href", reviewSavedUrl()).off("click").on("click", function (event) {
        saveCurrentAnnotations(current_example_idx);
        if (perExample.hasUnsavedWork(annotation_set) && !confirm(
            "You have an example in progress that is not saved yet. Showing saved items reloads the page and discards it. Continue?")) {
            event.preventDefault();
            return;
        }
        window.onbeforeunload = null;
    });
}

function saveAnnotationsToLocalStorage() {
    try {
        const backupData = {
            timestamp: new Date().toISOString(),
            campaign_id: metadata.id,
            annotator_id: annotator_id,
            annotation_set: annotation_set,
            metadata: {
                total_examples: total_examples
            }
        };

        localStorage.setItem('factgenie_annotation_backup', JSON.stringify(backupData));
        console.log('Annotations saved to local storage');
    } catch (error) {
        console.error('Failed to save annotations to local storage:', error);
    }
}

function clearAnnotationsFromLocalStorage() {
    try {
        localStorage.removeItem('factgenie_annotation_backup');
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
    loadAnnotations();
    $("#total-examples").html(total_examples - 1);
    enableTooltips();

    // Auto-save to local storage every 30 seconds while annotating
    setInterval(function () {
        if (annotation_set && annotation_set.length > 0) {
            saveAnnotationsToLocalStorage();
        }
    }, 30000);
});

window.onbeforeunload = function () {
    if (perExampleSaveMode) {
        // saved examples are not lost: ask only when there is unsaved work
        if (annotation_set[current_example_idx] && examples_cached[current_example_idx]) {
            saveCurrentAnnotations(current_example_idx);
        }
        if (!perExample.hasUnsavedWork(annotation_set)) {
            return undefined;
        }
    }
    return "Are you sure you want to reload the page? Your work will be lost.";
}
