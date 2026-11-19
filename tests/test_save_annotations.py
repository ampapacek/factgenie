"""Saving a submission through the annotation store: issues.md #2 (rows finished before records are written)
and #4 (annotations paired with rows by position), resubmits, refusals, backup import and clearing."""

import copy
import glob
import io
import json
import os
import threading
import time

import pandas as pd
import pytest
from test_campaign_config import UPSTREAM_C

import factgenie.campaign as campaign_module
import factgenie.crowdsourcing as crowdsourcing
import factgenie.workflows as workflows
from factgenie.annotation_store import unit_of
from factgenie.annotators import PREVIEW_ID
from factgenie.app import app
from factgenie.campaign import (
    CampaignMode,
    ExampleStatus,
    HumanCampaign,
    LLMCampaignEval,
)

CAMPAIGN_ID = "tmp-test-save-annotations"


class FakeScheduler:
    def add_job(self, *args, **kwargs):
        pass


@pytest.fixture
def client():
    app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": "", "annotator_aliases": []})
    with app.test_client() as client:
        yield client


def write_db(campaign_dir, rows):
    """rows: (example_idx, batch_idx, annotator_id, status)"""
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
                "start": 1700000000 if status != ExampleStatus.FREE else None,
                "end": None,
            }
            for example_idx, batch_idx, annotator_id, status in rows
        ]
    ).to_csv(campaign_dir / "db.csv", index=False)


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign_module, "CAMPAIGN_DIR", tmp_path)
    campaign_dir = tmp_path / CAMPAIGN_ID
    os.makedirs(campaign_dir / "files")
    write_db(
        campaign_dir,
        [
            (0, 0, "anna", ExampleStatus.ASSIGNED),
            (1, 0, "anna", ExampleStatus.ASSIGNED),
            (2, 0, "anna", ExampleStatus.ASSIGNED),
            (3, 1, "bob", ExampleStatus.ASSIGNED),
            (4, 1, "bob", ExampleStatus.ASSIGNED),
            (5, 2, "", ExampleStatus.FREE),
            (6, 2, "", ExampleStatus.FREE),
        ],
    )
    config = {**copy.deepcopy(UPSTREAM_C), "final_message": "Thanks!"}
    metadata = {"id": CAMPAIGN_ID, "mode": CampaignMode.CROWDSOURCING, "status": "idle", "config": config}
    (campaign_dir / "metadata.json").write_text(json.dumps(metadata))

    human_campaign = HumanCampaign(campaign_id=CAMPAIGN_ID, scheduler=FakeScheduler(), lock=app.db["lock"])
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: human_campaign)
    monkeypatch.setattr(
        workflows,
        "get_output_for_setup",
        lambda dataset, split, setup_id, example_idx, app, force_reload: {"output": f"Output {example_idx}."},
    )
    human_campaign.path = campaign_dir
    return human_campaign


def item(example_idx, batch_idx, text=None):
    return {
        "dataset": "ds",
        "split": "test",
        "setup_id": "setup",
        "example_idx": example_idx,
        "batch_idx": batch_idx,
        "annotator_group": 0,
        "annotations": [],
        "flags": [],
        "options": [],
        "sliders": [],
        "textFields": [{"label": "note", "value": text or f"about {example_idx}"}],
    }


def submit(client, annotator_id, annotation_set):
    data = {"campaign_id": CAMPAIGN_ID, "annotator_id": annotator_id, "annotation_set": annotation_set}
    return client.post("/submit_annotations", json=data).get_json()


def import_backup(client, annotator_id, annotation_set):
    backup = {"campaign_id": CAMPAIGN_ID, "annotator_id": annotator_id, "annotation_set": annotation_set}
    backup["timestamp"] = "t"
    upload = {"backup_file": (io.BytesIO(json.dumps(backup).encode()), "backup.json")}
    return client.post("/import_annotations", data=upload, content_type="multipart/form-data").get_json()


def stored(campaign):
    out = []
    for path in sorted(glob.glob(str(campaign.path / "files" / "*.jsonl"))):
        with open(path) as f:
            out += [(os.path.basename(path), json.loads(line)) for line in f if line.strip()]
    return out


def db(campaign):
    return pd.read_csv(campaign.path / "db.csv", dtype={"annotator_id": str})


