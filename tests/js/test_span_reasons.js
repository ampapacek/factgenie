#!/usr/bin/env node
// Tests for span-reasons.js: the preset helpers, the hover text, the reason
// dialog (with a stand-in for Bootstrap's modal) and its use by the annotator.
// Usage: node tests/js/test_span_reasons.js (after `npm ci` in tests/js)
const fs = require('fs');
const path = require('path');
const { createWindow, runner, assertEqual } = require('./lib/env');

const window = createWindow(undefined, ['SpanAnnotator', 'spanReasons']);
const { test, finish } = runner();
const $ = window.$;
const R = window.spanReasons;

// A stand-in for bootstrap.Modal that fires the modal events. With
// `deferHidden`, "hidden.bs.modal" waits for finishHiding(), as during
// Bootstrap's hide animation.
const modalStub = { deferHidden: false, pending: null, shows: 0 };
function fire(element, name) {
    element.dispatchEvent(new window.Event(name));
}
class FakeModal {
    constructor(element) {
        this.element = element;
        this.shown = false;
    }
    show() {
        if (this.shown) return;
        this.shown = true;
        modalStub.shows += 1;
        fire(this.element, 'show.bs.modal');
        fire(this.element, 'shown.bs.modal');
    }
    hide() {
        if (!this.shown) return;
        this.shown = false;
        fire(this.element, 'hide.bs.modal');
        if (modalStub.deferHidden) {
            modalStub.pending = () => fire(this.element, 'hidden.bs.modal');
        } else {
            fire(this.element, 'hidden.bs.modal');
        }
    }
}
const instances = new Map();
window.bootstrap = {
    Modal: {
        getOrCreateInstance(element) {
            if (!instances.has(element)) instances.set(element, new FakeModal(element));
            return instances.get(element);
        },
    },
};
const modal = () => $('#annotation-reason-modal');
const isShown = () => instances.get(modal()[0])?.shown === true;
const finishHiding = () => {
    const pending = modalStub.pending;
    modalStub.pending = null;
    pending?.();
};
// what the user does in the dialog
const presetButtons = () => modal().find('.annotation-reason-preset').map((_, b) => [[b.textContent, b.classList.contains('active')]]).get();
const clickPreset = label => modal().find('.annotation-reason-preset').filter((_, b) => b.textContent === label)[0].click();
const clickAction = action => modal().find(`[data-action="${action}"]`)[0].click();
const typeReason = text => modal().find('.annotation-reason-input').val(text);
// Bootstrap hides the modal itself for the X, Escape and a click beside it
const closeByX = () => window.bootstrap.Modal.getOrCreateInstance(modal()[0]).hide();

const PRESETS = [
    { label: 'Wrong number', code: 'num', group: 'facts' },
    { label: 'Wrong name', group: 'facts' },
    { label: 'Wrong date', code: 'date', group: 'facts' },
    { label: 'Too long', code: 'long', group: 'size' },
    { label: 'Too short', code: 'short', group: 'size' },
    { label: 'Typo' },
    { label: 'Unclear', code: 'unclear' },
];
const CATEGORY = { name: 'Error', color: '#f00', reason_presets: PRESETS };

// Part A: pure helpers

test('codeOf follows the shared table of the Python test', () => {
    const table = JSON.parse(fs.readFileSync(path.join(__dirname, 'preset_codes.json'), 'utf8'));
    table.forEach(row => assertEqual(R.codeOf(row.preset), row.code, JSON.stringify(row.preset)));
});

test('presetsOf', () => {
    assertEqual(R.presetsOf(CATEGORY), PRESETS);
    assertEqual(R.presetsOf({ name: 'x' }), []);
    assertEqual(R.presetsOf(undefined), []);
});

test('toggle adds and removes', () => {
    assertEqual(R.toggle([], 'Typo', PRESETS), ['Typo']);
    assertEqual(R.toggle(undefined, 'Typo', PRESETS), ['Typo']);
    assertEqual(R.toggle(['Typo'], 'Typo', PRESETS), []);
});

