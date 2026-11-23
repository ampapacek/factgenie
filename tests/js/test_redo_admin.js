const assert = require("assert");
const { RedoAdmin } = require("../../factgenie/static/js/redo-admin.js");

const row = (example_idx, extra = {}) => ({
    annotator_group: 0, dataset: "d", split: "s", setup_id: "x", example_idx, batch_idx: 0,
    annotator: { campaign_id: "c", key: "a1", label: "ann-1", alias: "Annotator 1" },
    state: "done", redo: null, matches: [], ...extra,
});

// table texts
assert.strictEqual(RedoAdmin.annotatorText(row(0).annotator), "Annotator 1 (ann-1)");
assert.strictEqual(RedoAdmin.annotatorText({ key: "a1", label: "Annotator 1", alias: "Annotator 1" }), "Annotator 1");
assert.strictEqual(RedoAdmin.annotatorText({ key: "a1", label: "Annotator 1" }), "Annotator 1");
assert.strictEqual(RedoAdmin.stateText("empty"), "nothing marked");
assert.strictEqual(RedoAdmin.redoText({ status: "completed" }), "redone");
assert.strictEqual(RedoAdmin.redoText(null), "");
assert.deepStrictEqual(
    RedoAdmin.summary([{ annotator: { label: "ann-1", alias: "Annotator 1" }, pending: 2, completed: 1 }]),
    ["Annotator 1 (ann-1): 2 pending, 1 redone"],
);

// the unit sent to the server: the five unit fields only
assert.deepStrictEqual(Object.keys(RedoAdmin.unitOf(row(3))).sort(), ["annotator_group", "dataset", "example_idx", "setup_id", "split"]);

// selection, the confirmation count and the pending ids
const rows = [
    row(0, { redo: { redo_id: "r0", status: "completed" } }),
    row(1, { redo: { redo_id: "r1", status: "pending" } }),
    row(2),
    row(3, { redo: { redo_id: "r3", status: "completed" } }),
];
const selected = new Set([rows[0], rows[1], rows[2]].map((r) => RedoAdmin.unitKey(r)));
assert.strictEqual(RedoAdmin.selectedRows(rows, selected).length, 3);
assert.strictEqual(RedoAdmin.redoneCount(rows, selected), 1);
assert.deepStrictEqual(RedoAdmin.pendingIds(rows, selected), ["r1"]);
assert.notStrictEqual(RedoAdmin.unitKey(row(1)), RedoAdmin.unitKey(row(1, { annotator_group: 1 })));

// the preview link: example and column, the applied filter without split plus the annotator
const applied = {
    conditions: [
        { field: "span_text", op: "contains", value: "x" },
        { field: "split", op: "eq", value: "s" },
    ],
    mode: "all",
};
const url = new URL(RedoAdmin.previewUrl("/pre", "c", row(5), applied), "http://h");
assert.strictEqual(url.pathname, "/pre/browse");
assert.strictEqual(url.searchParams.get("example_idx"), "5");
assert.strictEqual(url.searchParams.get("setup_id"), "x");
assert.strictEqual(url.searchParams.get("ann_campaign"), "c/a1");
assert.deepStrictEqual(JSON.parse(url.searchParams.get("filters")), {
    conditions: [
        { field: "span_text", op: "contains", value: "x" },
        { field: "annotator", op: "eq", value: "c/a1" },
    ],
    mode: "all",
});
// the applied filter is not changed by building a link
assert.strictEqual(applied.conditions.length, 2);
// match any: the annotator condition would widen the filter, so it is left out
const anyUrl = new URL(RedoAdmin.previewUrl("", "c", row(5), { ...applied, mode: "any" }), "http://h");
assert.deepStrictEqual(JSON.parse(anyUrl.searchParams.get("filters")).conditions.map((c) => c.field), ["span_text"]);

// the split column only with several splits
assert.strictEqual(RedoAdmin.hasSeveralSplits(rows), false);
assert.strictEqual(RedoAdmin.hasSeveralSplits([row(0), row(1, { split: "t" })]), true);

// the "Show" select: all, by redo status, or not in redo (never queued or cancelled)
const shownIdx = (show) => RedoAdmin.visibleRows([...rows, row(4, { redo: { redo_id: "r4", status: "cancelled" } })], show).map(r => r.example_idx);
assert.deepStrictEqual(shownIdx("all"), [0, 1, 2, 3, 4]);
assert.deepStrictEqual(shownIdx("pending"), [1]);
assert.deepStrictEqual(shownIdx("completed"), [0, 3]);
assert.deepStrictEqual(shownIdx("none"), [2, 4]);

console.log("redo admin: ok");
