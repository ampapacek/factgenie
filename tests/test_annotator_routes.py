import copy
import glob
import io
import json
import os
import shutil

import pandas as pd
import pytest
from test_campaign_config import UPSTREAM_C

import factgenie.crowdsourcing as crowdsourcing
import factgenie.workflows as workflows
from factgenie import CAMPAIGN_DIR
from factgenie.annotators import PLACEHOLDER_ID, PREVIEW_ID, Registry
from factgenie.app import app
from factgenie.campaign import ExampleStatus, HumanCampaign

TMP_CAMPAIGN = "tmp-test-annotator-routes"
CAMPAIGN_DIR_TMP = os.path.join(CAMPAIGN_DIR, TMP_CAMPAIGN)


class FakeScheduler:
    def add_job(self, *args, **kwargs):
        pass


@pytest.fixture
def client():
    app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": "", "annotator_aliases": []})
    with app.test_client() as client:
        yield client


def make_campaign(monkeypatch, service="local"):
    assert not os.path.exists(CAMPAIGN_DIR_TMP)
    os.makedirs(os.path.join(CAMPAIGN_DIR_TMP, "files"))
    with open(os.path.join(CAMPAIGN_DIR_TMP, "db.csv"), "w") as f:
        f.write("dataset,split,setup_id,example_idx,batch_idx,annotator_group,annotator_id,status,start,end\n")
        for batch_idx in (0, 1):
            f.write(f"ds,test,setup,{batch_idx},{batch_idx},0,,{ExampleStatus.FREE},,\n")
    config = {**copy.deepcopy(UPSTREAM_C), "service": service, "final_message": "Thanks!"}
    metadata = {"id": TMP_CAMPAIGN, "mode": "crowdsourcing", "status": "idle", "config": config}
    with open(os.path.join(CAMPAIGN_DIR_TMP, "metadata.json"), "w") as f:
        json.dump(metadata, f, indent=4)
    crowdsourcing.create_crowdsourcing_page(TMP_CAMPAIGN, config)

    campaign = HumanCampaign(campaign_id=TMP_CAMPAIGN, scheduler=FakeScheduler())
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: campaign)
    monkeypatch.setattr(workflows, "refresh_indexes", lambda app: None)
    monkeypatch.setattr(
        workflows,
        "get_output_for_setup",
        lambda dataset, split, setup_id, example_idx, app, force_reload: {"output": f"Output {example_idx}."},
    )
    return campaign


@pytest.fixture
def campaign(monkeypatch):
    yield make_campaign(monkeypatch)
    shutil.rmtree(CAMPAIGN_DIR_TMP)


@pytest.fixture
def prolific_campaign(monkeypatch):
    yield make_campaign(monkeypatch, service="prolific")
    shutil.rmtree(CAMPAIGN_DIR_TMP)


def registry():
    return Registry(CAMPAIGN_DIR_TMP)


def db():
    return pd.read_csv(os.path.join(CAMPAIGN_DIR_TMP, "db.csv"), dtype={"annotator_id": str})


def post(client, action, annotator_id, **extra):
    data = {"campaign_id": TMP_CAMPAIGN, "annotator_id": annotator_id, **extra}
    return client.post(f"/annotator/{action}", json=data).get_json()


def page_vars(html):
    """The values the footer script sets on window."""
    return {
        "annotator_id": json.loads(html.split("window.annotator_id = ")[1].split(";\n")[0]),
        "preferences": json.loads(html.split("window.annotator_preferences = ")[1].split(";\n")[0]),
        "is_preview": json.loads(html.split("window.is_preview = ")[1].split(";\n")[0]),
    }


def entry(example_idx, batch_idx):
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
        "textFields": [],
    }


def records():
    return glob.glob(os.path.join(CAMPAIGN_DIR_TMP, "files", "*.jsonl"))


def test_own_link_of_a_registered_name_renders_the_page(client, campaign):
    registry().register("Anna")
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=anna").get_data(as_text=True)
    assert "Annotator access" not in html
    assert page_vars(html) == {
        "annotator_id": "Anna",
        "preferences": {"hide_instructions_next_time": False},
        "is_preview": False,
    }
    assert set(db()["annotator_id"].dropna()) == {"Anna"}


