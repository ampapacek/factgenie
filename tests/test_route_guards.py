import json

import pytest

import factgenie.utils as utils
from factgenie import crowdsourcing
from factgenie.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    app.config.update({"TESTING": True, "host_prefix": "", "login": {"active": True, "username": "u", "password": "p"}})
    app.config["login"].pop("public_pages", None)
    for name in ("LLM_EVAL_CONFIG_DIR", "LLM_GEN_CONFIG_DIR", "CROWDSOURCING_CONFIG_DIR"):
        directory = tmp_path / "config" / name
        directory.mkdir(parents=True)
        monkeypatch.setattr(utils, name, directory)
    with app.test_client() as client:
        yield client


def login(client):
    client.set_cookie("auth", "u:p")


def post(client, url, **body):
    return client.post(url, data=json.dumps(body), content_type="application/json")


@pytest.mark.parametrize("url", ["/save_config", "/duplicate_config", "/duplicate_eval", "/delete_campaign"])
def test_config_routes_need_login(client, url):
    response = post(client, url, filename="x.yaml", mode="llm_eval", config={})
    assert response.status_code == 302 and response.location.endswith("/login")


@pytest.mark.parametrize("filename", ["../../x.yaml", "a/b.yaml", "..", "", None, "a\\b.yaml", 5])
def test_save_config_rejects_names_that_are_not_plain(client, tmp_path, filename):
    login(client)
    response = post(client, "/save_config", filename=filename, mode="crowdsourcing", config={})
    assert response.status_code == 400
    assert not list(tmp_path.rglob("*.yaml"))


@pytest.mark.parametrize("filename", ["../../x.yaml", "", None])
def test_duplicate_config_rejects_names_that_are_not_plain(client, tmp_path, filename):
    login(client)
    response = post(client, "/duplicate_config", filename=filename, modeFrom="a", modeTo="a", campaignId="c")
    assert response.status_code == 400
    assert not list(tmp_path.rglob("*.yaml"))


def test_duplicate_eval_rejects_path_and_unknown_campaign(client):
    login(client)
    assert post(client, "/duplicate_eval", mode="llm_eval", campaignId="../x", newCampaignId="n").status_code == 400
    assert post(client, "/duplicate_eval", mode="llm_eval", campaignId="c", newCampaignId="").status_code == 400
    assert post(client, "/duplicate_eval", mode="llm_eval", campaignId="nope", newCampaignId="n").status_code == 404


def test_delete_campaign_and_dataset_reject_paths(client):
    login(client)
    assert post(client, "/delete_campaign", campaignId="..").status_code == 404
    assert post(client, "/delete_dataset", datasetId="../x").status_code == 400


def test_save_config_writes_a_plain_name(client, tmp_path, monkeypatch):
    monkeypatch.setattr(crowdsourcing, "parse_crowdsourcing_config", lambda config, base, warnings: config)
    login(client)
    response = post(client, "/save_config", filename="ok.yaml", mode="crowdsourcing", config={})
    assert response.get_json()["success"], response.get_json()
    assert (tmp_path / "config" / "CROWDSOURCING_CONFIG_DIR" / "ok.yaml").exists()


@pytest.fixture
def files_setup(client, tmp_path, monkeypatch):
    import factgenie.app as app_module

    for dataset in ("open", "secret", "unlisted"):
        (tmp_path / "inputs" / dataset).mkdir(parents=True)
        (tmp_path / "inputs" / dataset / "a.txt").write_text(dataset)
    monkeypatch.setattr(app_module, "INPUT_DIR", tmp_path / "inputs")
    datasets = {"open": {"enabled": True}, "secret": {"enabled": True, "hidden_from_regular_users": True}}
    monkeypatch.setattr(utils, "load_dataset_config", lambda: datasets)
    return client


def test_files_of_a_visible_dataset_are_open(files_setup):
    assert files_setup.get("/files/open/a.txt").get_data(as_text=True) == "open"


