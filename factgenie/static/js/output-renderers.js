// Output renderers for the span annotator.
//
// A renderer turns the raw output text (the string as stored, which
// annotation offsets refer to) into a DOM skeleton plus a list of visible
// units:
//
//   render(rawText) -> {
//       chars,      // raw text as an array of code points
//       root,       // DocumentFragment with the rendered skeleton
//       units,      // [{ start, end, container, display, kind? }] in raw order
//   }
//
// A unit covers the raw code points [start, end) and shows `display` inside
// `container` (an element of `root`, or `root` itself). A display of "\n" is
// shown as <br>. Raw code points not covered by any unit are hidden syntax.
// Units must come in raw order, and text inside one container must not be
// followed by element children of that container (renderers use one slot
// element per text run). The annotator builds atoms (`.annotatable` spans)
// from the units and knows nothing of the format.
//
// Passes (e.g. citations.js) run after the renderer and may change or merge
// units; they keep the raw ranges.

class PlainRenderer {
    render(rawText) {
        const chars = Array.from(String(rawText));
        const root = document.createDocumentFragment();
        const units = chars.map((char, index) => ({
            start: index,
            end: index + 1,
            container: root,
            display: char,
        }));
        return { chars, root, units };
    }
}

const SpanRenderers = {
    renderers: { plain: new PlainRenderer() },
    passes: [],

    // The renderer for `format`; an unknown format is plain.
    get(format) {
        return Object.prototype.hasOwnProperty.call(this.renderers, format) ? this.renderers[format] : this.renderers.plain;
    },

    // fn(rendered, options) -> rendered, run after the renderer in the order added
    addPass(fn) {
        this.passes.push(fn);
    },

    // Renders with the renderer for `format`, then applies every pass.
    render(rawText, format = 'plain', options = {}) {
        let rendered = this.get(format).render(String(rawText ?? ''), options);
        this.passes.forEach(pass => {
            rendered = pass(rendered, options);
        });
        return rendered;
    },

    // What a config means for the display: { format, citations, hasRenderedView }.
    // Takes any object with `output_format` (a dataset overview entry, a
    // campaign config, an annotation record).
    settings(config) {
        const value = config?.output_format;
        const format = Object.prototype.hasOwnProperty.call(this.renderers, value) ? value : 'plain';
        if (value !== undefined && value !== null && value !== '' && format !== value) {
            this._warnOnce(`Unknown output_format "${value}", using "plain".`);
        }
        return { format, citations: null, hasRenderedView: format !== 'plain' };
    },

    _warnOnce(message) {
        this._warned = this._warned || new Set();
        if (!this._warned.has(message)) {
            this._warned.add(message);
            console.warn(`[FactGenie rendering] ${message}`);
        }
    },
};

if (typeof module !== 'undefined' && module.exports) {
    module.exports = { SpanRenderers, PlainRenderer };
}
