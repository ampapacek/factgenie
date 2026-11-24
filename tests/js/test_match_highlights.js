#!/usr/bin/env node
// Tests for the match highlights (M9).
// Usage: node tests/js/test_match_highlights.js (after `npm ci` in tests/js)
const { createWindow, SCRIPTS, runner, assertEqual } = require('./lib/env');

const window = createWindow([...SCRIPTS, 'match-highlights.js'], ['SpanRenderers', 'SpanAnnotator', 'MatchHighlights']);
const { test, finish } = runner();
const { document } = window;
const MH = window.MatchHighlights;

function box(html) {
    const div = document.createElement('div');
    div.innerHTML = html;
    document.body.append(div);
    return div;
}

function textNodes(element) {
    const walker = document.createTreeWalker(element, 4);
    let n = 0;
    while (walker.nextNode()) n += 1;
    return n;
}

const marks = element => Array.from(element.querySelectorAll('mark.match-mark')).map(m => m.textContent);

function staticOutput(raw, format = 'markdown') {
    const rendered = window.SpanRenderers.renderStatic(raw, format);
    const div = box('');
    div.append(rendered.root);
    return { div, source: { rawText: raw, pieces: MH.piecesFromSegments(rendered.segments) } };
}

test('mark and clear give back the start DOM and a second search finds the text', () => {
    const div = box('<p>The date of the <b>update</b> and a date</p>');
    const before = div.innerHTML;
    const nodes = textNodes(div);
    assertEqual(MH.mark(div, [{ text: 'date', kind: 'text' }]), 3);
    assertEqual(marks(div), ['date', 'date', 'date']);
    MH.clear(div);
    assertEqual(div.innerHTML, before);
    assertEqual(textNodes(div), nodes, 'text nodes');
    assertEqual(MH.mark(div, [{ text: 'date', kind: 'text' }]), 3, 'second search');
    MH.clear(div);
    div.remove();
});

test('a match across Markdown formatting is marked through the source', () => {
    const { div, source } = staticOutput('Built in **twelve** hundred');
    // the server matches the stored (raw) text, so a hit may contain Markdown syntax
    assertEqual(MH.mark(div, [{ text: 'in **twelve** hun', kind: 'text' }], source), 1);
    assertEqual(marks(div).join(''), 'in twelve hun');
    assertEqual(div.querySelector('strong mark').textContent, 'twelve');
    const nodes = textNodes(div);
    MH.clear(div);
    assertEqual(div.textContent, 'Built in twelve hundred');
    assertEqual(MH.mark(div, [{ text: 'twelve', kind: 'text' }], source), 1, 'second search');
    MH.clear(div);
    assertEqual(textNodes(div) <= nodes, true);
    div.remove();
});

test('a word match skips hits inside longer words', () => {
    const plain = box('<p>Roztažením žen a ženy</p>');
    assertEqual(MH.mark(plain, [{ text: 'žen', kind: 'text', word: true }]), 1, 'text nodes');
    MH.clear(plain);
    assertEqual(MH.mark(plain, [{ text: 'žen', kind: 'text' }]), 3, 'without word: every hit');
    plain.remove();
    const { div, source } = staticOutput('Roztažením **žen** a ženy');
    assertEqual(MH.mark(div, [{ text: 'žen', kind: 'text', word: true }], source), 1, 'through the source');
    assertEqual(marks(div).join(''), 'žen');
    div.remove();
});

test('only a hit in the reason is labelled as one', () => {
    const span = { target: 'span', category: 'X', span_text: 'žen', reason: 'why', matched_text: 'žen' };
    const has = detail => MH.label(detail, { fields: [] }).includes('in the span reason');
    assertEqual(has({ ...span, field: 'span_text' }), false, 'span text field');
    assertEqual(has({ ...span, field: 'span_reason' }), true, 'span reason field');
    const { reason, ...textHit } = span;
    assertEqual(has({ ...textHit, field: 'any_text' }), false, 'any text, hit in the span text');
    assertEqual(has({ ...span, field: 'any_text' }), true, 'any text, hit in the reason');
});

test('a span with start marks one of two equal texts', () => {
    const { div, source } = staticOutput('red and red', 'plain');
    assertEqual(MH.mark(div, [{ text: 'red', kind: 'span', start: 8 }], source), 1);
    const mark = div.querySelector('mark');
    assertEqual(mark.classList.contains('match-span'), true);
    assertEqual(mark.previousSibling.data, 'red and ');
    MH.clear(div);
    assertEqual(MH.mark(div, [{ text: 'red', kind: 'span' }], source), 2, 'without start every hit');
    MH.clear(div);
    div.remove();
});

test('atoms of the span annotator get the class', () => {
    const annotator = new window.SpanAnnotator();
    annotator.init('words', true, [{ name: 'Error', color: '#f00' }], false);
    const div = box('');
    const paragraph = window.$('<p>').appendTo(div);
    annotator.addDocument('p0', paragraph, true, 'one two three two', { format: 'plain' });
    const source = { rawText: 'one two three two', pieces: MH.piecesFromAtoms(div) };
    assertEqual(MH.mark(div, [{ text: 'two', kind: 'span', start: 14, focus: true }], source), 1);
    const marked = Array.from(div.querySelectorAll('.match-span')).map(el => el.dataset.index);
    assertEqual(marked, ['14']);
    assertEqual(div.querySelector('.match-focus').dataset.index, '14');
    MH.clear(div);
    assertEqual(div.querySelectorAll('.match-span, .match-focus').length, 0);
    div.remove();
});

