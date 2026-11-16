import copy

import pytest

from factgenie import annotation_record as ar

SPAN = {"type": 0, "text": "wrong", "start": 4, "id": "a1"}
EMPTY_SPAN = {"type": 0, "text": "", "start": 0, "id": "a2"}
FLAG_OFF = {"label": "The text is empty.", "value": False}
FLAG_ON = {"label": "The text is empty.", "value": True}
OPTION = {"label": "Fluency", "index": "1", "value": "ok", "optionList": ["bad", "ok", "good"]}
SLIDER = {"label": "Quality", "value": "7", "min": "0", "max": "10", "step": "1"}
FIELD_EMPTY = {"label": "Comment", "value": "  "}
FIELD_FILLED = {"label": "Comment", "value": "Looks fine."}

CONFIG = {"flags": ["The text is empty."], "text_fields": ["Comment"]}
SKIP_CONFIG = {**CONFIG, "skip": {"label": "Skip this example", "reason": True}}

ENTRY = {
    "dataset": "ds",
    "split": "test",
    "setup_id": "setup",
    "example_idx": 3,
    "batch_idx": 0,
    "annotations": [SPAN, EMPTY_SPAN],
    "flags": [FLAG_OFF],
    "options": [OPTION],
    "sliders": [SLIDER],
    "textFields": [FIELD_FILLED],
    "timeLastSaved": 1700000100,
    "timeLastAccessed": 1700000050,
}


def skipped_entry(**changes):
    entry = copy.deepcopy(ENTRY)
    entry.update(
        {"annotations": [], "flags": [FLAG_OFF], "textFields": [{"label": "Comment", "value": ""}], "skipped": True}
    )
    entry.update(changes)
    return entry


# -----------------
# from_submission
# -----------------


def test_not_skipped_entry_gives_the_former_record():
    # the dict `save_annotations` built inline before M2 existed, for the same input
    expected = {
        "annotations": [SPAN],
        "flags": [FLAG_OFF],
        "options": [OPTION],
        "sliders": [SLIDER],
        "text_fields": [FIELD_FILLED],
        "time_last_saved": 1700000100,
        "time_last_accessed": 1700000050,
        "output": "The output text.",
    }
    problems = []
    assert ar.from_submission(copy.deepcopy(ENTRY), "The output text.", SKIP_CONFIG, problems) == expected
    assert problems == []


@pytest.mark.parametrize("value", [False, None, "true", 1])
def test_only_true_means_skipped(value):
    record = ar.from_submission({**ENTRY, "skipped": value}, "out", SKIP_CONFIG)
    assert "skipped" not in record
    assert record["annotations"] == [SPAN]


def test_skipped_entry_keeps_no_content():
    problems = []
    record = ar.from_submission(skipped_entry(skipReason="  Unreadable output.\n"), "out", SKIP_CONFIG, problems)
    assert record == {
        "annotations": [],
        "flags": [],
        "options": [],
        "sliders": [],
        "text_fields": [],
        "skipped": True,
        "skip_reason": "Unreadable output.",
        "time_last_saved": 1700000100,
        "time_last_accessed": 1700000050,
        "output": "out",
    }
    assert problems == []


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_blank_skip_reason_is_left_out(reason):
    record = ar.from_submission(skipped_entry(skipReason=reason), "out", SKIP_CONFIG)
    assert "skip_reason" not in record
    assert record["skipped"] is True


def test_skipped_without_skip_element_is_a_problem_and_stays_skipped():
    problems = []
    record = ar.from_submission(skipped_entry(), "out", CONFIG, problems)
    assert record["skipped"] is True
    assert problems == ["skipped: the campaign has no skip element"]


def test_reason_without_reason_in_config_is_a_problem_and_kept():
    problems = []
    config = {**CONFIG, "skip": {"label": "Skip this example", "reason": False}}
    record = ar.from_submission(skipped_entry(skipReason="No data."), "out", config, problems)
    assert record["skip_reason"] == "No data."
    assert len(problems) == 1
    assert problems[0].startswith("skipReason:")


def test_content_in_skipped_entry_is_dropped_and_named():
    problems = []
    entry = skipped_entry(annotations=[SPAN, EMPTY_SPAN], flags=[FLAG_ON], textFields=[FIELD_FILLED, FIELD_EMPTY])
    record = ar.from_submission(entry, "out", SKIP_CONFIG, problems)
    assert record["annotations"] == [] and record["flags"] == [] and record["text_fields"] == []
    assert problems == ["skipped: the entry has content, dropped: 1 span, 1 checked flag, 1 filled text field"]


def test_options_and_sliders_in_skipped_entry_are_dropped_silently():
    problems = []
    record = ar.from_submission(skipped_entry(), "out", SKIP_CONFIG, problems)
    assert record["options"] == [] and record["sliders"] == []
    assert problems == []


def test_problems_list_is_optional():
    assert ar.from_submission(skipped_entry(), "out", CONFIG)["skipped"] is True


# -----------------
# state
# -----------------


def record(**changes):
    rec = {"annotations": [], "flags": [FLAG_OFF], "options": [], "sliders": [], "text_fields": [FIELD_EMPTY]}
    rec.update(changes)
    return rec


def test_state_skipped():
    assert ar.state(record(skipped=True)) == ar.SKIPPED
    assert ar.state(record(skipped=True, annotations=[SPAN])) == ar.SKIPPED


def test_state_empty():
    assert ar.state(record()) == ar.EMPTY
    assert ar.state(record(options=[OPTION], sliders=[SLIDER])) == ar.EMPTY
    assert ar.state(record(annotations=[EMPTY_SPAN])) == ar.EMPTY
    assert ar.state(record(skipped="true")) == ar.EMPTY
    assert ar.state({}) == ar.EMPTY


@pytest.mark.parametrize(
    "changes",
    [{"annotations": [SPAN]}, {"text_fields": [FIELD_FILLED]}, {"flags": [FLAG_ON]}],
    ids=["span", "text field", "flag"],
)
def test_state_done(changes):
    assert ar.state(record(**changes)) == ar.DONE


def test_state_of_text_field_counts_text_of_any_value():
    assert ar.state(record(text_fields=[{"label": "Count", "value": 0}])) == ar.DONE
    assert ar.state(record(text_fields=[{"label": "Count", "value": None}])) == ar.EMPTY


def test_state_works_on_an_index_row():
    row = {
        "campaign_id": "c",
        "dataset": "ds",
        "split": "test",
        "setup_id": "setup",
        "example_idx": 0,
        "flags": [FLAG_OFF],
        "options": [],
        "sliders": [],
        "text_fields": [FIELD_FILLED],
        "annotations": [],
        "jsonl_file": "f.jsonl",
    }
    assert ar.state(row) == ar.DONE
