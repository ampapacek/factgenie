class SpanAnnotator {
    constructor() {
        this.documents = new Map();
        this.currentType = 0;
        this.annotationTypes = [];
        this.isSelecting = false;
        this.startSpan = null;
        this.lastHoveredSpan = null;
        this.selectionObjectId = null;
        this.throttledFindClosestSpan = this._throttle(
            (objectId, x, y) => this._findClosestSpan(objectId, x, y),
            100
        );
        this.eraserPreviewActive = false;
        this.rightClickPreviewActive = false;
        this.eventListeners = new Map();
        this.history = new Map(); // Map of document ID -> array of history states
        this.currentHistoryIndex = new Map(); // Map of document ID -> current history index
        this.annotateReason = false; // Whether to collect reasons for annotations
    }

    init(granularity, overlapAllowed, annotationTypes, annotateReason = false) {
        this.granularity = granularity;
        this.overlapAllowed = overlapAllowed;
        this.annotationTypes = annotationTypes;
        this.annotateReason = annotateReason;
        return this;
    }

    setCurrentAnnotationType(type) {
        // make sure that type is integer
        this.currentType = parseInt(type);

        // Get all annotatable paragraph boxes
        const paragraphBoxes = $('.annotate-box');
        const paragraphs = $('.annotatable-paragraph');

        if (type === -2) {
            // Select mode - use text cursor
            paragraphs.addClass('select-mode-enabled');
            paragraphBoxes.css('cursor', 'text');
        } else if (type === -1) {
            paragraphs.removeClass('select-mode-enabled');
            // Eraser mode - use eraser cursor
            paragraphBoxes.css('cursor', 'pointer');
        } else if (type != null) {
            paragraphs.removeClass('select-mode-enabled');
            // Annotation mode - use colored brush cursor based on category
            const color = this.annotationTypes[type]?.color;
            if (color) {
                // Create colored cursor style
                paragraphBoxes.css({
                    'cursor': `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='25' height='25' viewBox='0 0 328.862 328.862'%3E%3Cg%3E%3Cpath fill='${encodeURIComponent(color)}' d='M251.217,195.25L56.286,69.063c-4.609-2.984-10.48-3.21-15.308-0.591c-4.826,2.62-7.835,7.667-7.844,13.158l-0.375,232.206c-0.01,6.371,4.006,12.054,10.016,14.172c1.633,0.576,3.315,0.854,4.981,0.854c4.464,0,8.802-1.997,11.704-5.617l71.455-89.101l113.645-11.378c6.34-0.635,11.587-5.206,13.085-11.398C259.143,205.176,256.566,198.712,251.217,195.25z'/%3E%3C/g%3E%3C/svg%3E") 7 7, pointer`
                });
            }
        }
    }

    addEventListener(eventName, callback) {
        if (!this.eventListeners.has(eventName)) {
            this.eventListeners.set(eventName, []);
        }
        this.eventListeners.get(eventName).push(callback);
    }

    _addToHistory(objectId) {
        const doc = this.documents.get(objectId);
        if (!this.history.has(objectId)) {
            this.history.set(objectId, []);
            this.currentHistoryIndex.set(objectId, -1);
        }

        // Remove any future history after current index
        const currentIndex = this.currentHistoryIndex.get(objectId);
        this.history.get(objectId).splice(currentIndex + 1);

        // Add new state
        this.history.get(objectId).push({
            annotations: JSON.parse(JSON.stringify(doc.annotations)) // Deep copy
        });
        this.currentHistoryIndex.set(objectId, this.currentHistoryIndex.get(objectId) + 1);
    }

    undo(objectId) {
        if (!this.history.has(objectId)) return;

        const currentIndex = this.currentHistoryIndex.get(objectId);
        if (currentIndex < 0) return;

        // Restore previous state
        const previousState = this.history.get(objectId)[currentIndex];
        const doc = this.documents.get(objectId);
        doc.annotations = JSON.parse(JSON.stringify(previousState.annotations));

        // Update index
        this.currentHistoryIndex.set(objectId, currentIndex - 1);

        // Rerender
        this._renderAnnotations(objectId);
        this.emit('annotationUndone', { objectId });
    }

    emit(eventName, data) {
        if (this.eventListeners.has(eventName)) {
            this.eventListeners.get(eventName).forEach(callback => callback(data));
        }
    }

    // rawText is the output exactly as stored; offsets refer to it. Without
    // it the text of the element is used (the example annotation dialog).
    // options: { format, citations, splitCitations } (see SpanRenderers and
    // citations.js)
    addDocument(objectId, htmlObject, dynamic = false, rawText = null, options = {}) {
        const $element = $(htmlObject);
        const text = rawText ?? $element.text();
        this.documents.set(objectId, {
            element: $element,
            text: text,
            annotations: [],
            readOnly: false,
            dynamic: Boolean(dynamic)
        });
        this._renderDocument(objectId, options);

        if (dynamic) {
            this._attachEventHandlers(objectId);
        }
    }

    // Renders a document again with other options (a view switch).
    // Annotations and the undo history are raw offsets, so both are kept.
    renderDocument(objectId, options = {}) {
        if (!this.documents.has(objectId)) {
            return;
        }
        this._renderDocument(objectId, options);
        this._renderAnnotations(objectId);
    }

    _renderDocument(objectId, options) {
        const doc = this.documents.get(objectId);
        const format = options.format || 'plain';
        const rendered = SpanRenderers.render(doc.text, format, options);
        doc.splitCitations = Boolean(options.splitCitations);
        this._createSpans(doc.text, rendered, doc.splitCitations);
        const check = this._checkDocument(rendered);
        if (!check.ok) {
            console.warn(`[FactGenie spans] Rendering checks failed for ${objectId} (${format}):`, check.problems);
        }

        // native append: moving a large fragment through jQuery is slow
        doc.element.empty();
        doc.element[0]?.appendChild(rendered.root);
        if (doc.dynamic) {
            doc.element.find('a[href]').attr('title', 'Ctrl/Cmd+click to open the link');
        }

        doc.format = format;
        doc.units = rendered.units;
        // plain documents keep the original highlighting rule
        doc.exactPlain = format === 'plain' && !rendered.units.some(unit => unit.kind);
        doc.check = check;
    }

    // A read-only document shows its annotations but cannot be annotated.
    setDocumentReadOnly(objectId, readOnly) {
        const doc = this.documents.get(objectId);
        if (!doc) {
            return;
        }
        doc.readOnly = Boolean(readOnly);
        doc.element.parent().toggleClass('annotate-box-readonly', doc.readOnly);
        // the marker tooltips mention the actions
        this._renderAnnotations(objectId);
    }

    // Result of the checks of the current rendering: { ok, problems, hiddenAnnotations }.
    getDocumentCheck(objectId) {
        return this.documents.get(objectId)?.check || null;
    }

    // Checks on the atoms of a rendered document, after the unit checks
    // (SpanRenderers.checkUnits):
    // 1. atoms are in raw order, do not overlap and lie inside the text;
    // 2. each atom's data-content equals the raw slice at its index;
    // 3. every visible character is inside exactly one atom (or is whitespace
    //    between atoms), and the atoms show the units in raw order.
    _checkDocument(rendered) {
        const chars = rendered.chars;
        const problems = SpanRenderers.checkUnits(rendered);
        const atoms = [];
        rendered.root.querySelectorAll('.annotatable').forEach(span => {
            const start = Number(span.dataset.index);
            const content = String(span.dataset.content ?? '');
            const last = atoms[atoms.length - 1];
            if (last && last.start === start) {
                if (last.content !== content) {
                    problems.push({ check: 2, message: 'fragments of one atom differ', start });
                }
                return;
            }
            atoms.push({ start, end: start + this._stringLength(content), content });
        });

        let previousEnd = 0;
        atoms.forEach(atom => {
            if (!Number.isInteger(atom.start) || atom.start < previousEnd || atom.end > chars.length) {
                problems.push({ check: 1, message: 'atom out of order, overlapping or outside the text', start: atom.start, content: atom.content });
            }
            previousEnd = Math.max(previousEnd, atom.end);
            if (chars.slice(atom.start, atom.end).join('') !== atom.content) {
                problems.push({ check: 2, message: 'data-content differs from the raw text', start: atom.start, content: atom.content });
            }
        });

        let atomIndex = 0;
        rendered.units.forEach(unit => {
            while (atomIndex < atoms.length && atoms[atomIndex].end <= unit.start) {
                atomIndex++;
            }
            const atom = atoms[atomIndex];
            const inAtom = atom && atom.start <= unit.start && unit.end <= atom.end;
            const isWhitespace = /^\s+$/.test(chars.slice(unit.start, unit.end).join(''));
            if (!inAtom && !isWhitespace) {
                problems.push({ check: 3, message: 'visible character outside atoms', start: unit.start, display: unit.display });
            }
        });

        const expected = rendered.units.map(unit => unit.display === '\n' ? '' : unit.display).join('');
        let shown = '';
        const walker = document.createTreeWalker(rendered.root, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) {
            if (walker.currentNode.parentElement?.closest('.annotatable, .whitespace')) {
                shown += walker.currentNode.data;
            }
        }
        if (shown !== expected) {
            problems.push({ check: 3, message: 'shown text differs from the rendered units' });
        }

        return { ok: problems.length === 0, problems, hiddenAnnotations: [] };
    }

    getDocumentText(objectId) {
        return this.documents.get(objectId)?.text ?? null;
    }

    // used to add annotations externally
    addAnnotations(objectId, annotations) {
        const doc = this.documents.get(objectId);
        doc.annotations = annotations;
        this._renderAnnotations(objectId);
    }

    // empties the spans of a document and its undo history, so that Undo cannot bring them back
    clearAnnotations(objectId) {
        this.documents.get(objectId).annotations = [];
        this.history.delete(objectId);
        this.currentHistoryIndex.delete(objectId);
        this._renderAnnotations(objectId);
    }

    getAnnotations(objectId) {
        return this.documents.get(objectId)?.annotations || [];
    }

    // Offsets and lengths count code points, as Python's str does.
    _stringLength(text) {
        return Array.from(String(text)).length;
    }

    // Annotations shown on an atom. Plain documents keep the original rule
    // (the atom starts inside the annotation); other renderings highlight
    // every atom whose raw range overlaps the annotation.
    _annotationsForSpan(doc, $span, annotations = doc.annotations) {
        const position = parseInt($span.attr('data-index'));
        if (doc.exactPlain) {
            return annotations.filter(a =>
                position >= a.start && position < a.start + this._stringLength(a.text));
        }
        const end = position + Math.max(this._stringLength($span.attr('data-content') ?? ''), 1);
        return annotations.filter(a =>
            a.start < end && a.start + this._stringLength(a.text) > position);
    }

    _appendUnitDisplays(element, units) {
        units.forEach(unit => {
            if (unit.display === '\n') {
                element.append(document.createElement('br'));
            } else {
                element.append(document.createTextNode(unit.display));
            }
        });
    }

    _groupUnitsByContainer(units) {
        const groups = [];
        units.forEach(unit => {
            const last = groups[groups.length - 1];
            if (last && last.container === unit.container) {
                last.units.push(unit);
            } else {
                groups.push({ container: unit.container, units: [unit] });
            }
        });
        return groups;
    }

    // The words-mode tokens of a raw text as [{ part, whitespace }]: the raw
    // whitespace-delimited tokens, with splitCitations also split at each
    // citation marker (CitationPass.splitToken), so a single citation can be
    // annotated. They depend only on the raw text, so every view of a
    // document gets the same atoms.
    _wordTokens(text, splitCitations = false) {
        const parts = text.split(/(\s+)/);
        const tokens = [];
        for (let i = 0; i < parts.length; i += 2) {
            const part = parts[i];
            const whitespace = i < parts.length - 1 ? parts[i + 1] : '';
            const pieces = splitCitations && typeof CitationPass !== 'undefined' ? CitationPass.splitToken(part) : [part];
            pieces.forEach((piece, index) => {
                tokens.push({ part: piece, whitespace: index === pieces.length - 1 ? whitespace : '' });
            });
        }
        return tokens;
    }

    // Builds the atoms (`.annotatable` spans) for the configured granularity
    // inside the containers of the renderer output.
    _createSpans(text, rendered, splitCitations = false) {
        if (this.granularity !== 'words') {
            rendered.units.forEach(unit => {
                const span = document.createElement('span');
                span.className = 'annotatable';
                span.dataset.index = String(unit.start);
                span.dataset.content = rendered.chars.slice(unit.start, unit.end).join('');
                this._appendUnitDisplays(span, [unit]);
                unit.container.append(span);
            });
            return;
        }

        const unitAt = new Array(rendered.chars.length).fill(null);
        rendered.units.forEach(unit => {
            unitAt[unit.start] = unit;
        });
        const unitsIn = (start, end) => unitAt.slice(start, end).filter(unit => unit !== null);

        // Atoms are the raw tokens (see _wordTokens). The visible characters
        // of a token may land in several containers; each container gets its
        // own fragment sharing the token's data-index and data-content.
        const tokens = this._wordTokens(text, splitCitations);
        let currentIndex = 0;
        let lastContainer = rendered.root;

        tokens.forEach(({ part, whitespace }, tokenIndex) => {
            const partEnd = currentIndex + this._stringLength(part);
            const wordEnd = partEnd + this._stringLength(whitespace);
            const wordGroups = this._groupUnitsByContainer(unitsIn(currentIndex, partEnd));
            const whitespaceGroups = this._groupUnitsByContainer(unitsIn(partEnd, wordEnd));

            if (wordGroups.length === 0 && part === '' && (whitespaceGroups.length > 0 || tokenIndex > 0 || tokens.length === 1)) {
                // keep the empty token atom (e.g. before leading whitespace)
                wordGroups.push({ container: whitespaceGroups[0]?.container ?? lastContainer, units: [] });
            }

            let lastSpan = null;
            wordGroups.forEach(group => {
                const span = document.createElement('span');
                span.className = 'annotatable';
                span.dataset.index = String(currentIndex);
                span.dataset.content = String(part);
                span.dataset.whitespace = whitespace;
                if (whitespace === '' && tokenIndex < tokens.length - 1) {
                    // the next token follows directly (split at a citation)
                    span.dataset.joined = '';
                }
                span.append(document.createTextNode(group.units.map(unit => unit.display).join('')));
                group.container.append(span);
                lastSpan = span;
                lastContainer = group.container;
            });

            if (lastSpan) {
                const whitespaceSpan = document.createElement('span');
                whitespaceSpan.className = 'whitespace';
                lastSpan.append(whitespaceSpan);
                if (whitespaceGroups[0]?.container === lastContainer) {
                    this._appendUnitDisplays(whitespaceSpan, whitespaceGroups.shift().units);
                }
            }
            // visible whitespace outside the token's last container
            whitespaceGroups.forEach(group => {
                const whitespaceSpan = document.createElement('span');
                whitespaceSpan.className = 'whitespace';
                this._appendUnitDisplays(whitespaceSpan, group.units);
                group.container.append(whitespaceSpan);
                lastContainer = group.container;
            });

            currentIndex = wordEnd;
        });
    }

    _attachEventHandlers(objectId) {
        const doc = this.documents.get(objectId);
        const $elementPar = doc.element;

        // Change element to parent's div
        const $element = $elementPar.parent();

        $element.on('selectstart', (e) => {
            // Only prevent selection when not in select mode
            if (this.currentType !== -2) {
                e.preventDefault();
            }
        });

        $element.on('contextmenu', (e) => {
            e.preventDefault();
        });

        $element.on('mousedown', (e) => {
            // Ctrl/Cmd+click on a citation shows its source instead
            const $citation = $(e.target).closest('.citation');
            if ((e.ctrlKey || e.metaKey) && $citation.length > 0) {
                e.preventDefault();
                this.emit('citationClicked', { objectId, label: String($citation.attr('data-label')) });
                return;
            }
            // Ctrl/Cmd+click on a link opens it (see the click handler)
            if ((e.ctrlKey || e.metaKey) && $(e.target).closest('a[href]').length > 0) {
                return;
            }
            // Skip annotation logic in select mode and read-only documents
            if (this.currentType === -2 || this.documents.get(objectId).readOnly) {
                return;
            }
            // a marker stands in for annotations with no visible atom:
            // right-click or the eraser removes them
            const $marker = $(e.target).closest('.annotation-marker');
            if ($marker.length > 0) {
                if (e.button === 2 || this.currentType === -1) {
                    this._removeAnnotations(objectId, $marker.data('annotations') || []);
                }
                return;
            }

            if (e.button === 2) { // Right click
                const span = this._findClosestSpan(objectId, e.clientX, e.clientY);
                if (span) {
                    this._removeAnnotation(objectId, span);
                }
                return;
            }
            this.isSelecting = true;
            this.startSpan = this._findClosestSpan(objectId, e.clientX, e.clientY);
            this.lastHoveredSpan = this.startSpan;
            this.selectionObjectId = objectId;
            // releasing the button outside the box (the drag went past its edge) still finishes the selection
            $(document).off('mouseup.spanSelection').one('mouseup.spanSelection', () => {
                if (this.isSelecting) {
                    this._finishSelection(objectId, this.lastHoveredSpan);
                }
            });
        });

        $element.on('click', (e) => {
            // links in an annotatable output open only with Ctrl/Cmd+click,
            // so annotating a link does not navigate away
            if (!(e.ctrlKey || e.metaKey) && $(e.target).closest('a[href]').length > 0) {
                e.preventDefault();
            }
        });

        $element.on('mousemove', (e) => {
            if (!this.isSelecting && $(e.target).closest('.annotation-marker').length > 0) {
                // over a marker the eraser targets the marker, not the closest atom
                this._clearEraserPreview(objectId);
                return;
            }
            if (e.buttons === 2) { // Right button pressed
                if (this.documents.get(objectId).readOnly) {
                    return;
                }
                const closestSpan = this._findClosestSpan(objectId, e.clientX, e.clientY);
                if (closestSpan) {
                    this._previewEraserEffect(objectId, closestSpan);
                    this.rightClickPreviewActive = true;
                }
                return;
            }
            if (this.isSelecting && this.selectionObjectId === objectId) {
                const closestSpan = this.throttledFindClosestSpan(objectId, e.clientX, e.clientY);
                if (closestSpan) {
                    this.lastHoveredSpan = closestSpan;
                    this._updateHighlight(objectId, this.startSpan, closestSpan);
                }
            } else if (this.currentType === -1 && !this.documents.get(objectId).readOnly) {
                const closestSpan = this._findClosestSpan(objectId, e.clientX, e.clientY);
                if (closestSpan) {
                    this._previewEraserEffect(objectId, closestSpan);
                }
            }
        });


        $element.on('mouseup', (e) => {
            // a selection started in another document ends with the document-level handler
            if (!this.isSelecting || this.selectionObjectId !== objectId) return;
            this._finishSelection(objectId, this._findClosestSpan(objectId, e.clientX, e.clientY));
        });

        // Handle mouse leaving the element. A selection in progress goes on: it ends at the next mouseup anywhere.
        $element.on('mouseleave', () => {
            if (this.eraserPreviewActive) {
                this._clearEraserPreview(objectId);
            }
            if (this.rightClickPreviewActive) {
                this._clearEraserPreview(objectId);
                this.rightClickPreviewActive = false;
            }
        });
    }

    // The button was released: the selection from `startSpan` to `endSpan` becomes an annotation (or erases one).
    _finishSelection(objectId, endSpan) {
        this.isSelecting = false;
        $(document).off('mouseup.spanSelection');

        if (this.startSpan && endSpan) {
            if (this.currentType === -1) {
                this._removeAnnotation(objectId, endSpan);
                return;
            }
            // a click (down and up on one atom) on a span edits its reason
            const sameAtom = this.startSpan.attr('data-index') === endSpan.attr('data-index');
            const edited = this.annotateReason && sameAtom ? this._spanToEdit(objectId, endSpan) : null;
            if (edited) {
                this._renderAnnotations(objectId);
                this._openReasonDialog(objectId, edited, true);
            } else {
                this._createAnnotation(objectId, this.startSpan, endSpan);
            }
        } else {
            this._renderAnnotations(objectId);
        }
    }

    _previewEraserEffect(objectId, $span) {
        const doc = this.documents.get(objectId);
        this.eraserPreviewActive = true;

        // Clear previous preview
        this._clearEraserPreview(objectId);

        // Find annotations that would be removed
        const affectedAnnotations = this._annotationsForSpan(doc, $span);

        // Highlight spans for each affected annotation
        if (affectedAnnotations.length > 0) {
            $('.annotatable', doc.element).each((_, span) => {
                const $other = $(span);
                if (this._annotationsForSpan(doc, $other, affectedAnnotations).length > 0) {
                    // make the tokens more transparent by applying a filter
                    $other.css('filter', 'opacity(0.5)');
                }
            });
        }
    }

    _clearEraserPreview(objectId) {
        if (!this.eraserPreviewActive) return;

        const doc = this.documents.get(objectId);
        // remove the filter from all spans
        $('.annotatable', doc.element).css('filter', '');
        this.eraserPreviewActive = false;
    }

    _throttle(func, limit) {
        let lastResult;
        let lastRun;

        return function (...args) {
            if (!lastRun || Date.now() - lastRun >= limit) {
                lastResult = func.apply(this, args);
                lastRun = Date.now();
            }
            return lastResult;
        }
    }

    _hasExistingAnnotations(doc, startIdx, endIdx) {
        return doc.annotations.some(ann => {
            // Check if any part of the new annotation overlaps with existing ones
            const annotationEnd = ann.start + this._stringLength(ann.text) - 1;
            return (startIdx <= annotationEnd && endIdx >= ann.start);
        });
    }

    _findClosestSpan(objectId, x, y) {
        const doc = this.documents.get(objectId);
        let closestSpan = null;
        let minDistance = Infinity;

        // if we already are over a span, return that
        const currentSpan = $(document.elementFromPoint(x, y)).closest('.annotatable');
        if (currentSpan.length > 0) {
            return currentSpan;
        }


        $('.annotatable', doc.element).each((_, span) => {
            const $span = $(span);
            const rect = span.getBoundingClientRect();
            // hidden and zero-size atoms cannot be targeted
            if (rect.width === 0 || span.getClientRects().length === 0) {
                return;
            }
            const left = rect.left;
            const top = rect.top;
            const right = left + $span.width();
            const bottom = top + $span.height();

            const dx = Math.abs((left + right) / 2 - x);
            const dy = Math.abs((top + bottom) / 2 - y);
            const distance = Math.sqrt(dx * dx + dy * dy);

            if (distance < minDistance) {
                minDistance = distance;
                closestSpan = $span;
            }
        });

        return closestSpan;
    }

    _updateHighlight(objectId, $start, $end) {
        const doc = this.documents.get(objectId);
        $('.annotatable', doc.element).css('background', '');

        const startIdx = parseInt($start.data('index'));
        const endIdx = parseInt($end.data('index'));
        const [min, max] = [Math.min(startIdx, endIdx), Math.max(startIdx, endIdx)];

        $('.annotatable', doc.element).each((_, span) => {
            const $span = $(span);
            const idx = parseInt($span.data('index'));
            if (idx >= min && idx <= max) {
                const color = this.annotationTypes[this.currentType]?.color;
                $span.css({
                    'background': `linear-gradient(0deg, ${color} 2px, transparent 2px)`,
                    'background-position': '0 100%',
                    'padding-bottom': '3px'
                });
            }
        });
    }

    // The undo step is saved only when the span is added: a refused or cancelled span leaves none.
    _createAnnotation(objectId, $start, $end) {
        const doc = this.documents.get(objectId);
        const startIdx = parseInt($start.data('index'));
        const endIdx = parseInt($end.data('index')); // Remove the content length adjustment
        const [min, max] = [Math.min(startIdx, endIdx), Math.max(startIdx, endIdx)];

        // Get the actual end position by adding length of the last token
        // (read as the attribute string: jQuery's .data() turns "[1]" into an array)
        const $last = startIdx > endIdx ? $start : $end;
        const maxWithLength = max + this._stringLength($last.attr('data-content') ?? '') - 1;


        // Check for exactly matching annotations
        const isExisting = doc.annotations.some(ann =>
            ann.start === min &&
            ann.start + this._stringLength(ann.text) === maxWithLength + 1 &&
            ann.type === this.currentType
        );

        // Check for overlap if not allowed
        if ((!this.overlapAllowed && this._hasExistingAnnotations(doc, min, maxWithLength)) || isExisting) {
            this._renderAnnotations(objectId);
            return;
        }

        const text = Array.from(doc.text).slice(min, maxWithLength + 1).join('');
        const id = Math.random().toString(36).substring(2, 10);

        const annotation = {
            type: this.currentType,
            text: text,
            start: min,
            id: id
        };

        if (this.annotateReason) {
            this._openReasonDialog(objectId, annotation, false);
        } else {
            // Add annotation directly without reason
            this._addToHistory(objectId);
            doc.annotations.push(annotation);
            this._renderAnnotations(objectId);
            this.emit('annotationAdded', { objectId, annotation });
        }
    }

    // The span as rendered: the visible units inside it, so Markdown markers
    // do not show and citations are superscript numbers. Null for plain text
    // or when the units are not known (the dialog then shows the raw text).
    _shownPieces(doc, annotation) {
        if (!doc?.units || doc.exactPlain) {
            return null;
        }
        const start = annotation.start;
        const end = start + this._stringLength(annotation.text ?? '');
        const pieces = [];
        doc.units.forEach(unit => {
            if (unit.start < start || unit.end > end) {
                return;
            }
            const sup = Boolean(unit.container?.closest?.('.citation-group'));
            const text = /^\s+$/.test(unit.display) ? ' ' : unit.display;
            const last = pieces[pieces.length - 1];
            if (last && last.sup === sup) {
                last.text += sup ? `,${text}` : text;
            } else {
                pieces.push({ text, sup });
            }
        });
        pieces.forEach(piece => {
            if (!piece.sup) {
                piece.text = piece.text.replace(/ {2,}/g, ' ');
            }
        });
        if (pieces.length && !pieces[0].sup) {
            pieces[0].text = pieces[0].text.trimStart();
        }
        if (pieces.length && !pieces[pieces.length - 1].sup) {
            pieces[pieces.length - 1].text = pieces[pieces.length - 1].text.trimEnd();
        }
        const shown = pieces.filter(piece => piece.text !== '');
        return shown.length ? shown : null;
    }

    // The reason dialog (span-reasons.js) for a new span or an existing one.
    _openReasonDialog(objectId, annotation, isEdit) {
        const doc = this.documents.get(objectId);
        spanReasons.open({
            annotation,
            category: this.annotationTypes[annotation.type],
            text: annotation.text,
            shown: this._shownPieces(doc, annotation),
            isEdit,
            onSave: (result) => {
                // Undo removes the new span or restores the old reason
                this._addToHistory(objectId);
                delete annotation.reason;
                delete annotation.reason_presets;
                Object.assign(annotation, result);
                if (!isEdit) {
                    doc.annotations.push(annotation);
                }
                this._renderAnnotations(objectId);
                if (!isEdit) {
                    this.emit('annotationAdded', { objectId, annotation });
                }
            },
            // removes the drag highlight; a new span is not added
            onCancel: () => this._renderAnnotations(objectId),
        });
    }

    // The span a single click on `$span` edits: the last of the spans of the
    // current category under it; with overlap not allowed (no new span can
    // start there), the last span under it. Null when there is none.
    _spanToEdit(objectId, $span) {
        const doc = this.documents.get(objectId);
        const under = this._annotationsForSpan(doc, $span);
        const ofType = under.filter(a => a.type === this.currentType);
        if (ofType.length > 0) {
            return ofType[ofType.length - 1];
        }
        if (!this.overlapAllowed && under.length > 0) {
            return under[under.length - 1];
        }
        return null;
    }

    _removeAnnotation(objectId, $span) {
        const doc = this.documents.get(objectId);
        this._removeAnnotations(objectId, this._annotationsForSpan(doc, $span));
    }

    _removeAnnotations(objectId, removedAnnotations) {
        this._addToHistory(objectId);

        const doc = this.documents.get(objectId);
        doc.annotations = doc.annotations.filter(a => !removedAnnotations.includes(a));

        this._renderAnnotations(objectId);
        this.emit('annotationRemoved', { objectId, removedAnnotations });
    }

    // Annotations that no atom of the current view shows (e.g. only a link
    // URL, or a span that starts inside a word of a plain view) get a small
    // marker at their raw position.
    _renderHiddenAnnotationMarkers(doc, shownAnnotations) {
        const hidden = doc.annotations.filter(ann => !shownAnnotations.has(ann) && this.annotationTypes[ann.type]);
        if (doc.check) {
            doc.check.hiddenAnnotations = hidden;
        }
        const atoms = $('.annotatable', doc.element).toArray();
        const editable = doc.dynamic && !doc.readOnly;
        hidden.forEach(ann => {
            const annotationType = this.annotationTypes[ann.type];
            const marker = $('<span>', { class: 'annotation-marker' })
                .text('\u25C6')
                .css('color', annotationType.color)
                .toggleClass('annotation-marker-editable', editable)
                .attr({
                    'data-start': ann.start,
                    'data-bs-toggle': 'tooltip',
                    'data-bs-placement': 'top',
                    title: `${spanReasons.describe(ann, annotationType)}: ${ann.text} (hidden in this view${editable ? '; right-click to remove' : ''})`,
                })
                .data('annotations', [ann]);
            // place it before the next visible atom, or after the last one
            const next = atoms.find(atom => parseInt(atom.dataset.index) >= ann.start);
            if (next) {
                $(next).before(marker);
            } else if (atoms.length > 0) {
                $(atoms[atoms.length - 1]).after(marker);
            } else {
                doc.element.append(marker);
            }
        });
    }

    _renderAnnotations(objectId) {
        const doc = this.documents.get(objectId);
        const shownAnnotations = new Set();
        $('.annotation-marker', doc.element).remove();
        $('.annotatable', doc.element).each((_, span) => {
            const $span = $(span);
            const position = parseInt($span.attr('data-index'));

            const spanAnnotations = this._annotationsForSpan(doc, $span);
            spanAnnotations.forEach(ann => shownAnnotations.add(ann));

            // Reset styling and the tooltip of a removed span
            $span.attr('style', '');
            $span.removeAttr('title data-bs-toggle data-bs-placement data-bs-original-title');
            $('.whitespace', $span).removeClass('whitespace-hidden');

            if (spanAnnotations.length > 0) {
                const content = String($span.attr('data-content') ?? '');
                const isLastInAnyAnnotation = spanAnnotations.some(ann =>
                    position + this._stringLength(content) >= ann.start + this._stringLength(ann.text));
                const hasMultipleAnnotations = spanAnnotations.length > 1;

                if (isLastInAnyAnnotation && !hasMultipleAnnotations) {
                    // add right padding to the last span in the annotation
                    // (in rendered views only to the token's last fragment,
                    // which holds the whitespace)
                    if (this.granularity === 'words' && $span.children('.whitespace').length > 0) {
                        const char = $span.attr('data-whitespace');
                        // no gap inside a token split at a citation marker
                        if (!char.includes('\n') && $span.attr('data-joined') === undefined) {
                            $('.whitespace', $span).addClass('whitespace-hidden');
                            $span.css('margin-right', '9px');
                        }
                    }
                }

                const gradients = spanAnnotations.map((ann, i) => {
                    const offset = i * 3;
                    const color = this.annotationTypes[ann.type].color;
                    return `linear-gradient(0deg, ${color} ${4 + offset}px, transparent ${4 + offset}px)`;
                });

                $span.css({
                    'background': gradients.join(', '),
                    'background-position': '0 100%',
                    'line-height': '8px',
                    'padding-bottom': `${3 + (spanAnnotations.length - 1) * 3}px`,
                    'color': this.annotationTypes[spanAnnotations[spanAnnotations.length - 1].type].color,
                    'font-weight': 'bold'
                });

                const tooltipText = spanAnnotations
                    .map(ann => spanReasons.describe(ann, this.annotationTypes[ann.type]))
                    .join(', ');

                $span.attr('data-bs-toggle', 'tooltip');
                $span.attr('data-bs-placement', 'top');
                $span.attr('title', tooltipText);

            }
        });
        this._renderHiddenAnnotationMarkers(doc, shownAnnotations);
    }
}

const spanAnnotator = new SpanAnnotator();