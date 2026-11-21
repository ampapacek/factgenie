#!/usr/bin/env node
// Tests for the condition filter (M8).
// Usage: node tests/js/test_condition_filter.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['condition-filter.js'], ['ConditionFilter']);
const { test, finish } = runner();
const { document } = window;

const TEXT_OPS = [
    { name: 'contains', label: 'contains' },
    { name: 'not_contains', label: 'does not contain' },
    { name: 'regex', label: 'matches regex' },
    { name: 'missing', label: 'is missing' },
];
const CHOICE_OPS = [{ name: 'eq', label: 'is' }, { name: 'neq', label: 'is not' }, { name: 'contains', label: 'contains' }];
const SCHEMA = {
    fields: [
        { name: 'span_text', label: 'Span text', kind: 'text', span: true, ops: TEXT_OPS },
        { name: 'span_category', label: 'Span category', kind: 'choice', span: true, ops: CHOICE_OPS, options: [{ value: 'Incorrect', label: 'Incorrect' }] },
        { name: 'output', label: 'Output', kind: 'text', ops: TEXT_OPS },
        { name: 'annotator', label: 'Annotator', kind: 'choice', ops: CHOICE_OPS, options: [{ value: 'camp/a1', label: 'Annotator 1' }, { value: 'llm', label: 'llm' }] },
        { name: 'slider', label: 'Slider', kind: 'number', labels: ['Fluency'], ops: [{ name: 'lt', label: '<' }, { name: 'missing', label: 'is missing' }] },
    ],
};
const WITH_SPLIT = {
    fields: [...SCHEMA.fields, { name: 'split', label: 'Split', kind: 'choice', ops: CHOICE_OPS, options: [{ value: 'dev', label: 'dev' }, { value: 'test', label: 'test' }] }],
};

function make(options = {}) {
    const container = document.createElement('div');
    document.body.append(container);
    const calls = [];
    const filter = window.ConditionFilter.create(container, { schema: SCHEMA, onChange: c => calls.push(c), ...options });
    return { container, filter, calls };
}

const rows = container => Array.from(container.querySelectorAll('.condition-filter-row'));

function set(element, value, type = 'change') {
    element.value = value;
    element.dispatchEvent(new window.Event(type, { bubbles: true }));
}

const full = (field, op, value, extra = {}) => ({ field, op, value, sliderLabel: '', spanGroup: '', ...extra });

test('builds one empty row from a schema', () => {
    const { container, filter } = make();
    assertEqual(rows(container).length, 1);
    const fields = Array.from(container.querySelector('.condition-filter-field').options).map(o => o.value);
    assertEqual(fields, ['span_text', 'span_category', 'output', 'annotator', 'slider']);
    assertEqual(filter.getConditions(), [], 'an empty row is not a condition');
    container.remove();
});

test('user edits build a condition and fire onChange', () => {
    const { container, filter, calls } = make();
    const row = rows(container)[0];
    set(row.querySelector('.condition-filter-field'), 'output');
    set(row.querySelector('.condition-filter-text'), 'tram', 'input');
    assertEqual(filter.getConditions(), [full('output', 'contains', 'tram')]);
    assertEqual(calls[calls.length - 1], [full('output', 'contains', 'tram')]);
    container.remove();
});

test('add and remove rows', () => {
    const { container, filter, calls } = make({ conditions: [full('output', 'contains', 'a')] });
    container.querySelector('.condition-filter-add').click();
    assertEqual(rows(container).length, 2);
    rows(container)[0].querySelector('.condition-filter-remove').click();
    assertEqual(rows(container).length, 1);
    assertEqual(filter.getConditions(), []);
    rows(container)[0].querySelector('.condition-filter-remove').click();
    assertEqual(rows(container).length, 1, 'the last row is replaced by an empty one');
    assertEqual(calls.length, 3);
    container.remove();
});

test('"Add condition" waits until every row is complete', () => {
    const { container } = make();
    const add = container.querySelector('.condition-filter-add');
    assertEqual(add.disabled, true, 'the first row is empty');
    const row = rows(container)[0];
    set(row.querySelector('.condition-filter-field'), 'output');
    set(row.querySelector('.condition-filter-text'), 'tram', 'input');
    assertEqual(add.disabled, false);
    add.click();
    assertEqual(add.disabled, true, 'the new row is empty');
    rows(container)[1].querySelector('.condition-filter-remove').click();
    assertEqual(add.disabled, false);
    container.remove();
});

test('incomplete conditions are left out, valueless ops need no value', () => {
    const { filter } = make({
        conditions: [
            full('output', 'contains', ''),
            full('output', 'missing', 'ignored'),
            full('slider', 'lt', '3'),
            full('slider', 'lt', '3', { sliderLabel: 'Fluency' }),
            full('nope', 'contains', 'x'),
        ],
    });
    assertEqual(filter.getConditions(), [full('output', 'missing', ''), full('slider', 'lt', '3', { sliderLabel: 'Fluency' })]);
});

