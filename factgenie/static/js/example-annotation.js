// Initialize an array to store annotations
let annotations = [];

// Extra fields (flags, options, sliders, text fields, text lists) of the example
function renderExampleFields() {
    const { flags, options, sliders, textFields, textLists } = getExtraFieldsConfig();  // from campaigns.js

    $("#example-flags").empty();
    $("#example-options").empty();
    $("#example-sliders").empty();
    $("#example-text-fields").empty();
    $("#example-text-lists").empty();

    if (flags.length === 0 && options.length === 0 && sliders.length === 0 && textFields.length === 0 && textLists.length === 0) {
        $("#example-fields-area").hide();
        return;
    }

    $("#example-fields-area").show();

    if (flags.length > 0) {
        const flagsWrapper = $('<div>', { class: 'small' });
        flags.forEach((flag, index) => {
            const id = `example-flag-${index}`;
            const row = $('<div>', { class: 'form-check mb-1 crowdsourcing-flag example-flag' });
            row.append($('<input>', { class: 'form-check-input', type: 'checkbox', id: id }));
            row.append($('<label>', { class: 'form-check-label', for: id }).text(flag));
            flagsWrapper.append(row);
        });
        $("#example-flags").append(flagsWrapper);
    }

    if (options.length > 0) {
        const optionsWrapper = $('<div>');
        options.forEach((option, index) => {
            const id = `example-option-${index}`;
            const row = $('<div>', { class: 'mb-2 crowdsourcing-option example-option' });
            row.append($('<label>', { class: 'form-label', for: id }).text(option.label));
            const select = $('<select>', { class: 'form-select', id: id });
            option.values.forEach((value, valueIndex) => {
                select.append($('<option>', { value: valueIndex }).text(value));
            });
            row.append(select);
            optionsWrapper.append(row);
        });
        $("#example-options").append(optionsWrapper);
    }

    if (sliders.length > 0) {
        const slidersWrapper = $('<div>');
        sliders.forEach((slider, index) => {
            const id = `example-slider-${index}`;
            const valueId = `${id}-value`;
            const row = $('<div>', { class: 'mb-3 crowdsourcing-slider example-slider' });
            row.append($('<label>', { class: 'form-label', for: id }).text(slider.label));
            row.append(
                $('<input>', {
                    class: 'form-range example-slider-input',
                    type: 'range',
                    id: id,
                    min: slider.min,
                    max: slider.max,
                    step: slider.step || 1,
                    value: slider.min
                })
            );
            row.append(
                $('<div>', {
                    class: 'small text-muted slider-crowdsourcing-value',
                    id: valueId,
                    'data-default-value': slider.min
                }).text(slider.min)
            );
            slidersWrapper.append(row);
        });
        $("#example-sliders").append(slidersWrapper);
        $(".example-slider-input").off("input.exampleSliderValue change.exampleSliderValue").on("input.exampleSliderValue change.exampleSliderValue", function () {
            const valueId = `${$(this).attr("id")}-value`;
            $(`#${valueId}`).text($(this).val());
        });
    }

    if (textFields.length > 0) {
        const textFieldsWrapper = $('<div>');
        textFields.forEach((textField, index) => {
            const id = `example-text-field-${index}`;
            const row = $('<div>', { class: 'mb-2 crowdsourcing-text example-text-field' });
            row.append($('<label>', { class: 'form-label', for: id }).text(textField));
            row.append($('<input>', { class: 'form-control', type: 'text', id: id }));
            textFieldsWrapper.append(row);
        });
        $("#example-text-fields").append(textFieldsWrapper);
    }

    textLists.forEach(list => $("#example-text-lists").append(createExampleTextList(list)));
}

// A text list of the example: item rows with a text and the list's choices.
// The list's config is kept on the card for adding rows.
function createExampleTextList(list) {
    const card = $('<div>', { class: 'mb-3 example-text-list' }).data("list", list);
    card.append($('<div>', { class: 'form-label mb-1' }).text(list.label));
    if (list.description) {
        card.append($('<div>', { class: 'small text-muted mb-1' }).text(list.description));
    }
    card.append($('<div>', { class: 'example-text-list-items' }));
    const add = $('<button>', { type: 'button', class: 'btn btn-sm btn-outline-secondary example-text-list-add' }).text("Add item");
    add.on("click", () => {
        card.find(".example-text-list-items").append(createExampleTextListItem(list));
        syncExampleTextListAdd(card);
        updateOutputArea();
    });
    card.append(add);
    return card;
}

