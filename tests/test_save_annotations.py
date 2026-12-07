"""Saving a submission through the annotation store: records are written before rows are marked finished,
annotations are matched to rows by unit (not by position), resubmits, refusals, backup import and clearing."""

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

import factgenie.annotation_store as annotation_store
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
    assert answer["success"] is False and "given to another annotator" in answer["error"]
    assert answer["reason"] == "not_assigned"
    assert snapshot(campaign) == before


def test_a_batch_freed_by_the_idle_check_is_taken_back_by_a_normal_submit(client, campaign):
    answer = submit(client, "anna", [item(5, 2), item(6, 2)])
    assert answer["success"] is True
    rows = db(campaign).iloc[5:7]
    assert list(rows["annotator_id"]) == ["anna", "anna"]
    assert list(rows["status"]) == [ExampleStatus.FINISHED] * 2
    assert {r["metadata"]["annotator_id"] for _, r in stored(campaign) if r["example_idx"] in (5, 6)} == {"anna"}


def test_a_batch_freed_and_then_given_to_another_annotator_is_refused(client, campaign):
    # the idle check freed anna's batch and bob was given it before she submits
    rows = db(campaign)
    rows.loc[[0, 1, 2], "annotator_id"] = "bob"
    rows.to_csv(campaign.path / "db.csv", index=False)
    before = snapshot(campaign)
    answer = submit(client, "anna", [item(i, 0) for i in range(3)])
    assert answer["success"] is False and answer["reason"] == "not_assigned"
    assert "Download them" in answer["error"]
    assert snapshot(campaign) == before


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


# -- 7c: saving after each example


@pytest.fixture
def per_example(campaign):
    campaign.metadata["config"]["save_mode"] = "per_example"
    return campaign


def save_item(client, annotator_id, annotation):
    data = {"campaign_id": CAMPAIGN_ID, "annotator_id": annotator_id, "annotation": annotation}
    return client.post("/save_annotation_item", json=data).get_json()


def batch_of(campaign, annotator_id, **kwargs):
    return crowdsourcing.get_annotator_batch(app, campaign, {"annotator_id": annotator_id}, **kwargs)


def test_per_example_save_one_example_then_reload(client, per_example):
    answer = save_item(client, "anna", item(0, 0))
    assert answer["success"] is True and answer["final_message"] == "<p>Thanks!</p>"
    assert answer["item"]["example_idx"] == 0

    rows = db(per_example)
    assert list(rows["status"][:3]) == [ExampleStatus.FINISHED, ExampleStatus.ASSIGNED, ExampleStatus.ASSIGNED]
    assert len(stored(per_example)) == 1

    # the reload keeps the saved row as it is and sends it with its content; the others stay assigned
    start_before = list(rows["start"][:3])
    served = batch_of(per_example, "anna")
    assert [i.get("saved", False) for i in served] == [True, False, False]
    assert served[0]["textFields"] == [{"label": "note", "value": "about 0"}]
    rows = db(per_example)
    assert list(rows["status"][:3]) == [ExampleStatus.FINISHED, ExampleStatus.ASSIGNED, ExampleStatus.ASSIGNED]
    assert list(rows["start"][:1]) == start_before[:1]


def test_per_example_resave_replaces_the_record_in_place(client, per_example):
    save_item(client, "anna", item(0, 0, text="first"))
    name = stored(per_example)[0][0]
    assert save_item(client, "anna", item(0, 0, text="second"))["success"] is True
    records = stored(per_example)
    assert len(records) == 1 and records[0][0] == name
    assert records[0][1]["text_fields"] == [{"label": "note", "value": "second"}]


def test_per_example_save_all_and_finish_saves_the_rest(client, per_example):
    save_item(client, "anna", item(0, 0))
    answer = submit(client, "anna", [item(1, 0), item(2, 0)])
    assert answer["success"] is True
    assert list(db(per_example)["status"][:3]) == [ExampleStatus.FINISHED] * 3
    records = stored(per_example)
    assert len(records) == 3 and len({name for name, _ in records}) == 1


def test_per_example_item_of_another_annotator_or_batch_mode_is_refused(client, campaign):
    # batch mode: the route is closed
    assert save_item(client, "anna", item(0, 0))["success"] is False
    campaign.metadata["config"]["save_mode"] = "per_example"
    before = snapshot(campaign)
    assert save_item(client, "bob", item(0, 0))["success"] is False
    assert save_item(client, "anna", item(3, 1))["success"] is False
    assert snapshot(campaign) == before


def test_per_example_idle_time_frees_only_the_unsaved_rows(client, per_example):
    save_item(client, "anna", item(0, 0))
    per_example.metadata["config"]["idle_time"] = 1
    per_example.check_idle_time()
    rows = db(per_example)
    assert list(rows["status"][:3]) == [ExampleStatus.FINISHED, ExampleStatus.FREE, ExampleStatus.FREE]
    assert len(stored(per_example)) == 1


