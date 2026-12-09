// The logic of per-example saving that needs no page: which examples are shown, which one comes next, what counts
// as work in progress. annotate.js does the page work with it.

const perExample = {
    // Whether the annotator has put anything into this item (a saved item that came from the server counts too).
    hasContent(item) {
        if (!item) {
            return false;
        }
        if (Array.isArray(item.annotations) && item.annotations.some((a) => `${a?.text || ""}`.trim() !== "")) {
            return true;
        }
        if (Array.isArray(item.flags) && item.flags.some((f) => f?.value === true)) {
            return true;
        }
        if (Array.isArray(item.options) && item.options.some((o) => `${o?.index ?? ""}` !== "")) {
            return true;
        }
        if (Array.isArray(item.textFields) && item.textFields.some((t) => `${t?.value ?? ""}`.trim() !== "")) {
            return true;
        }
        if (Array.isArray(item.textLists) && item.textLists.some((l) => l?.empty_confirmed === true || (l?.items || []).some((i) => `${i?.text || ""}`.trim() !== ""))) {
            return true;
        }
        // `collectSliders` lists only the sliders that were moved from their default
        return Array.isArray(item.sliders) && item.sliders.length > 0;
    },

    // Indexes of the items not saved yet (every item stays on the page list; saved ones are marked green).
    unsaved(items) {
        const out = [];
        items.forEach((item, i) => {
            if (item.saved !== true) {
                out.push(i);
            }
        });
        return out;
    },

    // The next index of `indexes` after `current`, wrapping around; null when `indexes` is empty.
    next(indexes, current) {
        if (indexes.length === 0) {
            return null;
        }
        const after = indexes.find((i) => i > current);
        return after !== undefined ? after : indexes[0];
    },

    // Items of "Save all and finish": the unsaved ones; an empty one is marked skipped when the campaign can skip.
    // Returns the items to send (the items are changed in place).
    remaining(items, canSkip) {
        const out = [];
        for (const item of items) {
            if (item.saved === true) {
                continue;
            }
            if (canSkip && item.skipped !== true && !perExample.hasContent(item)) {
                item.skipped = true;
            }
            out.push(item);
        }
        return out;
    },

    // Indexes of the unsaved items with nothing in them (not skipped by the annotator either).
    emptyUnsaved(items) {
        return perExample.unsaved(items).filter((i) => items[i].skipped !== true && !perExample.hasContent(items[i]));
    },

    // What the finish confirmation says: how many items are saved now, and what happens to the empty ones (no
    // sentence when there are none). Example numbers count from 1.
    finishSummary(items, canSkip) {
        const n = perExample.unsaved(items).length;
        const saved = `${n} unsaved ${n === 1 ? "example" : "examples"} will be saved now.`;
        const empty = perExample.emptyUnsaved(items).map((i) => i + 1);
        if (empty.length === 0) {
            return { saved, empty: "" };
        }
        const which = empty.length === 1 ? `Example ${empty[0]} has` : `Examples ${empty.join(", ")} have`;
        return { saved, empty: `${which} no annotation and will be saved as ${canSkip ? "skipped" : "empty"}.` };
    },

    // What an item still needs before it can be saved: the labels of the selects without an answer and of the
    // sliders never moved (`collectSliders` lists only the moved ones). The labels are the page's form; a skipped
    // item needs nothing.
    missingAnswers(item, selectLabels, sliderLabels) {
        if (item?.skipped === true) {
            return { selects: [], sliders: [] };
        }
        const label = (x) => `${x?.label ?? ""}`.trim();
        const answered = new Set((item?.options || []).filter((o) => `${o?.index ?? ""}` !== "").map(label));
        const moved = new Set((item?.sliders || []).map(label));
        return {
            selects: selectLabels.filter((l) => !answered.has(l)),
            sliders: sliderLabels.filter((l) => !moved.has(l)),
        };
    },

    // The first unsaved item that "Save all and finish" cannot send yet, or null. An empty item is not checked when
    // the campaign can skip: `remaining` sends it as skipped.
    firstIncomplete(items, canSkip, selectLabels, sliderLabels) {
        for (const i of perExample.unsaved(items)) {
            const item = items[i];
            if (canSkip && item.skipped !== true && !perExample.hasContent(item)) {
                continue;
            }
            const missing = perExample.missingAnswers(item, selectLabels, sliderLabels);
            if (missing.selects.length > 0 || missing.sliders.length > 0) {
                return { index: i, ...missing };
            }
        }
        return null;
    },

    // What an item holds, as a string to compare: the parts the annotator can change.
    contentKey(item) {
        const { annotations, flags, options, sliders, textFields, textLists, skipped, skipReason } = item || {};
        return JSON.stringify({ annotations, flags, options, sliders, textFields, textLists, skipped, skipReason });
    },

    // Work that would be lost by leaving the page: an unsaved item with content, or a saved item changed since it
    // was saved. `savedKeys` maps an index to the `contentKey` of what was saved (an item never opened has none).
    hasUnsavedWork(items, savedKeys = {}) {
        return items.some((item, i) => {
            if (item.saved !== true) {
                return perExample.hasContent(item);
            }
            return savedKeys[i] !== undefined && perExample.contentKey(item) !== savedKeys[i];
        });
    },
};

if (typeof module !== "undefined") {
    module.exports = perExample;
}
