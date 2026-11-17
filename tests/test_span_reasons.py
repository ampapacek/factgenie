"""Runs the node tests of the span reasons: presets, hover text and the reason dialog (tests/js/test_span_reasons.js)."""

import shutil
import subprocess
from pathlib import Path

import pytest

JS_TESTS = Path(__file__).parent / "js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_span_reasons_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_span_reasons.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