def test_per_example_another_annotator_gets_only_the_freed_rows_and_their_own_file(client, per_example):
    write_db(
        per_example.path,
        [(0, 0, "anna", ExampleStatus.FINISHED), (1, 0, "", ExampleStatus.FREE), (2, 0, "", ExampleStatus.FREE)],
    )
    with per_example.store().transaction() as tx:
        tx.db.loc[0, "end"] = 1700000100
        tx.save(unit_of(tx.db.loc[0]), workflows_record(per_example, tx.db.loc[0]))
    served = batch_of(per_example, "carol")
    assert [i["example_idx"] for i in served] == [1, 2]
    assert not any(i.get("saved") for i in served)
    rows = db(per_example)
    assert list(rows["annotator_id"]) == ["anna", "carol", "carol"]
    assert list(rows["status"]) == [ExampleStatus.FINISHED, ExampleStatus.ASSIGNED, ExampleStatus.ASSIGNED]


def test_per_example_show_saved_items_serves_the_latest_batch_with_saved_rows(client, per_example):
    # nothing saved yet: the current batch
    served = batch_of(per_example, "anna", show_saved_items=True)
    assert [i["example_idx"] for i in served] == [0, 1, 2]
    assert not any(i.get("saved") for i in served)

    save_item(client, "anna", item(0, 0))
    submit(client, "anna", [item(1, 0), item(2, 0)])
    # the batch is finished: a normal page now gets a new batch, the review gets the saved one
    assert [i["batch_idx"] for i in batch_of(per_example, "anna")] == [2, 2]
    before = snapshot(per_example)
    served = batch_of(per_example, "anna", show_saved_items=True)
    assert snapshot(per_example) == before
    assert [i["example_idx"] for i in served] == [0, 1, 2]
    assert all(i["saved"] for i in served)
    assert served[2]["textFields"][0]["value"] == "about 2"


def test_per_example_is_off_for_the_preview(client, per_example):
    save_item(client, "anna", item(0, 0))
    before = snapshot(per_example)
    served = crowdsourcing.get_annotator_batch(app, per_example, {"annotator_id": PREVIEW_ID}, batch_idx=0)
    assert [i["example_idx"] for i in served] == [0, 1, 2]
    assert not any("saved" in i for i in served)
    assert snapshot(per_example) == before

    answer = save_item(client, PREVIEW_ID, item(0, 0))
    assert answer["success"] is False and "read-only" in answer["error"]
    assert snapshot(per_example) == before


def test_per_example_partly_finished_batch_shows_as_assigned_with_a_count(client, per_example):
    save_item(client, "anna", item(0, 0))
    overview = per_example.get_overview()
    assert (overview[0]["status"], overview[0]["finished_cnt"], overview[0]["example_cnt"]) == ("assigned", 1, 3)
    assert per_example.get_stats()["assigned"] == 2
    html = client.get(f"/crowdsourcing/detail/{CAMPAIGN_ID}").get_data(as_text=True)
    assert "assigned 1/3" in html


def test_the_annotation_page_has_the_per_example_controls(tmp_path, monkeypatch, per_example):
    monkeypatch.setattr(crowdsourcing, "CAMPAIGN_DIR", str(tmp_path))
    crowdsourcing.create_crowdsourcing_page(CAMPAIGN_ID, per_example.metadata["config"])
    page = (tmp_path / CAMPAIGN_ID / "pages" / "annotate.html").read_text()
    for needle in ("per-example-finish-modal", "per-example-hint", "review-saved-link", "static/js/per-example.js"):
        assert needle in page
    assert "window.show_saved_items" in page


# -- text lists

TEXT_LIST = {
    "label": "Missing",
    "empty_confirmation": True,
    "choice_groups": [{"label": "Seen", "options": ["Yes", "No"]}],
}


def with_lists(annotation, items=None, confirmed=False):
    annotation["textLists"] = [{"label": "Missing", "empty_confirmed": confirmed, "items": items or []}]
    return annotation


def test_text_lists_are_saved_per_example_and_served_back(client, per_example):
    per_example.metadata["config"]["text_lists"] = [TEXT_LIST]
    sent = [{"id": "i1", "text": "Opening hours", "choices": [{"label": "Seen", "values": ["No"]}]}, {"text": " "}]
    assert save_item(client, "anna", with_lists(item(0, 0), sent))["success"] is True
    ((_, record),) = stored(per_example)
    assert record["text_lists"] == [
        {"label": "Missing", "empty_confirmed": False, "items": [sent[0]]},
    ]
    served = batch_of(per_example, "anna")
    assert served[0]["textLists"] == record["text_lists"]


def test_text_lists_are_saved_in_a_batch(client, campaign):
    campaign.metadata["config"]["text_lists"] = [TEXT_LIST]
    answer = submit(
        client,
        "anna",
        [with_lists(item(0, 0), [{"text": "Price"}]), with_lists(item(1, 0), confirmed=True), item(2, 0)],
    )
    assert answer["success"] is True
    lists = [record["text_lists"] for _, record in stored(campaign)]
    assert [t[0]["items"][0]["text"] if t[0]["items"] else t[0]["empty_confirmed"] for t in lists] == [
        "Price",
        True,
        False,
    ]