function createExampleTextListItem(list) {
    const row = $('<div>', { class: 'd-flex flex-wrap gap-2 align-items-center mb-1 example-text-list-item' });
    row.append($('<input>', { type: 'text', class: 'form-control form-control-sm w-auto flex-grow-1 example-item-text', placeholder: 'Item text' }));
    (list.choice_groups || []).forEach(group => {
        const answers = (group.options || []).map(answerLabel);  // from utils.js
        const box = $('<span>', { class: 'small example-item-choice' }).attr("data-group", group.label);
        box.append($('<span>', { class: 'me-1' }).text(`${group.label}:`));
        if (group.multiple) {
            answers.forEach(answer => {
                const label = $('<label>', { class: 'me-2' });
                label.append($('<input>', { type: 'checkbox', class: 'me-1', value: answer }), document.createTextNode(answer));
                box.append(label);
            });
        } else {
            const select = $('<select>', { class: 'form-select form-select-sm d-inline-block w-auto' });
            select.append($('<option>', { value: '' }).text('–'));
            answers.forEach(answer => select.append($('<option>', { value: answer }).text(answer)));
            box.append(select);
        }
        row.append(box);
    });
    const remove = $('<button>', { type: 'button', class: 'btn btn-sm btn-outline-danger' }).text("x");
    remove.on("click", () => {
        const card = row.closest(".example-text-list");
        row.remove();
        syncExampleTextListAdd(card);
        updateOutputArea();
    });
    row.append(remove);
    return row;
}

function syncExampleTextListAdd(card) {
    const max = card.data("list").max_items;
    const full = max != null && card.find(".example-text-list-item").length >= max;
    card.find(".example-text-list-add").prop("disabled", full);
}

// The lists in the answer shape the follow-up prompt asks for:
// {"List label": [{"text": "...", "choices": {"Choice": "value" or ["value", ...]}}]}.
// Items without text and choices without a value are left out; a list without items is [].
function collectExampleTextLists() {
    const lists = {};
    $("#example-text-lists .example-text-list").each(function () {
        const card = $(this);
        const items = [];
        card.find(".example-text-list-item").each(function () {
            const text = $(this).find(".example-item-text").val().trim();
            if (text === "") {
                return;
            }
            const choices = {};
            $(this).find(".example-item-choice").each(function () {
                const group = $(this).attr("data-group");
                const select = $(this).find("select");
                if (select.length > 0) {
                    if (select.val()) {
                        choices[group] = select.val();
                    }
                    return;
                }
                const values = $(this).find("input:checked").map(function () { return $(this).val(); }).get();
                if (values.length > 0) {
                    choices[group] = values;
                }
            });
            items.push({ text: text, choices: choices });
        });
        lists[card.data("list").label] = items;
    });
    return lists;
}

function collectExampleFlags() {
    const flags = [];
    $("#example-flags .crowdsourcing-flag").each(function () {
        const label = $(this).find("label").text().trim();
        const value = $(this).find("input[type='checkbox']").prop("checked");
        flags.push({ label: label, value: value });
    });
    return flags;
}

function collectExampleOptions() {
    const options = [];
    $("#example-options .crowdsourcing-option").each(function () {
        const label = $(this).find("label").text().trim();
        const index = $(this).find("select").val();
        const value = $(this).find("select option:selected").text();
        const optionList = $(this).find("select option").map(function () {
            return $(this).text();
        }).get();
        options.push({ label: label, index: index, value: value, optionList: optionList });
    });
    return options;
}

function collectExampleSliders() {
    const sliders = [];
    $("#example-sliders .crowdsourcing-slider").each(function () {
        const input = $(this).find("input[type='range']");
        sliders.push({
            label: $(this).find("label").text().trim(),
            value: input.val(),
            min: input.attr("min"),
            max: input.attr("max"),
            step: input.attr("step")
        });
    });
    return sliders;
}

function collectExampleTextFields() {
    const textFields = [];
    $("#example-text-fields .crowdsourcing-text").each(function () {
        textFields.push({
            label: $(this).find("label").text().trim(),
            value: $(this).find("input[type='text']").val()
        });
    });
    return textFields;
}

// Function to update the outputarea with the annotations JSON
function updateOutputArea() {
    // include only the fields reason, text and type in the stringified JSON and omit the rest
    const output = { "annotations": annotations.map(a => ({ "reason": a.reason, "text": a.text, "type": a.type })) };
    const extra = {
        flags: collectExampleFlags(),
        options: collectExampleOptions(),
        sliders: collectExampleSliders(),
        text_fields: collectExampleTextFields()
    };
    for (const [key, values] of Object.entries(extra)) {
        if (values.length > 0) {
            output[key] = values;
        }
    }
    const textLists = collectExampleTextLists();
    if (Object.keys(textLists).length > 0) {
        output.text_lists = textLists;
    }
    $('#outputarea').text(JSON.stringify(output, null, 4));
}

// Function to handle adding a new annotation
function onAnnotationAdded(annotation) {
    // Add the annotation to the annotations array
    annotations.push(annotation);
    const categoryName = getAnnotationSpanCategories()[annotation.type].name;

    // Add a new row to the errorarea
    const row = $(`
         <tr id="error-row-${annotation.id}">
             <td>${categoryName}</td>
             <td>${annotation.text}</td>
             <td>
                 <input type="text" class="form-control reason-input" data-id="${annotation.id}" placeholder="Enter reason">
             </td>
         </tr>
     `);
    $('#errorarea').append(row);

    // Attach event listener to the reason input
    row.find('.reason-input').on('input', function () {
        const id = $(this).data('id');
        const reason = $(this).val();
        // Update the reason in the annotations array
        const annotation = annotations.find(a => a.id === id);
        if (annotation) {
            annotation.reason = reason;
            updateOutputArea();
        }
    });

    // Update the output area
    updateOutputArea();
}