def test_unknown_name_gets_the_access_page_prefilled(client, campaign):
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=New%20Person").get_data(as_text=True)
    assert "Annotator access" in html
    assert 'const prefillId = "New_Person";' in html
    assert registry().entries() == []
    assert db()["annotator_id"].isna().all()


@pytest.mark.parametrize("query", ["", "?annotatorId=", f"?annotatorId={PLACEHOLDER_ID}", f"?annotatorId={PREVIEW_ID}"])
def test_empty_placeholder_and_preview_id_get_the_empty_access_page(client, campaign, query):
    html = client.get(f"/annotate/{TMP_CAMPAIGN}{query}").get_data(as_text=True)
    assert "Annotator access" in html
    assert 'const prefillId = "";' in html
    assert db()["annotator_id"].isna().all()


def test_register_then_login_in_other_case_gives_the_canonical_id(client, campaign):
    answer = post(client, "register", " Anna  Maria ")
    assert answer == {
        "success": True,
        "annotator_id": "Anna_Maria",
        "key": "a1",
        "hide_instructions_next_time": False,
    }
    assert post(client, "register", "anna_maria")["success"] is False
    assert post(client, "login", "ANNA MARIA")["annotator_id"] == "Anna_Maria"
    assert post(client, "login", "Bob") == {
        "success": False,
        "error": "Annotator not found. Register first.",
        "reason": "not_registered",
    }
    exists = client.get(f"/annotator/exists?campaign_id={TMP_CAMPAIGN}&annotator_id=anna_maria").get_json()
    assert exists["exists"] is True and exists["annotator_id"] == "Anna_Maria"


@pytest.mark.parametrize("name", [PREVIEW_ID, PLACEHOLDER_ID, "  ", "nan"])
def test_register_refuses_reserved_and_empty(client, campaign, name):
    assert post(client, "register", name) == {"success": False, "error": "This name cannot be used."}
    assert registry().entries() == []


def test_register_for_an_unknown_campaign_is_refused(client, campaign, monkeypatch):
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: None)
    assert post(client, "register", "Anna") == {"success": False, "error": "Unknown campaign."}


def test_update_preferences_then_the_next_page_carries_the_flag(client, campaign):
    post(client, "register", "Anna")
    answer = post(client, "update_preferences", "anna", hide_instructions_next_time=True)
    assert answer["success"] is True and answer["hide_instructions_next_time"] is True
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=Anna").get_data(as_text=True)
    assert page_vars(html)["preferences"] == {"hide_instructions_next_time": True}
    assert 'id="hide-instructions-overlay"' in html and 'id="hide-instructions-accordion"' in html
    assert post(client, "update_preferences", "Bob", hide_instructions_next_time=True)["success"] is False


def test_prolific_creates_an_entry_at_first_sight(client, prolific_campaign):
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?PROLIFIC_PID=pid1&SESSION_ID=s&STUDY_ID=t").get_data(as_text=True)
    assert page_vars(html)["annotator_id"] == "pid1"
    assert [e["id"] for e in registry().entries()] == ["pid1"]
    client.get(f"/annotate/{TMP_CAMPAIGN}?PROLIFIC_PID=PID1")
    assert len(registry().entries()) == 1


def test_prolific_without_id_is_a_preview_without_entry(client, prolific_campaign):
    html = client.get(f"/annotate/{TMP_CAMPAIGN}").get_data(as_text=True)
    assert page_vars(html)["is_preview"] is True
    assert registry().entries() == []
    assert db()["annotator_id"].isna().all()


def test_operator_preview_opens_the_batch_without_access_page(client, campaign):
    html = client.get(f"/annotate/{TMP_CAMPAIGN}?batch_idx=0").get_data(as_text=True)
    assert "Annotator access" not in html
    assert "Preview: nothing you do here is saved." in html
    assert page_vars(html) == {
        "annotator_id": PREVIEW_ID,
        "preferences": {"hide_instructions_next_time": False},
        "is_preview": True,
    }
    assert db()["annotator_id"].isna().all()
    assert registry().entries() == []


