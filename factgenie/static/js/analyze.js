const metadata = window.metadata;
const campaigns = window.campaigns;

function deleteRow(button) {
    $(button).parent().parent().remove();
}

function getSelectedCampaigns() {
    const selectedCampaigns = $('.btn-check-campaign:checked').map(function () {
        return $(this).data('content');
    }).get();
    return selectedCampaigns;
}

function downloadBlob(data, filename) {
    const blob = new Blob([data], { type: 'application/zip' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename || 'agreement_files.zip';
    document.body.appendChild(a);
    a.click();
    window.URL.revokeObjectURL(url);
    document.body.removeChild(a);
}

function downloadIaaFiles() {
    // get the selected campaigns and ask the backend
    const selectedCombinations = gatherSelectedCombinations();
    const selectedCampaigns = getSelectedCampaigns();

    if (selectedCombinations.length == 0) {
        alert("Please select some data for comparison.");
        return;
    }

    $("#agreement-spinner").show();

    $.post({
        url: `${url_prefix}/compute_agreement`,
        contentType: 'application/json', // Specify JSON content type
        data: JSON.stringify({
            selectedCampaigns: selectedCampaigns,
            combinations: selectedCombinations,
        }),
        xhrFields: {
            responseType: 'blob'  // Set response type to blob for binary data
        },
        success: function (response) {
            downloadBlob(response, 'agreement_files.zip');
            $("#agreement-spinner").hide();
        },
        error: function (response) {
            alert("An error occurred: " + response.responseText);
        }
    });
}


function populateTable(tableId, data, columns) {
    var table = $(`#${tableId} tbody`);
    table.empty(); // Clear existing rows

    for (const obj of data) {
        let row = '<tr>';
        for (const col of columns) {
            if (col === 'annotation_type') {
                row += `<td>
                    <span class="badge" style="background-color: ${metadata.config.annotation_span_categories[obj[col]].color}; color: rgb(253, 253, 253);">
                        ${metadata.config.annotation_span_categories[obj[col]].name}
                    </span>
                </td>`;
            } else {
                row += `<td>${obj[col]}</td>`;
            }
        }
        row += '</tr>';
        table.append(row);
    }
    $(`#${tableId}`).bootstrapTable();
}

function updateComparisonData() {
    const selectedCampaigns = getSelectedCampaigns();

    $('#common-categories').html("None");
    $('#common-examples').html("0");
    $("#selectedDatasetsContent").empty();
    $("#agreement-btn").addClass("disabled")

    // find which category label names are common to all campaigns
    const campaignCategories = selectedCampaigns.map(c => campaigns[c].metadata.config.annotation_span_categories).map(c => c.map(cat => cat.name));
    const commonCategories = campaignCategories.reduce((acc, val) => {
        return acc.filter(x => val.some(y => y === x));
    });

    $('#common-categories').html(
        commonCategories.map(c => `<span class="badge bg-secondary">${c}</span>`).join("\n")
    );

    // Create campaign-annotator group combinations
    const campaignAnnotatorGroups = selectedCampaigns.flatMap(campaign => {
        const campaignData = campaigns[campaign].data;
        const annotatorGroups = [...new Set(campaignData.map(d => d.annotator_group))];
        return annotatorGroups.map(group => ({ campaign, group }));
    });

    // Get examples for each campaign-annotator group combination
    const combinations = campaignAnnotatorGroups.map(({ campaign, group }) =>
        campaigns[campaign].data.filter(d => d.annotator_group === group)
    );

    // Find common examples across all combinations
    const commonExamples = combinations.reduce((acc, val) => {
        return acc.filter(x => val.some(y =>
            y.dataset === x.dataset &&
            y.split === x.split &&
            y.setup_id === x.setup_id
        ));
    });
    const finishedExamples = commonExamples.filter(e => e.status === 'finished');

    // Count examples per dataset-split-setup combination
    const exampleCounts = finishedExamples.reduce((acc, val) => {
        const key = `${val.dataset}|${val.split}|${val.setup_id}`;
        acc[key] = (acc[key] || 0) + 1;
        return acc;
    }, {});

    const filteredExampleCounts = Object.entries(exampleCounts).reduce((acc, [key, count]) => {
        const [dataset, split, setup_id] = key.split('|');
        const groupsWithExample = campaignAnnotatorGroups.filter(({ campaign, group }) => {
            return campaigns[campaign].data.some(d =>
                d.annotator_group === group &&
                d.dataset === dataset &&
                d.split === split &&
                d.setup_id === setup_id &&
                d.status === 'finished'
            );
        });

        if (groupsWithExample.length >= 2) {
            acc[key] = count;
        }
        return acc;
    }, {});

    const comparisonData = Object.entries(filteredExampleCounts).map(([key, count]) => {
        const [dataset, split, setup_id] = key.split('|');
        const groups = campaignAnnotatorGroups
            .map(({ campaign, group }) => `${campaign}:${group}`)
            .join(", ");
        return { dataset, split, setup_id, example_count: count, groups };
    });

    $("#selectedDatasetsContent").html(
        comparisonData.map(d =>
            `<tr>
                <td>${d.dataset}</td>
                <td>${d.split}</td>
                <td>${d.setup_id}</td>
                <td>${d.example_count}</td>
                <td><small>${d.groups}</small></td>
                <td><button type="button" class="btn btn-sm btn-secondary" onclick="deleteRow(this);">x</button></td>
            </tr>`
        ).join("\n")
    );

    $('#common-examples').html(finishedExamples.length);
    $("#agreement-btn").removeClass("disabled");

    return combinations;
}

const fullTableColumns = ['dataset', 'split', 'setup_id', 'example_count', 'annotation_count', 'annotation_type', 'ann_count', 'avg_count', 'prevalence'];
const spanTableColumns = ['example_count', 'annotation_count', 'annotation_type', 'ann_count', 'avg_count', 'prevalence'];
const setupTableColumns = ['setup_id', 'example_count', 'annotation_count', 'annotation_type', 'ann_count', 'avg_count', 'prevalence'];
const datasetTableColumns = ['dataset', 'split', 'example_count', 'annotation_count', 'annotation_type', 'ann_count', 'avg_count', 'prevalence'];
// how often the Agreement tab asks again while gamma is computed in the background
const GAMMA_POLL_MS = 3000;


// ---------------------------------------------------------------------------------------------------------------
// The tabs of the campaign page. `Analyze` holds the pieces that need no page (tested in node); the page code below
// it wires them to `window.page` (what the server says about the viewer and the annotators) and `window.statistics`.
// Annotators are named by `AnnotatorColumns.text`, so one rule decides what a viewer reads. No ID is ever built here:
// a column's `id` is the value the server gave for a Browse filter.
// ---------------------------------------------------------------------------------------------------------------
const Analyze = {
    escape(value) {
        return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
    },

    // The annotator of `page.annotators` with this key; an unknown key is a column that reads "?".
    columnOf(annotators, key) {
        return (annotators || []).find(a => a.key === key) ?? { id: '', key: key, kind: 'human', label: '?', alias: null };
    },

    // The one place that builds a link to Browse. With a column (a cell with a saved record) it names that column
    // (`ann_campaign`: Browse opens it) and adds a filter on that annotator. With `items` of a bucket tab (one
    // `{kind, source, text}` or a list of them) the filter also names their setup and each span (category and exact
    // text, a span group of its own) or list item (exact text, as an anchored regex): Browse marks those items only
    // and focuses the first.
    browseUrl(prefix, row, column, items = null) {
        const part = (name, value) => `${name}=${encodeURIComponent(value)}`;
        let url = `${prefix}/browse?${part('dataset', row.dataset)}&${part('split', row.split)}&${part('example_idx', row.example_idx)}&${part('setup_id', row.setup_id)}`;
        if (column && column.id) {
            url += `&${part('ann_campaign', column.id)}`;
            const conditions = [{ field: 'annotator', op: 'eq', value: column.id }];
            const named = (Array.isArray(items) ? items : items ? [items] : []).filter(i => i && String(i.text ?? '').trim());
            if (named.length) {
                conditions.push({ field: 'setup', op: 'eq', value: row.setup_id });
                let group = 0;
                for (const item of named) {
                    const exact = `^${String(item.text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`;
                    if (item.kind === 'span') {
                        group += 1;
                        conditions.push({ field: 'span_category', op: 'eq', value: item.source, spanGroup: String(group) });
                        conditions.push({ field: 'span_text', op: 'regex', value: exact, spanGroup: String(group) });
                    } else {
                        conditions.push({ field: 'list_item', op: 'regex', value: exact });
                    }
                }
            }
            url += `&${part(BrowseFilters.URL_KEY, BrowseFilters.serialize(conditions, 'all'))}`;
        }
        return url;
    },

    formatTime(seconds) {
        return Number.isFinite(Number(seconds)) && seconds !== null ? new Date(Number(seconds) * 1000).toLocaleString() : '';
    },

    // Only a saved record names the annotator in the link; an assigned cell and "never given" open the output alone.
    SAVED: ['done', 'empty', 'skipped'],
    WORDS: { done: 'done', empty: 'done', skipped: 'skipped', assigned: 'assigned', none: '–' },

    // The redo status of a cell (`cell.redo`), as a badge and as words for the tooltip.
    REDO: { pending: ['redo', 'In redo, not saved yet'], completed: ['redone', 'Redone'] },

    coverageCell(prefix, row, column, cell) {
        const state = cell ? cell.state : 'none';
        const target = this.browseUrl(prefix, row, this.SAVED.includes(state) ? column : null);
        const titles = { done: 'Done', empty: 'Done, nothing marked: saved without spans, flags or text', skipped: 'Skipped', assigned: 'Assigned, not saved', none: 'Never given to this annotator' };
        let title = titles[state];
        if (cell && cell.start) title += `. Batch started ${this.formatTime(cell.start)}`;
        if (cell && cell.end) title += `. Batch finished ${this.formatTime(cell.end)}`;
        const note = state === 'empty' ? '<small class="cov-note">nothing marked</small>' : '';
        const redo = cell && this.REDO[cell.redo];
        if (redo) title += `. ${redo[1]}`;
        const badges = redo ? `<small class="cov-redo cov-redo-${cell.redo}">${redo[0]}</small>` : '';
        const css = `cov-cell cov-${state === 'empty' ? 'done cov-empty' : state}`;
        return `<td class="${css}" title="${this.escape(title)}"><a href="${this.escape(target)}">${this.WORDS[state]}</a>${note}${badges}</td>`;
    },

    // The setups of the coverage rows, in order of appearance.
    setupsOf(rows) {
        return [...new Set(rows.map(r => r.setup_id))];
    },

    // The part of the saved setup choice that still exists; nothing saved (or nothing left) means all setups.
    chosenSetups(saved, setups) {
        const kept = (Array.isArray(saved) ? saved : []).filter(s => setups.includes(s));
        return new Set(kept.length ? kept : setups);
    },

    tableHtml(id, columns, rows) {
        const head = columns.map(c => {
            const align = c.align ? ` data-align="${c.align}"` : '';
            const tip = c.tooltip ? ` data-title-tooltip="${this.escape(c.tooltip)}"` : '';
            return `<th data-sortable="true" data-field="${this.escape(c.field)}"${align}${tip}>${this.escape(c.title)}</th>`;
        }).join('');
        const body = rows.map(cells => `<tr>${cells.map(html => `<td>${html}</td>`).join('')}</tr>`).join('');
        return `<table id="${id}" class="table table-bordered table-hover" data-show-export="true" data-sortable="true"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
    },

    number(value) {
        return value === null || value === undefined ? '' : this.escape(value);
    },

    sliderSummaryColumns() {
        return [
            { field: 'count', title: 'Count', align: 'right', tooltip: 'The number of values.' },
            { field: 'annotators', title: 'Annotators', align: 'right' },
            { field: 'min', title: 'Min', align: 'right' },
            { field: 'max', title: 'Max', align: 'right' },
            { field: 'avg', title: 'Average', align: 'right' },
            { field: 'spread', title: 'Spread', align: 'right', tooltip: 'Standard deviation.' },
        ];
    },

    sliderSummaryCells(row) {
        return ['count', 'annotators', 'min', 'max', 'avg', 'spread'].map(k => this.number(row[k]));
    },

    // The sliders of the rows by example, as one column each: the average; the count, min and max are in the tooltip.
    sliderExampleRows(rows, labels) {
        const hasPreview = rows.some(r => r.preview && (r.preview.text || r.preview.id));
        const columns = [{ field: 'example', title: 'Output', tooltip: 'The index of the example in its split.' }];
        if (hasPreview) {
            columns.push({ field: 'id', title: 'ID' }, { field: 'preview', title: 'Preview' });
        }
        columns.push({ field: 'setup', title: 'Setup' });
        labels.forEach((label, i) => columns.push({ field: `slider${i}`, title: label, align: 'right' }));
        const body = rows.map(row => {
            const cells = [this.escape(row.example_idx)];
            if (hasPreview) {
                const text = (row.preview && row.preview.text) || '';
                cells.push(this.escape((row.preview && row.preview.id) || ''));
                cells.push(`<span class="preview-text" title="${this.escape(text)}">${this.escape(text)}</span>`);
            }
            cells.push(this.escape(row.setup_id));
            for (const label of labels) {
                const s = row.sliders[label];
                cells.push(s ? `<span title="${this.escape(`${s.count} value(s), min ${s.min}, max ${s.max}`)}">${this.escape(s.avg)}</span>` : '');
            }
            return cells;
        });
        return { columns, body };
    },

    // The slider labels of the annotator rows, in the order the statistics give them first.
    annotatorSliderLabels(rows, preferred) {
        const labels = [...(preferred || [])];
        for (const row of rows) {
            for (const label of Object.keys(row.slider_avgs || {})) {
                if (!labels.includes(label)) labels.push(label);
            }
        }
        return labels.filter(l => rows.some(r => (r.slider_avgs || {})[l] !== undefined));
    },

    // The selected setups are remembered in the browser under a key per table; a blocked or empty store changes
    // nothing else.
    loadSetups(storageKey) {
        try {
            return JSON.parse(window.localStorage.getItem(storageKey));
        } catch (e) {
            return null;
        }
    },

    saveSetups(storageKey, setups) {
        try {
            window.localStorage.setItem(storageKey, JSON.stringify([...setups]));
        } catch (e) { }
    },

    coverageSetupsKey(campaignId) {
        return `analyze-coverage-setups-${campaignId}`;
    },

    // `tabId` is `custom-<n>`.
    tabSetupsKey(campaignId, tabId) {
        return `analyze-tab-setups-${campaignId}-${tabId.replace(/^custom-/, '')}`;
    },

    // The table of a bucket tab: one row per bucket, one column per shown setup ("<items> in <outputs> outputs").
    bucketTableRows(tab, shown) {
        const columns = [
            { field: 'bucket', title: 'Bucket' },
            ...shown.map((setup, i) => ({ field: `setup${i}`, title: setup, tooltip: 'Items, and the outputs they are in.' })),
            { field: 'description', title: 'Description' },
        ];
        const body = tab.buckets.map(b => {
            const badge = b.short ? ` <span class="badge bg-secondary">${this.escape(b.short)}</span>` : '';
            const label = b.unclassified ? `<i>${this.escape(b.label)}</i>` : this.escape(b.label);
            const counts = shown.map(s => {
                const c = (b.counts || {})[s] || { items: 0, outputs: 0 };
                return `${this.escape(c.items)} in ${this.escape(c.outputs)} output${c.outputs === 1 ? '' : 's'}`;
            });
            return [label + badge, ...counts, this.escape(b.description)];
        });
        return { columns, body };
    },

    // The cards of a bucket tab: one collapsed block per bucket with its entries of the shown setups.
    bucketCardsHtml(tab, shown, page, prefix) {
        return tab.buckets.map(b => {
            const entries = b.entries.filter(e => shown.includes(e.setup_id));
            const blocks = entries.map(e => {
                const column = this.columnOf(page.annotators, e.annotator_key);
                const items = e.items.map(i => `<li><span class="badge bg-light text-dark border">${this.escape(i.source)}</span> ` +
                    `<a class="bucket-item-link" title="Show this item in Browse" href="${this.escape(this.browseUrl(prefix, e, column, i))}">${this.escape(i.text)}</a>` +
                    (i.detail ? ` <small class="text-muted">${this.escape(i.detail)}</small>` : '') + '</li>').join('');
                return `<div class="border rounded p-2 mb-2 bucket-entry"><div><b>${this.escape(`${page.example_label} ${e.example_idx}`)}</b> ` +
                    `<small>${this.escape(e.setup_id)}</small> · <span class="bucket-annotator">${this.escape(AnnotatorColumns.text(column))}</span> · ` +
                    `<a href="${this.escape(this.browseUrl(prefix, e, column, e.items))}" title="Show the items of this bucket in Browse">Open in Browse</a></div><ul class="mb-0">${items}</ul></div>`;
            }).join('');
            const description = b.description ? `<p class="small text-muted mb-2">${this.escape(b.description)}</p>` : '';
            return `<details class="mb-2 bucket-card"><summary>${this.escape(b.label)}</summary>` +
                `<div class="mt-2">${description}${blocks}</div></details>`;
        }).join('');
    },

    // The items of a bucket tab as export rows, one per item of the shown setups; annotators by the names setting.
    bucketItemRows(tab, shown, page) {
        const header = ['Bucket', 'Setup', 'Dataset', 'Split', page.example_label || 'Example', 'Annotator', 'Kind',
            'Category or list', 'Text', 'Detail'];
        const rows = [];
        for (const b of tab.buckets) {
            for (const e of b.entries.filter(x => shown.includes(x.setup_id))) {
                const annotator = AnnotatorColumns.text(this.columnOf(page.annotators, e.annotator_key));
                for (const i of e.items) {
                    rows.push([b.label, e.setup_id, e.dataset, e.split, e.example_idx, annotator,
                        i.kind === 'span' ? 'span' : 'list item', i.source, i.text, i.detail || '']);
                }
            }
        }
        return { header, rows };
    },

    // Downloads the items of a bucket tab (`csv` or `excel`) through a table that exists only for the export.
    exportBucketItems(tabId, type) {
        const tab = (window.statistics.custom_tabs || []).find(t => t.id === tabId);
        if (!tab) return;
        const shown = tab.setups.filter(s => (this.state.tabSetups[tab.id] || new Set(tab.setups)).has(s));
        const { header, rows } = this.bucketItemRows(tab, shown, window.page);
        const cell = (tag, v) => `<${tag}>${this.escape(v)}</${tag}>`;
        const table = $(`<table style="position:absolute;left:-10000px"><thead><tr>${header.map(h => cell('th', h)).join('')}</tr></thead>` +
            `<tbody>${rows.map(r => `<tr>${r.map(v => cell('td', v)).join('')}</tr>`).join('')}</tbody></table>`).appendTo('body');
        const title = String(tab.title || tab.id).replace(/[^\p{L}\p{N}_-]+/gu, '-');
        table.tableExport({ type: type, fileName: `${window.metadata.id}-${title}-items` });
        table.remove();
    },

    // ----- the page -----

    state: { transposed: false, setups: null, tabSetups: {} },

    toggleNames() {
        AnnotatorColumns.setShowNames(!AnnotatorColumns.showNames());
        $('#toggle-names-btn small').text(AnnotatorColumns.showNames() ? 'Show aliases' : 'Show annotator IDs');
        this.renderNames();
    },

    // Whoever may see the real IDs gets them by default; the button switches to the aliases.
    showNamesByDefault() {
        if (!AnnotatorColumns.canShowNames(window.page)) return;
        AnnotatorColumns.setShowNames(true);
        $('#toggle-names-btn small').text('Show aliases');
        $('.annotator-label').each((_, el) => $(el).text(this.nameOf(el.getAttribute('data-key'))));
    },

    nameOf(key) {
        return AnnotatorColumns.text(this.columnOf(window.page.annotators, key));
    },

    renderNames() {
        $('.annotator-label').each((_, el) => $(el).text(this.nameOf(el.getAttribute('data-key'))));
        this.renderAnnotators();
        this.renderCoverage();
        this.renderCustomTabs();
    },

    // Gamma takes seconds, so the Agreement tab asks for it when it is first shown (same annotator selection).
    loadGamma() {
        const agreement = window.statistics.agreement;
        if (!agreement || !agreement.gamma || this.state.gammaAsked) return;
        this.state.gammaAsked = true;
        const params = new URLSearchParams(window.location.search);
        params.delete('tab');
        const url = window.page && window.page.gamma_url
            ? `${window.page.gamma_url}?${params}`
            : `${window.url_prefix}/analyze/agreement/gamma/${encodeURIComponent(window.metadata.id)}?${params}`;
        const dash = why => `<span class="text-muted" title="${this.escape(why)}">—</span>`;
        const value = (v, why) => (v === null || v === undefined) ? dash(why) : this.escape(v);
        const noGamma = 'No shared output where both marked spans.';
        const gammaFailed = 'Gamma could not be computed for this pair.';
        const gammaCells = '#agreement-gamma-value, .agreement-gamma-cell, .agreement-gamma-mean, .agreement-gamma-group';
        const ask = () => $.getJSON(url).done(result => {
            // a background job on the server: show its progress and ask again
            if (result && result.pending) {
                const progress = result.total ? ` ${this.escape(result.done)}/${this.escape(result.total)} pairs` : '';
                $(gammaCells).html(`<span class="text-muted" title="Gamma is computed in the background.">computing…${progress}</span>`);
                setTimeout(ask, GAMMA_POLL_MS);
                return;
            }
            if (!result) {
                $('#agreement-gamma-value, .agreement-gamma-cell, .agreement-gamma-mean, .agreement-gamma-group').html(dash('Gamma could not be computed.'));
                return;
            }
            // the joint page: across and within campaigns
            $('.agreement-gamma-group').each((_, el) => {
                const group = el.getAttribute('data-group') || null;
                const row = (result.groups || []).find(g => (g.group || null) === group);
                const gamma = row ? row.gamma : { value: null, pairs: 0 };
                $(el).html(`${value(gamma.value, gamma.pairs ? noGamma : 'No pair of raters here.')} <small class="text-muted">(${this.escape(gamma.pairs)})</small>`);
            });
            $('#agreement-gamma-value').html(value(result.average.value, noGamma));
            $('#agreement-gamma-pairs').text(result.average.pairs);
            const sums = {};
            $('.agreement-gamma-cell').each((_, el) => {
                const a = el.getAttribute('data-a'), b = el.getAttribute('data-b');
                const pair = result.pairs.find(p => (p.a === a && p.b === b) || (p.a === b && p.b === a));
                const gamma = pair ? pair.gamma : null;
                $(el).html(value(gamma, pair && pair.failed ? gammaFailed : noGamma));
                if (gamma === null || gamma === undefined) return;
                el.style.backgroundColor = `rgba(25, 135, 84, ${(Math.max(0, gamma) * 0.6).toFixed(2)})`;
                (sums[a] = sums[a] || []).push(gamma);
            });
            $('.agreement-gamma-mean').each((_, el) => {
                const values = sums[el.getAttribute('data-key')] || [];
                const mean = values.length ? Math.round(values.reduce((x, y) => x + y, 0) / values.length * 1000) / 1000 : null;
                $(el).html(value(mean, noGamma));
            });
        }).fail(() => {
            $(gammaCells).html(dash('Gamma could not be computed.'));
        });
        ask();
    },

    renderSliders() {
        const sliders = window.statistics.sliders;
        if (!sliders || $('#slider-overall').length === 0) return;
        const summary = this.sliderSummaryColumns();
        const lead = (field, title) => ({ field, title });
        $('#slider-overall').html(this.tableHtml('slider-overall-table', [lead('label', 'Slider'), ...summary],
            sliders.overall.map(r => [this.escape(r.label), ...this.sliderSummaryCells(r)])));
        $('#slider-setup').html(this.tableHtml('slider-setup-table', [lead('setup', 'Setup'), lead('label', 'Slider'), ...summary],
            sliders.by_setup.map(r => [this.escape(r.setup_id), this.escape(r.label), ...this.sliderSummaryCells(r)])));
        const example = this.sliderExampleRows(sliders.by_example, sliders.labels);
        $('#slider-example').html(this.tableHtml('slider-example-table', example.columns, example.body));
        $('#slider-overall-table, #slider-setup-table, #slider-example-table').bootstrapTable();
    },

    renderAnnotators() {
        const rows = window.statistics.by_annotator;
        if (!rows || $('#annotator-table').length === 0) return;
        const labels = this.annotatorSliderLabels(rows, (window.statistics.sliders || {}).labels);
        const withLists = rows.some(r => r.list_items !== undefined);
        const columns = [
            { field: 'annotator', title: 'Annotator' },
            { field: 'outputs', title: 'Outputs', align: 'right', tooltip: 'Saved records that were not skipped.' },
            { field: 'skipped', title: 'Skipped', align: 'right' },
            { field: 'avg_spans', title: 'Avg. spans', align: 'right', tooltip: 'Spans per output.' },
            { field: 'with_text', title: 'Outputs with text', align: 'right', tooltip: 'Outputs with a filled text field.' },
            ...(withLists ? [{ field: 'list_items', title: 'List items', align: 'right', tooltip: 'Items in the text lists of the outputs.' }] : []),
            ...labels.map((label, i) => ({ field: `slider${i}`, title: label, align: 'right' })),
        ];
        const body = rows.map(r => [
            this.escape(this.nameOf(r.key)), this.escape(r.outputs), this.escape(r.skipped), this.escape(r.avg_spans),
            this.escape(r.outputs_with_text), ...(withLists ? [this.escape(r.list_items ?? 0)] : []), ...labels.map(l => this.number(r.slider_avgs[l])),
        ]);
        $('#annotator-table').html(this.tableHtml('annotator-stats-table', columns, body));
        $('#annotator-stats-table').bootstrapTable();
    },

    // One chip per setup in `holder`; a click switches the setup, saves the choice under `storageKey` and hands the
    // new set to `onChange`. The last shown setup cannot be hidden.
    renderSetupChips(holder, setups, chosen, storageKey, onChange) {
        holder = $(holder).empty();
        if (setups.length < 2) return;
        for (const setup of setups) {
            $('<button type="button" class="btn btn-sm cov-chip">').addClass(chosen.has(setup) ? 'btn-secondary' : 'btn-outline-secondary')
                .text(setup).attr('title', 'Show or hide this setup')
                .on('click', () => {
                    const next = new Set(chosen);
                    next.has(setup) ? next.delete(setup) : next.add(setup);
                    if (next.size === 0) return;
                    this.saveSetups(storageKey, next);
                    onChange(next);
                }).appendTo(holder);
        }
    },

    renderCustomTabs() {
        for (const tab of window.statistics.custom_tabs || []) this.renderBucketTab(tab);
    },

    renderBucketTab(tab) {
        if ($(`#${tab.id}-table`).length === 0) return;
        const key = this.tabSetupsKey(window.metadata.id, tab.id);
        const all = this.state.tabSetups || (this.state.tabSetups = {});
        if (!all[tab.id]) all[tab.id] = this.chosenSetups(this.loadSetups(key), tab.setups);
        this.renderSetupChips(`#${tab.id}-setups`, tab.setups, all[tab.id], key, next => {
            all[tab.id] = next;
            this.renderBucketTab(tab);
        });
        const shown = tab.setups.filter(s => all[tab.id].has(s));
        const table = this.bucketTableRows(tab, shown);
        $(`#${tab.id}-table`).html(this.tableHtml(`${tab.id}-buckets-table`, table.columns, table.body));
        $(`#${tab.id}-buckets-table`).bootstrapTable();
        $(`#${tab.id}-cards`).html(this.bucketCardsHtml(tab, shown, window.page, window.url_prefix));
    },

    renderCoverage() {
        const coverage = window.statistics.coverage;
        if (!coverage || $('#coverage-matrix').length === 0) return;
        const page = window.page;
        const setups = this.setupsOf(coverage.rows);
        const key = this.coverageSetupsKey(window.metadata.id);
        if (this.state.setups === null) {
            this.state.setups = this.chosenSetups(this.loadSetups(key), setups);
        }
        this.renderSetupChips('#coverage-setups', setups, this.state.setups, key, next => {
            this.state.setups = next;
            this.renderCoverage();
        });

        const rows = coverage.rows.filter(r => this.state.setups.has(r.setup_id));
        const columns = coverage.annotators.map(key => this.columnOf(page.annotators, key));
        const prefix = window.url_prefix;
        const outputName = r => `${page.example_label} ${r.example_idx}`;
        const outputHead = r => `${this.escape(outputName(r))}<br><small>${this.escape(r.setup_id)}</small>`;
        const share = r => `${r.done}/${r.planned}${r.free ? ` <small title="Rows nobody holds yet">(${r.free} free)</small>` : ''}`;
        const totalsOf = c => {
            const t = coverage.totals[c.key] || {};
            return `<small>${t.done || 0} done, ${t.skipped || 0} skipped, ${t.assigned || 0} assigned</small>`;
        };

        let html;
        if (!this.state.transposed) {
            const head = `<th class="cov-sticky">Output</th><th>Done/planned</th>${columns.map(c => `<th>${this.escape(AnnotatorColumns.text(c))}<br>${totalsOf(c)}</th>`).join('')}`;
            const body = rows.map(r => `<tr class="cov-shade-${r.shade}"><th class="cov-sticky">${outputHead(r)}</th><td>${share(r)}</td>${columns.map(c => this.coverageCell(prefix, r, c, r.cells[c.key])).join('')}</tr>`).join('');
            html = `<thead><tr>${head}</tr></thead><tbody>${body}</tbody>`;
        } else {
            const head = `<th class="cov-sticky">Annotator</th>${rows.map(r => `<th class="cov-shade-${r.shade}">${outputHead(r)}<br><small>${share(r)}</small></th>`).join('')}`;
            const body = columns.map(c => `<tr><th class="cov-sticky">${this.escape(AnnotatorColumns.text(c))}<br>${totalsOf(c)}</th>${rows.map(r => this.coverageCell(prefix, r, c, r.cells[c.key])).join('')}</tr>`).join('');
            html = `<thead><tr>${head}</tr></thead><tbody>${body}</tbody>`;
        }
        $('#coverage-matrix').html(`<table id="coverage-table" class="table table-bordered cov-table">${html}</table>`);
    },

    // ----- several campaigns on one page (`/analyze/compare`) -----

    // The URL of the joint page for these campaign IDs, in this order.
    compareUrl(prefix, ids) {
        return `${prefix}/analyze/compare?${ids.map(id => `campaign=${encodeURIComponent(id)}`).join('&')}`;
    },

    // One line naming the campaign of each letter ("A = id · B = id"), repeated above the joint tables so the letters
    // can be read without scrolling back to the list at the top. Same markup as `campaign_legend` in the templates.
    jointLegendHtml(campaigns) {
        const items = campaigns.map(c => `<b>${this.escape(c.letter)}</b> = ${this.escape(c.id)}`).join(' · ');
        return `<div class="small text-muted joint-legend mb-1">${items}</div>`;
    },

    // A table with a column group per campaign: `keys` are the leading columns (`{title, cell(row)}`), `values` the
    // columns repeated for each campaign (`{title, cell(value, row), tooltip?}`, `value` being `campaignOf(row, id)`).
    // The first header row names the campaigns by letter, the second the columns; a legend line comes first.
    jointTableHtml(id, keys, campaigns, values, rows, campaignOf = (row, cid) => (row.campaigns || {})[cid]) {
        const head1 = keys.map(k => `<th rowspan="2">${this.escape(k.title)}</th>`).join('') +
            campaigns.map(c => `<th colspan="${values.length}" class="text-center joint-campaign joint-group-start" title="${this.escape(c.id)}">${this.escape(c.letter)}</th>`).join('');
        // the first column of each campaign group carries the separating double line
        const start = i => (i === 0 ? ' joint-group-start' : '');
        const head2 = campaigns.map(() => values.map((v, i) => {
            const tip = v.tooltip ? ` title="${this.escape(v.tooltip)}"` : '';
            return `<th class="text-end${start(i)}"${tip}>${this.escape(v.title)}</th>`;
        }).join('')).join('');
        const body = rows.map(row => '<tr>' + keys.map(k => `<td>${k.cell(row)}</td>`).join('') +
            campaigns.map(c => values.map((v, i) => {
                const value = campaignOf(row, c.id);
                return `<td class="text-end${start(i)}">${value === undefined || value === null ? '' : v.cell(value, row)}</td>`;
            }).join('')).join('') + '</tr>').join('');
        return this.jointLegendHtml(campaigns) + `<table id="${id}" class="table table-bordered table-hover table-sm joint-table"><thead><tr>${head1}</tr><tr>${head2}</tr></thead><tbody>${body}</tbody></table>`;
    },

    categoryBadge(categories, index) {
        const category = (categories || [])[index] || { name: String(index) };
        return `<span class="badge" style="background-color: ${this.escape(category.color || '#6c757d')}; color: rgb(253, 253, 253);">${this.escape(category.name)}</span>`;
    },

    // The three span tables of the joint page (by category, by setup, by dataset) as HTML.
    jointSpanTablesHtml(spans, page) {
        const category = { title: 'Category', cell: r => this.categoryBadge(page.categories, r.category) };
        const outputs = { title: 'Shared outputs', cell: r => this.escape(r.outputs) };
        const values = [
            { title: 'Annotations', cell: v => this.escape(v.annotation_count), tooltip: 'Annotations of the shared outputs (skipped ones left out).' },
            { title: 'Count', cell: v => this.escape(v.ann_count), tooltip: 'Spans of the category.' },
            { title: 'Avg.', cell: v => this.number(v.avg_count), tooltip: 'Spans of the category per annotation.' },
            { title: 'Prevalence', cell: v => this.number(v.prevalence), tooltip: 'The share of annotations with a span of the category.' },
        ];
        const tables = [
            ['joint-span-table', 'By span categories', [category, outputs], spans.span],
            ['joint-setup-table', 'By setups', [{ title: 'Setup', cell: r => this.escape(r.setup_id) }, category, outputs], spans.setup],
            ['joint-dataset-table', 'By datasets', [{ title: 'Dataset', cell: r => this.escape(r.dataset) }, { title: 'Split', cell: r => this.escape(r.split) }, category, outputs], spans.dataset],
        ];
        return tables.map(([id, heading, keys, rows]) =>
            `<h5 class="mt-4">${this.escape(heading)}</h5>` + this.jointTableHtml(id, keys, page.campaigns, values, rows)).join('');
    },

    jointExtraFieldsHtml(rows, page) {
        const keys = [{ title: 'Label', cell: r => this.escape(r.label) }, { title: 'Value', cell: r => this.escape(r.value) }];
        return this.jointTableHtml('joint-extra-fields-table', keys, page.campaigns, [{ title: 'Count', cell: v => this.escape(v) }], rows,
            (row, cid) => row.counts[cid]);
    },

    // The slider tables of the joint page: `{overall, setup, example}` as HTML.
    jointSliderTablesHtml(sliders, page) {
        const mean = [
            { title: 'Mean', cell: v => this.escape(v.avg) },
            { title: 'n', cell: v => this.escape(v.count), tooltip: 'The number of values.' },
        ];
        const label = { title: 'Slider', cell: r => this.escape(r.label) };
        const overall = this.jointTableHtml('joint-slider-overall-table', [label], page.campaigns, mean, sliders.overall);
        const setup = this.jointTableHtml('joint-slider-setup-table', [{ title: 'Setup', cell: r => this.escape(r.setup_id) }, label],
            page.campaigns, mean, sliders.by_setup);
        const hasPreview = sliders.by_example.some(r => r.preview && (r.preview.text || r.preview.id));
        const keys = [{ title: 'Output', cell: r => this.escape(r.example_idx) }];
        if (hasPreview) {
            keys.push({ title: 'ID', cell: r => this.escape((r.preview && r.preview.id) || '') });
            keys.push({
                title: 'Preview', cell: r => {
                    const text = (r.preview && r.preview.text) || '';
                    return `<span class="preview-text" title="${this.escape(text)}">${this.escape(text)}</span>`;
                }
            });
        }
        keys.push({ title: 'Setup', cell: r => this.escape(r.setup_id) });
        const perLabel = sliders.labels.map(l => ({
            title: l,
            cell: (v, row) => {
                const s = v[l];
                return s ? `<span title="${this.escape(`${s.count} value(s)`)}">${this.escape(s.avg)}</span>` : '';
            },
        }));
        // a row's campaign value: `{label: {avg, count}}` of that campaign
        const ofCampaign = (row, cid) => {
            const values = {};
            for (const l of sliders.labels) {
                if ((row.sliders[l] || {})[cid]) values[l] = row.sliders[l][cid];
            }
            return Object.keys(values).length ? values : null;
        };
        const example = this.jointTableHtml('joint-slider-example-table', keys, page.campaigns, perLabel, sliders.by_example, ofCampaign);
        return { overall, setup, example };
    },

    // Fills the tables of the joint page (`#analyze-compare`).
    renderJoint() {
        const statistics = window.statistics || {};
        const page = window.page;
        if (statistics.spans && $('#joint-span-tables').length) {
            $('#joint-span-tables').html(this.jointSpanTablesHtml(statistics.spans, page));
        }
        if (statistics.extra_fields && $('#joint-extra-fields').length) {
            $('#joint-extra-fields').html(this.jointExtraFieldsHtml(statistics.extra_fields, page));
        }
        if (statistics.sliders && $('#joint-slider-overall').length) {
            const html = this.jointSliderTablesHtml(statistics.sliders, page);
            $('#joint-slider-overall').html(html.overall);
            $('#joint-slider-setup').html(html.setup);
            $('#joint-slider-example').html(html.example);
        }
    },

    exportCoverage(type) {
        $('#coverage-table').tableExport({ type: type, fileName: `coverage-${window.metadata.id}` });
    },
};

$(document).ready(function () {
    // if we are on a detail page, populate the tables
    if ($('#full-table').length > 0) {
        const statistics = window.statistics;
        const ann_counts = statistics.ann_counts;

        populateTable('full-table', ann_counts.full, fullTableColumns);
        populateTable('span-table', ann_counts.span, spanTableColumns);
        populateTable('setup-table', ann_counts.setup, setupTableColumns);
        populateTable('dataset-table', ann_counts.dataset, datasetTableColumns);
    }

    if (window.page && $('#analyze-page').length > 0) {
        Analyze.showNamesByDefault();
        Analyze.renderSliders();
        Analyze.renderAnnotators();
        Analyze.renderCoverage();
        Analyze.renderCustomTabs();
        if ($('#analyze-compare').length > 0) Analyze.renderJoint();
        if ($('#tab-agreement').hasClass('active')) Analyze.loadGamma();
        $('#tab-agreement').on('shown.bs.tab', () => Analyze.loadGamma());
        $('#agreement-matrix-measure').on('change', function () {
            $('.agreement-matrix').hide();
            $(`#agreement-matrix-${this.value}`).show();
        });
        $('#coverage-transpose').on('click', () => {
            Analyze.state.transposed = !Analyze.state.transposed;
            Analyze.renderCoverage();
        });
        $('#coverage-csv').on('click', () => Analyze.exportCoverage('csv'));
        $('#coverage-excel').on('click', () => Analyze.exportCoverage('excel'));
        $('.bucket-export').on('click', function () {
            Analyze.exportBucketItems($(this).attr('data-tab'), $(this).attr('data-type'));
        });
    }
});


$(document).on('change', '.btn-check-campaign', updateComparisonData);

// The Analyze list: the ticked campaigns, in the order they were ticked, open the joint page.
const compareTicks = [];
$(document).on('change', '.compare-campaign', function () {
    const index = compareTicks.indexOf(this.value);
    if (this.checked && index < 0) compareTicks.push(this.value);
    if (!this.checked && index >= 0) compareTicks.splice(index, 1);
    $('#compare-btn').prop('disabled', compareTicks.length < 2);
});
$(document).on('click', '#compare-btn', () => {
    if (compareTicks.length >= 2) window.location.href = Analyze.compareUrl(window.url_prefix, compareTicks);
});

// Saved comparisons: "Save comparison…" on the joint page, the delete buttons in the Analyze list.
function postComparison(path, data) {
    return $.ajax({ url: `${window.url_prefix}/analyze/comparisons/${path}`, method: 'POST', contentType: 'application/json', data: JSON.stringify(data) })
        .then(answer => answer, () => ({ success: false, error: 'The request failed.' }));
}
$(document).on('click', '#save-comparison-btn', () => {
    const name = window.prompt('Name of the comparison (a saved one with the same name is replaced):');
    if (name === null || !name.trim()) return;
    const campaigns = window.page.campaigns.map(c => c.id);
    postComparison('save', { name: name.trim(), campaigns }).then(answer => {
        $('#save-comparison-status').removeClass('text-success text-danger')
            .addClass(answer.success ? 'text-success' : 'text-danger')
            .text(answer.success ? answer.message : answer.error);
        if (answer.success) $('#save-comparison-btn').remove();
    });
});
$(document).on('click', '.delete-comparison', function () {
    const name = $(this).attr('data-name');
    if (!window.confirm(`Delete the saved comparison "${name}"? The campaigns stay.`)) return;
    postComparison('delete', { name }).then(answer => {
        if (answer.success) window.location.reload();
        else window.alert(answer.error);
    });
});

if (typeof module !== 'undefined') {
    module.exports = Analyze;
}
