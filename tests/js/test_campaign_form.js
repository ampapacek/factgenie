#!/usr/bin/env node
// Tests for the campaign forms (utils.js, campaigns.js): what the rows and
// editors of the form keep when they are filled.
// Usage: node tests/js/test_campaign_form.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['utils.js', 'campaigns.js'], ['createAnnotationSpanCategoryElem', 'createArgElem', 'updateLLMMetricConfig', 'selectedBaseConfig', 'fillLLMForm', 'modelNames', 'showRepeatedModels', 'addModelField', 'removeModelField', 'getExtraFieldsConfig', 'gatherConfig', 'registerSavedConfig', 'saveConfig', 'createLLMCampaign', 'createHumanCampaign', 'updatePromptWarning'], (w) => {
    // the scripts read these globals when they load
    w.mode = 'llm_eval';
    w.default_prompts = { llm_eval: '' };
    w.document.body.innerHTML = `
      <select id="llmConfig"><option value="[None]">[None]</option>
        <optgroup label="LLM configs" id="llmConfigGroup"></optgroup>
        <optgroup label="Human annotation configs"><option value="human:cs-config">cs-config</option></optgroup></select>
      <div id="presetNotice"></div>
      <select id="api-provider"></select><div id="model-names"></div><button id="add-model" class="d-none"></button><small id="model-names-status" class="d-none"></small><select id="prompt-strat"><option value="default" selected>default</option></select>
      <textarea id="prompt-template"></textarea><textarea id="system-message"></textarea>
      <div id="model-arguments"></div><div id="extra-arguments"></div>
      <input type="checkbox" id="annotateReason"><input type="checkbox" id="annotation-field-occurrence"><input type="checkbox" id="annotationOverlapAllowed">
      <div id="prompt-warning"><span class="prompt-warning-text"></span><a class="prompt-up-to-date"></a></div>
      <div id="annotation-span-categories"></div><select id="annotationGranularity"></select>
      <select id="spanMatching"><option value="exact">exact</option><option value="normalized">normalized</option><option value="fuzzy">fuzzy</option></select>
      <div id="flags"></div><div id="options"></div><div id="sliders"></div><div id="textFields"></div><div id="textLists"></div>
      <div id="extra-fields-prompt-editor"><textarea id="extra-fields-prompt-template"></textarea><div id="extra-fields-prompt-warning"><span class="prompt-warning-text"></span><a class="prompt-up-to-date"></a></div></div>`;
});
const { test, finish } = runner();
const $ = window.$;

// the server: the import route answers with `importedConfig`, the default follow-up prompt is DEFAULT_PROMPT
const DEFAULT_PROMPT = 'Default follow-up prompt';
let importedConfig = {};
$.ajax = (options) => {
    if (options.url.endsWith('/llm_eval/import_crowdsourcing_config')) {
        options.success({ success: true, config: importedConfig, left_out: [], warnings: [] });
    } else if (options.url.endsWith('/llm_eval/extra_fields_prompt')) {
        options.success({ enabled: true, prompt: DEFAULT_PROMPT });
    }
};

// picks the human annotation config in the preset list, as the select's change handler does
function pickHumanConfig() {
    $("#llmConfig").val('human:cs-config');
    window.updateLLMMetricConfig();
}

test('a category name and description with a quote, < and & come back unchanged', () => {
    const name = 'He said "no" <b> & left';
    const description = 'A "quoted" claim, x < y & y > z';
    const row = window.createAnnotationSpanCategoryElem(name, description);
    assertEqual(row.find("input[name='annotationSpanCategoryName']").val(), name, 'name');
    assertEqual(row.find("input[name='annotationSpanCategoryDescription']").val(), description, 'description');
    assertEqual(row.find('b').length, 0, 'markup from the text');
});

function extraArguments() {
    return $("#extra-arguments").children().map(function () {
        return [[$(this).find("input[name='argName']").val(), $(this).find("input[name='argValue']").val()]];
    }).get();
}

test('a picked human config is the base config, so its keys without a form field reach the campaign', () => {
    importedConfig = { system_msg: 'Mark the errors.', unknown_key: 1 };
    pickHumanConfig();
    assertEqual(window.selectedBaseConfig(), { system_msg: 'Mark the errors.', unknown_key: 1 }, 'base config');
    $("#llmConfig").val('[None]');
    window.updateLLMMetricConfig();
    assertEqual(window.selectedBaseConfig(), {}, 'none');
});

