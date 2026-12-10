const available_data = window.available_data;
let openRouterValidationTimer = null;
let openRouterValidationRequestId = 0;

function setOpenRouterModelStatus(message, level) {
    const statusElem = $("#openrouter-model-status");
    if (statusElem.length === 0) {
        return;
    }

    statusElem
        .removeClass("d-none text-muted text-success text-warning text-danger")
        .addClass(level)
        .text(message);
}

function clearOpenRouterModelStatus() {
    const statusElem = $("#openrouter-model-status");
    if (statusElem.length === 0) {
        return;
    }

    statusElem
        .removeClass("text-success text-warning text-danger")
        .addClass("d-none text-muted")
        .text("");
}

// The models of the form: one per field (an LLM evaluation campaign has one judge
// per model), empty fields left out. The LLM generation form has one model field.
function modelNames() {
    const fields = $("#model-names .model-name-input");
    const values = fields.length ? fields.map((i, field) => $(field).val()).get() : [$("#model-name").val() || ""];
    return values.map((name) => (name || "").trim()).filter((name) => name.length > 0);
}

function createModelField(name) {
    const field = $(`
        <div class="input-group mt-1 model-field">
        <input type="text" class="form-control model-name-input" placeholder="Model identifier">
        <button type="button" class="btn btn-outline-danger model-remove" title="Remove this model" onclick="removeModelField(this);">x</button>
        </div>
    `);
    field.find("input").val(name || "");
    return field;
}

// One field per model; an empty list gives one empty field.
function setModelNames(names) {
    const list = $("#model-names").empty();
    (names.length ? names : [""]).forEach((name) => list.append(createModelField(name)));
    syncModelFields();
}

function addModelField() {
    const field = createModelField("");
    $("#model-names").append(field);
    syncModelFields();
    field.find("input").trigger("focus");
}

function removeModelField(button) {
    $(button).closest(".model-field").remove();
    if ($("#model-names .model-field").length === 0) {
        $("#model-names").append(createModelField(""));
    }
    onModelsChanged();
}

// A lone field has no x; "Add another" shows once the last field is filled.
function syncModelFields() {
    const fields = $("#model-names .model-field");
    fields.find(".model-remove").toggleClass("d-none", fields.length < 2);
    const last = fields.last().find("input").val() || "";
    $("#add-model").toggleClass("d-none", last.trim() === "");
}

function onModelsChanged() {
    syncModelFields();
    showRepeatedModels();
    scheduleOpenRouterValidation();
}

// The models listed more than once (a judge per model, so each may be listed once).
function repeatedModels(names) {
    return [...new Set(names.filter((name, i) => names.indexOf(name) !== i))];
}

// Shown while typing, so a repeated model is seen before the campaign is created (the server refuses it too).
function showRepeatedModels() {
    const repeated = window.mode === "llm_eval" ? repeatedModels(modelNames()) : [];
    $("#model-names-status").toggleClass("d-none", repeated.length === 0)
        .text(repeated.length ? `Listed more than once: ${repeated.join(", ")}. Each model may be listed once.` : "");
}

function scheduleOpenRouterValidation() {
    if (openRouterValidationTimer) {
        clearTimeout(openRouterValidationTimer);
    }

    const provider = $("#api-provider").val();
    const names = modelNames();

    if (provider !== "openrouter") {
        clearOpenRouterModelStatus();
        return;
    }

    if (names.length === 0) {
        setOpenRouterModelStatus("Enter an OpenRouter model name to validate it while typing.", "text-muted");
        return;
    }

    setOpenRouterModelStatus("Checking OpenRouter model availability...", "text-muted");
    openRouterValidationTimer = setTimeout(function () {
        validateOpenRouterModels(provider, names, {
            showAlerts: false,
            allowLookupFailure: false,
            updateStatus: true,
        });
    }, 350);
}

// Checks the models one after another; `options.onValid` runs once all of them passed (or were accepted).
function validateOpenRouterModels(provider, names, options) {
    const next = (i) => {
        if (i >= names.length) {
            if (options.onValid) options.onValid();
            return;
        }
        validateOpenRouterModel({ apiProvider: provider, modelName: names[i] }, { ...options, onValid: () => next(i + 1) });
    };
    next(0);
}

function submitLLMCampaignCreate(campaignId, campaignData, config) {
    $.post({
        url: `${url_prefix}/${mode}/create`,
        contentType: 'application/json',
        data: JSON.stringify({
            campaignId: campaignId,
            campaignData: campaignData,
            config: config,
            baseConfig: selectedBaseConfig()
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
            } else {
                showConfigWarnings(response);
                window.location.href = `${url_prefix}/${mode}`;
            }
        }
    });
}

function validateOpenRouterModel(config, options) {
    options = options || {};
    const requestId = ++openRouterValidationRequestId;

    $.post({
        url: `${url_prefix}/llm_campaign/validate_model`,
        contentType: 'application/json',
        data: JSON.stringify({
            provider: config.apiProvider,
            model: config.modelName,
        }),
        success: function (response) {
            console.log(response);

            if (options.updateStatus && requestId !== openRouterValidationRequestId) {
                return;
            }

            if (response.success !== true) {
                if (options.updateStatus) {
                    setOpenRouterModelStatus(response.error || "Failed to validate the OpenRouter model.", "text-danger");
                }
                if (options.showAlerts) {
                    alert(response.error || "Failed to validate the OpenRouter model.");
                }
                return;
            }

            if (response.lookup_failed) {
                if (options.updateStatus) {
                    setOpenRouterModelStatus(
                        response.message || "Could not verify OpenRouter model availability.",
                        "text-warning"
                    );
                }
                if (options.showAlerts) {
                    alert(response.message || "Could not verify OpenRouter model availability. Proceeding anyway.");
                }
                if (options.allowLookupFailure && options.onValid) {
                    options.onValid();
                }
                return;
            }

            if (!response.available) {
                // the model list can lag behind new models, so an unknown name only warns
                const warning = response.message || "OpenRouter model was not found in the model list.";
                if (options.updateStatus) {
                    setOpenRouterModelStatus(warning, "text-warning");
                }
                if (options.showAlerts && options.onValid && confirm(`${warning}\n\nCreate the campaign anyway?`)) {
                    options.onValid();
                }
                return;
            }

            if (options.updateStatus) {
                setOpenRouterModelStatus(response.message || "OpenRouter model is available.", "text-success");
            }
            if (options.onValid) {
                options.onValid();
            }
        },
        error: function (error) {
            const message = (error.responseJSON && error.responseJSON.error)
                || "Could not verify OpenRouter model availability. Proceeding anyway.";

            if (options.updateStatus && requestId !== openRouterValidationRequestId) {
                return;
            }

            if (options.updateStatus) {
                setOpenRouterModelStatus(message, "text-warning");
            }
            if (options.showAlerts) {
                alert(message);
            }
            if (options.allowLookupFailure && options.onValid) {
                options.onValid();
            }
        }
    });
}

function clearCampaign(campaignId) {
    // ask for confirmation
    if (!confirm("Are you sure you want to clear all campaign outputs?")) {
        return;
    }
    $.post({
        url: `${url_prefix}/clear_campaign`,
        contentType: 'application/json',
        data: JSON.stringify({
            campaignId: campaignId,
            mode: mode
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
                return;
            }
            window.location.reload();
        }
    });
}

function clearOutput(campaignId, mode, idx) {
    // ask for confirmation
    const what = mode === "crowdsourcing" ? `the batch id ${idx}` : "this example";
    if (!confirm(`Are you sure you want to free ${what}? All related outputs will be deleted.`)) {
        return;
    }
    $.post({
        url: `${url_prefix}/clear_output`,
        contentType: 'application/json', // Specify JSON content type
        data: JSON.stringify({
            campaignId: campaignId,
            mode: mode,
            idx: idx,
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
            } else {
                // reload the page
                location.reload();
            }
        }
    });
}

