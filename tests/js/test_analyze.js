#!/usr/bin/env node
// Tests for analyze.js: the links to Browse, the annotator labels of the tables and the coverage matrix.
// Usage: node tests/js/test_analyze.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(['browse-filters.js', 'annotator-columns.js', 'analyze.js'], ['Analyze', 'AnnotatorColumns', 'BrowseFilters'], w => {
    w.metadata = { id: 'camp' };
});
const $ = window.$;
$.fn.bootstrapTable = function () { return this; };
const { Analyze, AnnotatorColumns, BrowseFilters } = window;
const { test, finish } = runner();

const annotators = [
    { id: 'camp/a1', key: 'a1', kind: 'human', label: 'real.one', alias: 'Annotator 1' },
    { id: 'camp/a2', key: 'a2', kind: 'human', label: 'real.two', alias: 'Annotator 2' },
];
const row = { dataset: 'd', split: 'test', example_idx: 4, setup_id: 's 1' };

function filtersOf(url) {
    return BrowseFilters.parse(new URL(url, 'http://x').search);
}

test('a link without a column has no filter', () => {
    const url = Analyze.browseUrl('/pre', row);
    assertEqual(url, '/pre/browse?dataset=d&split=test&example_idx=4&setup_id=s%201');
    assertEqual(filtersOf(url), null);
    assertEqual(new URL(url, 'http://x').searchParams.get('ann_campaign'), null);
});

test('a link with a column opens and filters on the key-based id, never on a label', () => {
    for (const column of [annotators[0], { id: 'llm-camp', key: '', kind: 'llm', label: 'model' }]) {
        const url = Analyze.browseUrl('', row, column);
        assertEqual(filtersOf(url).conditions.map(c => [c.field, c.op, c.value]), [['annotator', 'eq', column.id]]);
        assertEqual(new URL(url, 'http://x').searchParams.get('ann_campaign'), column.id);
        if (url.includes('real.one') || url.includes('Annotator')) throw new Error('a name is in the link');
    }
});

test('only a saved record puts the annotator in the cell link', () => {
    const link = cell => Analyze.coverageCell('', row, annotators[0], cell).match(/href="([^"]*)"/)[1].replaceAll('&amp;', '&');
    for (const state of ['done', 'empty', 'skipped']) {
        assertEqual(filtersOf(link({ state })).conditions[0].value, 'camp/a1');
    }
    assertEqual(filtersOf(link({ state: 'assigned' })), null);
    assertEqual(filtersOf(link(undefined)), null);
});

test('cells read done, skipped, assigned, a dash, and nothing marked is done with a note', () => {
    const html = state => Analyze.coverageCell('', row, annotators[0], state === 'none' ? undefined : { state });
    assertEqual(['done', 'skipped', 'assigned', 'none'].map(s => />([^<]+)<\/a>/.exec(html(s))[1]), ['done', 'skipped', 'assigned', '–']);
    const empty = html('empty');
    if (!empty.includes('>done</a>') || !empty.includes('nothing marked') || !empty.includes('cov-done')) throw new Error(empty);
    if (html('done').includes('nothing marked')) throw new Error('note on a done cell');
    if (!html('none').includes('cov-none')) throw new Error('no grey class');
});

test('the tooltip names the batch times', () => {
    const html = Analyze.coverageCell('', row, annotators[0], { state: 'done', start: 1700000000, end: 1700000100 });
    if (!html.includes('Batch started') || !html.includes('Batch finished')) throw new Error(html);
});

test('a cell in redo has a badge and says so in the tooltip; a cancelled redo shows nothing', () => {
    const html = redo => Analyze.coverageCell('', row, annotators[0], { state: 'done', redo });
    if (!html('pending').includes('>redo</small>') || !html('pending').includes('In redo, not saved yet')) throw new Error(html('pending'));
    if (!html('completed').includes('>redone</small>') || !html('completed').includes('Redone')) throw new Error(html('completed'));
    if (html(undefined).includes('cov-redo') || html('cancelled').includes('cov-redo')) throw new Error('badge without redo');
});

