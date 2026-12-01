"""The values typed in the edit dialog of an LLM campaign get their types guessed (parse_campaign_config)."""

import pytest

from factgenie.llm_campaign import parse_campaign_config


@pytest.mark.parametrize(
    "text, expected",
    [("false", False), ("False", False), (" FALSE ", False), ("true", True), ("True", True), ("TRUE", True)],
)
def test_true_and_false_in_any_case_are_booleans(text, expected):
    assert parse_campaign_config({"annotation_overlap_allowed": text}) == {"annotation_overlap_allowed": expected}


@pytest.mark.parametrize(
    "text, expected",
    [
        ("3", 3),
        ("0.5", 0.5),
        ("None", None),
        ("[1, 2]", [1, 2]),
        ("{'temperature': 0}", {"temperature": 0}),
        ("gpt-4o", "gpt-4o"),
        ("Is it true?", "Is it true?"),
        ("null", "null"),
        ("", ""),
    ],
)
def test_other_values_are_guessed_as_before(text, expected):
    assert parse_campaign_config({"key": text}) == {"key": expected}


def test_values_that_are_not_text_are_kept():
    assert parse_campaign_config({"a": False, "b": 2}) == {"a": False, "b": 2}
