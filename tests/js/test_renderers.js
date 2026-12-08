#!/usr/bin/env node
// Tests for the span annotator and the output renderers.
// Usage: node tests/js/test_renderers.js (after `npm ci` in tests/js)
const { createWindow, readStatic, runner, assertEqual } = require('./lib/env');

const window = createWindow(undefined, ['SpanAnnotator', 'SpanRenderers', 'OutputView', 'CitationPass', 'CitationSources']);
const { test, finish } = runner();
const $ = window.$;
const categories = [{ name: 'Error', color: '#f00' }];

// A document as the annotation page builds it.
function annotationPageDoc(text, granularity, ...rest) {
    const annotator = new window.SpanAnnotator();
    annotator.init(granularity, true, categories, false);
    const box = $('<div>', { class: 'annotate-box' }).appendTo(window.document.body);
    const paragraph = $('<p>', { class: 'annotatable-paragraph' }).appendTo(box);
    annotator.addDocument('p0', paragraph, true, text, ...rest);
    return { annotator, box, paragraph };
}

const atom = (paragraph, index) => paragraph.find(`.annotatable[data-index="${index}"]`).last();
const atomIndexes = paragraph => [...new Set(paragraph.find('.annotatable').map((_, el) => Number(el.dataset.index)).get())];
const saved = annotator => annotator.getAnnotations('p0').map(a => [a.start, a.text]);
const highlighted = paragraph => [...new Set(paragraph.find('.annotatable').filter((_, el) => el.style.background).map((_, el) => Number(el.dataset.index)).get())];

// Part A: the stored text, counted in code points.

test('offsets after an emoji count code points', () => {
    const text = 'a 😀 bc d';
    const words = annotationPageDoc(text, 'words');
    assertEqual(atomIndexes(words.paragraph), [0, 2, 4, 7]);
    words.annotator._createAnnotation('p0', atom(words.paragraph, 4), atom(words.paragraph, 4));
    assertEqual(saved(words.annotator), [[4, 'bc']]);
    const chars = annotationPageDoc(text, 'chars');
    assertEqual(atomIndexes(chars.paragraph), [0, 1, 2, 3, 4, 5, 6, 7]);
    chars.annotator._createAnnotation('p0', atom(chars.paragraph, 2), atom(chars.paragraph, 4));
    assertEqual(saved(chars.annotator), [[2, '😀 b']]);
    // an annotation after the emoji is highlighted on its own atoms
    chars.annotator.addAnnotations('p0', [{ type: 0, start: 5, text: 'c' }]);
    assertEqual(highlighted(chars.paragraph), [5]);
    $(window.document.body).empty();
});

test('tokens that look like JSON or numbers keep their raw text', () => {
    const { annotator, paragraph } = annotationPageDoc('see [1] {} 0.50 0 end', 'words');
    for (const index of [4, 8, 11, 16]) {
        annotator._createAnnotation('p0', atom(paragraph, index), atom(paragraph, index));
    }
    assertEqual(saved(annotator), [[4, '[1]'], [8, '{}'], [11, '0.50'], [16, '0']]);
    $(window.document.body).empty();
});

test('a selection made backwards ends at the later atom', () => {
    const { annotator, paragraph } = annotationPageDoc('one two three', 'words');
    annotator._createAnnotation('p0', atom(paragraph, 8), atom(paragraph, 0));
    assertEqual(saved(annotator), [[0, 'one two three']]);
    $(window.document.body).empty();
});

test('tags and entities in an output are shown as written', () => {
    for (const granularity of ['words', 'chars']) {
        const text = 'x <b>bold</b> &amp; y';
        const { annotator, paragraph } = annotationPageDoc(text, granularity);
        assertEqual(paragraph.find('b').length, 0, `no element (${granularity})`);
        assertEqual(paragraph.text(), text, `shown text (${granularity})`);
        const last = granularity === 'words' ? 14 : 18;
        annotator._createAnnotation('p0', atom(paragraph, 2), atom(paragraph, last));
        assertEqual(saved(annotator), [[2, '<b>bold</b> &amp;']], granularity);
        $(window.document.body).empty();
    }
});

// Part B: the Markdown renderer. Units are [start, display]; offsets are
// code points into the raw text.

const units = (text, format = 'markdown', options = {}) =>
    window.SpanRenderers.render(text, format, options).units.map(unit => [unit.start, unit.display]);

// A document rendered with the annotator, outside a page.
function renderDocument(text, granularity, options = { format: 'markdown' }, annotations = null) {
    window.__warnings.length = 0;
    const annotator = new window.SpanAnnotator();
    annotator.init(granularity, true, categories, false);
    const element = window.document.createElement('div');
    annotator.addDocument('doc', element, false, text, options);
    if (annotations) {
        annotator.addAnnotations('doc', annotations);
    }
    const atoms = [];
    element.querySelectorAll('.annotatable').forEach(span => {
        const start = Number(span.dataset.index);
        const last = atoms[atoms.length - 1];
        if (!last || last.start !== start) {
            atoms.push({ start, end: start + Array.from(span.dataset.content ?? '').length });
        }
    });
    return { annotator, element, atoms, warnings: window.__warnings.slice() };
}

