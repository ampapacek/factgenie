from pathlib import Path

import pytest

from factgenie import example_parts as ep

PAGE = """<html><head><meta name="example-id" content=" item-1 "></head><body>
<div data-part="Intro">  First   line
second </div><ul data-part="Notes"><li>a</li><li>b</li></ul><p>Other</p></body></html>"""


def test_text_of_removes_tags_and_collapses_whitespace():
    assert ep.text_of("<div>a <b>b</b>\n\n c</div>") == "a b c"
    assert ep.text_of("") == "" and ep.text_of(None) == ""


def test_text_of_leaves_out_text_a_reader_never_sees():
    page = (
        "<html><head><title>Page Title</title><style>p {}</style></head>"
        "<body><p>shown</p><script>var hidden = 1;</script></body></html>"
    )
    assert ep.text_of(page) == "shown"


def test_html_parts_reads_id_and_parts_in_document_order():
    parts = ep.html_parts(PAGE)
    assert parts["id"] == "item-1"
    assert list(parts["texts"].items()) == [("Intro", "First line second"), ("Notes", "- a\n- b")]


def test_html_parts_joins_elements_with_one_name():
    parts = ep.html_parts('<div data-part="P">one</div><div data-part="P">two</div>')
    assert parts["texts"] == {"P": "one\n\ntwo"}


def test_html_parts_keep_lines_of_blocks_and_number_list_items():
    html = (
        '<ol data-part="sources" start="3">'
        "<li><div><b>Title A</b> <a data-part-skip>Open</a></div>"
        "<details><summary data-part-skip>Expand</summary><div>first\n  page   text</div></details></li>"
        "<li><div><b>Title B</b></div><div>second<br>line</div></li>"
        "</ol>"
    )
    assert ep.html_parts(html)["texts"]["sources"] == "3. Title A\nfirst page text\n\n4. Title B\nsecond\nline"


def test_html_parts_leave_out_skipped_elements_and_list_items():
    html = '<div data-part="p"><p>kept</p><p data-part-skip>gone</p><ul><li>a</li><li data-part-skip>x</li></ul></div>'
    assert ep.html_parts(html)["texts"]["p"] == "kept\n\n- a"


def test_text_of_still_reads_skipped_elements():
    assert ep.text_of('<div data-part="p">a <span data-part-skip>b</span></div>') == "a b"


def test_preview_text_is_one_line():
    assert ep.preview_text({"q": "one\n\ntwo"}, "q", "") == "one two"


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
    assert ep.config({}) == {"parts": [], "id_field": None, "example_label": "example", "preview_part": None}
    assert ep.config(None)["example_label"] == "example"


def test_config_reads_the_keys():
    out = ep.config({"parts": ["a", "b"], "id_field": "id", "example_label": "item", "preview_part": "b"})
    assert out == {"parts": ["a", "b"], "id_field": "id", "example_label": "item", "preview_part": "b"}