// Whether the campaign id field has something to make an id of; alerts and returns false when it is blank.
function campaignIdGiven(campaignId) {
    if (!campaignId || !campaignId.trim()) {
        alert("Enter a campaign ID.");
        return false;
    }
    return true;
}

function createLLMCampaign() {
    const campaignId = $('#campaignId').val();
    if (!campaignIdGiven(campaignId)) {
        return;
    }
    // const llmConfig = $('#llmConfig').val();

    const config = gatherConfig();
    const campaignData = gatherSelectedCombinations();

    // if no annotation categories are created, show an alert
    if (mode != "llm_gen" && config.annotationSpanCategories.length == 0) {
        alert("Please add at least one annotation span category.");
        return;
    }

    // if no datasets are selected, show an alert
    if (campaignData.length == 0) {
        alert("Please select at least one existing combination of dataset, split, and output.");
        return;
    }

    if (config.apiProvider === "openrouter") {
        const names = mode === "llm_eval" ? config.models : [config.modelName];
        validateOpenRouterModels(config.apiProvider, names, {
            showAlerts: true,
            allowLookupFailure: true,
            updateStatus: true,
            onValid: function () {
                submitLLMCampaignCreate(campaignId, campaignData, config);
            }
        });
        return;
    }

    submitLLMCampaignCreate(campaignId, campaignData, config);
}

function createHumanCampaign() {
    const campaignId = $('#campaignId').val();
    if (!campaignIdGiven(campaignId)) {
        return;
    }
    const config = gatherConfig();
    var campaignData = gatherSelectedCombinations();

    // if no datasets are selected, show an alert
    if (campaignData.length == 0) {
        alert("Please select at least one existing combination of dataset, split, and output.");
        return;
    }

    $.post({
        url: `${url_prefix}/crowdsourcing/create`,
        contentType: 'application/json', // Specify JSON content type
        data: JSON.stringify({
            campaignId: campaignId,
            config: config,
            baseConfig: selectedBaseConfig(),
            campaignData: campaignData
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
            } else {
                showConfigWarnings(response);
                window.location.href = `${url_prefix}/crowdsourcing`;
            }
        }
    });
}

function deleteCampaign(campaignId, mode) {
    // ask for confirmation
    if (!confirm(`Are you sure you want to delete the campaign ${campaignId}? All the data will be lost!`)) {
        return;
    }

    $.post({
        url: `${url_prefix}/delete_campaign`,
        contentType: 'application/json', // Specify JSON content type
        data: JSON.stringify({
            campaignId: campaignId,
            mode: mode,
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
            } else {
                // remove the campaign from the list
                $(`#campaign-${campaignId}`).remove();

                // reload the page
                location.reload();
            }
        }
    });
}

function duplicateConfig(btnElem, filenameElemId, modeTo, campaignId) {
    const filename = $("#" + filenameElemId).val() + ".yaml";
    const modeFrom = window.mode;

    // TODO warn overwrite
    $.post({
        url: `${url_prefix}/duplicate_config`,
        contentType: 'application/json', // Specify JSON content type
        data: JSON.stringify({
            campaignId: campaignId,
            modeFrom: modeFrom,
            modeTo: modeTo,
            filename: filename,
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
            } else {
                // change color of the button save-cfg-submit to green for a second with the label "Saved!", then back to normal
                const origText = $(btnElem).text();
                $(btnElem).removeClass("btn-primary").addClass("btn-success").text("Saved!");
                setTimeout(function () {
                    $('#save-cfg-modal').modal('hide');
                    $(btnElem).removeClass("btn-success").addClass("btn-primary").text(origText);
                }, 1500);
            }
        }
    });
}

function duplicateEval(inputDuplicateId, campaignId) {
    newCampaignId = $(`#${inputDuplicateId}`).val();

    $.post({
        url: `${url_prefix}/duplicate_eval`,
        contentType: 'application/json', // Specify JSON content type
        data: JSON.stringify({
            campaignId: campaignId,
            newCampaignId: newCampaignId,
            mode: window.mode
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
            } else {
                // hide the modal and reload the page
                $('#duplicate-eval-modal').modal('hide');
                location.reload();
            }
        }
    });
}


// The preset picked in the LLM forms: {kind: "llm" or "human", name}, or null for "[None]".
function selectedPreset() {
    const value = $("#llmConfig").val() || "[None]";
    const match = value.match(/^(llm|human):(.*)$/s);
    return match ? { kind: match[1], name: match[2] } : null;
}

// The part of the picked human annotation config the LLM form imported.
let importedHumanConfig = {};

function selectedBaseConfig() {
    // the selected config, so that its keys without a form field reach the campaign; {} for "[None]"
    if ($("#crowdsourcingConfig").length) {
        return (window.configs && window.configs[$("#crowdsourcingConfig").val()]) || {};
    }
    const preset = selectedPreset();
    if (preset === null) {
        return {};
    }
    if (preset.kind === "human") {
        return importedHumanConfig;
    }
    return (window.configs && window.configs[preset.name]) || {};
}

function showConfigWarnings(response) {
    if (response.warnings && response.warnings.length > 0) {
        alert("The config was accepted, with warnings:\n" + response.warnings.join("\n"));
    }
}

function gatherConfig() {
    var config = {};

    if (window.mode == "crowdsourcing") {
        config.annotatorInstructions = annotatorInstructionsMDE.value();
        // config.annotatorPrompt = $("#annotatorPrompt").val();
        config.finalMessage = finalMessageMDE.value();
        config.examplesPerBatch = $("#examplesPerBatch").val();
        config.annotatorsPerExample = $("#annotatorsPerExample").val();
        config.idleTime = $("#idleTime").val();
        config.annotationGranularity = $("#annotationGranularity").val();
        config.annotationOverlapAllowed = $("#annotationOverlapAllowed").is(":checked");
        config.annotateReason = $("#annotateReason").is(":checked");
        config.pseudonymizeAnnotators = !$("#showRealIds").is(":checked");
        config.service = $("#service").val();
        config.sortOrder = $("#sortOrder").val();
        config.batchOrder = $("#batchOrder").val();
        config.saveMode = $("#saveMode").val();
        config.annotationSpanCategories = getAnnotationSpanCategories();
        config.flags = getKeys($("#flags"));
        config.options = getOptions();
        config.sliders = getSliders();
        config.textFields = getKeys($("#textFields"));
        config.textLists = getTextLists();
        config.outputFormat = $("#outputFormat").val();
        config.citationDisplay = $("#citationDisplay").val();
        config.annotationView = $("#annotationView").val();
        config.viewSwitch = $("#viewSwitch").val();
        config.skip = $("#skipAllowed").is(":checked") ? {
            label: ($("#skipLabel").val() || "").trim(),
            reason: $("#skipReason").is(":checked"),
            reasonLabel: ($("#skipReasonLabel").val() || "").trim(),
        } : null;
    } else if (window.mode == "llm_eval" || window.mode == "llm_gen") {
        config.promptStrat = $("#prompt-strat").val();
        if (window.mode == "llm_eval") {
            config.models = modelNames();
        } else {
            config.modelName = $("#model-name").val();
        }
        config.apiProvider = $("#api-provider").val();
        config.promptTemplate = $("#prompt-template").val();
        config.systemMessage = $("#system-message").val();
        config.annotationOverlapAllowed = $("#annotationOverlapAllowed").is(":checked");
        config.apiUrl = $("#api-url").val();
        config.inputParts = inputPartsChoice === null ? null : inputPartsChoice.slice();
        if (window.mode == "llm_eval") config.additionalContextSources = getContextSources();
        config.modelArguments = getKeysAndValues($("#model-arguments"));
        config.extraArguments = getKeysAndValues($("#extra-arguments"));

        // Add annotation field checkboxes to extra arguments for llm_eval mode
        if (window.mode == "llm_eval") {
            // with_reason and with_occurence_index come from their checkboxes
            config.extraArguments.with_reason = $("#annotateReason").is(":checked");
            config.extraArguments.with_occurence_index = $("#annotation-field-occurrence").is(":checked");

            config.annotationSpanCategories = getAnnotationSpanCategories();
            config.annotationGranularity = $("#annotationGranularity").val();
            config.spanMatching = $("#spanMatching").val();
            Object.assign(config, getExtraFieldsConfig());
            // an unedited prefilled prompt is not saved, so the campaign uses the server's default
            const promptEditor = $("#extra-fields-prompt-template");
            config.extraFieldsPromptTemplate = promptEditor.data("autoGenerated") === false ? promptEditor.val() : "";
            config.purpose = "metric"
        }
        if (window.mode == "llm_gen") {
            config.startWith = $("#start-with").val();
            config.purpose = "gen"
        }
    }
    return config;
}


