from pathlib import Path

import pytest

from factgenie import example_parts as ep

PAGE = """<html><head><meta name="example-id" content=" item-1 "></head><body>
<div data-part="Intro">  First   line
second </div><ul data-part="Notes"><li>a</li><li>b</li></ul><p>Other</p></body></html>"""


def test_text_of_removes_tags_and_collapses_whitespace():
    assert ep.text_of("<div>a <b>b</b>\n\n c</div>") == "a b c"
    assert ep.text_of("") == "" and ep.text_of(None) == ""


def test_html_parts_reads_id_and_parts_in_document_order():
    parts = ep.html_parts(PAGE)
    assert parts["id"] == "item-1"
    assert list(parts["texts"].items()) == [("Intro", "First line second"), ("Notes", "a b")]


def test_html_parts_joins_elements_with_one_name():
    parts = ep.html_parts('<div data-part="P">one</div><div data-part="P">two</div>')
    assert parts["texts"] == {"P": "one\ntwo"}


def test_html_parts_without_markers():
    assert ep.html_parts("<div>plain</div>") == {"id": None, "texts": {}}
    assert ep.html_parts("") == {"id": None, "texts": {}}


def test_html_parts_empty_content_gives_no_id():
    assert ep.html_parts('<meta name="example-id" content="  "><p>x</p>')["id"] is None


def test_html_parts_attribute_order_does_not_matter():
    assert ep.html_parts('<meta content="i2" name="example-id">')["id"] == "i2"


def test_field_parts_from_a_dict():
    example = {"id": "e-1", "a": "text", "b": 5, "c": "unused"}
    assert ep.field_parts(example, ["a", "b"], "id") == {"id": "e-1", "texts": {"a": "text", "b": "5"}}


def test_field_parts_csv_row_with_nan_and_numeric_id():
    example = {"n": 7.0, "a": float("nan"), "b": None}
    assert ep.field_parts(example, ["a", "b"], "n") == {"id": "7", "texts": {}}


def test_field_parts_missing_field_and_no_id_field():
    assert ep.field_parts({"a": "x"}, ["a", "gone"], None) == {"id": None, "texts": {"a": "x"}}
    assert ep.field_parts({"a": "x"}, [], "gone") == {"id": None, "texts": {}}
    assert ep.field_parts("a string", ["a"], "id") == {"id": None, "texts": {}}


def test_config_defaults():
    assert ep.config({}) == {"parts": [], "id_field": None, "example_label": "example"}
    assert ep.config(None)["example_label"] == "example"


def test_config_reads_the_keys():
    out = ep.config({"parts": ["a", "b"], "id_field": "id", "example_label": "item"})
    assert out == {"parts": ["a", "b"], "id_field": "id", "example_label": "item"}


@pytest.mark.parametrize(
    "cfg, key",
    [
        ({"parts": "a"}, "parts"),
        ({"parts": [1]}, "parts"),
        ({"id_field": 3}, "id_field"),
        ({"example_label": ""}, "example_label"),
    ],
)
def test_config_wrong_type_warns_and_keeps_the_default(cfg, key):
    warnings = []
    out = ep.config(cfg, warnings)
    assert len(warnings) == 1 and warnings[0].startswith(key)
    assert out == ep.config({})


def test_config_fields_are_ignored_with_a_warning_when_the_class_has_none():
    warnings = []
    out = ep.config({"parts": ["a"], "id_field": "id", "example_label": "item"}, warnings, has_fields=False)
    assert out == {"parts": [], "id_field": None, "example_label": "item"}
    assert len(warnings) == 2


def test_old_marker_name_is_not_in_the_code():
    old = "question" + "-id"
    root = Path(ep.__file__).parent
    offenders = [str(p) for p in root.rglob("*") if p.suffix in (".py", ".js", ".html") and old in p.read_text()]
    assert offenders == []