test('indented code keeps inner indentation on its own offsets', () => {
    assertEqual(units('    a\n      b'), [[4, 'a'], [5, '\n'], [10, ' '], [11, ' '], [12, 'b']]);
});

test('indented code inside a list item', () => {
    assertEqual(units('- x\n\n      a\n        b'), [[2, 'x'], [11, 'a'], [12, '\n'], [19, ' '], [20, ' '], [21, 'b']]);
});

test('indented code inside a blockquote', () => {
    assertEqual(units('>     a\n>       b'), [[6, 'a'], [7, '\n'], [14, ' '], [15, ' '], [16, 'b']]);
});

test('indented code with tabs', () => {
    assertEqual(units('\t\ta\n\t\t  b'), [[1, '\t'], [2, 'a'], [3, '\n'], [5, '\t'], [6, ' '], [7, ' '], [8, 'b']]);
});

test('inline code strips one padding space on each side', () => {
    assertEqual(units('x ``  a  `` y'), [[0, 'x'], [1, ' '], [5, ' '], [6, 'a'], [7, ' '], [11, ' '], [12, 'y']]);
    assertEqual(units('x `` ` `` y'), [[0, 'x'], [1, ' '], [5, '`'], [9, ' '], [10, 'y']]);
});

test('inline code of only spaces is not stripped', () => {
    assertEqual(units('x `  ` y'), [[0, 'x'], [1, ' '], [3, ' '], [4, ' '], [6, ' '], [7, 'y']]);
});

test('closing fence must match the opening character', () => {
    assertEqual(units('```\na\n~~~'), [[4, 'a'], [5, '\n'], [6, '~'], [7, '~'], [8, '~']]);
});

test('closing fence must be at least as long as the opening one', () => {
    assertEqual(units('~~~~\na\n~~~\n~~~~'), [[5, 'a'], [6, '\n'], [7, '~'], [8, '~'], [9, '~']]);
});

test('matching closing fence is hidden', () => {
    assertEqual(units('```\na\n```'), [[4, 'a']]);
    assertEqual(units('```\na\n`````'), [[4, 'a']]);
});

test('backticks indented four spaces are code, not a fence', () => {
    assertEqual(units('    ```\n    a'), [[4, '`'], [5, '`'], [6, '`'], [7, '\n'], [12, 'a']]);
    // an indented backtick line inside a fenced block is content
    assertEqual(units('```\na\n    ```'), [[4, 'a'], [5, '\n'], [6, ' '], [7, ' '], [8, ' '], [9, ' '], [10, '`'], [11, '`'], [12, '`']]);
});

test('fences inside containers', () => {
    assertEqual(units('> ```\n> a\n> ```'), [[8, 'a']]);
    assertEqual(units('- ```\n  a\n  ```'), [[8, 'a']]);
    assertEqual(units('  ```\n  a\n  ```'), [[8, 'a']]);
});

test('emoji and other non-BMP characters keep code-point offsets', () => {
    assertEqual(units('a 😀 **b**'), [[0, 'a'], [1, ' '], [2, '😀'], [3, ' '], [6, 'b']]);
});

test('entities show the decoded character on the raw range', () => {
    assertEqual(units('x &amp; y &#128512;'), [[0, 'x'], [1, ' '], [2, '&'], [7, ' '], [8, 'y'], [9, ' '], [10, '😀']]);
});

test('numeric entities decode like the parser', () => {
    assertEqual(units('&#128; hello &amp;').slice(0, 2), [[0, '�'], [6, ' ']]);
    assertEqual(renderDocument('&#128; hello &amp;', 'chars').atoms.length, 9, 'chars atoms');
});

test('escapes show the escaped character', () => {
    assertEqual(units('\\*a\\*'), [[0, '*'], [2, 'a'], [3, '*']]);
});

test('bold inside a word keeps one atom in words mode', () => {
    const result = renderDocument('wo**rd** x', 'words');
    assertEqual(result.atoms, [{ start: 0, end: 8 }, { start: 9, end: 10 }]);
    const fragments = Array.from(result.element.querySelectorAll('.annotatable[data-index="0"]')).map(span => span.firstChild.data);
    assertEqual(fragments, ['wo', 'rd']);
});

test('tables with and without spaces around pipes', () => {
    assertEqual(units('| a | b |\n|---|---|\n| 1 | 2 |'), [[2, 'a'], [6, 'b'], [22, '1'], [26, '2']]);
    assertEqual(units('|a|b|\n|-|-|\n|1|2|'), [[1, 'a'], [3, 'b'], [13, '1'], [15, '2']]);
});

test('lists hide bullets and show ordered list numbers', () => {
    assertEqual(units('- a\n- b'), [[2, 'a'], [6, 'b']]);
    assertEqual(units('1. x\n2. y'), [[0, '1'], [1, '.'], [3, 'x'], [5, '2'], [6, '.'], [8, 'y']]);
});

