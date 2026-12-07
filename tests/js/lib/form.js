// Helpers for the tests of the rendered new-campaign pages: the server routes
// the forms call are stubbed, a preset is picked as a user picks it, and the
// create request is caught.
const fs = require('fs');
const path = require('path');
const { loadPage, tick } = require('./page');

const FOLLOW_UP_PROMPT = 'Default follow-up prompt {text}';

// every page opened, for pageErrors()
const opened = [];

// The script errors of the pages opened so far (also of inline handlers), as [page, errors].
function pageErrors() {
    return opened.filter(([, w]) => w.__errors.length > 0).map(([name, w]) => [name, w.__errors]);
}

// The page `name` ("llm_eval", "llm_gen", "crowdsourcing") of the directory
// rendered by tests/test_form_pages_js.py, with the routes stubbed. Requests
// are logged in window.__requests.
async function openPage(dir, name) {
    const imports = JSON.parse(fs.readFileSync(path.join(dir, 'imports.json'), 'utf8'));
    const w = loadPage(path.join(dir, `${name}.html`), (window) => {
        const $ = window.$;
        window.__requests = [];
        const answer = (options) => {
            const data = options.data ? JSON.parse(options.data) : {};
            window.__requests.push({ url: options.url, data });
            if (options.url.endsWith('/llm_eval/import_crowdsourcing_config')) {
                const response = imports[data.name] || { success: false, error: `Crowdsourcing config ${data.name} not found` };
                options.success(JSON.parse(JSON.stringify(response)));
            } else if (options.url.endsWith('/llm_eval/extra_fields_prompt')) {
                const enabled = ['flags', 'options', 'sliders', 'textFields', 'textLists'].some(key => (data[key] || []).length > 0);
                options.success({ enabled, prompt: enabled ? FOLLOW_UP_PROMPT : '' });
            } else if (options.url.endsWith('/create')) {
                window.__created = data;
            }
        };
        $.ajax = answer;
        $.post = answer;
        $.get = () => {};
    });
    opened.push([name, w]);
    // after the page's own $(document).ready handlers, which run in order
    await new Promise(resolve => w.$(resolve));
    await tick();
    return w;
}

// Picks a preset of the kind "llm" (an LLM config, the only kind of the
// LLM gen and crowdsourcing forms) or "human" (a crowdsourcing config in the
// LLM eval form); "[None]" resets the form.
function selectPreset(w, kind, name) {
    const $ = w.$;
    const select = $('#llmConfig').length ? $('#llmConfig') : $('#crowdsourcingConfig');
    const values = select.find('option').map((i, o) => o.value).get();
    const value = name === '[None]' ? name : [`${kind}:${name}`, name].find(v => values.includes(v));
    if (value === undefined) {
        throw new Error(`no preset ${kind}:${name} in ${values.join(', ')}`);
    }
    select.val(value).trigger('change');
}

// Presses "Create campaign" with one data row selected; the request the page sends.
function createCampaign(w) {
    const $ = w.$;
    $('#selectedDatasetsContent').length || $('body').append('<table><tbody id="selectedDatasetsContent"></tbody></table>');
    $('#selectedDatasetsContent').html('<tr><td>ds</td><td>test</td><td>setup</td></tr>');
    w.__created = undefined;
    if (w.mode === 'crowdsourcing') {
        w.createHumanCampaign();
    } else {
        w.createLLMCampaign();
    }
    if (w.__created === undefined) {
        throw new Error(`no create request; alerts: ${JSON.stringify(w.__alerts)}`);
    }
    return w.__created;
}

module.exports = { openPage, selectPreset, createCampaign, pageErrors, FOLLOW_UP_PROMPT };
