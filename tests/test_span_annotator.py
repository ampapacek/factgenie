import json
import shutil
import subprocess
from pathlib import Path

import pytest

SPAN_ANNOTATOR_JS = Path(__file__).parent.parent / "factgenie" / "static" / "js" / "span-annotator.js"

NODE_SCRIPT = """
const fs = require('fs');
const vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8') + '\\n;this.SpanAnnotator = SpanAnnotator;';
const context = {};
vm.createContext(context);
vm.runInContext(code, context);
const out = {};
for (const granularity of ['words', 'chars']) {
    const annotator = new context.SpanAnnotator();
    annotator.init(granularity, false, []);
    out[granularity] = annotator._createSpans(process.argv[2]);
}
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("granularity", ["words", "chars"])
def test_create_spans_escapes_quotes_and_tags(granularity):
    text = 'say "hi" <b>x</b> & it\'s'
    result = subprocess.run(
        ["node", "-e", NODE_SCRIPT, str(SPAN_ANNOTATOR_JS), text], capture_output=True, text=True, check=True
    )
    html = json.loads(result.stdout)[granularity]

    assert "<b>" not in html
    assert 'data-content=""' not in html
    assert "&quot;" in html
    assert "&lt;" in html
    assert "&amp;" in html
