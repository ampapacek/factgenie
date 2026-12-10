"""LLM campaigns choose which named input parts the model sees: `{data}` and `{parts[<name>]}` in the prompt."""

import litellm
import pytest

import factgenie.workflows as workflows
from factgenie import example_parts, llm_runs
from factgenie.campaign import CampaignMode
from factgenie.prompting import transforms as t
from factgenie.prompting.model_apis import MockingAPI
from factgenie.prompting.strategies.base import (
    MissingRequirementException,
    SequentialStrategy,
)
from factgenie.prompting.strategies.gen_default import GenerationStrategy

PAGE = """<html><body>
<div data-part="question"><h2>Question</h2><p>Who  built the bridge?</p></div>
<div data-part="sources"><ul><li>Source one.</li><li>Source two.</li></ul></div>
</body></html>"""
TEXTS = example_parts.html_parts(PAGE)["texts"]


class EchoAPI(MockingAPI):
    """Answers with the messages it got, without a model call (litellm's mock response)."""

    def call_model_once(self, messages, model_service, prompt_strat_kwargs):
        return litellm.completion(model="gemini/gemini-2.0-flash", mock_response=self.mocking_reponse(messages))


# -----------------
# {data} and parts
# -----------------


def test_all_parts_by_default():
    data, parts = example_parts.prompt_input(PAGE, TEXTS)
    assert data == "## question\n\nQuestion\n\nWho built the bridge?\n\n## sources\n\n- Source one.\n- Source two."
    assert parts == {"question": "Question\n\nWho built the bridge?", "sources": "- Source one.\n- Source two."}


def test_chosen_parts_keep_document_order():
    data, parts = example_parts.prompt_input(PAGE, TEXTS, ["question"])
    assert data == "## question\n\nQuestion\n\nWho built the bridge?"
    assert "Source" not in data
    # one part's text stays available whatever `input_parts` says
    assert parts["sources"] == "- Source one.\n- Source two."

    data, _ = example_parts.prompt_input(PAGE, TEXTS, ["sources", "question"])
    assert data.index("## question") < data.index("## sources")


def test_without_parts_data_is_the_example_as_it_is():
    example = {"table": [1, 2]}
    assert example_parts.prompt_input(example, {}, None) == (example, {})
    # `input_parts` does not change a dataset without parts
    assert example_parts.prompt_input("<p>raw</p>", {}, ["question"]) == ("<p>raw</p>", {})


def test_a_chosen_part_the_example_lacks_is_left_out():
    data, _ = example_parts.prompt_input(PAGE, TEXTS, ["question", "notes"])
    assert data == "## question\n\nQuestion\n\nWho built the bridge?"


def test_an_example_with_none_of_the_chosen_parts_is_an_error():
    with pytest.raises(ValueError, match="'notes'"):
        example_parts.prompt_input(PAGE, TEXTS, ["notes"])


# -----------------
# The prompt requirement: {data} or {parts[...]}
# -----------------


class PromptStrategy(SequentialStrategy):
    def __init__(self, config, mode, template):
        self.template = template
        super().__init__(config, mode)

    def get_transform_sequence(self):
        output = "output" if self.mode == CampaignMode.LLM_GEN else "annotations"
        return [t.ApplyTemplate(self.template, "prompt"), t.AskPrompt("prompt", output)]


@pytest.mark.parametrize("mode", [CampaignMode.LLM_GEN, CampaignMode.LLM_EVAL])
def test_a_parts_placeholder_satisfies_the_prompt_requirement(mode):
    PromptStrategy({}, mode, "Answer {parts[question]}.")
    with pytest.raises(MissingRequirementException):
        PromptStrategy({}, mode, "Answer {part[question]}.")


def test_a_part_placeholder_is_filled_and_an_unknown_part_fails():
    strategy = PromptStrategy({}, CampaignMode.LLM_GEN, "Q: {parts[question]}")
    result = strategy.get_output(EchoAPI(), "d", parts={"question": "Why?"})
    assert result["output"] == "MOCK: <user: Q: Why?>"
    with pytest.raises(KeyError):
        strategy.get_output(EchoAPI(), "d", parts={"sources": "S"})
    # a dataset without parts gives no parts: the placeholder fails instead of staying in the prompt
    with pytest.raises(KeyError):
        strategy.get_output(EchoAPI(), "d")


# -----------------
# _process_example: the prompt sent for an HTML dataset with parts
# -----------------


class HTMLLikeDataset:
    def __init__(self, examples):
        self.examples = examples

    def get_example(self, split, idx):
        return self.examples[idx]

    def get_parts(self, example):
        return example_parts.html_parts(example)


class StrategyModel:
    def __init__(self, template):
        self.strategy = GenerationStrategy({"prompt_template": template}, CampaignMode.LLM_GEN)

    def generate_output(self, data, text=None, **extra):
        return self.strategy.get_output(EchoAPI(), data, text, **extra)


def prompt_sent(template, config, examples=(PAGE,)):
    row = {"dataset": "ds", "split": "test", "example_idx": 0}
    datasets = {"ds": HTMLLikeDataset(list(examples))}
    res = llm_runs._process_example(None, CampaignMode.LLM_GEN, "c", row, datasets, StrategyModel(template), config)
    return res["metadata"]["prompt"]


def test_process_example_sends_only_the_chosen_parts():
    prompt = prompt_sent("Input:\n{data}", {"input_parts": ["question"]})
    assert prompt == "Input:\n## question\n\nQuestion\n\nWho built the bridge?"
    assert "Source" not in prompt and "<" not in prompt


def test_process_example_without_input_parts_sends_all_parts_as_text():
    prompt = prompt_sent("{data}", {})
    assert "## question" in prompt and "## sources" in prompt and "<div" not in prompt


def test_process_example_parts_placeholder():
    assert prompt_sent("{parts[sources]}", {"input_parts": ["question"]}) == "- Source one.\n- Source two."
    with pytest.raises(KeyError):
        prompt_sent("{parts[notes]}", {})


def test_process_example_dataset_without_parts_is_unchanged():
    assert prompt_sent("{data}", {"input_parts": ["question"]}, ["<p>raw html</p>"]) == "<p>raw html</p>"


def test_process_example_llm_eval_gets_the_parts(monkeypatch):
    monkeypatch.setattr(workflows, "get_output_for_setup", lambda *a, **k: {"output": "The text."})
    seen = {}

    class Model:
        def generate_output(self, data, text=None, **extra):
            seen.update(data=data, text=text, **extra)
            return {"annotations": []}

    row = {"dataset": "ds", "split": "test", "example_idx": 0, "setup_id": "s"}
    datasets = {"ds": HTMLLikeDataset([PAGE])}
    llm_runs._process_example(None, CampaignMode.LLM_EVAL, "c", row, datasets, Model(), {"input_parts": ["sources"]})
    assert seen["data"] == "## sources\n\n- Source one.\n- Source two."
    assert seen["text"] == "The text."
    assert set(seen["parts"]) == {"question", "sources"}
