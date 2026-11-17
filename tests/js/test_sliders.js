#!/usr/bin/env node
// Tests for render-sliders.js (a click or key sets a slider) and restoreSliders from annotate.js.
// Usage: node tests/js/test_sliders.js (after `npm ci` in tests/js)
const fs = require('fs');
const path = require('path');
const { createWindow, runner, assertEqual } = require('./lib/env');

const html = [0, 1].map(i => `
<div class="form-group crowdsourcing-slider">
  <label for="slider-crowdsourcing-${i}"><b>Label ${i}</b></label>
  <input type="range" class="slider-crowdsourcing" id="slider-crowdsourcing-${i}" min="1" max="5" step="1">
  <span id="slider-crowdsourcing-${i}-value" class="slider-crowdsourcing-value" data-default-value="?"></span>
</div>`).join('');

const window = createWindow([], []);
const $ = window.$;
const { test, finish } = runner();
$('body').html(html);
window.eval(fs.readFileSync(path.join(__dirname, '..', '..', 'factgenie', 'static', 'js', 'render-sliders.js'), 'utf8'));
const annotateSrc = fs.readFileSync(path.join(__dirname, '..', '..', 'factgenie', 'static', 'js', 'annotate.js'), 'utf8');
const match = annotateSrc.match(/function restoreSliders[\s\S]*?\n}\n/);
window.eval(match[0] + '\nwindow.restoreSliders = restoreSliders;');

const shown = i => $(`#slider-crowdsourcing-${i}-value`).text();
function key(i, k) {
    const el = $(`#slider-crowdsourcing-${i}`)[0];
    el.dispatchEvent(new window.KeyboardEvent('keyup', { key: k, bubbles: true }));
}

setTimeout(() => {
    $('.slider-crowdsourcing').val(1); // as clearExampleLevelFields does
    test('initially unset', () => assertEqual(shown(0), '?'));
    test('click without moving shows the value', () => {
        $('#slider-crowdsourcing-0')[0].click();
        assertEqual(shown(0), '1');
    });
    test('ArrowLeft at the minimum shows the value', () => {
        key(1, 'ArrowLeft');
        assertEqual(shown(1), '1');
    });
    test('Tab does not set', () => {
        $('.slider-crowdsourcing-value').text('?');
        key(0, 'Tab');
        assertEqual(shown(0), '?');
    });
    test('a set slider fires change', () => {
        let changes = 0;
        $('#slider-crowdsourcing-0').on('change', () => { changes += 1; });
        $('#slider-crowdsourcing-0')[0].click();
        assertEqual(changes, 1);
    });
    test('values come back on the right slider by label', () => {
        $('.slider-crowdsourcing-value').text('?');
        window.restoreSliders([{ label: 'Label 1', value: '4' }]);
        assertEqual(shown(0), '?');
        assertEqual(shown(1), '4');
        assertEqual($('#slider-crowdsourcing-1').val(), '4');
    });
    test('with a duplicate label the first value wins', () => {
        window.restoreSliders([{ label: 'Label 0', value: '2' }, { label: 'Label 0', value: '5' }]);
        assertEqual(shown(0), '2');
    });
    finish();
}, 50);
