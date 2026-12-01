import json

import pandas as pd
import pytest

from factgenie import querying
from factgenie.annotation_tables import SPAN_COLUMNS, SUBMISSION_COLUMNS, Tables, join
from factgenie.querying import Scope

CATEGORIES = [{"name": "Incorrect"}, {"name": "Unclear"}]

OUTPUTS = [
    ("test", "rag", 0, "Alpha answer with castle detail"),
    ("test", "rag", 1, "Beta answer about tram lines"),
    ("test", "plain", 1, "Second setup answer"),
    ("dev", "rag", 2, "Dev answer"),
]

INPUTS = {
    ("test", 0): {
        "text": "Who built the castle? Archive record mentions the founder.",
        "parts": {"Question": "Who built the castle?", "Sources": "Archive record mentions the founder."},
    },
    ("test", 1): {"text": "How do trams run in the city?", "parts": {"Question": "How do trams run in the city?"}},
    ("dev", 2): {"text": "Question about river culture", "parts": {}},
}

# the real IDs live only in the tables (as M6 has them); the matcher must never return them
REAL_IDS = {"a1": "alice.real", "a2": "bob.real", "a3": "Zoë.real"}


def submission(example_idx, key, setup_id="rag", split="test", state="done", spans=(), sliders=(), **extra):
    row = {column: None for column in SUBMISSION_COLUMNS}
    row.update(
        campaign_id="camp",
        kind="human",
        dataset="demo",
        split=split,
        setup_id=setup_id,
        example_idx=example_idx,
        annotator_group=int(key[1:]),
        annotator_key=key,
        annotator_id=REAL_IDS[key],
        state=state,
        span_count=len(spans),
        annotations=[],
        flags=[],
        options=[],
        sliders=list(sliders),
        text_fields=[],
        text_lists=[],
    )
    row.update(extra)
    return row


def span(example_idx, key, category_idx, start, text, reason, setup_id="rag"):
    row = {column: None for column in SPAN_COLUMNS}
    row.update(
        campaign_id="camp",
        dataset="demo",
        split="test",
        setup_id=setup_id,
        example_idx=example_idx,
        annotator_group=int(key[1:]),
        annotator_key=key,
        category_idx=category_idx,
        annotation_start=start,
        annotation_text=text,
        annotation_reason=reason,
        reason_presets=[],
    )
    return row


SUBMISSIONS = [
    submission(
        0,
        "a1",
        sliders=[{"label": "Fluency", "value": 4}],
        text_fields=[{"label": "Comment", "value": "check the quote"}],
    ),
    submission(0, "a2", sliders=[{"label": "Fluency", "value": 6}]),
    submission(1, "a2", sliders=[{"label": "Fluency", "value": 8}]),
    submission(1, "a3", setup_id="plain", state="skipped", sliders=[{"label": "Fluency", "value": 1}]),
]
SPANS = [
    span(0, "a1", 0, 0, "Alpha", "missing from the sources but cited"),
    span(0, "a1", 1, 10, "castle", "needs a source"),
    span(0, "a2", 0, 0, "Alpha", "only in the archive"),
    span(1, "a2", 0, 0, "Beta", "a different source"),
]
ALIASES = {"camp/a1": ["Annotator 1"], "camp/a2": ["Annotator 2"], "camp/a3": ["Annotator 3"]}


def make_tables(submissions=SUBMISSIONS, spans=SPANS):
    return Tables(
        submissions=pd.DataFrame.from_records(submissions, columns=SUBMISSION_COLUMNS),
        spans=pd.DataFrame.from_records(spans, columns=SPAN_COLUMNS),
        assignments=pd.DataFrame(),
    )


def make_scope(splits=("test",), tables=None, names=ALIASES, outputs=OUTPUTS):
    return Scope(
        dataset="demo",
        splits=list(splits),
        tables=tables or make_tables(),
        outputs=pd.DataFrame(
            [
                {"dataset": "demo", "split": sp, "setup_id": st, "example_idx": i, "output": text}
                for sp, st, i, text in outputs
            ]
        ),
        inputs=INPUTS,
        campaigns={"camp": {"mode": "crowdsourcing", "config": {"annotation_span_categories": CATEGORIES}}},
        annotator_names=names,
    )


def condition(field, op, value="", slider_label="", span_group=""):
    data = {"field": field, "op": op, "value": value}
    if slider_label:
        data["sliderLabel"] = slider_label
    if span_group:
        data["spanGroup"] = span_group
    return data