def snapshot(campaign):
    out = {}
    for path in sorted(glob.glob(str(campaign.path / "**"), recursive=True)):
        if os.path.isfile(path) and not path.endswith(".lock"):
            with open(path, "rb") as f:
                out[os.path.relpath(path, campaign.path)] = f.read()
    return out


def test_items_sent_in_reverse_order_land_on_their_rows(client, campaign):
    answer = submit(client, "anna", [item(2, 0), item(1, 0), item(0, 0)])
    assert answer["success"] is True
    for _, record in stored(campaign):
        assert record["text_fields"][0]["value"] == f"about {record['example_idx']}"
        assert record["output"] == f"Output {record['example_idx']}."
    assert sorted(r["example_idx"] for _, r in stored(campaign)) == [0, 1, 2]
    assert list(db(campaign)["status"][:3]) == [ExampleStatus.FINISHED] * 3


def test_a_failing_output_lookup_saves_nothing(client, campaign, monkeypatch):
    def lookup(dataset, split, setup_id, example_idx, app, force_reload):
        return None if example_idx == 2 else {"output": "Output."}

    monkeypatch.setattr(workflows, "get_output_for_setup", lookup)
    before = snapshot(campaign)
    answer = submit(client, "anna", [item(0, 0), item(1, 0), item(2, 0)])
    assert answer["success"] is False and "No output found" in answer["error"]
    assert snapshot(campaign) == before
    assert (db(campaign)["status"][:3] == ExampleStatus.ASSIGNED).all()


def test_an_exception_in_the_lookup_saves_nothing(client, campaign, monkeypatch):
    def lookup(dataset, split, setup_id, example_idx, app, force_reload):
        if example_idx == 2:
            raise RuntimeError("output index broken")
        return {"output": "Output."}

    monkeypatch.setattr(workflows, "get_output_for_setup", lookup)
    before = snapshot(campaign)
    answer = submit(client, "anna", [item(0, 0), item(1, 0), item(2, 0)])
    assert answer["success"] is False and "could not be saved" in answer["error"]
    assert snapshot(campaign) == before


def test_the_same_batch_submitted_twice_keeps_one_file_with_the_second_content(client, campaign):
    assert submit(client, "anna", [item(i, 0, "first") for i in range(3)])["success"] is True
    time.sleep(1.1)  # a later `end`, which named a second file before the store
    assert submit(client, "anna", [item(i, 0, "second") for i in range(3)])["success"] is True
    records = stored(campaign)
    assert len({name for name, _ in records}) == 1
    assert sorted(r["example_idx"] for _, r in records) == [0, 1, 2]
    assert {r["text_fields"][0]["value"] for _, r in records} == {"second"}


@pytest.mark.parametrize(
    "annotation_set",
    [
        [item(0, 0), item(1, 0)],  # a row of the batch is missing
        [item(0, 0), item(1, 0), item(2, 0), item(3, 1)],  # an item of another batch
        [item(0, 0), item(1, 0), item(1, 0)],  # an item sent twice
        [item(0, 0), item(1, 0), item(2, 0), item(9, 0)],  # an example that is not in the campaign
    ],
)
def test_a_set_that_does_not_cover_exactly_one_batch_is_refused(client, campaign, annotation_set):
    before = snapshot(campaign)
    answer = submit(client, "anna", annotation_set)
    assert answer["success"] is False
    assert snapshot(campaign) == before


def test_another_annotators_batch_is_refused(client, campaign):
    before = snapshot(campaign)
    answer = submit(client, "anna", [item(3, 1), item(4, 1)])
    assert answer["success"] is False and "not assigned" in answer["error"]
    assert snapshot(campaign) == before


def test_a_free_batch_is_refused_for_a_normal_submit(client, campaign):
    answer = submit(client, "anna", [item(5, 2), item(6, 2)])
    assert answer["success"] is False


def test_backup_import_into_a_free_batch_gives_the_rows_to_the_backups_annotator(client, campaign):
    answer = import_backup(client, "Cyril", [item(5, 2), item(6, 2)])
    assert answer["success"] is True
    rows = db(campaign).iloc[5:7]
    assert list(rows["annotator_id"]) == ["Cyril", "Cyril"]
    assert list(rows["status"]) == [ExampleStatus.FINISHED] * 2
    assert {r["metadata"]["annotator_id"] for _, r in stored(campaign)} == {"Cyril"}


def test_backup_import_into_the_same_annotators_batch_is_saved(client, campaign):
    assert import_backup(client, "Anna", [item(i, 0) for i in range(3)])["success"] is True
    assert len(stored(campaign)) == 3


