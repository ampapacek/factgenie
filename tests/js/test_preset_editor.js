#!/usr/bin/env node
// Tests for the reason preset editor of the span categories in the campaign forms
// (utils.js): rows filled from a loaded config and collected back, edits, copying
// to all categories, the count and the note when reasons are off.
// Usage: node tests/js/test_preset_editor.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const EXPOSE = ['setPresetsSwitch', 'addAnnotationSpanCategory', 'getAnnotationSpanCategories', 'copyPresetsToAllCategories', 'addPresetRow', 'deletePresetRow', 'deleteSpanCategory', 'togglePresets'];

function formWindow(mode, extraScripts = [], withSwitch = false) {
    return createWindow(['utils.js', ...extraScripts], EXPOSE.concat(extraScripts.length ? ['buildDefaultPrompt'] : []), (w) => {
        w.mode = mode;
        w.default_prompts = { llm_eval: 'Categories:\n{error_list}\nEnd' };
        w.document.body.innerHTML = `
          <input type="checkbox" id="annotateReason" checked>
          <input type="checkbox" id="annotation-field-reason" checked>
          ${withSwitch ? '<input type="checkbox" id="reasonPresetsSwitch">' : ''}
          <div id="annotation-span-categories"></div>`;
        w.Huebee = class {
            constructor(element) {
                this.element = element;
            }
            setColor(color) {
                this.element.style.backgroundColor = color;
            }
        };
    });
}

const { test, finish } = runner();
const copy = (x) => JSON.parse(JSON.stringify(x));
// key order does not matter
const sorted = (x) => JSON.parse(JSON.stringify(x, (k, v) => (v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort()) : v)));

const PRESETS = [
    { label: 'InTop10', group: 'Top10' },
    { label: 'NotInTop10', group: 'Top10' },
    { label: 'Nekorektní citace', code: 'Nekorektní_citace' },
    { label: 'In the source', code: 'InSource', group: 'Source' },
    { label: 'Plain' },
];
const CATEGORIES = [
    { name: 'Wrong', color: 'rgb(255, 0, 0)', description: 'A mistake', reason_presets: PRESETS, note: 'kept' },
    { name: 'Other', color: 'rgb(0, 0, 255)', description: 'No presets' },
];

function load(w, categories) {
    w.$('#annotation-span-categories').empty();
    copy(categories).forEach(c => w.addAnnotationSpanCategory(c.name, c.description, c.color, c));
}
const category = (w, i) => w.$('#annotation-span-categories').children().eq(i);
const rows = (w, i) => category(w, i).find('.preset-row');
const field = (w, i, row, name) => rows(w, i).eq(row).find(`[name=${name}]`);

const cs = formWindow('crowdsourcing');

test('a loaded config comes back unchanged', () => {
    load(cs, CATEGORIES);
    assertEqual(rows(cs, 0).length, 5, 'preset rows');
    assertEqual(field(cs, 0, 2, 'presetCode').val(), 'Nekorektní_citace', 'code shown');
    assertEqual(field(cs, 0, 0, 'presetCode').val(), '', 'no code shown when none is stored');
    assertEqual(sorted(cs.getAnnotationSpanCategories()), sorted(CATEGORIES), 'collected');
    assertEqual('reason_presets' in cs.getAnnotationSpanCategories()[1], false, 'no key without presets');
});

test('the presets are folded and counted', () => {
    load(cs, CATEGORIES);
    assertEqual(category(cs, 0).find('.category-presets').hasClass('d-none'), true, 'folded');
    assertEqual(category(cs, 0).find('.preset-count').text(), '5', 'count');
    assertEqual(category(cs, 1).find('.preset-count').text(), '0', 'count without presets');
    cs.togglePresets(category(cs, 0).find('.preset-toggle')[0]);
    assertEqual(category(cs, 0).find('.category-presets').hasClass('d-none'), false, 'unfolded');
});

test('edits: added, removed, trimmed, empty label skipped, emptied code dropped', () => {
    load(cs, CATEGORIES);
    cs.addPresetRow(category(cs, 1).find('.category-presets button').first()[0]);
    field(cs, 1, 0, 'presetLabel').val('  New one ').trigger('input');
    field(cs, 1, 0, 'presetGroup').val(' G ');
    cs.addPresetRow(category(cs, 1).find('.category-presets button').first()[0]);  // left empty
    assertEqual(category(cs, 1).find('.preset-count').text(), '1', 'count skips the empty row');
    cs.deletePresetRow(rows(cs, 0).eq(4).find('button')[0]);
    field(cs, 0, 2, 'presetCode').val('  ');
    const [wrong, other] = cs.getAnnotationSpanCategories();
    assertEqual(wrong.reason_presets.length, 4, 'one removed');
    assertEqual(wrong.reason_presets[2], { label: 'Nekorektní citace' }, 'emptied code');
    assertEqual(other.reason_presets, [{ label: 'New one', group: 'G' }], 'added');
    assertEqual(category(cs, 0).find('.preset-count').text(), '4', 'count after delete');
});

test('a category deleted with its x takes its presets along', () => {
    load(cs, CATEGORIES);
    cs.deleteSpanCategory(category(cs, 0).find('.row').first().find('.btn-danger')[0]);
    const left = cs.getAnnotationSpanCategories();
    assertEqual(left.map(c => c.name), ['Other'], 'categories');
    assertEqual(cs.$('.preset-row').length, 0, 'preset rows');
});

