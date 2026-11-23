"""Redo queue and revision log (factgenie/redo.py), on temporary campaign folders with neutral data."""

import glob
import json
import os

import pandas as pd
import pytest

import factgenie.annotation_store as store_module
from factgenie import redo
from factgenie.annotation_store import Store, StoreError, Unit
from factgenie.redo import RedoError


def make_campaign(path, rows):
    """rows: (example_idx, batch_idx, annotator_id, status, end)"""
    os.makedirs(path / "files", exist_ok=True)
    pd.DataFrame(
        [
            {
                "dataset": "d",
                "split": "s",
                "setup_id": "x",
                "example_idx": example_idx,
                "batch_idx": batch_idx,
                "annotator_group": 0,
                "annotator_id": annotator_id,
                "status": status,
                "start": 100,
                "end": end,
            }
            for example_idx, batch_idx, annotator_id, status, end in rows
        ]
    ).to_csv(path / "db.csv", index=False)
    return path


def unit(example_idx):
    return Unit(0, "d", "s", "x", example_idx)


def record(example_idx, annotator_id="ann-1", text="old"):
    return {
        "dataset": "d",
        "split": "s",
        "setup_id": "x",
        "example_idx": example_idx,
        "output": "the output",
        "annotations": [{"type": 0, "start": 0, "text": text}],
        "metadata": {"annotator_id": annotator_id, "annotator_group": 0, "end_timestamp": 200},
    }


@pytest.fixture
def campaign(tmp_path):
    path = make_campaign(
        tmp_path,
        [
            (0, 0, "ann-1", "finished", 200),
            (1, 0, "ann-1", "finished", 200),
            (2, 1, "ann-2", "finished", 300),
            (3, 1, "ann-2", "assigned", None),
            (4, 2, "", "free", None),
        ],
    )
    store = Store(path, None)
    with store.transaction() as tx:
        tx.save(unit(0), record(0))
        tx.save(unit(1), record(1))
        tx.save(unit(2), record(2, "ann-2"))
    return path


def store_of(path):
    return Store(path, None)


def queue_of(path):
    return redo.read(path)


def snapshot(path):
    out = {}
    for p in sorted(glob.glob(str(path / "**"), recursive=True)):
        if os.path.isfile(p) and not p.endswith(store_module.LOCK_FILE):
            with open(p, "rb") as f:
                out[os.path.relpath(p, path)] = f.read()
    return out


def add(path, units, instruction="", matches=None):
    with store_of(path).transaction() as tx:
        return redo.add(tx, units, instruction, matches)


def log_entries(path):
    log = path / redo.LOG
    return redo.revisions(log.read_text() if log.exists() else "")


# -- queue


def test_add_a_new_unit_takes_the_annotator_from_the_row(campaign):
    result = add(campaign, [unit(2)], "  check it  ", {unit(2): [{"field": "span_text", "value": "a"}]})
    assert result == {"added": 1, "reopened": 0, "unchanged": 0, "refused": []}
    (item,) = queue_of(campaign)["items"]
    assert item["annotator_id"] == "ann-2"
    assert item["status"] == redo.PENDING and item["completed_count"] == 0
    assert item["instruction"] == "check it"
    assert item["matches"] == [{"field": "span_text", "value": "a"}]
    assert {k: item[k] for k in ("annotator_group", "dataset", "split", "setup_id", "example_idx")} == unit(2)._asdict()


def test_add_a_pending_unit_again_updates_it(campaign):
    add(campaign, [unit(0)], "first")
    result = add(campaign, [unit(0)], "second", {unit(0): [{"field": "output"}]})
    assert result["unchanged"] == 1 and result["added"] == 0
    (item,) = queue_of(campaign)["items"]
    assert item["instruction"] == "second" and item["matches"] == [{"field": "output"}]


def test_add_a_completed_unit_reopens_it(campaign):
    add(campaign, [unit(0)])
    redo_id = queue_of(campaign)["items"][0]["redo_id"]
    with store_of(campaign).transaction() as tx:
        redo.save(tx, redo_id, "ann-1")
    assert add(campaign, [unit(0)])["reopened"] == 1
    (item,) = queue_of(campaign)["items"]
    assert item["status"] == redo.PENDING and item["reopened_at"] and item["completed_count"] == 1


