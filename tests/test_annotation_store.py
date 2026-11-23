import glob
import json
import multiprocessing
import os
import threading

import pandas as pd
import pytest

import factgenie.annotation_store as store_module
from factgenie.annotation_store import Store, StoreError, Unit, unit_of
from factgenie.annotators import PLACEHOLDER_ID, PREVIEW_ID

COLUMNS = ["dataset", "split", "setup_id", "example_idx", "batch_idx", "annotator_group", "annotator_id"]


def make_campaign(path, rows):
    """rows: (example_idx, batch_idx, annotator_id, status, start, end)"""
    os.makedirs(path / "files", exist_ok=True)
    pd.DataFrame(
        [
            {
                "dataset": "ds",
                "split": "test",
                "setup_id": "setup",
                "example_idx": example_idx,
                "batch_idx": batch_idx,
                "annotator_group": 0,
                "annotator_id": annotator_id,
                "status": status,
                "start": start,
                "end": end,
            }
            for example_idx, batch_idx, annotator_id, status, start, end in rows
        ]
    ).to_csv(path / "db.csv", index=False)
    return path


@pytest.fixture
def campaign(tmp_path):
    return make_campaign(
        tmp_path,
        [
            (0, 0, "anna", "assigned", 100, None),
            (1, 0, "anna", "assigned", 100, None),
            (2, 1, "bob", "assigned", 100, None),
            (3, 1, "", "free", None, None),
        ],
    )


def unit(example_idx, group=0):
    return Unit(group, "ds", "test", "setup", example_idx)


def record(example_idx, annotator_id="anna", content="x", **extra):
    return {
        "dataset": "ds",
        "split": "test",
        "setup_id": "setup",
        "example_idx": example_idx,
        "annotations": [{"text": content}],
        "metadata": {"annotator_id": annotator_id, "annotator_group": 0, "end_timestamp": 200},
        **extra,
    }


def files(path):
    return sorted(os.path.basename(p) for p in glob.glob(str(path / "files" / "*")))


def lines(path):
    out = []
    for p in sorted(glob.glob(str(path / "files" / "*.jsonl"))):
        with open(p) as f:
            out += [(os.path.basename(p), json.loads(line)) for line in f if line.strip()]
    return out


def db(path):
    return pd.read_csv(path / "db.csv", dtype={"annotator_id": str})


def snapshot(path):
    out = {}
    for p in sorted(glob.glob(str(path / "**"), recursive=True)):
        if os.path.isfile(p) and not p.endswith(store_module.LOCK_FILE):
            with open(p, "rb") as f:
                out[os.path.relpath(p, path)] = f.read()
    return out


def save_with_end(store, example_idx, annotator_id="anna", content="x", end=200):
    with store.transaction() as tx:
        idx = tx.row(unit(example_idx))
        tx.db.loc[idx, "end"] = end
        tx.save(unit(example_idx), record(example_idx, annotator_id, content))


# -- unit_of


def test_unit_of_row_record_and_item_agree():
    row = pd.Series({"dataset": "ds", "split": "test", "setup_id": "setup", "example_idx": 3, "annotator_group": 1})
    item = {"dataset": "ds", "split": "test", "setup_id": "setup", "example_idx": "3", "annotator_group": "1"}
    stored = {
        "dataset": "ds",
        "split": "test",
        "setup_id": "setup",
        "example_idx": 3,
        "metadata": {"annotator_group": 1},
    }
    assert unit_of(row) == unit_of(item) == unit_of(stored) == Unit(1, "ds", "test", "setup", 3)
    assert unit_of({**stored, "metadata": {}}).annotator_group == 0


def test_unit_of_llm_gen_record_uses_the_campaign_id():
    stored = {"dataset": "ds", "split": "test", "example_idx": 0, "metadata": {"campaign_id": "gen-1"}}
    row = {"dataset": "ds", "split": "test", "setup_id": "gen-1", "example_idx": 0, "annotator_group": 0}
    assert unit_of(stored) == unit_of(row)


@pytest.mark.parametrize("missing", ["dataset", "split", "setup_id", "example_idx", "annotator_group"])
def test_unit_of_missing_field_raises(missing):
    item = {"dataset": "ds", "split": "test", "setup_id": "setup", "example_idx": 3, "annotator_group": 0}
    del item[missing]
    with pytest.raises(StoreError):
        unit_of(item)


# -- saving and placing


def test_save_writes_one_line_and_resave_replaces_it_in_the_same_file(campaign):
    store = Store(campaign, threading.RLock())
    save_with_end(store, 0, content="first")
    assert files(campaign) == ["0-0-anna-200.jsonl"]
    assert db(campaign).loc[0, "status"] == "finished"

    save_with_end(store, 0, content="second", end=300)
    assert files(campaign) == ["0-0-anna-200.jsonl"]
    assert [r["annotations"][0]["text"] for _, r in lines(campaign)] == ["second"]
    assert store.record(unit(0))["annotations"][0]["text"] == "second"


