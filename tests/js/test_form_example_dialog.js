#!/usr/bin/env node
// Tests of the "Add example to template" dialog of the LLM evaluation form
// (example-annotation.js) on the rendered page: the buttons and spans are
// used as a user uses them; only the layout lookup of the span under the
// mouse is replaced (jsdom has no layout).
// Usage: through pytest (tests/test_form_pages_js.py), which renders the pages;
// by hand: node tests/js/test_form_example_dialog.js <page dir>
const { runner, assertEqual } = require('./lib/env');
const { tick } = require('./lib/page');
const { openPage, selectPreset, pageErrors } = require('./lib/form');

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

function paste(w) {
    buttonWithText(w.$, 'Paste example into prompt template')[0].click();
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

    {
        const w = await openPage(PAGES, 'llm_eval');
        const $ = w.$;
        selectPreset(w, 'llm', 'full.yaml');
        const open = () => buttonWithText($, 'Add example to template')[0].click();
        const annotateButton = () => $('#example-annotate');
        const paste = () => $('#example-paste');
        open();

        test('dialog: wide, the help without the length note, the reasons bullet while reasons are asked', () => {
            assertEqual($('#exampleAnnotation .modal-dialog').hasClass('modal-xl'), true, 'modal-xl');
            const help = $('#example-data').closest('.row').find('small').text().replace(/\s+/g, ' ').trim();
            assertEqual(help, 'Insert the example input data. Try to select an example which is representative of the data you want to annotate.', 'help');
            assertEqual(hidden($('#example-intro-reasons')), false, 'reasons bullet');
            assertEqual($('#nextsteparea').text().includes('Add reasons for each annotation in the table below.'), false, 'no hint under the area');
        });

        test('dialog: "Annotate!" needs the input data and the example text', () => {
            assertEqual(annotateButton().prop('disabled'), true, 'empty');
            $('#example-data').val('Some data').trigger('input');
            assertEqual(annotateButton().prop('disabled'), true, 'data only');
            $('#example-text').val('   ').trigger('input');
            assertEqual(annotateButton().prop('disabled'), true, 'blank text');
            $('#example-text').val('The cat sat').trigger('input');
            assertEqual(annotateButton().prop('disabled'), false, 'both');
        });

        test('dialog: "Paste" is hidden until "Annotate!", which scrolls to the category buttons', () => {
            assertEqual(hidden(paste()), true, 'hidden');
            annotate(w);
            assertEqual([hidden(paste()), paste().prop('disabled')], [false, false], 'shown');
            assertEqual(w.__scrolledTo && w.__scrolledTo.id, 'buttons-area', 'scrolled');
            open();
            assertEqual(hidden(paste()), true, 'hidden again when the dialog is opened again');
            annotate(w);
            assertEqual(hidden(paste()), false, 'shown again');
        });

        drag(w, 0, 4);        // cat
        drag(w, 1, 8);        // sat
        $('#errorarea tr').eq(1).find('.reason-input').val('a verb').trigger('input');
        $('#example-text').val('The cat sat on the mat').trigger('input');
        test('dialog: an edited text disables "Paste" until "Annotate!"', () => {
            assertEqual([paste().prop('disabled'), hidden($('#example-paste-hint'))], [true, false], 'disabled with the hint');
            assertEqual($('#example-paste-hint').text().replace(/\s+/g, ' ').trim(), 'The text changed: press Annotate! again.', 'hint');
        });

        annotate(w);
        test('dialog: appended text keeps every annotation and its reason', () => {
            assertEqual([paste().prop('disabled'), hidden($('#example-paste-hint'))], [false, true], 'free again');
            assertEqual(rows(w), [['Wrong', 'cat'], ['Other', 'sat']], 'table');
            assertEqual($('#errorarea tr').eq(1).find('.reason-input').val(), 'a verb', 'reason kept');
            assertEqual(hidden($('#example-annotate-note')), true, 'no note');
            assertEqual(w.lexical('spanAnnotator').getAnnotations('p-example').map(a => [a.text, a.start]), [['cat', 4], ['sat', 8]], 'spans in the annotator');
        });

        drag(w, 1, 19);  // mat: one row, not two (the listeners are bound once)
        test('dialog: a span added after "Annotate!" again gives one row', () => {
            assertEqual(rows(w), [['Wrong', 'cat'], ['Other', 'sat'], ['Other', 'mat']], 'table');
        });

        $('#example-text').val('The dog sat on the mat').trigger('input');
        annotate(w);
        test('dialog: an edit drops the annotations that no longer fit, with a note', () => {
            assertEqual(rows(w), [['Other', 'sat'], ['Other', 'mat']], 'table');
            assertEqual([hidden($('#example-annotate-note')), $('#example-annotate-note').text()], [false, '1 annotation was removed because the text changed.'], 'note');
        });

        $('#example-data').val('Other data').trigger('input');
        test('dialog: editing the input data changes nothing', () => {
            assertEqual([paste().prop('disabled'), rows(w).length], [false, 2], 'kept');
        });
    }

    {
        const text = 'The cat saw the Cat. Then the cat sat on the cats. Žluť žluť';
        const w = await openDialog('full.yaml', text);
        const $ = w.$;
        annotate(w);
        drag(w, 0, 30);      // the third "cat"
        drag(w, 1, 41, 45);  // "the cats."
        drag(w, 1, 41);      // "the": the fourth one in words, the fifth in characters ("Then")
        drag(w, 0, 56);      // the second "žluť"
        const presetButtons = (i) => $('#errorarea tr').eq(i).find('.example-preset');

        // the expected indexes are what span_matching.locate takes to find each span
        test('output: reason, presets for every annotation and the occurrence index the parser uses', () => {
            assertEqual(output(w).annotations, [
                { reason: '', text: 'cat', type: 0, reason_presets: [], occurence_index: 2 },
                { reason: '', text: 'the cats.', type: 1, reason_presets: [], occurence_index: 0 },
                { reason: '', text: 'the', type: 1, reason_presets: [], occurence_index: 4 },
                { reason: '', text: 'žluť', type: 0, reason_presets: [], occurence_index: 1 },
            ], 'annotations (character granularity: "Then" counts)');
            $('#annotationGranularity').val('words');
            $('#errorarea tr').eq(2).find('.reason-input').trigger('input');
            assertEqual(output(w).annotations.map(a => a.occurence_index), [2, 0, 3, 1], 'word granularity');
        });

        test('output: a row shows the presets of its category; a group keeps one', () => {
            assertEqual(presetButtons(0).map((i, b) => $(b).text()).get(), ['Minor', 'Major', 'In the source'], 'buttons');
            assertEqual(presetButtons(1).length, 0, 'none for a category without presets');
            presetButtons(0).eq(0)[0].click();
            presetButtons(0).eq(2)[0].click();
            presetButtons(0).eq(1)[0].click();  // Major replaces Minor (group Severity)
            assertEqual(output(w).annotations[0].reason_presets, ['Maj', 'InSource'], 'codes');
            assertEqual(presetButtons(0).filter('.active').map((i, b) => $(b).text()).get(), ['Major', 'In the source'], 'active');
            $('#errorarea tr').eq(0).find('.reason-input').val('wrong animal').trigger('input');
            assertEqual(output(w).annotations[0].reason, 'wrong animal', 'reason');
        });

        test('output: the pasted example carries the same annotations', () => {
            $('#prompt-template').val('Prompt.');
            paste(w);
            const pasted = $('#prompt-template').val();
            assertEqual(pasted.startsWith('Prompt.\n\n*Example:*\ninput:\n```\nSome data\n```\ntext:\n```\n' + text + '\n```\noutput:\n```\n'), true, 'block');
            assertEqual(JSON.parse(pasted.split('output:\n```\n')[1]).annotations[0], { reason: 'wrong animal', text: 'cat', type: 0, reason_presets: ['Maj', 'InSource'], occurence_index: 2 }, 'annotation');
        });
    }

    {
        const w = await openDialog('plain.yaml', 'The cat sat');
        const $ = w.$;
        annotate(w);
        drag(w, 0, 4);
        test('reasons off: no Reason column, no reason, no presets, no occurrence index', () => {
            assertEqual($('#errortable .example-reason-col').length, 0, 'no Reason header');
            assertEqual($('#errorarea tr').first().find('td').length, 2, 'two cells');
            assertEqual(output(w).annotations, [{ text: 'cat', type: 0 }], 'output');
            assertEqual(hidden($('#example-intro-reasons')), true, 'no reasons bullet');
        });
    }

    {
        const text = '<b>bold</b> & <i>co</i>';
        const w = await openDialog('plain.yaml', text);
        const $ = w.$;
        annotate(w);
        drag(w, 0, 0);
        test('text as text: markup in the example is shown and stored as typed', () => {
            assertEqual($('#annotationarea b, #annotationarea i').length, 0, 'no elements from the text');
            assertEqual($('#annotationarea .annotatable-paragraph').text().replace(/\s+/g, ' ').trim(), text, 'text');
            assertEqual(rows(w), [['Wrong', '<b>bold</b>']], 'table cell');
            assertEqual($('#errorarea b').length, 0, 'no elements in the table');
            assertEqual(output(w).annotations[0].text, '<b>bold</b>', 'output');
        });
    }

    {
        const w = await openPage(PAGES, 'llm_eval');
        const $ = w.$;
        selectPreset(w, 'llm', 'full.yaml');
        $('#flags').nextAll().find('button')[0].click();
        $('#flags input').last().val('Second flag?').trigger('input');
        buttonWithText($, 'Add example to template')[0].click();
        $('#example-data').val('d').trigger('input');
        $('#example-text').val('t').trigger('input');
        annotate(w);
        test('example fields: two or more of a kind two per row, a single one and text fields one per row', () => {
            assertEqual([$('#example-flags .row-cols-2').length, $('#example-flags .row-cols-2 > .col').length], [1, 2], 'flags in a grid');
            assertEqual($('#example-options .row-cols-2').length, 0, 'one option: no grid');
            assertEqual($('#example-text-fields .row-cols-2').length, 0, 'text fields: no grid');
            $('#example-flags input').eq(1).prop('checked', true).trigger('change');
            assertEqual(output(w).flags, [{ label: 'Is it fluent?', value: false }, { label: 'Second flag?', value: true }], 'flags still collected');
        });
    }

    {
        const w = await openDialog('full.yaml', 'The cat sat');
        const $ = w.$;
        const headers = () => $('#errortable thead th').map((i, th) => $(th).text().trim()).get();
        const note = () => $('#example-annotate-note');
        annotate(w);
        drag(w, 0, 4);
        $('#example-text').val('The cat sat on the mat').trigger('input');
        annotate(w);
        test('note: nothing removed leaves no note, not even "0 annotations"', () => {
            assertEqual([note().text(), hidden(note())], ['', true], 'note');
        });

        test('reasons switched off between two openings: header and cells follow at "Annotate!"', () => {
            assertEqual(headers(), ['Category', 'Text', 'Reason'], 'header with reasons');
            w.confirm = () => true;
            $('#annotateReason')[0].click();  // removes the presets too
            buttonWithText($, 'Add example to template')[0].click();
            annotate(w);
            assertEqual(headers(), ['Category', 'Text'], 'header without reasons');
            assertEqual($('#errorarea tr').first().find('td').length, 2, 'cells');
            assertEqual('reason' in output(w).annotations[0], false, 'output');
            $('#annotateReason')[0].click();
            annotate(w);
            assertEqual(headers(), ['Category', 'Text', 'Reason'], 'header back');
        });
    }

    test('no script errors on the pages, also in the inline handlers', () => {
        assertEqual(pageErrors(), [], 'errors');
    });

    finish();
})();
