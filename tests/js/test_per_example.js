const assert = require("assert");
const perExample = require("../../factgenie/static/js/per-example.js");

const empty = () => ({ annotations: [], flags: [{ label: "a", value: false }], options: [{ index: "" }], sliders: [], textFields: [{ value: " " }] });

// content
assert.strictEqual(perExample.hasContent(empty()), false);
assert.strictEqual(perExample.hasContent({ ...empty(), annotations: [{ text: "x" }] }), true);
assert.strictEqual(perExample.hasContent({ ...empty(), flags: [{ value: true }] }), true);
assert.strictEqual(perExample.hasContent({ ...empty(), options: [{ index: "0" }] }), true);
assert.strictEqual(perExample.hasContent({ ...empty(), textFields: [{ value: "hi" }] }), true);
assert.strictEqual(perExample.hasContent({ ...empty(), sliders: [{ value: "3" }] }), true);
assert.strictEqual(perExample.hasContent({ ...empty(), textLists: [{ label: "L", empty_confirmed: false, items: [] }] }), false);
assert.strictEqual(perExample.hasContent({ ...empty(), textLists: [{ label: "L", empty_confirmed: false, items: [{ text: "x" }] }] }), true);
assert.strictEqual(perExample.hasContent({ ...empty(), textLists: [{ label: "L", empty_confirmed: true, items: [] }] }), true);
assert.strictEqual(perExample.hasContent({}), false);
assert.notStrictEqual(perExample.contentKey({ textLists: [{ items: [{ text: "a" }] }] }), perExample.contentKey({ textLists: [{ items: [{ text: "b" }] }] }));

// unsaved
const items = [{ saved: true }, {}, { saved: true }, {}];
assert.deepStrictEqual(perExample.unsaved(items), [1, 3]);
assert.deepStrictEqual(perExample.unsaved([{ saved: true }]), []);

// next
assert.strictEqual(perExample.next([1, 3], 1), 3);
assert.strictEqual(perExample.next([1, 3], 3), 1);
assert.strictEqual(perExample.next([1, 3], 0), 1);
assert.strictEqual(perExample.next([], 0), null);

// remaining: saved ones are not sent, empty ones are skipped only when the campaign can skip
let set = [{ saved: true }, empty(), { ...empty(), annotations: [{ text: "x" }] }];
let sent = perExample.remaining(set, true);
assert.strictEqual(sent.length, 2);
assert.strictEqual(sent[0].skipped, true);
assert.strictEqual(sent[1].skipped, undefined);
set = [empty()];
assert.strictEqual(perExample.remaining(set, false)[0].skipped, undefined);

// unsaved work
assert.strictEqual(perExample.hasUnsavedWork([{ saved: true, annotations: [{ text: "x" }] }, empty()]), false);
assert.strictEqual(perExample.hasUnsavedWork([empty(), { ...empty(), textFields: [{ value: "x" }] }]), true);
// a saved item changed since it was saved; one never opened (no key) does not count
const saved = { ...empty(), saved: true, annotations: [{ text: "x" }] };
const keys = { 0: perExample.contentKey(saved) };
assert.strictEqual(perExample.hasUnsavedWork([saved], keys), false);
assert.strictEqual(perExample.hasUnsavedWork([{ ...saved, annotations: [] }], keys), true);
assert.strictEqual(perExample.hasUnsavedWork([{ ...saved, skipped: true }], keys), true);
assert.strictEqual(perExample.hasUnsavedWork([{ ...saved, annotations: [] }], {}), false);
assert.strictEqual(perExample.contentKey({ ...saved, timeLastSaved: 5 }), perExample.contentKey(saved));

// missing answers: selects without an answer, sliders never moved; a skipped item needs nothing
const form = [["Q"], ["Forma", "Obsah"]];
assert.deepStrictEqual(perExample.missingAnswers({}, ...form), { selects: ["Q"], sliders: ["Forma", "Obsah"] });
assert.deepStrictEqual(
    perExample.missingAnswers({ options: [{ label: "Q ", index: "1" }], sliders: [{ label: "Forma", value: "3" }] }, ...form),
    { selects: [], sliders: ["Obsah"] }
);
assert.deepStrictEqual(perExample.missingAnswers({ options: [{ label: "Q", index: "" }], skipped: true }, ...form), { selects: [], sliders: [] });

// first incomplete: saved items are not checked; an empty one is left out only when the campaign can skip
const done = { options: [{ label: "Q", index: "0" }], sliders: [{ label: "Forma" }, { label: "Obsah" }] };
const partial = { ...empty(), annotations: [{ text: "x" }] };
assert.strictEqual(perExample.firstIncomplete([{ saved: true }, done, empty()], true, ...form), null);
assert.strictEqual(perExample.firstIncomplete([{ saved: true }, done, empty()], false, ...form).index, 2);
assert.deepStrictEqual(perExample.firstIncomplete([empty(), partial], true, ...form), { index: 1, selects: ["Q"], sliders: ["Forma", "Obsah"] });
assert.strictEqual(perExample.firstIncomplete([{ ...partial, skipped: true }], false, ...form), null);

// finish summary: the count, and a sentence only when there are empty unsaved items
assert.deepStrictEqual(perExample.emptyUnsaved([{ saved: true }, empty(), partial, { ...empty(), skipped: true }]), [1]);
assert.deepStrictEqual(perExample.finishSummary([{ saved: true }, partial], true), { saved: "1 unsaved example will be saved now.", empty: "" });
assert.deepStrictEqual(perExample.finishSummary([partial, empty()], true), { saved: "2 unsaved examples will be saved now.", empty: "Example 2 has no annotation and will be saved as skipped." });
assert.strictEqual(perExample.finishSummary([empty(), partial, empty()], false).empty, "Examples 1, 3 have no annotation and will be saved as empty.");

console.log("per-example ok");
