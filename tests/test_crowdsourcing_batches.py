import threading

import pandas as pd
import pytest
from flask import Flask

import factgenie.annotation_store as annotation_store
import factgenie.crowdsourcing as crowdsourcing
from factgenie.campaign import ExampleStatus, HumanCampaign


def make_db(n_examples, examples_per_batch, annotators_per_example, monkeypatch):
    monkeypatch.setattr(
        crowdsourcing.workflows, "get_output_ids", lambda app, dataset, split, setup_id: list(range(n_examples))
    )
    config = {
        "examples_per_batch": examples_per_batch,
        "annotators_per_example": annotators_per_example,
        "sort_order": "keep-all",
    }
    campaign_data = [{"dataset": "ds", "split": "test", "setup_id": "setup"}]
    return crowdsourcing.generate_crowdsourcing_campaign_db(None, campaign_data, config)


@pytest.mark.parametrize("n_examples", [10, 11])
def test_batch_ids_are_contiguous(n_examples, monkeypatch):
    db = make_db(n_examples, 5, 2, monkeypatch)
    ids = sorted(db["batch_idx"].unique())
    assert ids == list(range(len(ids)))


def make_two_group_db():
    rows = []
    for batch_idx, group, example_idx in [(0, 0, 0), (1, 0, 1), (2, 1, 0), (3, 1, 1)]:
        rows.append(
            {
                "dataset": "ds",
                "split": "test",
                "setup_id": "setup",
                "example_idx": example_idx,
                "batch_idx": batch_idx,
                "annotator_group": group,
                "annotator_id": "",
                "status": ExampleStatus.FREE,
                "start": None,
                "end": None,
            }
        )
    db = pd.DataFrame(rows)
    # annotator "a" finished example 0 in group 0, annotator "b" took example 1 in group 0
    db.loc[0, ["annotator_id", "status"]] = ["a", ExampleStatus.FINISHED]
    db.loc[1, ["annotator_id", "status"]] = ["b", ExampleStatus.FINISHED]
    return db


def test_annotator_does_not_get_the_same_example_again():
    db = make_two_group_db()
    for seed in range(20):
        assert crowdsourcing.select_batch(db, seed, "a") == 3


def test_other_annotator_still_gets_any_free_example():
    db = make_two_group_db()
    chosen = {crowdsourcing.select_batch(db, seed, "c") for seed in range(20)}
    assert chosen == {2, 3}


def test_no_batch_left_when_only_taken_examples_are_free():
    db = make_two_group_db()
    db.loc[3, ["annotator_id", "status"]] = ["b", ExampleStatus.FINISHED]
    with pytest.raises(ValueError):
        crowdsourcing.select_batch(db, 0, "a")


def test_select_batch_matches_the_annotator_without_case():
    db = make_two_group_db()
    db.loc[0, "annotator_id"] = "Anna"
    # "anna" is the same person: example 0 is taken, so only batch 3 (example 1) is offered
    for seed in range(20):
        assert crowdsourcing.select_batch(db, seed, "anna") == 3

    db.loc[3, ["annotator_id", "status"]] = ["Anna", ExampleStatus.ASSIGNED]
    assert crowdsourcing.select_batch(db, 0, " anna ") == 3


@pytest.mark.parametrize(
    "service, args, expected",
    [
        ("local", {"annotatorId": " Anna  Maria "}, "Anna_Maria"),
        ("local", {}, ""),
        ("local", {"annotatorId": "FILL_YOUR_NAME_HERE"}, ""),
        ("local", {"annotatorId": "factgenie_preview"}, ""),
        ("prolific", {"PROLIFIC_PID": "a/b"}, "a_b"),
        ("prolific", {}, "factgenie_preview"),
        ("mturk", {"workerId": "  "}, "factgenie_preview"),
    ],
)
def test_get_service_ids_normalizes(service, args, expected):
    assert crowdsourcing.get_service_ids(service, args)["annotator_id"] == expected


class FakeCampaign:
    def __init__(self, db, campaign_dir):
        self.db = db
        self.dir = str(campaign_dir)
        db.to_csv(campaign_dir / "db.csv", index=False)
        self.metadata = {"config": {"batch_order": "random"}}

    def store(self, lock=None):
        return annotation_store.Store(self.dir, lock)


class FakeApp:
    def __init__(self):
        self.db = {"lock": threading.Lock()}


def test_make_seed_is_a_32_bit_number():
    seed = crowdsourcing.make_seed(1700000000, {"annotator_id": "a"})
    assert isinstance(seed, int)
    assert 0 <= seed < 2**32
    assert seed == crowdsourcing.make_seed(1700000000, {"annotator_id": "a"})
    assert seed != crowdsourcing.make_seed(1700000001, {"annotator_id": "a"})
    assert seed != crowdsourcing.make_seed(1700000000, {"annotator_id": "b"})