def test_files_of_a_hidden_dataset_used_by_a_human_campaign_are_open(files_setup, monkeypatch):
    import factgenie.workflows as workflows

    human = FakeCampaign()
    llm = FakeCampaign()
    llm.metadata = {**FakeCampaign.metadata, "mode": "llm_eval"}
    monkeypatch.setattr(workflows, "generate_campaign_index", lambda app, force_reload=True: {"h": human, "l": llm})
    monkeypatch.setattr(
        workflows, "campaign_dataset_ids", lambda campaign: ["secret"] if campaign is human else ["unlisted"]
    )
    assert files_setup.get("/files/secret/a.txt").get_data(as_text=True) == "secret"
    assert files_setup.get("/files/unlisted/a.txt").status_code == 404


@pytest.mark.parametrize("dataset", ["secret", "unlisted"])
def test_files_of_hidden_or_unknown_dataset_need_login(files_setup, dataset):
    assert files_setup.get(f"/files/{dataset}/a.txt").status_code == 404
    login(files_setup)
    assert files_setup.get(f"/files/{dataset}/a.txt").get_data(as_text=True) == dataset


class FakeCampaign:
    campaign_id = "c"
    metadata = {"id": "c", "mode": "crowdsourcing", "config": {"service": "local"}}


@pytest.fixture
def annotate_setup(client, monkeypatch):
    import factgenie.app as app_module
    import factgenie.workflows as workflows

    calls = []
    campaigns = {"c": FakeCampaign()}
    monkeypatch.setattr(workflows, "refresh_indexes", lambda app: None)
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: campaigns.get(campaign_id))
    monkeypatch.setattr(app_module, "render_access_page", lambda campaign_id, annotator_id: "access page")
    monkeypatch.setattr(app_module, "annotator_registry", lambda campaign: type("R", (), {"get": lambda s, i: None})())

    def fake_batch(app, campaign, service_ids, batch_idx=None, show_saved_items=False):
        calls.append(batch_idx)
        return []

    monkeypatch.setattr(crowdsourcing, "get_annotator_batch", fake_batch)
    client.calls = calls
    return client


def test_annotate_preview_batch_is_for_a_logged_in_viewer_only(annotate_setup):
    response = annotate_setup.get("/annotate/c?batch_idx=3")
    assert response.get_data(as_text=True) == "access page" and annotate_setup.calls == []
    login(annotate_setup)
    annotate_setup.get("/annotate/c?batch_idx=3")
    assert annotate_setup.calls == ["3"]


def test_annotate_batch_idx_must_be_a_number(annotate_setup):
    login(annotate_setup)
    assert annotate_setup.get("/annotate/c?batch_idx=abc").status_code == 400
    assert annotate_setup.get("/annotate/c?batch_idx=-1").status_code == 400


def test_annotate_unknown_or_llm_campaign_is_a_plain_404(annotate_setup, monkeypatch):
    import factgenie.workflows as workflows

    llm = FakeCampaign()
    llm.metadata = {**FakeCampaign.metadata, "mode": "llm_eval"}
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: llm if campaign_id == "llm" else None)
    for url in ("/annotate/nope", "/annotate/llm?annotatorId=a"):
        response = annotate_setup.get(url)
        assert response.status_code == 404
        assert "does not exist or is not open" in response.get_data(as_text=True)


@pytest.mark.parametrize("url", ["/delete_campaign", "/clear_campaign", "/clear_output", "/delete_dataset"])
def test_json_routes_answer_400_for_missing_fields(client, url):
    login(client)
    assert post(client, url).status_code == 400
    assert client.post(url).status_code == 400


def test_clear_routes_answer_404_for_unknown_campaign(client):
    login(client)
    assert post(client, "/clear_campaign", campaignId="nope").status_code == 404
    assert post(client, "/clear_output", campaignId="nope", idx=0).status_code == 404


def test_example_without_index_is_400(client):
    assert client.get("/example?dataset=d&split=s").status_code == 400
    assert client.get("/example?dataset=d&split=s&example_idx=x").status_code == 400
