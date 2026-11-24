const datasets = window.datasets;
const url_prefix = window.url_prefix;
const mode = window.mode;

// `extra`: a loaded category; its keys without a form field (e.g.
// reason_presets) are kept on the row and sent back with the form.
function addAnnotationSpanCategory(name, description, customColor, extra) {
    const annotationSpanCategories = $("#annotation-span-categories");

    name = name || "";
    description = description || "";

    const newCategory = createAnnotationSpanCategoryElem(name, description);
    const { name: _name, description: _description, color: _color, ...kept } = extra || {};
    newCategory.data("extra", kept);
    annotationSpanCategories.append(newCategory);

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
function createAnnotationSpanCategoryElem(name, description) {
    const newCategory = $(`
        <div class="row mt-1">
        <div class="col-3">
        <input type="text" class="form-control" name="annotationSpanCategoryName" value="${name}" placeholder="Category name">
        </div>
        <div class="col-1">
        <a class="form-control color-input" name="annotationSpanCategoryColor"></a>
        </div>
        <div class="col-7">
        <input type="text" class="form-control" name="annotationSpanCategoryDescription" placeholder="Description" value="${description}">
        </div>
        <div class="col-1">
        <button type="button" class="btn btn-danger" onclick="deleteRow(this);">x</button>
        </div>
        </div>
    `);
    return newCategory;
}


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
        annotationSpanCategories.push({ ...($(this).data("extra") || {}), name: name, color: color, description: description });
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


function goToBtn() {
    var n = $("#page-input").val();
    goToPage(n);
}

// Text lists (crowdsourcing form): one card per list, one row per choice group.
// The server checks the values; the builder only converts between the form and the stored shape.

function optionsToText(options) {
    // [{label, code}] (or plain labels) -> "Yes=InTop10, No"
    return (options || []).map(o => (typeof o === "string" ? o : o.code ? `${o.label}=${o.code}` : o.label)).join(", ");
}

function parseOptionsText(text) {
    return splitCommas(text).map(part => {
        const i = part.indexOf("=");
        if (i < 0) {
            return { label: part, code: null };
        }
        return { label: part.slice(0, i).trim(), code: part.slice(i + 1).trim() || null };
    });
}

function splitCommas(text) {
    return (text || "").split(",").map(v => v.trim()).filter(v => v !== "");
}

function createChoiceGroupElem(group) {
    const row = $(`
        <div class="row mt-1 choice-group">
        <div class="col-2"><input type="text" class="form-control" name="groupLabel" placeholder="Group label"></div>
        <div class="col-1"><select class="form-select" name="groupDisplay">
        <option value="choices">choices</option><option value="toggle">toggle</option></select></div>
        <div class="col-2"><div class="form-check"><input type="checkbox" class="form-check-input" name="groupMultiple">
        <label class="form-check-label">Multiple</label></div>
        <div class="form-check"><input type="checkbox" class="form-check-input" name="groupRequired">
        <label class="form-check-label">Required</label></div></div>
        <div class="col-3"><input type="text" class="form-control" name="groupOptions" placeholder="Options: Yes=code, No=code"></div>
        <div class="col-3"><input type="text" class="form-control" name="groupDefaults" placeholder="Defaults: option labels"></div>
        <div class="col-1"><button type="button" class="btn btn-danger" onclick="deleteRow(this);">x</button></div>
        </div>
    `);
    row.find("[name=groupLabel]").val(group.label || "");
    row.find("[name=groupDisplay]").val(group.display || "choices");
    row.find("[name=groupMultiple]").prop("checked", group.multiple === true);
    row.find("[name=groupRequired]").prop("checked", group.required === true);
    row.find("[name=groupOptions]").val(optionsToText(group.options));
    row.find("[name=groupDefaults]").val((group.default_values || []).join(", "));
    return row;
}

function createTextListElem(list) {
    const card = $(`
        <div class="card mt-2 text-list"><div class="card-body">
        <div class="row">
        <div class="col-4"><input type="text" class="form-control" name="listLabel" placeholder="List label"></div>
        <div class="col-4"><input type="text" class="form-control" name="listDescription" placeholder="Description"></div>
        <div class="col-3"><input type="text" class="form-control" name="listPlaceholder" placeholder="Placeholder of an item"></div>
        <div class="col-1"><input type="number" class="form-control" name="listMaxItems" min="1" placeholder="Max"></div>
        </div>
        <div class="row mt-1 align-items-center">
        <div class="col-auto"><div class="form-check"><input type="checkbox" class="form-check-input" name="listRequired">
        <label class="form-check-label">Required</label></div></div>
        <div class="col-auto"><div class="form-check"><input type="checkbox" class="form-check-input" name="listEmptyConfirmation">
        <label class="form-check-label">Allow 'nothing to add'</label></div></div>
        <div class="col-3"><input type="text" class="form-control" name="listEmptyLabel" placeholder="Nothing to add"></div>
        <div class="col text-end">
        <button type="button" class="btn btn-outline-secondary btn-sm" onclick="$(this).closest('.text-list').find('.text-list-groups').append(createChoiceGroupElem({}));">+ Choice group</button>
        <button type="button" class="btn btn-danger" onclick="$(this).closest('.text-list').remove();">x</button></div>
        </div>
        <div class="text-list-groups"></div>
        </div></div>
    `);
    card.find("[name=listLabel]").val(list.label || "");
    card.find("[name=listDescription]").val(list.description || "");
    card.find("[name=listPlaceholder]").val(list.placeholder || "");
    card.find("[name=listMaxItems]").val(list.max_items ?? "");
    card.find("[name=listRequired]").prop("checked", list.required === true);
    card.find("[name=listEmptyConfirmation]").prop("checked", list.empty_confirmation === true);
    card.find("[name=listEmptyLabel]").val(list.empty_label || "");
    (list.choice_groups || []).forEach(group => card.find(".text-list-groups").append(createChoiceGroupElem(group)));
    return card;
}

function getTextLists() {
    // lists and groups without a label are left out, like empty rows of the other builders
    const lists = [];
    $("#textLists .text-list").each(function () {
        const card = $(this);
        const val = (name) => card.find(`[name=${name}]`).first().val().trim();
        if (val("listLabel") === "") {
            return;
        }
        const maxItems = val("listMaxItems");
        const list = {
            label: val("listLabel"),
            description: val("listDescription"),
            placeholder: val("listPlaceholder"),
            max_items: maxItems === "" ? null : Number(maxItems),
            required: card.find("[name=listRequired]").is(":checked"),
            empty_confirmation: card.find("[name=listEmptyConfirmation]").is(":checked"),
            choice_groups: [],
        };
        if (val("listEmptyLabel") !== "") {
            list.empty_label = val("listEmptyLabel");
        }
        card.find(".choice-group").each(function () {
            const row = $(this);
            const label = row.find("[name=groupLabel]").val().trim();
            if (label === "") {
                return;
            }
            list.choice_groups.push({
                label: label,
                display: row.find("[name=groupDisplay]").val(),
                multiple: row.find("[name=groupMultiple]").is(":checked"),
                required: row.find("[name=groupRequired]").is(":checked"),
                options: parseOptionsText(row.find("[name=groupOptions]").val()),
                default_values: splitCommas(row.find("[name=groupDefaults]").val()),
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
