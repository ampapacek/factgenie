import pytest

import factgenie.campaign_config as cc
import factgenie.prompting.transforms as t
import factgenie.workflows as workflows
from factgenie import llm_runs
from factgenie.campaign import CampaignMode
from factgenie.llm_campaign import load_additional_context_for_example
from factgenie.prompting.strategies.base import SequentialStrategy

SOURCES = [{"field": "notes", "setup_id": "other", "description": "d"}]
CONFIG = {"additional_context_sources": SOURCES}


@pytest.fixture
def outputs(monkeypatch):
    """Fake output store: {(setup_id, idx): text}."""
    store = {("main", 0): "main text", ("other", 0): "context text"}

    def fake(dataset_id, split, idx, setup_id, app=None, force_reload=False):
        return {"output": store[(setup_id, idx)]} if (setup_id, idx) in store else None

    monkeypatch.setattr(workflows, "get_output_for_setup", fake)
    return store


class CopyPrompt(t.Transform):
    requires_fields = ["prompt"]
    outputs_fields = ["annotations"]

    def __call__(self, current, api):
        return [{**c, "annotations": c["prompt"]} for c in current]


class ContextStrategy(SequentialStrategy):
    def get_transform_sequence(self):
        return [t.ApplyTemplate("{text} | {context[notes]}", "prompt"), CopyPrompt()]


class FakeModel:
    def __init__(self):
        self.kwargs = None

    def generate_output(self, data, text=None, **extra):
        self.kwargs = extra
        return {"annotations": []}


class FakeDataset:
    def get_example(self, split, idx):
        return {"text": "x"}

    def get_parts(self, example):
        return {"id": None, "texts": {}}


def process(model, config, idx=0):
    row = {"dataset": "ds", "split": "test", "example_idx": idx, "setup_id": "main"}
    return llm_runs._process_example(None, CampaignMode.LLM_EVAL, "c", row, {"ds": FakeDataset()}, model, config)


def test_context_reaches_the_template():
    strat = ContextStrategy(CONFIG, CampaignMode.LLM_EVAL)
    result = strat.get_output(None, "d", "t", context={"notes": "extra"})
    assert result["annotations"] == "t | extra"


def test_context_is_loaded_and_passed_to_the_model(outputs):
    model = FakeModel()
    res = process(model, CONFIG)
    assert model.kwargs == {"context": {"notes": "context text"}, "parts": {}}
    assert res["output"] == "main text"


def test_missing_context_output_is_empty(outputs):
    outputs[("main", 1)] = "other main"
    model = FakeModel()
    res = process(model, CONFIG, idx=1)
    assert model.kwargs["context"] == {"notes": ""}
    assert res["output"] == "other main"


@pytest.mark.parametrize("config", [{}, {"additional_context_sources": []}, None])
def test_nothing_changes_without_the_key(outputs, config):
    model = FakeModel()
    process(model, config)
    assert model.kwargs == {"parts": {}}
    assert load_additional_context_for_example(None, "ds", "test", 0, config) == {}


def test_config_accepts_a_good_list():
    config = {"additional_context_sources": SOURCES + [{"field": "b", "setup_id": "s"}]}
    assert cc.KEYS["additional_context_sources"].default == []
    problems = _problems(config)
    assert not [p for p in problems if "additional_context_sources" in p]


@pytest.mark.parametrize(
    "bad",
    ["text", ["x"], [{"field": "a"}], [{"field": "", "setup_id": "s"}], [{"field": "a", "setup_id": 3}]],
)
def test_config_refuses_a_bad_shape(bad):
    assert any("additional_context_sources" in p for p in _problems({"additional_context_sources": bad}))


def _problems(extra):
    base = {
        "api_provider": "openai",
        "model": "m",
        "prompt_template": "{data} {text}",
        "annotation_span_categories": [{"name": "a", "color": "#ffffff", "description": "d"}],
    }
    try:
        cc.normalize({**base, **extra}, cc.LLM_EVAL)
    except cc.ConfigError as e:
        return e.problems
    return []