test('the saved setup choice keeps the setups that exist, else all', () => {
    assertEqual([...Analyze.chosenSetups(['a', 'gone'], ['a', 'b'])], ['a']);
    assertEqual([...Analyze.chosenSetups(null, ['a', 'b'])], ['a', 'b']);
    assertEqual([...Analyze.chosenSetups(['gone'], ['a', 'b'])], ['a', 'b']);
    assertEqual(Analyze.loadSetups('camp'), null); // no usable store in this window: nothing saved, no error
});

test('slider rows hide the ID and preview columns when no row has them', () => {
    const rows = [{ example_idx: 0, setup_id: 's', sliders: { Q: { count: 2, avg: 4, min: 3, max: 5 } }, preview: { id: null, text: '' } }];
    assertEqual(Analyze.sliderExampleRows(rows, ['Q']).columns.map(c => c.title), ['Output', 'Setup', 'Q']);
    rows[0].preview = { id: 'x1', text: 'First words' };
    assertEqual(Analyze.sliderExampleRows(rows, ['Q']).columns.map(c => c.title), ['Output', 'ID', 'Preview', 'Setup', 'Q']);
});

function mountPage() {
    $('body').html('<div id="analyze-page"><div id="annotator-table"></div><div id="coverage-matrix"></div><div id="coverage-setups"></div>' +
        '<label class="annotator-label" data-key="a1"></label></div>');
    window.page = { annotators: annotators, example_label: 'story' };
    window.url_prefix = '';
    window.statistics = {
        by_annotator: [{ key: 'a1', outputs: 2, skipped: 1, avg_spans: 1.5, outputs_with_text: 0, slider_avgs: { Q: 4 } }],
        coverage: {
            annotators: ['a1', 'a2'],
            totals: { a1: { done: 1, skipped: 0, assigned: 0 }, a2: { done: 0, skipped: 0, assigned: 1 } },
            rows: [
                { dataset: 'd', split: 'test', example_idx: 0, setup_id: 's1', shade: 0, done: 1, planned: 2, free: 0, cells: { a1: { state: 'done' }, a2: { state: 'assigned' } } },
                { dataset: 'd', split: 'test', example_idx: 0, setup_id: 's2', shade: 0, done: 0, planned: 1, free: 1, cells: {} },
            ],
        },
    };
    AnnotatorColumns.setShowNames(false);
    Analyze.state = { transposed: false, setups: null };
}

test('the By annotator table has a List items column only when the rows carry it', () => {
    mountPage();
    Analyze.renderAnnotators();
    assertEqual($('#annotator-table thead').text().includes('List items'), false);
    window.statistics.by_annotator[0].list_items = 5;
    Analyze.renderAnnotators();
    const headers = $('#annotator-table thead th').map((_, el) => $(el).text().trim()).get();
    const cells = $('#annotator-table tbody tr:first td').map((_, el) => $(el).text().trim()).get();
    assertEqual(cells[headers.indexOf('List items')], '5');
});

test('annotator labels in the filter, the table and the matrix follow the names toggle', () => {
    mountPage();
    Analyze.renderNames();
    const read = () => [$('.annotator-label').text(), $('#annotator-table tbody td:first').text(), $('#coverage-table thead th').slice(2).map((_, el) => $(el).text()).get().join('|')];
    assertEqual(read()[0], 'Annotator 1');
    assertEqual(read()[1], 'Annotator 1');
    if (!read()[2].startsWith('Annotator 1') || !read()[2].includes('Annotator 2')) throw new Error(read()[2]);
    if ($('body').html().includes('real.')) throw new Error('a real ID is on the page by default');
    $('body').append('<a id="toggle-names-btn"><small></small></a>');
    Analyze.toggleNames();
    assertEqual(read()[0], 'real.one');
    assertEqual(read()[1], 'real.one');
    if (!read()[2].includes('real.two')) throw new Error(read()[2]);
});