def matched(conditions, mode="all", scope=None):
    return [row["example_idx"] for row in querying.run(scope or make_scope(), conditions, mode)["rows"]]


def details_of(conditions, example_idx, mode="all", scope=None):
    rows = querying.run(scope or make_scope(), conditions, mode)["rows"]
    return next(row["matches"] for row in rows if row["example_idx"] == example_idx)


# -- rows


def test_rows_are_per_example_with_outputs_and_unit_spans():
    rows = querying.example_rows(make_scope(splits=("test", "dev")))
    assert [(r["split"], r["example_idx"]) for r in rows] == [("test", 0), ("test", 1), ("dev", 2)]
    first = rows[0]
    assert [s["annotator"] for s in first["submissions"]] == ["camp/a1", "camp/a2"]
    assert [sp["text"] for sp in first["submissions"][0]["spans"]] == ["Alpha", "castle"]
    assert first["submissions"][0]["spans"][1]["category"] == "Unclear"
    assert rows[1]["setups"] == ["plain", "rag"]


def test_unit_rows_are_one_per_submission_with_its_own_spans_and_output():
    rows = querying.example_rows(make_scope(), per="unit")
    assert [(r["example_idx"], r["submissions"][0]["annotator"]) for r in rows] == [
        (0, "camp/a1"),
        (0, "camp/a2"),
        (1, "camp/a3"),
        (1, "camp/a2"),
    ]
    assert all(len(r["submissions"]) == 1 for r in rows)
    assert [sp["text"] for sp in rows[1]["submissions"][0]["spans"]] == ["Alpha"]
    assert [o["setup_id"] for o in rows[2]["outputs"]] == ["plain"] and rows[2]["setups"] == ["plain"]


def test_span_groups_match_within_one_submission_of_unit_rows():
    conditions = querying.normalize_conditions(
        [condition("span_text", "contains", "Alpha"), condition("span_reason", "contains", "archive")]
    )
    rows = querying.example_rows(make_scope(), per="unit")
    hits = [r["submissions"][0]["annotator"] for r in rows if querying.match_row(r, conditions) is not None]
    assert hits == ["camp/a2"]
    # an output condition looks only at the unit's own setup
    output = querying.normalize_conditions([condition("output", "contains", "Second setup")])
    hits = [r["submissions"][0]["annotator"] for r in rows if querying.match_row(r, output) is not None]
    assert hits == ["camp/a3"]


# -- text fields


def test_input_and_output_text_filters_are_separate():
    assert matched([condition("input_text", "contains", "trams")]) == [1]
    assert matched([condition("output", "contains", "trams")]) == []
    assert matched([condition("output", "contains", "tram")]) == [1]


def test_part_field_matches_only_its_part_and_input_text_the_whole_input():
    assert matched([condition("part:Sources", "contains", "archive")]) == [0]
    assert matched([condition("part:Question", "contains", "archive")]) == []
    assert matched([condition("input_text", "contains", "archive")]) == [0]
    detail = details_of([condition("part:Sources", "contains", "archive")], 0)[0]
    assert detail["target"] == "part" and detail["part"] == "Sources" and detail["matched_text"] == "Archive"


def test_any_text_includes_parts_outputs_spans_and_text_fields():
    assert matched([condition("any_text", "contains", "founder")]) == [0]
    assert matched([condition("any_text", "contains", "tram lines")]) == [1]
    assert matched([condition("any_text", "contains", "only in the archive")]) == [0]
    assert matched([condition("any_text", "contains", "check the quote")]) == [0]
    assert matched([condition("any_text", "not_contains", "castle")]) == [1]


def test_any_text_reports_a_hit_in_a_part_once_at_the_part():
    targets = [d["target"] for d in details_of([condition("any_text", "contains", "archive")], 0)]
    assert targets.count("part") == 1 and "input" not in targets


def test_contains_word_finds_whole_words_only():
    m = querying._Matcher()
    assert m.text("Roztažením se", "word", "žen") is False
    assert m.text("Práva žen.", "word", "ŽEN") is True
    assert m.matched_text("roztažením a žen", "word", "žen") == "žen"
    assert m.hits("žena, žen, roztažením žen", "word", "žen") == [(6, 9), (22, 25)]
    assert m.text("anything", "word", "  ") is False


