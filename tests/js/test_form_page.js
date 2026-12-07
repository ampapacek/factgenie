#!/usr/bin/env node
// Tests of the new-campaign forms on the rendered pages, through the markup
// and the handlers the pages bind: the reason checkbox and the presets switch,
// the preset editor, the preset list, the models, the Advanced settings and
// the prompt warnings.
// Usage: through pytest (tests/test_form_pages_js.py), which renders the pages;
// by hand: node tests/js/test_form_page.js <page dir>
const { runner, assertEqual } = require('./lib/env');
const { tick } = require('./lib/page');
const form = require('./lib/form');
const { selectPreset, createCampaign } = form;

const PAGES = process.argv[2];
const { test, finish } = runner();

// every page opened, to check for script errors at the end
const opened = [];
async function openPage(dir, name) {
    const w = await form.openPage(dir, name);
    opened.push([name, w]);
    return w;
}

const hidden = (elem) => elem.hasClass('d-none') || elem.css('display') === 'none';
// whether `a` comes before `b` in the page
const before = (a, b) => Boolean(a[0].compareDocumentPosition(b[0]) & 4);  // Node.DOCUMENT_POSITION_FOLLOWING

function addCategory(w, name) {
    const $ = w.$;
    $('#annotation-span-categories').nextAll().find('button').filter((i, b) => $(b).text() === '+').first()[0].click();
    $('#annotation-span-categories .span-category').last().find("input[name='annotationSpanCategoryName']").val(name).trigger('input');
}

