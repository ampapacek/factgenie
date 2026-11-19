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
        // `collectSliders` lists only the sliders that were moved from their default
        return Array.isArray(item.sliders) && item.sliders.length > 0;
    },

    // Indexes of the items on the page list: all of them when saved items are shown, else the unsaved ones.
    // `hidden` is a set of indexes the annotator hid with "Hide saved items".
    visible(items, showSaved, hidden = new Set()) {
        const out = [];
        items.forEach((item, i) => {
            if (hidden.has(i)) {
                return;
            }
            if (showSaved || item.saved !== true) {
                out.push(i);
            }
        });
        return out;
    },

    // The next visible index after `current`, wrapping around; null when nothing is visible.
    next(visible, current) {
        if (visible.length === 0) {
            return null;
        }
        const after = visible.find((i) => i > current);
        return after !== undefined ? after : visible[0];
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

    // Work that would be lost by leaving the page.
    hasUnsavedWork(items) {
        return items.some((item) => item.saved !== true && perExample.hasContent(item));
    },
};

if (typeof module !== "undefined") {
    module.exports = perExample;
}
