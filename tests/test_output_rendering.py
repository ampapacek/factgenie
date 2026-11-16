"""The rendering keys of datasets and campaigns (feature: Markdown and citation rendering)."""

import logging
from types import SimpleNamespace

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