# -- several server processes: the store's file lock keeps them apart


def hold_other_process_transaction(campaign, change):
    """Open a store transaction the way another server process would (its own app lock, the same file lock),
    apply `change(tx)` and keep the transaction open until the returned event is set."""
    other_store = annotation_store.Store(campaign.path, lock=threading.Lock())
    inside, release = threading.Event(), threading.Event()

    def run():
        with other_store.transaction() as tx:
            change(tx)
            inside.set()
            release.wait(10)

    thread = threading.Thread(target=run)
    thread.start()
    assert inside.wait(10)
    return thread, release


def run_while_held(campaign, change, action):
    """Run `action` in a thread while another process holds a transaction, then let that one commit."""
    other, release = hold_other_process_transaction(campaign, change)
    result = {}
    worker = threading.Thread(target=lambda: result.update(value=action()))
    worker.start()
    worker.join(0.5)  # without the file lock, the action is done by now
    release.set()
    other.join(10)
    worker.join(10)
    assert not worker.is_alive()
    return result.get("value")


def test_assignment_waits_for_a_transaction_of_another_process(campaign):
    write_db(campaign.path, [(0, 0, "", ExampleStatus.FREE), (1, 1, "", ExampleStatus.FREE)])
    campaign.metadata["config"]["batch_order"] = "sequential"

    def other_assigns_batch_0(tx):
        tx.db.loc[0, ["annotator_id", "status", "start"]] = ["other", ExampleStatus.ASSIGNED, 1700000000]

    served = run_while_held(campaign, other_assigns_batch_0, lambda: batch_of(campaign, "me"))

    # each batch has one owner, and the page served matches the table
    assert [i["batch_idx"] for i in served] == [1]
    rows = db(campaign)
    assert list(rows["annotator_id"]) == ["other", "me"]
    assert list(rows["status"]) == [ExampleStatus.ASSIGNED] * 2
    assert list(campaign.db["annotator_id"]) == ["other", "me"]


def test_assignment_does_not_undo_a_save_of_another_process(campaign):
    def other_saves_bobs_batch(tx):
        for i in (3, 4):
            tx.db.loc[i, "end"] = 1700000100
            tx.save(unit_of(tx.db.loc[i]), workflows_record(campaign, tx.db.loc[i]))

    run_while_held(campaign, other_saves_bobs_batch, lambda: batch_of(campaign, "carol"))

    rows = db(campaign)
    assert list(rows["status"][3:5]) == [ExampleStatus.FINISHED] * 2
    assert list(rows["annotator_id"][5:7]) == ["carol", "carol"]


def test_idle_time_does_not_free_a_row_another_process_just_finished(campaign):
    campaign.metadata["config"]["idle_time"] = 1

    def other_saves_bobs_batch(tx):
        for i in (3, 4):
            tx.db.loc[i, "end"] = 1700000100
            tx.save(unit_of(tx.db.loc[i]), workflows_record(campaign, tx.db.loc[i]))

    run_while_held(campaign, other_saves_bobs_batch, campaign.check_idle_time)

    rows = db(campaign)
    # anna's idle rows are freed; bob's rows were saved in the meantime and stay finished with their records
    assert list(rows["status"]) == [ExampleStatus.FREE] * 3 + [ExampleStatus.FINISHED] * 2 + [ExampleStatus.FREE] * 2
    assert len(stored(campaign)) == 2


def test_clearing_does_not_interleave_with_a_save_of_another_process(campaign):
    def other_saves_bobs_batch(tx):
        for i in (3, 4):
            tx.db.loc[i, "end"] = 1700000100
            tx.save(unit_of(tx.db.loc[i]), workflows_record(campaign, tx.db.loc[i]))

    run_while_held(campaign, other_saves_bobs_batch, campaign.clear_all_outputs)

    # the clear runs after the save: everything is free and no record is left
    assert list(db(campaign)["status"]) == [ExampleStatus.FREE] * 7
    assert stored(campaign) == []


def test_clearing_an_external_campaign_without_a_table_removes_its_files(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign_module, "CAMPAIGN_DIR", tmp_path)
    campaign_dir = tmp_path / "ext"
    os.makedirs(campaign_dir / "files")
    (campaign_dir / "files" / "import.jsonl").write_text('{"example_idx": 0}\n')
    metadata = {"id": "ext", "mode": CampaignMode.EXTERNAL, "status": "finished", "config": {}}
    (campaign_dir / "metadata.json").write_text(json.dumps(metadata))

    campaign_module.ExternalCampaign("ext").clear_all_outputs()

    assert os.listdir(campaign_dir / "files") == []
    assert json.loads((campaign_dir / "metadata.json").read_text())["status"] == "idle"
