const assert = require("assert");
const backup = require("../../factgenie/static/js/annotation-backup.js");

const batch = () => [
    { dataset: "d", split: "test", setup_id: "m", example_idx: 3, output: "a b" },
    { dataset: "d", split: "test", setup_id: "m", example_idx: 7, output: "c d" },
];

// the work of the first example, the second one untouched; saved in a batch and restored into a fresh page
const work = batch();
work[0].annotations = [{ start: 0, text: "a", type: 1, reason: "r" }];
work[0].flags = [{ label: "f", value: true }];
work[0].sliders = [{ label: "s", value: "4" }];
work[0].textFields = [{ value: "note" }];
const stored = JSON.parse(JSON.stringify(backup.build("c1", "ann", work, [0], 1)));

const fresh = batch();
const result = backup.restore(stored, "c1", "ann", fresh);
assert.deepStrictEqual(result, { completed: [0], current_idx: 1 });
assert.deepStrictEqual(fresh[0].annotations, work[0].annotations);
assert.deepStrictEqual(fresh[0].flags, work[0].flags);
assert.deepStrictEqual(fresh[0].sliders, work[0].sliders);
assert.deepStrictEqual(fresh[0].textFields, work[0].textFields);
assert.strictEqual(fresh[1].annotations, undefined);
assert.strictEqual(fresh[0].output, "a b");

// never into another campaign, annotator or batch; the items stay untouched
for (const [campaign, annotator, items] of [
    ["c2", "ann", batch()],
    ["c1", "other", batch()],
    ["c1", "ann", batch().reverse()],
    ["c1", "ann", batch().slice(0, 1)],
    ["c1", "ann", [{ ...batch()[0], example_idx: 4 }, batch()[1]]],
]) {
    const before = JSON.stringify(items);
    assert.strictEqual(backup.restore(stored, campaign, annotator, items), null);
    assert.strictEqual(JSON.stringify(items), before);
}
assert.strictEqual(backup.restore(null, "c1", "ann", batch()), null);
assert.strictEqual(backup.restore({ campaign_id: "c1", annotator_id: "ann" }, "c1", "ann", batch()), null);

// bad completed list and index are ignored
const odd = { ...stored, completed: [0, 5, "x"], current_idx: 9 };
assert.deepStrictEqual(backup.restore(odd, "c1", "ann", batch()), { completed: [0], current_idx: 0 });

// the key names campaign and annotator; reading survives broken storage
assert.notStrictEqual(backup.key("c1", "a"), backup.key("c1", "b"));
assert.notStrictEqual(backup.key("c1", "a"), backup.key("c2", "a"));
assert.strictEqual(backup.read({ getItem: () => "{broken" }, "k"), null);
assert.strictEqual(backup.read({ getItem: () => { throw new Error("denied"); } }, "k"), null);
assert.deepStrictEqual(backup.read({ getItem: () => '{"a":1}' }, "k"), { a: 1 });
assert.strictEqual(backup.read({ getItem: () => null }, "k"), null);

console.log("annotation backup ok");