function pauseLLMCampaign(campaignId) {
    $(`#run-button-${campaignId}`).show();
    $(`#stop-button-${campaignId}`).hide();
    setCampaignStatus(campaignId, "idle");

    $.post({
        url: `${url_prefix}/llm_campaign/pause`,
        contentType: 'application/json',
        data: JSON.stringify({
            campaignId: campaignId
        }),
        success: function (response) {
            console.log(response);
        }
    });
}

function prefillInstructions() {
    const annotationSpanCategories = getAnnotationSpanCategories();
    const defaultInstructions = window.default_prompts.crowdsourcing;

    if (annotationSpanCategories.length == 0) {
        alert("Please add at least one annotation span category.");
        return;
    }
    // if annotatorInstructionsMDE contains some text, ask for confirmation
    if (annotatorInstructionsMDE.value().length > 0) {
        if (!confirm("Are you sure you want to overwrite the current instructions?")) {
            return;
        }
    }

    var errorList = [];
    annotationSpanCategories.forEach((category) => {
        const span = `- <span style="color: ${category.color}; text-decoration: underline; text-decoration-thickness: 4px; text-decoration-skip-ink: none"><b>${category.name}</b></span>: ${category.description}`;
        errorList.push(span);
    });
    var instructions = defaultInstructions.replace(/{error_list}/g, errorList.join("\n") + "\n");
    annotatorInstructionsMDE.value(instructions);
}

const PRESET_CODES_PROMPT = 'Each annotation may also contain a field "reason_presets": a list of codes listed under its category above. ' +
    'The codes are optional: use a code only when it fits the span, otherwise leave the list empty. ' +
    'Codes of the same group exclude each other: use at most one of them. ' +
    'The "reason" text may explain more, also about things the codes do not cover.';

// The judges are asked for preset codes when reasons are asked and some category
// has reason presets (the same rule as campaign_config.llm_asks_presets).
function llmAsksPresets(categories) {
    return reasonsAsked() &&
        categories.some((category) => Array.isArray(category.reason_presets) && category.reason_presets.length > 0);
}

// The lines listing a category's presets in the prompt: the code, its label when
// it differs, and its group.
function presetPromptLines(category) {
    return (category.reason_presets || []).map((preset) => {
        const code = preset.code || preset.label;
        const label = preset.label && preset.label !== code ? ` (${preset.label})` : "";
        const group = preset.group ? ` [group ${preset.group}]` : "";
        return `   - ${code}${label}${group}`;
    });
}

// The default llm_eval prompt with {error_list} filled from the current span
// categories, or null when there are no categories.
function buildDefaultPrompt() {
    const annotationSpanCategories = getAnnotationSpanCategories();
    if (annotationSpanCategories.length == 0) {
        return null;
    }
    const withPresets = llmAsksPresets(annotationSpanCategories);
    const errorList = [];
    annotationSpanCategories.forEach((category, idx) => {
        errorList.push(`${idx}: ${category.name} (${category.description})`);
        if (withPresets) errorList.push(...presetPromptLines(category));
    });
    if (withPresets) errorList.push("", PRESET_CODES_PROMPT);
    return window.default_prompts.llm_eval.replace(/{error_list}/g, errorList.join("\n"));
}

// Shows the default prompt as the grey placeholder of the empty prompt template.
function updatePromptPlaceholder() {
    if (mode != "llm_eval" || !window.default_prompts) return;
    $("#prompt-template").attr("placeholder", buildDefaultPrompt() || "");
}

function prefillPrompt() {
    const prompt = buildDefaultPrompt();

    if (prompt === null) {
        alert("Please add at least one annotation span category.");
        return;
    }

    // asks before overwriting text: the prompt template, and an edited follow-up prompt
    const followUp = $("#extra-fields-prompt-template");
    const followUpEdited = followUp.length > 0 && followUp.data("autoGenerated") === false && followUp.val().trim() !== "";
    const overwritten = [];
    if ($("#prompt-template").val().length > 0) overwritten.push("the prompt template");
    if (followUpEdited) overwritten.push("the edited follow-up prompt");
    if (overwritten.length > 0 && !confirm(`Overwrite ${overwritten.join(" and ")} with the default?`)) {
        return;
    }
    $("#prompt-template").val(prompt);
    promptIsUpToDate();
    if (followUpEdited) {
        updateExtraFieldsPromptEditor(true);  // the server's default for the current extra fields
    }
}

