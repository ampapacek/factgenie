// Citation markers in model outputs, shown as superscript numbers that point
// to a source. Loaded after output-renderers.js; registers a pass there.
//
// The marker format is one labelled bracket marker per source, `[^S7]` or
// `[S7]` (1 to 3 capital letters and a number), stacked without spaces for
// several sources. A bare `[1]` and footnotes like `[^1]` are not citations.
// The saved annotation text keeps the marker as written.

const CitationPass = {
    formats: { 'bracket-label': /\[\^?([A-Z]{1,3}\d+)\]/g },
    exact: /^\[\^?([A-Z]{1,3}\d+)\]$/,

    marker() {
        return this.formats['bracket-label'];
    },

    // With display "superscript" each marker becomes one unit shown as its
    // label number in a <sup>; adjacent markers share one <sup> separated by
    // commas. Any other display leaves the units unchanged. Markers are
    // converted only where all their characters are visible as written in
    // one container outside code.
    apply(rendered, display) {
        rendered.citations = [];
        if (display !== 'superscript') {
            return rendered;
        }
        const groups = this._groups(rendered);
        if (groups.length === 0) {
            return rendered;
        }
        const groupAt = new Map(groups.map(group => [group.start, group]));
        const touched = new Set(groups.map(group => group.container));
        const runs = new Map();
        const runSlot = container => {
            if (!runs.has(container)) {
                const slot = document.createElement('span');
                slot.className = 'citation-run';
                container.append(slot);
                runs.set(container, slot);
            }
            return runs.get(container);
        };

        const units = [];
        let skipUntil = 0;
        rendered.units.forEach(unit => {
            if (unit.start < skipUntil) {
                return;
            }
            const group = groupAt.get(unit.start);
            if (group) {
                skipUntil = group.end;
                rendered.citations.push(...group.markers);
                units.push(...this._superscript(group));
                // text after the superscript goes into a new run
                runs.delete(group.container);
                return;
            }
            units.push(touched.has(unit.container) ? { ...unit, container: runSlot(unit.container) } : unit);
        });
        rendered.units = units;
        return rendered;
    },

    // Markers whose characters are all visible as written in one container,
    // grouped when they follow each other directly.
    _groups(rendered) {
        const text = rendered.chars.join('');
        const unitAt = new Map(rendered.units.map(unit => [unit.start, unit]));
        const groups = [];
        let cp = 0;
        let last = 0;
        for (const match of text.matchAll(this.marker())) {
            cp += Array.from(text.slice(last, match.index)).length;
            last = match.index;
            const start = cp;
            const end = start + Array.from(match[0]).length;
            const container = unitAt.get(start)?.container;
            let visible = Boolean(container) && !(container.nodeType === 1 && container.closest('code, pre'));
            for (let i = start; visible && i < end; i++) {
                const unit = unitAt.get(i);
                visible = unit && unit.end === i + 1 && unit.container === container && unit.display === rendered.chars[i];
            }
            if (!visible) {
                continue;
            }
            const marker = { start, end, label: match[1] };
            const previous = groups[groups.length - 1];
            if (previous && previous.end === start && previous.container === container) {
                previous.markers.push(marker);
                previous.end = end;
            } else {
                groups.push({ start, end, container, markers: [marker] });
            }
        }
        return groups;
    },

    _superscript(group) {
        const sup = document.createElement('sup');
        sup.className = 'citation-group';
        group.container.append(sup);
        return group.markers.map((marker, index) => {
            if (index > 0) {
                sup.append(document.createTextNode(','));
            }
            const citation = document.createElement('span');
            citation.className = 'citation';
            citation.dataset.label = marker.label;
            sup.append(citation);
            return {
                start: marker.start,
                end: marker.end,
                container: citation,
                display: marker.label.match(/\d+$/)[0],
                kind: 'citation',
            };
        });
    },

    // Splits a words-mode token before and after each marker
    // (`text.` | `[^S7]` | `[^S10]`), so a single citation can be annotated.
    // Returns the pieces, or [part] when it holds no marker.
    splitToken(part) {
        const pieces = [];
        let last = 0;
        for (const match of part.matchAll(this.marker())) {
            if (match.index > last) {
                pieces.push(part.slice(last, match.index));
            }
            pieces.push(match[0]);
            last = match.index + match[0].length;
        }
        if (last === 0) {
            return [part];
        }
        if (last < part.length) {
            pieces.push(part.slice(last));
        }
        return pieces;
    },
};

SpanRenderers.addPass((rendered, options) => CitationPass.apply(rendered, options.citations));
// a citation unit shows the number of its label instead of the marker
SpanRenderers.unitChecks.citation = (raw, unit) => {
    const match = raw.match(CitationPass.exact);
    return Boolean(match) && match[1].match(/\d+$/)[0] === unit.display;
};

// The sources that citation superscripts point to. A provider finds the
// source of a label: { find(label, context) -> { element, title } | null },
// where context is { output } (the output record, or null).
const CitationSources = {
    provider: null,

    // Sets the provider of the page.
    use(provider) {
        this.provider = provider;
    },

    // Sources listed in the input panel (`selector`, e.g. "#examplearea"):
    // the list item whose <code> starts with "[S7]", else the nth item of the
    // first ordered list for label number n.
    inputPanel(selector) {
        return {
            find(label) {
                const area = document.querySelector(selector);
                if (!area) {
                    return null;
                }
                const code = Array.from(area.querySelectorAll('code'))
                    .find(element => element.textContent.trim().startsWith(`[${label}]`));
                if (code) {
                    return { element: code.closest('li') ?? code, title: code.textContent.trim().slice(label.length + 2).trim() };
                }
                const number = Number(String(label).match(/\d+$/)?.[0]);
                const list = area.querySelector('ol');
                const item = list ? Array.from(list.children).filter(child => child.tagName === 'LI')[number - 1] : null;
                if (number > 0 && item) {
                    return { element: item, title: item.querySelector('code')?.textContent.trim() ?? '' };
                }
                return null;
            },
        };
    },

    find(label, context = {}) {
        return this.provider ? this.provider.find(label, context) : null;
    },

    // Adds the source tooltip (followed by `hint`) to the superscripts in
    // `container` and marks the ones without a source as unresolved.
    resolve(container, context = {}, hint = '') {
        container?.querySelectorAll('.citation').forEach(citation => {
            const label = citation.dataset.label;
            const source = this.find(label, context);
            citation.classList.toggle('citation-unresolved', !source);
            citation.title = source
                ? `${label}: ${source.title || 'source'}${hint}`
                : `${label}: source not found`;
        });
    },

    // Scrolls to the source of `label` and flashes it.
    show(label, context = {}) {
        const source = this.find(label, context);
        if (!source) {
            return false;
        }
        const element = source.element;
        element.scrollIntoView({ behavior: 'smooth', block: 'center' });
        element.classList.remove('citation-source-flash');
        // restart the animation
        void element.offsetWidth;
        element.classList.add('citation-source-flash');
        clearTimeout(element.citationFlashTimer);
        element.citationFlashTimer = setTimeout(() => element.classList.remove('citation-source-flash'), 2000);
        return true;
    },
};
