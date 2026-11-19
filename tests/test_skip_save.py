import copy
import glob
import json
import logging
import os
import shutil

import pytest
from test_campaign_config import UPSTREAM_C

import factgenie.workflows as workflows
from factgenie import CAMPAIGN_DIR
from factgenie.app import app
from factgenie.campaign import ExampleStatus, HumanCampaign

TMP_CAMPAIGN = "tmp-test-skip-save"
ANNOTATOR = "annotator-1"
SPAN = {"type": 0, "text": "wrong", "start": 4, "id": "a1"}


class FakeScheduler:
    def add_job(self, *args, **kwargs):
        pass


@pytest.fixture
def client():
    app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": ""})
    with app.test_client() as client:
        yield client


@pytest.fixture
def campaign(monkeypatch):
    campaign_dir = os.path.join(CAMPAIGN_DIR, TMP_CAMPAIGN)
    assert not os.path.exists(campaign_dir)
    os.makedirs(os.path.join(campaign_dir, "files"))
    with open(os.path.join(campaign_dir, "db.csv"), "w") as f:
        f.write("dataset,split,setup_id,example_idx,batch_idx,annotator_group,annotator_id,status,start,end\n")
        for example_idx in (0, 1):
            f.write(f"ds,test,setup,{example_idx},0,0,{ANNOTATOR},{ExampleStatus.ASSIGNED},1700000000,\n")
    config = {**copy.deepcopy(UPSTREAM_C), "skip": {"label": "Skip this example", "reason": True}}
    metadata = {"id": TMP_CAMPAIGN, "mode": "crowdsourcing", "status": "idle", "config": config}
    with open(os.path.join(campaign_dir, "metadata.json"), "w") as f:
        json.dump(metadata, f, indent=4)

    human_campaign = HumanCampaign(campaign_id=TMP_CAMPAIGN, scheduler=FakeScheduler())
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: human_campaign)
    monkeypatch.setattr(
        workflows,
        "get_output_for_setup",
        lambda dataset, split, setup_id, example_idx, app, force_reload: {"output": f"Output {example_idx}."},
    )
    yield human_campaign
    shutil.rmtree(campaign_dir)


def entry(example_idx, **changes):
    out = {
        "dataset": "ds",
        "split": "test",
        "setup_id": "setup",
        "example_idx": example_idx,
        "batch_idx": 0,
        "annotator_group": 0,
        "annotations": [],
        "flags": [],
        "options": [],
        "sliders": [],
        "textFields": [],
        "timeLastSaved": 1700000100,
        "timeLastAccessed": 1700000050,
    }
    out.update(changes)
    return out


def submit(client, annotation_set):
    data = {"campaign_id": TMP_CAMPAIGN, "annotator_id": ANNOTATOR, "annotation_set": annotation_set}
    answer = client.post("/submit_annotations", json=data).get_json()
    assert answer["success"] is True
    [path] = glob.glob(os.path.join(CAMPAIGN_DIR, TMP_CAMPAIGN, "files", "*.jsonl"))
    with open(path) as f:
        return path, [json.loads(line) for line in f]


def test_skipped_and_normal_entry_are_saved(client, campaign):
    annotation_set = [entry(0, skipped=True, skipReason=" No data. "), entry(1, annotations=[SPAN])]
    path, records = submit(client, annotation_set)

    skipped, normal = records
    assert skipped["skipped"] is True
    assert skipped["skip_reason"] == "No data."
    assert skipped["annotations"] == [] and skipped["output"] == "Output 0."
    assert "skipped" not in normal and "skip_reason" not in normal
    assert normal["annotations"] == [SPAN]

    rows = workflows.load_annotations_from_file(path, campaign.metadata)
    assert [row["state"] for row in rows] == ["skipped", "done"]
    assert [row["skip_reason"] for row in rows] == ["No data.", None]


def test_skipped_entry_with_a_span_saves_no_span_and_logs(client, campaign, caplog):
    with caplog.at_level(logging.WARNING, logger="factgenie"):
        _, records = submit(client, [entry(0, skipped=True, annotations=[SPAN]), entry(1)])

    assert records[0]["skipped"] is True
    assert records[0]["annotations"] == []
    problems = [r.getMessage() for r in caplog.records if "dropped: 1 span" in r.getMessage()]
    assert len(problems) == 1
    assert TMP_CAMPAIGN in problems[0]