test('raw HTML stays visible text and links are only made for http(s)', () => {
    const { element } = renderDocument('<b>x</b> [a](https://example.org) [b](javascript:alert(1))', 'words');
    assertEqual(element.querySelectorAll('b, script').length, 0, 'no raw elements');
    const links = Array.from(element.querySelectorAll('a'));
    assertEqual(links.map(a => [a.getAttribute('href'), a.getAttribute('rel')]), [['https://example.org', 'noopener noreferrer']]);
    assertEqual(element.textContent.startsWith('<b>x</b>'), true, 'tags shown');
});

test('switching views keeps annotations and the undo history', () => {
    const text = 'Hello **world** today';
    const { annotator, paragraph } = annotationPageDoc(text, 'words', { format: 'plain' });
    annotator._createAnnotation('p0', atom(paragraph, 6), atom(paragraph, 6));
    assertEqual(saved(annotator), [[6, '**world**']]);

    annotator.renderDocument('p0', { format: 'markdown' });
    assertEqual(saved(annotator), [[6, '**world**']]);
    assertEqual(highlighted(paragraph), [6]);
    assertEqual(paragraph.find('strong .annotatable').length, 1, 'rendered as bold');

    annotator._createAnnotation('p0', atom(paragraph, 16), atom(paragraph, 16));
    annotator.renderDocument('p0', { format: 'plain' });
    assertEqual(highlighted(paragraph), [6, 16]);
    annotator.undo('p0');
    assertEqual(annotator.getAnnotations('p0').map(a => a.start), [6]);
    annotator.undo('p0');
    assertEqual(annotator.getAnnotations('p0'), []);
    $(window.document.body).empty();
});

test('the same words selected in either view store the same span', () => {
    const text = '- one **two**\n- three';
    const stored = format => {
        const { annotator, paragraph } = annotationPageDoc(text, 'words', { format });
        annotator._createAnnotation('p0', atom(paragraph, 6), atom(paragraph, 16));
        $(window.document.body).empty();
        return saved(annotator);
    };
    assertEqual(stored('markdown'), [[6, '**two**\n- three']]);
    assertEqual(stored('plain'), stored('markdown'));
});

// Part B: checks, hidden-annotation markers, read-only documents, links.

function assertChecksPass(text, options = { format: 'markdown' }) {
    for (const granularity of ['words', 'chars']) {
        const result = renderDocument(text, granularity, options);
        const check = result.annotator.getDocumentCheck('doc');
        assertEqual([check.ok, check.problems], [true, []], `checks of ${JSON.stringify(text)} (${granularity})`);
        assertEqual(result.warnings, [], `warnings (${granularity})`);
    }
}

test('checks pass on code blocks, fences and inline code', () => {
    ['    a\n      b', '```\na\n~~~', '~~~~\na\n~~~\n~~~~', '    ```\n    a', '- x\n\n      ```\n      a',
        '>     ```\n>     a', '```\na\n    ```', '```\na\n    ```\n```', 'x ``  a  `` y', 'x `  ` y'].forEach(text => assertChecksPass(text));
});

test('checks pass on emoji, entities, escapes, tables and lists', () => {
    ['a 😀 **b** 𝒳 c', 'x &amp; y &#128512; &nbsp;z', '&#128; hello &amp;', '\\*a\\* \\_b\\_ 1\\. c', 'wo**rd** x',
        '| a | b |\n|---|---|\n| 1 | 2 |', '|a|b|\n|-|-|\n|1|2|', '- a\n  - nested **b**\n1. x\n2. y',
        '# Title\n\nSome *text* with [a link](https://example.org) and <i>html</i>.\n\n> quote\n\n---\n\n- [ ] task'].forEach(text => assertChecksPass(text));
});

test('checks pass on plain text', () => {
    ['', ' lead', 'trail ', 'a  b\tc\n\nd \n e', 'x <b>y</b> &amp; "q"', 'emoji 😀 x'].forEach(text => assertChecksPass(text, { format: 'plain' }));
});

test('a unit the renderer could not align fails the checks', () => {
    const rendered = window.SpanRenderers.render('abc def', 'plain');
    rendered.units = [{ ...rendered.units[0], end: 7, display: 'abc def', unaligned: true }];
    assertEqual(window.SpanRenderers.checkUnits(rendered).map(p => p.check), [2]);
});

test('only a complete entity counts as decoded text', () => {
    const check = (raw, display) => {
        const rendered = window.SpanRenderers.render(raw, 'plain');
        rendered.units = [{ start: 0, end: rendered.chars.length, container: rendered.root, display }];
        return window.SpanRenderers.checkUnits(rendered).length;
    };
    assertEqual(check('&amp;', '&'), 0, '&amp;');
    assertEqual(check('&#x41;', 'A'), 0, '&#x41;');
    assertEqual(check('&amp;', 'x'), 1, 'wrong value');
    assertEqual(check('&#128; hello &amp;', '� hello &'), 1, 'several entities and text');
    assertEqual(check('&bogus;', 'x'), 1, 'unknown name');
});

