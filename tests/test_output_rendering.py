"""The rendering keys of datasets and campaigns (feature: Markdown and citation rendering)."""

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from factgenie import campaign_config as cc
from factgenie import workflows


def test_dataset_rendering_defaults():
    assert cc.dataset_rendering({}) == {"output_format": "plain"}
    assert cc.dataset_rendering(None) == {"output_format": "plain"}
    assert cc.dataset_rendering({"output_format": None}) == {"output_format": "plain"}


def test_dataset_rendering_known_values():
    assert cc.dataset_rendering({"output_format": "markdown"}) == {"output_format": "markdown"}


def test_dataset_rendering_unknown_value_warns_and_falls_back():
    warnings = []
    assert cc.dataset_rendering({"output_format": "html"}, warnings) == {"output_format": "plain"}
    assert len(warnings) == 1 and warnings[0].startswith("output_format:")
    # without a list the fallback is the same and nothing is raised
    assert cc.dataset_rendering({"output_format": "html"}) == {"output_format": "plain"}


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
    assert overview["plain"]["output_format"] == "plain"
    assert overview["typo"]["output_format"] == "plain"
    assert overview["md"]["example_count"] == {"test": 3}
    assert any("typo" in record.getMessage() and "output_format" in record.getMessage() for record in caplog.records)


EXAMPLE_YAML = Path(cc.__file__).parent / "config" / "crowdsourcing" / "example.yaml"
RENDERING_KEYS = ("output_format", "annotation_view", "view_switch")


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
        "annotation_view": "rendered",
        "view_switch": "readonly",
    }
    good = {"output_format": "markdown", "annotation_view": "raw", "view_switch": "full"}
    out = cc.normalize({**_stored(), **good}, "crowdsourcing")
    assert {key: out[key] for key in RENDERING_KEYS} == good


def test_rendering_rows_refuse_other_values():
    with pytest.raises(cc.ConfigError) as e:
        cc.normalize(
            {**_stored(), "output_format": "html", "annotation_view": "both", "view_switch": "on"}, "crowdsourcing"
        )
    assert sorted(p.split(":")[0] for p in e.value.problems) == ["annotation_view", "output_format", "view_switch"]


def test_rendering_form_fields():
    form = {"outputFormat": "markdown", "annotationView": "raw", "viewSwitch": "off"}
    out = cc.from_form(form, "crowdsourcing", base=_stored())
    assert {key: out[key] for key in RENDERING_KEYS} == {
        "output_format": "markdown",
        "annotation_view": "raw",
        "view_switch": "off",
    }


def test_rendering_keys_survive_a_form_without_them():
    base = {**_stored(), "output_format": "markdown"}
    assert cc.from_form({}, "crowdsourcing", base=base)["output_format"] == "markdown"


def _stored():
    return {"service": "local", "sort_order": "keep-all"}