test('a viewer who may see names gets them by default; others keep the aliases', () => {
    mountPage();
    $('body').append('<a id="toggle-names-btn"><small>Show annotator IDs</small></a>');
    Analyze.renderNames();
    Analyze.showNamesByDefault();
    assertEqual($('.annotator-label').text(), 'Annotator 1');
    assertEqual(AnnotatorColumns.showNames(), false);
    window.page.can_show_names = true;
    Analyze.showNamesByDefault();
    assertEqual($('.annotator-label').text(), 'real.one');
    assertEqual($('#toggle-names-btn small').text(), 'Show aliases');
    AnnotatorColumns.setShowNames(false);
});

test('the matrix has a row per output, a dash for an output never given, and honours the setup choice', () => {
    mountPage();
    Analyze.renderCoverage();
    assertEqual($('#coverage-table tbody tr').length, 2);
    assertEqual($('#coverage-table tbody tr:eq(1) td.cov-none').length, 2);
    assertEqual($('#coverage-setups button').length, 2);
    Analyze.state.setups = new Set(['s1']);
    Analyze.renderCoverage();
    assertEqual($('#coverage-table tbody tr').length, 1);
});

test('transposed, the annotators are the rows', () => {
    mountPage();
    Analyze.state.transposed = true;
    Analyze.renderCoverage();
    assertEqual($('#coverage-table tbody tr').length, 2);
    assertEqual($('#coverage-table thead th').length, 3); // annotator column + two outputs
    assertEqual($('#coverage-table tbody tr:eq(0) td').length, 2);
});

const bucketTab = {
    id: 'custom-1', title: 'RAG', type: 'buckets', warnings: [], setups: ['s1', 's2'], empty: false,
    buckets: [
        {
            label: 'Collection', short: 'Seafile', description: 'Not <collected>.', unclassified: false,
            counts: { s1: { items: 3, outputs: 2 }, s2: { items: 1, outputs: 1 } },
            entries: [
                { dataset: 'd', split: 'test', setup_id: 's1', example_idx: 0, annotator_key: 'a1', items: [{ kind: 'span', source: 'Missing', text: 'one', detail: 'Not in Seafile' }] },
                { dataset: 'd', split: 'test', setup_id: 's2', example_idx: 3, annotator_key: 'a2', items: [{ kind: 'item', source: 'List', text: 'two', detail: 'Top 10: Ano' }] },
            ],
        },
        { label: 'Unclassified', short: '', description: '', unclassified: true, counts: { s1: { items: 0, outputs: 0 }, s2: { items: 0, outputs: 0 } }, entries: [] },
    ],
};

function mountBucketTab() {
    mountPage();
    $('#analyze-page').append('<div id="custom-1-setups"></div><div id="custom-1-table"></div><div id="custom-1-cards"></div>');
    window.statistics.custom_tabs = [bucketTab];
    Analyze.state.tabSetups = {};
}

test('a bucket tab has a column per shown setup and the description', () => {
    mountBucketTab();
    Analyze.renderCustomTabs();
    const headers = $('#custom-1-table thead th').map((_, el) => $(el).text().trim()).get();
    assertEqual(headers, ['Bucket', 's1', 's2', 'Description']);
    const cells = $('#custom-1-table tbody tr:first td').map((_, el) => $(el).text().trim()).get();
    assertEqual(cells, ['Collection Seafile', '3 in 2 outputs', '1 in 1 output', 'Not <collected>.']);
    assertEqual($('#custom-1-setups button').length, 2);
    assertEqual($('#custom-1-cards .bucket-entry').length, 2);
});