test('read-only documents ignore annotating and erasing', () => {
    const { annotator, box, paragraph } = annotationPageDoc('Hello world', 'words', { format: 'markdown' });
    annotator.addAnnotations('p0', [{ type: 0, start: 0, text: 'Hello' }]);
    annotator.setDocumentReadOnly('p0', true);
    assertEqual(box.hasClass('annotate-box-readonly'), true);
    const first = paragraph.find('.annotatable').first();
    first.trigger($.Event('mousedown', { button: 0 }));
    assertEqual(annotator.isSelecting, false, 'selecting');
    first.trigger($.Event('mousedown', { button: 2 }));
    assertEqual(annotator.getAnnotations('p0').length, 1, 'annotations');
    annotator.setDocumentReadOnly('p0', false);
    assertEqual(box.hasClass('annotate-box-readonly'), false);
    $(window.document.body).empty();
});

test('a marker for a hidden annotation can be removed', () => {
    const text = 'See [docs](https://example.org) now';
    const { annotator, paragraph } = annotationPageDoc(text, 'chars', { format: 'markdown' });
    const url = { type: 0, start: 11, text: 'https://example.org' };
    annotator.addAnnotations('p0', [url, { type: 0, start: 0, text: 'See' }]);
    const marker = () => paragraph.find('.annotation-marker');
    assertEqual(marker().length, 1, 'markers');
    assertEqual(annotator.getDocumentCheck('p0').hiddenAnnotations, [url], 'hidden');
    assertEqual(marker().hasClass('annotation-marker-editable'), true, 'editable');
    marker().trigger($.Event('mousedown', { button: 0 }));
    assertEqual(annotator.isSelecting, false, 'selecting');
    marker().trigger($.Event('mousedown', { button: 2 }));
    assertEqual(annotator.getAnnotations('p0').map(a => a.text), ['See']);
    assertEqual(marker().length, 0, 'markers after removal');
    annotator.undo('p0');
    assertEqual(annotator.getAnnotations('p0').length, 2, 'undo');
    // read-only views keep the marker passive
    annotator.setDocumentReadOnly('p0', true);
    assertEqual(marker().hasClass('annotation-marker-editable'), false, 'read-only');
    marker().trigger($.Event('mousedown', { button: 2 }));
    assertEqual(annotator.getAnnotations('p0').length, 2, 'read-only removal');
    $(window.document.body).empty();
});

test('a plain view marks an annotation that no atom shows', () => {
    // words mode: a span starting inside a word is not on any atom's start
    const { annotator, paragraph } = annotationPageDoc('Hello world', 'words', { format: 'plain' });
    annotator.addAnnotations('p0', [{ type: 0, start: 2, text: 'llo' }, { type: 0, start: 6, text: 'world' }]);
    assertEqual(highlighted(paragraph), [6]);
    const marker = paragraph.find('.annotation-marker');
    assertEqual(marker.length, 1, 'markers');
    assertEqual(marker.next().attr('data-index'), '6', 'placed before the next atom');
    $(window.document.body).empty();
});

test('a drag that leaves the box still ends at the mouseup and keeps the last atom hovered', () => {
    const { annotator, box, paragraph } = annotationPageDoc('one two three four', 'words', { format: 'plain' });
    // jsdom has no layout: the atom under the pointer is chosen by the test
    let under = atom(paragraph, 0);
    annotator._findClosestSpan = () => under;
    const fire = (target, type) => target.dispatchEvent(new window.MouseEvent(type, { bubbles: true, cancelable: true, button: 0 }));
    fire(atom(paragraph, 0)[0], 'mousedown');
    assertEqual(annotator.isSelecting, true, 'selecting after mousedown');
    under = atom(paragraph, 8);
    annotator.throttledFindClosestSpan = () => under;
    fire(atom(paragraph, 8)[0], 'mousemove');
    box.trigger('mouseleave');
    assertEqual(annotator.isSelecting, true, 'selecting after leaving the box');
    assertEqual(saved(annotator), [], 'nothing saved before the button is released');
    fire(window.document.body, 'mouseup');
    assertEqual(annotator.isSelecting, false, 'selecting after mouseup');
    assertEqual(saved(annotator), [[0, 'one two three']], 'span up to the last atom hovered');
    // a mouseup afterwards starts nothing
    fire(window.document.body, 'mouseup');
    assertEqual(saved(annotator).length, 1, 'annotations after a second mouseup');
    // releasing inside the box still works and is not counted twice
    fire(atom(paragraph, 14)[0], 'mousedown');
    under = atom(paragraph, 14);
    fire(atom(paragraph, 14)[0], 'mouseup');
    assertEqual(saved(annotator).length, 2, 'annotations after a click');
    $(window.document.body).empty();
});

test('a plain click on a link does not navigate; ctrl/cmd+click opens it', () => {
    const { annotator, paragraph } = annotationPageDoc('See [docs](https://example.org) now', 'words', { format: 'markdown' });
    const link = paragraph.find('a.md-link');
    assertEqual(link.attr('title'), 'Ctrl/Cmd+click to open the link', 'title');
    const linkAtom = link.find('.annotatable')[0];
    const fire = (type, init = {}) => linkAtom.dispatchEvent(new window.MouseEvent(type, { bubbles: true, cancelable: true, button: 0, ...init }));
    // (creating the annotation needs layout; not checked here)
    assertEqual(fire('click'), false, 'plain click navigates');
    fire('mousedown', { metaKey: true });
    assertEqual(annotator.isSelecting, false, 'selecting after cmd+mousedown');
    fire('mouseup', { metaKey: true });
    assertEqual(fire('click', { metaKey: true }), true, 'cmd+click navigates');
    assertEqual(fire('click', { ctrlKey: true }), true, 'ctrl+click navigates');
    assertEqual(annotator.getAnnotations('p0').length, 0, 'annotations after cmd+click');
    $(window.document.body).empty();
});

