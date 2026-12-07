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