def test_a_unit_with_two_lines_in_two_files_ends_with_one(campaign):
    for name, saved in (("a.jsonl", 10), ("b.jsonl", 20)):
        with open(campaign / "files" / name, "w") as f:
            f.write(json.dumps(record(0, content=name, time_last_saved=saved)) + "\n")
            f.write(json.dumps(record(1, content=name)) + "\n")
    store = Store(campaign, threading.RLock())
    assert store.record(unit(0))["annotations"][0]["text"] == "b.jsonl"

    store.save(unit(0), record(0, content="new"))
    stored = [(name, r["annotations"][0]["text"]) for name, r in lines(campaign) if r["example_idx"] == 0]
    assert stored == [("b.jsonl", "new")]


def test_later_of_two_records_by_time_last_saved_then_end(campaign):
    with open(campaign / "files" / "a.jsonl", "w") as f:
        late = record(0, content="late")
        late["metadata"]["end_timestamp"] = 900
        f.write(json.dumps(late) + "\n")
        f.write(json.dumps(record(0, content="early")) + "\n")
    assert Store(campaign, None).record(unit(0))["annotations"][0]["text"] == "late"
    assert [u for u, _ in Store(campaign, None).records()] == [unit(0)]


def test_batch_mode_names_with_end_and_per_example_with_start(campaign):
    save_with_end(Store(campaign, None), 0, end=555)
    assert files(campaign) == ["0-0-anna-555.jsonl"]

    store = Store(campaign, None, save_mode="per_example")
    save_with_end(store, 2, annotator_id="bob", end=777)
    assert "1-0-bob-100.jsonl" in files(campaign)


def test_second_unit_of_the_same_batch_joins_the_file_even_after_start_changed(campaign):
    store = Store(campaign, None, save_mode="per_example")
    save_with_end(store, 0)
    with store.transaction() as tx:
        tx.db.loc[tx.row(unit(1)), "start"] = 999
    save_with_end(store, 1)
    assert files(campaign) == ["0-0-anna-100.jsonl"]
    assert len(lines(campaign)) == 2


def test_another_annotator_in_the_same_batch_gets_their_own_file(campaign):
    store = Store(campaign, None)
    save_with_end(store, 2, annotator_id="bob")
    with store.transaction() as tx:
        tx.db.loc[tx.row(unit(3)), "annotator_id"] = "cyril"
        tx.db.loc[tx.row(unit(3)), "end"] = 300
        tx.save(unit(3), record(3, "cyril"))
    assert files(campaign) == ["1-0-bob-200.jsonl", "1-0-cyril-300.jsonl"]


# -- removing


def test_remove_deletes_the_line_frees_the_row_and_deletes_an_emptied_file(campaign):
    store = Store(campaign, None)
    save_with_end(store, 0)
    save_with_end(store, 1)
    store.remove(unit(0))
    assert [r["example_idx"] for _, r in lines(campaign)] == [1]
    row = db(campaign).loc[0]
    assert row["status"] == "free" and pd.isna(row["annotator_id"]) and pd.isna(row["start"])

    store.remove(unit(1))
    assert files(campaign) == []


def test_an_existing_empty_file_is_left_alone(campaign):
    (campaign / "files" / "empty.jsonl").write_text("")
    store = Store(campaign, None)
    save_with_end(store, 0)
    store.remove(unit(0))
    assert files(campaign) == ["empty.jsonl"]


def test_a_transaction_without_changes_writes_nothing(campaign):
    before = snapshot(campaign)
    calls = []
    with Store(campaign, None, on_change=calls.append).transaction() as tx:
        tx.row(unit(0))
    assert snapshot(campaign) == before and calls == []


def test_on_change_is_called_after_the_commit(campaign):
    calls = []
    save_with_end(Store(campaign, None, on_change=calls.append), 0)
    assert calls == [str(campaign)]


# -- refusals and failures


@pytest.mark.parametrize("annotator_id", [PREVIEW_ID, PREVIEW_ID.upper(), PLACEHOLDER_ID, "", None])
def test_reserved_and_empty_annotator_ids_are_refused(campaign, annotator_id):
    before = snapshot(campaign)
    with pytest.raises(StoreError):
        Store(campaign, None).save(unit(0), record(0, annotator_id))
    assert snapshot(campaign) == before


def test_a_record_of_another_unit_is_refused(campaign):
    with pytest.raises(StoreError):
        Store(campaign, None).save(unit(0), record(1))


def test_an_unknown_unit_is_refused(campaign):
    with pytest.raises(StoreError, match="not part of this campaign"):
        Store(campaign, None).save(unit(42), record(42))


