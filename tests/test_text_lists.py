"""Text lists: the config key (M1), the record (M2), serving a record to the form, querying and Analyze."""

import copy

import pytest

from factgenie.campaign_config import ConfigError, from_form, llm_subset, normalize
from tests.test_campaign_config import stored_c, stored_e

# The shape of a stored, normalized list config (as the server's campaigns have it).
STORED_LIST = {
    "label": "What is missing",
    "description": "Write each missing fact as its own item.",
    "placeholder": "Describe the missing fact…",
    "max_items": None,
    "required": False,
    "empty_confirmation": True,
    "empty_label": "Nothing missing",
    "choice_groups": [
        {
            "label": "Top 10",
            "multiple": False,
            "required": False,
            "display": "toggle",
            "default_values": [],
            "options": [{"label": "Yes", "code": "InTop10"}, {"label": "No", "code": "NotInTop10"}],
        }
    ],
}


def problems_of(text_lists):
    with pytest.raises(ConfigError) as e:
        normalize(stored_c(text_lists=text_lists), "crowdsourcing")
    return e.value.problems


# -----------------
# M1: the config key
# -----------------


def test_stored_config_passes_unchanged():
    config = normalize(stored_c(text_lists=[copy.deepcopy(STORED_LIST)]), "crowdsourcing")
    assert config["text_lists"] == [STORED_LIST]


def test_absent_key_defaults_to_empty_list():
    assert normalize(stored_c(), "crowdsourcing")["text_lists"] == []


def test_defaults_are_filled():
    config = normalize(
        stored_c(text_lists=[{"label": "Missing", "choice_groups": [{"label": "Seen", "options": ["Yes", "No"]}]}]),
        "crowdsourcing",
    )
    assert config["text_lists"] == [
        {
            "label": "Missing",
            "description": "",
            "placeholder": "",
            "max_items": None,
            "required": False,
            "empty_confirmation": False,
            "empty_label": "Nothing to add",
            "choice_groups": [
                {
                    "label": "Seen",
                    "multiple": False,
                    "required": False,
                    "display": "choices",
                    "default_values": [],
                    "options": [{"label": "Yes", "code": None}, {"label": "No", "code": None}],
                }
            ],
        }
    ]


def test_form_key_is_taken():
    payload = {"textLists": [{"label": "Missing"}]}
    config = from_form(payload, "crowdsourcing", base=stored_c())
    assert config["text_lists"][0]["label"] == "Missing"
    assert config["text_lists"][0]["empty_label"] == "Nothing to add"


def group(**changes):
    return {"label": "G", "options": ["A", "B"], **changes}


@pytest.mark.parametrize(
    "text_lists, problem",
    [
        ("x", "text_lists: must be a list"),
        ([{}], "text_lists[0].label: required"),
        ([{"label": " "}], "text_lists[0].label: must be a non-empty string"),
        ([{"label": "L"}, {"label": "L"}], "text_lists: list label 'L' is used twice"),
        ([{"label": "L", "max_items": 0}], "text_lists[0].max_items: must be at least 1 (0)"),
        ([{"label": "L", "max_items": "3"}], "text_lists[0].max_items: must be an integer"),
        ([{"label": "L", "required": True}], "text_lists[0]: a required list needs empty_confirmation"),
        ([{"label": "L", "empty_label": ""}], "text_lists[0].empty_label: must be a non-empty string"),
        (
            [{"label": "L", "choice_groups": [group(), group()]}],
            "text_lists[0].choice_groups: label 'G' is used twice",
        ),
        (
            [{"label": "L", "choice_groups": [group(options=[])]}],
            "text_lists[0].choice_groups[0].options: needs at least one option",
        ),
        (
            [{"label": "L", "choice_groups": [{"label": "G"}]}],
            "text_lists[0].choice_groups[0].options: required",
        ),
        (
            [{"label": "L", "choice_groups": [group(options=["A", "A"])]}],
            "text_lists[0].choice_groups[0].options: option label 'A' is used twice",
        ),
        (
            [{"label": "L", "choice_groups": [group(options=[{"label": "A", "code": " "}, "B"])]}],
            "text_lists[0].choice_groups[0].options[0].code: must be a non-empty string or null",
        ),
        (
            [{"label": "L", "choice_groups": [group(options=[3])]}],
            "text_lists[0].choice_groups[0].options[0]: must be a mapping",
        ),
        (
            [{"label": "L", "choice_groups": [group(default_values=["C"])]}],
            "text_lists[0].choice_groups[0].default_values: 'C' is not an option label",
        ),
        (
            [{"label": "L", "choice_groups": [group(default_values=["A", "B"])]}],
            "text_lists[0].choice_groups[0].default_values: a single-select group has at most one default",
        ),
        (
            [{"label": "L", "choice_groups": [group(multiple=True, default_values=["A", "A"])]}],
            "text_lists[0].choice_groups[0].default_values: default 'A' is used twice",
        ),
        (
            [{"label": "L", "choice_groups": [group(display="radio")]}],
            "text_lists[0].choice_groups[0].display: must be one of choices, toggle ('radio')",
        ),
        (
            [{"label": "L", "choice_groups": [group(display="toggle", options=["A", "B", "C"])]}],
            "text_lists[0].choice_groups[0]: a toggle needs exactly two options",
        ),
        (
            [{"label": "L", "choice_groups": [group(display="toggle", multiple=True)]}],
            "text_lists[0].choice_groups[0]: a toggle needs exactly two options",
        ),
        (
            [{"label": "L", "choice_groups": [group(display="toggle", required=True)]}],
            "text_lists[0].choice_groups[0]: a toggle needs exactly two options",
        ),
        (
            [{"label": "L", "choice_groups": [group(display="toggle", default_values=["A"])]}],
            "text_lists[0].choice_groups[0]: a toggle needs exactly two options",
        ),
    ],
)
def test_rule_breaks_are_problems_with_their_path(text_lists, problem):
    problems = problems_of(text_lists)
    assert len(problems) == 1, problems
    assert problems[0].startswith(problem), problems


def test_all_problems_are_collected():
    problems = problems_of([{"label": ""}, {"label": "L", "required": True, "choice_groups": [{"label": "G"}]}])
    assert len(problems) == 3


def test_unknown_inner_key_is_a_warning():
    warnings = []
    normalize(stored_c(text_lists=[{"label": "L", "colour": "red"}]), "crowdsourcing", warnings)
    assert "text_lists[0].colour: unknown key" in warnings


def test_llm_config_with_lists_is_refused():
    with pytest.raises(ConfigError) as e:
        normalize(stored_e(text_lists=[{"label": "L"}]), "llm_eval")
    assert e.value.problems == ["text_lists: LLM evaluation cannot fill text lists yet"]


def test_llm_config_with_empty_lists_is_not_refused():
    warnings = []
    normalize(stored_e(text_lists=[]), "llm_eval", warnings)
    assert warnings == ["text_lists: unknown key"]


def test_llm_subset_leaves_lists_out_with_a_line():
    config = normalize(stored_c(text_lists=[copy.deepcopy(STORED_LIST)]), "crowdsourcing")
    subset, left_out = llm_subset(config)
    assert "text_lists" not in subset
    assert "text_lists: LLM evaluation cannot fill text lists yet" in left_out


def test_llm_subset_says_nothing_about_empty_lists():
    _, left_out = llm_subset(normalize(stored_c(), "crowdsourcing"))
    assert not any(line.startswith("text_lists") for line in left_out)
