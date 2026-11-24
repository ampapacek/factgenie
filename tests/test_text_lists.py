"""Text lists: the config key (M1), the record (M2), serving a record to the form, querying and Analyze."""

import copy

import pytest
from test_campaign_config import stored_c, stored_e

from factgenie import annotation_record as ar
from factgenie.campaign_config import ConfigError, from_form, llm_subset, normalize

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


# -----------------
# M2: the record
# -----------------

CONFIG = normalize(
    stored_c(
        text_lists=[
            copy.deepcopy(STORED_LIST),
            {
                "label": "Sources",
                "max_items": 2,
                "required": True,
                "empty_confirmation": True,
                "choice_groups": [{"label": "Kind", "options": ["Web", "Book"], "multiple": True}],
            },
        ],
        skip={"label": "Skip", "reason": False},
    ),
    "crowdsourcing",
)


def entry(text_lists, **changes):
    return {
        "annotations": [],
        "flags": [],
        "options": [],
        "sliders": [],
        "textFields": [],
        "textLists": text_lists,
        **changes,
    }


def item(text, id=None, **choices):
    out = {"text": text, "choices": [{"label": label, "values": values} for label, values in choices.items()]}
    if id is not None:
        out["id"] = id
    return out


def build(text_lists, **changes):
    problems = []
    record = ar.from_submission(entry(text_lists, **changes), "out", CONFIG, problems)
    return record, problems


def test_items_are_kept_blank_rows_dropped_ids_kept_and_filled():
    sent = [
        {
            "label": "What is missing",
            "empty_confirmed": False,
            "items": [item("  Opening hours ", id="given"), item("   "), item("Price")],
        },
        {"label": "Sources", "empty_confirmed": True, "items": []},
    ]
    record, problems = build(sent)
    assert problems == []
    missing, sources = record["text_lists"]
    assert [i["text"] for i in missing["items"]] == ["Opening hours", "Price"]
    assert missing["items"][0]["id"] == "given"
    new_id = missing["items"][1]["id"]
    assert isinstance(new_id, str) and len(new_id) == 32 and new_id != "given"
    # one choice entry per configured group, in config order
    assert missing["items"][1]["choices"] == [{"label": "Top 10", "values": []}]
    assert sources == {"label": "Sources", "empty_confirmed": True, "items": []}


def test_lists_are_stored_in_config_order_and_unsent_lists_are_empty():
    record, _ = build([{"label": "Sources", "items": [item("A web page", Kind=["Web"])]}])
    assert [t["label"] for t in record["text_lists"]] == ["What is missing", "Sources"]
    assert record["text_lists"][0] == {"label": "What is missing", "empty_confirmed": False, "items": []}


def test_choices_are_ordered_by_the_config():
    config = normalize(
        stored_c(text_lists=[{"label": "L", "choice_groups": [group(label="A"), group(label="B")]}]), "crowdsourcing"
    )
    record = ar.from_submission(entry([{"label": "L", "items": [item("x", B=["A"], A=["B"])]}]), "o", config)
    assert record["text_lists"][0]["items"][0]["choices"] == [
        {"label": "A", "values": ["B"]},
        {"label": "B", "values": ["A"]},
    ]


def test_a_campaign_without_lists_stores_an_empty_list():
    record = ar.from_submission(entry(None), "out", stored_c())
    assert record["text_lists"] == []


@pytest.mark.parametrize(
    "sent, problem",
    [
        ([{"label": "Unknown", "items": [item("x")]}], "textLists['Unknown']: unknown list"),
        (
            [{"label": "Sources", "items": [item("a"), item("b"), item("c")]}],
            "textLists['Sources']: 3 items, at most 2 allowed",
        ),
        ([{"label": "Sources", "items": []}], "textLists['Sources']: required, no item and no confirmation"),
        (
            [{"label": "What is missing", "empty_confirmed": True, "items": [item("x")]}],
            "textLists['What is missing']: confirmed as empty, but has items",
        ),
        (
            [{"label": "What is missing", "items": [item("x", **{"Top 10": ["Maybe"]})]}],
            "textLists['What is missing'].items[0].choices['Top 10']: 'Maybe' is not an option",
        ),
        (
            [{"label": "What is missing", "items": [item("x", **{"Top 10": ["Yes", "No"]})]}],
            "textLists['What is missing'].items[0].choices['Top 10']: more than one value",
        ),
        (
            [{"label": "What is missing", "items": [item("x", Colour=["red"])]}],
            "textLists['What is missing'].items[0].choices['Colour']: unknown choice group",
        ),
        (
            [{"label": "What is missing", "items": [item("x", id="same"), item("y", id="same")]}],
            "textLists['What is missing'].items[1].id: 'same' is used twice",
        ),
    ],
)
def test_rule_breaks_are_problems_and_saved_as_sent(sent, problem):
    if not any(t["label"] == "Sources" for t in sent):
        sent = sent + [{"label": "Sources", "empty_confirmed": True}]
    record, problems = build(sent)
    assert len(problems) == 1 and problems[0].startswith(problem), problems
    saved = [i["text"] for _, i in ar.list_items(record)]
    assert saved == [i["text"] for t in sent for i in t.get("items", [])]


def test_skip_drops_lists_and_says_so():
    sent = [
        {"label": "What is missing", "items": [item("a"), item("b")]},
        {"label": "Sources", "empty_confirmed": True},
    ]
    record, problems = build(sent, skipped=True)
    assert record["skipped"] is True and record["text_lists"] == []
    assert problems == ["skipped: the entry has content, dropped: 2 list items, 1 list confirmation"]


def test_state_counts_items_and_confirmations():
    def record(text_lists):
        return {"annotations": [], "flags": [], "text_fields": [], "text_lists": text_lists}

    assert ar.state(record([{"label": "L", "empty_confirmed": False, "items": [{"id": "1", "text": "x"}]}])) == ar.DONE
    assert ar.state(record([{"label": "L", "empty_confirmed": True, "items": []}])) == ar.DONE
    assert ar.state(record([{"label": "L", "empty_confirmed": False, "items": []}])) == ar.EMPTY
    assert ar.state(record([{"label": "L", "empty_confirmed": False, "items": [{"text": " "}]}])) == ar.EMPTY
    assert ar.state({"annotations": []}) == ar.EMPTY


def test_list_items_walks_every_list():
    record = {
        "text_lists": [
            {"label": "A", "items": [{"id": "1", "text": "one"}, {"id": "2", "text": ""}]},
            {"label": "B", "items": [{"id": "3", "text": "three"}]},
            "broken",
        ]
    }
    assert [(label, i["id"]) for label, i in ar.list_items(record)] == [("A", "1"), ("B", "3")]


def test_a_stored_record_saves_back_identically():
    # a record in the stored format (with diacritics), sent back by the page unchanged
    stored = [
        {
            "label": "What is missing",
            "empty_confirmed": False,
            "items": [
                {"id": "a1", "text": "Otevírací doba knihovny", "choices": [{"label": "Top 10", "values": ["Yes"]}]},
                {"id": "a2", "text": "Žádná zmínka o ceně", "choices": [{"label": "Top 10", "values": []}]},
            ],
        },
        {"label": "Sources", "empty_confirmed": True, "items": []},
    ]
    record, problems = build(copy.deepcopy(stored))
    assert problems == [] and record["text_lists"] == stored
