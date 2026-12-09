const datasets = window.datasets;
const url_prefix = window.url_prefix;
const mode = window.mode;

// `extra`: a loaded category; its reason presets fill the preset rows, its other
// keys without a form field are kept on the element and sent back with the form.
function addAnnotationSpanCategory(name, description, customColor, extra) {
    const annotationSpanCategories = $("#annotation-span-categories");

    name = name || "";
    description = description || "";

    const newCategory = createAnnotationSpanCategoryElem(name, description);
    const { name: _name, description: _description, color: _color, reason_presets: presets, ...kept } = extra || {};
    newCategory.data("extra", kept);
    fillCategoryPresets(newCategory, presets);
    annotationSpanCategories.append(newCategory);
    if (presets && presets.length > 0) {
        setPresetsSwitch(true);
    } else {
        showPresets(presetsEnabled());
    }

    const colors = [
        '#9467bd', '#e377c2', '#e7298a', '#d62728',
        '#66a61e', '#1b9e77', '#1f77b4', '#024983',
        '#bcbd22', '#e6ab02', '#ff7f0e', '#d95f02',
        '#8c564b', '#a6761d', '#666666', '#7f7f7f'
    ];
    var elem = $('.color-input').last()[0];

    var hueb = new Huebee(elem, {
        notation: 'hex',
        customColors: colors,
        shades: 0,
        hues: 4,
        setText: false,
    });
    if (customColor) {
        hueb.setColor(customColor);
    } else {
        const randomColor = colors[Math.floor(Math.random() * colors.length)];
        hueb.setColor(randomColor);
    }
    updatePresetHints();
}

function addModelArgument() {
    const modelArguments = $("#model-arguments");
    const newArg = createArgElem("", "");
    modelArguments.append(newArg);
}

function addExtraArgument() {
    const modelArguments = $("#extra-arguments");
    const newArg = createArgElem("", "");
    modelArguments.append(newArg);
}

function addFlag() {
    const flags = $("#flags");
    const newFlag = createFlagElem("");
    flags.append(newFlag);
}

function addOption() {
    const options = $("#options");
    const newOption = createOptionElem("", "");
    options.append(newOption);
}

function addSlider() {
    const sliders = $("#sliders");
    const newSlider = createSliderElem("", "", "", "");
    sliders.append(newSlider);
}

function addTextField() {
    const textFields = $("#textFields");
    const newTextField = createTextFieldElem("");
    textFields.append(newTextField);
}


function addTextList() {
    $("#textLists").append(createTextListElem({}));
}

function deleteRow(button) {
    $(button).parent().parent().remove();
}

function createFlagElem(key) {
    // text area and selectbox for the flag ("checked" or "unchecked" based on the value)
    const newFlag = $(`
        <div class="row mt-1">
        <div class="col-11">
        <input type="text" class="form-control" name="argName" value="${key}" placeholder="Question or statement">
        </div>
        <div class="col-1">
        <button type="button" class="btn btn-danger" onclick="deleteRow(this);">x</button>
        </div>
        </div>
    `);
    return newFlag;
}

function createOptionElem(label, values) {
    // three columns: option type (selectbox, slider) text input for the label, and text input for comma-separated values
    const newOption = $(`
        <div class="row mt-1">
        <div class="col-4">
        <input type="text" class="form-control" name="optionLabel" value="${label}" placeholder="Label">
        </div>
        <div class="col-7">
        <input type="text" class="form-control" name="optionValues" value="${values}" placeholder="Comma-separated values">
        </div>
        <div class="col-1">
        <button type="button" class="btn btn-danger" onclick="deleteRow(this);">x</button>
        </div>
        `);
    return newOption;
}

