#!/usr/bin/env node
// Tests for the span annotator and the output renderers.
// Usage: node tests/js/test_renderers.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(undefined, ['SpanAnnotator', 'SpanRenderers']);
const { test, finish } = runner();
const $ = window.$;
const categories = [{ name: 'Error', color: '#f00' }];

// A document as the annotation page builds it.
function annotationPageDoc(text, granularity, ...rest) {
    const annotator = new window.SpanAnnotator();
    annotator.init(granularity, true, categories, false);
    const box = $('<div>', { class: 'annotate-box' }).appendTo(window.document.body);
    const paragraph = $('<p>', { class: 'annotatable-paragraph' }).appendTo(box);
    annotator.addDocument('p0', paragraph, true, text, ...rest);
    return { annotator, box, paragraph };
}

const atom = (paragraph, index) => paragraph.find(`.annotatable[data-index="${index}"]`).last();
const atomIndexes = paragraph => [...new Set(paragraph.find('.annotatable').map((_, el) => Number(el.dataset.index)).get())];
const saved = annotator => annotator.getAnnotations('p0').map(a => [a.start, a.text]);

// Part A: the stored text, counted in code points.

test('offsets after an emoji count code points', () => {
    const text = 'a 😀 bc d';
    const words = annotationPageDoc(text, 'words');
    assertEqual(atomIndexes(words.paragraph), [0, 2, 4, 7]);
    words.annotator._createAnnotation('p0', atom(words.paragraph, 4), atom(words.paragraph, 4));
    assertEqual(saved(words.annotator), [[4, 'bc']]);
    const chars = annotationPageDoc(text, 'chars');
    assertEqual(atomIndexes(chars.paragraph), [0, 1, 2, 3, 4, 5, 6, 7]);
    chars.annotator._createAnnotation('p0', atom(chars.paragraph, 2), atom(chars.paragraph, 4));
    assertEqual(saved(chars.annotator), [[2, '😀 b']]);
    // an annotation after the emoji is highlighted on its own atoms
    chars.annotator.addAnnotations('p0', [{ type: 0, start: 5, text: 'c' }]);
    const highlighted = chars.paragraph.find('.annotatable').filter((_, el) => el.style.background).map((_, el) => Number(el.dataset.index)).get();
    assertEqual(highlighted, [5]);
    $(window.document.body).empty();
});

test('tokens that look like JSON or numbers keep their raw text', () => {
    const { annotator, paragraph } = annotationPageDoc('see [1] {} 0.50 0 end', 'words');
    for (const index of [4, 8, 11, 16]) {
        annotator._createAnnotation('p0', atom(paragraph, index), atom(paragraph, index));
    }
    assertEqual(saved(annotator), [[4, '[1]'], [8, '{}'], [11, '0.50'], [16, '0']]);
    $(window.document.body).empty();
});

test('a selection made backwards ends at the later atom', () => {
    const { annotator, paragraph } = annotationPageDoc('one two three', 'words');
    annotator._createAnnotation('p0', atom(paragraph, 8), atom(paragraph, 0));
    assertEqual(saved(annotator), [[0, 'one two three']]);
    $(window.document.body).empty();
});

test('tags and entities in an output are shown as written', () => {
    for (const granularity of ['words', 'chars']) {
        const text = 'x <b>bold</b> &amp; y';
        const { annotator, paragraph } = annotationPageDoc(text, granularity);
        assertEqual(paragraph.find('b').length, 0, `no element (${granularity})`);
        assertEqual(paragraph.text(), text, `shown text (${granularity})`);
        const last = granularity === 'words' ? 14 : 18;
        annotator._createAnnotation('p0', atom(paragraph, 2), atom(paragraph, last));
        assertEqual(saved(annotator), [[2, '<b>bold</b> &amp;']], granularity);
        $(window.document.body).empty();
    }
});

finish();
