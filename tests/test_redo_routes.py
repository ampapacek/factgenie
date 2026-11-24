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


# -- the redo save


def page_item(example_idx, comment="new"):
    return {
        "dataset": "d",
        "split": "s",
        "setup_id": "x",
        "example_idx": example_idx,
        "batch_idx": 0,
        "annotator_group": 0,
        "annotations": [{"type": 0, "start": 0, "text": "Stored"}],
        "flags": [],
        "options": [],
        "sliders": [],
        "textFields": [{"label": "Comment", "value": comment}],
        "redo": {"id": "ignored"},
    }


def save(client, redo_id, annotator_id="ann-1", item=None, keep=False):
    data = {"campaign_id": TMP_CAMPAIGN, "annotator_id": annotator_id, "redo_id": redo_id, "item": item, "keep": keep}
    return client.post("/redo/save_item", json=data).get_json()


def stored(human, example_idx):
    return human.store().record(unit(example_idx))


def test_save_replaces_the_record_on_the_stored_output_and_keeps_end(client, campaign):
    queue_units(campaign, [unit(0), unit(1)])
    redo_id = queue()["items"][0]["redo_id"]
    answer = save(client, redo_id, "ANN-1", page_item(0))
    assert answer["success"] is True and answer["remaining"] == 1 and answer["item"]["example_idx"] == 0
    record = stored(campaign, 0)
    assert record["text_fields"] == [{"label": "Comment", "value": "new"}]
    assert record["output"] == "Stored output 0."
    assert record["metadata"]["annotator_id"] == "ann-1"
    db = pd.read_csv(os.path.join(CAMPAIGN_DIR_TMP, "db.csv"))
    assert db.loc[0, "end"] == 200 and db.loc[0, "status"] == ExampleStatus.FINISHED
    (entry,) = redo.revisions(open(os.path.join(CAMPAIGN_DIR_TMP, redo.LOG)).read())
    assert entry["record"]["text_fields"] == [{"label": "Comment", "value": "old 0"}]
    assert queue()["items"][0]["status"] == redo.COMPLETED


def test_keep_marks_the_item_done_without_a_record_change(client, campaign):
    queue_units(campaign, [unit(0)])
    before = stored(campaign, 0)
    answer = save(client, queue()["items"][0]["redo_id"], keep=True)
    assert answer["success"] is True and answer["remaining"] == 0
    assert stored(campaign, 0) == before
    assert not os.path.exists(os.path.join(CAMPAIGN_DIR_TMP, redo.LOG))


def test_refused_redo_saves_write_nothing(client, campaign):
    queue_units(campaign, [unit(0)])
    redo_id = queue()["items"][0]["redo_id"]
    before = snapshot()
    assert save(client, redo_id, "ann-2", page_item(0))["success"] is False
    assert save(client, redo_id, "ann-1", page_item(1))["success"] is False  # another example than the item
    assert save(client, "redo_unknown", "ann-1", page_item(0))["success"] is False
    assert snapshot() == before


def test_normal_saves_refuse_redo_items(client, campaign):
    queue_units(campaign, [unit(0)])
    before = snapshot()
    data = {"campaign_id": TMP_CAMPAIGN, "annotator_id": "ann-1", "annotation_set": [page_item(0), page_item(1)]}
    answer = client.post("/submit_annotations", json=data).get_json()
    assert answer["success"] is False and "one by one" in answer["error"]
    assert snapshot() == before


def test_the_redo_page_carries_the_label_schema_and_the_match_highlights(client, campaign):
    with campaign.store().transaction() as tx:
        redo.add(tx, [unit(0)], "", {unit(0): [{"field": "part:question", "op": "contains", "target": "part"}]})
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=ann-1").get_data(as_text=True)
    schema = json.loads(html.split("window.redo_label_schema = ")[1].split(";\n")[0])
    assert "part:question" in {f["name"] for f in schema["fields"]}
    assert "match-highlights.js" in html


# -- admin routes