test('toggle keeps presets without a group together, in config order', () => {
    assertEqual(R.toggle(['unclear'], 'Typo', PRESETS), ['Typo', 'unclear']);
    assertEqual(R.toggle(['Typo', 'unclear'], 'num', PRESETS), ['num', 'Typo', 'unclear']);
});

test('toggle: a group of two excludes the other', () => {
    assertEqual(R.toggle(['long'], 'short', PRESETS), ['short']);
    assertEqual(R.toggle(['long', 'Typo'], 'short', PRESETS), ['short', 'Typo']);
});

test('toggle: a group of three keeps one', () => {
    assertEqual(R.toggle(['num'], 'Wrong name', PRESETS), ['Wrong name']);
    assertEqual(R.toggle(['Wrong name', 'long'], 'date', PRESETS), ['date', 'long']);
});

test('toggle keeps unknown codes after the known ones, in their old order', () => {
    assertEqual(R.toggle(['zz', 'aa'], 'Typo', PRESETS), ['Typo', 'zz', 'aa']);
    assertEqual(R.toggle(['zz', 'Typo', 'aa'], 'zz', PRESETS), ['Typo', 'aa']);
    // an unknown code can be added again and has no group
    assertEqual(R.toggle(['num'], 'zz', PRESETS), ['num', 'zz']);
});

test('labelOf gives the label, or the code when unknown', () => {
    assertEqual(R.labelOf('num', PRESETS), 'Wrong number');
    assertEqual(R.labelOf('Typo', PRESETS), 'Typo');
    assertEqual(R.labelOf('gone', PRESETS), 'gone');
    assertEqual(R.labelOf('gone', []), 'gone');
});

test('describe has four forms', () => {
    assertEqual(R.describe({}, CATEGORY), 'Error');
    assertEqual(R.describe({ reason_presets: ['num', 'Typo'] }, CATEGORY), 'Error (Wrong number, Typo)');
    assertEqual(R.describe({ reason: 'see the table' }, CATEGORY), 'Error (see the table)');
    assertEqual(R.describe({ reason_presets: ['num', 'gone'], reason: 'see the table' }, CATEGORY), 'Error (Wrong number, gone; see the table)');
    assertEqual(R.describe({ reason_presets: [] }, CATEGORY), 'Error');
});

test('describe reads note when reason is absent', () => {
    assertEqual(R.describe({ note: 'from the model' }, CATEGORY), 'Error (from the model)');
    assertEqual(R.describe({ reason: 'mine', note: 'from the model' }, CATEGORY), 'Error (mine)');
    assertEqual(R.describe({ reason_presets: ['long'], note: 'n' }, CATEGORY), 'Error (Too long; n)');
});

// Part B: the dialog

function openDialog(annotation, isEdit = false, category = CATEGORY) {
    const calls = [];
    R.open({
        annotation,
        category,
        text: annotation.text,
        isEdit,
        onSave: result => calls.push(['save', result]),
        onCancel: () => calls.push(['cancel']),
    });
    return calls;
}

test('the dialog shows the rendered pieces of a span, escaped, with citations as superscript', () => {
    R.open({
        annotation: { text: '**a** <i>[^Z6]' },
        category: CATEGORY,
        text: '**a** <i>[^Z6]',
        shown: [{ text: 'a <i>', sup: false }, { text: '6', sup: true }],
        onSave: () => {},
        onCancel: () => {},
    });
    assertEqual(modal().find('.annotation-reason-prompt strong').text(), 'a <i>6');
    assertEqual(modal().find('.annotation-reason-prompt sup').text(), '6');
    assertEqual(modal().find('.annotation-reason-prompt i').length, 0);
    clickAction('cancel');
});