test('setConditions round trip, with typed values on choice fields', () => {
    const { container, filter, calls } = make();
    const conditions = [
        full('span_category', 'eq', 'Incorrect', { spanGroup: '1' }),
        full('span_text', 'regex', '^a', { spanGroup: '2' }),
        full('annotator', 'contains', 'annot'),
        full('annotator', 'eq', 'camp/a1'),
        full('slider', 'lt', '2.5', { sliderLabel: 'Accuracy' }),
    ];
    filter.setConditions(conditions);
    assertEqual(filter.getConditions(), conditions);
    const typed = rows(container)[2].querySelector('.condition-filter-choice-input');
    assertEqual([typed.hidden, typed.value], [false, 'annot']);
    assertEqual(rows(container)[3].querySelector('.condition-filter-choice-input').hidden, true);
    assertEqual(calls, [], 'no onChange from code');
    container.remove();
});

test('choosing Other shows the input for a typed value', () => {
    const { container, filter } = make({ conditions: [full('annotator', 'eq', 'llm')] });
    const row = rows(container)[0];
    set(row.querySelector('.condition-filter-choice-select'), '__other__');
    const input = row.querySelector('.condition-filter-choice-input');
    assertEqual(input.hidden, false);
    set(input, 'Annotator', 'input');
    assertEqual(filter.getConditions(), [full('annotator', 'eq', 'Annotator')]);
    container.remove();
});

test('setSchema returns dropped conditions and keeps valid ones', () => {
    const { container, filter, calls } = make({ schema: WITH_SPLIT, conditions: [full('split', 'eq', 'dev'), full('output', 'contains', 'x')] });
    const fewer = { fields: SCHEMA.fields.filter(f => f.name !== 'annotator') };
    const dropped = filter.setSchema(fewer);
    assertEqual(dropped, [full('split', 'eq', 'dev')]);
    assertEqual(filter.getConditions(), [full('output', 'contains', 'x')]);
    assertEqual(filter.setSchema(WITH_SPLIT), []);
    const fields = Array.from(container.querySelector('.condition-filter-field').options).map(o => o.value);
    assertEqual(fields.includes('split'), true);
    assertEqual(calls, [], 'no onChange from code');
    container.remove();
});

test('relabelled annotator options keep the condition by value', () => {
    const { container, filter } = make({ conditions: [full('annotator', 'eq', 'camp/a1')] });
    const names = JSON.parse(JSON.stringify(SCHEMA));
    names.fields[3].options[0].label = 'real.person';
    assertEqual(filter.setSchema(names), []);
    assertEqual(filter.getConditions(), [full('annotator', 'eq', 'camp/a1')]);
    const select = container.querySelector('.condition-filter-choice-select');
    assertEqual(select.options[select.selectedIndex].textContent, 'real.person');
    container.remove();
});

test('the group selector shows only with two or more span conditions', () => {
    const { container } = make({ conditions: [full('span_text', 'contains', 'a', { spanGroup: '2' }), full('output', 'contains', 'b')] });
    const shown = () => rows(container).map(r => r.querySelector('.condition-filter-group')).filter(Boolean).map(g => g.style.display !== 'none');
    assertEqual(shown(), [false], 'one span condition: hidden');
    assertEqual(rows(container)[0].dataset.spanGroup, '1', 'a lone span condition is in group 1');
    set(rows(container)[1].querySelector('.condition-filter-field'), 'span_category');
    assertEqual(shown(), [true, true], 'two span conditions: shown');
    rows(container)[1].querySelector('.condition-filter-remove').click();
    assertEqual(shown(), [false]);
    container.remove();
});

test('the group selector is on span fields only, and New group adds a group', () => {
    const { container, filter } = make({ conditions: [full('span_text', 'contains', 'a', { spanGroup: '1' }), full('output', 'contains', 'b')] });
    const [spanRow, outputRow] = rows(container);
    assertEqual([Boolean(spanRow.querySelector('.condition-filter-group')), Boolean(outputRow.querySelector('.condition-filter-group'))], [true, false]);
    container.querySelector('.condition-filter-add').click();
    const third = rows(container)[2];
    set(third.querySelector('.condition-filter-field'), 'span_category');
    set(third.querySelector('.condition-filter-choice-select'), 'Incorrect');
    set(third.querySelector('.condition-filter-group'), '__new__');
    assertEqual(filter.getConditions().map(c => [c.field, c.spanGroup]), [['span_text', '1'], ['output', ''], ['span_category', '2']]);
    const groups = Array.from(spanRow.querySelector('.condition-filter-group').options).map(o => o.textContent);
    assertEqual(groups, ['Group 1', 'Group 2', 'New group']);
    container.remove();
});

test('clear leaves one empty row without onChange', () => {
    const { container, filter, calls } = make({ conditions: [full('output', 'contains', 'x'), full('output', 'contains', 'y')] });
    filter.clear();
    assertEqual([rows(container).length, filter.getConditions().length, calls.length], [1, 0, 0]);
    container.remove();
});

test('a valueless op disables the value input', () => {
    const { container } = make({ conditions: [full('output', 'contains', 'x')] });
    const row = rows(container)[0];
    set(row.querySelector('.condition-filter-op'), 'missing');
    assertEqual(row.querySelector('.condition-filter-text').disabled, true);
    container.remove();
});

finish();