// Part B: Browse.

test('settings: the output format', () => {
    const settings = config => window.SpanRenderers.settings(config);
    assertEqual(settings({ output_format: 'markdown' }).format, 'markdown');
    assertEqual(settings({}), { format: 'plain', citations: null, hasRenderedView: false });
    assertEqual(settings(null), { format: 'plain', citations: null, hasRenderedView: false });
    assertEqual(settings({ output_format: 'html' }).format, 'plain', 'unknown format');
});

test('a static rendering shows the units without atoms', () => {
    const { root, problems } = window.SpanRenderers.renderStatic('# T\n\nHello **world**\nnext', 'markdown');
    const div = window.document.createElement('div');
    div.append(root);
    assertEqual(problems, []);
    assertEqual(div.querySelectorAll('.annotatable').length, 0, 'atoms');
    assertEqual(div.querySelector('h1').textContent, 'T');
    assertEqual(div.querySelector('strong').textContent, 'world');
    assertEqual(div.querySelectorAll('br').length, 1, 'line break');
});

test('static segments map the shown text back to raw offsets', () => {
    const raw = 'Hello **world** 😀 &amp; end';
    const { root, segments } = window.SpanRenderers.renderStatic(raw, 'markdown');
    const div = window.document.createElement('div');
    div.append(root);
    const chars = Array.from(raw);
    assertEqual(segments.every(s => s.element.tagName === 'SPAN' && s.element.childNodes.length === 1), true, 'one text node per span');
    segments.forEach(segment => {
        const shown = segment.element.textContent;
        segment.units.forEach(unit => {
            const display = shown.slice(unit.from, unit.to);
            const rawText = chars.slice(unit.start, unit.end).join('');
            if (display !== rawText && !(rawText === '&amp;' && display === '&')) {
                throw new Error(`unit ${unit.start}-${unit.end} shows "${display}" for "${rawText}"`);
            }
        });
    });
    const world = segments.find(s => s.element.textContent === 'world');
    assertEqual(Boolean(world.element.closest('strong')), true, 'inside the strong element');
    assertEqual(world.units[0].start, 8, 'raw offset of "world"');
    assertEqual(div.textContent, 'Hello world 😀 & end');
});

test('static segments of plain text break at new lines', () => {
    const { root, segments } = window.SpanRenderers.renderStatic('one\ntwo', 'plain');
    const div = window.document.createElement('div');
    div.append(root);
    assertEqual(segments.map(s => s.element.textContent), ['one', 'two']);
    assertEqual(segments[1].units[0].start, 4);
    assertEqual(div.querySelectorAll('br').length, 1);
});

test('findText finds every case-insensitive hit in code points', () => {
    const find = (text, needle) => window.SpanRenderers.findText(text, needle);
    assertEqual(find('Date and DATE and date', 'date'), [{ start: 0, end: 4 }, { start: 9, end: 13 }, { start: 18, end: 22 }]);
    assertEqual(find('aaaa', 'aa'), [{ start: 0, end: 2 }, { start: 2, end: 4 }], 'no overlapping hits');
    assertEqual(find('nothing here', 'missing'), []);
    assertEqual(find('some text', ''), [], 'empty needle');
    assertEqual(find(null, 'x'), [], 'no text');
});

test('findText counts non-ASCII and astral characters as one', () => {
    const find = (text, needle) => window.SpanRenderers.findText(text, needle);
    assertEqual(find('Crème brûlée', 'BRÛLÉE'), [{ start: 6, end: 12 }]);
    assertEqual(find('a 😀 b 😀 c', 'b'), [{ start: 4, end: 5 }]);
    assertEqual(find('a 😀 b', '😀 b'), [{ start: 2, end: 5 }]);
});

function loadPageFunction(file, name) {
    const source = readStatic(file);
    const match = source.match(new RegExp(`function ${name}\\([^)]*\\) \\{[\\s\\S]*?\\n\\}`));
    if (!match) {
        throw new Error(`${name}() not found in ${file}`);
    }
    window.eval(`${match[0]}; window.${name} = ${name};`);
}

test('Browse uses the dataset settings in the rendered view only', () => {
    ['currentDatasetSettings', 'currentRenderOptions'].forEach(name => loadPageFunction('browse.js', name));
    $('<select id="dataset-select"><option value="md">md</option><option value="plain">plain</option></select>').appendTo(window.document.body);
    window.datasets = { md: { output_format: 'markdown' }, plain: { output_format: 'plain' } };
    window.eval('var outputView = "rendered";');
    $('#dataset-select').val('md');
    assertEqual(window.currentRenderOptions(), { format: 'markdown', citations: 'superscript' }, 'markdown dataset');
    window.eval('outputView = "raw";');
    assertEqual(window.currentRenderOptions(), { format: 'plain', citations: null }, 'raw view');
    window.eval('outputView = "rendered";');
    $('#dataset-select').val('plain');
    assertEqual(window.currentRenderOptions(), { format: 'plain', citations: null }, 'plain dataset');
    $(window.document.body).empty();
});

