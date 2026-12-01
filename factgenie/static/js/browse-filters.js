// The pure parts of the Browse filter: the filter state in the URL, the choice of the example to open, the queue of
// matched examples and the column a match belongs to. No DOM; browse.js does the wiring.
//
// URL: filters={"conditions":[{field, op, value, sliderLabel, spanGroup}, ...],"mode":"all"|"any"}
const BrowseFilters = {
    MODES: ['all', 'any'],
    URL_KEY: 'filters',

    normalizeMode(mode) {
        return this.MODES.includes(mode) ? mode : 'all';
    },

    // The conditions with only the keys the filter knows, all as strings.
    cleanConditions(conditions) {
        return (conditions || []).map(c => ({
            field: String(c.field ?? ''),
            op: String(c.op ?? ''),
            value: String(c.value ?? ''),
            sliderLabel: String(c.sliderLabel ?? ''),
            spanGroup: String(c.spanGroup ?? ''),
        }));
    },

    // `{conditions, mode}` from a query string, or null when it has no usable filter.
    parse(search) {
        const raw = new URLSearchParams(search || '').get(this.URL_KEY);
        if (!raw) {
            return null;
        }
        let data;
        try {
            data = JSON.parse(raw);
        } catch {
            return null;
        }
        const list = Array.isArray(data) ? data : data && data.conditions;
        if (!Array.isArray(list)) {
            return null;
        }
        const conditions = this.cleanConditions(list.filter(c => c && typeof c === 'object' && c.field && c.op));
        if (!conditions.length) {
            return null;
        }
        return { conditions, mode: this.normalizeMode(data.mode) };
    },

    // The value of the `filters` parameter (not yet URL-encoded), or null for no filter.
    serialize(conditions, mode) {
        const clean = this.cleanConditions(conditions);
        if (!clean.length) {
            return null;
        }
        return JSON.stringify({ conditions: clean, mode: this.normalizeMode(mode) });
    },

    // True when both filters say the same (a null filter and one without conditions are the same).
    same(a, b) {
        const key = f => (f && f.conditions && f.conditions.length ? this.serialize(f.conditions, f.mode) : null);
        return key(a) === key(b);
    },

    // The example to open from the URL's example index and the rows of the matches: that example when it is among
    // them, else the first match. Null when nothing matched.
    pickExample(rows, exampleIdx) {
        if (!rows || !rows.length) {
            return null;
        }
        const wanted = Number(exampleIdx);
        const found = rows.find(row => Number(row.example_idx) === wanted);
        return Number(found ? found.example_idx : rows[0].example_idx);
    },

    // True for a match that names a whole card (an annotator's record or a setup) rather than something inside it.
    isBoxMatch(detail) {
        return ['annotation', 'setup'].includes(detail && detail.target);
    },

    // The match a link opens on: the first one inside the output (a span, list item, slider or text), else the first
    // that names an annotator's record, else the first; -1 without matches.
    focusIndex(details) {
        const list = details || [];
        const inside = list.findIndex(d => ['span', 'list_item', 'slider', 'output', 'input', 'part'].includes(d && d.target));
        if (inside >= 0) {
            return inside;
        }
        const record = list.findIndex(d => d && d.target === 'annotation');
        return record >= 0 ? record : (list.length ? 0 : -1);
    },

    // The sorted example indices of the rows of one split.
    indices(rows, split) {
        return (rows || [])
            .filter(row => String(row.split) === String(split))
            .map(row => Number(row.example_idx))
            .sort((a, b) => a - b);
    },

    // The matched example after (direction 1) or before (-1) `current`, or null.
    neighbour(indices, current, direction) {
        if (direction > 0) {
            return indices.find(i => i > current) ?? null;
        }
        return [...indices].reverse().find(i => i < current) ?? null;
    },

    // 1-based position of `current` among the indices, 0 when it is not a match.
    position(indices, current) {
        return indices.indexOf(current) + 1;
    },

    // "Matched story 3 / 12", "No story matched", or "12 matched" (+ a hint) when the open example is not a match.
    countText(position, total, label) {
        if (total === 0) {
            return `No ${label} matched`;
        }
        if (position > 0) {
            return `Matched ${label} ${position} / ${total}`;
        }
        return `${total} matched · this ${label} is not one of them`;
    },

    // The id of the column of a match detail (`<campaign>/<key>`), or null. A column of the same campaign stands in
    // when the exact key is not there.
    columnForDetail(detail, columns) {
        const annotator = detail && detail.annotator;
        if (!annotator) {
            return null;
        }
        const ids = Array.from(columns || [], c => (typeof c === 'string' ? { id: c, campaign_id: c.split('/')[0] } : c));
        const exact = ids.find(c => c.id === `${annotator.campaign_id}/${annotator.key}`);
        return (exact || ids.find(c => c.campaign_id === annotator.campaign_id) || {}).id ?? null;
    },

    // The annotator options of a schema with the labels of the viewer's names setting (`labelOf(option)`); the
    // option values (keys) stay. Returns a copy.
    withAnnotatorLabels(schema, labelOf) {
        const copy = JSON.parse(JSON.stringify(schema || { fields: [] }));
        (copy.fields || []).forEach(field => {
            if (field.name === 'annotator') {
                field.options = (field.options || []).map(option => ({ ...option, label: labelOf(option) }));
            }
        });
        return copy;
    },
};

if (typeof module !== 'undefined' && module.exports) {
    module.exports = { BrowseFilters };
}