def test_submit_from_the_preview_writes_nothing_and_answers_the_preview_message(client, campaign):
    data = {"campaign_id": TMP_CAMPAIGN, "annotator_id": PREVIEW_ID, "annotation_set": [entry(0, 0)]}
    answer = client.post("/submit_annotations", json=data).get_json()
    assert answer["success"] is True
    assert "Thanks!" in answer["message"] and "This is a preview. No annotations were saved." in answer["message"]
    assert records() == []
    assert (db()["status"] == ExampleStatus.FREE).all()


@pytest.mark.parametrize("annotator_id", [PLACEHOLDER_ID, "", PREVIEW_ID.upper()])
def test_submit_under_other_reserved_or_empty_ids_is_refused(client, campaign, annotator_id):
    data = {"campaign_id": TMP_CAMPAIGN, "annotator_id": annotator_id, "annotation_set": [entry(0, 0)]}
    answer = client.post("/submit_annotations", json=data).get_json()
    assert answer["success"] is False
    assert records() == []
    assert (db()["status"] == ExampleStatus.FREE).all()


def test_submit_under_another_case_of_the_assigned_id_is_saved(client, campaign):
    registry().register("Anna")
    client.get(f"/annotate/{TMP_CAMPAIGN}?annotatorId=Anna")
    batch_idx = int(db().dropna(subset=["annotator_id"]).iloc[0]["batch_idx"])
    data = {"campaign_id": TMP_CAMPAIGN, "annotator_id": "anna", "annotation_set": [entry(batch_idx, batch_idx)]}
    answer = client.post("/submit_annotations", json=data).get_json()
    assert answer["success"] is True
    [path] = records()
    assert "-Anna-" in os.path.basename(path)


def test_backup_import_under_an_unknown_id_creates_an_entry(client, campaign):
    backup = {"campaign_id": TMP_CAMPAIGN, "annotator_id": "Cyril", "annotation_set": [entry(0, 0)], "timestamp": "t"}
    upload = {"backup_file": (io.BytesIO(json.dumps(backup).encode()), "backup.json")}
    answer = client.post("/import_annotations", data=upload, content_type="multipart/form-data").get_json()
    assert answer["success"] is True
    assert [e["id"] for e in registry().entries()] == ["Cyril"]
    assert len(records()) == 1


def test_backup_import_under_a_reserved_id_is_refused(client, campaign):
    backup = {
        "campaign_id": TMP_CAMPAIGN,
        "annotator_id": PREVIEW_ID,
        "annotation_set": [entry(0, 0)],
        "timestamp": "t",
    }
    upload = {"backup_file": (io.BytesIO(json.dumps(backup).encode()), "backup.json")}
    answer = client.post("/import_annotations", data=upload, content_type="multipart/form-data").get_json()
    assert answer["success"] is False
    assert registry().entries() == [] and records() == []


def test_clearing_the_campaign_empties_the_registry(client, campaign):
    registry().register("Anna")
    assert client.post("/clear_campaign", json={"campaignId": TMP_CAMPAIGN}).get_json()["success"] is True
    assert registry().entries() == []
    assert not os.path.exists(os.path.join(CAMPAIGN_DIR_TMP, "annotators.json"))
    assert registry().register("Bob")["key"] == "a1"


def test_config_word_list_gives_the_aliases_and_shows_on_the_config_page(client, campaign):
    app.config["annotator_aliases"] = ["Prague", "Brno"]
    app.config.setdefault("logging", {"level": "INFO", "flask_debug": False})
    app.config.setdefault("api_keys", {})
    try:
        post(client, "register", "Anna")
        post(client, "register", "Bob")
        post(client, "register", "Cyril")
        assert [e["alias"] for e in registry().entries()] == ["Prague", "Brno", "Prague 2"]
        html = client.get("/app_config").get_data(as_text=True)
        assert "Prague\nBrno</textarea>" in html
    finally:
        app.config["annotator_aliases"] = []


def test_config_template_has_an_empty_word_list():
    import yaml

    from factgenie import MAIN_CONFIG_TEMPLATE_PATH

    with open(MAIN_CONFIG_TEMPLATE_PATH) as f:
        assert yaml.safe_load(f)["annotator_aliases"] == []