def test_backup_import_into_a_batch_held_by_someone_else_is_refused(client, campaign):
    before = snapshot(campaign)
    answer = import_backup(client, "Cyril", [item(3, 1), item(4, 1)])
    assert answer["success"] is False and "Batch 1" in answer["error"]
    assert snapshot(campaign) == before


def test_idle_time_frees_the_rows_through_the_store_under_the_app_lock(campaign):
    campaign.metadata["config"]["idle_time"] = 1
    with campaign.store().transaction() as tx:
        tx.db.loc[3, "end"] = 1700000100
        tx.save(unit_of(tx.db.loc[3]), workflows_record(campaign, tx.db.loc[3]))
        tx.db.loc[3, "status"] = ExampleStatus.ASSIGNED  # a record of a row that is still assigned (killed save)

    # the scheduler thread holds the app lock and opens a nested store transaction
    done = threading.Event()
    thread = threading.Thread(target=lambda: (campaign.check_idle_time(), done.set()))
    thread.start()
    thread.join(timeout=10)
    assert done.is_set()

    rows = db(campaign)
    assert list(rows["status"]) == [ExampleStatus.FREE] * 7
    assert stored(campaign) == []


def workflows_record(campaign, row):
    content = {"output": "Output.", "annotations": []}
    return workflows.build_record(CampaignMode.CROWDSOURCING, campaign, row, content)


def test_clearing_one_llm_example_removes_its_line_from_the_run_file(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign_module, "CAMPAIGN_DIR", tmp_path)
    monkeypatch.setattr(workflows, "CAMPAIGN_DIR", tmp_path)
    campaign_dir = tmp_path / "llm"
    os.makedirs(campaign_dir)
    rows = [(0, 0, "model-llm", ExampleStatus.FINISHED), (1, 1, "model-llm", ExampleStatus.FINISHED)]
    write_db(campaign_dir, rows)
    metadata = {"id": "llm", "mode": CampaignMode.LLM_EVAL, "status": "finished", "last_run": 5, "config": {}}
    (campaign_dir / "metadata.json").write_text(json.dumps(metadata))
    llm = LLMCampaignEval("llm")
    for i in (0, 1):
        workflows.save_record(CampaignMode.LLM_EVAL, llm, llm.db.loc[i], {"output": "o", "annotations": []})
    [run_file] = glob.glob(str(campaign_dir / "files" / "*.jsonl"))

    llm.clear_output(1)

    with open(run_file) as f:
        assert [json.loads(line)["example_idx"] for line in f] == [0]
    assert list(pd.read_csv(campaign_dir / "db.csv")["status"]) == [ExampleStatus.FINISHED, ExampleStatus.FREE]
    assert json.loads((campaign_dir / "metadata.json").read_text())["status"] == "idle"


# -- 7d: the read-only preview


def test_a_preview_submit_answers_read_only_and_writes_nothing(client, campaign):
    before = snapshot(campaign)
    answer = submit(client, PREVIEW_ID, [item(i, 0) for i in range(3)])
    assert answer["success"] is True
    assert "Thanks!" in answer["message"]
    assert "This is a preview. No annotations were saved." in answer["message"]
    assert snapshot(campaign) == before


def test_a_preview_submit_is_checked_like_a_real_one(client, campaign):
    before = snapshot(campaign)
    answer = submit(client, PREVIEW_ID, [item(0, 0), item(1, 0)])
    assert answer["success"] is False and "do not cover batch 0" in answer["error"]
    assert snapshot(campaign) == before


def test_the_store_refuses_the_preview_id_if_a_route_forgets_it(client, campaign):
    before = snapshot(campaign)
    with app.test_request_context():
        answer = crowdsourcing.save_annotations(app, CAMPAIGN_ID, [item(i, 0) for i in range(3)], PREVIEW_ID)
    assert answer.json["success"] is False
    assert snapshot(campaign) == before


def test_the_preview_button_opens_the_lowest_batch(client, campaign, monkeypatch):
    write_db(campaign.path, [(0, 3, "", ExampleStatus.FREE), (1, 4, "", ExampleStatus.FREE)])
    html = client.get(f"/crowdsourcing/detail/{CAMPAIGN_ID}").get_data(as_text=True)
    button = html.split("Preview page")[0].rsplit("<a ", 1)[1]
    assert f"/annotate/{CAMPAIGN_ID}?batch_idx=3" in button
