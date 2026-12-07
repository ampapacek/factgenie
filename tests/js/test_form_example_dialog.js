#!/usr/bin/env node
// Tests of the "Add example to template" dialog of the LLM evaluation form
// (example-annotation.js) on the rendered page: the buttons and spans are
// used as a user uses them; only the layout lookup of the span under the
// mouse is replaced (jsdom has no layout).
// Usage: through pytest (tests/test_form_pages_js.py), which renders the pages;
// by hand: node tests/js/test_form_example_dialog.js <page dir>
const { runner, assertEqual } = require('./lib/env');
const { tick } = require('./lib/page');
const { openPage, selectPreset } = require('./lib/form');

const PAGES = process.argv[2];
const { test, finish } = runner();

const hidden = (elem) => elem.hasClass('d-none') || elem.css('display') === 'none';
const buttonWithText = ($, text) => $('button').filter((i, b) => $(b).text().replace(/\s+/g, ' ').trim() === text);

// The dialog opened on a page with the given preset, the input data and the example text typed.
async function openDialog(preset, text, data = 'Some data') {
    const w = await openPage(PAGES, 'llm_eval');
    const $ = w.$;
    selectPreset(w, 'llm', preset);
    await tick();
    buttonWithText($, 'Add example to template')[0].click();
    $('#example-data').val(data).trigger('input');
    $('#example-text').val(text).trigger('input');
    return w;
}

function annotate(w) {
    buttonWithText(w.$, 'Annotate!')[0].click();
}

// Drags over the words starting at the code point offsets `start` and `end`
// with category `type` (-1: the eraser), through the page's mouse handlers.
function drag(w, type, start, end = start) {
    const $ = w.$;
    const annotator = w.lexical('spanAnnotator');
    $(`#buttons-area input[data-cat-idx="${type}"]`)[0].click();
    const at = (index) => $(`#annotationarea .annotatable[data-index="${index}"]`).first();
    let target = at(start);
    if (target.length === 0) throw new Error(`no word at ${start}`);
    annotator._findClosestSpan = () => target;
    annotator.throttledFindClosestSpan = () => target;
    const box = $('#annotationarea .annotatable-paragraph').parent();
    box.trigger($.Event('mousedown', { button: 0 }));
    target = at(end);
    box.trigger($.Event('mouseup', { button: 0 }));
}

const output = (w) => JSON.parse(w.$('#outputarea').text());
const rows = (w) => w.$('#errorarea tr').map((i, row) => [w.$(row).find('td').slice(0, 2).map((j, td) => w.$(td).text().trim()).get()]).get();

(async () => {
    {
        //            0   4   8   12 15  19
        const text = 'The cat sat on the mat';
        const w = await openDialog('full.yaml', text);
        annotate(w);
        drag(w, 0, 4);       // "cat" as Wrong
        drag(w, 1, 15, 19);  // "the mat" as Other
        test('erase: two spans are in the table and the output', () => {
            assertEqual(rows(w), [['Wrong', 'cat'], ['Other', 'the mat']], 'table');
            assertEqual(output(w).annotations.map(a => a.text), ['cat', 'the mat'], 'output');
        });
        drag(w, -1, 4);
        test('erase: an erased span leaves the table and the output', () => {
            assertEqual(rows(w), [['Other', 'the mat']], 'table');
            assertEqual(output(w).annotations.map(a => a.text), ['the mat'], 'output');
        });
    }

    finish();
})();