test('the setup chips of a bucket tab hide columns and entries, and leave the coverage choice alone', () => {
    mountBucketTab();
    Analyze.renderCoverage();
    Analyze.renderCustomTabs();
    $('#custom-1-setups button:eq(1)').trigger('click');
    assertEqual($('#custom-1-table thead th').map((_, el) => $(el).text().trim()).get(), ['Bucket', 's1', 'Description']);
    assertEqual($('#custom-1-cards .bucket-entry').length, 1);
    assertEqual([...Analyze.state.setups], ['s1', 's2']);
    assertEqual(Analyze.tabSetupsKey('camp', 'custom-2'), 'analyze-tab-setups-camp-2');
    assertEqual(Analyze.coverageSetupsKey('camp'), 'analyze-coverage-setups-camp');
});

test('an entry names the output and the annotator by alias and links to Browse with its items', () => {
    mountBucketTab();
    Analyze.renderCustomTabs();
    const entry = $('#custom-1-cards .bucket-entry:first');
    if (!entry.text().includes('story 0')) throw new Error(entry.text());
    assertEqual(entry.find('.bucket-annotator').text(), 'Annotator 1');
    if ($('#custom-1-cards').html().includes('real.')) throw new Error('a real ID is in the cards');
    const href = entry.find('a').not('.bucket-item-link').attr('href');
    assertEqual(filtersOf(href).conditions.map(c => c.value), ['camp/a1', 's1', 'Missing', '^one$']);
    if (!href.includes('example_idx=0') || !href.includes('setup_id=s1')) throw new Error(href);
});

test('the export rows hold one row per item of the shown setups, annotators by alias', () => {
    mountBucketTab();
    const all = Analyze.bucketItemRows(bucketTab, ['s1', 's2'], window.page);
    assertEqual(all.header[4], 'story');
    assertEqual(all.rows, [
        ['Collection', 's1', 'd', 'test', 0, 'Annotator 1', 'span', 'Missing', 'one', 'Not in Seafile'],
        ['Collection', 's2', 'd', 'test', 3, 'Annotator 2', 'list item', 'List', 'two', 'Top 10: Ano'],
    ]);
    assertEqual(Analyze.bucketItemRows(bucketTab, ['s2'], window.page).rows.length, 1);
});

test('an item link names the setup and the span or list item, and stays on the annotator without an item', () => {
    const conditions = url => filtersOf(url).conditions.map(c => [c.field, c.op, c.value, c.spanGroup]);
    const span = Analyze.browseUrl('', row, annotators[0], { kind: 'span', source: 'Chybí', text: 'one' });
    assertEqual(conditions(span), [['annotator', 'eq', 'camp/a1', ''], ['setup', 'eq', 's 1', ''],
        ['span_category', 'eq', 'Chybí', '1'], ['span_text', 'regex', '^one$', '1']]);
    const item = Analyze.browseUrl('', row, annotators[0], { kind: 'item', source: 'List', text: 'two' });
    assertEqual(conditions(item).slice(1), [['setup', 'eq', 's 1', ''], ['list_item', 'regex', '^two$', '']]);
    const odd = Analyze.browseUrl('', row, annotators[0], { kind: 'item', source: 'List', text: '[^Z10] (a+b)? $5.' });
    assertEqual(filtersOf(odd).conditions[2].value, '^\\[\\^Z10\\] \\(a\\+b\\)\\? \\$5\\.$');
    assertEqual(conditions(Analyze.browseUrl('', row, annotators[0], { kind: 'span', source: 'C', text: ' ' })), [['annotator', 'eq', 'camp/a1', '']]);
    assertEqual(filtersOf(Analyze.browseUrl('', row, null, { kind: 'span', source: 'C', text: 'x' })), null);
});