// Part B: the annotation page (output-view.js).

function annotationPage(config, texts) {
    $('<div id="text-type-info"></div>').appendTo(window.document.body);
    const annotator = new window.SpanAnnotator();
    annotator.init('words', false, categories, false);
    window.OutputView.init(config, annotator);
    texts.forEach((text, idx) => {
        const box = $('<div>', { id: `out-text-${idx}`, class: 'annotate-box' }).appendTo(window.document.body);
        const paragraph = $('<p>', { id: `out-text-${idx}-par`, class: 'annotatable-paragraph' }).appendTo(box);
        window.OutputView.addDocument(String(idx), paragraph, text);
    });
    window.OutputView.show('0');
    return annotator;
}

test('a campaign without rendering keys gets no switch and plain text', () => {
    const annotator = annotationPage({ annotation_view: 'rendered', view_switch: 'full' }, ['Hello **world**']);
    assertEqual($('#output-view-switch').length, 0, 'switch');
    assertEqual($('#out-text-0-par strong').length, 0, 'not rendered');
    assertEqual($('#out-text-0').hasClass('annotate-box-readonly'), false);
    assertEqual(annotator.documents.get('p0').format, 'plain');
    $(window.document.body).empty();
});

test('a Markdown campaign annotates in the rendered view and shows the raw view read-only', () => {
    const annotator = annotationPage({ output_format: 'markdown' }, ['Hello **world**']);
    assertEqual($('#output-view-switch button').map((_, b) => $(b).text()).get(), ['Rendered', 'Raw (view only)']);
    assertEqual($('#out-text-0-par strong').length, 1, 'rendered');
    assertEqual($('#out-text-0-par').hasClass('md-rendered'), true);
    $('#output-view-switch button[data-view="raw"]').trigger('click');
    assertEqual($('#out-text-0').hasClass('annotate-box-readonly'), true, 'raw view read-only');
    assertEqual($('#output-view-note').text(), 'View only. Switch back to annotate.');
    $('#output-view-note a').trigger('click');
    assertEqual(window.OutputView.view, 'rendered');
    assertEqual($('#out-text-0').hasClass('annotate-box-readonly'), false);
    assertEqual(annotator.documents.get('p0').format, 'markdown');
    $(window.document.body).empty();
});

test('annotation_view raw and view_switch full or off', () => {
    annotationPage({ output_format: 'markdown', annotation_view: 'raw', view_switch: 'full' }, ['Hello **world**']);
    assertEqual(window.OutputView.view, 'raw');
    $('#output-view-switch button[data-view="rendered"]').trigger('click');
    assertEqual($('#out-text-0').hasClass('annotate-box-readonly'), false, 'full: both views annotatable');
    $(window.document.body).empty();
    annotationPage({ output_format: 'markdown', view_switch: 'off' }, ['Hello **world**']);
    assertEqual($('#output-view-switch').length, 0, 'off: no switch');
    assertEqual($('#out-text-0-par strong').length, 1, 'off: rendered');
    $(window.document.body).empty();
});

test('an output that fails the checks is shown raw and stays annotatable', () => {
    const renderer = window.SpanRenderers.renderers.markdown;
    const original = renderer.render;
    renderer.render = function (text) {
        const rendered = original.call(this, text);
        rendered.units[0] = { ...rendered.units[0], unaligned: true };
        return rendered;
    };
    try {
        const annotator = annotationPage({ output_format: 'markdown' }, ['Hello **world**', 'Other']);
        assertEqual(annotator.documents.get('p0').format, 'plain', 'fallback');
        assertEqual($('#output-view-note').text(), 'Shown as plain text');
        assertEqual($('#output-view-switch').css('display'), 'none', 'switch hidden');
        $('#output-view-switch button[data-view="raw"]').trigger('click');
        $('#output-view-switch button[data-view="rendered"]').trigger('click');
        assertEqual(annotator.documents.get('p0').format, 'plain', 'stays raw');
        assertEqual($('#out-text-0').hasClass('annotate-box-readonly'), false, 'annotatable');
    } finally {
        renderer.render = original;
    }
    $(window.document.body).empty();
});

// Part C: citations.