function createSliderElem(key, min, max, step) {
    // three columns: option type (selectbox, slider) text input for the label, and text input for comma-separated values
    const newSlider = $(`
        <div class="row mt-1">
        <div class="col-5">
        <input type="text" class="form-control" name="sliderLabel" value="${key}" placeholder="Label">
        </div>
        <div class="col-2">
        <input type="number" class="form-control" name="sliderMin" value="${min}" placeholder="Min">
        </div>
        <div class="col-2">
        <input type="number" class="form-control" name="sliderMax" value="${max}" placeholder="Max">
        </div>
        <div class="col-2">
        <input type="number" class="form-control" name="sliderStep" value="${step}" placeholder="Step">
        </div>
        <div class="col-1">
        <button type="button" class="btn btn-danger" onclick="deleteRow(this);">x</button>
        </div>
        </div>
    `);
    return newSlider;
}

function createTextFieldElem(key) {
    // text area and selectbox for the flag ("checked" or "unchecked" based on the value)
    const newFlag = $(`
        <div class="row mt-1">
        <div class="col-11">
        <input type="text" class="form-control" name="argName" value="${key}" placeholder="Text field label">
        </div>
        <div class="col-1">
        <button type="button" class="btn btn-danger" onclick="deleteRow(this);">x</button>
        </div>
        </div>
    `);
    return newFlag;
}

