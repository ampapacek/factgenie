"""The rendering keys of datasets and campaigns (feature: Markdown and citation rendering)."""

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from factgenie import campaign_config as cc
from factgenie import workflows

PLAIN = {"output_format": "plain", "citation_display": None}


def test_dataset_rendering_defaults():
    assert cc.dataset_rendering({}) == PLAIN
    assert cc.dataset_rendering(None) == PLAIN
    assert cc.dataset_rendering({"output_format": None, "citation_display": None}) == PLAIN


def test_dataset_rendering_known_values():
    assert cc.dataset_rendering({"output_format": "markdown"}) == {
        "output_format": "markdown",
        "citation_display": None,
    }
    for display in ("superscript", "none"):
        assert cc.dataset_rendering({"citation_display": display}) == {**PLAIN, "citation_display": display}


def test_dataset_rendering_unknown_value_warns_and_falls_back():
    warnings = []
    out = cc.dataset_rendering({"output_format": "html", "citation_display": "footnote"}, warnings)
    assert out == {"output_format": "plain", "citation_display": "superscript"}
    assert [w.split(":")[0] for w in warnings] == ["output_format", "citation_display"]
    # without a list the fallback is the same and nothing is raised
    assert cc.dataset_rendering({"output_format": "html"}) == PLAIN


class _Dataset:
    def get_splits(self):
        return ["test"]

    def get_example_count(self, split):
        return 3


def test_overview_carries_the_rendering_keys(monkeypatch, caplog):
    config = {
        "md": {"class": "basic.PlainTextDataset", "splits": ["test"], "output_format": "markdown"},
        "plain": {"class": "basic.PlainTextDataset", "splits": ["test"]},
        "typo": {"class": "basic.PlainTextDataset", "splits": ["test"], "output_format": "markdwon"},
    }
    monkeypatch.setattr(workflows.utils, "load_dataset_config", lambda: config)
    app = SimpleNamespace(db={"datasets_obj": {name: _Dataset() for name in config}})

    with caplog.at_level(logging.WARNING, logger="factgenie"):
        overview = workflows.get_local_dataset_overview(app)

    assert overview["md"]["output_format"] == "markdown"
    assert overview["md"]["citation_display"] is None
    assert overview["plain"]["output_format"] == "plain"
    assert overview["typo"]["output_format"] == "plain"
    assert overview["md"]["example_count"] == {"test": 3}
    assert any("typo" in record.getMessage() and "output_format" in record.getMessage() for record in caplog.records)


EXAMPLE_YAML = Path(cc.__file__).parent / "config" / "crowdsourcing" / "example.yaml"
RENDERING_KEYS = ("output_format", "citation_display", "annotation_view", "view_switch")


def test_example_yaml_documents_the_rendering_keys():
    text = EXAMPLE_YAML.read_text()
    config = yaml.safe_load(text)
    for key in RENDERING_KEYS:
        assert key in config
        assert f"# {key}:" in text
    assert cc.normalize(config, "crowdsourcing")["output_format"] == "plain"


@pytest.mark.parametrize("key", RENDERING_KEYS)
def test_rendering_rows_are_crowdsourcing_only(key):
    assert cc.KEYS[key].modes == ("crowdsourcing",)


def test_rendering_rows_defaults_and_values():
    config = cc.complete({}, "crowdsourcing")
    assert {key: config[key] for key in RENDERING_KEYS} == {
        "output_format": "plain",
        "citation_display": None,
        "annotation_view": "rendered",
        "view_switch": "readonly",
    }
    good = {"output_format": "markdown", "citation_display": "none", "annotation_view": "raw", "view_switch": "full"}
    out = cc.normalize({**_stored(), **good}, "crowdsourcing")
    assert {key: out[key] for key in RENDERING_KEYS} == good


def test_rendering_rows_refuse_other_values():
    with pytest.raises(cc.ConfigError) as e:
        cc.normalize(
            {**_stored(), "output_format": "html", "annotation_view": "both", "view_switch": "on"}, "crowdsourcing"
        )
    assert sorted(p.split(":")[0] for p in e.value.problems) == ["annotation_view", "output_format", "view_switch"]
    with pytest.raises(cc.ConfigError) as e:
        cc.normalize({**_stored(), "citation_display": "footnote"}, "crowdsourcing")
    assert e.value.problems == ["citation_display: must be one of superscript, none or null ('footnote')"]


def test_rendering_form_fields():
    form = {"outputFormat": "markdown", "citationDisplay": "superscript", "annotationView": "raw", "viewSwitch": "off"}
    out = cc.from_form(form, "crowdsourcing", base=_stored())
    assert {key: out[key] for key in RENDERING_KEYS} == {
        "output_format": "markdown",
        "citation_display": "superscript",
        "annotation_view": "raw",
        "view_switch": "off",
    }
    # the empty choice of the select is null, also over a value of the loaded file
    base = {**_stored(), "citation_display": "none"}
    assert cc.from_form({"citationDisplay": ""}, "crowdsourcing", base=base)["citation_display"] is None


def test_rendering_keys_survive_a_form_without_them():
    base = {**_stored(), "output_format": "markdown"}
    assert cc.from_form({}, "crowdsourcing", base=base)["output_format"] == "markdown"


def _stored():
    return {"service": "local", "sort_order": "keep-all", "flags": ["Anything wrong?"]}


def test_annotation_record_carries_the_campaign_rendering_keys():
    metadata = {
        "id": "c1",
        "config": {"annotation_span_categories": [], "output_format": "markdown", "citation_display": "superscript"},
    }
    line = {"dataset": "d", "split": "test", "setup_id": "s", "example_idx": 0}
    record = workflows.create_annotation_example_record(line, "f.jsonl", metadata)
    assert record["output_format"] == "markdown"
    assert record["citation_display"] == "superscript"
    llm = workflows.create_annotation_example_record(
        line, "f.jsonl", {"id": "c2", "config": {"annotation_span_categories": []}}
    )
    assert llm["output_format"] is None and llm["citation_display"] is None
