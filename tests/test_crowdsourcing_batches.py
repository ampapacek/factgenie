import threading

import pandas as pd
import pytest

import factgenie.crowdsourcing as crowdsourcing
from factgenie.campaign import ExampleStatus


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


class FakeCampaign:
    def __init__(self, db):
        self.db = db
        self.updated = 0

    def load_db(self):
        pass

    def update_db(self, db):
        self.updated += 1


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


def test_batch_selection_gets_a_real_seed(monkeypatch):
    seeds = []

    def fake_select_batch(db, seed, annotator_id):
        seeds.append(seed)
        return 2

    monkeypatch.setattr(crowdsourcing, "select_batch", fake_select_batch)
    campaign = FakeCampaign(make_two_group_db())
    batch = crowdsourcing.get_annotator_batch(FakeApp(), campaign, {"annotator_id": "c"})
    assert len(batch) == 1
    assert isinstance(seeds[0], int)
