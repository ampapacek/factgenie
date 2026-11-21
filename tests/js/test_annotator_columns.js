#!/usr/bin/env node
// Tests for annotator-columns.js: the columns of an example, their text for a viewer and the boxes a selection shows.
// Usage: node tests/js/test_annotator_columns.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['annotator-columns.js'], ['AnnotatorColumns']);
const $ = window.$;
const C = window.AnnotatorColumns;
const { test, finish } = runner();

const ann = (campaign_id, key, label, extra = {}) => ({ campaign_id, kind: 'human', annotator: { key, label, ...extra } });
const outputs = (...annotations) => [{ setup_id: 's', annotations }];

test('one column per annotator, sorted by label then campaign', () => {
    const columns = C.build(outputs(ann('c2', 'a2', 'Beta'), ann('c1', 'a1', 'Alpha'), ann('c2', 'a1', 'Alpha'), ann('c1', 'a1', 'Alpha')));
    assertEqual(columns.map(c => c.id), ['c1/a1', 'c2/a1', 'c2/a2']);
});

test('columns are sorted by alias, not by the real ID', () => {
    const columns = C.build(outputs(ann('c', 'a1', 'zed', { alias: 'Bravo' }), ann('c', 'a2', 'amy', { alias: 'Alpha' })));
    assertEqual(columns.map(c => c.key), ['a2', 'a1']);
});

test('the same annotator over several setups is one column', () => {
    const columns = C.build([
        { setup_id: 'x', annotations: [ann('c', 'a1', 'A')] },
        { setup_id: 'y', annotations: [ann('c', 'a1', 'A')] },
    ]);
    assertEqual(columns.length, 1);
});

test('an llm column keeps its kind', () => {
    const [column] = C.build(outputs({ campaign_id: 'c', kind: 'llm', annotator: { key: 'g0', label: 'model-x' } }));
    assertEqual([column.kind, column.label, column.alias], ['llm', 'model-x', null]);
});

test('odd characters in an ID are data, not a selector', () => {
    const [column] = C.build(outputs(ann('c.1 "x"/[y]', 'a1', 'A')));
    assertEqual(column.id, 'c.1 "x"/[y]/a1');
});

test('a missing annotator shows as ?', () => {
    const [column] = C.build(outputs({ campaign_id: 'c' }));
    assertEqual([column.label, column.key], ['?', '?']);
});

test('text: alias by default, real ID when names are on, label without alias', () => {
    const withAlias = { label: 'RealId', alias: 'Annotator 1' };
    assertEqual(C.text(withAlias, false), 'Annotator 1');
    assertEqual(C.text(withAlias, true), 'RealId');
    assertEqual(C.text({ label: 'Annotator 1', alias: null }, true), 'Annotator 1');
    assertEqual(C.text({ label: 'model-x' }, false), 'model-x');
});

test('the names toggle starts off and follows setShowNames', () => {
    assertEqual(C.showNames(), false);
    C.setShowNames(true);
    assertEqual(C.text({ label: 'RealId', alias: 'Annotator 1' }), 'RealId');
    C.setShowNames(false);
    assertEqual(C.text({ label: 'RealId', alias: 'Annotator 1' }), 'Annotator 1');
});

test('canShowNames only for true', () => {
    assertEqual([C.canShowNames({ can_show_names: true }), C.canShowNames({}), C.canShowNames(null)], [true, false, false]);
});

// -- selection over a DOM of boxes
function page(columnIds, setups = ['s']) {
    const root = $('<div id="area"></div>');
    for (const setup of setups) {
        const group = $('<div class="output-group"></div>').appendTo(root);
        for (const id of ['original', ...columnIds]) {
            $('<div class="output-box"></div>').attr('data-ann-col', id).appendTo(group);
        }
    }
    return root;
}
const shown = (root, setup = 0) =>
    root.find('.output-group').eq(setup).find('.output-box').filter((_, b) => b.style.display !== 'none').map((_, b) => b.getAttribute('data-ann-col')).get();

for (const count of [3, 5]) {
    const ids = Array.from({ length: count }, (_, i) => `c${i}/a${i}`);
    test(`${count} columns: any selection shows exactly its boxes`, () => {
        const root = page(ids);
        C.applySelection(root, []);
        assertEqual(shown(root), ['original']);
        C.applySelection(root, [ids[0], ids[count - 1]]);
        assertEqual(shown(root), [ids[0], ids[count - 1]]);
        C.applySelection(root, [ids[1]]);
        assertEqual(shown(root), [ids[1]]);
        C.applySelection(root, ids);
        assertEqual(shown(root), ids);
        C.applySelection(root, []);
        assertEqual(shown(root), ['original']);
    });
}

test('a setup without a box for the selection keeps its plain output', () => {
    const root = page(['c0/a0']);
    root.append($('<div class="output-group"><div class="output-box" data-ann-col="original"></div></div>'));
    C.applySelection(root, ['c0/a0']);
    assertEqual(shown(root, 0), ['c0/a0']);
    assertEqual(shown(root, 1), ['original']);
});

finish();
