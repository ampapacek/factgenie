#!/usr/bin/env node
// Tests for the input parts of the LLM campaign forms (campaigns.js): one checkbox per named part of the
// selected datasets, at least one stays ticked, the choice is sent as `inputParts`, a loaded config sets it,
// and the form warns about a {parts[name]} that a selected dataset does not have.
// Usage: node tests/js/test_llm_input_parts.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['utils.js', 'campaigns.js'], ['gatherConfig', 'fillLLMForm', 'setInputPartsChoice'], (w) => {
    // the scripts read these globals when they load
    w.mode = 'llm_gen';
    w.datasets = {
        wp: { part_names: ['question', 'sources'] },
        other: { part_names: ['question', 'notes'] },
        plain: { part_names: [] },
    };
    w.document.body.innerHTML = `
      <textarea id="prompt-template"></textarea>
      <div id="input-parts-row" style="display: none;"><div id="input-parts"></div></div>
      <div id="input-parts-warning" style="display: none;"></div>
      <table><tbody id="selectedDatasetsContent"></tbody></table>`;
});
const { test, finish } = runner();
const $ = window.$;
const alerts = [];
window.alert = (message) => alerts.push(message);

function tick() {
    return new Promise(resolve => setTimeout(resolve, 0));
}
function select(...datasets) {
    $("#selectedDatasetsContent").html(datasets.map(d => `<tr><td>${d}</td><td>test</td><td>1</td></tr>`).join(""));
}
const boxes = () => $("#input-parts .input-part").map(function () { return `${$(this).val()}:${$(this).is(":checked")}`; }).get();
const visible = (id) => $(id).css("display") !== "none";
const warning = () => $("#input-parts-warning").text();
const sent = () => window.gatherConfig().inputParts;

(async () => {
    await tick();  // the page's ready handler

    test('no dataset selected: no boxes, every part', () => {
        assertEqual(boxes(), [], 'boxes');
        assertEqual(visible("#input-parts-row"), false, 'row shown');
        assertEqual(sent(), null, 'inputParts');
    });

    select('plain');
    await tick();
    test('a dataset without parts: the row stays hidden', () => {
        assertEqual(visible("#input-parts-row"), false, 'row shown');
    });

    select('wp', 'other');
    await tick();
    test('the parts of the selected datasets, all ticked', () => {
        assertEqual(boxes(), ['question:true', 'sources:true', 'notes:true'], 'boxes');
        assertEqual(visible("#input-parts-row"), true, 'row shown');
        assertEqual(sent(), null, 'inputParts');
    });

    test('unticking parts sends the ticked ones; ticking all again sends null', () => {
        $("#input-parts .input-part[value='sources']").prop("checked", false).trigger("change");
        $("#input-parts .input-part[value='notes']").prop("checked", false).trigger("change");
        assertEqual(sent(), ['question'], 'inputParts');
        $("#input-parts .input-part[value='notes']").prop("checked", true).trigger("change");
        $("#input-parts .input-part[value='sources']").prop("checked", true).trigger("change");
        assertEqual(sent(), null, 'inputParts');
    });

    test('the last ticked part stays ticked', () => {
        window.setInputPartsChoice(['question']);
        $("#input-parts .input-part[value='question']").prop("checked", false).trigger("change");
        assertEqual(boxes(), ['question:true', 'sources:false', 'notes:false'], 'boxes');
        assertEqual(sent(), ['question'], 'inputParts');
        assertEqual(alerts.length, 1, 'alerts');
    });

    test('a loaded config sets the choice; one without the key means every part', () => {
        window.fillLLMForm({ prompt_template: '{data}', input_parts: ['sources'] }, false);
        assertEqual(boxes(), ['question:false', 'sources:true', 'notes:false'], 'boxes');
        assertEqual(sent(), ['sources'], 'inputParts');
        window.fillLLMForm({ prompt_template: '{data}' }, false);
        assertEqual(sent(), null, 'inputParts');
    });

    select();
    await tick();
    test('the choice is kept while no dataset is selected', () => {
        window.fillLLMForm({ prompt_template: '{data}', input_parts: ['sources'] }, false);
        assertEqual(boxes(), [], 'boxes');
        assertEqual(sent(), ['sources'], 'inputParts');
    });

    select('wp', 'other');
    await tick();
    test('a {parts[name]} that a selected dataset lacks is warned about', () => {
        window.setInputPartsChoice(null);
        $("#prompt-template").val('{parts[question]} {parts[sources]}').trigger("input");
        assertEqual(visible("#input-parts-warning"), true, 'warning shown');
        assertEqual(warning().includes('no part "sources" in other'), true, warning());
        assertEqual(warning().includes('"question"'), false, warning());
        $("#prompt-template").val('{parts[question]}').trigger("input");
        assertEqual(visible("#input-parts-warning"), false, 'warning shown');
    });

    test('chosen parts that no selected dataset has are warned about', () => {
        window.fillLLMForm({ prompt_template: '{data}', input_parts: ['summary'] }, false);
        assertEqual(warning().includes('(summary) are not parts of the selected datasets'), true, warning());
    });

    finish();
})();
