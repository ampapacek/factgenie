import copy
import json
import os
import shutil

import pytest
from test_campaign_config import FORM_C, FORM_E, UPSTREAM_E

import factgenie.crowdsourcing as crowdsourcing
import factgenie.llm_campaign as llm_campaign
import factgenie.utils as utils
import factgenie.workflows as workflows
from factgenie import CAMPAIGN_DIR
from factgenie.app import app

TMP_CAMPAIGN = "tmp-test-campaign-config"


@pytest.fixture
def client():
    app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": ""})
    app.db.setdefault("datasets_obj", {})
    with app.test_client() as client:
        yield client


@pytest.fixture
def tmp_campaign():
    campaign_dir = os.path.join(CAMPAIGN_DIR, TMP_CAMPAIGN)
    assert not os.path.exists(campaign_dir)
    os.makedirs(os.path.join(campaign_dir, "files"))
    with open(os.path.join(campaign_dir, "db.csv"), "w") as f:
        f.write("dataset,split,setup_id,example_idx,annotator_id,status,start,end\n")
    metadata = {"id": TMP_CAMPAIGN, "mode": "llm_eval", "status": "idle", "config": copy.deepcopy(UPSTREAM_E)}
    with open(os.path.join(campaign_dir, "metadata.json"), "w") as f:
        json.dump(metadata, f, indent=4)
    yield campaign_dir
    shutil.rmtree(campaign_dir)
    app.db.pop("campaign_index", None)


@pytest.mark.parametrize(
    "url, payload",
    [
        ("/crowdsourcing/create", {**FORM_C, "service": "email"}),
        ("/llm_eval/create", {**FORM_E, "annotationGranularity": "lines"}),
    ],
)
def test_create_with_bad_value_answers_error_and_creates_nothing(client, url, payload):
    data = {"campaignId": TMP_CAMPAIGN, "campaignData": [], "config": payload, "baseConfig": {}}
    answer = client.post(url, json=data).get_json()
    assert answer["success"] is False
    assert answer["error"].startswith("Campaign config is not valid (1 problem):")
    assert not os.path.exists(os.path.join(CAMPAIGN_DIR, TMP_CAMPAIGN))


def test_save_config_returns_warnings_and_keeps_base_keys(client, monkeypatch):
    saved = {}
    monkeypatch.setattr(utils, "save_config", lambda filename, config, mode: saved.update(config=config))
    data = {
        "filename": "tmp.yaml",
        "mode": "crowdsourcing",
        "config": {**FORM_C, "saveMod": "x"},
        "baseConfig": {"data_view_width": 70, "save_mod": "y"},
    }
    answer = client.post("/save_config", json=data).get_json()
    assert answer["success"] is True
    assert sorted(answer["warnings"]) == ["saveMod: unknown key", "save_mod: unknown key"]
    assert saved["config"]["data_view_width"] == 70
    assert saved["config"]["save_mod"] == "y"


def test_save_config_with_bad_value_saves_nothing(client, monkeypatch):
    saved = {}
    monkeypatch.setattr(utils, "save_config", lambda filename, config, mode: saved.update(config=config))
    data = {"filename": "tmp.yaml", "mode": "crowdsourcing", "config": {**FORM_C, "sortOrder": "random"}}
    answer = client.post("/save_config", json=data).get_json()
    assert answer["success"] is False
    assert "Sort order: must be one of" in answer["error"]
    assert saved == {}


def edit_payload(config):
    # the edit dialog sends each value as the text of its Python repr
    return {"campaignId": TMP_CAMPAIGN, "config": {k: str(v) for k, v in config.items()}}


def test_edit_with_bad_value_answers_error_and_keeps_metadata(client, tmp_campaign):
    metadata_path = os.path.join(tmp_campaign, "metadata.json")
    with open(metadata_path) as f:
        before = f.read()
    config = {**UPSTREAM_E, "annotation_overlap_allowed": "maybe"}
    answer = client.post("/llm_campaign/update_metadata", json=edit_payload(config)).get_json()
    assert answer["success"] is False
    assert "annotation_overlap_allowed: must be true or false" in answer["error"]
    with open(metadata_path) as f:
        assert f.read() == before


