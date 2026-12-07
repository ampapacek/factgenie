import threading

import pandas as pd
import pytest

from factgenie.annotation_store import Store
from factgenie.campaign import ExampleStatus
from factgenie.crowdsourcing import PREVIEW_STUDY_ID, get_annotator_batch, select_batch


def make_db(groups=3, batches=4, start=lambda g, batches: g * batches):
    rows = []
    for g in range(groups):
        for b in range(batches):
            for setup in ("a", "b"):
                rows.append(
                    {
                        "dataset": "d",
                        "split": "s",
                        "example_idx": b,
                        "setup_id": setup,
                        "batch_idx": start(g, batches) + b,
                        "annotator_group": g,
                        "annotator_id": "",
                        "status": ExampleStatus.FREE,
                    }
                )
    return pd.DataFrame(rows)


def finish(db, batch_idx, annotator_id):
    mask = db["batch_idx"] == batch_idx
    db.loc[mask, "annotator_id"] = annotator_id
    db.loc[mask, "status"] = ExampleStatus.FINISHED


def take_all(db, annotators, n):
    seen = {}
    for annotator in annotators:
        seen[annotator] = []
        for _ in range(n):
            batch = select_batch(db, 1, annotator, "sequential")
            seen[annotator].append(batch)
            finish(db, batch, annotator)
    return seen


def positions(db, batch_idxs):
    return [sorted(db.loc[db["annotator_group"] == g, "batch_idx"].unique()).index(b) for g, b in batch_idxs]


@pytest.mark.parametrize("start", [lambda g, n: g * n, lambda g, n: g * (n + 1)], ids=["contiguous", "gapped"])
def test_everybody_gets_the_same_order(start):
    db = make_db(start=start)
    seen = take_all(db, ["x", "y", "z"], 4)
    group_of = dict(zip(db["batch_idx"], db["annotator_group"]))
    for batches in seen.values():
        assert positions(db, [(group_of[b], b) for b in batches]) == [0, 1, 2, 3]
    assert [group_of[b] for b in seen["x"]] == [0] * 4
    assert [group_of[b] for b in seen["y"]] == [1] * 4


def test_uneven_hand_edited_layout_uses_ranks():
    db = make_db(groups=2, batches=3)
    db["batch_idx"] = db["batch_idx"].map({0: 5, 1: 7, 2: 20, 3: 2, 4: 3, 5: 40})
    # group 0 has ids 5, 7, 20; group 1 has 2, 3, 40
    assert select_batch(db, 0, "x", "sequential") == 5
    finish(db, 5, "x")
    assert select_batch(db, 0, "y", "sequential") == 2  # group 1, position 0
    assert select_batch(db, 0, "x", "sequential") == 7  # position 1, lowest group


def test_lowest_group_is_used_first():
    db = make_db()
    assert select_batch(db, 1, "x", "sequential") == 0
    finish(db, 0, "x")
    assert select_batch(db, 1, "y", "sequential") == 4  # group 1, position 0
    assert select_batch(db, 1, "x", "sequential") == 1  # group 0, position 1


def test_never_an_example_twice():
    db = make_db()
    finish(db, 0, "x")
    # position 0 of group 1 holds the same examples as position 0 of group 0
    assert select_batch(db, 1, "x", "sequential") == 1


def test_next_position_when_all_copies_are_taken():
    db = make_db(groups=2)
    finish(db, 0, "x")
    finish(db, 4, "y")
    assert select_batch(db, 1, "z", "sequential") == 1


def test_assigned_batch_is_reused_first():
    db = make_db()
    mask = db["batch_idx"] == 6
    db.loc[mask, ["annotator_id", "status"]] = ["x", ExampleStatus.ASSIGNED]
    assert select_batch(db, 1, "x", "sequential") == 6


def test_preview_gets_position_zero_and_changes_nothing():
    db = make_db()
    finish(db, 0, "x")
    before = db.copy()
    assert select_batch(db, 1, PREVIEW_STUDY_ID, "sequential") == 4
    pd.testing.assert_frame_equal(db, before)


def test_nothing_free():
    db = make_db(groups=1, batches=1)
    finish(db, 0, "x")
    with pytest.raises(ValueError):
        select_batch(db, 1, "y", "sequential")


class FakeCampaign:
    def __init__(self, db, batch_order, campaign_dir):
        self.db = db
        self.dir = str(campaign_dir)
        db.to_csv(campaign_dir / "db.csv", index=False)
        self.metadata = {"config": {"batch_order": batch_order}}

    def store(self, lock=None):
        return Store(self.dir, lock)


class FakeApp:
    def __init__(self):
        self.db = {"lock": threading.Lock()}


def test_get_annotator_batch_follows_the_configured_order(tmp_path):
    campaign = FakeCampaign(make_db(), "sequential", tmp_path)
    app = FakeApp()
    first = get_annotator_batch(app, campaign, {"annotator_id": "x"})
    assert {e["batch_idx"] for e in first} == {0}
    finish(campaign.db, 0, "x")
    campaign.db.to_csv(tmp_path / "db.csv", index=False)
    second = get_annotator_batch(app, campaign, {"annotator_id": "x"})
    assert {e["batch_idx"] for e in second} == {1}