(async () => {
    // --- Reason checkbox and presets switch (both forms) ---
    for (const page of ['llm_eval', 'crowdsourcing']) {
        const w = await openPage(PAGES, page);
        const $ = w.$;
        const box = () => $('#annotateReason');
        const switchBox = () => $('#reasonPresetsSwitchBox');

        test(`${page}: "Ask for a reason" sits below the categories, the switch next to it`, () => {
            assertEqual($('#annotateReason').length, 1, 'one checkbox');
            assertEqual($('label[for=annotateReason]').text().trim(), 'Ask for a reason', 'label');
            assertEqual(before($('#annotation-span-categories'), box()), true, 'below the categories');
            assertEqual(before(box(), $('#reasonPresetsSwitch')), true, 'switch after it');
            assertEqual($('#annotation-field-reason').length, 0, 'no old reason field');
            assertEqual(page === 'llm_eval' ? $('#annotation-field-text, #annotation-field-type').length : 0, 0, 'no mandatory fields shown');
        });

        test(`${page}: the default, and the switch shows only while reasons are asked`, () => {
            assertEqual(box().is(':checked'), page === 'llm_eval', 'default');
            if (page === 'crowdsourcing') {
                assertEqual(hidden(switchBox()), true, 'hidden while off');
                box()[0].click();
            }
            assertEqual(hidden(switchBox()), false, 'shown while ticked');
            box()[0].click();
            assertEqual(hidden(switchBox()), true, 'hidden once unticked');
            box()[0].click();
            assertEqual(hidden(switchBox()), false, 'shown again');
        });

        test(`${page}: unticking with presets asks; cancel keeps everything, OK removes the presets`, () => {
            addCategory(w, 'First');
            addCategory(w, 'Second');
            $('#reasonPresetsSwitch')[0].click();
            $('.span-category').each(function () {
                $(this).find('.preset-toggle')[0].click();
                $(this).find('.category-presets button').filter((i, b) => $(b).text() === '+')[0].click();
                $(this).find('[name=presetLabel]').last().val('Minor').trigger('input');
            });
            let question = null;
            w.confirm = (text) => { question = text; return false; };
            box()[0].click();
            assertEqual(question, 'Remove the reason presets of 2 categories?', 'question');
            assertEqual([box().is(':checked'), $('#reasonPresetsSwitch').is(':checked')], [true, true], 'still ticked');
            assertEqual(w.getAnnotationSpanCategories().map(c => (c.reason_presets || []).length), [1, 1], 'presets kept');
            w.confirm = () => true;
            box()[0].click();
            assertEqual([box().is(':checked'), $('#reasonPresetsSwitch').is(':checked'), hidden(switchBox())], [false, false, true], 'unticked, switch off and hidden');
            assertEqual(w.getAnnotationSpanCategories().map(c => 'reason_presets' in c), [false, false], 'presets removed');
            w.confirm = () => true;
        });
    }

    {
        const w = await openPage(PAGES, 'llm_eval');
        const $ = w.$;
        test('llm_eval: a config fills the checkbox and the switch; [None] resets them', () => {
            selectPreset(w, 'llm', 'plain.yaml');
            assertEqual([$('#annotateReason').is(':checked'), hidden($('#reasonPresetsSwitchBox'))], [false, true], 'reasons off');
            selectPreset(w, 'llm', 'full.yaml');
            assertEqual([$('#annotateReason').is(':checked'), $('#reasonPresetsSwitch').is(':checked'), hidden($('#reasonPresetsSwitchBox'))], [true, true, false], 'reasons and presets on');
            selectPreset(w, 'llm', '[None]');
            assertEqual([$('#annotateReason').is(':checked'), $('#reasonPresetsSwitch').is(':checked'), hidden($('#reasonPresetsSwitchBox'))], [true, false, false], 'reset');
        });

        test('llm_eval: a loaded config with presets and reasons off shows the switch and the presets', () => {
            selectPreset(w, 'llm', 'presets-no-reason.yaml');
            assertEqual([$('#annotateReason').is(':checked'), $('#reasonPresetsSwitch').is(':checked'), hidden($('#reasonPresetsSwitchBox'))], [false, true, false], 'switch shown');
            const category = $('.span-category').first();
            assertEqual(hidden(category.find('.preset-line')), false, 'presets line shown');
            assertEqual([hidden(category.find('.preset-hint')), category.find('.preset-hint').text()], [false, 'Not used: reasons are off.'], 'note');
            assertEqual(w.gatherConfig().annotationSpanCategories[0].reason_presets, [{ label: 'Minor' }], 'presets sent');
        });

        test('llm_eval: the reason checkbox is sent as with_reason', () => {
            selectPreset(w, 'llm', 'plain.yaml');
            assertEqual(w.gatherConfig().extraArguments.with_reason, false, 'off');
            $('#annotateReason')[0].click();
            assertEqual(w.gatherConfig().extraArguments.with_reason, true, 'on');
        });
    }

    {
        const w = await openPage(PAGES, 'crowdsourcing');
        const $ = w.$;
        test('crowdsourcing: a config fills the checkbox, sent as annotateReason', () => {
            selectPreset(w, 'human', 'human.yaml');
            assertEqual([$('#annotateReason').is(':checked'), hidden($('#reasonPresetsSwitchBox'))], [true, false], 'filled');
            assertEqual(w.gatherConfig().annotateReason, true, 'sent');
        });
    }

    // --- Preset editor (both forms) ---
    for (const page of ['llm_eval', 'crowdsourcing']) {
        const w = await openPage(PAGES, page);
        const $ = w.$;
        test(`${page}: the presets open with one empty row, "+" blocked, and a row copies to all`, () => {
            if (!$('#annotateReason').is(':checked')) $('#annotateReason')[0].click();
            $('#reasonPresetsSwitch')[0].click();
            addCategory(w, 'First');
            addCategory(w, 'Second');
            const first = $('.span-category').eq(0);
            first.find('.preset-toggle')[0].click();
            assertEqual(first.find('.preset-row').length, 1, 'one row');
            assertEqual(first.find('.preset-add').prop('disabled'), true, '"+" blocked');
            first.find('[name=presetLabel]').val('Minor').trigger('input');
            first.find('[name=presetGroup]').val('Severity').trigger('input');
            assertEqual(first.find('.preset-add').prop('disabled'), false, '"+" free');
            first.find('.preset-copy')[0].click();
            assertEqual(w.getAnnotationSpanCategories().map(c => c.reason_presets), [[{ label: 'Minor', group: 'Severity' }], [{ label: 'Minor', group: 'Severity' }]], 'copied');
            assertEqual($('.span-category').eq(1).find('.preset-count').text(), '1', 'count of the target');
            assertEqual($('.preset-help').length, 0, 'no help line per category');
        });

        test(`${page}: the explanation of presets is the tooltip of the switch`, () => {
            const title = $('#reasonPresetsSwitchBox [data-bs-toggle=tooltip]').attr('title');
            const first = page === 'llm_eval' ? 'Tags the model can attach to a span, next to its reason.' : 'Tags an annotator can attach to a span in the reason dialog.';
            assertEqual(title, `${first} Presets with the same group exclude each other (e.g. Severe / NotSevere). The label is what people see; the code is what records store and defaults to the label.`, 'tooltip');
            assertEqual($('label[for=reasonPresetsSwitch]').text().trim(), 'Reason presets', 'label');
        });
    }

    // --- One preset list ---
    {
        const w = await openPage(PAGES, 'llm_eval');
        const $ = w.$;
        const groups = () => $('#llmConfig optgroup').map((i, g) => [[g.label, $(g).find('option').map((j, o) => o.value).get().sort()]]).get();

        test('llm_eval: one preset list with the LLM and the human annotation configs, no Import button', () => {
            assertEqual($('#llmConfig option').first().val(), '[None]', 'first');
            assertEqual(groups(), [
                ['LLM configs', ['llm:full.yaml', 'llm:plain.yaml', 'llm:presets-no-reason.yaml']],
                ['Human annotation configs', ['human:full.yaml', 'human:human.yaml']],
            ], 'groups');
            assertEqual($('#crowdsourcingImportConfig').length, 0, 'no second list');
            assertEqual($('button').filter((i, b) => $(b).text().trim() === 'Import').length, 0, 'no Import button');
            assertEqual($('#llmConfig').closest('.row').find('[data-bs-toggle=tooltip]').attr('title').startsWith('Fill the form from a saved config. An LLM config fills the whole form.'), true, 'tooltip');
        });

        test('llm_eval: a human config with the same name as an LLM config fills its own part and keeps the rest', () => {
            selectPreset(w, 'llm', 'plain.yaml');
            selectPreset(w, 'human', 'full.yaml');
            const sent = createCampaign(w);
            assertEqual(sent.config.annotationSpanCategories.map(c => c.name), ['Wrong', 'Other'], 'categories of the human config');
            assertEqual(sent.config.systemMessage, 'Mark the errors.', 'annotator instructions as the system message');
            assertEqual(sent.config.promptTemplate, 'Annotate {text}.', 'prompt of the LLM config kept');
            assertEqual(sent.baseConfig.system_msg, 'Mark the errors.', 'the imported part is the base config');
            assertEqual('custom_key' in sent.baseConfig, false, 'a left-out key stays out');
            assertEqual(hidden($('#presetNotice')), false, 'notice shown');
            assertEqual($('#presetNotice').text().includes('Not imported:') && $('#presetNotice').text().includes('custom_key: unknown key'), true, 'notice lists the left-out key');
        });

        test('llm_eval: an LLM config is the base config and clears the notice; [None] gives an empty base', () => {
            selectPreset(w, 'llm', 'full.yaml');
            assertEqual(hidden($('#presetNotice')), true, 'notice hidden');
            assertEqual(createCampaign(w).baseConfig.custom_key, 'kept through the base config', 'base config');
            selectPreset(w, 'llm', '[None]');
            assertEqual(w.selectedBaseConfig(), {}, 'empty base');
        });
    }

    {
        const w = await openPage(PAGES, 'llm_gen');
        const $ = w.$;
        test('llm_gen: one preset list without groups', () => {
            assertEqual($('#llmConfig optgroup').length, 0, 'no groups');
            assertEqual($('#llmConfig option').map((i, o) => o.value).get(), ['[None]', 'llm:full.yaml'], 'options');
            selectPreset(w, 'llm', 'full.yaml');
            assertEqual($('#start-with').val(), 'Sure, here is the output:\n"', 'filled');
        });
    }

    // --- Models as a list (LLM eval) ---
    {
        const w = await openPage(PAGES, 'llm_eval');
        const $ = w.$;
        const fields = () => $('#model-names .model-name-input');
        const values = () => fields().map((i, f) => $(f).val()).get();
        const add = () => $('#add-model');
        test('llm_eval: the models start as one empty field, "Add another" appears once it is filled', () => {
            assertEqual(values(), [''], 'one empty field');
            assertEqual(hidden(add()), true, 'no "Add another"');
            assertEqual($('#model-name').length, 0, 'no textarea');
            fields().last().val('model-a');
            fields().last()[0].dispatchEvent(new w.Event('input', { bubbles: true }));
            assertEqual(hidden(add()), false, '"Add another" shown');
            add()[0].click();
            assertEqual([values(), hidden(add())], [['model-a', ''], true], 'a new empty field');
            fields().last().val('model-a');
            fields().last()[0].dispatchEvent(new w.Event('input', { bubbles: true }));
            assertEqual(hidden($('#model-names-status')), false, 'repeated model reported');
            $('#model-names .model-remove').last()[0].click();
            assertEqual([values(), hidden($('#model-names-status'))], [['model-a'], true], 'removed with its x');
        });

        test('llm_eval: a config fills one field per model, sent as the list', () => {
            selectPreset(w, 'llm', 'full.yaml');
            assertEqual(values(), ['model-a', 'org/model-b'], 'fields');
            assertEqual(createCampaign(w).config.models, ['model-a', 'org/model-b'], 'sent');
            selectPreset(w, 'llm', '[None]');
            assertEqual(values(), [''], 'reset');
        });
    }

    {
        const w = await openPage(PAGES, 'llm_gen');
        const $ = w.$;
        test('llm_gen: one model field without "Add another"', () => {
            assertEqual([$('#model-name').length, $('#model-names').length, $('#add-model').length], [1, 0, 0], 'fields');
        });
    }

    // --- Advanced settings and the order of the Config tab ---
    {
        const w = await openPage(PAGES, 'llm_eval');
        const $ = w.$;
        const advanced = () => $('#advanced-settings');
        const inAdvanced = (selector) => advanced().find(selector).length === 1;

        test('llm_eval: the Config tab reads top to bottom in the order of filling it in', () => {
            const order = ['#llmConfig', '#annotation-span-categories', '#annotateReason', '#reasonPresetsSwitch', '#annotationOverlapAllowed',
                '#flags', '#options', '#sliders', '#textFields', '#textLists', '#prompts-section', '#system-message', '#prompt-template',
                '#extra-fields-prompt-template', '#api-provider', '#model-names', '#advanced-settings'];
            const wrong = order.slice(1).filter((selector, i) => !before($(order[i]), $(selector)));
            assertEqual(wrong, [], 'out of order');
            assertEqual(before($('.alert').filter((i, a) => $(a).text().includes('follow-up message')), $('#flags')), true, 'extra fields alert above the flags');
            const buttons = $('#prompts-section').find('button').map((i, b) => $(b).text().replace(/\s+/g, ' ').trim()).get();
            assertEqual(buttons, ['Use default', 'Add example to prompts'], 'buttons in the Prompts header');
            assertEqual($('#prompt-template').parent().find('button').length, 0, 'no buttons under the prompt');
            assertEqual($('#advanced-settings-toggle .advanced-chevron').length, 1, 'chevron on the Advanced toggle');
            assertEqual($('button').filter((i, b) => $(b).text().includes('Pre-fill prompt template')).length, 0, 'no Pre-fill button');
        });

        test('llm_eval: Advanced settings is closed and holds the rarely used settings', () => {
            assertEqual(advanced().hasClass('collapse') && !advanced().hasClass('show'), true, 'closed');
            assertEqual($('#advanced-settings-toggle').text().trim(), 'Advanced settings', 'toggle');
            assertEqual(['#prompt-strat', '#annotationGranularity', '#spanMatching', '#annotation-field-occurrence', '#api-url', '#model-arguments', '#extra-arguments'].filter(sel => !inAdvanced(sel)), [], 'inside');
            assertEqual(['#system-message', '#api-provider', '#model-names', '#annotationOverlapAllowed'].filter(sel => inAdvanced(sel)), [], 'outside');
            assertEqual($('label[for=annotation-field-occurrence]').text().trim(), 'Ask for the occurrence index', 'occurrence label');
        });

        test('llm_eval: a config with default advanced settings leaves the block closed', () => {
            selectPreset(w, 'llm', 'plain.yaml');
            selectPreset(w, 'human', 'human.yaml');
            assertEqual(advanced().hasClass('show'), false, 'closed');
        });

        test('llm_eval: a config with a non-default advanced setting opens it, and it stays open', () => {
            selectPreset(w, 'llm', 'full.yaml');
            assertEqual([advanced().hasClass('show'), $('#advanced-settings-toggle').attr('aria-expanded')], [true, 'true'], 'opened');
            selectPreset(w, 'llm', 'plain.yaml');
            assertEqual(advanced().hasClass('show'), true, 'still open');
            selectPreset(w, 'llm', '[None]');
            assertEqual(advanced().hasClass('show'), true, 'still open after a reset');
        });

        test('llm_eval: each non-default advanced setting counts, the defaults do not', () => {
            const used = (cfg) => w.advancedSettingsUsed(cfg);
            const defaults = { prompt_strat: 'default', annotation_granularity: 'words', span_matching: 'exact', api_url: '', model_args: {}, extra_args: { with_reason: true, with_occurence_index: false }, start_with: '' };
            assertEqual(used(defaults), false, 'defaults');
            assertEqual(used({}), false, 'nothing set');
            const cases = [{ prompt_strat: 'sentence_split' }, { annotation_granularity: 'chars' }, { span_matching: 'fuzzy' },
                { extra_args: { with_occurence_index: true } }, { api_url: 'http://x' }, { model_args: { seed: 1 } },
                { extra_args: { with_reason: true, remove_suffix: '"' } }, { start_with: 'Sure' }];
            assertEqual(cases.filter(c => !used({ ...defaults, ...c })), [], 'each counts');
        });
    }

    {
        const w = await openPage(PAGES, 'llm_gen');
        const $ = w.$;
        test('llm_gen: the fields keep their order, the rare ones in Advanced settings', () => {
            const order = ['#llmConfig', '#prompts-section', '#system-message', '#prompt-template', '#api-provider', '#model-name', '#advanced-settings'];
            assertEqual(order.slice(1).filter((selector, i) => !before($(order[i]), $(selector))), [], 'out of order');
            assertEqual(['#prompt-strat', '#api-url', '#model-arguments', '#extra-arguments', '#start-with'].filter(sel => $('#advanced-settings').find(sel).length !== 1), [], 'inside');
            assertEqual(['#annotateReason', '#annotation-span-categories', '#flags'].filter(sel => $(sel).length > 0), [], 'no LLM eval fields');
        });

        test('llm_gen: a config with Start with opens Advanced settings', () => {
            assertEqual($('#advanced-settings').hasClass('show'), false, 'closed');
            selectPreset(w, 'llm', 'full.yaml');
            assertEqual($('#advanced-settings').hasClass('show'), true, 'opened');
        });
    }

    // --- Prompt warnings ---
    {
        const w = await openPage(PAGES, 'llm_eval');
        const $ = w.$;
        const warning = () => $('#prompt-warning');
        const state = () => [hidden(warning()) ? null : warning().find('.prompt-warning-text').text(), !hidden(warning().find('.prompt-up-to-date'))];
        const CHANGED = (what) => `The categories changed after this prompt was written: ${what}. Update the prompt or click Use default.`;
        const useDefault = () => $('button').filter((i, b) => $(b).text().replace(/\s+/g, ' ').trim() === 'Use default')[0].click();
        const prompt = $('#prompt-template');

        test('prompt: no categories and an empty prompt give no warning', () => {
            assertEqual(state(), [null, false], 'warning');
        });

        addCategory(w, 'Wrong');
        await tick();
        test('prompt: an empty prompt with a category asks to fill it', () => {
            assertEqual(state(), ['The prompt is empty. Press Tab to accept the grey text or click Use default.', false], 'warning');
        });

        const tab = new w.KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
        prompt[0].dispatchEvent(tab);
        test('prompt: Tab writes the grey text, then no warning', () => {
            assertEqual([tab.defaultPrevented, prompt.val().includes('0: Wrong')], [true, true], 'filled');
            assertEqual(state(), [null, false], 'warning');
        });

        addCategory(w, 'Other');
        await tick();
        test('prompt: an added category is named, with the "up to date" link', () => {
            assertEqual(state(), [CHANGED('added "Other"'), true], 'warning');
        });

        prompt.val(prompt.val() + '\n1: Other').trigger('input');
        test('prompt: typing does not clear it', () => {
            assertEqual(state()[0], CHANGED('added "Other"'), 'warning');
        });

        warning().find('.prompt-up-to-date')[0].click();
        test('prompt: "The prompt is up to date" takes the current categories', () => {
            assertEqual(state(), [null, false], 'warning');
        });

        $('.span-category').first().find('.btn-danger').first()[0].click();
        await tick();
        test('prompt: a removed category is named, and one that moved to another index too', () => {
            assertEqual(state()[0], CHANGED('removed "Wrong"; moved "Other"'), 'warning');
        });

        useDefault();
        $('.span-category').first().find("input[name='annotationSpanCategoryName']").val('Renamed').trigger('input');
        test('prompt: Use default clears it, a renamed category shows as added and removed', () => {
            assertEqual(state()[0], CHANGED('added "Renamed"; removed "Other"'), 'warning');
        });

        selectPreset(w, 'llm', 'plain.yaml');
        await tick();
        test('prompt: a loaded config was written for its categories', () => {
            assertEqual(state(), [null, false], 'warning');
        });

        selectPreset(w, 'human', 'human.yaml');
        await tick();
        test('prompt: a human config that brings other categories keeps the prompt and warns', () => {
            assertEqual(prompt.val(), 'Annotate {text}.', 'prompt kept');
            assertEqual(state()[0], CHANGED('added "Other"'), 'warning');
        });

        selectPreset(w, 'llm', '[None]');
        await tick();
        test('prompt: [None] empties the prompt and the categories: no warning', () => {
            assertEqual(state(), [null, false], 'warning');
        });
    }

    {
        const w = await openPage(PAGES, 'llm_eval');
        const $ = w.$;
        const warning = () => $('#extra-fields-prompt-warning');
        const state = () => (hidden(warning()) ? null : warning().find('.prompt-warning-text').text());
        const editor = $('#extra-fields-prompt-template');
        const addFlag = (label) => {
            $('#flags').nextAll().find('button')[0].click();
            $('#flags input').last().val(label).trigger('input');
        };

        test('follow-up prompt: the old note on edited prompts is gone', () => {
            assertEqual($('#extra-fields-prompt-editor').text().includes('sent word for word'), false, 'note');
        });

        addFlag('Fluent?');
        await tick();
        test('follow-up prompt: shown with a field, an unedited prompt is refreshed and not warned about', () => {
            assertEqual([hidden($('#extra-fields-prompt-editor')), editor.val()], [false, form.FOLLOW_UP_PROMPT], 'editor');
            addFlag('Complete?');
            assertEqual(state(), null, 'warning');
        });

        editor.val('My own follow-up').trigger('input');
        addFlag('Short?');
        await tick();
        test('follow-up prompt: an edited prompt warns about fields added after it was written', () => {
            assertEqual(editor.val(), 'My own follow-up', 'kept');
            assertEqual(state(), 'The extra fields changed after this prompt was written: added "Short?". Update the prompt or click Use default.', 'warning');
        });

        warning().find('.prompt-up-to-date')[0].click();
        test('follow-up prompt: "The prompt is up to date" hides it', () => {
            assertEqual(state(), null, 'warning');
        });

        $('#flags .btn-danger').first()[0].click();
        await tick();
        test('follow-up prompt: a removed field is named', () => {
            assertEqual(state(), 'The extra fields changed after this prompt was written: removed "Fluent?". Update the prompt or click Use default.', 'warning');
        });

        const asked = [];
        w.confirm = (text) => { asked.push(text); return true; };
        w.addAnnotationSpanCategory();  // the default prompt needs a category
        $('[name=annotationSpanCategoryName]').last().val('Wrong');
        $('#prompt-template').val('My own prompt');
        $('#prompts-section button').filter((i, b) => $(b).text().includes('Use')).first()[0].click();
        await tick();
        w.confirm = () => true;
        test('follow-up prompt: Use default in the Prompts header resets an edited one too, after asking', () => {
            assertEqual(asked, ['Overwrite the prompt template and the edited follow-up prompt with the default?'], 'question');
            assertEqual([editor.val(), editor.data('autoGenerated'), state()], [form.FOLLOW_UP_PROMPT, true, null], 'reset');
            assertEqual($('#prompt-template').val() === 'My own prompt', false, 'prompt template filled');
        });

        selectPreset(w, 'llm', 'full.yaml');
        await tick();
        test('follow-up prompt: a loaded edited prompt was written for its fields', () => {
            assertEqual([editor.val(), state()], ['Answer the flags: {text}', null], 'loaded');
        });
    }

    await openPage(PAGES, 'llm_gen');
    await tick();
    test('no script errors on the pages, also in the inline handlers', () => {
        assertEqual(opened.map(([name, w]) => [name, w.__errors]).filter(([, errors]) => errors.length > 0), [], 'errors');
    });

    finish();
})();