def test_an_error_in_the_caller_writes_nothing(campaign):
    before = snapshot(campaign)
    with pytest.raises(RuntimeError):
        with Store(campaign, None).transaction() as tx:
            tx.save(unit(0), record(0))
            raise RuntimeError("output lookup failed")
    assert snapshot(campaign) == before


def prepare_two_files(campaign):
    store = Store(campaign, None)
    save_with_end(store, 0)
    save_with_end(store, 2, annotator_id="bob")
    return store


def test_failure_in_the_second_file_replace_restores_everything(campaign, monkeypatch):
    store = prepare_two_files(campaign)
    before = snapshot(campaign)
    calls = []

    def failing_replace(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("disk full")
        os.replace(src, dst)

    monkeypatch.setattr(store_module, "_replace", failing_replace)
    with pytest.raises(StoreError, match="could not be saved"):
        with store.transaction() as tx:
            tx.save(unit(0), record(0, content="changed"))
            tx.save(unit(2), record(2, "bob", content="changed"))
            tx.db.loc[tx.row(unit(1)), "end"] = 300
            tx.save(unit(1), record(1, content="new"))
    assert snapshot(campaign) == before


def test_failure_in_the_db_write_restores_the_files(campaign, monkeypatch):
    store = prepare_two_files(campaign)
    before = snapshot(campaign)

    def failing_write(db, path):
        raise OSError("disk full")

    monkeypatch.setattr(store_module, "_write_db", failing_write)
    with pytest.raises(StoreError):
        with store.transaction() as tx:
            tx.save(unit(0), record(0, content="changed"))
            tx.db.loc[tx.row(unit(3)), "annotator_id"] = "cyril"
            tx.db.loc[tx.row(unit(3)), "end"] = 300
            tx.save(unit(3), record(3, "cyril"))
            tx.remove(unit(2))
    assert snapshot(campaign) == before


# -- the lock


def test_a_nested_transaction_commits_once_with_the_outer(campaign, monkeypatch):
    writes = []
    real_write = store_module._write_db
    monkeypatch.setattr(store_module, "_write_db", lambda db, path: (writes.append(1), real_write(db, path)))
    store = Store(campaign, threading.RLock())
    with store.transaction() as outer:
        outer.db.loc[0, "end"] = 200
        with Store(campaign, threading.RLock()).transaction() as inner:
            assert inner is outer
            inner.save(unit(0), record(0))
        assert writes == [] and files(campaign) == []
    assert writes == [1] and len(lines(campaign)) == 1


def test_the_transaction_loads_the_table_inside_the_lock(campaign, monkeypatch):
    class RecordingLock:
        held = False

        def __enter__(self):
            self.held = True

        def __exit__(self, *args):
            self.held = False

    lock = RecordingLock()
    seen = []
    real_load = store_module._load_db
    monkeypatch.setattr(store_module, "_load_db", lambda path: (seen.append(lock.held), real_load(path))[1])
    with Store(campaign, lock).transaction():
        pass
    assert seen == [True]


def many_rows(path, n):
    return make_campaign(path, [(i, i // 5, f"a{i // 5}", "assigned", 100, None) for i in range(n)])


def save_many(campaign_dir, examples, rounds):
    store = Store(campaign_dir, threading.RLock())
    for r in range(rounds):
        for i in examples:
            save_with_end(store, i, annotator_id=f"a{i // 5}", content=f"{r}", end=200 + r)


def check_one_record_per_unit(campaign, n):
    stored = [r["example_idx"] for _, r in lines(campaign)]
    assert sorted(stored) == list(range(n))
    assert (db(campaign)["status"] == "finished").all()


def test_two_threads_saving_one_campaign(tmp_path):
    campaign = many_rows(tmp_path, 10)
    lock = threading.RLock()

    def run(examples):
        store = Store(campaign, lock)
        for r in range(50):
            for i in examples:
                save_with_end(store, i, annotator_id=f"a{i // 5}", content=f"{r}", end=200 + r)

    threads = [threading.Thread(target=run, args=(ex,)) for ex in ([0, 1, 5, 6], [2, 3, 4, 7, 8, 9])]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check_one_record_per_unit(campaign, 10)


@pytest.mark.skipif(store_module.fcntl is None, reason="no file lock on this platform")
def test_two_processes_saving_one_campaign(tmp_path):
    campaign = many_rows(tmp_path, 10)
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=save_many, args=(str(campaign), ex, 20)) for ex in ([0, 1, 5, 6], [2, 3, 4, 7, 8, 9])]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=120)
    assert [p.exitcode for p in procs] == [0, 0]
    check_one_record_per_unit(campaign, 10)
    # the two workers wrote into the same files without losing a line: one file per batch
    assert files(campaign) == ["0-0-a0-200.jsonl", "1-0-a1-200.jsonl"]


# -- side files

QUEUE = "redo_queue.json"
LOG = "files/revisions/revision_log.jsonl"


def test_side_files_are_written_with_the_records(campaign):
    store = Store(campaign, None)
    with store.transaction() as tx:
        assert tx.read_file(QUEUE) is None
        tx.write_file(QUEUE, '{"items": []}')
        tx.write_file(LOG, "line\n")
        assert tx.read_file(QUEUE) == '{"items": []}'
        assert not (campaign / QUEUE).exists()
        tx.db.loc[tx.row(unit(0)), "end"] = 200
        tx.save(unit(0), record(0))
    assert (campaign / QUEUE).read_text() == '{"items": []}'
    assert (campaign / LOG).read_text() == "line\n"
    assert len(lines(campaign)) == 1


def test_a_side_file_alone_is_committed_and_none_deletes_it(campaign):
    store = Store(campaign, None)
    with store.transaction() as tx:
        tx.write_file(QUEUE, "a")
    assert (campaign / QUEUE).read_text() == "a"
    with store.transaction() as tx:
        assert tx.read_file(QUEUE) == "a"
        tx.write_file(QUEUE, None)
        assert tx.read_file(QUEUE) is None
    assert not (campaign / QUEUE).exists()


def test_an_unknown_side_file_is_refused(campaign):
    with Store(campaign, None).transaction() as tx:
        for name in ("db.csv", "metadata.json", "files/x.jsonl", "../redo_queue.json"):
            with pytest.raises(StoreError):
                tx.write_file(name, "x")
            with pytest.raises(StoreError):
                tx.read_file(name)


def test_failure_in_the_db_write_restores_the_side_files(campaign, monkeypatch):
    store = prepare_two_files(campaign)
    with store.transaction() as tx:
        tx.write_file(QUEUE, "old queue")
    before = snapshot(campaign)
    monkeypatch.setattr(store_module, "_write_db", lambda db, path: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(StoreError):
        with store.transaction() as tx:
            tx.save(unit(0), record(0, content="changed"))
            tx.write_file(QUEUE, "new queue")
            tx.write_file(LOG, "new log\n")
            tx.db.loc[tx.row(unit(0)), "end"] = 999
    assert snapshot(campaign) == before


def test_failure_in_a_side_file_replace_restores_the_record_files(campaign, monkeypatch):
    store = prepare_two_files(campaign)
    before = snapshot(campaign)

    def failing_replace(src, dst):
        if dst.endswith(QUEUE):
            raise OSError("disk full")
        os.replace(src, dst)

    monkeypatch.setattr(store_module, "_replace", failing_replace)
    with pytest.raises(StoreError):
        with store.transaction() as tx:
            tx.save(unit(0), record(0, content="changed"))
            tx.write_file(LOG, "new log\n")
            tx.write_file(QUEUE, "new queue")
    assert snapshot(campaign) == before
    assert not glob.glob(str(campaign / "**" / "*.tmp-*"), recursive=True)


def test_a_nested_transaction_commits_a_side_file_once(campaign, monkeypatch):
    replaced = []
    monkeypatch.setattr(store_module, "_replace", lambda src, dst: (replaced.append(dst), os.replace(src, dst)))
    store = Store(campaign, None)
    with store.transaction() as outer:
        with store.transaction() as inner:
            inner.write_file(QUEUE, "q")
        assert outer.read_file(QUEUE) == "q"
        assert not (campaign / QUEUE).exists()
    assert [os.path.basename(p) for p in replaced] == [QUEUE]


def test_the_revision_log_is_never_read_as_a_record(campaign):
    store = Store(campaign, None)
    save_with_end(store, 0)
    with store.transaction() as tx:
        tx.write_file(LOG, json.dumps(record(1, content="archived")) + "\n")
    assert [u for u, _ in store.records()] == [unit(0)]
    assert store.record(unit(1)) is None
    with store.transaction() as tx:
        assert tx.record(unit(1)) is None


def test_the_annotation_index_ignores_the_revision_log(tmp_path, monkeypatch):
    from factgenie import workflows

    campaign_dir = make_campaign(tmp_path / "c1", [(0, 0, "anna", "assigned", 100, None)])
    (campaign_dir / "metadata.json").write_text(json.dumps({"id": "c1", "mode": "crowdsourcing"}))
    store = Store(campaign_dir, None)
    save_with_end(store, 0)
    with store.transaction() as tx:
        tx.write_file(LOG, json.dumps(record(0, content="archived")) + "\n")
    monkeypatch.setattr(workflows, "CAMPAIGN_DIR", tmp_path)
    found = workflows.get_annotation_files()
    assert len(found) == 1 and all("revisions" not in p for p in found)