def test_unfinished_free_unknown_and_recordless_units_are_refused(campaign):
    # a finished row without a record: written by hand
    db = pd.read_csv(campaign / "db.csv", dtype={"annotator_id": str})
    db.loc[db["example_idx"] == 4, ["status", "annotator_id"]] = ["finished", "ann-1"]
    db.to_csv(campaign / "db.csv", index=False)

    result = add(campaign, [unit(3), unit(4), unit(9)])
    assert result["added"] == 0
    reasons = [r["reason"] for r in result["refused"]]
    assert reasons[0] == "The example is not finished."
    assert reasons[1] == "The example has no saved annotation."
    assert "not part of this campaign" in reasons[2]
    assert queue_of(campaign)["items"] == []


def test_cancel_only_pending_items(campaign):
    add(campaign, [unit(0), unit(1)])
    first, second = queue_of(campaign)["items"]
    with store_of(campaign).transaction() as tx:
        redo.save(tx, first["redo_id"], "ann-1")
    with store_of(campaign).transaction() as tx:
        assert redo.cancel(tx, [first["redo_id"], second["redo_id"], "redo_unknown"]) == 1
    statuses = [item["status"] for item in queue_of(campaign)["items"]]
    assert statuses == [redo.COMPLETED, redo.CANCELLED]


def test_a_cancelled_unit_added_again_gets_a_new_item(campaign):
    add(campaign, [unit(0)])
    with store_of(campaign).transaction() as tx:
        redo.cancel(tx, [queue_of(campaign)["items"][0]["redo_id"]])
    assert add(campaign, [unit(0)])["added"] == 1
    assert [item["status"] for item in queue_of(campaign)["items"]] == [redo.CANCELLED, redo.PENDING]


def test_items_for_by_same_id_and_ordered_by_unit(campaign):
    add(campaign, [unit(1), unit(2), unit(0)])
    queue = queue_of(campaign)
    assert [item["example_idx"] for item in redo.items_for(queue, "ANN-1")] == [0, 1]
    with store_of(campaign).transaction() as tx:
        redo.save(tx, redo.items_for(queue, "ann-1")[0]["redo_id"], "ann-1")
    queue = queue_of(campaign)
    assert [item["example_idx"] for item in redo.items_for(queue, "ann-1")] == [1]
    assert [item["example_idx"] for item in redo.items_for(queue, "ann-1", include_completed=True)] == [0, 1]


def test_counts_and_unit_statuses(campaign):
    add(campaign, [unit(0), unit(1), unit(2)])
    items = queue_of(campaign)["items"]
    with store_of(campaign).transaction() as tx:
        redo.save(tx, items[0]["redo_id"], "ann-1")
        redo.cancel(tx, [items[2]["redo_id"]])
    queue = queue_of(campaign)
    assert redo.counts(queue) == {"ann-1": {"pending": 1, "completed": 1}}
    statuses = {u.example_idx: item["status"] for u, item in redo.unit_statuses(queue).items()}
    assert statuses == {0: "completed", 1: "pending", 2: "cancelled"}


def test_queue_round_trip_and_unknown_format():
    queue = {"version": 2, "items": [{"redo_id": "redo_1", "instruction": "ü"}]}
    assert redo.load(redo.dump(queue)) == queue
    assert redo.load(None) == {"version": 2, "items": []}
    with pytest.raises(RedoError):
        redo.load(json.dumps({"version": 1, "items": []}))
    with pytest.raises(RedoError):
        redo.load(json.dumps([]))


# -- save


def new_record(example_idx, annotator_id="ann-1"):
    return record(example_idx, annotator_id, text="new")


def pending_id(path, example_idx):
    return next(i["redo_id"] for i in queue_of(path)["items"] if i["example_idx"] == example_idx)


def test_save_archives_the_old_record_and_replaces_it(campaign):
    add(campaign, [unit(0)], "please")
    redo_id = pending_id(campaign, 0)
    end_before = pd.read_csv(campaign / "db.csv").loc[0, "end"]
    with store_of(campaign).transaction() as tx:
        item = redo.save(tx, redo_id, "ann-1", new_record(0))
    assert item["status"] == redo.COMPLETED and item["completed_count"] == 1 and item["saved_at"]

    (entry,) = log_entries(campaign)
    assert entry["redo_id"] == redo_id and entry["annotator_id"] == "ann-1" and entry["example_idx"] == 0
    assert entry["record"]["annotations"][0]["text"] == "old"
    assert set(entry) == {
        "revision_id",
        "redo_id",
        "annotator_group",
        "dataset",
        "split",
        "setup_id",
        "example_idx",
        "annotator_id",
        "archived_at",
        "record",
    }
    assert store_of(campaign).record(unit(0))["annotations"][0]["text"] == "new"
    db = pd.read_csv(campaign / "db.csv")
    assert db.loc[0, "status"] == "finished" and db.loc[0, "end"] == end_before