test('an entry link names every item, each span in a span group of its own', () => {
    const conditions = url => filtersOf(url).conditions.map(c => [c.field, c.value, c.spanGroup]);
    const url = Analyze.browseUrl('', row, annotators[0], [
        { kind: 'span', source: 'Chybí', text: '①' }, { kind: 'span', source: 'Chybí', text: '②' },
        { kind: 'item', source: 'List', text: 'two' }, { kind: 'span', source: 'C', text: '' }]);
    assertEqual(conditions(url), [['annotator', 'camp/a1', ''], ['setup', 's 1', ''],
        ['span_category', 'Chybí', '1'], ['span_text', '^①$', '1'], ['span_category', 'Chybí', '2'], ['span_text', '^②$', '2'],
        ['list_item', '^two$', '']]);
    assertEqual(filtersOf(url).mode, 'all');
});

test('each item of a bucket card links to itself in Browse', () => {
    mountBucketTab();
    Analyze.renderCustomTabs();
    const links = $('#custom-1-cards .bucket-item-link');
    assertEqual(links.map((_, a) => $(a).text()).get(), ['one', 'two']);
    const href = links.first().attr('href');
    assertEqual(filtersOf(href).conditions.map(c => c.field), ['annotator', 'setup', 'span_category', 'span_text']);
});


// ----- the joint page (several campaigns) -----

const jointPage = {
    campaigns: [{ id: 'hum', letter: 'A' }, { id: 'llm', letter: 'B' }],
    categories: [{ name: 'Wrong', color: 'red' }],
    annotators: [],
};
const jointStatistics = {
    shared_outputs: 2,
    spans: {
        span: [{ category: 0, outputs: 2, campaigns: { hum: { annotation_count: 3, ann_count: 2, avg_count: 0.667, prevalence: 0.5 }, llm: { annotation_count: 2, ann_count: 0, avg_count: 0, prevalence: 0 } } }],
        setup: [{ setup_id: 's1', category: 0, outputs: 2, campaigns: { hum: { annotation_count: 3, ann_count: 2, avg_count: 0.667, prevalence: 0.5 } } }],
        dataset: [],
    },
    extra_fields: [{ label: 'Flag', value: 'yes', counts: { llm: 4 } }],
    sliders: {
        labels: ['Quality'],
        overall: [{ label: 'Quality', campaigns: { hum: { avg: 4, count: 3 }, llm: { avg: 3.5, count: 2 } } }],
        by_setup: [],
        by_example: [{ dataset: 'd', split: 't', setup_id: 's1', example_idx: 0, sliders: { Quality: { llm: { avg: 5, count: 1 } } } }],
    },
};

test('the joint page URL keeps the campaign order', () => {
    assertEqual(Analyze.compareUrl('/p', ['b c', 'a']), '/p/analyze/compare?campaign=b%20c&campaign=a');
});

test('a joint table has a column group per campaign', () => {
    const html = Analyze.jointSpanTablesHtml(jointStatistics.spans, jointPage);
    const tables = $('<div>').html(html).find('table');
    assertEqual(tables.map((_, t) => t.id).get(), ['joint-span-table', 'joint-setup-table', 'joint-dataset-table']);
    const first = tables.first();
    const groups = first.find('thead tr').first().find('th.joint-campaign');
    assertEqual(groups.map((_, th) => [$(th).text(), th.getAttribute('colspan'), th.title]).get(), ['A', '4', 'hum', 'B', '4', 'llm']);
    assertEqual(first.find('thead tr').eq(1).find('th').length, 8);
    const cells = first.find('tbody tr').first().find('td').map((_, td) => $(td).text()).get();
    assertEqual(cells.slice(1), ['2', '3', '2', '0.667', '0.5', '2', '0', '0', '0']);
    // a campaign without a row in a group has empty cells
    const setupCells = tables.eq(1).find('tbody td').map((_, td) => $(td).text()).get();
    assertEqual(setupCells.slice(-4), ['', '', '', '']);
    // each table has the letter legend right above it
    const legends = $('<div>').html(html).find('.joint-legend');
    assertEqual(legends.length, 3);
    assertEqual(legends.first().text(), 'A = hum · B = llm');
    assertEqual(legends.first().next()[0].id, 'joint-span-table');
});