// Function to handle deleting an annotation
function onAnnotationDeleted(annotation) {
    const annotationId = annotation.cid;

    // Remove the annotation from the annotations array
    annotations = annotations.filter(a => a.id !== annotationId);

    // Remove the corresponding row from errorarea
    $(`#error-row-${annotationId}`).remove();

    // Update the output area
    updateOutputArea();
}

function buildExamplePromptBlock(exampleData, exampleText, output) {
    return `\n\n*Example:*\ninput:\n\`\`\`\n${exampleData}\n\`\`\`\ntext:\n\`\`\`\n${exampleText}\n\`\`\`\noutput:\n\`\`\`\n${JSON.stringify(output, null, 4)}\n`;
}

function pasteExampleIntoPrompt() {
    const exampleData = $('#example-data').val();
    const exampleText = $('#example-text').val();
    const output = JSON.parse($('#outputarea').text());
    // the annotations belong to the main prompt, the extra fields to the follow-up prompt
    const extraOutput = {};
    for (const key of ["flags", "options", "sliders", "text_fields", "text_lists"]) {
        if (output[key] !== undefined) {
            extraOutput[key] = output[key];
            delete output[key];
        }
    }
    $('#prompt-template').val($('#prompt-template').val() + buildExamplePromptBlock(exampleData, exampleText, output));
    updatePromptWarning();  // from campaigns.js
    if (Object.keys(extraOutput).length > 0 && $('#extra-fields-prompt-template').length > 0) {
        const editor = $('#extra-fields-prompt-template');
        editor.val(editor.val() + buildExamplePromptBlock(exampleData, exampleText, extraOutput));
        editor.data("autoGenerated", false);
        updateExtraFieldsPromptWarning();  // from campaigns.js
    }
    $('#exampleAnnotation').modal('hide');
}

function createButtons() {
    // if buttons already exist, remove them
    $('#buttons-area').empty();

    const annotationSpanCategories = getAnnotationSpanCategories();

    for (const [idx, category] of Object.entries(annotationSpanCategories)) {
        const input = $('<input>', {
            type: "radio",
            class: "btn-check btn-outline-secondary btn-err-cat",
            name: "btnradio",
            id: `btnradio${idx}`,
            autocomplete: "off",
            "data-cat-idx": idx
        });

        const label = $('<label>', {
            class: "btn btn-err-cat-label me-1",
            for: `btnradio${idx}`,
            style: `background-color: ${category.color};`
        }).text(category.name);

        if (idx == 0) {
            input.attr('checked', 'checked');
            label.addClass('active');
        }

        $('#buttons-area').append(input);
        $('#buttons-area').append(label);
    }

    // Add eraser button
    const eraserInput = $('<input>', {
        type: "radio",
        class: "btn-check btn-outline-secondary btn-eraser",
        name: "btnradio",
        id: "btnradioeraser",
        autocomplete: "off",
        "data-cat-idx": "-1"
    });

    const eraserLabel = $('<label>', {
        class: "btn btn-err-cat-label ms-auto",
        for: "btnradioeraser",
        style: "background-color: #FFF; color: #000 !important;"
    }).text("Erase mode");

    $('#buttons-area').append(eraserInput);
    $('#buttons-area').append(eraserLabel);

    // Event handlers
    $(".btn-err-cat, .btn-eraser").change(function () {
        if (this.checked) {
            const cat_idx = $(this).attr("data-cat-idx");
            spanAnnotator.setCurrentAnnotationType(cat_idx);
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
}

function initAnnotation() {
    $("#nextsteparea").show();
    $('#errorarea').empty();
    $('#outputarea').empty();
    $('#annotationarea').empty();
    annotations = [];
    renderExampleFields();
    updateOutputArea();

    const annotationSpanCategories = getAnnotationSpanCategories();

    spanAnnotator.init(
        "words",
        true,
        annotationSpanCategories
    );

    const exampleText = $('#example-text').val();
    const p = $('<p>', { class: 'annotatable-paragraph' }).html(exampleText);

    // add paragraph to #annotationarea
    $('#annotationarea').append(p);

    spanAnnotator.addDocument("p-example", p, true);
    spanAnnotator.setCurrentAnnotationType(0);

    spanAnnotator.addEventListener('annotationAdded', function (data) {
        onAnnotationAdded(data.annotation);
    });

    spanAnnotator.addEventListener('annotationRemoved', function (data) {
        data.removedAnnotations.forEach(annotation => {
            onAnnotationDeleted(annotation);
        });
    });

    // delegated, so item rows added later update the output too
    $("#example-fields-area")
        .off("input.exampleOutput change.exampleOutput")
        .on("input.exampleOutput change.exampleOutput", "input, select", updateOutputArea);
}

function checkAndOpenModal() {
    const annotationSpanCategories = getAnnotationSpanCategories();
    if (annotationSpanCategories.length == 0) {
        alert("Please add at least one annotation span category.");
        return;
    }
    createButtons();
    var modal = new bootstrap.Modal('#exampleAnnotation');
    modal.show();
}