test('copy to all categories: no question when the others have none', () => {
    load(cs, CATEGORIES.concat([{ name: 'Third', color: 'rgb(0, 0, 0)', description: '' }]));
    let asked = 0;
    cs.confirm = () => { asked += 1; return true; };
    cs.copyPresetsToAllCategories(category(cs, 0).find('.category-presets button').eq(1)[0]);
    assertEqual(asked, 0, 'asked');
    const all = cs.getAnnotationSpanCategories();
    assertEqual(all.map(c => c.reason_presets), [PRESETS, PRESETS, PRESETS], 'presets');
    assertEqual(category(cs, 2).find('.preset-count').text(), '5', 'count of a target');
});

test('copy to all categories asks before replacing other presets, and cancel keeps them', () => {
    const own = [{ label: 'Own' }];
    load(cs, [CATEGORIES[0], { ...CATEGORIES[1], reason_presets: own }]);
    let question = '';
    cs.confirm = (text) => { question = text; return false; };
    cs.copyPresetsToAllCategories(category(cs, 0).find('.category-presets button').eq(1)[0]);
    assertEqual(question, 'Replace the presets of 1 other category?', 'question');
    assertEqual(cs.getAnnotationSpanCategories()[1].reason_presets, own, 'kept on cancel');
    cs.confirm = () => true;
    cs.copyPresetsToAllCategories(category(cs, 0).find('.category-presets button').eq(1)[0]);
    assertEqual(cs.getAnnotationSpanCategories()[1].reason_presets, PRESETS, 'replaced');
});

test('crowdsourcing: the note shows when reasons are off and a category has presets', () => {
    load(cs, CATEGORIES);
    const hint = (i) => category(cs, i).find('.preset-hint');
    assertEqual(hint(0).hasClass('d-none'), true, 'hidden with reasons on');
    cs.$('#annotateReason').prop('checked', false).trigger('change');
    assertEqual(hint(0).hasClass('d-none'), false, 'shown with reasons off');
    assertEqual(hint(0).text(), 'Not used: Collect annotation reasons is off.', 'text');
    assertEqual(hint(1).hasClass('d-none'), true, 'hidden without presets');
    cs.$('#annotateReason').prop('checked', true).trigger('change');
    assertEqual(hint(0).hasClass('d-none'), true, 'hidden again');
});

test('crowdsourcing: the help speaks of the annotator, not of judges', () => {
    load(cs, CATEGORIES);
    const help = category(cs, 0).find('.preset-help').text();
    assertEqual([help.includes('annotator'), help.includes('judge')], [true, false], 'help');
});

const sw = formWindow('crowdsourcing', [], true);
const swBox = () => sw.$('#reasonPresetsSwitch');
const lineHidden = (i) => category(sw, i).find('.preset-line').hasClass('d-none');

test('switch: off by default hides the presets of new categories', () => {
    load(sw, [CATEGORIES[1]]);
    assertEqual([swBox().is(':checked'), lineHidden(0)], [false, true], 'off and hidden');
    swBox().prop('checked', true).trigger('change');
    assertEqual(lineHidden(0), false, 'shown when switched on');
    sw.addAnnotationSpanCategory('New', '', null, {});
    assertEqual(lineHidden(1), false, 'a new category follows the switch');
});

test('switch: a loaded category with presets switches it on', () => {
    sw.setPresetsSwitch(false);
    load(sw, CATEGORIES);
    assertEqual([swBox().is(':checked'), lineHidden(0), lineHidden(1)], [true, false, false], 'on');
});

test('switch: off asks, cancel keeps the presets, OK removes them', () => {
    load(sw, CATEGORIES);
    let question = '';
    sw.confirm = (text) => { question = text; return false; };
    swBox().prop('checked', false).trigger('change');
    assertEqual(question, 'Remove the reason presets of 1 category?', 'question');
    assertEqual([swBox().is(':checked'), sw.getAnnotationSpanCategories()[0].reason_presets], [true, PRESETS], 'kept');
    sw.confirm = () => true;
    swBox().prop('checked', false).trigger('change');
    assertEqual(sw.getAnnotationSpanCategories().map(c => 'reason_presets' in c), [false, false], 'removed');
    assertEqual([lineHidden(0), category(sw, 0).find('.category-presets').hasClass('d-none')], [true, true], 'hidden');
});

test('switch: off without presets does not ask', () => {
    load(sw, [CATEGORIES[1]]);
    swBox().prop('checked', true).trigger('change');
    let asked = false;
    sw.confirm = () => { asked = true; return true; };
    swBox().prop('checked', false).trigger('change');
    assertEqual([asked, lineHidden(0)], [false, true], 'no question, hidden');
});

const llm = formWindow('llm_eval', ['campaigns.js']);

test('llm_eval: the note follows the reason field, and the prompt lists presets added in the form', () => {
    load(llm, [CATEGORIES[1]]);
    llm.addPresetRow(category(llm, 0).find('.category-presets button').first()[0]);
    field(llm, 0, 0, 'presetLabel').val('Fresh').trigger('input');
    field(llm, 0, 0, 'presetGroup').val('g');
    assertEqual(llm.buildDefaultPrompt().includes('   - Fresh [group g]'), true, 'prompt');
    llm.$('#annotation-field-reason').prop('checked', false).trigger('change');
    const hint = category(llm, 0).find('.preset-hint');
    assertEqual([hint.hasClass('d-none'), hint.text()], [false, 'Not used: the reason field is off.'], 'note');
    const help = category(llm, 0).find('.preset-help').text();
    assertEqual([help.includes('judge'), help.includes('annotator')], [true, false], 'help');
});

finish();