test('a config import keeps the typed extra arguments and the edited follow-up prompt', () => {
    $("#extra-arguments").empty()
        .append(window.createArgElem('max_tokens', '512'))
        .append(window.createArgElem('seed', '7'));
    $("#extra-fields-prompt-template").val('My own prompt').trigger('input');
    importedConfig = {
        system_msg: 'Mark the errors.',
        extra_args: { with_reason: false, seed: 9 },
        flags: ['Is it fluent?'],
        options: [], sliders: [], text_fields: [],
    };
    pickHumanConfig();
    assertEqual(extraArguments(), [['max_tokens', '512'], ['seed', '9']], 'extra arguments');
    assertEqual($("#annotateReason").prop('checked'), false, 'with reason');
    assertEqual($("#extra-fields-prompt-template").val(), 'My own prompt', 'follow-up prompt');
    assertEqual($("#flags input").length, 1, 'imported flags');
});

test('a config import refreshes a follow-up prompt the user did not edit', () => {
    $("#extra-fields-prompt-template").val('Old default').data('autoGenerated', true);
    pickHumanConfig();
    assertEqual($("#extra-fields-prompt-template").val(), DEFAULT_PROMPT, 'follow-up prompt');
});

test('a config import with its own follow-up prompt replaces an edited one', () => {
    $("#extra-fields-prompt-template").val('My own prompt').trigger('input');
    importedConfig = { flags: ['Is it fluent?'], extra_fields_prompt_template: 'Imported prompt' };
    pickHumanConfig();
    assertEqual($("#extra-fields-prompt-template").val(), 'Imported prompt', 'follow-up prompt');
});

const modelFields = () => $("#model-names .model-name-input");
const modelValues = () => modelFields().map((i, f) => $(f).val()).get();
const addHidden = () => $("#add-model").hasClass('d-none');
const removeShown = () => $("#model-names .model-remove").map((i, b) => !$(b).hasClass('d-none')).get();

test('the models of an LLM evaluation are one per field, empty fields left out', () => {
    window.fillLLMForm({ models: ['model-a', 'org/model-b'] }, true);
    assertEqual(modelValues(), ['model-a', 'org/model-b'], 'filled');
    modelFields().eq(0).val(' model-a ');
    window.addModelField();
    assertEqual(window.modelNames(), ['model-a', 'org/model-b'], 'read');
    window.fillLLMForm({ system_msg: 'x' }, true);
    assertEqual(modelValues(), [' model-a ', 'org/model-b', ''], 'a partial fill without models keeps them');
    window.fillLLMForm({ models: [] }, true);
    assertEqual(modelValues(), [''], 'no models: one empty field');
});

test('"Add another" shows once the last field is filled; a lone field has no x', () => {
    window.fillLLMForm({ models: [] }, true);
    assertEqual([addHidden(), removeShown()], [true, [false]], 'one empty field');
    modelFields().last().val('model-a').trigger('input');
    assertEqual([addHidden(), removeShown()], [false, [false]], 'filled');
    window.addModelField();
    assertEqual([addHidden(), removeShown()], [true, [true, true]], 'second field');
    window.removeModelField($("#model-names .model-remove").last()[0]);
    assertEqual([modelValues(), addHidden(), removeShown()], [['model-a'], false, [false]], 'removed');
    window.removeModelField($("#model-names .model-remove").last()[0]);
    assertEqual(modelValues(), [''], 'removing the last field leaves an empty one');
});

test('a model listed twice is reported while typing and the note goes when it is fixed', () => {
    window.fillLLMForm({ models: ['model-a', 'model-b', 'x'] }, true);
    modelFields().last().val(' model-a').trigger('input');
    assertEqual($("#model-names-status").hasClass('d-none'), false, 'shown');
    assertEqual($("#model-names-status").text().includes('model-a'), true, 'names the model');
    modelFields().last().val('model-c').trigger('input');
    assertEqual($("#model-names-status").hasClass('d-none'), true, 'hidden');
});

const IMPORTED_LIST = {
    label: 'What is missing', description: 'One fact per item.', empty_confirmation: true, empty_label: 'Nothing missing',
    max_items: 3, choice_groups: [{ label: 'Important', options: [{ label: 'Yes', code: 'Imp' }, { label: 'No', code: null }] }],
};

test('a config import fills the text lists, and the form sends them back with their YAML-only settings', () => {
    $("#extra-fields-prompt-template").val('').data('autoGenerated', true);
    importedConfig = { flags: [], text_lists: [IMPORTED_LIST] };
    pickHumanConfig();
    assertEqual($("#textLists .text-list").length, 1, 'one list card');
    const [list] = window.getExtraFieldsConfig().textLists;
    assertEqual(list.label, 'What is missing', 'label');
    assertEqual(list.max_items, 3, 'YAML-only setting kept');
    assertEqual(list.empty_label, 'Nothing missing', 'empty label');
    assertEqual(list.choice_groups[0].options, [{ label: 'Yes', code: 'Imp' }, { label: 'No', code: null }], 'answers with codes');
});

