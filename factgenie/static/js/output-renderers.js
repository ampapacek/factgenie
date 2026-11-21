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

// Markdown (GFM) renderer. Parses with the vendored MdastGfm bundle and maps
// every visible character back to its raw code-point range. The DOM is built
// with createElement/textContent only; raw HTML in the text stays text.
const MD_ASCII_PUNCT = /^[!-/:-@[-`{-~]$/;
const MD_ENTITY = /^&(?:#[xX]([0-9a-fA-F]{1,6})|#(\d{1,7})|([A-Za-z][A-Za-z0-9]{0,31}));/;
const MD_SAFE_URL = /^https?:\/\//i;

class MarkdownRenderer {
    render(rawText) {
        const text = String(rawText);
        const chars = Array.from(text);
        const root = document.createDocumentFragment();
        const units = [];
        if (typeof MdastGfm === 'undefined') {
            throw new Error('MdastGfm bundle is not loaded');
        }
        const tree = MdastGfm.parse(text);

        // parser offsets are UTF-16 units; atoms use code points
        const cpAt = new Array(text.length + 1);
        let cp = 0;
        for (let i = 0; i < text.length; cp++) {
            const width = text.codePointAt(i) > 0xffff ? 2 : 1;
            cpAt[i] = cp;
            if (width === 2) {
                cpAt[i + 1] = cp;
            }
            i += width;
        }
        cpAt[text.length] = cp;

        const ctx = { chars, units, cpAt };
        this._blocks(tree, root, ctx);
        return { chars, root, units };
    }

    _range(node, ctx) {
        const start = node.position?.start?.offset;
        const end = node.position?.end?.offset;
        if (!Number.isInteger(start) || !Number.isInteger(end)) {
            return null;
        }
        return [ctx.cpAt[start], ctx.cpAt[end]];
    }

    _el(tag, parent, className = null) {
        const el = document.createElement(tag);
        if (className) {
            el.className = className;
        }
        parent.append(el);
        return el;
    }

    // A fresh container for text that atoms are appended to later; one per
    // text node keeps atoms in document order around inline elements.
    _slot(parent, tag = 'span', className = 'md-text') {
        return this._el(tag, parent, className);
    }

    _blocks(node, parent, ctx, tight = false) {
        (node.children || []).forEach(child => this._block(child, parent, ctx, tight));
    }

    _block(node, parent, ctx, tight) {
        switch (node.type) {
            case 'paragraph':
                this._inlines(node, tight ? parent : this._el('p', parent), ctx);
                if (tight) {
                    this._el('span', parent, 'md-tight-break');
                }
                return;
            case 'heading':
                this._inlines(node, this._el(`h${Math.min(Math.max(node.depth || 1, 1), 6)}`, parent, 'md-heading'), ctx);
                return;
            case 'thematicBreak':
                this._el('hr', parent);
                return;
            case 'blockquote':
                this._blocks(node, this._el('blockquote', parent, 'md-blockquote'), ctx);
                return;
            case 'list': {
                // ordered lists show their numbers as written (visible text
                // that can be annotated); bullets are drawn by the <ul>
                const list = this._el(node.ordered ? 'ol' : 'ul', parent, node.ordered ? 'md-ol' : null);
                (node.children || []).forEach(item => {
                    const li = this._el('li', list);
                    if (node.ordered) {
                        this._listNumber(item, this._slot(li, 'span', 'md-list-number'), ctx);
                    }
                    if (typeof item.checked === 'boolean') {
                        this._el('span', li, 'md-task').textContent = item.checked ? '☑ ' : '☐ ';
                    }
                    this._blocks(item, li, ctx, !(node.spread || item.spread));
                    // drop the separator after the last tight paragraph
                    if (li.lastChild?.className === 'md-tight-break') {
                        li.lastChild.remove();
                    }
                });
                return;
            }
            case 'code': {
                const code = this._slot(this._el('pre', parent, 'md-code'), 'code', null);
                this._codeBlock(node, code, ctx);
                return;
            }
            case 'table':
                this._table(node, parent, ctx);
                return;
            default:
                // html, definitions, footnote definitions, anything unknown:
                // the raw text stays visible as written
                this._rawVisible(node, this._slot(parent, 'div', 'md-raw'), ctx);
        }
    }

    _listNumber(item, container, ctx) {
        const range = this._range(item, ctx);
        if (!range) {
            return;
        }
        const head = ctx.chars.slice(range[0], Math.min(range[1], range[0] + 11)).join('');
        const marker = head.match(/^\d{1,9}[.)]/);
        if (!marker) {
            return;
        }
        for (let i = range[0]; i < range[0] + marker[0].length; i++) {
            this._push(ctx, container, i, i + 1, ctx.chars[i]);
        }
    }

    _table(node, parent, ctx) {
        const table = this._el('table', parent, 'md-table');
        const align = Array.isArray(node.align) ? node.align : [];
        (node.children || []).forEach((row, rowIndex) => {
            const section = rowIndex === 0
                ? this._el('thead', table)
                : (table.tBodies[0] || this._el('tbody', table));
            const tr = this._el('tr', section);
            (row.children || []).forEach((cell, cellIndex) => {
                const td = this._el(rowIndex === 0 ? 'th' : 'td', tr);
                if (['left', 'right', 'center'].includes(align[cellIndex])) {
                    td.style.textAlign = align[cellIndex];
                }
                this._inlines(cell, td, ctx);
            });
        });
    }

    _inlines(node, parent, ctx) {
        (node.children || []).forEach(child => this._inline(child, parent, ctx));
    }

    _inline(node, parent, ctx) {
        switch (node.type) {
            case 'text':
                this._text(node, this._slot(parent), ctx, {});
                return;
            case 'inlineCode':
                this._inlineCode(node, this._slot(parent, 'code', null), ctx);
                return;
            case 'strong':
                this._inlines(node, this._el('strong', parent), ctx);
                return;
            case 'emphasis':
                this._inlines(node, this._el('em', parent), ctx);
                return;
            case 'delete':
                this._inlines(node, this._el('del', parent), ctx);
                return;
            case 'link': {
                let link;
                if (MD_SAFE_URL.test(String(node.url || ''))) {
                    link = this._el('a', parent, 'md-link');
                    link.setAttribute('href', node.url);
                    link.setAttribute('target', '_blank');
                    link.setAttribute('rel', 'noopener noreferrer');
                } else {
                    link = this._el('span', parent, 'md-link');
                }
                this._inlines(node, link, ctx);
                return;
            }
            case 'linkReference':
                this._inlines(node, this._el('span', parent, 'md-link'), ctx);
                return;
            case 'break':
                this._break(node, this._slot(parent), ctx);
                return;
            default:
                // inline html, images, footnote calls, anything unknown
                this._rawVisible(node, this._slot(parent), ctx);
        }
    }

    _push(ctx, container, start, end, display) {
        ctx.units.push({ start, end, container, display });
    }

    _rawVisible(node, container, ctx) {
        const range = this._range(node, ctx);
        if (!range) {
            return;
        }
        for (let i = range[0]; i < range[1]; i++) {
            this._push(ctx, container, i, i + 1, ctx.chars[i]);
        }
    }

    _break(node, container, ctx) {
        const range = this._range(node, ctx);
        if (!range) {
            return;
        }
        for (let i = range[1] - 1; i >= range[0]; i--) {
            if (ctx.chars[i] === '\n') {
                this._push(ctx, container, i, i + 1, '\n');
                return;
            }
        }
    }

    _text(node, container, ctx, opts) {
        const range = this._range(node, ctx);
        if (range) {
            this._align(ctx, container, range[0], range[1], String(node.value ?? ''), opts);
        }
    }

    _inlineCode(node, container, ctx) {
        const range = this._range(node, ctx);
        if (!range) {
            return;
        }
        let [start, end] = range;
        while (start < end && ctx.chars[start] === '`') start++;
        while (end > start && ctx.chars[end - 1] === '`') end--;
        // one padding space (or line ending) on both sides is stripped
        // unless the content is only spaces
        const padding = char => char === ' ' || char === '\n';
        const content = ctx.chars.slice(start, end);
        if (content.length >= 2 && padding(content[0]) && padding(content[content.length - 1]) && !content.every(char => char === ' ')) {
            start += 1;
            end -= 1;
        }
        this._align(ctx, container, start, end, String(node.value ?? ''), { code: true });
    }

    _codeBlock(node, container, ctx) {
        const range = this._range(node, ctx);
        if (!range) {
            return;
        }
        let [start, end] = range;
        const value = String(node.value ?? '');
        const rawLines = ctx.chars.slice(start, end).join('').split('\n');
        // An indented code block has one raw line per value line; a fenced
        // one has an extra opening line (and a closing one if closed). The
        // line count keeps an indented line like "    ```" from being taken
        // for a fence; it does not matter for an empty value.
        const valueLines = value.split('\n').length;
        const fence = rawLines[0].match(/^ {0,3}(`{3,}|~{3,})/);
        if (fence && (value === '' || rawLines.length > valueLines)) {
            // fenced: skip the opening fence line and a closing fence line
            // (same character, at least as long as the opening fence)
            start += Array.from(rawLines[0]).length + 1;
            const lastLine = rawLines[rawLines.length - 1];
            const closing = lastLine.match(/^[\s>]*(`+|~+)\s*$/);
            if (rawLines.length > 1 && (value === '' || rawLines.length >= valueLines + 2)
                && closing && closing[1][0] === fence[1][0] && closing[1].length >= fence[1].length) {
                end -= Array.from(lastLine).length;
            }
        }
        this._align(ctx, container, Math.min(start, end), end, value, { code: true, block: true });
    }

    // Maps the characters of a parsed value onto the raw range [start, end).
    // Raw characters that do not appear in the value are hidden syntax (line
    // prefixes, indentation, escape backslashes, entity sources). If the value
    // cannot be aligned, the whole range becomes one unit.
    _align(ctx, container, start, end, value, opts) {
        const raw = ctx.chars;
        const target = Array.from(value);
        const units = [];
        let i = start;
        let j = 0;
        let atLineStart = false;

        while (j < target.length) {
            if (i >= end) {
                return this._alignFailed(ctx, container, start, end, value);
            }
            if (opts.block && (i === start || atLineStart)) {
                i = this._skipLinePrefix(raw, i, end, target, j);
                atLineStart = false;
            }
            const char = raw[i];
            if (!opts.code && char === '\\' && i + 1 < end && raw[i + 1] === target[j] && MD_ASCII_PUNCT.test(target[j])) {
                units.push([i, i + 2, target[j]]);
                i += 2;
                j += 1;
                atLineStart = false;
                continue;
            }
            if (!opts.code && char === '&') {
                const decoded = this._entityAt(raw, i, end);
                // autolink literals keep entities undecoded
                const literal = decoded && target.slice(j, j + decoded.length).join('') === raw.slice(i, i + decoded.length).join('');
                if (decoded && !literal) {
                    const decodedChars = Array.from(decoded.value);
                    if (target.slice(j, j + decodedChars.length).join('') === decoded.value) {
                        units.push([i, i + decoded.length, decoded.value]);
                        i += decoded.length;
                        j += decodedChars.length;
                        atLineStart = false;
                        continue;
                    }
                }
            }
            if (char === target[j]) {
                units.push([i, i + 1, char]);
                atLineStart = char === '\n';
                i += 1;
                j += 1;
                continue;
            }
            if (opts.code && char === '\n' && target[j] === ' ') {
                // line endings in inline code are shown as spaces
                units.push([i, i + 1, ' ']);
                i += 1;
                j += 1;
                continue;
            }
            if (/\s/.test(char) || (atLineStart && char === '>')) {
                i += 1;
                continue;
            }
            return this._alignFailed(ctx, container, start, end, value);
        }
        units.forEach(([unitStart, unitEnd, display]) => this._push(ctx, container, unitStart, unitEnd, display));
    }

    // In code blocks a line of the value is the end of its raw line; the
    // rest of the raw line before it is indentation or container prefix.
    // Skipping it here keeps whitespace in the code on its own offsets
    // (greedy alignment would take the indentation for it).
    _skipLinePrefix(raw, i, end, target, j) {
        let lineEnd = i;
        while (lineEnd < end && raw[lineEnd] !== '\n') lineEnd++;
        let targetEnd = j;
        while (targetEnd < target.length && target[targetEnd] !== '\n') targetEnd++;
        const length = targetEnd - j;
        const from = lineEnd - length;
        if (from < i) {
            return i;
        }
        for (let k = i; k < from; k++) {
            if (!/[\s>]/.test(raw[k])) {
                return i;
            }
        }
        for (let k = 0; k < length; k++) {
            if (raw[from + k] !== target[j + k]) {
                return i;
            }
        }
        return from;
    }

    // The whole range becomes one unit marked as unaligned, which fails the
    // checks, so it is never annotated silently.
    _alignFailed(ctx, container, start, end, value) {
        console.warn('[FactGenie rendering] could not align a Markdown text node', { start, end, value });
        if (end > start) {
            this._push(ctx, container, start, end, value);
            ctx.units[ctx.units.length - 1].unaligned = true;
        }
    }

    // The decoded value when `raw` is exactly one character reference
    // (e.g. "&amp;", "&#x41;"), else null.
    static decodeEntity(raw) {
        if (typeof MdastGfm === 'undefined') {
            return null;
        }
        const chars = Array.from(String(raw));
        const decoded = MarkdownRenderer.prototype._entityAt(chars, 0, chars.length);
        return decoded && decoded.length === chars.length ? decoded.value : null;
    }

    _entityAt(raw, i, end) {
        const source = raw.slice(i, Math.min(end, i + 40)).join('');
        const match = source.match(MD_ENTITY);
        if (!match) {
            return null;
        }
        let value;
        if (match[3]) {
            value = MdastGfm.decodeNamedCharacterReference(match[3]);
            if (!value) {
                return null;
            }
        } else {
            const code = parseInt(match[1] ?? match[2], match[1] ? 16 : 10);
            // same replacements as the parser (micromark): controls,
            // surrogates, noncharacters and out-of-range codes become U+FFFD
            const replaced = code < 9 || code === 11 || (code > 13 && code < 32)
                || (code > 126 && code < 160) || (code > 55295 && code < 57344)
                || (code > 64975 && code < 65008) || (code & 65535) === 65535
                || (code & 65535) === 65534 || code > 1114111;
            value = replaced ? '\uFFFD' : String.fromCodePoint(code);
        }
        return { value, length: Array.from(match[0]).length };
    }
}

