#!/usr/bin/env node
// Tests for the text list builder of the crowdsourcing form (utils.js): filling the cards
// from a stored config and collecting them back.
// Usage: node tests/js/test_text_list_builder.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['utils.js'], ['getTextLists', 'fillTextLists', 'addTextList', 'parseOptionsText', 'optionsToText'], (w) => {
    w.mode = 'crowdsourcing';
    w.document.body.innerHTML = '<div id="textLists"></div>';
});
const { test, finish } = runner();
const $ = window.$;

const STORED = [{
    label: 'What is missing',
    description: 'One fact per item.',
    placeholder: 'Describe it',
    max_items: 5,
    required: true,
    empty_confirmation: true,
    empty_label: 'Nothing missing',
    choice_groups: [
        { label: 'Top 10', multiple: false, required: false, display: 'toggle', default_values: [],
          options: [{ label: 'Yes', code: 'InTop10' }, { label: 'No', code: 'NotInTop10' }] },
        { label: 'Kind', multiple: true, required: true, display: 'choices', default_values: ['A'],
          options: [{ label: 'A', code: null }, { label: 'B', code: null }] },
    ],
}];

test('fill and collect round-trip', () => {
    window.fillTextLists(JSON.parse(JSON.stringify(STORED)));
    assertEqual($('#textLists .text-list').length, 1, 'cards');
    assertEqual($('#textLists .choice-group').length, 2, 'groups');
    assertEqual($('[name=groupOptions]').first().val(), 'Yes=InTop10, No=NotInTop10', 'options text');
    assertEqual($('[name=groupOptions]').last().val(), 'A, B', 'options without codes');
    // key order does not matter
    const sorted = (x) => JSON.parse(JSON.stringify(x, (k, v) => (v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort()) : v)));
    assertEqual(sorted(window.getTextLists()), sorted(STORED), 'collected');
});

test('options text is parsed with and without codes, trimming spaces', () => {
    assertEqual(window.parseOptionsText('  Ano = InTop10 ,Ne,  , Maybe= '), [
        { label: 'Ano', code: 'InTop10' }, { label: 'Ne', code: null }, { label: 'Maybe', code: null },
    ], 'parsed');
});

test('plain string options are shown as labels', () => {
    assertEqual(window.optionsToText(['A', { label: 'B', code: 'b' }]), 'A, B=b', 'text');
});

test('empty max items is null, a number is an integer, empty_label is left out', () => {
    window.fillTextLists([{ label: 'L', max_items: 3 }]);
    assertEqual(window.getTextLists()[0].max_items, 3, 'number');
    window.fillTextLists([{ label: 'L' }]);
    const list = window.getTextLists()[0];
    assertEqual(list.max_items, null, 'null');
    assertEqual('empty_label' in list, false, 'empty_label');
    assertEqual(list.choice_groups, [], 'groups');
});

test('rows without a label are left out; the + button adds a card; no lists give []', () => {
    window.fillTextLists([]);
    assertEqual(window.getTextLists(), [], 'empty');
    window.addTextList();
    assertEqual($('#textLists .text-list').length, 1, 'added');
    assertEqual(window.getTextLists(), [], 'unlabelled card');
});

finish();
