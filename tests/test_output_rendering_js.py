"""Runs the node tests of the span annotator and the output renderers (tests/js/test_renderers.js)."""

import shutil
import subprocess
from pathlib import Path

import pytest

JS_TESTS = Path(__file__).parent / "js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_renderers_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_renderers.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_sliders_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_sliders.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_annotation_backup_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_annotation_backup.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_per_example_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_per_example.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_match_highlights_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_match_highlights.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_condition_filter_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_condition_filter.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_annotator_columns_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_annotator_columns.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_browse_filters_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_browse_filters.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_analyze_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_analyze.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_redo_admin_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_redo_admin.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_text_lists_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_text_lists.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
def test_text_list_builder_js():
    result = subprocess.run(["node", str(JS_TESTS / "test_text_list_builder.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
