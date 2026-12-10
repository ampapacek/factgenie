"""Runs the node tests of the LLM evaluation form: the help of the prompt template (tests/js/test_llm_form_help.js), the text lists of the example dialog (tests/js/test_example_text_lists.js) the input parts (tests/js/test_llm_input_parts.js) and the other outputs in the prompt (tests/js/test_llm_context_sources.js)."""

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


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_example_text_lists_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_example_text_lists.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_llm_input_parts_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_llm_input_parts.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_llm_context_sources_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_llm_context_sources.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
