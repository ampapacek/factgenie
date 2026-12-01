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

test('a selected column with no record for an output, or a skip, shows no box there; the plain output stands in', () => {
    const root = $('<div><div class="output-group"><div class="output-box" data-ann-col="original"></div>'
        + '<div class="output-box" data-ann-col="a/x" data-empty="missing"></div>'
        + '<div class="output-box" data-ann-col="b/y"></div></div>'
        + '<div class="output-group"><div class="output-box" data-ann-col="original"></div>'
        + '<div class="output-box" data-ann-col="a/x" data-empty="skipped"></div></div></div>');
    C.applySelection(root, ['a/x', 'b/y']);
    assertEqual(shown(root, 0), ['b/y']);
    assertEqual(shown(root, 1), ['original']);
});

test('boxes inside campaign wrappers are selected like direct ones', () => {
    const root = $('<div><div class="output-group"><div class="output-box" data-ann-col="original"></div>'
        + '<div class="output-campaign"><div class="output-box" data-ann-col="a/x"></div></div>'
        + '<div class="output-campaign"><div class="output-box" data-ann-col="b/y"></div></div></div></div>');
    C.applySelection(root, ['b/y']);
    assertEqual(shown(root), ['b/y']);
    C.applySelection(root, ['gone/z']);
    assertEqual(shown(root), ['original']);
});

// -- campaigns
const col = (campaign_id, key) => ({ id: `${campaign_id}/${key}`, campaign_id, key });

test('groupByCampaign orders groups by campaign and keeps the column order inside', () => {
    const columns = [col('b', 'x'), col('a', 'z'), col('b', 'y'), col('a', 'w')];
    const groups = C.groupByCampaign(columns);
    assertEqual(groups.map(g => g.campaign_id), ['a', 'b']);
    assertEqual(groups.map(g => g.columns.map(c => c.key)), [['z', 'w'], ['x', 'y']]);
    assertEqual(C.groupByCampaign([]), []);
});

test('groupByCampaign keeps one group for one campaign', () => {
    assertEqual(C.groupByCampaign([col('a', 'x'), col('a', 'y')]).length, 1);
});

test('campaignChoice checks every campaign, sorted and without duplicates', () => {
    assertEqual(C.campaignChoice(['b', 'a', 'b']), { all: ['a', 'b'], checked: ['a', 'b'] });
    assertEqual(C.campaignChoice(null), { all: [], checked: [] });
});

test('toggleCampaign unchecks and checks again in list order', () => {
    let choice = C.campaignChoice(['a', 'b', 'c']);
    choice = C.toggleCampaign(choice, 'a', false);
    assertEqual(choice.checked, ['b', 'c']);
    choice = C.toggleCampaign(choice, 'a', true);
    assertEqual(choice.checked, ['a', 'b', 'c']);
});

test('the last checked campaign cannot be unchecked', () => {
    let choice = C.toggleCampaign(C.campaignChoice(['a', 'b']), 'a', false);
    const after = C.toggleCampaign(choice, 'b', false);
    assertEqual(after.checked, ['b']);
});

test('an unknown campaign changes nothing', () => {
    const choice = C.campaignChoice(['a', 'b']);
    assertEqual(C.toggleCampaign(choice, 'zzz', false), choice);
});

test('campaignsParam is null while all are checked', () => {
    let choice = C.campaignChoice(['a', 'b']);
    assertEqual(C.campaignsParam(choice), null);
    assertEqual(C.campaignsParam(C.campaignChoice([])), null);
    choice = C.toggleCampaign(choice, 'a', false);
    assertEqual(C.campaignsParam(choice), ['b']);
});

test('campaignShown: unchecked hides, unknown or unloaded shows', () => {
    const choice = C.toggleCampaign(C.campaignChoice(['a', 'b']), 'a', false);
    assertEqual([C.campaignShown(choice, 'a'), C.campaignShown(choice, 'b'), C.campaignShown(choice, 'other')], [false, true, true]);
    assertEqual(C.campaignShown(C.campaignChoice([]), 'a'), true);
});

test('shownColumnIds leaves out the columns of unchecked campaigns', () => {
    const columns = [col('a', 'x'), col('b', 'y')];
    const choice = C.toggleCampaign(C.campaignChoice(['a', 'b']), 'a', false);
    assertEqual(C.shownColumnIds(columns, ['a/x', 'b/y'], choice), ['b/y']);
    assertEqual(C.shownColumnIds(columns, ['a/x', 'b/y'], C.campaignChoice(['a', 'b'])), ['a/x', 'b/y']);
});

test('defaultColumnId is the first column of the first campaign that shows', () => {
    const columns = [col('b', 'x'), col('a', 'z'), col('a', 'w')];
    assertEqual(C.defaultColumnId(columns, C.campaignChoice(['a', 'b'])), 'a/z');
    assertEqual(C.defaultColumnId(columns, C.toggleCampaign(C.campaignChoice(['a', 'b']), 'a', false)), 'b/x');
    assertEqual(C.defaultColumnId([], C.campaignChoice(['a'])), null);
});

finish();
