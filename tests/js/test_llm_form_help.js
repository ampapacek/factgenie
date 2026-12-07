#!/usr/bin/env node
// Tests for the help of the prompt template in the LLM evaluation form
// (campaigns.js): the grey default text, Tab to accept it, the "Use default" button.
// Usage: node tests/js/test_llm_form_help.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['utils.js', 'campaigns.js'], ['buildDefaultPrompt', 'prefillPrompt', 'fillLLMForm', 'initPromptHelp', 'fillCategoryPresets'], (w) => {
    // the scripts read these globals when they load
    w.mode = 'llm_eval';
    w.default_prompts = { llm_eval: 'Categories:\n{error_list}\nEnd' };
    w.document.body.innerHTML = `
      <input type="checkbox" id="annotateReason" checked>
      <div id="annotation-span-categories"></div>
      <textarea id="prompt-template"></textarea>
      <textarea id="system-message"></textarea>
      <input id="model-name"><select id="api-provider"></select>
      <button id="use-default"></button>`;
});
const { test, finish } = runner();
const $ = window.$;
window.alert = () => {};
$("#use-default").on("click", () => window.prefillPrompt());
window.confirm = () => true;

function addCategory(name, description, extra) {
    const row = window.createAnnotationSpanCategoryElem(name, description);
    // presets are rows under the category, as the form fills them
    if (extra && extra.reason_presets) window.fillCategoryPresets(row, extra.reason_presets);
    $("#annotation-span-categories").append(row);
}
function tick() {
    return new Promise(resolve => setTimeout(resolve, 0));
}
function press(key) {
    const event = new window.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
    $("#prompt-template")[0].dispatchEvent(event);
    return event;
}

(async () => {
    window.initPromptHelp();
    const placeholder = () => $("#prompt-template").attr("placeholder");

    test('no categories: no placeholder, Tab does nothing', () => {
        assertEqual(placeholder(), '', 'placeholder');
        assertEqual(press('Tab').defaultPrevented, false, 'prevented');
        assertEqual($("#prompt-template").val(), '', 'value');
    });

    addCategory('Wrong', 'a mistake');
    await tick();
    test('placeholder follows an added category', () => {
        assertEqual(placeholder(), 'Categories:\n0: Wrong (a mistake)\nEnd', 'placeholder');
    });

    addCategory('Other', 'something else');
    await tick();
    $("#annotation-span-categories input[name='annotationSpanCategoryName']").first().val('Changed').trigger('input');
    test('placeholder follows an added and an edited category', () => {
        assertEqual(placeholder(), 'Categories:\n0: Changed (a mistake)\n1: Other (something else)\nEnd', 'placeholder');
    });

    $("#annotation-span-categories").children().first().remove();
    await tick();
    test('placeholder follows a removed category', () => {
        assertEqual(placeholder(), 'Categories:\n0: Other (something else)\nEnd', 'placeholder');
    });

    test('Tab in the empty field writes the grey text and does not move focus', () => {
        const event = press('Tab');
        assertEqual(event.defaultPrevented, true, 'prevented');
        assertEqual($("#prompt-template").val(), placeholder(), 'value');
    });

    test('Tab in a non-empty field behaves normally', () => {
        $("#prompt-template").val('my own');
        assertEqual(press('Tab').defaultPrevented, false, 'prevented');
        assertEqual($("#prompt-template").val(), 'my own', 'value');
    });

    test('the button fills the field, with a confirm when it is not empty', () => {
        let asked = 0;
        window.confirm = () => { asked += 1; return false; };
        $("#use-default").trigger('click');
        assertEqual($("#prompt-template").val(), 'my own', 'declined');
        assertEqual(asked, 1, 'asked');
        window.confirm = () => { asked += 1; return true; };
        $("#use-default").trigger('click');
        assertEqual($("#prompt-template").val(), placeholder(), 'accepted');
        $("#prompt-template").val('');
        $("#use-default").trigger('click');
        assertEqual(asked, 2, 'no confirm for an empty field');
        assertEqual($("#prompt-template").val(), placeholder(), 'filled');
    });

    test('categories with presets list their codes and the note on codes, when reasons are asked', () => {
        $("#annotation-span-categories").empty();
        addCategory('Plain', 'no presets');
        addCategory('Coded', 'with presets', {
            reason_presets: [
                { label: 'A', group: 'g' },
                { label: 'Long label', code: 'B', group: 'g' },
                { label: 'C' },
            ],
        });
        const prompt = window.buildDefaultPrompt();
        const lines = prompt.split('\n');
        assertEqual(lines.slice(0, 6), [
            'Categories:',
            '0: Plain (no presets)',
            '1: Coded (with presets)',
            '   - A [group g]',
            '   - B (Long label) [group g]',
            '   - C',
        ], 'category lines');
        assertEqual(lines[6], '', 'empty line before the note');
        assertEqual(lines[7].startsWith('Each annotation may also contain a field "reason_presets"'), true, 'note');
        assertEqual(lines[8], 'End', 'end of the template');
    });

    test('without reasons the prompt has no codes (a loaded config with presets and reasons off)', () => {
        $("#annotateReason").prop('checked', false);
        assertEqual(window.buildDefaultPrompt(), 'Categories:\n0: Plain (no presets)\n1: Coded (with presets)\nEnd', 'prompt');
        $("#annotateReason").prop('checked', true);
        assertEqual(window.buildDefaultPrompt().includes('   - A [group g]'), true, 'prompt with codes');
    });

    test('the placeholder follows the reason checkbox', () => {
        $("#annotation-span-categories").empty();
        addCategory('Coded', 'with presets', { reason_presets: [{ label: 'A' }] });
        $("#annotateReason").prop('checked', true).trigger('change');
        assertEqual(placeholder().includes('   - A'), true, 'codes while reasons are asked');
        $("#annotateReason").prop('checked', false).trigger('change');
        assertEqual(placeholder(), 'Categories:\n0: Coded (with presets)\nEnd', 'no codes after unticking');
    });

    test('loading a config updates the placeholder and sets the textareas by value', () => {
        $("#annotation-span-categories").empty();
        window.fillLLMForm({ prompt_template: '<b>x</b> & y', system_msg: 'sys & <i>', annotation_span_categories: [] }, true);
        assertEqual($("#prompt-template").val(), '<b>x</b> & y', 'prompt');
        assertEqual($("#system-message").val(), 'sys & <i>', 'system');
        assertEqual(placeholder(), '', 'placeholder emptied');
    });

    finish();
})();