test('settings: the truth table of output_format and citation_display', () => {
    const settings = (output_format, citation_display) => {
        const { format, citations, hasRenderedView } = window.SpanRenderers.settings({ output_format, citation_display });
        return [format, citations, hasRenderedView];
    };
    assertEqual(settings(undefined, undefined), ['plain', null, false]);
    assertEqual(settings('plain', null), ['plain', null, false]);
    assertEqual(settings('plain', ''), ['plain', null, false]);
    assertEqual(settings('plain', 'superscript'), ['plain', 'superscript', true]);
    assertEqual(settings('plain', 'none'), ['plain', 'none', true]);
    assertEqual(settings('markdown', null), ['markdown', 'superscript', true]);
    assertEqual(settings('markdown', 'superscript'), ['markdown', 'superscript', true]);
    assertEqual(settings('markdown', 'none'), ['markdown', 'none', true]);
    // an unknown display is used as superscript, with a warning
    window.__warnings.length = 0;
    assertEqual(settings('markdown', 'footnote'), ['markdown', 'superscript', true]);
    assertEqual(settings('plain', 'footnote'), ['plain', 'superscript', true]);
    assertEqual(window.__warnings.length, 1, 'one warning per value');
});

const citationUnits = (text, display = 'superscript') =>
    window.SpanRenderers.render(text, 'markdown', { citations: display }).units
        .filter(unit => unit.kind === 'citation').map(unit => [unit.start, unit.end, unit.display]);

test('stacked citations share one superscript', () => {
    assertEqual(citationUnits('Text.[^S7][^S10] end'), [[5, 10, '7'], [10, 16, '10']]);
    const result = renderDocument('Text.[^S7][^S10] end', 'words', { format: 'markdown', citations: 'superscript' });
    assertEqual(result.annotator.getDocumentCheck('doc').ok, true, 'checks');
    const groups = result.element.querySelectorAll('sup.citation-group');
    assertEqual(groups.length, 1, 'superscripts');
    assertEqual(groups[0].textContent, '7,10');
    // without a citation display, or with "none", the markers stay as written
    assertEqual(citationUnits('Text.[^S7] end', null), []);
    assertEqual(citationUnits('Text.[^S7] end', 'none'), []);
    assertEqual(units('Text.[^S7] end', 'markdown', { citations: 'none' }).length, 14);
});

test('a bare number and a footnote are not citations; markers in code stay as written', () => {
    assertEqual(citationUnits('A [1] and a footnote[^1] here.'), []);
    assertEqual(citationUnits('Code `[S7]` and\n\n    [S8]\n\nText [S9]'), [[32, 36, '9']]);
});

test('citations in a plain rendered view', () => {
    const rendered = window.SpanRenderers.render('Plain [S2] text', 'plain', { citations: 'superscript' });
    assertEqual(rendered.units.filter(unit => unit.kind === 'citation').map(unit => unit.display), ['2']);
    assertChecksPass('Plain **[S2]** text', { format: 'plain', citations: 'superscript' });
});

test('citations inside table cells', () => {
    const text = '| a |\n|---|\n| x[^S2] |';
    assertEqual(citationUnits(text), [[15, 20, '2']]);
    assertChecksPass(text, { format: 'markdown', citations: 'superscript', splitCitations: true });
});

test('a citation unit that shows another number fails the checks', () => {
    const rendered = window.SpanRenderers.render('A [S7]', 'markdown', { citations: 'superscript' });
    rendered.units = rendered.units.map(unit => unit.kind === 'citation' ? { ...unit, display: '8' } : unit);
    assertEqual(window.SpanRenderers.checkUnits(rendered).map(p => p.check), [2]);
});

test('words tokens split at citation markers only with splitCitations', () => {
    const annotator = new window.SpanAnnotator();
    const text = 'In the text.[^S7][^S10] a[^S1]b [1] x';
    assertEqual(annotator._wordTokens(text, true).map(t => [t.part, t.whitespace]), [
        ['In', ' '], ['the', ' '], ['text.', ''], ['[^S7]', ''], ['[^S10]', ' '], ['a', ''], ['[^S1]', ''], ['b', ' '], ['[1]', ' '], ['x', ''],
    ]);
    assertEqual(annotator._wordTokens(text, false).map(t => t.part), ['In', 'the', 'text.[^S7][^S10]', 'a[^S1]b', '[1]', 'x']);
    assertEqual(window.CitationPass.splitToken('plain'), ['plain']);
});

test('a single citation is its own atom in both views', () => {
    const text = 'In **text**.[^S7][^S10] today';
    const rendered = { format: 'markdown', citations: 'superscript', splitCitations: true };
    const raw = { format: 'plain', citations: null, splitCitations: true };
    const { annotator, paragraph } = annotationPageDoc(text, 'words', rendered);
    assertEqual(atomIndexes(paragraph), [0, 3, 12, 17, 24]);
    const citation = paragraph.find('.citation[data-label="S7"] .annotatable');
    assertEqual(citation.attr('data-content'), '[^S7]');
    annotator._createAnnotation('p0', citation, citation);
    assertEqual(saved(annotator), [[12, '[^S7]']]);
    assertEqual(highlighted(paragraph), [12]);
    annotator.renderDocument('p0', raw);
    assertEqual(atomIndexes(paragraph), [0, 3, 12, 17, 24]);
    assertEqual(highlighted(paragraph), [12]);
    // the same selection in the raw view stores the same annotation
    annotator._createAnnotation('p0', atom(paragraph, 12), atom(paragraph, 12));
    assertEqual(annotator.getAnnotations('p0').length, 1, 'no duplicate');
    // without the split the citation stays part of the word
    annotator.renderDocument('p0', { ...rendered, splitCitations: false });
    assertEqual(atomIndexes(paragraph), [0, 3, 24]);
    $(window.document.body).empty();
});