test('a new span: presets, text and Save', () => {
    const calls = openDialog({ text: 'x <b>y</b>' });
    assertEqual(isShown(), true);
    assertEqual(modal().find('.modal-title').text(), 'Annotation reason');
    // the span text is escaped
    assertEqual(modal().find('.annotation-reason-prompt strong').text(), 'x <b>y</b>');
    assertEqual(modal().find('.annotation-reason-prompt b').length, 0);
    assertEqual(modal().find('[data-action="no-reason"]').css('display') !== 'none', true);
    clickPreset('Wrong name');
    clickPreset('Wrong number');
    clickPreset('Typo');
    assertEqual(presetButtons().filter(([, active]) => active).map(([label]) => label), ['Wrong number', 'Typo']);
    typeReason('  two  spaces\nkept  ');
    clickAction('save');
    assertEqual(calls, [['save', { reason: 'two  spaces\nkept', reason_presets: ['num', 'Typo'] }]]);
    assertEqual(isShown(), false);
});

test('a new span: No reason and an empty Save give no keys', () => {
    let calls = openDialog({ text: 'a' });
    clickPreset('Typo');
    typeReason('ignored');
    clickAction('no-reason');
    assertEqual(calls, [['save', {}]]);
    calls = openDialog({ text: 'a' });
    assertEqual(modal().find('.annotation-reason-input').val(), '');
    assertEqual(presetButtons().some(([, active]) => active), false);
    typeReason('   ');
    clickAction('save');
    assertEqual(calls, [['save', {}]]);
});

test('Cancel, the X and Escape cancel once', () => {
    let calls = openDialog({ text: 'a' });
    clickAction('cancel');
    assertEqual(calls, [['cancel']]);
    calls = openDialog({ text: 'a' });
    closeByX();
    assertEqual(calls, [['cancel']]);
    assertEqual(isShown(), false);
});

test('the modal element is reused', () => {
    openDialog({ text: 'a' });
    clickAction('cancel');
    openDialog({ text: 'b' });
    clickAction('cancel');
    assertEqual($('.modal').length, 1);
});

test('an edit: prefilled, no No reason, unknown codes shown and removable', () => {
    const calls = openDialog({ text: 'a', reason: 'old\n text', reason_presets: ['gone', 'long'] }, true);
    assertEqual(modal().find('.modal-title').text(), 'Edit reason');
    assertEqual(modal().find('[data-action="no-reason"]').css('display'), 'none');
    assertEqual(modal().find('.annotation-reason-input').val(), 'old\n text');
    const buttons = presetButtons();
    assertEqual(buttons.length, PRESETS.length + 1);
    assertEqual(buttons[buttons.length - 1], ['gone', true]);
    assertEqual(buttons.filter(([, active]) => active).map(([label]) => label), ['Too long', 'gone']);
    clickPreset('gone');
    assertEqual(presetButtons().length, PRESETS.length);
    clickAction('save');
    assertEqual(calls, [['save', { reason: 'old\n text', reason_presets: ['long'] }]]);
});

test('an edit cleared of text and presets saves no keys', () => {
    const calls = openDialog({ text: 'a', reason: 'old', reason_presets: ['Typo'] }, true);
    typeReason('');
    clickPreset('Typo');
    clickAction('save');
    assertEqual(calls, [['save', {}]]);
});

test('a category without presets shows no buttons', () => {
    const calls = openDialog({ text: 'a' }, false, { name: 'Plain', color: '#000' });
    assertEqual(presetButtons(), []);
    assertEqual(modal().find('.annotation-reason-presets').css('display'), 'none');
    typeReason('why');
    clickAction('save');
    assertEqual(calls, [['save', { reason: 'why' }]]);
});

test('Ctrl+Enter saves', () => {
    const calls = openDialog({ text: 'a' });
    typeReason('quick');
    const input = modal().find('.annotation-reason-input');
    input.trigger($.Event('keydown', { key: 'Enter', ctrlKey: true }));
    assertEqual(calls, [['save', { reason: 'quick' }]]);
});