// Keeps the placeholder in step with the categories (added, removed or edited rows)
// and lets Tab accept the grey text in an empty prompt template.
function initPromptHelp() {
    if (mode != "llm_eval") return;
    const container = document.getElementById("annotation-span-categories");
    if (container) {
        // preset rows are added and removed inside the category elements
        const update = () => {
            updatePromptPlaceholder();
            updatePromptWarning();
        };
        new MutationObserver(update).observe(container, { childList: true, subtree: true });
        $(container).on("input", update);
    }
    $("#annotateReason").on("change", updatePromptPlaceholder);
    $("#prompt-template").on("keydown", function (event) {
        if (event.key !== "Tab" || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return;
        const prompt = buildDefaultPrompt();
        if ($(this).val().length === 0 && prompt !== null) {
            event.preventDefault();
            $(this).val(prompt);
            promptIsUpToDate();
        }
    });
    $("#prompt-template").on("input", updatePromptWarning);
    $("#annotationOverlapAllowed").on("change", updatePromptWarning);
    updatePromptPlaceholder();
    updatePromptWarning();
}

// Prompt warnings: each prompt remembers what it was written for (the span
// categories, by index, for the prompt template; the labels of the extra
// fields for the follow-up prompt) and warns when that changed since.

// The categories (name by index) the prompt template was written for. It is
// set by "Use default", by Tab and by loading a config, not by typing; while
// the prompt is empty it follows the categories.
let promptWrittenFor = [];
// The labels of the extra fields the follow-up prompt was written for.
let followUpWrittenFor = [];

function categoryNames() {
    return getAnnotationSpanCategories().map((category) => (category.name || "").trim());
}

function extraFieldLabels() {
    const fields = getExtraFieldsConfig();
    return [
        ...fields.flags,
        ...fields.options.map((option) => option.label),
        ...fields.sliders.map((slider) => slider.label),
        ...fields.textFields,
        ...fields.textLists.map((list) => list.label),
    ].map((label) => label.trim());
}

// What changed from `before` to `now`, as "added ...", "removed ..." and, with
// `ordered`, "moved ..." (a name at another index).
function listChanges(before, now, ordered) {
    const quoted = (names) => names.map((name) => `"${name}"`).join(", ");
    const added = now.filter((name) => !before.includes(name));
    const removed = before.filter((name) => !now.includes(name));
    const moved = ordered ? now.filter((name, i) => before.includes(name) && before.indexOf(name) !== i) : [];
    const parts = [];
    if (added.length) parts.push(`added ${quoted(added)}`);
    if (removed.length) parts.push(`removed ${quoted(removed)}`);
    if (moved.length) parts.push(`moved ${quoted(moved)}`);
    return parts;
}

// Shows `text` in a warning line (hidden for null), with the "up to date" link or without.
function setPromptWarning(warning, text, withLink) {
    warning.find(".prompt-warning-text").text(text || "");
    warning.find(".prompt-up-to-date").toggle(Boolean(withLink));
    warning.toggle(text !== null);
}

// The prompt template asks for annotations that do not overlap while the form allows overlapping ones.
function overlapWarning() {
    if (!$("#annotationOverlapAllowed").is(":checked")) return null;
    if (!/not overlap/i.test($("#prompt-template").val() || "")) return null;
    return 'Overlapping annotations are allowed, but the prompt says they must not overlap. Edit that sentence in the prompt.';
}

function updatePromptWarning() {
    const warning = $("#prompt-warning");
    if (warning.length === 0) return;
    const now = categoryNames();
    if (($("#prompt-template").val() || "").trim() === "") {
        promptWrittenFor = now;
        setPromptWarning(warning, now.length > 0 ? "The prompt is empty. Press Tab to accept the grey text or click Use default." : null, false);
        return;
    }
    const overlap = overlapWarning();
    if (JSON.stringify(now) === JSON.stringify(promptWrittenFor)) {
        setPromptWarning(warning, overlap, false);
        return;
    }
    const parts = listChanges(promptWrittenFor, now, true);
    setPromptWarning(warning, `The categories changed after this prompt was written${parts.length ? ": " + parts.join("; ") : ""}. `
        + "Update the prompt or click Use default." + (overlap ? " " + overlap : ""), true);
}

// The prompt template fits the current categories.
function promptIsUpToDate() {
    promptWrittenFor = categoryNames();
    updatePromptWarning();
}

$(document).on("click", "#prompt-warning .prompt-up-to-date", function (event) {
    event.preventDefault();
    promptIsUpToDate();
});


function runLLMCampaign(campaignId) {
    $(`#run-button-${campaignId}`).hide();
    $(`#stop-button-${campaignId}`).show();
    setCampaignStatus(campaignId, "running");
    $("#log-area").text("");

    $.post({
        url: `${url_prefix}/${mode}/run`,
        contentType: 'application/json',
        data: JSON.stringify({
            campaignId: campaignId
        }),
        success: function (response) {
            if (response.success !== true) {
                alert(response.error);
                $("#log-area").text(JSON.stringify(response.error));
                console.log(JSON.stringify(response));

                setCampaignStatus(campaignId, "idle");
                $(`#run-button-${campaignId}`).show();
                $(`#stop-button-${campaignId}`).hide();
            } else {
                console.log(response);
                startLLMCampaignPolling(campaignId);
            }
        }
    });
}

// Make a config that was just saved known to the form: the overwrite check, the preset list and the name suggestions.
function registerSavedConfig(filename, config) {
    window.configs = window.configs || {};
    window.configs[filename] = config;

    const crowdsourcing = $("#crowdsourcingConfig");
    if (crowdsourcing.length && crowdsourcing.find("option").filter((i, opt) => opt.value === filename).length === 0) {
        crowdsourcing.append($("<option>").val(filename).text(filename));
    }
    // an LLM form puts it into the group of LLM configs (the select itself in the LLM generation form)
    const llm = $("#llmConfig");
    const value = `llm:${filename}`;
    if (llm.length && llm.find("option").filter((i, opt) => opt.value === value).length === 0) {
        const group = $("#llmConfigGroup");
        (group.length ? group : llm).append($("<option>").val(value).text(filename));
    }
    const datalist = $("#datalistOptions");
    const suggestion = filename.split(".")[0];
    if (datalist.length && datalist.find("option").filter((i, opt) => opt.value === suggestion).length === 0) {
        datalist.append($("<option>").val(suggestion).text(filename));
    }
}

function saveConfig(mode) {
    const filename = $("#config-save-filename").val() + ".yaml";
    const config = gatherConfig();

    if (filename in window.configs) {
        if (!confirm(`The configuration with the name ${filename} already exists. Do you want to overwrite it?`)) {
            return;
        }
    }
    $.post({
        url: `${url_prefix}/save_config`,
        contentType: 'application/json', // Specify JSON content type
        data: JSON.stringify({
            mode: mode,
            filename: filename,
            config: config,
            baseConfig: selectedBaseConfig()
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
            } else {
                registerSavedConfig(filename, response.config || config);
                showConfigWarnings(response);
                // change color of the button save-cfg-submit to green for a second with the label "Saved!", then back to normal
                $("#save-cfg-submit").removeClass("btn-primary").addClass("btn-success").text("Saved!");
                setTimeout(function () {
                    $('#save-cfg-modal').modal('hide');
                    $("#save-cfg-submit").removeClass("btn-success").addClass("btn-primary").text("Save");
                }, 1500);
            }
        }
    });

}

function saveGenerationOutputs(campaignId) {
    modelName = $("#save-generations-model-name").val();

    $.post({
        url: `${url_prefix}/save_generation_outputs`,
        contentType: 'application/json', // Specify JSON content type
        data: JSON.stringify({
            campaignId: campaignId,
            modelName: modelName
        }),
        success: function (response) {
            console.log(response);

            if (response.success !== true) {
                alert(response.error);
            } else {
                // change color of the button save-cfg-submit to green for a second with the label "Saved!", then back to normal
                $("#save-generations-submit").removeClass("btn-primary").addClass("btn-success").text("Saved!");
                setTimeout(function () {
                    $('#save-generations-modal').modal('hide');
                    $("#save-generations-submit").removeClass("btn-success").addClass("btn-primary").text("Save");
                }, 1500);
            }
        }
    });
}

function setCampaignStatus(campaignId, status) {
    $(`#metadata-status-${campaignId}`).html(status);
    $(`#metadata-status-${campaignId}`).removeClass("bg-idle bg-running bg-finished bg-error");
    $(`#metadata-status-${campaignId}`).addClass(`bg-${status}`);
}

function showProgress(campaignId, finished_examples, total_examples) {
    const progress = total_examples > 0 ? Math.round((finished_examples / total_examples) * 100) : 0;
    $(`#llm-progress-bar-${campaignId}`).css("width", `${progress}%`);
    $(`#llm-progress-bar-${campaignId}`).attr("aria-valuenow", progress);
    $(`#metadata-example-cnt-${campaignId}`).html(`${finished_examples} / ${total_examples}`);
}

function finalizeCampaign(campaignId) {
    setCampaignStatus(campaignId, "finished");
    $(`#run-button-${campaignId}`).hide();
    $(`#stop-button-${campaignId}`).hide();
    $(`#download-button-${campaignId}`).show();

    if (window.mode == "llm_gen") {
        $("#save-generations-button").show();
    }

}

// The run continues on the server; its progress is read from a status route every few seconds.
const LLM_STATUS_POLL_MS = 3000;
const llmStatusPollers = {};

function startLLMCampaignPolling(campaignId) {
    if (llmStatusPollers[campaignId] !== undefined) {
        return;
    }
    llmStatusPollers[campaignId] = setInterval(() => pollLLMCampaignStatus(campaignId), LLM_STATUS_POLL_MS);
}

function stopLLMCampaignPolling(campaignId) {
    clearInterval(llmStatusPollers[campaignId]);
    delete llmStatusPollers[campaignId];
}

// Shows one finished example in its row of the detail page (the rows exist only on that page).
function showResult(example) {
    const rowId = `${example.dataset}-${example.split}-${example.setup_id}-${example.example_idx}-${example.annotator_group}`;
    $(`#annotPre${CSS.escape(rowId)}`).text(example.record);
    $(`#annotCard${CSS.escape(rowId)}`).show();
    $(`#clearOutput${CSS.escape(rowId)}`).show();
    $(`#statusBtn${CSS.escape(rowId)}`).removeClass("bg-free").addClass("bg-finished").text("finished");
    const problems = example.problems || [];
    const mark = $(`#problems${CSS.escape(rowId)}`);
    mark.find(".problems-count").text(problems.length);
    mark.attr("title", problems.join("\n")).toggle(problems.length > 0);
}

function pollLLMCampaignStatus(campaignId) {
    // the detail page tells the server how many results it already shows and gets only the new ones
    const query = window.llm_results_seen !== undefined ? `?seen=${window.llm_results_seen}` : "";

    $.get({
        url: `${url_prefix}/llm_campaign/status/${campaignId}${query}`,
        success: function (response) {
            if (response.success !== true) {
                console.log(JSON.stringify(response));
                stopLLMCampaignPolling(campaignId);
                return;
            }
            showProgress(campaignId, response.finished, response.total);

            if (response.results !== undefined) {
                response.results.forEach(showResult);
                window.llm_results_seen = response.seen;
            }

            if (response.status === "running") {
                return;
            }
            stopLLMCampaignPolling(campaignId);

            if (response.status === "finished") {
                finalizeCampaign(campaignId);
            } else {
                setCampaignStatus(campaignId, "idle");
                $(`#run-button-${campaignId}`).show();
                $(`#stop-button-${campaignId}`).hide();
            }

            if (response.error) {
                $("#log-area").text(response.error);
                alert(response.error);
            }
        }
    });
}


function updateCampaignConfig(campaignId) {
    // collect values of all .campaign-metadata textareas, for each input also extract the key in `data-key`
    var config = {};
    $(`.campaign-metadata-${campaignId}`).each(function () {
        const key = $(this).data("key");
        const value = $(this).val();
        config[key] = value;
    });

    $.post({
        url: `${url_prefix}/llm_campaign/update_metadata`,
        contentType: 'application/json',
        data: JSON.stringify({
            campaignId: campaignId,
            config: config
        }),
        success: function (response) {
            console.log(response);
            if (response.success !== true) {
                alert(response.error);
                return;
            }
            showConfigWarnings(response);
            $(".update-config-btn").removeClass("btn-danger").addClass("btn-success").text("Saved!");

            setTimeout(function () {
                $(`#config-modal-${campaignId}`).modal('hide');
                $(".update-config-btn").removeClass("btn-success").addClass("btn-danger").text("Update configuration");
            }, 1500);

        }
    });
}

function fillSkipFields(skip) {
    $("#skipAllowed").prop("checked", !!skip);
    $("#skipLabel").val(skip?.label || "");
    $("#skipReason").prop("checked", skip?.reason === true);
    $("#skipReasonLabel").val(skip?.reason_label || "");
    $("#skip-fields").toggle(!!skip);
}

function updateCrowdsourcingConfig() {
    const crowdsourcingConfig = $('#crowdsourcingConfig').val();

    if (crowdsourcingConfig === "[None]") {
        annotatorInstructionsMDE.value("");
        // $("#annotatorPrompt").val("");
        finalMessageMDE.value("");
        $("#examplesPerBatch").val("");
        $("#annotatorsPerExample").val("");
        $("#idleTime").val("");
        $("#annotationOverlapAllowed").prop("checked", false);
        $("#annotateReason").prop("checked", false);
        $("#showRealIds").prop("checked", false);
        $("#outputFormat").val("plain");
        $("#citationDisplay").val("");
        $("#annotationView").val("rendered");
        $("#viewSwitch").val("readonly");
        $("#annotation-span-categories").empty();
        setPresetsSwitch(false);
        $("#flags").empty();
        $("#options").empty();
        $("#sliders").empty();
        $("#textFields").empty();
        fillTextLists([]);
        fillSkipFields(undefined);
        return;
    }
    const cfg = window.configs[crowdsourcingConfig];
    fillSkipFields(cfg.skip);

    const annotatorInstructions = cfg.annotator_instructions;
    const finalMessage = cfg.final_message;
    const examplesPerBatch = cfg.examples_per_batch;
    const annotatorsPerExample = cfg.annotators_per_example;
    const idleTime = cfg.idle_time;
    const annotationGranularity = cfg.annotation_granularity;
    const annotationOverlapAllowed = cfg.annotation_overlap_allowed;
    const annotateReason = cfg.annotate_reason;
    const service = cfg.service;
    const sortOrder = cfg.sort_order;
    const annotationSpanCategories = cfg.annotation_span_categories;
    const flags = cfg.flags;
    const options = cfg.options;
    const sliders = cfg.sliders;
    const textFields = cfg.text_fields;

    annotatorInstructionsMDE.value(annotatorInstructions);
    // $("#annotatorPrompt").val(annotatorPrompt);
    finalMessageMDE.value(finalMessage);
    $("#examplesPerBatch").val(examplesPerBatch);
    $("#annotatorsPerExample").val(annotatorsPerExample);
    $("#idleTime").val(idleTime);
    $("#annotationGranularity").val(annotationGranularity);
    $("#annotationOverlapAllowed").prop("checked", annotationOverlapAllowed);
    $("#annotateReason").prop("checked", annotateReason);
    $("#showRealIds").prop("checked", cfg.pseudonymize_annotators === false);
    $("#service").val(service);
    $("#sortOrder").val(sortOrder);
    $("#batchOrder").val(cfg.batch_order ?? "random");
    $("#saveMode").val(cfg.save_mode ?? "batch");
    $("#outputFormat").val(cfg.output_format ?? "plain");
    $("#citationDisplay").val(cfg.citation_display ?? "");
    $("#annotationView").val(cfg.annotation_view ?? "rendered");
    $("#viewSwitch").val(cfg.view_switch ?? "readonly");
    $("#annotation-span-categories").empty();
    setPresetsSwitch(false);

    annotationSpanCategories.forEach((annotationSpanCategory) => {
        addAnnotationSpanCategory(annotationSpanCategory.name, annotationSpanCategory.description, annotationSpanCategory.color, annotationSpanCategory);
    });
    $("#flags").empty();

    if (flags !== undefined) {
        flags.forEach((flag) => {
            const newFlag = createFlagElem(flag);
            $("#flags").append(newFlag);
        });
    }

    $("#options").empty();

    if (options !== undefined) {
        options.forEach((option) => {
            const newOption = createOptionElem(option.label, option.values.join(", "));
            $("#options").append(newOption);
        });
    }

    $("#sliders").empty();

    if (sliders !== undefined) {
        sliders.forEach((slider) => {
            const newSlider = createSliderElem(slider.label, slider.min, slider.max, slider.step);
            $("#sliders").append(newSlider);
        });
    }

    $("#textFields").empty();

    if (textFields !== undefined) {
        textFields.forEach((textField) => {
            const newTextField = createTextFieldElem(textField);
            $("#textFields").append(newTextField);
        });
    }

    fillTextLists(cfg.text_lists);
}



function updateLLMMetricConfig() {
    const preset = selectedPreset();
    $("#presetNotice").empty().hide();
    importedHumanConfig = {};

    if (preset === null) {
        $("#model-name").val("");
        setModelNames([]);
        $("#prompt-template").val("");
        $("#system-message").val("");
        updatePromptWarning();
        $("#api-url").val("");
        $("#model-arguments").empty();
        $("#annotation-span-categories").empty();
        setPresetsSwitch(false);
        $("#extra-arguments").empty();
        $("#annotationOverlapAllowed").prop("checked", false);
        setInputPartsChoice(null);
        updatePromptPlaceholder();
        if (mode == "llm_eval") {
            fillExtraFields({});
        }

        // Reset annotation field checkboxes to default values for llm_eval mode
        if (mode == "llm_eval") {
            $("#annotateReason").prop("checked", true);  // Default: checked
            $("#annotation-field-occurrence").prop("checked", false);  // Default: unchecked
            updateReasonControls();
        }
        return;
    }
    if (preset.kind === "human") {
        importHumanConfig(preset.name);
        return;
    }
    fillLLMForm(window.configs[preset.name], false);
}

function fillLLMForm(cfg, partial) {
    // fills the form from a config; with `partial`, a field the config does not have is left as it is
    const has = (key) => !partial || cfg[key] !== undefined;

    // Supporting a deprecated `type` field
    const api_provider = cfg.api_provider || cfg.type;
    const prompt_strat = cfg.prompt_strat;
    const model_name = cfg.model;
    const prompt_template = cfg.prompt_template;
    const system_msg = cfg.system_msg;
    const annotation_overlap_allowed = cfg.annotation_overlap_allowed;
    const api_url = cfg.api_url;
    const model_args = cfg.model_args;
    const extra_args = cfg.extra_args;

    // for metric, we need to select the appropriate one from the values in the select box
    if (has("api_provider") || has("type")) $("#api-provider").val(api_provider);
    if (has("prompt_strat")) $("#prompt-strat").val(prompt_strat);
    if (mode === "llm_eval" && has("models")) {
        setModelNames(cfg.models || []);
        showRepeatedModels();
    }
    if (mode !== "llm_eval" && has("model")) $("#model-name").val(model_name);
    if (has("prompt_template")) $("#prompt-template").val(prompt_template);
    if (has("system_msg")) $("#system-message").val(system_msg);
    if (has("annotation_overlap_allowed")) $("#annotationOverlapAllowed").prop("checked", annotation_overlap_allowed);
    if (has("api_url")) $("#api-url").val(api_url);
    if (has("input_parts")) setInputPartsChoice(Array.isArray(cfg.input_parts) ? cfg.input_parts : null);
    if (mode === "llm_eval" && has("additional_context_sources")) setContextSources(cfg.additional_context_sources || []);
    if (has("model_args")) $("#model-arguments").empty();
    // a partial fill (config import) merges into the extra arguments instead of replacing them
    if (has("extra_args") && !partial) $("#extra-arguments").empty();

    $.each(model_args || {}, function (key, value) {
        const newArg = createArgElem(key, value);
        $("#model-arguments").append(newArg);
    });

    // Track which annotation field checkboxes were explicitly set
    let withReasonSet = false;
    let withOccurrenceSet = false;

    $.each(extra_args || {}, function (key, value) {
        // Handle special annotation field checkboxes for llm_eval mode
        if (mode == "llm_eval" && (key === "with_reason" || key === "with_occurence_index")) {
            if (key === "with_reason") {
                $("#annotateReason").prop("checked", value);
                withReasonSet = true;
            } else if (key === "with_occurence_index") {
                $("#annotation-field-occurrence").prop("checked", value);
                withOccurrenceSet = true;
            }
        } else {
            // Add other extra arguments as usual; a merged key replaces the row that has it
            const newArg = createArgElem(key, value);
            const existing = $("#extra-arguments").children().filter(function () {
                return $(this).find("input[name='argName']").val() === key;
            });
            if (partial && existing.length > 0) {
                existing.first().replaceWith(newArg);
                existing.slice(1).remove();
            } else {
                $("#extra-arguments").append(newArg);
            }
        }
    });

    // Set default values for annotation field checkboxes if they weren't explicitly set
    if (mode == "llm_eval" && !partial) {
        if (!withReasonSet) {
            $("#annotateReason").prop("checked", true);  // Default: checked
        }
        if (!withOccurrenceSet) {
            $("#annotation-field-occurrence").prop("checked", false);  // Default: unchecked
        }
    }

    if (mode == "llm_eval") {
        const annotationSpanCategories = cfg.annotation_span_categories || [];
        const annotation_granularity = cfg.annotation_granularity || "words";
        if (has("annotation_span_categories")) {
            $("#annotation-span-categories").empty();
            setPresetsSwitch(false);  // a loaded category with presets switches it on again
        }
        if (has("annotation_granularity")) $("#annotationGranularity").val(annotation_granularity);
        if (has("span_matching")) $("#spanMatching").val(cfg.span_matching || "exact");

        annotationSpanCategories.forEach((annotationSpanCategory) => {
            addAnnotationSpanCategory(annotationSpanCategory.name, annotationSpanCategory.description, annotationSpanCategory.color, annotationSpanCategory);
        });
        fillExtraFields(cfg, partial);
    }
    if (mode == "llm_gen") {
        const start_with = cfg.start_with;
        $("#start-with").val(start_with);
    }

    updateReasonControls();  // the reason checkbox may have changed without its change event
    updatePromptPlaceholder();
    if (has("prompt_template")) {
        promptIsUpToDate();  // a loaded prompt was written for the loaded categories
    } else {
        updatePromptWarning();
    }
    updateInputPartsWarning();  // the prompt may have changed without its input event
    scheduleOpenRouterValidation();
    if (advancedSettingsUsed(cfg)) openAdvancedSettings();
}

// Whether a config sets something of the Advanced settings block to other than its default.
function advancedSettingsUsed(cfg) {
    const filled = (value) => value !== undefined && value !== null && String(value).trim() !== "";
    const extra = Object.keys(cfg.extra_args || {}).filter((key) => key !== "with_reason" && key !== "with_occurence_index");
    return (filled(cfg.prompt_strat) && cfg.prompt_strat !== "default")
        || (filled(cfg.annotation_granularity) && cfg.annotation_granularity !== "words")
        || (filled(cfg.span_matching) && cfg.span_matching !== "exact")
        || (cfg.extra_args || {}).with_occurence_index === true
        || filled(cfg.api_url)
        || Object.keys(cfg.model_args || {}).length > 0
        || extra.length > 0
        || filled(cfg.start_with);
}

// Opens the Advanced settings block; it never closes by itself.
function openAdvancedSettings() {
    const block = document.getElementById("advanced-settings");
    if (!block || block.classList.contains("show")) return;
    bootstrap.Collapse.getOrCreateInstance(block, { toggle: false }).show();
}

// A human annotation (crowdsourcing) config picked in the LLM evaluation form: the
// server gives the part an LLM campaign can use, which fills the form and is kept
// as the base config. What was left out is listed below the preset list.
function importHumanConfig(name) {
    const notice = $("#presetNotice");
    $.ajax({
        type: "POST",
        url: `${url_prefix}/llm_eval/import_crowdsourcing_config`,
        contentType: "application/json",
        data: JSON.stringify({ name: name }),
        success: function (response) {
            if (!response.success) {
                notice.append($("<div>").addClass("alert alert-danger").css("white-space", "pre-wrap").text(response.error));
                notice.show();
                return;
            }
            importedHumanConfig = response.config;
            fillLLMForm(JSON.parse(JSON.stringify(response.config)), true);
            const lines = [];
            if (response.left_out.length > 0) {
                lines.push("Not imported:");
                response.left_out.forEach(line => lines.push("- " + line));
            }
            if (response.warnings.length > 0) {
                lines.push("Warnings:");
                response.warnings.forEach(line => lines.push("- " + line));
            }
            if (lines.length > 0) {
                notice.append($("<div>").addClass("alert alert-warning").css("white-space", "pre-wrap").text(lines.join("\n")));
                notice.show();
            }
        },
        error: function (xhr) {
            notice.append($("<div>").addClass("alert alert-danger").text("Import failed: " + xhr.statusText));
            notice.show();
        },
    });
}

// Extra fields of an LLM evaluation campaign (flags, options, sliders, text fields, text lists)

function getExtraFieldsConfig() {
    // rows that are still empty are left out
    const filled = (text) => text && text.trim() !== "";
    return {
        flags: getKeys($("#flags")).filter(filled),
        options: getOptions()
            .map(option => ({ label: option.label, values: option.values.filter(filled) }))
            .filter(option => filled(option.label) && option.values.length > 0),
        sliders: getSliders().filter(slider => filled(slider.label)),
        textFields: getKeys($("#textFields")).filter(filled),
        textLists: getTextLists(),
    };
}

function fillExtraFields(cfg, partial = false) {
    $("#flags").empty();
    $("#options").empty();
    $("#sliders").empty();
    $("#textFields").empty();
    (cfg.flags || []).forEach(flag => $("#flags").append(createFlagElem(flag)));
    (cfg.options || []).forEach(option => $("#options").append(createOptionElem(option.label, option.values.join(", "))));
    (cfg.sliders || []).forEach(slider => $("#sliders").append(createSliderElem(slider.label, slider.min, slider.max, slider.step)));
    (cfg.text_fields || []).forEach(field => $("#textFields").append(createTextFieldElem(field)));
    fillTextLists(cfg.text_lists);

    const editor = $("#extra-fields-prompt-template");
    // a partial fill (config import) without a follow-up prompt keeps the one the user edited
    const keepEdited = partial && !cfg.extra_fields_prompt_template && editor.data("autoGenerated") === false;
    if (!keepEdited) {
        editor.data("autoGenerated", !cfg.extra_fields_prompt_template);
        editor.val(cfg.extra_fields_prompt_template || "");
        followUpWrittenFor = extraFieldLabels();  // a loaded prompt was written for the loaded fields
    }
    updateExtraFieldsPromptEditor(!keepEdited && !cfg.extra_fields_prompt_template);
}

let extraFieldsPromptRequest = 0;

function updateExtraFieldsPromptEditor(forceOverwrite = false) {
    // shows the editor when an extra field is set; an unedited prompt is refreshed from the server
    if (window.mode !== "llm_eval") {
        return;
    }
    const editor = $("#extra-fields-prompt-template");
    const request = ++extraFieldsPromptRequest;
    const payload = { ...getExtraFieldsConfig(), promptStrat: $("#prompt-strat").val() };
    const labels = extraFieldLabels();

    $.post({
        url: `${url_prefix}/llm_eval/extra_fields_prompt`,
        contentType: "application/json",
        data: JSON.stringify(payload),
        success: function (response) {
            if (request !== extraFieldsPromptRequest) {
                return; // a newer request is on its way
            }
            $("#extra-fields-prompt-editor").toggle(response.enabled);
            if (!response.enabled) {
                editor.val("");
                editor.data("autoGenerated", true);
            } else if (forceOverwrite || !editor.val().trim() || editor.data("autoGenerated") !== false) {
                editor.val(response.prompt);
                editor.data("autoGenerated", true);
                followUpWrittenFor = labels;
            }
            updateExtraFieldsPromptWarning();
        },
    });
}

// Only an edited follow-up prompt is warned about: an unedited one is refreshed by the server.
function updateExtraFieldsPromptWarning() {
    const editor = $("#extra-fields-prompt-template");
    const warning = $("#extra-fields-prompt-warning");
    const now = extraFieldLabels();
    const same = JSON.stringify([...now].sort()) === JSON.stringify([...followUpWrittenFor].sort());
    if (editor.data("autoGenerated") !== false || same) {
        setPromptWarning(warning, null);
        return;
    }
    const parts = listChanges(followUpWrittenFor, now, false);
    setPromptWarning(warning, `The extra fields changed after this prompt was written${parts.length ? ": " + parts.join("; ") : ""}. `
        + "Update the prompt or click Use default.", true);
}

$(document).on("click", "#extra-fields-prompt-warning .prompt-up-to-date", function (event) {
    event.preventDefault();
    followUpWrittenFor = extraFieldLabels();
    updateExtraFieldsPromptWarning();
});

$(document).on("input", "#extra-fields-prompt-template", function () {
    $(this).data("autoGenerated", false);
    updateExtraFieldsPromptWarning();
});

$(document).on("input change", "#flags input, #options input, #sliders input, #textFields input, #textLists input", function () {
    updateExtraFieldsPromptEditor();
});

$(document).on("change", "#prompt-strat", function () {
    updateExtraFieldsPromptEditor();
});

// Input parts: the named parts of the selected datasets that the prompt gets as {data} (`input_parts`).
// The choice is null (every part) or a list of names; it is kept while no dataset with parts is selected,
// so that a loaded config keeps it when saved again.
let inputPartsChoice = null;

// The selected datasets (in the table of selected combinations), each once.
function selectedDatasetIds() {
    const ids = [];
    $("#selectedDatasetsContent tr").each(function () {
        const id = $(this).find("td:eq(0)").text();
        if (id && !ids.includes(id)) ids.push(id);
    });
    return ids;
}

function datasetPartNames(datasetId) {
    const dataset = (window.datasets || {})[datasetId];
    return (dataset && Array.isArray(dataset.part_names)) ? dataset.part_names : [];
}

// The part names of the selected datasets, in the order they first appear.
function selectedPartNames() {
    const names = [];
    selectedDatasetIds().forEach((id) => {
        datasetPartNames(id).forEach((name) => {
            if (!names.includes(name)) names.push(name);
        });
    });
    return names;
}

function setInputPartsChoice(choice) {
    inputPartsChoice = Array.isArray(choice) && choice.length > 0 ? choice.slice() : null;
    renderInputParts();
}

// One checkbox per part of the selected datasets; the row is hidden when they have none.
function renderInputParts() {
    const container = $("#input-parts");
    if (container.length === 0) return;
    const names = selectedPartNames();
    container.empty();
    names.forEach((name, i) => {
        const id = `input-part-${i}`;
        const ticked = inputPartsChoice === null || inputPartsChoice.includes(name);
        const box = $('<input class="form-check-input input-part" type="checkbox">').attr("id", id).val(name).prop("checked", ticked);
        const label = $('<label class="form-check-label">').attr("for", id).text(name);
        container.append($('<div class="form-check form-check-inline">').append(box, label));
    });
    $("#input-parts-row").toggle(names.length > 0);
    updateInputPartsWarning();
    updatePromptInputsSummary();
}

// A box was (un)ticked: the ticked parts become the choice (null when all are), at least one stays ticked.
function onInputPartChange() {
    const boxes = $("#input-parts .input-part");
    const ticked = boxes.filter(":checked").map(function () { return $(this).val(); }).get();
    if (ticked.length === 0) {
        $(this).prop("checked", true);
        alert("At least one input part must stay ticked.");
        return;
    }
    inputPartsChoice = ticked.length === boxes.length ? null : ticked;
    updateInputPartsWarning();
    updatePromptInputsSummary();
}

// The names used as {parts[name]} in a prompt.
function promptPartNames(prompt) {
    const names = [];
    for (const match of (prompt || "").matchAll(/\{parts\[([^\[\]{}]*)\]\}/g)) {
        if (!names.includes(match[1])) names.push(match[1]);
    }
    return names;
}

// What the form can see to be wrong with the parts: a {parts[name]} that a selected dataset does not have,
// chosen parts that no selected dataset has. Empty when fine or when no dataset is selected.
function inputPartsProblems() {
    const datasets = selectedDatasetIds();
    if (datasets.length === 0) return [];
    const problems = [];
    promptPartNames($("#prompt-template").val()).forEach((name) => {
        const missing = datasets.filter((id) => !datasetPartNames(id).includes(name));
        if (missing.length > 0) {
            problems.push(`{parts[${name}]}: no part "${name}" in ${missing.join(", ")}; its examples will fail.`);
        }
    });
    const names = selectedPartNames();
    if (inputPartsChoice !== null && names.length > 0 && !inputPartsChoice.some((name) => names.includes(name))) {
        problems.push(`The chosen input parts (${inputPartsChoice.join(", ")}) are not parts of the selected datasets.`);
    }
    return problems;
}

function updateInputPartsWarning() {
    const warning = $("#input-parts-warning");
    if (warning.length === 0) return;
    const problems = inputPartsProblems();
    warning.empty();
    problems.forEach((problem) => warning.append($("<div>").text(problem)));
    warning.toggle(problems.length > 0);
}

function initInputParts() {
    if ($("#input-parts").length === 0) return;
    $(document).on("change", "#input-parts .input-part", onInputPartChange);
    $("#prompt-template").on("input", updateInputPartsWarning);
    const selected = document.getElementById("selectedDatasetsContent");
    if (selected) {
        // rows are replaced when the selection changes and removed by their delete buttons
        new MutationObserver(renderInputParts).observe(selected, { childList: true, subtree: true });
    }
    renderInputParts();
}

// Other outputs in the prompt: the same example's output of another setup as {context[name]}
// (`additional_context_sources`, rows {field, setup_id, description}).

// The outputs (setups) of the selected datasets, each once, for the output selects.
function selectedDatasetSetups() {
    const datasets = selectedDatasetIds();
    const setups = [];
    (window.available_data || []).forEach((row) => {
        if (datasets.includes(row.dataset) && !setups.includes(row.setup_id)) setups.push(row.setup_id);
    });
    return setups;
}

function contextSourceRow(source) {
    const setups = selectedDatasetSetups();
    const setupId = source.setup_id || "";
    if (setupId && !setups.includes(setupId)) setups.push(setupId);
    const select = $('<select class="form-select form-select-sm context-setup">');
    select.append($("<option>").val("").text("(output)"));
    setups.forEach((id) => select.append($("<option>").val(id).text(id)));
    select.val(setupId);
    const name = $('<input type="text" class="form-control form-control-sm context-field" placeholder="name">')
        .val(source.field || "");
    const description = $('<input type="text" class="form-control form-control-sm context-description" placeholder="description (optional)">')
        .val(source.description || "");
    const placeholder = $('<code class="context-placeholder small text-nowrap">');
    const remove = $('<button type="button" class="btn btn-sm btn-outline-danger context-remove" title="Remove">')
        .append('<i class="fa fa-trash"></i>');
    const row = $('<div class="d-flex gap-2 align-items-center mb-1 context-source">').append(
        $('<div style="width: 9rem;">').append(name),
        $('<div style="width: 14rem;">').append(select),
        $('<div class="flex-grow-1" style="min-width: 12rem;">').append(description),
        placeholder,
        remove,
    );
    return row;
}

function getContextSources() {
    const sources = [];
    $("#context-sources .context-source").each(function () {
        const field = ($(this).find(".context-field").val() || "").trim();
        const setupId = $(this).find(".context-setup").val() || "";
        const description = ($(this).find(".context-description").val() || "").trim();
        if (field || setupId) sources.push({ field: field, setupId: setupId, description: description });
    });
    return sources;
}

function setContextSources(sources) {
    const container = $("#context-sources");
    if (container.length === 0) return;
    container.empty();
    (Array.isArray(sources) ? sources : []).forEach((source) => container.append(contextSourceRow(source || {})));
    updateContextSources();
}

// The rows' selects follow the selected datasets; their placeholders and the warning follow the rows.
function refreshContextSetupOptions() {
    const rows = getContextSources().map((s) => ({ field: s.field, setup_id: s.setupId, description: s.description }));
    if (rows.length > 0) setContextSources(rows);
}

// The names used as {context[name]} in a prompt.
function promptContextNames(prompt) {
    const names = [];
    for (const match of (prompt || "").matchAll(/\{context\[([^\[\]{}]*)\]\}/g)) {
        if (!names.includes(match[1])) names.push(match[1]);
    }
    return names;
}

function contextSourcesProblems() {
    const problems = [];
    const sources = getContextSources();
    const fields = sources.map((s) => s.field);
    sources.forEach((s, i) => {
        if (!s.field) problems.push(`Row ${i + 1}: give a name.`);
        else if (!/^[A-Za-z0-9_-]+$/.test(s.field)) problems.push(`Row ${i + 1}: use only letters, digits, - and _ in the name.`);
        if (!s.setupId) problems.push(`Row ${i + 1}: choose an output.`);
        if (s.field && fields.indexOf(s.field) !== i) problems.push(`The name "${s.field}" is used twice.`);
    });
    const prompt = $("#prompt-template").val() || "";
    promptContextNames(prompt).forEach((name) => {
        if (!fields.includes(name)) problems.push(`{context[${name}]} is in the prompt, but no row has the name "${name}".`);
    });
    sources.forEach((s) => {
        if (s.field && !promptContextNames(prompt).includes(s.field)) {
            problems.push(`"${s.field}" is not used: add {context[${s.field}]} to the prompt.`);
        }
    });
    const evaluated = (typeof gatherSelectedCombinations === "function" ? gatherSelectedCombinations() : [])
        .map((c) => c.setup_id);
    sources.forEach((s) => {
        if (s.setupId && evaluated.includes(s.setupId)) {
            problems.push(`The output "${s.setupId}" is also selected for evaluation; it would be compared with itself.`);
        }
    });
    return problems;
}

function updateContextSources() {
    $("#context-sources .context-source").each(function () {
        const field = ($(this).find(".context-field").val() || "").trim();
        $(this).find(".context-placeholder").text(field ? `{context[${field}]}` : "");
    });
    const warning = $("#context-sources-warning");
    if (warning.length === 0) return;
    const problems = contextSourcesProblems();
    warning.empty();
    problems.forEach((problem) => warning.append($("<div>").text(problem)));
    warning.toggle(problems.length > 0);
    updatePromptInputsSummary();
}

// The line next to the collapsed "Prompt inputs" toggle: what {data} gets and which other outputs are sent.
function updatePromptInputsSummary() {
    const summary = $("#prompt-inputs-summary");
    if (summary.length === 0) return;
    const items = [];
    if (selectedPartNames().length > 0) {
        items.push(`{data}: ${inputPartsChoice === null ? "all parts" : inputPartsChoice.join(", ")}`);
    }
    if ($("#context-sources").length > 0) {
        getContextSources().filter((s) => s.field).forEach((s) => {
            items.push(`{context[${s.field}]} = ${s.setupId || "?"}`);
        });
    }
    summary.text(items.join(" · "));
}

function initContextSources() {
    if ($("#context-sources").length === 0) return;
    $("#add-context-source").on("click", function () {
        $("#context-sources").append(contextSourceRow({}));
        updateContextSources();
    });
    $(document).on("click", "#context-sources .context-remove", function () {
        $(this).closest(".context-source").remove();
        updateContextSources();
    });
    $(document).on("input change", "#context-sources input, #context-sources select", updateContextSources);
    $("#prompt-template").on("input", updateContextSources);
    const selected = document.getElementById("selectedDatasetsContent");
    if (selected) {
        new MutationObserver(refreshContextSetupOptions).observe(selected, { childList: true, subtree: true });
    }
}

$(document).ready(function () {
    initPromptHelp();
    initInputParts();
    initContextSources();
    if ($("#model-names").length && $("#model-names .model-field").length === 0) {
        setModelNames([]);
    }
    // rows are added and deleted by the buttons of utils.js
    if (window.mode === "llm_eval") {
        const observer = new MutationObserver(() => updateExtraFieldsPromptEditor());
        ["flags", "options", "sliders", "textFields", "textLists"].forEach(id => {
            const div = document.getElementById(id);
            if (div) {
                // the choices of a text list are rows inside its card
                observer.observe(div, { childList: true, subtree: id === "textLists" });
            }
        });
    }
});

$("#api-provider").on("change", scheduleOpenRouterValidation);
$("#model-name").on("input", scheduleOpenRouterValidation);
$(document).on("input", "#model-names .model-name-input", onModelsChanged);