const SpanRenderers = {
    renderers: { plain: new PlainRenderer(), markdown: new MarkdownRenderer() },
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

    // Renders text without atoms (the Browse box without annotations).
    // Returns { root, problems, segments }: problems lists failed unit checks;
    // segments maps the shown text back to raw offsets,
    // [{ element, units: [{ start, end, from, to }] }], where each element is
    // a span with one text node and from/to are offsets into its text.
    renderStatic(rawText, format = 'plain', options = {}) {
        const rendered = this.render(rawText, format, options);
        const segments = [];
        let lastContainer = null;
        let segment = null;
        let text = '';
        const flush = () => {
            if (segment) {
                segment.element.textContent = text;
            }
        };
        rendered.units.forEach(unit => {
            if (unit.display === '\n') {
                flush();
                unit.container.append(document.createElement('br'));
                segment = null;
                return;
            }
            if (unit.container !== lastContainer || !segment) {
                flush();
                segment = { element: document.createElement('span'), units: [] };
                text = '';
                unit.container.append(segment.element);
                segments.push(segment);
            }
            const from = text.length;
            text += unit.display;
            segment.units.push({ start: unit.start, end: unit.end, from, to: text.length });
            lastContainer = unit.container;
        });
        flush();
        return { root: rendered.root, problems: this.checkUnits(rendered), segments };
    },

    // Checks of the units of a rendering: they lie inside the text, are in
    // raw order, do not overlap, and show their raw characters (or the
    // decoded form of an escape or of exactly one entity). A unit with a
    // `kind` is checked by the check a pass registered for that kind. A unit
    // the renderer could not align always fails. Returns the problems.
    unitChecks: {},

    checkUnits(rendered) {
        const problems = [];
        let previousEnd = 0;
        rendered.units.forEach((unit, index) => {
            if (!(unit.start >= 0 && unit.end > unit.start && unit.end <= rendered.chars.length)) {
                problems.push({ check: 1, message: 'unit outside the text', index, start: unit.start, end: unit.end });
            } else if (unit.start < previousEnd) {
                problems.push({ check: 1, message: 'units out of order or overlapping', index, start: unit.start });
            } else {
                const raw = rendered.chars.slice(unit.start, unit.end).join('');
                const kindCheck = unit.kind ? this.unitChecks[unit.kind] : null;
                const decoded = (kindCheck ? kindCheck(raw, unit) : false)
                    || raw === `\\${unit.display}`
                    || (raw.startsWith('&') && MarkdownRenderer.decodeEntity(raw) === unit.display)
                    || (raw === '\n' && unit.display === ' ');
                if (unit.unaligned) {
                    problems.push({ check: 2, message: 'text could not be aligned with its raw characters', index, start: unit.start, raw, display: unit.display });
                } else if ((unit.kind && !decoded) || (unit.display !== raw && !decoded)) {
                    problems.push({ check: 2, message: 'unit shows other text than its raw characters', index, start: unit.start, raw, display: unit.display });
                }
            }
            previousEnd = Math.max(previousEnd, unit.end);
        });
        return problems;
    },

    // Case-insensitive matches of `needle` in `rawText` as code-point ranges
    // [{ start, end }], i.e. in the offsets of atoms and annotations. An
    // empty needle finds nothing.
    findText(rawText, needle) {
        const loweredNeedle = String(needle ?? '').toLowerCase();
        if (!loweredNeedle) {
            return [];
        }
        // UTF-16 offset in the lowered text -> code-point offset in the raw text
        const starts = new Map();
        let haystack = '';
        Array.from(String(rawText ?? '')).forEach((char, index) => {
            starts.set(haystack.length, index);
            haystack += char.toLowerCase();
        });
        starts.set(haystack.length, starts.size);
        const ranges = [];
        let searchFrom = 0;
        while (searchFrom <= haystack.length) {
            const index = haystack.indexOf(loweredNeedle, searchFrom);
            if (index < 0) {
                break;
            }
            const start = starts.get(index);
            const end = starts.get(index + loweredNeedle.length);
            if (start !== undefined && end !== undefined) {
                ranges.push({ start, end });
            }
            searchFrom = index + loweredNeedle.length;
        }
        return ranges;
    },

    // Values of `citation_display`; citations.js draws them.
    CITATION_DISPLAYS: ['superscript', 'none'],

    // What a config means for the display: { format, citations, hasRenderedView }.
    // Takes any object with `output_format` and `citation_display` (a dataset
    // overview entry, a campaign config, an annotation record).
    // - format: the renderer; an unknown value is plain.
    // - citations: the citation display of the rendered view. Unset, it is
    //   "superscript" when the format is not plain and null for plain text;
    //   an unknown value is "superscript".
    // - hasRenderedView: the format is not plain or a citation display is set.
    settings(config) {
        const value = config?.output_format;
        const format = Object.prototype.hasOwnProperty.call(this.renderers, value) ? value : 'plain';
        if (value !== undefined && value !== null && value !== '' && format !== value) {
            this._warnOnce(`Unknown output_format "${value}", using "plain".`);
        }
        const displayValue = config?.citation_display;
        let display = null;
        if (typeof displayValue === 'string' && displayValue !== '') {
            display = this.CITATION_DISPLAYS.includes(displayValue) ? displayValue : 'superscript';
            if (display !== displayValue) {
                this._warnOnce(`Unknown citation_display "${displayValue}", using "superscript".`);
            }
        }
        return {
            format,
            citations: display ?? (format !== 'plain' ? 'superscript' : null),
            hasRenderedView: format !== 'plain' || display !== null,
        };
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
    module.exports = { SpanRenderers, PlainRenderer, MarkdownRenderer };
}
