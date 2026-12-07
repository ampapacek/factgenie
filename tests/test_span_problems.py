"""Spans dropped while parsing an LLM answer are listed as `span_problems` in the record metadata."""

import json

import litellm
import pytest
from pydantic import BaseModel

from factgenie.campaign import CampaignMode
from factgenie.prompting.model_apis import MockingAPI
from factgenie.prompting.strategies.eval_default import StructuredAnnotationStrategy
from factgenie.prompting.strategies.eval_raw_output import RawOutputAnnotationStrategy
from factgenie.prompting.strategies.eval_sentence_split import (
    SentenceSplitAnnotationStrategy,
)
from factgenie.prompting.transforms import ParseAnnotations

TEXT = "one two three four five"
STRATEGIES = [StructuredAnnotationStrategy, RawOutputAnnotationStrategy, SentenceSplitAnnotationStrategy]


class _Annotation(BaseModel):
    text: str
    reason: str
    annotation_type: int


class _Output(BaseModel):
    annotations: list[_Annotation]


def answer(*spans):
    return json.dumps(
        {"annotations": [{"text": text, "reason": "r", "annotation_type": category} for text, category in spans]}
    )


def parse(raw, overlap_allowed=False, text=TEXT):
    transform = ParseAnnotations(
        "raw", "out", [{"name": "A"}, {"name": "B"}], overlap_allowed, _Output, "words", span_problems_field="problems"
    )
    [result] = transform([{"raw": raw, "text": text}], None)
    return result["out"], result["problems"]


def test_no_problems_is_an_empty_list():
    spans, problems = parse(answer(("two", 0)))
    assert [s["text"] for s in spans] == ["two"]
    assert problems == []


def test_span_not_found_is_listed():
    spans, problems = parse(answer(("two", 0), ("seven", 0)))
    assert len(spans) == 1
    assert problems == ["span 'seven' not found in the output"]


def test_overlapping_span_is_listed_when_overlap_is_off():
    spans, problems = parse(answer(("two three", 0), ("three four", 0)))
    assert [s["text"] for s in spans] == ["two three"]
    assert problems == ["span 'three four' (8:18) overlaps 'two three' (4:13), dropped"]
    assert parse(answer(("two three", 0), ("three four", 0)), overlap_allowed=True)[1] == []


def test_exact_duplicate_is_dropped_even_when_overlap_is_allowed():
    spans, problems = parse(answer(("two", 0), ("two", 0), ("two", 1)), overlap_allowed=True)
    assert [(s["text"], s["type"]) for s in spans] == [("two", 0), ("two", 1)]
    assert problems == ["duplicate span 'two' dropped"]


def test_unknown_category_is_listed():
    spans, problems = parse(answer(("two", 5)))
    assert spans == []
    assert problems == ["span 'two' has an unknown category 5, dropped"]


@pytest.mark.parametrize(
    "raw, reason",
    [("not json", "it is not valid JSON"), ('{"annotations": 3}', "it does not follow the schema")],
)
def test_unparsable_response_is_listed(raw, reason):
    spans, problems = parse(raw)
    assert spans == []
    assert problems == [f"the response could not be parsed: {reason}"]


def test_field_is_absent_when_not_asked():
    transform = ParseAnnotations("raw", "out", [{"name": "A"}], True, _Output, "words")
    [result] = transform([{"raw": answer(("two", 0)), "text": TEXT}], None)
    assert "problems" not in result and set(result) == {"raw", "text", "out"}


class SequenceAPI(MockingAPI):
    def __init__(self, responses):
        super().__init__()
        self.responses = list(responses)

    def call_model_once(self, messages, model_service, prompt_strat_kwargs):
        return litellm.completion(model="gemini/gemini-2.0-flash", mock_response=self.responses.pop(0))


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_strategies_store_span_problems_in_metadata(strategy):
    config = {
        "annotation_span_categories": [{"name": "A", "color": "#000"}],
        "prompt_template": "Annotate: {text}",
        "extra_args": {"with_reason": True},
    }
    api = SequenceAPI([answer(("two", 0), ("seven", 0))])
    result = strategy(config, CampaignMode.LLM_EVAL).get_output(api, {}, TEXT)
    assert [s["text"] for s in result["annotations"]] == ["two"]
    assert result["metadata"]["span_problems"] == ["span 'seven' not found in the output"]