def test_edit_keeps_unknown_key_and_returns_warning(client, tmp_campaign):
    config = {**UPSTREAM_E, "save_mod": "x"}
    answer = client.post("/llm_campaign/update_metadata", json=edit_payload(config)).get_json()
    assert answer["success"] is True
    assert answer["warnings"] == ["save_mod: unknown key"]
    with open(os.path.join(tmp_campaign, "metadata.json")) as f:
        assert json.load(f)["config"]["save_mod"] == "x"


def test_edit_refuses_other_models(client, tmp_campaign):
    metadata_path = os.path.join(tmp_campaign, "metadata.json")
    with open(metadata_path) as f:
        before = f.read()
    for models in (["llama3", "other"], ["other"]):
        answer = client.post("/llm_campaign/update_metadata", json=edit_payload({**UPSTREAM_E, "models": models}))
        assert answer.get_json()["success"] is False
        assert "cannot be changed" in answer.get_json()["error"]
    with open(metadata_path) as f:
        assert f.read() == before


def test_load_fills_defaults_and_leaves_the_file_alone(tmp_campaign):
    metadata_path = os.path.join(tmp_campaign, "metadata.json")
    with open(metadata_path) as f:
        metadata = json.load(f)
    del metadata["config"]["prompt_strat"]
    metadata["config"]["save_mod"] = "x"
    with open(metadata_path, "w") as f:
        json.dump(metadata, f, indent=4)

    campaign = workflows.load_campaign(app, campaign_id=TMP_CAMPAIGN)
    assert campaign.metadata["config"]["prompt_strat"] == "default"
    assert campaign.metadata["config"]["save_mod"] == "x"
    with open(metadata_path) as f:
        assert "prompt_strat" not in json.load(f)["config"]


@pytest.mark.parametrize("mode, form", [("crowdsourcing", FORM_C), ("llm_eval", FORM_E)])
def test_save_config_keeps_reason_presets_from_the_form(client, monkeypatch, mode, form):
    saved = {}
    monkeypatch.setattr(utils, "save_config", lambda filename, config, mode: saved.update(config=config))
    presets = [
        {"label": "Minor", "group": "Severity"},
        {"label": "Major", "code": "Big", "group": "Severity"},
        {"label": "Other"},
    ]
    form = copy.deepcopy(form)
    form["annotationSpanCategories"][0]["reason_presets"] = presets
    answer = client.post("/save_config", json={"filename": "tmp.yaml", "mode": mode, "config": form}).get_json()
    assert answer["success"] is True
    assert saved["config"]["annotation_span_categories"][0]["reason_presets"] == presets


@pytest.mark.parametrize("url, form", [("/crowdsourcing/create", FORM_C), ("/llm_eval/create", FORM_E)])
@pytest.mark.parametrize("raw_id", ["", "   ", None, "!!!"])
def test_create_without_a_usable_campaign_id_asks_for_one(client, url, form, raw_id):
    data = {"campaignId": raw_id, "campaignData": [], "config": form, "baseConfig": {}}
    answer = client.post(url, json=data).get_json()
    assert answer == {"success": False, "error": "Enter a campaign ID."}


@pytest.mark.parametrize("url, form", [("/crowdsourcing/create", FORM_C), ("/llm_eval/create", FORM_E)])
def test_create_tells_the_final_id_when_it_differs_from_the_typed_one(client, url, form, monkeypatch):
    for module in (crowdsourcing, llm_campaign):
        monkeypatch.setattr(module, "create_crowdsourcing_campaign", lambda *a: None, raising=False)
        monkeypatch.setattr(module, "create_llm_campaign", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(workflows, "load_campaign", lambda *a, **k: None)
    typed = "My <b>Camp</b> & more"
    data = {"campaignId": typed, "campaignData": [], "config": form, "baseConfig": {}}
    answer = client.post(url, json=data).get_json()
    assert answer["success"] is True
    assert "The campaign ID was changed to 'my-b-camp-b-more'." in answer["warnings"]

    data["campaignId"] = "plain-id"
    answer = client.post(url, json=data).get_json()
    assert not any("campaign ID" in w for w in answer["warnings"])


def test_save_config_keeps_input_parts(client, monkeypatch):
    saved = {}
    monkeypatch.setattr(utils, "save_config", lambda filename, config, mode: saved.update(config=config))
    data = {"filename": "tmp.yaml", "mode": "llm_eval", "config": {**FORM_E, "inputParts": ["question"]}}
    assert client.post("/save_config", json=data).get_json()["success"] is True
    assert saved["config"]["input_parts"] == ["question"]