@pytest.mark.parametrize(
    "cfg, key",
    [
        ({"parts": "a"}, "parts"),
        ({"parts": [1]}, "parts"),
        ({"id_field": 3}, "id_field"),
        ({"example_label": ""}, "example_label"),
        ({"preview_part": 3}, "preview_part"),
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
    assert out == {"parts": [], "id_field": None, "example_label": "item", "preview_part": None}
    assert len(warnings) == 2


def test_preview_part_is_read_by_classes_without_part_fields():
    warnings = []
    out = ep.config({"preview_part": " Intro "}, warnings, has_fields=False)
    assert out["preview_part"] == "Intro" and warnings == []


def test_preview_text_prefers_the_named_part_then_the_first_then_the_input():
    texts = {"a": "first", "b": "second"}
    assert ep.preview_text(texts, "b", "input") == "second"
    assert ep.preview_text(texts, "gone", "input") == "first"
    assert ep.preview_text(texts, None, "input") == "first"
    assert ep.preview_text({}, "b", "  some   input ") == "some input"
    assert ep.preview_text({"a": ""}, None, "") == ""
    assert ep.preview_text({}, None, "x" * 1000, limit=10) == "x" * 10


def test_old_marker_name_is_not_in_the_code():
    old = "question" + "-id"
    root = Path(ep.__file__).parent
    offenders = [str(p) for p in root.rglob("*") if p.suffix in (".py", ".js", ".html") and old in p.read_text()]
    assert offenders == []


# -- the Dataset methods

import json
import logging

from factgenie.datasets import basic
from factgenie.datasets import dataset as dataset_module


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(dataset_module, "INPUT_DIR", tmp_path)
    return tmp_path


def write_html(data_dir, name, split, ids):
    folder = data_dir / name / split
    folder.mkdir(parents=True)
    for i, example_id in enumerate(ids):
        marker = f'<meta name="example-id" content="{example_id}">' if example_id else ""
        (folder / f"{i}.html").write_text(
            f"<html><head>{marker}</head><body><div data-part='A'>t{i}</div></body></html>"
        )


def test_find_example_by_id_in_html_splits(data_dir):
    write_html(data_dir, "d", "train", ["a", "b", None])
    write_html(data_dir, "d", "dev", ["c", "b"])
    data = basic.HTMLDataset("d", splits=["train", "dev"])
    assert data.find_example_by_id("train", "b") == 1
    assert data.find_example_by_id("dev", "b") == 1
    assert data.find_example_by_id("dev", "c") == 0
    assert data.find_example_by_id("dev", "a") is None
    assert data.find_example_by_id("test", "a") is None
    assert data.find_example_by_id("dev", None) is None


def test_find_example_by_id_first_of_a_repeated_id_wins(data_dir):
    write_html(data_dir, "d", "train", ["x", "x"])
    assert basic.HTMLDataset("d", splits=["train"]).find_example_by_id("train", "x") == 0


def test_find_example_by_id_in_a_json_dataset(data_dir):
    (data_dir / "j").mkdir()
    (data_dir / "j" / "train.json").write_text(json.dumps([{"key": 10, "a": "x"}, {"key": 11, "a": "y"}]))
    data = basic.JSONDataset("j", splits=["train"], id_field="key", parts=["a"])
    assert data.find_example_by_id("train", "11") == 1
    assert data.find_example_by_id("train", 11) == 1
    assert data.get_parts(data.get_example("train", 0)) == {"id": "10", "texts": {"a": "x"}}


def test_csv_dataset_numeric_id(data_dir):
    (data_dir / "c").mkdir()
    (data_dir / "c" / "train.csv").write_text("key,a\n5,x\n6,\n")
    data = basic.CSVDataset("c", splits=["train"], id_field="key", parts=["a"])
    assert data.find_example_by_id("train", "6") == 1
    assert data.get_parts(data.get_example("train", 1)) == {"id": "6", "texts": {}}


def test_jsonl_dataset_parts(data_dir):
    (data_dir / "l").mkdir()
    (data_dir / "l" / "train.jsonl").write_text('{"k": "u1", "a": "x"}\n')
    data = basic.JSONLDataset("l", splits=["train"], id_field="k", parts=["a"])
    assert data.get_parts(data.get_example("train", 0)) == {"id": "u1", "texts": {"a": "x"}}


def test_plain_text_dataset_has_no_parts(data_dir):
    (data_dir / "p").mkdir()
    (data_dir / "p" / "train.txt").write_text("one\ntwo\n")
    data = basic.PlainTextDataset("p", splits=["train"], parts=["a"], id_field="k")
    assert data.get_parts("one") == {"id": None, "texts": {}}
    assert data.find_example_by_id("train", "one") is None


def test_part_keys_on_an_html_dataset_are_ignored_with_a_warning(data_dir, caplog):
    write_html(data_dir, "d", "train", ["a"])
    with caplog.at_level(logging.WARNING, logger="factgenie"):
        data = basic.HTMLDataset("d", splits=["train"], parts=["A"])
    assert data.part_config["parts"] == []
    assert "parts: ignored" in caplog.text


def test_html_parts_tolerates_control_characters():
    html = '<html><head><meta name="example-id" content="a1"></head><body><div data-part="p">x\x0by\x00z</div></body></html>'
    parts = ep.html_parts(html)
    assert parts["id"] == "a1"
    assert parts["texts"] == {"p": "x y z"}
    assert ep.text_of("a\x1fb") == "a b"


def test_part_names_of_an_html_dataset_in_order_of_appearance(data_dir):
    folder = data_dir / "h" / "train"
    folder.mkdir(parents=True)
    (folder / "0.html").write_text("<div data-part='question'>q</div>")
    (folder / "1.html").write_text("<div data-part='sources'>s</div><div data-part='question'>q</div>")
    (data_dir / "h" / "dev").mkdir()
    (data_dir / "h" / "dev" / "0.html").write_text("<div data-part='notes'>n</div>")
    data = basic.HTMLDataset("h", splits=["train", "dev"])
    assert data.get_part_names() == ["question", "sources", "notes"]


def test_part_names_of_field_and_part_less_datasets(data_dir):
    (data_dir / "l").mkdir()
    (data_dir / "l" / "train.jsonl").write_text('{"a": "x"}\n')
    assert basic.JSONLDataset("l", splits=["train"], parts=["a", "b"]).get_part_names() == ["a", "b"]
    (data_dir / "p").mkdir()
    (data_dir / "p" / "train.txt").write_text("one\n")
    assert basic.PlainTextDataset("p", splits=["train"]).get_part_names() == []
