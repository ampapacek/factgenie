"""Runs the node tests of the help of the prompt template in the LLM evaluation form (tests/js/test_llm_form_help.js)."""

import shutil
import subprocess
from pathlib import Path

import pytest

JS_TESTS = Path(__file__).parent / "js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_llm_form_help_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_llm_form_help.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
