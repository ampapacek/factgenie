import json

import pytest
from pydantic import BaseModel

from factgenie.prompting.span_matching import locate
from factgenie.prompting.transforms import ParseAnnotations

TEXT = "The café serves crème brûlée. The Café is near the old bridge."

# (text, quote, occurrence, granularity, mode, expected (start, end, how) or None)
CASES = [
    # exact: case-insensitive
    (TEXT, "the old bridge", None, "words", "fuzzy", (47, 61, "exact")),
    (TEXT, "THE OLD BRIDGE", None, "words", "exact", (47, 61, "exact")),
    # exact: second occurrence, and an invalid index falling back to the first
    ("a cat and a cat", "cat", 1, "words", "exact", (12, 15, "exact")),
    ("a cat and a cat", "cat", 7, "words", "exact", (2, 5, "exact")),
    # word boundaries in word mode, none in character mode
    ("concatenate", "cat", None, "words", "exact", None),
    ("concatenate", "cat", None, "characters", "exact", (3, 6, "exact")),
    # diacritics: exact needs them, normalized does not
    (TEXT, "creme brulee", None, "words", "exact", None),
    (TEXT, "creme brulee", None, "words", "normalized", (16, 28, "normalized")),
    (TEXT, "cafe", 1, "words", "normalized", (34, 38, "normalized")),
    # normalized: punctuation and whitespace runs
    ("Grüße,  liebe   Freunde!", "grusse liebe freunde", None, "words", "normalized", (0, 23, "normalized")),
    # normalized match must not cut a word
    ("the bridges were old", "bridge", None, "words", "normalized", None),
    # mode caps the step
    ("the quick brown fox jumps", "the quik brown fox jumps", None, "words", "normalized", None),
    # fuzzy: a typo in a long quote
    ("the quick brown fox jumps", "the quik brown fox jumps", None, "words", "fuzzy", (0, 25, "fuzzy")),
    # fuzzy: two equally good candidates, no match; occurrence resolves it
    ("a purple elephant sat. a purple elephent sat.", "a purple elephxnt sat.", None, "words", "fuzzy", None),
    ("a purple elephant sat. a purple elephent sat.", "a purple elephxnt sat.", 1, "words", "fuzzy", (23, 44, "fuzzy")),
    # fuzzy: short quotes (under 12 characters) never match fuzzily
    ("the quick fox", "quik fox", None, "words", "fuzzy", None),
    # not found at all, empty quote
    (TEXT, "nothing like this", None, "words", "fuzzy", None),
    (TEXT, "  ", None, "words", "fuzzy", None),
]


@pytest.mark.parametrize("text,quote,occurrence,granularity,mode,expected", CASES)
def test_locate(text, quote, occurrence, granularity, mode, expected):
    match = locate(text, quote, occurrence=occurrence, granularity=granularity, mode=mode)
    if expected is None:
        assert match is None
    else:
        assert (match.start, match.end, match.how) == expected


def test_unknown_mode():
    with pytest.raises(ValueError):
        locate("text", "text", mode="loose")


def test_result_offsets_point_into_original_text():
    text = "Grüße,  liebe   Freunde!"
    match = locate(text, "liebe freunde", mode="normalized")
    assert text[match.start : match.end] == "liebe   Freunde"


class _Annotation(BaseModel):
    text: str
    reason: str
    annotation_type: int


class _Output(BaseModel):
    annotations: list[_Annotation]


def _parse(text, quote, **kwargs):
    transform = ParseAnnotations("raw", "out", [{"name": "Error"}], True, _Output, "words", **kwargs)
    raw = json.dumps({"annotations": [{"text": quote, "reason": "r", "annotation_type": 0}]})
    return transform.parse_annotations({"raw": raw, "text": text}, None)


def test_parse_annotations_default_is_exact():
    text = "The café serves crème brûlée."
    found = _parse(text, "Crème Brûlée")
    assert [(a["start"], a["text"]) for a in found] == [(16, text[16:28])]
    assert _parse(text, "creme brulee") == []
    found = _parse(text, "creme brulee", span_matching="normalized")
    assert [a["start"] for a in found] == [16]


def _parse_spans(text, quotes, overlap_allowed):
    transform = ParseAnnotations("raw", "out", [{"name": "Error"}], overlap_allowed, _Output, "words")
    raw = json.dumps({"annotations": [{"text": q, "reason": "r", "annotation_type": 0} for q in quotes]})
    return [a["text"] for a in transform.parse_annotations({"raw": raw, "text": text}, None)]


def test_overlapping_span_is_dropped_when_overlap_is_not_allowed():
    text = "one two three four five"
    quotes = ["two three", "three four", "one", "four five"]
    # the first span of the answer wins; touching spans do not overlap
    assert _parse_spans(text, quotes, False) == ["two three", "one", "four five"]
    assert _parse_spans(text, quotes, True) == quotes