test('an edited follow-up prompt warns about a list imported after it was written', () => {
    const warning = () => $("#extra-fields-prompt-warning");
    importedConfig = { flags: [], text_lists: [] };
    pickHumanConfig();  // the server's prompt, for no fields
    $("#extra-fields-prompt-template").val('Answer the flags only.').trigger('input');
    assertEqual(warning().css('display'), 'none', 'no warning while the fields are unchanged');
    importedConfig = { text_lists: [IMPORTED_LIST] };
    pickHumanConfig();  // keeps the edited prompt
    assertEqual(warning().css('display') !== 'none', true, 'shown');
    assertEqual(warning().find('.prompt-warning-text').text(), 'The extra fields changed after this prompt was written: added "What is missing". Update the prompt or click Use default.', 'text');
});

test('a prompt that forbids overlap warns while overlapping annotations are allowed', () => {
    const warning = $("#prompt-warning");
    const text = () => warning.find('.prompt-warning-text').text();
    const check = (overlap, prompt) => {
        $("#annotationOverlapAllowed").prop('checked', overlap);
        $("#prompt-template").val(prompt);
        window.updatePromptWarning();
    };
    check(true, 'Make sure that the annotations are not overlapping.');
    assertEqual(warning.css('display') !== 'none', true, 'shown');
    assertEqual(text(), 'Overlapping annotations are allowed, but the prompt says they must not overlap. Edit that sentence in the prompt.', 'text');
    check(false, 'Make sure that the annotations are not overlapping.');
    assertEqual(warning.css('display'), 'none', 'hidden when overlap is not allowed');
    check(true, 'Annotations may overlap.');
    assertEqual(warning.css('display'), 'none', 'hidden when the prompt does not forbid it');
    check(true, 'Do NOT overlap spans.');
    assertEqual(warning.css('display') !== 'none', true, 'case-insensitive');
    check(false, '');
});

test('an unedited prompt gives no warning', () => {
    importedConfig = { text_lists: [IMPORTED_LIST] };
    $("#extra-fields-prompt-template").val('Old default').data('autoGenerated', true);
    pickHumanConfig();
    assertEqual($("#extra-fields-prompt-warning").css('display'), 'none', 'hidden');
});

test('span matching is filled from a config and sent with the form', () => {
    window.fillLLMForm({ span_matching: 'fuzzy' }, true);
    assertEqual($("#spanMatching").val(), 'fuzzy', 'filled');
    window.fillLLMForm({ system_msg: 'x' }, true);
    assertEqual($("#spanMatching").val(), 'fuzzy', 'a partial fill without it keeps it');
    $("#spanMatching").val('normalized');
    assertEqual(window.gatherConfig().spanMatching, 'normalized', 'sent');
    window.fillLLMForm({}, false);
    assertEqual($("#spanMatching").val(), 'exact', 'a full fill without it sets the default');
});

test('a saved config is known to the form: configs, the LLM group of the preset list and name suggestions, without duplicates', () => {
    $('body').append('<datalist id="datalistOptions"></datalist>');
    window.configs = {};
    window.registerSavedConfig('new.yaml', { a: 1 });
    window.registerSavedConfig('new.yaml', { a: 2 });
    assertEqual(window.configs['new.yaml'].a, 2, 'the entry is updated');
    assertEqual($('#llmConfigGroup option').map((i, o) => o.value).get().join(','), 'llm:new.yaml', 'one option in the LLM group');
    assertEqual($('#llmConfig option').length, 3, 'nothing else added');
    assertEqual($('#datalistOptions option').length, 1, 'one suggestion');
    assertEqual($('#datalistOptions option').val(), 'new', 'name without suffix');
});

test('the Save config button registers the saved config, so Load offers it without a reload', () => {
    $('body').append('<input id="config-save-filename" value="from-button"><button id="save-cfg-submit"></button>');
    window.url_prefix = '';
    window.configs = {};
    const origPost = window.$.post;
    window.$.fn.modal = () => {};
    window.$.post = (opts) => opts.success({ success: true, warnings: [], config: { saved: true } });
    try {
        window.saveConfig('llm_eval');
    } finally {
        window.$.post = origPost;
    }
    assertEqual(window.configs['from-button.yaml'].saved, true, 'config registered');
    assertEqual($('#llmConfig option').filter((i, o) => o.value === 'llm:from-button.yaml').length, 1, 'preset option added');
});

test('a blank campaign id is refused before anything is sent', () => {
    $('body').append('<input id="campaignId">');
    const alerts = [];
    let posts = 0;
    const origAlert = window.alert, origPost = window.$.post;
    window.alert = (message) => alerts.push(message);
    window.$.post = () => { posts += 1; };
    try {
        for (const blank of ['', '   ']) {
            $('#campaignId').val(blank);
            window.createLLMCampaign();
            window.createHumanCampaign();
        }
    } finally {
        window.alert = origAlert;
        window.$.post = origPost;
        $('#campaignId').remove();
    }
    assertEqual(alerts, Array(4).fill('Enter a campaign ID.'), 'alerts');
    assertEqual(posts, 0, 'requests');
});

finish();
