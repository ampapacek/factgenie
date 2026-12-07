#!/usr/bin/env node
// Round trip of the new-campaign forms: a config loaded into the rendered page
// and created without edits sends the same config as before the form rework
// (recorded in form_roundtrip_expected.json at rebuild 6cb9606).
// Usage: through pytest (tests/test_form_pages_js.py), which renders the pages;
// by hand: node tests/js/test_form_roundtrip.js <page dir>
// RECORD=1 writes the expected file instead of comparing.
const fs = require('fs');
const path = require('path');
const { runner, assertEqual } = require('./lib/env');
const { loadPage, tick } = require('./lib/page');
const { openPage, selectPreset, createCampaign } = require('./lib/form');

const PAGES = process.argv[2];
const EXPECTED_FILE = path.join(__dirname, 'form_roundtrip_expected.json');
const { test, finish } = runner();

// key order does not matter
const sorted = (x) => JSON.parse(JSON.stringify(x, (k, v) => (v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort()) : v)));

(async () => {
    const results = {};

    async function run(name, page, steps, keys = ['config', 'baseConfig']) {
        const w = await openPage(PAGES, page);
        for (const [kind, preset] of steps) {
            selectPreset(w, kind, preset);
            await tick();
        }
        const sent = createCampaign(w);
        results[name] = Object.fromEntries(keys.map(key => [key, sent[key]]));
    }

    await run('llm_eval full', 'llm_eval', [['llm', 'full.yaml']]);
    await run('llm_eval plain', 'llm_eval', [['llm', 'plain.yaml']]);
    await run('llm_eval full then plain', 'llm_eval', [['llm', 'full.yaml'], ['llm', 'plain.yaml']]);
    // the base config of an imported human config is new in the form rework: only the config is compared
    await run('llm_eval human', 'llm_eval', [['human', 'human.yaml']], ['config']);
    await run('llm_eval plain then human', 'llm_eval', [['llm', 'plain.yaml'], ['human', 'human.yaml']], ['config']);
    await run('llm_gen full', 'llm_gen', [['llm', 'full.yaml']]);
    await run('crowdsourcing full', 'crowdsourcing', [['human', 'human.yaml']]);
    await run('crowdsourcing full then none', 'crowdsourcing', [['human', 'human.yaml'], ['human', '[None]']]);

    if (process.env.RECORD) {
        fs.writeFileSync(EXPECTED_FILE, JSON.stringify(sorted(results), null, 2) + '\n');
        console.log(`recorded ${EXPECTED_FILE}`);
        return;
    }
    const expected = JSON.parse(fs.readFileSync(EXPECTED_FILE, 'utf8'));
    for (const name of Object.keys(expected)) {
        test(`${name}: the same config as before the rework`, () => {
            for (const key of Object.keys(expected[name])) {
                assertEqual(sorted(results[name][key]), expected[name][key], key);
            }
        });
    }
    finish();
})();
