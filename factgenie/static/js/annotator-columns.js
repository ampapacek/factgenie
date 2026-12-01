// The annotator columns of Browse: which columns an example has, what each is called for this viewer, and which
// output boxes a selection shows. The server decides who is who (`annotation.annotator = {key, label, alias?}` and
// `annotation.kind`); this file generates no names. Features that list annotators elsewhere call `text` so that one
// rule decides what a viewer sees.

const AnnotatorColumns = {
    // The viewer's choice between names and aliases. Only in memory: it starts off at every page load.
    _showNames: false,

    showNames() {
        return this._showNames;
    },

    setShowNames(value) {
        this._showNames = value === true;
    },

    // The names toggle is offered only when the server says there is a real ID to switch to.
    canShowNames(payload) {
        return payload?.can_show_names === true;
    },

    // The columns of one example: one per (campaign, annotator), sorted by what a viewer sees by default (the alias, else
    // the label), then campaign, so the order does not change with the names toggle.
    // `{id: "<campaign>/<key>", campaign_id, key, kind, label, alias}`; a column without a label says "?".
    build(generatedOutputs) {
        const columns = new Map();
        for (const output of generatedOutputs ?? []) {
            for (const annotation of output.annotations ?? []) {
                const annotator = annotation.annotator ?? {};
                const key = annotator.key ?? "?";
                const id = `${annotation.campaign_id}/${key}`;
                if (!columns.has(id)) {
                    columns.set(id, {
                        id: id,
                        campaign_id: annotation.campaign_id,
                        key: key,
                        kind: annotation.kind ?? "human",
                        label: annotator.label ?? "?",
                        alias: annotator.alias ?? null,
                    });
                }
            }
        }
        return Array.from(columns.values()).sort(
            (a, b) =>
                (a.alias ?? a.label).localeCompare(b.alias ?? b.label, undefined, { numeric: true }) ||
                a.campaign_id.localeCompare(b.campaign_id)
        );
    },

    // What the viewer reads: the real ID (the label) when names are on and an alias exists, else the alias, else the label.
    text(column, showNames = this._showNames) {
        if (showNames && column.alias) {
            return column.label;
        }
        return column.alias ?? column.label;
    },

    // The annotation of this column in one output, or undefined.
    annotationOf(output, column) {
        return (output.annotations ?? []).find(
            (a) => a.campaign_id === column.campaign_id && (a.annotator?.key ?? "?") === column.key
        );
    },

    // The columns grouped by campaign: `[{campaign_id, columns}]`, the groups ordered by campaign ID, the columns of a
    // group in the order of `columns`.
    groupByCampaign(columns) {
        const groups = new Map();
        for (const column of columns ?? []) {
            if (!groups.has(column.campaign_id)) {
                groups.set(column.campaign_id, { campaign_id: column.campaign_id, columns: [] });
            }
            groups.get(column.campaign_id).columns.push(column);
        }
        return Array.from(groups.values()).sort((a, b) => String(a.campaign_id).localeCompare(String(b.campaign_id)));
    },

    // -- the campaign choice of a dataset and split: `{all: [campaign IDs], checked: [campaign IDs]}`

    // A new choice with every campaign of the list checked.
    campaignChoice(campaignIds) {
        const all = Array.from(new Set((campaignIds ?? []).map(String))).sort((a, b) => a.localeCompare(b));
        return { all: all, checked: all.slice() };
    },

    // The choice after one checkbox changed. The last checked campaign stays checked (no campaign would mean all of
    // them to the server); an ID that is not in the list changes nothing.
    toggleCampaign(choice, campaignId, on) {
        if (!choice.all.includes(campaignId)) {
            return choice;
        }
        const checked = new Set(choice.checked);
        if (on) {
            checked.add(campaignId);
        } else {
            checked.delete(campaignId);
        }
        if (checked.size === 0) {
            return choice;
        }
        return { all: choice.all, checked: choice.all.filter((id) => checked.has(id)) };
    },

    // Whether the columns of a campaign show. A campaign that is not in the list (a list not loaded yet, or a campaign
    // the list does not know) always shows.
    campaignShown(choice, campaignId) {
        return !choice.all.includes(campaignId) || choice.checked.includes(campaignId);
    },

    // The campaigns a request to the server names: null when every campaign is checked (the request then asks for all).
    campaignsParam(choice) {
        if (choice.checked.length >= choice.all.length) {
            return null;
        }
        return choice.checked.slice();
    },

    // The IDs of `selectedIds` whose column belongs to a campaign that shows (a column not in `columns` is kept).
    shownColumnIds(columns, selectedIds, choice) {
        const byId = new Map((columns ?? []).map((column) => [column.id, column]));
        return (selectedIds ?? []).filter((id) => {
            const column = byId.get(id);
            return !column || this.campaignShown(choice, column.campaign_id);
        });
    },

    // The column selected when none of the shown ones is: the first column of the first campaign that shows, or null.
    defaultColumnId(columns, choice) {
        for (const group of this.groupByCampaign(columns)) {
            if (this.campaignShown(choice, group.campaign_id)) {
                return group.columns[0].id;
            }
        }
        return null;
    },

    // Shows the output boxes of the selected columns inside `root` (a jQuery object). Boxes carry `data-ann-col`
    // ("original" for the plain output). Without a selection every plain output shows; a setup without a box for
    // any selected column keeps its plain output. A box marked `data-empty` (the annotator has no record for this
    // output, or skipped it) never shows: it would only repeat the plain output. The ID is compared, never used in a
    // selector.
    applySelection(root, selectedIds) {
        const boxes = root.find(".output-box");
        const selected = new Set(selectedIds);
        boxes.each(function () {
            const column = this.getAttribute("data-ann-col");
            const show =
                selected.size === 0 ? column === "original" : selected.has(column) && !this.hasAttribute("data-empty");
            this.style.display = show ? "" : "none";
        });
        if (selected.size > 0) {
            root.find(".output-group").each(function () {
                const group = $(this);
                const shown = group.find(".output-box").filter((_, box) => box.style.display !== "none");
                const hasSelected = shown.filter((_, box) => box.getAttribute("data-ann-col") !== "original").length > 0;
                if (!hasSelected) {
                    group.find(".output-box").filter((_, box) => box.getAttribute("data-ann-col") === "original").css("display", "");
                }
            });
        }
    },
};

if (typeof module !== "undefined") {
    module.exports = AnnotatorColumns;
}
