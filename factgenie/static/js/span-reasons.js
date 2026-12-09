// Reasons of annotation spans: the reason dialog with the category's preset
// buttons, and the hover text of a span.
//
// A category may list `reason_presets: [{label, code?, group?}]`. A span
// stores the chosen codes as `reason_presets` (the code defaults to the
// label; see campaign_config.preset_code) and its free text as `reason`.
// Presets of one `group` exclude each other.
const spanReasons = {
    // -----------------
    // Pure helpers (tested under node)
    // -----------------

    codeOf(preset) {
        return preset.code || preset.label;
    },

    presetsOf(category) {
        return category?.reason_presets || [];
    },

    // The chosen codes after a click on `code`: removes it when chosen;
    // otherwise adds it and removes the other codes of its group. Known codes
    // come in config order, unknown codes after them in their old order.
    toggle(selected, code, presets) {
        const current = selected || [];
        let next;
        if (current.includes(code)) {
            next = current.filter(c => c !== code);
        } else {
            const group = presets.find(p => this.codeOf(p) === code)?.group;
            const excluded = group ? presets.filter(p => p.group === group).map(p => this.codeOf(p)) : [];
            next = current.filter(c => !excluded.includes(c)).concat([code]);
        }
        return this._ordered(next, presets);
    },

    _ordered(codes, presets) {
        const known = presets.map(p => this.codeOf(p));
        const unknown = codes.filter(c => !known.includes(c));
        return known.filter(c => codes.includes(c)).concat([...new Set(unknown)]);
    },

    // The preset's label, or the code itself when the category does not list it.
    labelOf(code, presets) {
        const preset = presets.find(p => this.codeOf(p) === code);
        return preset ? preset.label : code;
    },

    // The hover text of one span: "Name", "Name (Label A, Label B)",
    // "Name (reason)" or "Name (Label A, Label B; reason)".
    describe(annotation, category) {
        const name = category?.name ?? '';
        const presets = this.presetsOf(category);
        const labels = (annotation.reason_presets || []).map(code => this.labelOf(code, presets));
        const note = annotation.reason || annotation.note;
        const parts = [labels.join(', '), note].filter(Boolean);
        return parts.length > 0 ? `${name} (${parts.join('; ')})` : name;
    },

    // -----------------
    // The dialog
    // -----------------

    _modalElement: null, // created on first use and reused
    _state: null, // the open (or queued) dialog
    _hiding: false, // the modal is in its hide animation

    // Opens the reason dialog for a new span (isEdit false) or an existing
    // one. onSave({ reason, reason_presets }) gets each key only when it is
    // not empty; onCancel() is called for Cancel, the X, Escape and a click
    // beside the dialog.
    // `shown` (optional): the span as the annotator sees it, a list of
    // {text, sup} pieces (Markdown markers hidden, citations as superscript).
    open({ annotation, category, text, shown = null, isEdit = false, onSave, onCancel }) {
        if (this._state) {
            this._finish('cancel');
        }
        const presets = this.presetsOf(category);
        this._state = {
            presets,
            selected: this._ordered([...(annotation.reason_presets || [])], presets),
            onSave,
            onCancel,
            queued: true,
        };

        const $modal = this._element();
        $modal.find('.modal-title').text(isEdit ? 'Edit reason' : 'Annotation reason');
        $modal.find('.annotation-reason-prompt').empty().append(
            document.createTextNode(isEdit ? 'Reason for annotating "' : 'Please provide a reason for annotating "'),
            this._spanText(shown, text ?? annotation.text ?? ''),
            document.createTextNode('":'),
        );
        $modal.find('.annotation-reason-input').val(isEdit ? (annotation.reason ?? '') : '');
        $modal.find('[data-action="no-reason"]').toggle(!isEdit);
        this._renderPresets();

        // a dialog still hiding is shown again once it is hidden
        if (!this._hiding) {
            this._show();
        }
    },

    _spanText(shown, fallback) {
        const $strong = $('<strong>');
        if (!Array.isArray(shown) || shown.length === 0) {
            return $strong.text(fallback);
        }
        shown.forEach(piece => {
            $strong.append(piece.sup ? $('<sup>').text(piece.text) : document.createTextNode(piece.text));
        });
        return $strong;
    },

    _element() {
        if (this._modalElement) {
            return this._modalElement;
        }
        const $modal = $(`
            <div class="modal fade" id="annotation-reason-modal" tabindex="-1" aria-hidden="true">
                <div class="modal-dialog">
                    <div class="modal-content">
                        <div class="modal-header">
                            <h5 class="modal-title"></h5>
                            <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                        </div>
                        <div class="modal-body">
                            <p class="annotation-reason-prompt"></p>
                            <div class="annotation-reason-presets mb-2"></div>
                            <textarea class="form-control annotation-reason-input" rows="3" placeholder="Enter your reason..."></textarea>
                        </div>
                        <div class="modal-footer">
                            <small class="text-muted me-auto">Ctrl+Enter saves</small>
                            <button type="button" class="btn btn-outline-secondary" data-action="cancel">Cancel</button>
                            <button type="button" class="btn btn-secondary" data-action="no-reason">No reason</button>
                            <button type="button" class="btn btn-primary" data-action="save">Save</button>
                        </div>
                    </div>
                </div>
            </div>`).appendTo('body');

        $modal.on('click', '[data-action]', e => this._finish($(e.currentTarget).attr('data-action')));
        $modal.on('click', '.annotation-reason-preset', e => {
            if (!this._state) {
                return;
            }
            const code = $(e.currentTarget).attr('data-code');
            this._state.selected = this.toggle(this._state.selected, code, this._state.presets);
            this._renderPresets();
        });
        $modal.on('keydown', '.annotation-reason-input', e => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                this._finish('save');
            }
        });
        // Bootstrap dispatches its modal events as native events
        const element = $modal[0];
        element.addEventListener('shown.bs.modal', () => $modal.find('.annotation-reason-input').trigger('focus'));
        element.addEventListener('hide.bs.modal', () => {
            this._hiding = true;
        });
        element.addEventListener('hidden.bs.modal', () => {
            this._hiding = false;
            if (this._state?.queued) {
                this._show();
            } else {
                // closed by the X, Escape or a click beside the dialog
                this._finish('cancel');
            }
        });
        this._modalElement = $modal;
        return $modal;
    },

    _renderPresets() {
        const { presets, selected } = this._state;
        const known = presets.map(p => ({ code: this.codeOf(p), label: p.label }));
        // codes on the span that the config no longer lists
        const unknown = selected.filter(c => !known.some(k => k.code === c)).map(c => ({ code: c, label: c }));
        const $box = this._modalElement.find('.annotation-reason-presets').empty();
        known.concat(unknown).forEach(({ code, label }) => {
            const active = selected.includes(code);
            $('<button>', {
                type: 'button',
                class: `btn btn-sm me-1 mb-1 annotation-reason-preset ${active ? 'btn-secondary active' : 'btn-outline-secondary'}`,
                'aria-pressed': String(active),
            }).attr('data-code', code).text(label).appendTo($box);
        });
        $box.toggle(known.length + unknown.length > 0);
    },

    _show() {
        this._state.queued = false;
        bootstrap.Modal.getOrCreateInstance(this._modalElement[0]).show();
    },

    _finish(action) {
        const state = this._state;
        if (!state) {
            return;
        }
        this._state = null;
        if (!state.queued && !this._hiding) {
            bootstrap.Modal.getOrCreateInstance(this._modalElement[0]).hide();
        }
        if (action === 'cancel') {
            state.onCancel?.();
        } else if (action === 'no-reason') {
            state.onSave?.({});
        } else {
            const result = {};
            const reason = String(this._modalElement.find('.annotation-reason-input').val() ?? '').trim();
            if (reason) {
                result.reason = reason;
            }
            if (state.selected.length > 0) {
                result.reason_presets = state.selected;
            }
            state.onSave?.(result);
        }
    },
};
