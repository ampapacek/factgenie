import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS_TESTS = Path(__file__).parent / "js"

# Renders a text with the annotator in a jsdom window (tests/js/lib/env.js) and prints, per granularity, the HTML
# and the names of the elements in it. The DOM serializer escapes "<" in text but not in attribute values, so a tag
# in the output is checked through the element names.
NODE_SCRIPT = """
const { createWindow } = require(process.argv[1]);
const window = createWindow();
const out = {};
for (const granularity of ['words', 'chars']) {
    const annotator = new window.SpanAnnotator();
    annotator.init(granularity, false, []);
    const element = window.document.createElement('p');
    annotator.addDocument('doc', element, false, process.argv[2]);
    const tags = Array.from(element.querySelectorAll('*'), el => el.localName);
    out[granularity] = { html: element.innerHTML, tags: [...new Set(tags)] };
}
console.log(JSON.stringify(out));
"""

needs_jsdom = pytest.mark.skipif(
    shutil.which("node") is None or not (JS_TESTS / "node_modules" / "jsdom").is_dir(),
    reason="needs node and `npm ci` in tests/js",
)


def _create_spans(text):
    result = subprocess.run(
        ["node", "-e", NODE_SCRIPT, str(JS_TESTS / "lib" / "env.js"), text],
        capture_output=True,
        text=True,
        check=True,
        cwd=JS_TESTS,
    )
    return json.loads(result.stdout)


@needs_jsdom
@pytest.mark.parametrize("granularity", ["words", "chars"])
def test_create_spans_escapes_quotes_and_tags(granularity):
    text = 'say "hi" <b>x</b> & it\'s'
    html, tags = _create_spans(text)[granularity].values()

    assert "b" not in tags
    assert 'data-content=""' not in html
    assert "&quot;" in html
    assert "&lt;" in html
    assert "&amp;" in html


@needs_jsdom
@pytest.mark.parametrize(
    "text, newlines, indexes",
    [
        ("first line\n\nsecond line", 2, [0, 6, 12, 19]),
        ("first line\n   second line", 1, [0, 6, 14, 21]),
        ("first line\n\n\nsecond line", 3, [0, 6, 13, 20]),
        ("one\ntwo", 1, [0, 4]),
    ],
)
def test_create_spans_words_keeps_every_newline(text, newlines, indexes):
    html = _create_spans(text)["words"]["html"]

    assert html.count("<br>") == newlines
    assert [int(i) for i in re.findall(r'data-index="(\d+)"', html)] == indexes


@needs_jsdom
def test_create_spans_words_still_escapes_next_to_newlines():
    html, tags = _create_spans('a <i>\n\nb "c"')["words"].values()

    assert "i" not in tags
    assert html.count("<br>") == 2
    assert "&lt;i&gt;" in html