def test_a_second_save_adds_a_second_log_line(campaign):
    add(campaign, [unit(0)])
    redo_id = pending_id(campaign, 0)
    for _ in range(2):
        with store_of(campaign).transaction() as tx:
            redo.save(tx, redo_id, "ann-1", new_record(0))
    assert len(log_entries(campaign)) == 2
    assert queue_of(campaign)["items"][0]["completed_count"] == 2


def test_keep_changes_only_the_item(campaign):
    add(campaign, [unit(0)])
    before = snapshot(campaign)
    with store_of(campaign).transaction() as tx:
        redo.save(tx, pending_id(campaign, 0), "ann-1")
    after = snapshot(campaign)
    assert {k for k in after if after[k] != before.get(k)} == {redo.QUEUE}
    assert queue_of(campaign)["items"][0]["status"] == redo.COMPLETED


def free_row(path, example_idx):
    with store_of(path).transaction() as tx:
        tx.remove(unit(example_idx))


@pytest.mark.parametrize("case", ["wrong annotator", "cancelled", "unknown", "freed row"])
def test_refused_saves_write_nothing(campaign, case):
    add(campaign, [unit(0)])
    redo_id = pending_id(campaign, 0)
    annotator_id = "ann-1"
    if case == "wrong annotator":
        annotator_id = "ann-2"
    elif case == "cancelled":
        with store_of(campaign).transaction() as tx:
            redo.cancel(tx, [redo_id])
    elif case == "unknown":
        redo_id = "redo_unknown"
    elif case == "freed row":
        free_row(campaign, 0)
    before = snapshot(campaign)
    with pytest.raises(RedoError):
        with store_of(campaign).transaction() as tx:
            redo.save(tx, redo_id, annotator_id, new_record(0))
    assert snapshot(campaign) == before


def test_a_failed_db_write_puts_back_record_queue_and_log(campaign, monkeypatch):
    add(campaign, [unit(0)])
    with store_of(campaign).transaction() as tx:
        redo.save(tx, pending_id(campaign, 0), "ann-1", new_record(0))
    add(campaign, [unit(0)])
    before = snapshot(campaign)

    def failing_write(db, path):
        raise OSError("disk full")

    monkeypatch.setattr(store_module, "_write_db", failing_write)
    with pytest.raises(StoreError):
        with store_of(campaign).transaction() as tx:
            redo.save(tx, pending_id(campaign, 0), "ann-1", new_record(0))
            tx.db.loc[0, "end"] = 999  # a db.csv change, so that the failing write runs
    assert snapshot(campaign) == before


# -- cancel_unit


def test_cancel_unit_cancels_the_pending_item_of_a_freed_row(campaign):
    add(campaign, [unit(0), unit(1)])
    with store_of(campaign).transaction() as tx:
        tx.remove(unit(0))
        assert redo.cancel_unit(tx, unit(0)) == 1
    statuses = {i["example_idx"]: i["status"] for i in queue_of(campaign)["items"]}
    assert statuses == {0: redo.CANCELLED, 1: redo.PENDING}


def test_cancel_unit_without_a_queue_writes_no_queue(campaign):
    with store_of(campaign).transaction() as tx:
        assert redo.cancel_unit(tx, unit(0)) == 0
    assert not (campaign / redo.QUEUE).exists()


# -- the label schema of the annotation page


def test_label_schema_has_every_field_with_the_filter_labels():
    from factgenie import querying

    schema = querying.label_schema({"part:question", "span_text", "part:"})
    by_name = {f["name"]: f for f in schema["fields"]}
    assert by_name["span_text"]["label"] == "Span text"
    assert {op["name"]: op["label"] for op in by_name["span_text"]["ops"]}["word"] == "contains word"
    assert by_name["slider"]["ops"][1]["label"] == "<"
    assert [o["value"] for o in by_name["annotation_state"]["options"]] == list(querying.STATES)
    assert by_name["part:question"]["label"] == "Input part: question"
    assert "part:" not in by_name


def test_statuses_per_unit_and_annotator_for_coverage(campaign):
    add(campaign, [unit(0), unit(2)])
    with store_of(campaign).transaction() as tx:
        redo.save(tx, pending_id(campaign, 0), "ann-1")
    assert redo.statuses(campaign) == {(unit(0), "ann-1"): "completed", (unit(2), "ann-2"): "pending"}
