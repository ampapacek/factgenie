// The draggable divider between two panels (Split.js). The dragged width is remembered in the browser under `storageKey`.
const PanelDivider = {
    // Returns the Split instance. `sizes` are the percentages used when nothing is remembered.
    create(left, right, { sizes, storageKey }) {
        const start = storageKey ? PanelDivider.load(storageKey, sizes) : sizes;
        const instance = Split([left, right], {
            sizes: start,
            gutterSize: 8,
            // Split.js 1.3.5 passes no sizes to onDragEnd: read them from the instance
            onDragEnd: () => {
                if (storageKey) {
                    PanelDivider.save(storageKey, instance.getSizes());
                }
            },
            gutter: (index, direction) => {
                const gutter = document.createElement('div');
                gutter.className = `gutter gutter-${direction}`;
                gutter.title = "Drag to resize the panels";
                return gutter;
            },
        });
        return instance;
    },

    // The remembered sizes (two numbers) or `fallback`. localStorage may be missing or blocked.
    load(storageKey, fallback) {
        try {
            const saved = JSON.parse(localStorage.getItem(storageKey));
            if (Array.isArray(saved) && saved.length === 2 && saved.every((x) => typeof x === 'number' && x > 0)) {
                return saved;
            }
        } catch (e) {
            // not available: use the fallback
        }
        return fallback;
    },

    save(storageKey, sizes) {
        try {
            localStorage.setItem(storageKey, JSON.stringify(sizes));
        } catch (e) {
            // not available: the width is simply not remembered
        }
    },
};
