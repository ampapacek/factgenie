#!/usr/bin/env node
// Tests for the text lists in the example annotation dialog of the LLM evaluation
// form (example-annotation.js): item rows, choices, max_items and the blocked
// "Add item", the pasted answer shape.
// Usage: node tests/js/test_example_text_lists.js (after `npm ci` in tests/js)
const { createWindow, runner, assertEqual } = require('./lib/env');

const LISTS = [
    {
        label: 'Missing', description: 'What is missing', max_items: 2,
        choice_groups: [
            { label: 'Important', options: [{ label: 'Yes', code: 'Y' }, { label: 'No', code: null }] },
            { label: 'Where', multiple: true, options: ['Intro', 'Body'] },
        ],
    },
    { label: 'Extra', description: '', max_items: null, choice_groups: [] },
];

const window = createWindow(['utils.js', 'example-annotation.js'],
    ['renderExampleFields', 'updateOutputArea', 'pasteExampleIntoPrompt', 'collectExampleTextLists'], (w) => {
    w.getExtraFieldsConfig = () => ({ flags: [], options: [], sliders: [], textFields: [], textLists: LISTS });
    // from campaigns.js
    w.updatePromptWarning = () => {};
    w.llmAsksPresets = () => false;
    w.updateExtraFieldsPromptWarning = () => {};
    w.document.body.innerHTML = `
      <textarea id="prompt-template"></textarea>
      <textarea id="extra-fields-prompt-template"></textarea>
      <div id="example-fields-area" style="display: none;">
        <div id="example-flags"></div><div id="example-options"></div><div id="example-sliders"></div>
        <div id="example-text-fields"></div><div id="example-text-lists"></div>
      </div>
      <pre id="outputarea"></pre>
      <textarea id="example-data">data</textarea><textarea id="example-text">text</textarea>`;
});
const { test, finish } = runner();
const $ = window.$;
$.fn.modal = function () { return this; };

window.renderExampleFields();
$("#example-fields-area").on("input change", "input, select", window.updateOutputArea);
const missing = $(".example-text-list").eq(0);
const output = () => JSON.parse($("#outputarea").text());

test('one card per list, the area shown, no items yet', () => {
    assertEqual($(".example-text-list").length, 2, 'cards');
    assertEqual($("#example-fields-area").css("display"), 'block', 'area shown');
    window.updateOutputArea();
    assertEqual(JSON.stringify(output().text_lists), '{"Missing":[],"Extra":[]}', 'empty lists');
});

const addItem = () => missing.find(".example-text-list-add");

test('Add item is blocked while the last item has no text, and stops at max_items', () => {
    addItem().trigger("click");
    assertEqual(addItem().prop("disabled"), true, 'blocked by the empty item');
    missing.find(".example-item-text").eq(0).val('first').trigger("input");
    assertEqual(addItem().prop("disabled"), false, 'free once it has text');
    missing.find(".example-item-text").eq(0).val('  ').trigger("input");
    assertEqual(addItem().prop("disabled"), true, 'blank text blocks too');
    missing.find(".example-item-text").eq(0).val('first').trigger("input");
    addItem().trigger("click");
    missing.find(".example-item-text").eq(1).val('second').trigger("input");
    assertEqual(missing.find(".example-text-list-item").length, 2, 'rows');
    assertEqual(addItem().prop("disabled"), true, 'disabled at max_items');
    missing.find(".example-text-list-item").eq(1).find("button").trigger("click");
    assertEqual(addItem().prop("disabled"), false, 'enabled after removing');
});

test('an item with text and choices, labels not codes, a multiple choice as a list', () => {
    const row = missing.find(".example-text-list-item").eq(0);
    row.find(".example-item-text").val(' the date ').trigger("input");
    row.find("select").val('Yes').trigger("change");
    row.find("input[value=Body]").prop("checked", true).trigger("change");
    assertEqual(JSON.stringify(output().text_lists.Missing),
        '[{"text":"the date","choices":{"Important":"Yes","Where":["Body"]}}]', 'item');
});

test('an item without text and unset choices are left out', () => {
    missing.find(".example-text-list-add").trigger("click");
    missing.find(".example-item-text").eq(1).val('  ');
    const row = missing.find(".example-text-list-item").eq(0);
    row.find("select").val('').trigger("change");
    row.find("input[value=Body]").prop("checked", false).trigger("change");
    assertEqual(JSON.stringify(output().text_lists.Missing), '[{"text":"the date","choices":{}}]', 'item');
});

test('paste puts the lists into the follow-up prompt only', () => {
    window.pasteExampleIntoPrompt();
    const followup = $("#extra-fields-prompt-template").val();
    assertEqual(followup.includes('"text_lists"'), true, 'follow-up has lists');
    assertEqual(followup.includes('"Extra": []'), true, 'empty list as []');
    assertEqual($("#prompt-template").val().includes('text_lists'), false, 'main prompt has none');
});

finish();
