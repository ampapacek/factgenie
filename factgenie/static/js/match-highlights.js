// Match highlights (M9): marks and clears the matches of a condition filter
// inside one container, and builds the text of one match for a match list.
//
// MatchHighlights.mark(container, matches, source) -> number of marked hits
//   matches: [{ text, kind: "span" | "text" | "slider" | "box", occurrence?, focus?, start? }]
//   source (optional, for outputs): { rawText, pieces }
//     pieces from piecesFromAtoms (the element gets the class) or from
//     piecesFromSegments (the [from, to) part of the element is wrapped in <mark>)
// MatchHighlights.clear(container)
// MatchHighlights.label(detail, schema, { annotatorLabel, recordOnly }) -> string
//
// Needs SpanRenderers (output-renderers.js) for findText when a source is given.
const MatchHighlights = {
    KIND_CLASSES: { span: 'match-span', text: 'match-highlight', slider: 'match-slider', box: 'match-box' },
    FOCUS_CLASS: 'match-focus',
    MARK_CLASS: 'match-mark',
    LABEL_LENGTH: 60,

    _element(container) {
        if (!container) {
            return null;
        }
        if (container.jquery) {
            return container.get(0) || null;
        }
        return container.nodeType === 1 ? container : null;
    },

    _kindClass(kind) {
        return this.KIND_CLASSES[kind] || this.KIND_CLASSES.text;
    },

    _length(text) {
        return Array.from(String(text ?? '')).length;
    },

    // The pieces of the atoms of a span annotator document below `root`.
    piecesFromAtoms(root) {
        const element = this._element(root);
        if (!element) {
            return [];
        }
        return Array.from(element.querySelectorAll('.annotatable[data-index][data-content]')).map(atom => {
            const start = Number(atom.dataset.index);
            return { start, end: start + this._length(atom.dataset.content), element: atom };
        });
    },

    // The pieces of a static rendering (SpanRenderers.renderStatic segments).
    piecesFromSegments(segments) {
        const pieces = [];
        (segments || []).forEach(segment => {
            segment.units.forEach(unit => {
                pieces.push({ start: unit.start, end: unit.end, element: segment.element, from: unit.from, to: unit.to });
            });
        });
        return pieces;
    },

    // Wraps [from, to) of the text of `element` (offsets into its textContent)
    // in <mark> elements, one per text node it crosses. Returns the marks.
    _wrapRange(element, from, to, className) {
        const marks = [];
        const walker = element.ownerDocument.createTreeWalker(element, 4 /* NodeFilter.SHOW_TEXT */);
        const nodes = [];
        while (walker.nextNode()) {
            nodes.push(walker.currentNode);
        }
        let offset = 0;
        nodes.forEach(node => {
            const length = node.data.length;
            const nodeStart = offset;
            offset += length;
            const start = Math.max(from, nodeStart) - nodeStart;
            const end = Math.min(to, offset) - nodeStart;
            if (end <= start) {
                return;
            }
            marks.push(this._wrapText(node, start, end, className));
        });
        return marks;
    },

    _wrapText(node, start, end, className) {
        const middle = start > 0 ? node.splitText(start) : node;
        if (end - start < middle.data.length) {
            middle.splitText(end - start);
        }
        const mark = node.ownerDocument.createElement('mark');
        mark.className = `${this.MARK_CLASS} ${className}`;
        middle.parentNode.replaceChild(mark, middle);
        mark.append(middle);
        return mark;
    },

    // Raw ranges of one match in a source: the span's own range when it has
    // `start`, else every hit of its text.
    _sourceRanges(match, rawText) {
        if (match.kind === 'span' && Number.isInteger(match.start)) {
            return [{ start: match.start, end: match.start + this._length(match.text) }];
        }
        const ranges = SpanRenderers.findText(rawText, match.text);
        if (!match.word) {
            return ranges;
        }
        const chars = Array.from(String(rawText ?? ''));
        return ranges.filter(r => !this._isWordChar(chars[r.start - 1]) && !this._isWordChar(chars[r.end]));
    },

    // A letter, digit, mark or underscore: what "contains word" must not find right before or after a hit.
    _isWordChar(char) {
        return char !== undefined && /[\p{L}\p{N}\p{M}_]/u.test(char);
    },

    _markInSource(match, source, className) {
        let ranges = this._sourceRanges(match, source.rawText);
        if (Number.isInteger(match.occurrence)) {
            ranges = ranges.slice(match.occurrence, match.occurrence + 1);
        }
        const hits = [];
        ranges.forEach(range => {
            const touched = source.pieces.filter(p => p.start < range.end && p.end > range.start);
            if (!touched.length) {
                return;
            }
            const elements = [];
            const segments = new Map();
            touched.forEach(piece => {
                if (piece.from === undefined) {
                    piece.element.classList.add(className);
                    elements.push(piece.element);
                    return;
                }
                const current = segments.get(piece.element);
                segments.set(piece.element, {
                    from: Math.min(current?.from ?? piece.from, piece.from),
                    to: Math.max(current?.to ?? piece.to, piece.to),
                });
            });
            segments.forEach(({ from, to }, element) => {
                elements.push(...this._wrapRange(element, from, to, className));
            });
            hits.push(elements);
        });
        return hits;
    },

    // Every hit of `text` in the text nodes of `element`; a hit across
    // element boundaries is not found.
    _markInTextNodes(match, element, className) {
        const needle = String(match.text ?? '').toLowerCase();
        if (!needle) {
            return [];
        }
        const walker = element.ownerDocument.createTreeWalker(element, 4 /* NodeFilter.SHOW_TEXT */, {
            acceptNode: node => (node.parentElement && node.parentElement.closest('script, style') ? 2 : 1),
        });
        const found = [];
        while (walker.nextNode()) {
            const node = walker.currentNode;
            const lowered = node.data.toLowerCase();
            let index = lowered.indexOf(needle);
            while (index >= 0) {
                const whole = !match.word || (!this._isWordChar(node.data[index - 1]) && !this._isWordChar(node.data[index + needle.length]));
                if (whole) {
                    found.push({ node, index });
                }
                index = lowered.indexOf(needle, index + needle.length);
            }
        }
        const selected = Number.isInteger(match.occurrence) ? found.slice(match.occurrence, match.occurrence + 1) : found;
        // wrap from the end, so that the offsets of earlier hits in a node stay valid
        const marks = selected
            .slice()
            .reverse()
            .map(({ node, index }) => [this._wrapText(node, index, index + needle.length, className)]);
        return marks.reverse();
    },

    _openDetails(element, container) {
        let current = element.parentElement;
        while (current) {
            if (current.tagName === 'DETAILS' && !current.open) {
                current.open = true;
            }
            if (current === container) {
                break;
            }
            current = current.parentElement;
        }
    },

    // Marks the matches; returns the number of marked hits (a slider or box counts one).
    mark(container, matches, source = null) {
        const element = this._element(container);
        if (!element) {
            return 0;
        }
        let count = 0;
        (matches || []).forEach(match => {
            if (!match) {
                return;
            }
            const className = this._kindClass(match.kind);
            let hits;
            if (match.kind === 'slider' || match.kind === 'box') {
                element.classList.add(className);
                hits = [[element]];
            } else if (source && Array.isArray(source.pieces)) {
                hits = this._markInSource(match, source, className);
            } else {
                hits = this._markInTextNodes(match, element, className);
            }
            hits = hits.filter(hit => hit.length);
            hits.forEach(hit => hit.forEach(el => this._openDetails(el, element)));
            if (match.focus && hits.length) {
                hits[0][0].classList.add(this.FOCUS_CLASS);
            }
            count += hits.length;
        });
        return count;
    },

    // Removes every mark and class of this module inside `container` (and on it).
    clear(container) {
        const element = this._element(container);
        if (!element) {
            return;
        }
        const parents = new Set();
        element.querySelectorAll(`mark.${this.MARK_CLASS}`).forEach(mark => {
            const parent = mark.parentNode;
            while (mark.firstChild) {
                parent.insertBefore(mark.firstChild, mark);
            }
            parent.removeChild(mark);
            parents.add(parent);
        });
        parents.forEach(parent => parent.normalize());
        const classes = [...Object.values(this.KIND_CLASSES), this.FOCUS_CLASS];
        [element, ...element.querySelectorAll(classes.map(c => `.${c}`).join(', '))].forEach(el => {
            el.classList.remove(...classes);
        });
    },

    shorten(text, maxLength = this.LABEL_LENGTH) {
        const normalized = String(text ?? '').replace(/\s+/g, ' ').trim();
        if (normalized.length <= maxLength) {
            return normalized;
        }
        return `${normalized.slice(0, Math.max(0, maxLength - 1)).trim()}…`;
    },

    // The text of one match detail: field and op labels from the schema, the
    // value or matched text, the setup and the annotator (by `annotatorLabel`,
    // by default the annotator's label). Never prints a key.
    label(detail, schema, options = {}) {
        const field = (schema?.fields || []).find(f => f.name === detail.field);
        const fieldLabel = field?.label || (detail.field === 'annotation' ? 'Annotation' : String(detail.field || 'Filter'));
        const opLabel = (field?.ops || []).find(op => op.name === detail.op)?.label || '';
        let text;
        if (detail.target === 'span') {
            const category = detail.category ? `${detail.category}: ` : '';
            text = `Span ${category}${this.shorten(detail.span_text || detail.matched_text || '') || '(empty)'}`;
        } else if (detail.target === 'slider') {
            const value = detail.op === 'missing' ? '' : ` ${detail.value ?? ''}`;
            text = `${fieldLabel} ${detail.slider_label || detail.sliderLabel || ''} ${opLabel}${value}`.replace(/\s+/g, ' ').trim();
        } else if (detail.field === 'annotation') {
            text = fieldLabel;
        } else {
            let value = detail.field === 'annotator' ? '' : this.shorten(detail.matched_text || detail.value || '');
            if (field?.kind === 'state') {
                value = (field.options || []).find(o => o.value === detail.value)?.label || value;
            }
            text = [fieldLabel, opLabel, value].filter(Boolean).join(' ');
        }
        const parts = [text];
        // every span detail carries its reason; only a hit found in the reason says so
        const inReason = detail.field === 'span_reason' || (detail.field === 'any_text' && detail.reason !== undefined);
        if (detail.target === 'span' && inReason) {
            parts.push('in the span reason');
        }
        if (detail.target === 'list_item') {
            parts.push(`in list ${detail.list ?? ''}, item ${detail.item ?? ''}`);
        } else if (detail.field === 'any_text') {
            const where = { input: 'in the input', part: `in input part ${detail.part || ''}`.trim(), output: 'in the output', annotation: 'in a text field' }[detail.target];
            if (where) {
                parts.push(where);
            }
        }
        if (options.recordOnly) {
            // shown on the record itself: its setup and annotator go without saying
            return parts.join(' · ');
        }
        if (detail.setup_id) {
            parts.push(String(detail.setup_id));
        }
        if (detail.annotator) {
            const who = options.annotatorLabel ? options.annotatorLabel(detail.annotator) : detail.annotator.label;
            if (who) {
                parts.push(String(who));
            }
        }
        return parts.join(' · ');
    },
};

if (typeof module !== 'undefined' && module.exports) {
    module.exports = { MatchHighlights };
}