test('a dialog opened while the last one is hiding is shown after it', () => {
    modalStub.deferHidden = true;
    const first = openDialog({ text: 'a' });
    clickAction('save');
    const second = openDialog({ text: 'b' });
    assertEqual(isShown(), false);
    finishHiding();
    assertEqual(isShown(), true);
    assertEqual(modal().find('.annotation-reason-prompt strong').text(), 'b');
    assertEqual(first, [['save', {}]]);
    assertEqual(second, []);
    clickAction('cancel');
    finishHiding();
    assertEqual(second, [['cancel']]);
    modalStub.deferHidden = false;
});

// Part C: the annotator with reasons

const categories = [CATEGORY, { name: 'Other', color: '#00f' }];

function reasonDoc(text, overlapAllowed = false) {
    const annotator = new window.SpanAnnotator();
    annotator.init('words', overlapAllowed, categories, true);
    const box = $('<div>', { class: 'annotate-box' }).appendTo(window.document.body);
    const paragraph = $('<p>', { class: 'annotatable-paragraph' }).appendTo(box);
    annotator.addDocument('p0', paragraph, true, text);
    return { annotator, paragraph };
}
const atom = (paragraph, index) => paragraph.find(`.annotatable[data-index="${index}"]`).last();
const cleanUp = () => $('.annotate-box').remove();

test('a new span gets its presets and the hover text shows them', () => {
    const { annotator, paragraph } = reasonDoc('one two three');
    const added = [];
    annotator.addEventListener('annotationAdded', data => added.push(data.annotation.text));
    annotator._createAnnotation('p0', atom(paragraph, 4), atom(paragraph, 4));
    clickPreset('Too long');
    typeReason('why');
    clickAction('save');
    const [span] = annotator.getAnnotations('p0');
    assertEqual([span.text, span.reason, span.reason_presets], ['two', 'why', ['long']]);
    assertEqual(added, ['two']);
    assertEqual(atom(paragraph, 4).attr('title'), 'Error (Too long; why)');
    assertEqual(atom(paragraph, 4).attr('data-bs-toggle'), 'tooltip');
    cleanUp();
});

test('a cancelled new span is not added and leaves no highlight', () => {
    const { annotator, paragraph } = reasonDoc('one two three');
    annotator._updateHighlight('p0', atom(paragraph, 4), atom(paragraph, 4));
    annotator._createAnnotation('p0', atom(paragraph, 4), atom(paragraph, 4));
    closeByX();
    assertEqual(annotator.getAnnotations('p0'), []);
    assertEqual(atom(paragraph, 4).attr('style') || '', '');
    cleanUp();
});

test('a cancelled new span leaves no undo step', () => {
    const { annotator, paragraph } = reasonDoc('one two three');
    annotator._createAnnotation('p0', atom(paragraph, 0), atom(paragraph, 0));
    clickAction('save');
    annotator._createAnnotation('p0', atom(paragraph, 4), atom(paragraph, 4));
    clickAction('cancel');
    annotator.undo('p0');
    assertEqual(annotator.getAnnotations('p0'), []);
    cleanUp();
});

test('a span refused as an exact duplicate leaves no undo step', () => {
    const { annotator, paragraph } = reasonDoc('one two three');
    annotator._createAnnotation('p0', atom(paragraph, 0), atom(paragraph, 0));
    clickAction('save');
    annotator._createAnnotation('p0', atom(paragraph, 0), atom(paragraph, 0));
    annotator.undo('p0');
    assertEqual(annotator.getAnnotations('p0'), []);
    cleanUp();
});

test('an edit changes the span and Undo restores it', () => {
    const { annotator, paragraph } = reasonDoc('one two three');
    annotator.addAnnotations('p0', [{ type: 0, start: 4, text: 'two', reason: 'old', reason_presets: ['Typo'] }]);
    const span = annotator._spanToEdit('p0', atom(paragraph, 4));
    annotator._openReasonDialog('p0', span, true);
    typeReason('');
    clickPreset('Typo');
    clickAction('save');
    assertEqual(annotator.getAnnotations('p0'), [{ type: 0, start: 4, text: 'two' }]);
    assertEqual(atom(paragraph, 4).attr('title'), 'Error');
    annotator.undo('p0');
    assertEqual(annotator.getAnnotations('p0'), [{ type: 0, start: 4, text: 'two', reason: 'old', reason_presets: ['Typo'] }]);
    assertEqual(atom(paragraph, 4).attr('title'), 'Error (Typo; old)');
    cleanUp();
});

