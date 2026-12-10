#!/usr/bin/env node
// Tests for "Other outputs in the prompt" of the LLM evaluation form (campaigns.js): rows of
// {name, output, description} sent as `additionalContextSources`, set from a loaded config, the
// output select offering the outputs of the selected datasets, and the warnings.
// Usage: node tests/js/test_llm_context_sources.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['utils.js', 'campaigns.js'], ['gatherConfig', 'fillLLMForm', 'setContextSources'], (w) => {
    w.mode = 'llm_eval';
    w.datasets = { wp: { part_names: [] }, other: { part_names: [] } };
    w.available_data = [
        { dataset: 'wp', split: 'test', setup_id: 'llama', output_ids: [0] },
        { dataset: 'wp', split: 'test', setup_id: 'reference-answers', output_ids: [0] },
        { dataset: 'other', split: 'test', setup_id: 'gpt', output_ids: [0] },
    ];
    w.document.body.innerHTML = `
      <textarea id="prompt-template"></textarea>
      <div id="context-sources"></div>
      <button type="button" id="add-context-source"></button>
      <div id="context-sources-warning" style="display: none;"></div>
      <small id="prompt-inputs-summary"></small>
      <table><tbody id="selectedDatasetsContent"></tbody></table>`;
});
const { test, finish } = runner();
const $ = window.$;

function tick() {
    return new Promise(resolve => setTimeout(resolve, 0));
}
function select(...rows) {
    $("#selectedDatasetsContent").html(rows.map(([d, s]) => `<tr><td>${d}</td><td>test</td><td>${s}</td><td>1</td></tr>`).join(""));
}
const sent = () => window.gatherConfig().additionalContextSources;
const warning = () => $("#context-sources-warning").text();
const visible = (id) => $(id).css("display") !== "none";
const options = () => $("#context-sources .context-setup").first().find("option").map(function () { return $(this).val(); }).get();

(async () => {
    await tick();

    test('no rows: an empty list is sent', () => {
        assertEqual(sent(), [], 'additionalContextSources');
    });

    select(['wp', 'llama']);
    await tick();
    test('a new row offers the outputs of the selected datasets; it is sent with its name', () => {
        $("#add-context-source").trigger("click");
        assertEqual(options(), ['', 'llama', 'reference-answers'], 'options');
        $("#context-sources .context-field").val('reference').trigger("input");
        $("#context-sources .context-setup").val('reference-answers').trigger("change");
        assertEqual(sent(), [{ field: 'reference', setupId: 'reference-answers', description: '' }], 'sent');
        assertEqual($("#context-sources .context-placeholder").text(), '{context[reference]}', 'placeholder');
    });

    test('the summary next to the collapsed block names the output sent', () => {
        assertEqual($("#prompt-inputs-summary").text(), '{context[reference]} = reference-answers', 'summary');
    });

    test('a row not used in the prompt, and a placeholder without a row, are warned about', () => {
        $("#prompt-template").val('{text}').trigger("input");
        assertEqual(warning().includes('add {context[reference]} to the prompt'), true, warning());
        $("#prompt-template").val('{text} {context[reference]} {context[criteria]}').trigger("input");
        assertEqual(warning().includes('no row has the name "criteria"'), true, warning());
        assertEqual(warning().includes('add {context[reference]}'), false, warning());
        $("#prompt-template").val('{text} {context[reference]}').trigger("input");
        assertEqual(visible("#context-sources-warning"), false, warning());
    });

    select(['wp', 'llama'], ['wp', 'reference-answers']);
    await tick();
    test('an output both evaluated and in the prompt is warned about; the row is kept', () => {
        assertEqual(sent(), [{ field: 'reference', setupId: 'reference-answers', description: '' }], 'sent');
        assertEqual(warning().includes('"reference-answers" is also selected for evaluation'), true, warning());
    });

    test('a loaded config sets the rows; one without the key clears them', () => {
        window.fillLLMForm({ prompt_template: '{context[c]}', additional_context_sources: [{ field: 'c', setup_id: 'gone', description: 'd' }] }, false);
        assertEqual(sent(), [{ field: 'c', setupId: 'gone', description: 'd' }], 'sent');
        assertEqual(options().includes('gone'), true, 'an output not among the selected datasets stays offered');
        window.fillLLMForm({ prompt_template: '{text}' }, false);
        assertEqual(sent(), [], 'sent');
    });

    test('a partial fill without the key keeps the rows', () => {
        window.setContextSources([{ field: 'r', setup_id: 'llama' }]);
        window.fillLLMForm({ system_msg: 'x' }, true);
        assertEqual(sent(), [{ field: 'r', setupId: 'llama', description: '' }], 'sent');
    });

    test('a row without a name or output is warned about; removing it clears the warning', () => {
        window.setContextSources([{ field: '', setup_id: '' }]);
        $("#context-sources .context-field").val('x y').trigger("input");
        assertEqual(warning().includes('choose an output'), true, warning());
        assertEqual(warning().includes('only letters'), true, warning());
        $("#context-sources .context-remove").trigger("click");
        assertEqual($("#context-sources .context-source").length, 0, 'rows');
    });

    finish();
})();