def test_batch_selection_gets_a_real_seed(monkeypatch, tmp_path):
    seeds = []

    def fake_select_batch(db, seed, annotator_id, batch_order):
        seeds.append(seed)
        return 2

    monkeypatch.setattr(crowdsourcing, "select_batch", fake_select_batch)
    campaign = FakeCampaign(make_two_group_db(), tmp_path)
    batch = crowdsourcing.get_annotator_batch(FakeApp(), campaign, {"annotator_id": "c"})
    assert len(batch) == 1
    assert isinstance(seeds[0], int)


class RecordingLock:
    """A lock that remembers whether it is held, so that tests can see what runs inside it."""

    def __init__(self):
        self.held = False

    def __enter__(self):
        self.held = True

    def __exit__(self, *args):
        self.held = False


def test_get_annotator_batch_loads_and_writes_inside_the_lock(monkeypatch, tmp_path):
    app = FakeApp()
    app.db["lock"] = RecordingLock()
    campaign = FakeCampaign(make_two_group_db(), tmp_path)
    events = record_store_io(monkeypatch, app.db["lock"])
    batch = crowdsourcing.get_annotator_batch(app, campaign, {"annotator_id": "c"})
    assert len(batch) == 1
    assert events == [("load", True), ("write", True)]
    assert list(campaign.db["annotator_id"]).count("c") == 1


def test_save_annotations_loads_and_writes_inside_the_lock(monkeypatch, tmp_path):
    app = FakeApp()
    app.db["lock"] = RecordingLock()
    app.config = {"annotator_aliases": []}
    campaign = make_clearing_campaign(app.db["lock"], tmp_path)
    campaign.campaign_id = "campaign"
    campaign.metadata = {"id": "campaign", "config": {"final_message": "Thanks"}}
    campaign.db.loc[2, ["annotator_id", "status"]] = ["c", ExampleStatus.ASSIGNED]
    campaign.db.to_csv(tmp_path / "db.csv", index=False)
    monkeypatch.setattr(crowdsourcing.workflows, "load_campaign", lambda app, campaign_id: campaign)
    monkeypatch.setattr(crowdsourcing.workflows, "get_output_for_setup", lambda **kwargs: {"output": "Output."})
    events = record_store_io(monkeypatch, app.db["lock"])

    item = {"dataset": "ds", "split": "test", "setup_id": "setup", "example_idx": 0, "annotator_group": 1}
    with Flask("test").app_context():
        answer = crowdsourcing.save_annotations(app, "campaign", [item], "c")
    assert answer.json["success"] is True
    assert events == [("load", True), ("write", True)]


def test_check_idle_time_decides_and_frees_inside_the_lock(monkeypatch, tmp_path):
    lock = RecordingLock()
    campaign = make_clearing_campaign(lock, tmp_path)
    campaign.campaign_id = "campaign"
    campaign.metadata = {"config": {"idle_time": 1}}
    campaign.db.loc[2, ["annotator_id", "status", "start"]] = ["c", ExampleStatus.ASSIGNED, 1700000000]
    campaign.db.to_csv(tmp_path / "db.csv", index=False)
    events = record_store_io(monkeypatch, lock)
    campaign.check_idle_time()
    assert events == [("load", True), ("write", True)]
    assert campaign.events == []
    assert campaign.db.loc[2, "status"] == ExampleStatus.FREE


def make_clearing_campaign(lock, tmp_path):
    campaign = object.__new__(HumanCampaign)
    campaign.lock = lock
    campaign.dir = str(tmp_path)
    campaign.db_path = str(tmp_path / "db.csv")
    campaign.metadata = {}
    campaign.update_metadata = lambda: None
    campaign.db = make_two_group_db()
    campaign.db.to_csv(tmp_path / "db.csv", index=False)
    campaign.events = []

    def load_db():
        campaign.events.append(("load", lock.held))

    def update_db(db):
        campaign.events.append(("write", lock.held))

    campaign.load_db = load_db
    campaign.update_db = update_db
    return campaign


def record_store_io(monkeypatch, lock):
    """Make the annotation store note whether it reads and writes db.csv while the lock is held."""
    events = []
    real_load, real_write = annotation_store._load_db, annotation_store._write_db

    def load(path):
        events.append(("load", lock.held))
        return real_load(path)

    def write(db, path):
        events.append(("write", lock.held))
        real_write(db, path)

    monkeypatch.setattr(annotation_store, "_load_db", load)
    monkeypatch.setattr(annotation_store, "_write_db", write)
    return events


def test_clear_all_outputs_loads_and_writes_inside_the_lock(tmp_path, monkeypatch):
    lock = RecordingLock()
    campaign = make_clearing_campaign(lock, tmp_path)
    events = record_store_io(monkeypatch, lock)
    campaign.clear_all_outputs()
    assert events == [("load", True), ("write", True)]
    assert list(campaign.db["status"]) == [ExampleStatus.FREE] * 4


def test_clear_output_reloads_and_writes_inside_the_lock(tmp_path, monkeypatch):
    lock = RecordingLock()
    campaign = make_clearing_campaign(lock, tmp_path)
    events = record_store_io(monkeypatch, lock)
    campaign.clear_output(0)
    assert campaign.events == [("load", True)]
    assert events == [("load", True), ("write", True)]