test('a cancelled edit changes nothing', () => {
    const { annotator, paragraph } = reasonDoc('one two three');
    annotator.addAnnotations('p0', [{ type: 0, start: 4, text: 'two', reason: 'old' }]);
    annotator._openReasonDialog('p0', annotator._spanToEdit('p0', atom(paragraph, 4)), true);
    typeReason('new');
    clickAction('cancel');
    assertEqual(annotator.getAnnotations('p0'), [{ type: 0, start: 4, text: 'two', reason: 'old' }]);
    cleanUp();
});

test('the span a click edits', () => {
    const spans = [
        { type: 0, start: 0, text: 'one two', id: 'a' },
        { type: 1, start: 4, text: 'two', id: 'b' },
        { type: 0, start: 4, text: 'two three', id: 'c' },
    ];
    const overlap = reasonDoc('one two three', true);
    overlap.annotator.addAnnotations('p0', spans);
    overlap.annotator.setCurrentAnnotationType(0);
    // the last span of the current category
    assertEqual(overlap.annotator._spanToEdit('p0', atom(overlap.paragraph, 4)).id, 'c');
    assertEqual(overlap.annotator._spanToEdit('p0', atom(overlap.paragraph, 0)).id, 'a');
    // overlap allowed: a span of another category is not edited (a new span can start there)
    overlap.annotator.addAnnotations('p0', [spans[1]]);
    assertEqual(overlap.annotator._spanToEdit('p0', atom(overlap.paragraph, 4)), null);
    cleanUp();

    const single = reasonDoc('one two three', false);
    single.annotator.addAnnotations('p0', [spans[1]]);
    single.annotator.setCurrentAnnotationType(0);
    // overlap not allowed: the last span under the click, of any category
    assertEqual(single.annotator._spanToEdit('p0', atom(single.paragraph, 4)).id, 'b');
    assertEqual(single.annotator._spanToEdit('p0', atom(single.paragraph, 8)), null);
    cleanUp();
});

test('a removed span leaves no tooltip', () => {
    const { annotator, paragraph } = reasonDoc('one two three');
    annotator.addAnnotations('p0', [{ type: 0, start: 4, text: 'two' }]);
    atom(paragraph, 4).attr('data-bs-original-title', 'Error');
    annotator._removeAnnotation('p0', atom(paragraph, 4));
    const $atom = atom(paragraph, 4);
    ['title', 'data-bs-toggle', 'data-bs-placement', 'data-bs-original-title'].forEach(name =>
        assertEqual($atom.attr(name), undefined, name));
    cleanUp();
});

// Part D: the campaign form keeps the keys of a loaded category that have no form field

test('a category loaded into the form keeps its presets', () => {
    const form = createWindow(['utils.js'], ['addAnnotationSpanCategory', 'getAnnotationSpanCategories']);
    form.Huebee = class {
        constructor(element) {
            this.element = element;
        }
        setColor(color) {
            this.element.style.backgroundColor = color;
        }
    };
    form.$('<div>', { id: 'annotation-span-categories' }).appendTo(form.document.body);
    const loaded = { name: 'Error', color: '#ff0000', description: 'Wrong', reason_presets: PRESETS };
    form.addAnnotationSpanCategory(loaded.name, loaded.description, loaded.color, loaded);
    form.addAnnotationSpanCategory();
    const [kept, added] = form.getAnnotationSpanCategories();
    assertEqual(kept.reason_presets, PRESETS);
    assertEqual([kept.name, kept.description, kept.color], ['Error', 'Wrong', 'rgb(255, 0, 0)']);
    assertEqual(Object.keys(added).sort(), ['color', 'description', 'name']);
});

finish();
