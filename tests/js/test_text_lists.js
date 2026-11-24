#!/usr/bin/env node
// Tests for text-lists.js: the lists of the annotation page (rows, choices, confirmation, validation, paste).
// Usage: node tests/js/test_text_lists.js (after `npm ci` in tests/js)
const { createWindow, readStatic, runner, assertEqual } = require('./lib/env');

const DEFINITION = {
    label: 'Issues', description: '', placeholder: 'Item', max_items: 2, required: true, empty_confirmation: true,
    empty_label: 'Nothing to add',
    choice_groups: [
        { label: 'Kind', multiple: false, required: true, display: 'choices', default_values: ['A'],
          options: [{ label: 'A', code: null }, { label: 'B', code: null }] },
        { label: 'Switch', multiple: false, required: false, display: 'toggle', default_values: [],
          options: [{ label: 'Yes', code: null }, { label: 'No', code: null }] },
    ],
};

// A fresh page with the lists configured; `annotation_set` and `current_example_idx` are the page's globals.
function page(definition = DEFINITION, annotationSet = []) {
    const window = createWindow([], [], (w) => {
        w.document.body.innerHTML = '<div id="text-lists" hidden></div>';
        w.metadata = { id: 'c1', config: { text_lists: definition ? [definition] : [] } };
        w.structuredClone = (value) => JSON.parse(JSON.stringify(value));
        w.crypto = require('crypto').webcrypto; // jsdom has none
        w.Element.prototype.scrollIntoView = () => {};
        w.annotation_set = annotationSet;
        w.eval('var current_example_idx = 0;');
    });
    window.eval(`${readStatic('text-lists.js')}\n;window.textListsUI = textListsUI;`);
    const ui = window.textListsUI;
    return {
        window, ui, root: window.document.getElementById('text-lists'),
        textareas: () => [...window.document.querySelectorAll('#text-lists textarea')],
        type(node, value) { node.value = value; node.dispatchEvent(new window.Event('input', { bubbles: true })); },
    };
}

const { test, finish } = runner();

test('no lists configured: container stays hidden and empty', () => {
    const p = page(null);
    p.ui.load([]);
    assertEqual([p.root.hidden, p.root.children.length, p.ui.collect()], [true, 0, []]);
});

test('load and collect round-trip keeps ids; a new item gets defaults', () => {
    const p = page();
    p.ui.load([{ label: 'Issues', empty_confirmed: false,
        items: [{ id: 'id-1', text: 'first', choices: [{ label: 'Kind', values: ['B'] }] }] }]);
    assertEqual(p.textareas().length, 2); // the item and one blank row
    p.type(p.textareas()[1], ' second ');
    const items = p.ui.collect()[0].items;
    assertEqual(items.map((i) => i.text), ['first', 'second']);
    assertEqual(items[0].id, 'id-1');
    assertEqual(items[1].choices, [{ label: 'Kind', values: ['A'] }, { label: 'Switch', values: [] }]);
    assertEqual(p.ui.collect()[0].items[0].choices[0].values, ['B']);
});

test('max_items hides the blank row', () => {
    const p = page();
    p.ui.load([]);
    p.type(p.textareas()[0], 'one');
    p.type(p.textareas()[1], 'two');
    assertEqual(p.textareas().length, 2);
    assertEqual(p.ui.collect()[0].items.length, 2);
});

test('toggle: first option | neutral | second option; neutral clears', () => {
    const p = page();
    p.ui.load([]);
    p.type(p.textareas()[0], 'one');
    const inputs = [...p.root.querySelectorAll('input.btn-check')];
    assertEqual(inputs.map((i) => i.value), ['Yes', '', 'No']);
    assertEqual(inputs.map((i) => i.checked), [false, true, false]);
    inputs[0].click();
    assertEqual(p.ui.collect()[0].items[0].choices[1].values, ['Yes']);
    inputs[1].click();
    assertEqual(p.ui.collect()[0].items[0].choices[1].values, []);
});

test('confirmation is disabled while items exist and unchecked', () => {
    const p = page();
    p.ui.load([{ label: 'Issues', empty_confirmed: true, items: [] }]);
    const box = p.root.querySelector('label input[type=checkbox]');
    assertEqual([box.checked, box.disabled, p.ui.collect()[0].empty_confirmed], [true, false, true]);
    p.type(p.textareas()[0], 'one');
    assertEqual([box.checked, box.disabled, p.ui.collect()[0].empty_confirmed], [false, true, false]);
});

test('validate: a required list needs an item or the confirmation', () => {
    const p = page();
    p.ui.load([]);
    assertEqual(p.ui.validate(), false);
    assertEqual(p.root.querySelector('[role=alert]').textContent !== '', true);
    assertEqual(p.ui.validate(true), true); // a skipped example waives it
    p.root.querySelector('label input[type=checkbox]').click();
    assertEqual(p.ui.validate(), true);
});

test('validate: a required choice group needs a value', () => {
    const p = page({ ...DEFINITION, choice_groups: [{ ...DEFINITION.choice_groups[0], default_values: [] }] });
    p.ui.load([]);
    p.type(p.textareas()[0], 'one');
    assertEqual(p.ui.validate(), false);
    p.root.querySelector('input[type=radio]').click();
    assertEqual(p.ui.validate(), true);
});

test('paste from another answer, then Undo', () => {
    const other = { textLists: [{ label: 'Issues', empty_confirmed: false, items: [
        { id: 'x', text: 'from other', choices: [{ label: 'Kind', values: ['B'] }, { label: 'Zzz', values: ['q'] }] }] }] };
    const p = page(DEFINITION, [{}, other]);
    p.ui.load([]);
    const menu = p.root.querySelector('select');
    assertEqual(menu.hidden, false);
    menu.value = 'batch:1';
    menu.dispatchEvent(new p.window.Event('change'));
    const [item] = p.ui.collect()[0].items;
    assertEqual([item.text, item.choices[0].values], ['from other', ['B']]);
    assertEqual(item.id === 'x', false); // a pasted item is a new item
    [...p.root.querySelectorAll('button')].find((b) => b.textContent === 'Undo').click();
    assertEqual(p.ui.collect()[0].items, []);
});

finish();