def test_any_text_lists_an_output_hit_under_a_span_once():
    m = querying._Matcher()
    sub = {"campaign_id": "c", "annotator_key": "a1", "annotator_group": 0, "setup_id": "s"}
    row = {"outputs": [{"setup_id": "s", "text": "the castle stands"}], "parts": {}}
    span = {"span_text": "castle", "category": "X", "start": 4}
    blocks = [
        ("output", "the castle stands", {"setup_id": "s"}, None),
        ("span", "castle", dict(span), sub),
        ("span", "castle by the river", {**span, "reason": "castle by the river"}, sub),
    ]
    details = querying._any_text_details(m, row, blocks, condition("any_text", "contains", "castle"))
    assert [d["target"] for d in details] == ["span"]
    row["outputs"][0]["text"] = "the castle stands by a castle"
    blocks[0] = ("output", row["outputs"][0]["text"], {"setup_id": "s"}, None)
    details = querying._any_text_details(m, row, blocks, condition("any_text", "contains", "castle"))
    assert [d["target"] for d in details] == ["output", "span"], "the second castle is not under a span"


def test_matched_text_keeps_its_place_when_casefold_changes_the_length():
    # "\ufb01" (the fi ligature) folds to two characters; the hit after it must not shift
    assert querying.find_folded("o\ufb01ce na revoluce, se", "se") == (18, 20)
    assert querying.find_folded("\ufb01 rozta\u017een\u00edm", "\u017eEN") == (7, 10)
    assert querying.find_folded("\ufb01le", "fi") == (0, 1)
    assert querying.find_folded("abc", "x") is None and querying.find_folded("abc", "") is None


def test_text_matching_ignores_case_and_is_missing():
    assert matched([condition("span_text", "contains", "ALPHA")]) == [0]
    assert matched([condition("part:Sources", "missing")]) == [1]
    assert matched([condition("part:Sources", "not_missing")]) == [0]


# -- span groups and annotation scope


def test_span_filters_use_same_span_for_match_all():
    same_span = [condition("span_category", "eq", "Incorrect"), condition("span_reason", "contains", "missing")]
    crossed = [condition("span_category", "eq", "Unclear"), condition("span_reason", "contains", "missing")]
    assert matched(same_span) == [0]
    assert matched(crossed) == []


def test_span_groups_can_match_different_spans_in_same_submission():
    same_group = [condition("span_category", "eq", "Incorrect"), condition("span_category", "eq", "Unclear")]
    groups = [
        condition("span_category", "eq", "Incorrect", span_group="1"),
        condition("span_category", "eq", "Unclear", span_group="2"),
    ]
    assert matched(same_group) == []
    assert matched(groups) == [0]
    details = [d for d in details_of(groups, 0) if d["target"] == "span"]
    assert {d["spanGroup"] for d in details} == {"1", "2"}
    assert {d["span_text"] for d in details} == {"Alpha", "castle"}


def test_annotation_filters_use_same_submission_for_match_all():
    span_conditions = [condition("span_category", "eq", "Incorrect"), condition("span_reason", "contains", "missing")]
    assert matched([condition("annotator", "eq", "camp/a1")] + span_conditions) == [0]
    assert matched([condition("annotator", "eq", "camp/a2")] + span_conditions) == []


def test_slider_filters_use_same_submission_for_match_all():
    low = [condition("slider", "lt", "5", slider_label="Fluency")]
    assert matched([condition("annotator", "eq", "camp/a1")] + low) == [0]
    assert matched([condition("annotator", "eq", "camp/a2")] + low) == []


def test_slider_missing_matches_absent_slider_label_in_submission_scope():
    missing = [condition("slider", "missing", slider_label="Accuracy")]
    assert matched([condition("annotator", "eq", "camp/a1")] + missing) == [0]
    assert matched([condition("annotator", "eq", "camp/a2")] + missing) == [0, 1]
    details = details_of([condition("annotator", "eq", "camp/a1")] + missing, 0)
    assert all(d["slider_label"] == "Accuracy" for d in details if d["target"] == "slider")


def test_slider_filters_ignore_skipped_submissions():
    assert matched([condition("slider", "lt", "5", slider_label="Fluency")]) == [0]
    assert matched([condition("slider:Fluency", "lt", "5")]) == [0]
    assert matched([condition("slider", "gte", "8", slider_label="Fluency")]) == [1]
    assert matched([condition("slider", "eq", "1", slider_label="Fluency")]) == []


def test_annotation_state_follows_the_tables():
    assert matched([condition("annotation_state", "eq", "skipped")]) == [1]
    assert matched([condition("annotation_state", "eq", "done")]) == [0, 1]
    assert matched([condition("annotation_state", "eq", "done"), condition("setup", "eq", "plain")]) == []


# -- details


