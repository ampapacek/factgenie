// The view of the outputs on the annotation page. A campaign uses only its
// own config keys, never the dataset's:
//   output_format: plain | markdown
//   citation_display: superscript | none (unset: superscripts in a rendered
//     view); citation superscripts point to the sources in the input panel
//   annotation_view: rendered | raw, the view annotators annotate in
//   view_switch: off | readonly | full; readonly shows the other view with
//     the annotations but without annotating
// (see SpanRenderers.settings for what they mean together). A campaign
// without a rendered view gets the plain renderer and no switch.
const OutputView = {
    VIEW_SWITCHES: ['off', 'readonly', 'full'],

    settings: { format: 'plain', citations: null, hasRenderedView: false },
    mainView: 'raw',
    viewSwitch: 'off',
    view: 'raw',
    annotator: null,
    current: null,
    // annotation indexes, in the order added
    indexes: [],
    // output records by index, the context of the citation sources
    outputs: new Map(),
    // indexes whose rendered view failed the checks; they stay in the raw
    // view for the session and can be annotated there
    fallback: new Set(),

    init(config, annotator) {
        config = config || {};
        this.annotator = annotator;
        this.settings = SpanRenderers.settings(config);
        if (this.settings.hasRenderedView) {
            this.mainView = config.annotation_view === 'raw' ? 'raw' : 'rendered';
            this.viewSwitch = this.VIEW_SWITCHES.includes(config.view_switch) ? config.view_switch : 'readonly';
        } else {
            this.mainView = 'raw';
            this.viewSwitch = 'off';
        }
        this.view = this.mainView;
        this.indexes = [];
        this.outputs = new Map();
        this.fallback = new Set();
        // words-mode tokens split at citation markers in both views, so a
        // single citation can be annotated
        this.splitCitations = this.settings.citations === 'superscript';
        this._initControls();
        CitationSources.use(CitationSources.inputPanel('#examplearea'));
        annotator.addEventListener('citationClicked', ({ objectId, label }) => {
            CitationSources.show(label, { output: this.outputs.get(objectId.slice(1)) ?? null });
        });
    },

    // Renderer options of a view.
    renderOptions(view) {
        const splitCitations = this.splitCitations;
        if (view === 'rendered') {
            return { format: this.settings.format, citations: this.settings.citations, splitCitations };
        }
        return { format: 'plain', citations: null, splitCitations };
    },

    // Adds the output of annotation `idx` (the stored text) to `paragraph` in
    // the current view. `output` is the output record, if any.
    addDocument(idx, paragraph, rawText, output = null) {
        this.indexes.push(idx);
        this.outputs.set(String(idx), output);
        this._render(idx, options => this.annotator.addDocument(this._docId(idx), paragraph, true, rawText, options));
    },

    // Called when annotation `idx` is shown.
    show(idx) {
        this.current = idx;
        this._resolveCitations();
        this._updateControls();
    },

    _resolveCitations() {
        if (this.current === null) {
            return;
        }
        CitationSources.resolve($(`#out-text-${this.current}`)[0], { output: this.outputs.get(String(this.current)) ?? null },
            ' (Ctrl/Cmd+click to show the source)');
    },

    setView(view) {
        if (view === this.view || !this.settings.hasRenderedView || this.viewSwitch === 'off') {
            return;
        }
        this.view = view;
        this.indexes.forEach(idx => {
            this._render(idx, options => this.annotator.renderDocument(this._docId(idx), options));
        });
        this._resolveCitations();
        this._updateControls();
    },

    _docId(idx) {
        return `p${idx}`;
    },

    // Renders with `render` (addDocument or renderDocument) in the current
    // view. An output whose rendered view fails the checks is shown raw.
    _render(idx, render) {
        if (!this.settings.hasRenderedView) {
            render(this.renderOptions('raw'));
            return;
        }
        const docId = this._docId(idx);
        const paragraph = $(`#out-text-${idx}-par`);
        const options = view => {
            const result = this.renderOptions(view);
            paragraph.toggleClass('md-rendered', result.format !== 'plain');
            return result;
        };
        if (this.fallback.has(String(idx))) {
            render(options('raw'));
            this.annotator.setDocumentReadOnly(docId, false);
            return;
        }
        render(options(this.view));
        if (this.view === 'rendered' && this.annotator.getDocumentCheck(docId)?.ok === false) {
            console.warn(`[FactGenie spans] Output ${idx} is shown as plain text because its rendered view failed the checks above.`);
            this.fallback.add(String(idx));
            this.annotator.renderDocument(docId, options('raw'));
            this.annotator.setDocumentReadOnly(docId, false);
            return;
        }
        const readOnly = this.viewSwitch === 'readonly' && this.view !== this.mainView;
        this.annotator.setDocumentReadOnly(docId, readOnly);
    },

    _initControls() {
        if (!this.settings.hasRenderedView) {
            return;
        }
        const info = $('#text-type-info').addClass('d-flex flex-wrap align-items-center gap-2');
        info.append($('<span>', { id: 'output-view-note', class: 'small text-muted' }));
        if (this.viewSwitch === 'off') {
            return;
        }
        const group = $('<div>', { id: 'output-view-switch', class: 'btn-group btn-group-sm ms-auto', role: 'group', 'aria-label': 'Output view' });
        ['rendered', 'raw'].forEach(view => {
            const viewOnly = this.viewSwitch === 'readonly' && view !== this.mainView;
            $('<button>', { type: 'button', class: 'btn btn-outline-secondary', 'data-view': view })
                .text((view === 'rendered' ? 'Rendered' : 'Raw') + (viewOnly ? ' (view only)' : ''))
                .attr('title', view === 'rendered' ? 'Show the outputs with formatting' : 'Show the outputs as written')
                .on('click', () => this.setView(view))
                .appendTo(group);
        });
        info.append(group);
    },

    // Shows the switch and the note for the current output.
    _updateControls() {
        if (!this.settings.hasRenderedView) {
            return;
        }
        const fallback = this.fallback.has(String(this.current));
        $('#output-view-switch').toggle(!fallback);
        $('#output-view-switch button').each((_, button) => {
            const active = $(button).data('view') === this.view;
            $(button).toggleClass('active', active).attr('aria-pressed', active ? 'true' : 'false');
        });
        const note = $('#output-view-note').empty().removeAttr('title');
        if (fallback) {
            note.text('Shown as plain text')
                .attr('title', 'The formatted view of this output could not be checked, so it is shown as written. Details are in the browser console.');
        } else if (this.viewSwitch === 'readonly' && this.view !== this.mainView) {
            note.append(
                'View only. ',
                $('<a>', { href: '#' }).text('Switch back to annotate.').on('click', event => {
                    event.preventDefault();
                    this.setView(this.mainView);
                })
            );
        }
    },
};
