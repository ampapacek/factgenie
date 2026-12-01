#!/usr/bin/env node
// Tests for the campaign forms (utils.js, campaigns.js): what the rows and
// editors of the form keep when they are filled.
// Usage: node tests/js/test_campaign_form.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['utils.js', 'campaigns.js'], ['createAnnotationSpanCategoryElem'], (w) => {
    // the scripts read these globals when they load
    w.mode = 'llm_eval';
    w.default_prompts = { llm_eval: '' };
});
const { test, finish } = runner();
const $ = window.$;

test('a category name and description with a quote, < and & come back unchanged', () => {
    const name = 'He said "no" <b> & left';
    const description = 'A "quoted" claim, x < y & y > z';
    const row = window.createAnnotationSpanCategoryElem(name, description);
    assertEqual(row.find("input[name='annotationSpanCategoryName']").val(), name, 'name');
    assertEqual(row.find("input[name='annotationSpanCategoryDescription']").val(), description, 'description');
    assertEqual(row.find('b').length, 0, 'markup from the text');
});

finish();
