#!/usr/bin/env node
// Tests for the text list builder of the crowdsourcing form (utils.js): filling the cards
// from a stored config and collecting them back.
// Usage: node tests/js/test_text_list_builder.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['utils.js'], ['getTextLists', 'fillTextLists', 'addTextList'], (w) => {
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
        { label: 'Top 10', multiple: false, required: false, default_values: [],
          options: [{ label: 'Yes', code: 'InTop10' }, { label: 'No', code: 'NotInTop10' }] },
        { label: 'Kind', multiple: true, required: true, default_values: ['A'],
          options: [{ label: 'A', code: null }, { label: 'B', code: null }] },
    ],
}];
const copy = (x) => JSON.parse(JSON.stringify(x));
// key order does not matter
const sorted = (x) => JSON.parse(JSON.stringify(x, (k, v) => (v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort()) : v)));

test('fill and collect round-trip keeps the settings the builder does not show', () => {
    window.fillTextLists(copy(STORED));
    assertEqual($('#textLists .text-list').length, 1, 'cards');
    assertEqual($('#textLists .choice-group').length, 2, 'choices');
    assertEqual($('[name=groupOptions]').first().val(), 'Yes, No', 'answers without codes');
    assertEqual(sorted(window.getTextLists()), sorted(STORED), 'collected');
});

test('edits: renamed answers lose their code, kept ones keep it', () => {
    window.fillTextLists(copy(STORED));
    $('[name=groupOptions]').first().val(' Yes ,Maybe,, ');
    const group = window.getTextLists()[0].choice_groups[0];
    assertEqual(group.options, [{ label: 'Yes', code: 'InTop10' }, { label: 'Maybe', code: null }], 'answers');
});

test('the empty text is sent only when the tick is allowed and the text is given', () => {
    window.fillTextLists([{ label: 'L' }]);
    let list = window.getTextLists()[0];
    assertEqual(list.empty_confirmation, false, 'off');
    assertEqual('empty_label' in list, false, 'no text');
    assertEqual($('[name=listEmptyLabel]').prop('disabled'), true, 'text field disabled');
    $('[name=listEmptyConfirmation]').prop('checked', true).trigger('change');
    assertEqual($('[name=listEmptyLabel]').prop('disabled'), false, 'text field enabled');
    assertEqual('empty_label' in window.getTextLists()[0], false, 'empty text: server default');
    $('[name=listEmptyLabel]').val('Nic nechybí');
    list = window.getTextLists()[0];
    assertEqual([list.empty_confirmation, list.empty_label], [true, 'Nic nechybí'], 'on');
    assertEqual(list.choice_groups, [], 'no choices');
});

test('rows without a label are left out; the + button adds a card; no lists give []', () => {
    window.fillTextLists([]);
    assertEqual(window.getTextLists(), [], 'empty');
    window.addTextList();
    assertEqual($('#textLists .text-list').length, 1, 'added');
    assertEqual(window.getTextLists(), [], 'unlabelled card');
});

finish();