test('occurrence marks only the n-th hit and focus the first mark', () => {
    const div = box('<p>a cat, a cat, a cat</p>');
    assertEqual(MH.mark(div, [{ text: 'cat', kind: 'text', occurrence: 1, focus: true }]), 1);
    const mark = div.querySelector('mark');
    assertEqual(mark.classList.contains('match-focus'), true);
    assertEqual(mark.previousSibling.data, 'a cat, a ');
    MH.clear(div);
    assertEqual(MH.mark(div, [{ text: 'cat', kind: 'text', occurrence: 5 }]), 0);
    div.remove();
});

test('closed details around a mark are opened', () => {
    const div = box('<details><summary>More</summary><div>hidden word</div></details><details><div>other</div></details>');
    MH.mark(div, [{ text: 'word', kind: 'text' }]);
    const details = div.querySelectorAll('details');
    assertEqual([details[0].open, details[1].open], [true, false]);
    div.remove();
});

test('text not found returns 0 and does not throw', () => {
    const div = box('<p>nothing</p>');
    assertEqual(MH.mark(div, [{ text: 'missing', kind: 'text' }]), 0);
    assertEqual(MH.mark(div, [{ text: '', kind: 'text' }]), 0);
    assertEqual(MH.mark(null, [{ text: 'x' }]), 0);
    const { div: out, source } = staticOutput('plain text');
    assertEqual(MH.mark(out, [{ text: 'absent', kind: 'text' }], source), 0);
    assertEqual(div.innerHTML, '<p>nothing</p>');
    div.remove();
    out.remove();
});

test('slider and box mark the container itself', () => {
    const row = box('<span>Fluency</span>');
    const card = box('<div>card</div>');
    assertEqual(MH.mark(row, [{ kind: 'slider' }]), 1);
    assertEqual(MH.mark(window.$(card), [{ kind: 'box', focus: true }]), 1);
    assertEqual([row.classList.contains('match-slider'), card.classList.contains('match-box')], [true, true]);
    MH.clear(row);
    MH.clear(card);
    assertEqual(row.className + card.className, '');
    row.remove();
    card.remove();
});

test('clear touches only its container', () => {
    const first = box('<p>word</p>');
    const second = box('<p>word</p>');
    MH.mark(first, [{ text: 'word', kind: 'text' }]);
    MH.mark(second, [{ text: 'word', kind: 'span' }]);
    MH.clear(first);
    assertEqual([marks(first).length, marks(second).length], [0, 1]);
    MH.clear(second);
    first.remove();
    second.remove();
});

const schema = {
    fields: [
        { name: 'span_reason', label: 'Span reason', kind: 'text', ops: [{ name: 'contains', label: 'contains' }] },
        { name: 'output', label: 'Output', kind: 'text', ops: [{ name: 'contains', label: 'contains' }] },
        { name: 'annotator', label: 'Annotator', kind: 'choice', ops: [{ name: 'eq', label: 'is' }] },
        { name: 'slider', label: 'Slider', kind: 'number', ops: [{ name: 'lt', label: '<' }, { name: 'missing', label: 'is missing' }] },
    ],
};
const annotator = { campaign_id: 'camp', key: 'a3', label: 'real.person', alias: 'Annotator 3' };

test('label with and without annotatorLabel never prints a key', () => {
    const span = { field: 'span_reason', op: 'contains', value: 'date', target: 'span', setup_id: 'gpt', annotator, matched_text: 'date', span_text: 'in 2024', category: 'Incorrect', start: 3 };
    assertEqual(MH.label(span, schema), 'Span Incorrect: in 2024 · in the span reason · gpt · real.person');
    assertEqual(MH.label(span, schema, { annotatorLabel: a => a.alias }), 'Span Incorrect: in 2024 · in the span reason · gpt · Annotator 3');
    const who = { field: 'annotator', op: 'eq', value: 'camp/a3', target: 'annotation', setup_id: 'gpt', annotator };
    const text = MH.label(who, schema);
    assertEqual(text, 'Annotator is · gpt · real.person');
    assertEqual(text.includes('a3'), false, 'no key');
    const output = { field: 'output', op: 'contains', value: 'x', target: 'output', setup_id: 'gpt', matched_text: 'A'.repeat(80) };
    assertEqual(MH.label(output, schema), `Output contains ${'A'.repeat(59)}… · gpt`);
    const slider = { field: 'slider', op: 'lt', value: '3', target: 'slider', slider_label: 'Fluency', annotator };
    assertEqual(MH.label(slider, schema), 'Slider Fluency < 3 · real.person');
    assertEqual(MH.label({ ...slider, op: 'missing', value: '' }, schema), 'Slider Fluency is missing · real.person');
});

test('a list item hit names its list and item', () => {
    const schema = { fields: [
        { name: 'list_item', label: 'List item', ops: [{ name: 'contains', label: 'contains' }] },
        { name: 'any_text', label: 'Any text', ops: [{ name: 'contains', label: 'contains' }] },
        { name: 'list:Missing', label: 'List: Missing', kind: 'state', ops: [{ name: 'eq', label: 'is' }], options: [{ value: 'nothing_to_add', label: 'nothing to add' }] },
    ] };
    const hit = { op: 'contains', value: 'price', target: 'list_item', matched_text: 'price', list: 'Missing', item: 2 };
    assertEqual(MH.label({ ...hit, field: 'list_item' }, schema, { recordOnly: true }), 'List item contains price · in list Missing, item 2');
    assertEqual(MH.label({ ...hit, field: 'any_text' }, schema, { recordOnly: true }), 'Any text contains price · in list Missing, item 2');
    const state = { field: 'list:Missing', op: 'eq', value: 'nothing_to_add', target: 'annotation', list: 'Missing' };
    assertEqual(MH.label(state, schema, { recordOnly: true }), 'List: Missing is nothing to add');
});

finish();
