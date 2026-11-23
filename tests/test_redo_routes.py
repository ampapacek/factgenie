"""Redo through the app: serving redo items on the annotation link, the redo save, the admin routes."""

import copy
import glob
import json
import os
import shutil

import pandas as pd
import pytest
from test_campaign_config import UPSTREAM_C

import factgenie.crowdsourcing as crowdsourcing
import factgenie.workflows as workflows
from factgenie import CAMPAIGN_DIR, redo
from factgenie.annotation_store import Unit
from factgenie.annotators import Registry
from factgenie.app import app
from factgenie.campaign import ExampleStatus, HumanCampaign

TMP_CAMPAIGN = "tmp-test-redo-routes"
CAMPAIGN_DIR_TMP = os.path.join(CAMPAIGN_DIR, TMP_CAMPAIGN)


class FakeScheduler:
    def add_job(self, *args, **kwargs):
        pass


@pytest.fixture
def client():
    app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": "", "annotator_aliases": []})
    with app.test_client() as client:
        yield client


def unit(example_idx):
    return Unit(0, "d", "s", "x", example_idx)


ROWS = [
    # example_idx, batch_idx, annotator_id, status
    (0, 0, "ann-1", ExampleStatus.FINISHED),
    (1, 0, "ann-1", ExampleStatus.FINISHED),
    (2, 1, "ann-2", ExampleStatus.FINISHED),
    (3, 2, "ann-2", ExampleStatus.ASSIGNED),
    (4, 3, "", ExampleStatus.FREE),
]


@pytest.fixture
def campaign(monkeypatch):
    assert not os.path.exists(CAMPAIGN_DIR_TMP)
    os.makedirs(os.path.join(CAMPAIGN_DIR_TMP, "files"))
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
                "start": 100 if annotator_id else None,
                "end": 200 if status == ExampleStatus.FINISHED else None,
            }
            for example_idx, batch_idx, annotator_id, status in ROWS
        ]
    ).to_csv(os.path.join(CAMPAIGN_DIR_TMP, "db.csv"), index=False)
    config = {**copy.deepcopy(UPSTREAM_C), "final_message": "Thanks!"}
    metadata = {"id": TMP_CAMPAIGN, "mode": "crowdsourcing", "status": "idle", "config": config}
    with open(os.path.join(CAMPAIGN_DIR_TMP, "metadata.json"), "w") as f:
        json.dump(metadata, f, indent=4)
    crowdsourcing.create_crowdsourcing_page(TMP_CAMPAIGN, config)
    for name in ("ann-1", "ann-2"):
        Registry(CAMPAIGN_DIR_TMP).register(name)

    human = HumanCampaign(campaign_id=TMP_CAMPAIGN, scheduler=FakeScheduler(), lock=app.db["lock"])
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: human)
    monkeypatch.setattr(workflows, "refresh_indexes", lambda app: None)
    monkeypatch.setattr(
        workflows,
        "get_output_for_setup",
        lambda dataset, split, setup_id, example_idx, app, force_reload: {"output": f"Current output {example_idx}."},
    )
    with human.store().transaction() as tx:
        for example_idx, _, annotator_id, status in ROWS:
            if status == ExampleStatus.FINISHED:
                row = tx.db.loc[tx.row(unit(example_idx))]
                content = {
                    "annotations": [
                        {"type": 0, "start": 0, "text": "Stored"},
                        {"type": 7, "start": 7, "text": "output"},
                    ],
                    "flags": [],
                    "options": [],
                    "sliders": [],
                    "text_fields": [{"label": "Comment", "value": f"old {example_idx}"}],
                    "output": f"Stored output {example_idx}.",
                }
                tx.save(unit(example_idx), workflows.build_record("crowdsourcing", human, row, content))
    yield human
    shutil.rmtree(CAMPAIGN_DIR_TMP)


def queue_units(human, units, instruction=""):
    with human.store().transaction() as tx:
        return redo.add(tx, units, instruction)


def queue():
    return redo.read(CAMPAIGN_DIR_TMP)


def page_set(html):
    return json.loads(html.split("window.annotation_set = ")[1].split(";\n")[0])


def page_redo_mode(html):
    return json.loads(html.split("window.redo_mode = ")[1].split(";\n")[0])


def snapshot():
    out = {}
    for p in sorted(glob.glob(os.path.join(CAMPAIGN_DIR_TMP, "**"), recursive=True)):
        if os.path.isfile(p) and not p.endswith(".lock") and "/pages/" not in p:
            with open(p, "rb") as f:
                out[os.path.relpath(p, CAMPAIGN_DIR_TMP)] = f.read()
    return out


# -- serving


def test_the_annotation_link_serves_pending_redo_items_filled_from_the_record(client, campaign):
    queue_units(campaign, [unit(1), unit(0)], "look again")
    before = snapshot()
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=ANN-1").get_data(as_text=True)
    assert page_redo_mode(html) is True
    items = page_set(html)
    assert [i["example_idx"] for i in items] == [0, 1]
    first = items[0]
    assert first["saved"] is False
    assert first["redo"]["instruction"] == "look again" and first["redo"]["status"] == "pending"
    assert first["textFields"] == [{"label": "Comment", "value": "old 0"}]
    assert first["output"] == "Stored output 0."
    # the span of a category the campaign does not have is dropped
    assert [a["text"] for a in first["annotations"]] == ["Stored"]
    # nothing is assigned or written
    assert snapshot() == before


def test_an_annotator_without_redo_items_gets_normal_work(client, campaign):
    queue_units(campaign, [unit(0)])
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=ann-2").get_data(as_text=True)
    assert page_redo_mode(html) is False
    assert [i["example_idx"] for i in page_set(html)] == [3]


def test_redo_1_adds_the_redone_items(client, campaign):
    queue_units(campaign, [unit(0), unit(1)])
    with campaign.store().transaction() as tx:
        redo.save(tx, queue()["items"][0]["redo_id"], "ann-1")
    items = page_set(client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=ann-1").get_data(as_text=True))
    assert [i["example_idx"] for i in items] == [1]
    items = page_set(client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=ann-1&redo=1").get_data(as_text=True))
    assert [(i["example_idx"], i["saved"]) for i in items] == [(0, True), (1, False)]


def test_the_preview_never_gets_redo_items(client, campaign):
    queue_units(campaign, [unit(0)])
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?batch_idx=0").get_data(as_text=True)
    assert page_redo_mode(html) is False
    assert not any("redo" in i for i in page_set(html))