def test_filter_returns_condition_level_match_details_with_keys_only():
    conditions = [
        condition("annotator", "eq", "camp/a1"),
        condition("span_category", "eq", "Incorrect"),
        condition("span_reason", "contains", "missing"),
        condition("slider", "lt", "5", slider_label="Fluency"),
    ]
    details = details_of(conditions, 0)
    assert {d["field"] for d in details} == {"annotator", "span_category", "span_reason", "slider"}
    spans = [d for d in details if d["target"] == "span"]
    assert all(d["span_text"] == "Alpha" and d["start"] == 0 for d in spans)
    assert all(d["annotator"] == {"campaign_id": "camp", "key": "a1", "annotator_group": 1} for d in details)
    assert any(d["matched_text"] == "missing" for d in spans)
    slider = next(d for d in details if d["target"] == "slider")
    assert slider["slider_label"] == "Fluency" and slider["slider_value"] == 4 and slider["setup_id"] == "rag"


def test_no_detail_carries_a_real_id():
    for conditions in (
        [condition("span_text", "contains", "a")],
        [condition("any_text", "contains", "a")],
        [condition("annotation_state", "eq", "skipped")],
        [condition("annotator", "contains", "annotator")],
    ):
        text = json.dumps(querying.run(make_scope(), conditions), ensure_ascii=False)
        assert all(real not in text for real in REAL_IDS.values()), conditions
        assert "annotator_id" not in text


def test_match_all_returns_all_matching_spans_and_annotators():
    spans = SPANS + [span(0, "a1", 0, 20, "Alpha again", "another matching span")]
    scope = make_scope(tables=make_tables(spans=spans))
    details = details_of(
        [condition("span_category", "eq", "Incorrect"), condition("span_text", "contains", "Alpha")], 0, scope=scope
    )
    text_details = [d for d in details if d["field"] == "span_text"]
    assert {d["annotator"]["key"] for d in text_details} == {"a1", "a2"}
    assert sorted(d["start"] for d in text_details) == [0, 0, 20]


# -- match any


def test_match_any_returns_all_matching_details():
    conditions = [condition("span_reason", "contains", "missing"), condition("span_reason", "contains", "archive")]
    details = details_of(conditions, 0, mode="any")
    assert {d["annotator"]["key"] for d in details} == {"a1", "a2"}
    assert {d["matched_text"] for d in details} == {"missing", "archive"}


def test_match_any_ors_conditions():
    conditions = [condition("input_text", "contains", "river"), condition("span_reason", "contains", "missing")]
    assert matched(conditions, mode="any", scope=make_scope(splits=("dev", "test"))) == [2, 0]
    assert matched(conditions, mode="all", scope=make_scope(splits=("dev", "test"))) == []


def test_match_any_does_not_tie_annotation_conditions_to_one_submission():
    conditions = [condition("annotator", "eq", "camp/a2"), condition("slider", "lt", "5", slider_label="Fluency")]
    assert matched(conditions, mode="any") == [0, 1]
    assert matched(conditions, mode="all") == []


# -- regex, annotator text


def test_regex_filter_and_invalid_regex_error():
    assert matched([condition("span_reason", "regex", r"\bsources?\b")]) == [0, 1]
    assert matched([condition("span_reason", "regex", "^missing")]) == [0]
    with pytest.raises(querying.QueryError, match="Invalid regex"):
        querying.run(make_scope(), [condition("span_reason", "regex", "[")])


def test_not_regex_is_the_negation_of_regex():
    for field, plain in (("span_reason", "sources"), ("setup", "pl"), ("annotator", "annotator 2")):
        assert matched([condition(field, "not_regex", plain)]) == matched([condition(field, "not_contains", plain)])
    assert matched([condition("setup", "not_regex", "^pl")]) == matched([condition("setup", "not_contains", "pl")])
    with pytest.raises(querying.QueryError, match="Invalid regex"):
        querying.run(make_scope(), [condition("span_reason", "not_regex", "[")])


def test_free_text_on_annotator_matches_only_visible_names():
    assert matched([condition("annotator", "contains", "alice")]) == []
    assert matched([condition("annotator", "contains", "annotator 1")]) == [0]
    assert matched([condition("annotator", "eq", "Annotator 3")]) == [1]
    with_ids = {**ALIASES, "camp/a1": ["Annotator 1", "alice.real"]}
    assert matched([condition("annotator", "contains", "alice")], scope=make_scope(names=with_ids)) == [0]
    assert matched([condition("annotator", "regex", "^annotator [23]$")]) == [0, 1]