test('no annotation gap inside a token split at a citation', () => {
    const { annotator, paragraph } = annotationPageDoc('text.[^S7] today', 'words', { format: 'markdown', citations: 'superscript', splitCitations: true });
    annotator.addAnnotations('p0', [{ type: 0, start: 0, text: 'text.' }, { type: 0, start: 5, text: '[^S7]' }]);
    assertEqual(atom(paragraph, 0)[0].style.marginRight, '', 'before the citation');
    assertEqual(atom(paragraph, 5)[0].style.marginRight, '9px', 'after the token');
    $(window.document.body).empty();
});

test('ctrl/cmd+click on a citation reports its label', () => {
    const { annotator, paragraph } = annotationPageDoc('Text.[^S7][^S10]', 'words', { format: 'markdown', citations: 'superscript' });
    const clicked = [];
    annotator.addEventListener('citationClicked', ({ label }) => clicked.push(label));
    const citation = paragraph.find('.citation[data-label="S10"] .annotatable');
    citation.trigger($.Event('mousedown', { button: 0, ctrlKey: true }));
    citation.trigger($.Event('mousedown', { button: 0, metaKey: true }));
    assertEqual(clicked, ['S10', 'S10']);
    assertEqual(annotator.isSelecting, false, 'selecting');
    $(window.document.body).empty();
});

test('citation sources: label match, nth item fallback, unresolved labels', () => {
    const area = $('<div id="sources-panel">').appendTo(window.document.body);
    area.html('<ol><li><code>[S1] docs/one.pdf</code></li><li><code>[S7] docs/seven.pdf</code></li></ol>');
    const provider = window.CitationSources.inputPanel('#sources-panel');
    assertEqual(provider.find('S7').title, 'docs/seven.pdf');
    assertEqual(provider.find('S9'), null);
    area.html('<ol><li>one</li><li>two</li></ol>');
    assertEqual(provider.find('S2').element.textContent, 'two');
    assertEqual(provider.find('S3'), null);

    area.html('<ol><li><code>[S1] docs/one.pdf</code></li><li><code>[S7] docs/seven.pdf</code></li></ol>');
    window.CitationSources.use(provider);
    const rendered = window.SpanRenderers.renderStatic('A.[^S7][^S9]', 'markdown', { citations: 'superscript' });
    window.CitationSources.resolve(rendered.root, { output: null }, ' (hint)');
    const citations = Array.from(rendered.root.querySelectorAll('.citation'));
    assertEqual(citations.map(c => c.title), ['S7: docs/seven.pdf (hint)', 'S9: source not found']);
    assertEqual(citations.map(c => c.classList.contains('citation-unresolved')), [false, true]);
    $(window.document.body).empty();
});

test('a provider gets the label and the context', () => {
    const calls = [];
    window.CitationSources.use({ find: (label, context) => { calls.push([label, context.output?.id]); return null; } });
    assertEqual(window.CitationSources.show('S1', { output: { id: 'out-1' } }), false);
    assertEqual(calls, [['S1', 'out-1']]);
});

test('the annotation page splits citations and shows superscripts by default', () => {
    const annotator = annotationPage({ output_format: 'markdown' }, ['Text.[^S7] end']);
    assertEqual(window.OutputView.renderOptions('rendered'), { format: 'markdown', citations: 'superscript', splitCitations: true });
    assertEqual(window.OutputView.renderOptions('raw'), { format: 'plain', citations: null, splitCitations: true });
    assertEqual($('#out-text-0-par .citation').length, 1, 'superscript');
    assertEqual(atomIndexes($('#out-text-0-par')), [0, 5, 11]);
    $(window.document.body).empty();
    annotationPage({ output_format: 'markdown', citation_display: 'none' }, ['Text.[^S7] end']);
    assertEqual(window.OutputView.renderOptions('rendered'), { format: 'markdown', citations: 'none', splitCitations: false });
    assertEqual($('#out-text-0-par .citation').length, 0, 'none');
    $(window.document.body).empty();
    annotationPage({}, ['Text.[^S7] end']);
    assertEqual(window.OutputView.renderOptions('raw'), { format: 'plain', citations: null, splitCitations: false });
    $(window.document.body).empty();
});

test('the reason dialog shows a span as rendered, not its Markdown and citation markers', () => {
    const text = '1. **Od 2000** text[^Z6][^Z9] end';
    const { annotator } = annotationPageDoc(text, 'chars', { format: 'markdown', citations: 'superscript' });
    const annotation = { type: 0, start: 3, text: '**Od 2000** text[^Z6][^Z9]' };
    const doc = annotator.documents.get('p0');
    assertEqual(annotator._shownPieces(doc, annotation), [{ text: 'Od 2000 text', sup: false }, { text: '6,9', sup: true }]);
    const plain = annotationPageDoc('a *b* c', 'chars');
    assertEqual(plain.annotator._shownPieces(plain.annotator.documents.get('p0'), { type: 0, start: 2, text: '*b*' }), null);
    $(window.document.body).empty();
});

finish();