test('joint extra fields and sliders read the right campaign', () => {
    const extra = $('<div>').html(Analyze.jointExtraFieldsHtml(jointStatistics.extra_fields, jointPage));
    assertEqual(extra.find('tbody td').map((_, td) => $(td).text()).get(), ['Flag', 'yes', '', '4']);
    const sliders = Analyze.jointSliderTablesHtml(jointStatistics.sliders, jointPage);
    assertEqual($('<div>').html(sliders.overall).find('tbody td').map((_, td) => $(td).text()).get(), ['Quality', '4', '3', '3.5', '2']);
    assertEqual($('<div>').html(sliders.example).find('tbody td').map((_, td) => $(td).text()).get(), ['0', 's1', '', '5']);
});

// The page script of the joint page: the markup the server renders (ids as in `analyze_compare.html`), then the scripts.
const joint = createWindow(['browse-filters.js', 'annotator-columns.js', 'analyze.js'], ['Analyze'], w => {
    w.document.body.innerHTML = '<div id="analyze-page"><div id="analyze-compare"></div><div id="joint-span-tables"></div>' +
        '<div id="joint-extra-fields"></div><div id="joint-slider-overall"></div><div id="joint-slider-setup"></div><div id="joint-slider-example"></div></div>';
    w.metadata = { id: null, config: { annotation_span_categories: [] } };
    w.page = jointPage;
    w.statistics = jointStatistics;
});
joint.$.fn.bootstrapTable = function () { return this; };

// "Save comparison…" on the joint page and the delete buttons of the Analyze list.
const saving = createWindow(['browse-filters.js', 'annotator-columns.js', 'analyze.js'], ['Analyze'], w => {
    w.document.body.innerHTML = '<button id="save-comparison-btn"></button><small id="save-comparison-status"></small>' +
        '<button class="delete-comparison" data-name="Old one"></button>';
    w.page = { campaigns: [{ id: 'human', letter: 'A' }, { id: 'judge', letter: 'B' }] };
    w.url_prefix = '/pre';
});
const posted = [];
saving.$.ajax = options => {
    posted.push([options.url, JSON.parse(options.data)]);
    return saving.$.Deferred().resolve({ success: true, message: 'Saved as "Mine".' }).promise();
};

test('saving posts the name and the campaigns of the page, in page order', () => {
    saving.prompt = () => '  Mine ';
    saving.$('#save-comparison-btn').trigger('click');
    assertEqual(posted.pop(), ['/pre/analyze/comparisons/save', { name: 'Mine', campaigns: ['human', 'judge'] }]);
    saving.prompt = () => null;
    saving.$('#save-comparison-btn').trigger('click');
    assertEqual(posted.length, 0);
});

test('deleting asks first and posts the name', () => {
    saving.confirm = () => false;
    saving.$('.delete-comparison').trigger('click');
    assertEqual(posted.length, 0);
    saving.confirm = () => true;
    try { saving.$('.delete-comparison').trigger('click'); } catch (e) { /* jsdom has no reload */ }
    assertEqual(posted.pop(), ['/pre/analyze/comparisons/delete', { name: 'Old one' }]);
});

setTimeout(() => {
    test('saving shows the answer', () => {
        assertEqual(saving.$('#save-comparison-status').text(), 'Saved as "Mine".');
        assertEqual(saving.$('#save-comparison-status').hasClass('text-success'), true);
    });
    test('the joint page fills its tables when it loads', () => {
        const $j = joint.$;
        assertEqual($j('#joint-span-tables table').length, 3);
        assertEqual($j('#joint-extra-fields table').length, 1);
        assertEqual($j('#joint-slider-overall table').length, 1);
        assertEqual($j('#joint-slider-example table').length, 1);
    });
    finish();
}, 50);