function createArgElem(key, value) {
    // escape quotes in the value
    if (typeof value === 'string') {
        value = value.replace(/"/g, "&quot;");
    }
    const newArg = $(`
        <div class="row mt-1">
        <div class="col-6">
        <input type="text" class="form-control"  name="argName" value="${key}" placeholder="Key">
        </div>
        <div class="col-5">
        <input type="text" class="form-control" name="argValue" value="${value}" placeholder="Value">
        </div>
        <div class="col-1">
        <button type="button" class="btn btn-danger" onclick="deleteRow(this);">x</button>
        </div>
        </div>
    `);
    return newArg;
}
// A category of the form: its row (name, colour, description) and below it the
// reason presets, folded under a "Reason presets (n)" toggle.
function createAnnotationSpanCategoryElem(name, description) {
    const newCategory = $(`
        <div class="span-category mt-1">
        <div class="row">
        <div class="col-3">
        <input type="text" class="form-control" name="annotationSpanCategoryName" placeholder="Category name">
        </div>
        <div class="col-1">
        <a class="form-control color-input" name="annotationSpanCategoryColor"></a>
        </div>
        <div class="col-7">
        <input type="text" class="form-control" name="annotationSpanCategoryDescription" placeholder="Description">
        </div>
        <div class="col-1">
        <button type="button" class="btn btn-danger" onclick="deleteSpanCategory(this);">x</button>
        </div>
        </div>
        <div class="ms-2 preset-line">
        <button type="button" class="btn btn-link btn-sm p-0 preset-toggle" onclick="togglePresets(this);">Reason presets (<span class="preset-count">0</span>)</button>
        <small class="text-muted ms-2 preset-hint d-none"></small>
        </div>
        <div class="category-presets ms-4 mb-2 d-none">
        <div class="row">
        <div class="col-3"><label class="form-label small mb-0">Label</label></div>
        <div class="col-3"><label class="form-label small mb-0">Code (optional)</label></div>
        <div class="col-3"><label class="form-label small mb-0">Group (optional)</label></div>
        </div>
        <div class="preset-rows"></div>
        <div class="mt-1">
        <button type="button" class="btn btn-outline-secondary btn-sm preset-add" onclick="addPresetRow(this);">+</button>
        </div>
        </div>
        </div>
    `);
    // set as values, not in the markup: a quote, < or & in the text would break the row
    newCategory.find("input[name='annotationSpanCategoryName']").val(name);
    newCategory.find("input[name='annotationSpanCategoryDescription']").val(description);
    return newCategory;
}

function createPresetRowElem(preset) {
    const row = $(`
        <div class="row mt-1 preset-row">
        <div class="col-3"><input type="text" class="form-control form-control-sm" name="presetLabel" placeholder="e.g. Minor"></div>
        <div class="col-3"><input type="text" class="form-control form-control-sm" name="presetCode" placeholder="= label"></div>
        <div class="col-3"><input type="text" class="form-control form-control-sm" name="presetGroup" placeholder="e.g. Severity"></div>
        <div class="col-2"><button type="button" class="btn btn-outline-secondary btn-sm text-nowrap preset-copy" title="Add this preset to every other category" onclick="copyPresetToAllCategories(this);">Copy to all</button></div>
        <div class="col-1"><button type="button" class="btn btn-danger btn-sm" onclick="deletePresetRow(this);">x</button></div>
        </div>
    `);
    row.find("[name=presetLabel]").val(preset.label || "");
    row.find("[name=presetCode]").val(preset.code || "");
    row.find("[name=presetGroup]").val(preset.group || "");
    return row;
}

// Replaces the preset rows of a category element.
function fillCategoryPresets(category, presets) {
    const rows = category.find(".preset-rows").empty();
    (presets || []).forEach(preset => rows.append(createPresetRowElem(preset)));
    updatePresetCount(category);
}

// A preset row as the config stores it: `code` and `group` only when given;
// null for a row without a label.
function presetOfRow(row) {
    const val = (name) => (row.find(`[name=${name}]`).val() || "").trim();
    if (val("presetLabel") === "") {
        return null;
    }
    const preset = { label: val("presetLabel") };
    if (val("presetCode") !== "") preset.code = val("presetCode");
    if (val("presetGroup") !== "") preset.group = val("presetGroup");
    return preset;
}

// The presets of a category element as the config stores them; rows without a
// label are left out.
function getCategoryPresets(category) {
    return category.find(".preset-row").map(function () {
        return presetOfRow($(this));
    }).get();
}

function deleteSpanCategory(button) {
    $(button).closest(".span-category").remove();
}

// Opening the presets of a category without any shows one empty row to type in.
function togglePresets(button) {
    const category = $(button).closest(".span-category");
    const block = category.find(".category-presets").toggleClass("d-none");
    if (!block.hasClass("d-none") && category.find(".preset-row").length === 0) {
        category.find(".preset-rows").append(createPresetRowElem({}));
        updatePresetCount(category);
    }
}

function addPresetRow(button) {
    const category = $(button).closest(".span-category");
    category.find(".preset-rows").append(createPresetRowElem({}));
    updatePresetCount(category);
}

function deletePresetRow(button) {
    const category = $(button).closest(".span-category");
    $(button).closest(".preset-row").remove();
    updatePresetCount(category);
}

// The count on the toggle; "+" is blocked while the last row has no label.
function updatePresetCount(category) {
    category.find(".preset-count").text(getCategoryPresets(category).length);
    const last = category.find(".preset-row").last();
    category.find(".preset-add").prop("disabled", last.length > 0 && presetOfRow(last) === null);
    updatePresetHints();
}

// The code a preset is stored under: its code, or its label when it has none.
function presetCode(preset) {
    return preset.code || preset.label;
}

// Adds the preset of the button's row to every other category. A preset there
// with the same code is replaced; nothing is removed, so nothing is asked.
function copyPresetToAllCategories(button) {
    const preset = presetOfRow($(button).closest(".preset-row"));
    if (preset === null) {
        return;
    }
    const source = $(button).closest(".span-category");
    $("#annotation-span-categories").children(".span-category").not(source).each(function () {
        const category = $(this);
        const same = category.find(".preset-row").filter(function () {
            const own = presetOfRow($(this));
            return own !== null && presetCode(own) === presetCode(preset);
        });
        const row = createPresetRowElem(preset);
        const last = category.find(".preset-row").last();
        if (same.length > 0) {
            same.first().replaceWith(row);
        } else if (last.length > 0 && presetOfRow(last) === null) {
            last.before(row);  // above the empty row the user may be typing in
        } else {
            category.find(".preset-rows").append(row);
        }
        updatePresetCount(category);
    });
}

// The "Reason presets" switch next to "Ask for a reason": off hides the presets
// of every category. A form without the switch shows them.
function presetsEnabled() {
    const box = $("#reasonPresetsSwitch");
    return box.length === 0 || box.is(":checked");
}

function showPresets(on) {
    const categories = $("#annotation-span-categories");
    categories.find(".preset-line").toggleClass("d-none", !on);
    if (!on) categories.find(".category-presets").addClass("d-none");
}

// Sets the switch without asking, e.g. when a config is loaded.
function setPresetsSwitch(on) {
    $("#reasonPresetsSwitch").prop("checked", on);
    showPresets(presetsEnabled());
    updateReasonControls();
}

function categoriesWithPresets() {
    return $("#annotation-span-categories").children(".span-category").filter(function () {
        return getCategoryPresets($(this)).length > 0;
    });
}

// Switches the presets off: removes them (after asking when some category has
// any), so that no hidden presets reach the config. False when cancelled.
function removeAllPresets() {
    const withPresets = categoriesWithPresets();
    if (withPresets.length > 0 && !confirm(`Remove the reason presets of ${withPresets.length} ${withPresets.length === 1 ? "category" : "categories"}?`)) {
        return false;
    }
    $("#annotation-span-categories").children(".span-category").each(function () {
        fillCategoryPresets($(this), []);
    });
    $("#reasonPresetsSwitch").prop("checked", false);
    showPresets(false);
    updateReasonControls();
    return true;
}

function onPresetsSwitch() {
    if (presetsEnabled()) {
        showPresets(true);
        return;
    }
    if (!removeAllPresets()) {
        $("#reasonPresetsSwitch").prop("checked", true);
    }
}

// Unticking "Ask for a reason" switches the presets off too; cancelling keeps it ticked.
function onAnnotateReason() {
    if (!reasonsAsked() && presetsEnabled() && !removeAllPresets()) {
        $("#annotateReason").prop("checked", true);
    }
    updateReasonControls();
}

$(document).on("change", "#reasonPresetsSwitch", onPresetsSwitch);
$(document).on("change", "#annotateReason", onAnnotateReason);

// Whether the campaign asks for reasons, which presets belong to. A form
// without the checkbox (LLM generation) has no reasons to turn off.
function reasonsAsked() {
    const box = $("#annotateReason");
    return box.length === 0 || box.is(":checked");
}

// The presets switch shows while reasons are asked, and also when a loaded
// config has presets with reasons off, so that its presets stay visible.
function updateReasonControls() {
    const switchOn = $("#reasonPresetsSwitch").is(":checked");
    $("#reasonPresetsSwitchBox").toggleClass("d-none", !(reasonsAsked() || switchOn));
    updatePresetHints();
}

// A grey note next to the presets of each category that has some while reasons
// are off (only after loading such a config: unticking removes the presets).
function updatePresetHints() {
    const asked = reasonsAsked();
    $("#annotation-span-categories").children(".span-category").each(function () {
        const show = !asked && getCategoryPresets($(this)).length > 0;
        $(this).find(".preset-hint").text("Not used: reasons are off.").toggleClass("d-none", !show);
    });
}

$(document).on("input", ".category-presets input[name=presetLabel]", function () {
    updatePresetCount($(this).closest(".span-category"));
});


function detailFormatter(index, row) {
    const keys = Object.keys(row).filter(key => key.match(/^\d+$/));
    const key = keys[keys.length - 1];

    return row[key];
}

function detailFilter(index, row) {
    // for all key value pairs in row, check if we can make a jquery object out of the value
    // if we can, check if the text of the object is "finished"
    // if it is, return true

    for (const key in row) {
        const value = row[key];
        try {
            const $value = $(value);
            if ($value.text().trim() === "finished") {
                return true;
            }
        } catch (e) {
            // pass
        }
    }
}

function enableTooltips() {
    // enable tooltips
    var tooltipTriggerList = [].slice.call(document.querySelectorAll('[data-bs-toggle="tooltip"]'))
    var tooltipList = tooltipTriggerList.map(function (tooltipTriggerEl) {
        return new bootstrap.Tooltip(tooltipTriggerEl)
    })
}


function gatherSelectedCombinations() {
    // read all the rows the remained in #selectedDatasetsContent
    var selectedData = [];
    $("#selectedDatasetsContent tr").each(function () {
        var dataset = $(this).find("td:eq(0)").text();
        var split = $(this).find("td:eq(1)").text();
        if (mode != "llm_gen") {
            var setup_id = $(this).find("td:eq(2)").text();
            selectedData.push({ dataset: dataset, split: split, setup_id: setup_id });
        } else {
            selectedData.push({ dataset: dataset, split: split });
        }
    });
    return selectedData;
}


function getAnnotationSpanCategories() {
    var annotationSpanCategories = [];

    $("#annotation-span-categories").children().each(function () {
        const name = $(this).find("input[name='annotationSpanCategoryName']").val();
        const color = $(this).find("a[name='annotationSpanCategoryColor']").css('background-color');
        const description = $(this).find("input[name='annotationSpanCategoryDescription']").val();
        const { reason_presets: _stale, ...extra } = $(this).data("extra") || {};
        const category = { ...extra, name: name, color: color, description: description };
        const presets = presetsEnabled() ? getCategoryPresets($(this)) : [];
        if (presets.length > 0) category.reason_presets = presets;
        annotationSpanCategories.push(category);
    });
    return annotationSpanCategories;
}

function getKeysAndValues(div) {
    var args = {};
    div.children().each(function () {
        const key = $(this).find("input[name='argName']").val();
        const value = $(this).find("input[name='argValue']").val();
        args[key] = value;
    });
    return args;
}

function getKeys(div) {
    var keys = [];
    div.children().each(function () {
        const key = $(this).find("input[name='argName']").val();
        keys.push(key);
    });
    return keys;
}

function getOptions() {
    var options = [];

    $("#options").children().each(function () {
        const label = $(this).find("input[name='optionLabel']").val();
        const values = $(this).find("input[name='optionValues']").val().split(",").map(v => v.trim());
        options.push({ label: label, values: values });
    });
    return options;
}

function getSliders() {
    var sliders = [];

    $("#sliders").children().each(function () {
        const label = $(this).find("input[name='sliderLabel']").val();
        const min = $(this).find("input[name='sliderMin']").val();
        const max = $(this).find("input[name='sliderMax']").val();
        const step = $(this).find("input[name='sliderStep']").val();

        sliders.push({ label: label, min: min, max: max, step: step });
    });
    return sliders;
}


function mod(n, m) {
    return ((n % m) + m) % m;
}


function randInt(max) {
    return Math.floor(Math.random() * max);
}

function nextBtn() {
    goToPage(current_example_idx + 1);
}

function prevBtn() {
    goToPage(current_example_idx - 1);
}

function startBtn() {
    goToPage(0);
}

function endBtn() {
    goToPage(total_examples - 1);
}

function randomBtn() {
    goToPage(randInt(total_examples - 1));
}


// the page box counts from 1, the examples from 0
function goToBtn() {
    var n = parseInt($("#page-input").val(), 10);
    if (isNaN(n)) {
        $("#page-input").val(current_example_idx + 1);
        return;
    }
    goToPage(n - 1);
}

// Text lists (crowdsourcing form): one card per list, one row per per-item choice.
// The builder shows the common settings only. The others (placeholder, max_items, required, multiple,
// default_values, answer codes) are set in YAML; they are kept from the loaded config and sent back unchanged.
// The server checks the values; the builder only converts between the form and the stored shape.

function splitCommas(text) {
    return (text || "").split(",").map(v => v.trim()).filter(v => v !== "");
}

function answerLabel(option) {
    return typeof option === "string" ? option : option?.label ?? "";
}

function createChoiceGroupElem(group) {
    const row = $(`
        <div class="row mt-1 align-items-end choice-group">
        <div class="col-4"><label class="form-label small mb-0">Choice</label>
        <input type="text" class="form-control" name="groupLabel" placeholder="e.g. Present in context"></div>
        <div class="col-7"><label class="form-label small mb-0">Answers, separated by commas</label>
        <input type="text" class="form-control" name="groupOptions" placeholder="e.g. Yes, No, Don't know"></div>
        <div class="col-1"><button type="button" class="btn btn-danger" onclick="deleteRow(this);">x</button></div>
        </div>
    `);
    row.data("stored", group);
    row.find("[name=groupLabel]").val(group.label || "");
    row.find("[name=groupOptions]").val((group.options || []).map(answerLabel).join(", "));
    return row;
}

function createTextListElem(list) {
    const card = $(`
        <div class="card mt-2 text-list"><div class="card-body">
        <div class="row align-items-end">
        <div class="col-4"><label class="form-label small mb-0">Title</label>
        <input type="text" class="form-control" name="listLabel" placeholder="e.g. Missing facts"></div>
        <div class="col-7"><label class="form-label small mb-0">Description</label>
        <input type="text" class="form-control" name="listDescription" placeholder="Shown above the list"></div>
        <div class="col-1 text-end"><button type="button" class="btn btn-danger" onclick="$(this).closest('.text-list').remove();">x</button></div>
        </div>
        <div class="row mt-2 align-items-center">
        <div class="col-auto"><div class="form-check"><input type="checkbox" class="form-check-input" name="listEmptyConfirmation">
        <label class="form-check-label">${mode === "llm_eval" ? "The model" : "Annotators"} can mark the list as empty, with the text</label></div></div>
        <div class="col-4"><input type="text" class="form-control" name="listEmptyLabel" placeholder="Nothing to add"></div>
        </div>
        <div class="row mt-2 align-items-center">
        <div class="col-auto"><small class="text-muted">Per-item choices: questions ${mode === "llm_eval" ? "the model" : "the annotator"} answers for every item</small></div>
        <div class="col-auto"><button type="button" class="btn btn-outline-secondary btn-sm" onclick="$(this).closest('.text-list').find('.text-list-groups').append(createChoiceGroupElem({}));">+</button></div>
        </div>
        <div class="text-list-groups"></div>
        </div></div>
    `);
    card.data("stored", list);
    card.find("[name=listLabel]").val(list.label || "");
    card.find("[name=listDescription]").val(list.description || "");
    card.find("[name=listEmptyConfirmation]").prop("checked", list.empty_confirmation === true);
    card.find("[name=listEmptyLabel]").val(list.empty_label || "");
    const syncEmptyLabel = () => card.find("[name=listEmptyLabel]").prop("disabled", !card.find("[name=listEmptyConfirmation]").is(":checked"));
    card.find("[name=listEmptyConfirmation]").on("change", syncEmptyLabel);
    syncEmptyLabel();
    (list.choice_groups || []).forEach(group => card.find(".text-list-groups").append(createChoiceGroupElem(group)));
    return card;
}

function getTextLists() {
    // lists and choices without a label are left out, like empty rows of the other builders
    const lists = [];
    $("#textLists .text-list").each(function () {
        const card = $(this);
        const val = (name) => card.find(`[name=${name}]`).first().val().trim();
        if (val("listLabel") === "") {
            return;
        }
        const { empty_label, ...stored } = card.data("stored") || {};
        const list = {
            ...stored,
            label: val("listLabel"),
            description: val("listDescription"),
            empty_confirmation: card.find("[name=listEmptyConfirmation]").is(":checked"),
            choice_groups: [],
        };
        if (list.empty_confirmation && val("listEmptyLabel") !== "") {
            list.empty_label = val("listEmptyLabel");
        }
        card.find(".choice-group").each(function () {
            const row = $(this);
            const label = row.find("[name=groupLabel]").val().trim();
            if (label === "") {
                return;
            }
            const stored = row.data("stored") || {};
            // an answer whose label is unchanged keeps its code from the loaded config
            const codes = new Map((stored.options || []).filter(o => typeof o === "object" && o?.code).map(o => [o.label, o.code]));
            list.choice_groups.push({
                ...stored,
                label: label,
                options: splitCommas(row.find("[name=groupOptions]").val()).map(a => ({ label: a, code: codes.get(a) ?? null })),
            });
        });
        lists.push(list);
    });
    return lists;
}

function fillTextLists(lists) {
    $("#textLists").empty();
    (lists || []).forEach(list => $("#textLists").append(createTextListElem(list)));
}
