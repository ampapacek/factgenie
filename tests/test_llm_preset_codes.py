"""LLM judges attach reason preset codes to spans: output schema, parsing and the three evaluation strategies."""

import json

import litellm
import pytest

from factgenie.annotations import AnnotationModelFactory
from factgenie.campaign import CampaignMode
from factgenie.prompting.model_apis import MockingAPI
from factgenie.prompting.strategies.eval_default import StructuredAnnotationStrategy
from factgenie.prompting.strategies.eval_raw_output import RawOutputAnnotationStrategy
from factgenie.prompting.strategies.eval_sentence_split import SentenceSplitAnnotationStrategy
from factgenie.prompting.transforms import ParseAnnotations

PRESETS = [{"label": "A", "group": "g"}, {"label": "Bee", "code": "B", "group": "g"}, {"label": "C"}]
CATEGORIES = [{"name": "Plain", "color": "#000"}, {"name": "Coded", "color": "#f00", "reason_presets": PRESETS}]
TEXT = "one two three four."
STRATEGIES = [StructuredAnnotationStrategy, RawOutputAnnotationStrategy, SentenceSplitAnnotationStrategy]


def span(text, category, codes=None):
    out = {"text": text, "annotation_type": category, "reason": f"why {text}"}
    if codes is not None:
        out["reason_presets"] = codes
    return out


def answer(*spans):
    return json.dumps({"annotations": list(spans)})


def config(with_reason=True, categories=CATEGORIES):
    return {
        "annotation_span_categories": categories,
        "prompt_template": "Annotate: {text}",
        "extra_args": {"with_reason": with_reason},
    }


class SequenceAPI(MockingAPI):
    def __init__(self, responses):
        super().__init__()
        self.responses = list(responses)

    def call_model_once(self, messages, model_service, prompt_strat_kwargs):
        return litellm.completion(model="gemini/gemini-2.0-flash", mock_response=self.responses.pop(0))


def items_schema(model):
    schema = model.model_json_schema()
    return next(iter(schema["$defs"].values()))


@pytest.mark.parametrize("with_occurence_index", [False, True])
def test_schema_requires_presets_only_when_asked(with_occurence_index):
    asked = AnnotationModelFactory.get_output_model(True, with_occurence_index, with_presets=True)
    assert "reason_presets" in items_schema(asked)["required"]
    for model in (
        AnnotationModelFactory.get_output_model(True, with_occurence_index),
        AnnotationModelFactory.get_output_model(False, with_occurence_index, with_presets=True),
    ):
        assert "reason_presets" not in items_schema(model)["properties"]


def test_answer_without_presets_still_parses():
    model = AnnotationModelFactory.get_output_model(True, with_presets=True)
    parsed = model.model_validate_json(answer(span("one", 1)))
    assert parsed.annotations[0].reason_presets == []


def parse(raw, problems_field="problems"):
    model = AnnotationModelFactory.get_output_model(True, with_presets=True)
    transform = ParseAnnotations("raw", "out", CATEGORIES, True, model, presets_problems_field=problems_field)
    return transform([{"raw": raw, "text": TEXT}], None)[0]


def test_parser_keeps_known_codes_and_reports_the_rest():
    result = parse(
        answer(
            span("one", 1, ["C", "B"]),
            span("two", 1, ["A", "B", "C"]),  # two codes of group g: both dropped, C stays
            span("three", 1, ["X"]),
            span("four", 0, ["A"]),  # a category without presets
            span("one two", 1, []),
        )
    )
    spans = {a["text"]: a for a in result["out"]}
    assert spans["one"]["reason_presets"] == ["B", "C"]
    assert spans["two"]["reason_presets"] == ["C"]
    for text in ("three", "four", "one two"):
        assert "reason_presets" not in spans[text]
    # the reason text is never touched
    assert all(a["reason"] == f"why {a['text']}" for a in result["out"])
    assert result["problems"] == [
        "span 1 (Coded, \"two\"): codes 'A' and 'B' are both in group 'g'; both dropped",
        "span 2 (Coded, \"three\"): code 'X' is not a preset of the category",
        'span 3 (Plain, "four"): the category has no presets',
    ]


def test_parser_problems_field_is_empty_when_all_is_fine_and_absent_when_not_asked():
    assert parse(answer(span("one", 1, ["A"])))["problems"] == []
    assert parse("not json")["problems"] == []
    result = parse(answer(span("one", 1, ["A"])), problems_field=None)
    assert "problems" not in result
    assert result["out"][0]["reason_presets"] == ["A"]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_strategies_ask_codes_only_when_configured(strategy):
    asked = strategy(config(), CampaignMode.LLM_EVAL).get_transform_sequence()
    parser = next(step for step in asked if isinstance(step, ParseAnnotations))
    assert parser.presets_problems_field == "reason_presets_problems"
    assert "reason_presets" in items_schema(parser.output_validation_model)["required"]

    for cfg in (config(with_reason=False), config(categories=[CATEGORIES[0]])):
        sequence = strategy(cfg, CampaignMode.LLM_EVAL).get_transform_sequence()
        parser = next(step for step in sequence if isinstance(step, ParseAnnotations))
        assert parser.presets_problems_field is None
        assert "reason_presets" not in items_schema(parser.output_validation_model)["properties"]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_strategies_store_codes_and_problems(strategy):
    api = SequenceAPI([answer(span("two", 1, ["A", "Y"]))])
    result = strategy(config(), CampaignMode.LLM_EVAL).get_output(api, {}, TEXT)
    assert result["annotations"][0]["reason_presets"] == ["A"]
    assert result["metadata"]["reason_presets_problems"] == [
        "span 0 (Coded, \"two\"): code 'Y' is not a preset of the category"
    ]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_strategies_without_presets_keep_todays_records(strategy):
    api = SequenceAPI([answer(span("two", 0))])
    result = strategy(config(categories=[CATEGORIES[0]]), CampaignMode.LLM_EVAL).get_output(api, {}, TEXT)
    assert "reason_presets" not in result["annotations"][0]
    assert "reason_presets_problems" not in result["metadata"]