class FakeDataset:
    part_config = {"example_label": "example"}

    def get_parts(self, example):
        return {"id": None, "texts": {}}

    def get_example(self, split, example_idx):
        return f"Input {example_idx}"

    def render(self, example):
        return f"<div>{example}</div>"


@pytest.fixture
def admin(client, campaign, monkeypatch):
    import factgenie.utils as utils
    from factgenie import annotation_tables

    annotation_tables.drop(CAMPAIGN_DIR_TMP)
    outputs = pd.DataFrame(
        [{"dataset": "d", "split": "s", "setup_id": "x", "example_idx": i, "output": f"Output {i}"} for i in range(5)]
    )
    monkeypatch.setattr(utils, "load_dataset_config", lambda: {"d": {"enabled": True}})
    monkeypatch.setattr(workflows, "generate_campaign_index", lambda app, force_reload=False: {TMP_CAMPAIGN: campaign})
    monkeypatch.setattr(workflows, "get_output_index", lambda app, force_reload=False: outputs)
    monkeypatch.setattr(workflows, "get_dataset", lambda app, dataset_id: FakeDataset())
    app.config["login"] = {"active": True, "username": "u", "password": "p"}
    client.set_cookie("auth", "u:p")
    yield client
    app.config["login"] = {"active": False}


def rows(client, conditions=()):
    return client.post(f"/redo/{TMP_CAMPAIGN}/rows", json={"conditions": list(conditions)}).get_json()


def test_admin_routes_need_login(client, campaign):
    app.config["login"] = {"active": True, "username": "u", "password": "p"}
    try:
        for method, url in (
            ("post", "rows"),
            ("post", "items"),
            ("post", "cancel"),
            ("get", "queue.json"),
            ("get", "revisions.json"),
        ):
            response = getattr(client, method)(f"/redo/{TMP_CAMPAIGN}/{url}", json={})
            assert response.status_code == 302 and response.location.endswith("/login"), url
    finally:
        app.config["login"] = {"active": False}


def test_rows_list_only_finished_units_with_records_and_mark_queued_ones(admin, campaign):
    queue_units(campaign, [unit(1)])
    answer = rows(admin)
    assert answer["success"] is True
    assert [(r["example_idx"], r["state"]) for r in answer["rows"]] == [(0, "done"), (1, "done"), (2, "done")]
    by_idx = {r["example_idx"]: r for r in answer["rows"]}
    assert by_idx[1]["redo"]["status"] == "pending" and by_idx[0]["redo"] is None
    assert by_idx[2]["annotator"]["key"] == "a2" and by_idx[2]["batch_idx"] == 1
    assert {f["name"] for f in answer["schema"]["fields"]} >= {"span_text", "annotation_state"}
    assert [c["pending"] for c in answer["counts"]] == [1]


def test_rows_follow_the_filter(admin, campaign):
    answer = rows(admin, [{"field": "text_field", "op": "contains", "value": "x"}])
    assert answer["success"] is True  # an unknown field is dropped
    answer = rows(admin, [{"field": "annotator", "op": "eq", "value": f"{TMP_CAMPAIGN}/a2"}])
    assert [r["example_idx"] for r in answer["rows"]] == [2]
    assert answer["rows"][0]["matches"][0]["annotator"]["key"] == "a2"


def test_items_store_server_side_matches_and_refuse_unfinished_rows(admin, campaign):
    sent = [
        {**unit(0)._asdict(), "matches": [{"field": "invented"}]},
        unit(3)._asdict(),
    ]
    conditions = [{"field": "span_text", "op": "contains", "value": "Stored"}]
    data = {"units": sent, "conditions": conditions, "instruction": "again", "matches": {"x": 1}}
    answer = admin.post(f"/redo/{TMP_CAMPAIGN}/items", json=data).get_json()
    assert answer["success"] is True and answer["added"] == 1
    assert answer["refused"][0]["unit"]["example_idx"] == 3
    (item,) = queue()["items"]
    assert item["annotator_id"] == "ann-1" and item["instruction"] == "again"
    assert [m["field"] for m in item["matches"]] == ["span_text"]
    assert "annotator" not in item["matches"][0] and item["matches"][0]["matched_text"] == "Stored"


