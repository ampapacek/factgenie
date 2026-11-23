// The redo section of a crowdsourcing campaign page: the finished annotations of the campaign, narrowed by the
// Browse condition filter (M8), ticked and added to the redo queue, or cancelled. Nothing reloads the page.
//
// RedoAdmin.init(root, { campaignId, prefix }) wires the section; the other functions are pure (node tests).
// The server owns every rule (which rows may be queued, whose item it is, the stored matches); the page sends
// units and conditions only.
const RedoAdmin = {
    DEFAULT_CONDITIONS: [{ field: 'annotation_state', op: 'neq', value: 'skipped' }],
    STATUS_TEXT: { pending: 'pending', completed: 'redone', cancelled: 'cancelled' },
    STATE_TEXT: { empty: 'nothing marked' },

    unitOf(row) {
        return {
            annotator_group: row.annotator_group,
            dataset: row.dataset,
            split: row.split,
            setup_id: row.setup_id,
            example_idx: row.example_idx,
        };
    },

    unitKey(row) {
        return [row.annotator_group, row.dataset, row.split, row.setup_id, row.example_idx].join('\u0000');
    },

    // The alias and, when the viewer gets it, the ID: "alias (ID)".
    annotatorText(annotator) {
        const label = annotator?.label ?? '?';
        const alias = annotator?.alias;
        return alias && alias !== label ? `${alias} (${label})` : label;
    },

    stateText(state) {
        return this.STATE_TEXT[state] || state || '';
    },

    redoText(redo) {
        return redo ? this.STATUS_TEXT[redo.status] || redo.status : '';
    },

    // "Annotator 3 (id): 6 pending, 3 redone"
    summary(counts) {
        return (counts || []).map(c => `${this.annotatorText(c.annotator)}: ${c.pending} pending, ${c.completed} redone`);
    },

    selectedRows(rows, selected) {
        return rows.filter(row => selected.has(this.unitKey(row)));
    },

    // How many selected rows are redone already (adding them asks for a confirmation).
    redoneCount(rows, selected) {
        return this.selectedRows(rows, selected).filter(row => row.redo?.status === 'completed').length;
    },

    pendingIds(rows, selected) {
        return this.selectedRows(rows, selected)
            .filter(row => row.redo?.status === 'pending')
            .map(row => row.redo.redo_id);
    },

    // Browse at the row's example and annotator column, with the applied filter (without split, which the URL gives)
    // and, in match-all mode, "Annotator is <campaign>/<key>"; Browse recomputes and highlights the matches.
    previewUrl(prefix, campaignId, row, filter) {
        const column = `${campaignId}/${row.annotator?.key ?? ''}`;
        const mode = filter?.mode === 'any' ? 'any' : 'all';
        const conditions = (filter?.conditions || []).filter(c => c.field !== 'split');
        if (mode === 'all') {
            conditions.push({ field: 'annotator', op: 'eq', value: column });
        }
        const params = new URLSearchParams({
            dataset: row.dataset,
            split: row.split,
            example_idx: String(row.example_idx),
            setup_id: row.setup_id,
            ann_campaign: column,
            filters: JSON.stringify({ conditions, mode }),
        });
        return `${prefix}/browse?${params.toString()}`;
    },

    // The rows the "Show" select lets through: all, by redo status (pending, completed), or never queued / cancelled.
    visibleRows(rows, show) {
        if (!show || show === 'all') {
            return rows;
        }
        if (show === 'none') {
            return rows.filter(row => !row.redo || row.redo.status === 'cancelled');
        }
        return rows.filter(row => row.redo?.status === show);
    },

    hasSeveralSplits(rows) {
        return new Set(rows.map(row => row.split)).size > 1;
    },

    // -- the page

    init(root, { campaignId, prefix }) {
        const $root = $(root);
        const state = { rows: [], selected: new Set(), filter: null, applied: { conditions: [], mode: 'all' }, show: 'all', loaded: false };
        const visible = () => this.visibleRows(state.rows, state.show);
        // only shown rows stay selected, so Add and Cancel never act on a row the admin cannot see
        const keepVisibleSelection = () => {
            const shown = new Set(visible().map(row => this.unitKey(row)));
            state.selected = new Set([...state.selected].filter(key => shown.has(key)));
        };
        const url = path => `${prefix}/redo/${encodeURIComponent(campaignId)}/${path}`;
        const status = (text, level = 'muted') =>
            $root.find('.redo-status').removeClass('text-muted text-danger text-success').addClass(`text-${level}`).text(text);

        const post = (path, data) =>
            $.ajax({ url: url(path), method: 'POST', contentType: 'application/json', data: JSON.stringify(data) })
                .then(answer => answer, xhr => $.Deferred().resolve(xhr.responseJSON || { success: false, error: 'The request failed.' }));

        const render = () => {
            const showSplit = this.hasSeveralSplits(state.rows);
            $root.find('.redo-split-col').toggle(showSplit);
            const body = $root.find('.redo-table tbody').empty();
            visible().forEach(row => {
                const key = this.unitKey(row);
                const box = $('<input>', { type: 'checkbox', class: 'form-check-input' })
                    .prop('checked', state.selected.has(key))
                    .on('change', function () {
                        this.checked ? state.selected.add(key) : state.selected.delete(key);
                        updateSelection();
                    });
                const link = $('<a>', { href: this.previewUrl(prefix, campaignId, row, state.applied), target: '_blank', class: 'blue-link' })
                    .append($('<i>', { class: 'fa fa-external-link' }));
                const tr = $('<tr>').append(
                    $('<td>').append(box),
                    $('<td>').text(this.annotatorText(row.annotator)),
                    $('<td>').text(row.batch_idx ?? ''),
                    $('<td>', { class: 'redo-split-col' }).text(row.split).toggle(showSplit),
                    $('<td>').text(row.setup_id),
                    $('<td>').text(row.example_idx),
                    $('<td>').text(this.stateText(row.state)),
                    $('<td>').text(this.redoText(row.redo)),
                    $('<td>').append(link),
                );
                body.append(tr);
            });
            updateSelection();
        };

        const updateSelection = () => {
            $root.find('.redo-selection').text(`${state.selected.size} selected of ${visible().length} shown`);
        };

        const load = () => {
            status('Loading...');
            return post('rows', state.applied).then(answer => {
                if (answer.success !== true) {
                    status(answer.error || 'The rows could not be loaded.', 'danger');
                    return;
                }
                if (!state.filter) {
                    state.filter = ConditionFilter.create($root.find('.redo-conditions').get(0), {
                        schema: answer.schema,
                        conditions: state.applied.conditions,
                    });
                } else {
                    state.filter.setSchema(answer.schema);
                }
                state.rows = answer.rows;
                keepVisibleSelection();
                $root.find('.redo-summary').empty().append(this.summary(answer.counts).map(line => $('<div>').text(line)));
                render();
                status(`${visible().length} annotations shown.`);
            });
        };

        state.applied = { conditions: this.DEFAULT_CONDITIONS.map(c => ({ ...c })), mode: 'all' };

        $root.find('.redo-apply').on('click', () => {
            state.applied = { conditions: state.filter ? state.filter.getConditions() : [], mode: $root.find('.redo-mode').val() };
            load();
        });
        $root.find('.redo-clear-filters').on('click', () => {
            if (state.filter) {
                state.filter.clear();
            }
            $root.find('.redo-mode').val('all');
            state.applied = { conditions: [], mode: 'all' };
            load();
        });
        $root.find('.redo-show').on('change', event => {
            state.show = event.target.value;
            keepVisibleSelection();
            render();
            status(`${visible().length} annotations shown.`);
        });
        $root.find('.redo-select-all').on('click', () => {
            visible().forEach(row => state.selected.add(this.unitKey(row)));
            render();
        });
        $root.find('.redo-clear-selection').on('click', () => {
            state.selected.clear();
            render();
        });
        $root.find('.redo-add').on('click', () => {
            const rows = this.selectedRows(state.rows, state.selected);
            if (!rows.length) {
                status('Select the annotations to redo first.', 'danger');
                return;
            }
            const redone = this.redoneCount(state.rows, state.selected);
            if (redone && !confirm(`${redone} selected item${redone === 1 ? ' is' : 's are'} already redone; ask again?`)) {
                return;
            }
            post('items', {
                units: rows.map(row => this.unitOf(row)),
                conditions: state.applied.conditions,
                mode: state.applied.mode,
                instruction: $root.find('.redo-instruction').val(),
            }).then(answer => {
                if (answer.success !== true) {
                    status(answer.error || 'The items could not be added.', 'danger');
                    return;
                }
                state.selected.clear();
                load().then(() => {
                    const refused = (answer.refused || []).map(r => `example ${r.unit.example_idx}: ${r.reason}`);
                    const text = `Added ${answer.added}, asked again ${answer.reopened}, already pending ${answer.unchanged}.`;
                    status(refused.length ? `${text} Refused: ${refused.join('; ')}` : text, refused.length ? 'danger' : 'success');
                });
            });
        });
        $root.find('.redo-cancel').on('click', () => {
            const ids = this.pendingIds(state.rows, state.selected);
            if (!ids.length) {
                status('No pending items are selected.', 'danger');
                return;
            }
            post('cancel', { redo_ids: ids }).then(answer => {
                if (answer.success !== true) {
                    status(answer.error || 'The items could not be cancelled.', 'danger');
                    return;
                }
                load().then(() => status(`Cancelled ${answer.cancelled}.`, 'success'));
            });
        });
        // the rows are loaded when the section is opened the first time
        $root.find('.collapse').on('show.bs.collapse', () => {
            if (!state.loaded) {
                state.loaded = true;
                load();
            }
        });
    },
};

if (typeof module !== 'undefined' && module.exports) {
    module.exports = { RedoAdmin };
}