def test_free_text_on_choice_fields():
    assert matched([condition("span_category", "contains", "uncl")]) == [0]
    assert matched([condition("setup", "regex", "^pl")]) == [1]


# -- schema


def field_names(schema):
    return [f["name"] for f in schema["fields"]]


def test_schema_fields_follow_the_data():
    one_split = querying.schema(make_scope())
    names = field_names(one_split)
    assert "split" not in names
    assert names[:4] == ["span_text", "span_reason", "span_category", "input_text"]
    assert {"part:Question", "part:Sources", "setup", "annotator", "annotation_state", "slider"} <= set(names)
    assert "split" in field_names(querying.schema(make_scope(splits=("test", "dev"))))

    dev = querying.schema(make_scope(splits=("dev",)))
    assert field_names(dev) == ["input_text", "output", "any_text"]

    slider = next(f for f in one_split["fields"] if f["name"] == "slider")
    assert slider["labels"] == ["Fluency"] and slider["kind"] == "number"
    assert one_split["example_label"] == "example"


def test_schema_has_no_setup_with_one_setup_and_no_slider_without_values():
    outputs = [o for o in OUTPUTS if o[1] == "rag"]
    subs = [s for s in SUBMISSIONS if s["setup_id"] == "rag"]
    subs = [{**s, "sliders": []} for s in subs]
    names = field_names(querying.schema(make_scope(outputs=outputs, tables=make_tables(submissions=subs))))
    assert "setup" not in names and "slider" not in names


def test_schema_options_are_values_with_keys_and_states():
    fields = {f["name"]: f for f in querying.schema(make_scope())["fields"]}
    options = fields["annotator"]["options"]
    assert [o["value"] for o in options] == ["camp/a1", "camp/a2", "camp/a3"]
    assert all(
        "label" not in o and set(o) == {"value", "campaign_id", "key", "annotator_group", "kind"} for o in options
    )
    assert [o["value"] for o in fields["annotation_state"]["options"]] == ["done", "empty", "skipped"]
    assert [o["label"] for o in fields["annotation_state"]["options"]] == ["done", "nothing marked", "skipped"]
    assert fields["annotation_state"]["kind"] == "state"
    assert [o["value"] for o in fields["span_category"]["options"]] == ["Incorrect", "Unclear"]
    assert [op["name"] for op in fields["span_text"]["ops"]] == [
        "contains",
        "word",
        "not_contains",
        "regex",
        "not_regex",
        "missing",
        "not_missing",
    ]
    assert fields["span_text"].get("span") is True and "span" not in fields["output"]


def test_llm_annotator_value_is_the_campaign_and_judge():
    llm = {
        **submission(0, "a1"),
        "campaign_id": "llm-camp",
        "kind": "llm",
        "annotator_key": "g0",
        "annotator_id": "model",
    }
    tables = join([make_tables(), make_tables(submissions=[llm], spans=[])])
    options = next(f for f in querying.schema(make_scope(tables=tables))["fields"] if f["name"] == "annotator")[
        "options"
    ]
    assert "llm-camp/g0" in [o["value"] for o in options]
    assert matched([condition("annotator", "eq", "llm-camp/g0")], scope=make_scope(tables=tables)) == [0]


# -- conditions and result


def test_normalize_conditions_drops_unknown_and_incomplete_conditions():
    schema = querying.schema(make_scope())
    conditions = [
        condition("nope", "contains", "x"),
        condition("span_text", "contains", ""),
        condition("span_text", "eq", "x"),
        condition("slider", "lt", "3"),
        condition("split", "eq", "test"),
        condition("span_text", "missing"),
        condition("span_reason", "contains", "x", span_group="0"),
        "not a condition",
    ]
    assert querying.normalize_conditions(conditions, schema) == [
        {"field": "span_text", "op": "missing", "value": "", "spanGroup": "1"},
        {"field": "span_reason", "op": "contains", "value": "x", "spanGroup": "1"},
    ]
    assert [c["field"] for c in querying.normalize_conditions(conditions)] == ["split", "span_text", "span_reason"]


def test_a_condition_on_a_field_without_data_matches_nothing():
    assert matched([condition("annotator", "eq", "camp/a1")], scope=make_scope(splits=("dev",))) == []


def test_result_count_and_rows_without_conditions():
    result = querying.run(make_scope(), [condition("span_text", "contains", "a")])
    assert result["count"] == 2 and [r["example_idx"] for r in result["rows"]] == [0, 1]
    everything = querying.run(make_scope(splits=("test", "dev")), [])
    assert everything["count"] == 3 and all(r["matches"] == [] for r in everything["rows"])