def test_cancel_and_downloads(admin, campaign):
    queue_units(campaign, [unit(0), unit(1)])
    with campaign.store().transaction() as tx:
        redo.save(tx, queue()["items"][1]["redo_id"], "ann-1", None)
    ids = [i["redo_id"] for i in queue()["items"]]
    assert admin.post(f"/redo/{TMP_CAMPAIGN}/cancel", json={"redo_ids": ids}).get_json() == {
        "success": True,
        "cancelled": 1,
    }
    downloaded = admin.get(f"/redo/{TMP_CAMPAIGN}/queue.json")
    assert "attachment" in downloaded.headers["Content-Disposition"]
    assert [i["status"] for i in downloaded.get_json()["items"]] == ["cancelled", "completed"]
    assert admin.get(f"/redo/{TMP_CAMPAIGN}/revisions.json").get_json() == []


def test_the_campaign_page_has_the_redo_section(admin, campaign):
    html = admin.get(f"/crowdsourcing/detail/{TMP_CAMPAIGN}").get_data(as_text=True)
    assert 'id="redo-section"' in html and "redo-admin.js" in html
    assert f"/redo/{TMP_CAMPAIGN}/queue.json" in html and f"/redo/{TMP_CAMPAIGN}/revisions.json" in html
    assert ".csv" not in html.split('id="redo-section"')[1].split("</table>")[0]


# -- clearing


def test_clearing_one_batch_cancels_its_pending_items(client, campaign):
    queue_units(campaign, [unit(0), unit(2)])
    assert client.post("/clear_output", json={"campaignId": TMP_CAMPAIGN, "idx": 0}).get_json()["success"] is True
    statuses = {i["example_idx"]: i["status"] for i in queue()["items"]}
    assert statuses == {0: redo.CANCELLED, 2: redo.PENDING}


def test_clearing_the_campaign_deletes_the_queue_and_the_revision_log(client, campaign):
    queue_units(campaign, [unit(0)])
    save(client, queue()["items"][0]["redo_id"], "ann-1", page_item(0))
    assert os.path.exists(os.path.join(CAMPAIGN_DIR_TMP, redo.LOG))
    assert client.post("/clear_campaign", json={"campaignId": TMP_CAMPAIGN}).get_json()["success"] is True
    assert not os.path.exists(os.path.join(CAMPAIGN_DIR_TMP, redo.QUEUE))
    assert not os.path.exists(os.path.join(CAMPAIGN_DIR_TMP, redo.LOG))


# -- text lists


def test_redo_serves_and_saves_text_lists(client, campaign):
    text_lists = [{"label": "Missing", "empty_confirmation": True}]
    campaign.metadata["config"]["text_lists"] = text_lists
    old_lists = [{"label": "Missing", "empty_confirmed": False, "items": [{"id": "i1", "text": "old", "choices": []}]}]
    with campaign.store().transaction() as tx:
        record = tx.record(unit(0))
        record["text_lists"] = old_lists
        tx.save(unit(0), record)
    queue_units(campaign, [unit(0)])
    (served,) = page_set(client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=ann-1").get_data(as_text=True))
    assert served["textLists"] == old_lists

    new_lists = [
        {"label": "Missing", "empty_confirmed": False, "items": [{"id": "i1", "text": "edited", "choices": []}]}
    ]
    answer = save(client, queue()["items"][0]["redo_id"], item={**page_item(0), "textLists": new_lists})
    assert answer["success"] is True
    assert stored(campaign, 0)["text_lists"] == new_lists
    (entry,) = redo.revisions(open(os.path.join(CAMPAIGN_DIR_TMP, redo.LOG)).read())
    assert entry["record"]["text_lists"] == old_lists
