#!/usr/bin/env node
// Tests for browse-filters.js: the filter in the URL, the example to open and the queue of matched examples.
// Usage: node tests/js/test_browse_filters.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['browse-filters.js'], ['BrowseFilters']);
const B = window.BrowseFilters;
const { test, finish } = runner();

const cond = (field, op, value = '', extra = {}) => ({ field, op, value, sliderLabel: '', spanGroup: '', ...extra });

test('the filter survives a round trip through the URL', () => {
    const conditions = [cond('span_text', 'contains', 'a&b "c"', { spanGroup: '2' }), cond('annotator', 'eq', 'camp/a1')];
    const value = B.serialize(conditions, 'any');
    assertEqual(B.parse(`?dataset=d&filters=${encodeURIComponent(value)}`), { conditions, mode: 'any' });
});

test('no conditions means no filters parameter', () => {
    assertEqual(B.serialize([], 'all'), null);
});

test('a broken or empty filters parameter is ignored', () => {
    assertEqual(B.parse('?filters=%7Bnot json'), null);
    assertEqual(B.parse('?dataset=d'), null);
    assertEqual(B.parse(`?filters=${encodeURIComponent('{"conditions":[]}')}`), null);
    assertEqual(B.parse(`?filters=${encodeURIComponent('{"conditions":[{"value":"x"}]}')}`), null);
});

test('an unknown mode is match all; the old list form is read too', () => {
    const raw = JSON.stringify({ conditions: [cond('output', 'contains', 'x')], mode: 'some' });
    assertEqual(B.parse(`?filters=${encodeURIComponent(raw)}`).mode, 'all');
    const list = JSON.stringify([cond('output', 'contains', 'x')]);
    assertEqual(B.parse(`?filters=${encodeURIComponent(list)}`).mode, 'all');
});

test('same ignores nothing but treats no filter and no conditions alike', () => {
    const a = { conditions: [cond('output', 'contains', 'x')], mode: 'all' };
    assertEqual(B.same(a, { conditions: [cond('output', 'contains', 'x')], mode: 'all' }), true);
    assertEqual(B.same(a, { ...a, mode: 'any' }), false);
    assertEqual(B.same(null, { conditions: [], mode: 'any' }), true);
    assertEqual(B.same(a, null), false);
});

const rows = [4, 7, 9].map(example_idx => ({ split: 'test', example_idx, matches: [] }));

test('the named example opens when it is a match, else the first match', () => {
    assertEqual(B.pickExample(rows, 7), 7);
    assertEqual(B.pickExample(rows, '9'), 9);
    assertEqual(B.pickExample(rows, 5), 4);
    assertEqual(B.pickExample(rows, undefined), 4);
    assertEqual(B.pickExample([], 5), null);
});

test('navigation steps through the matched indices of the split', () => {
    const mixed = [...rows, { split: 'dev', example_idx: 1, matches: [] }, { split: 'test', example_idx: 2, matches: [] }];
    const indices = B.indices(mixed, 'test');
    assertEqual(indices, [2, 4, 7, 9]);
    assertEqual(B.neighbour(indices, 5, 1), 7);
    assertEqual(B.neighbour(indices, 5, -1), 4);
    assertEqual(B.neighbour(indices, 9, 1), null);
    assertEqual(B.neighbour(indices, 2, -1), null);
    assertEqual(B.position(indices, 7), 3);
    assertEqual(B.position(indices, 5), 0);
});

test('the count text uses the dataset word', () => {
    assertEqual(B.countText(3, 12, 'story'), 'Matched story 3 / 12');
    assertEqual(B.countText(0, 0, 'story'), 'No story matched');
    assertEqual(B.countText(0, 12, 'story'), '12 matched · this story is not one of them');
});

test('a match finds its column by campaign and key', () => {
    const columns = [{ id: 'c/a1', campaign_id: 'c' }, { id: 'c/a2', campaign_id: 'c' }, { id: 'm/g0', campaign_id: 'm' }];
    assertEqual(B.columnForDetail({ annotator: { campaign_id: 'c', key: 'a2' } }, columns), 'c/a2');
    assertEqual(B.columnForDetail({ annotator: { campaign_id: 'm', key: 'g0' } }, columns), 'm/g0');
    assertEqual(B.columnForDetail({ annotator: { campaign_id: 'm', key: '' } }, columns), 'm/g0');
    assertEqual(B.columnForDetail({ annotator: { campaign_id: 'x', key: 'a1' } }, columns), null);
    assertEqual(B.columnForDetail({}, columns), null);
});

test('the names setting relabels the annotator options and keeps their values', () => {
    const schema = { fields: [{ name: 'annotator', options: [{ value: 'c/a1', label: 'Real', alias: 'Annotator 1' }] }, { name: 'output' }] };
    const out = B.withAnnotatorLabels(schema, o => o.alias);
    assertEqual(out.fields[0].options, [{ value: 'c/a1', label: 'Annotator 1', alias: 'Annotator 1' }]);
    assertEqual(schema.fields[0].options[0].label, 'Real');
});

test('a link opens on the first match inside the output, else on the record', () => {
    assertEqual(B.focusIndex([{ target: 'annotation' }, { target: 'setup' }, { target: 'span' }]), 2);
    assertEqual(B.focusIndex([{ target: 'setup' }, { target: 'annotation' }]), 1);
    assertEqual(B.focusIndex([{ target: 'setup' }]), 0);
    assertEqual(B.focusIndex([]), -1);
    assertEqual(B.focusIndex(null), -1);
});

test('only a record or setup match outlines a whole card', () => {
    assertEqual(['annotation', 'setup', 'span', 'list_item', 'slider', 'output'].map(t => B.isBoxMatch({ target: t })),
        [true, true, false, false, false, false]);
    assertEqual(B.isBoxMatch(null), false);
});

finish();
