import copy

import pytest

import factgenie.utils as utils
from factgenie.app import app

CURRENT = {
    "host_prefix": "/czdemos4ai",
    "annotator_aliases": ["Praha", "Brno"],
    "login": {"active": True, "public_pages": ["browse"], "username": "admin", "password": "secret"},
    "logging": {"level": "INFO", "flask_debug": False},
    "api_keys": {"OPENROUTER_API_KEY": "key"},
    "some_other_key": {"kept": True},
}


def test_only_the_given_keys_change_and_other_keys_stay():
    merged = utils.merged_app_config(CURRENT, {"logging": {"level": "DEBUG"}})
    assert merged["logging"] == {"level": "DEBUG", "flask_debug": False}
    assert merged["host_prefix"] == "/czdemos4ai"
    assert merged["some_other_key"] == {"kept": True}
    assert merged["login"]["password"] == "secret"


def test_the_current_config_is_not_modified():
    before = copy.deepcopy(CURRENT)
    utils.merged_app_config(CURRENT, {"login": {"username": "x"}, "annotator_aliases": []})
    assert CURRENT == before


def test_an_empty_password_keeps_the_stored_one():
    merged = utils.merged_app_config(CURRENT, {"login": {"password": "", "username": "admin2"}})
    assert merged["login"]["password"] == "secret"
    assert merged["login"]["username"] == "admin2"


@pytest.mark.parametrize(
    "update, message",
    [
        ({"hostprefix": "/x"}, "Unknown setting: hostprefix"),
        ({"login": {"activ": True}}, "Unknown setting: login.activ"),
        ({"host_prefix": None}, "host_prefix has the wrong type"),
        ({"login": "on"}, "login must be an object"),
        ({"login": {"active": "yes"}}, "login.active has the wrong type"),
        ({"api_keys": {"OPENAI_API_KEY": 5}}, "api_keys.OPENAI_API_KEY must be a string"),
        ({"annotator_aliases": ["Praha", 3]}, "aliases must be words"),
        ({"logging": {"level": "LOUD"}}, "Unknown logging level"),
        ({"login": {"public_pages": ["annotate"]}}, "unknown page annotate"),
        ({"login": {"username": ""}}, "needs a username and a password"),
        ([1, 2], "must be a JSON object"),
        (None, "must be a JSON object"),
    ],
)
def test_a_bad_update_is_refused(update, message):
    with pytest.raises(utils.AppConfigError, match=message):
        utils.merged_app_config(CURRENT, update)


@pytest.fixture
def client(monkeypatch):
    stored = {"config": copy.deepcopy(CURRENT)}
    monkeypatch.setattr(utils, "load_app_config", lambda: copy.deepcopy(stored["config"]))
    monkeypatch.setattr(utils, "save_app_config", lambda config: stored.update(config=config))
    saved_config = {key: app.config.get(key) for key in ("login", "host_prefix", "logging", "api_keys")}
    app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": ""})
    with app.test_client() as client:
        client.stored = stored
        yield client
    app.config.update(saved_config)


def test_the_route_merges_and_saves(client):
    answer = client.post("/update_config", json={"host_prefix": "/new"}).get_json()
    assert answer["success"] is True
    assert client.stored["config"]["host_prefix"] == "/new"
    assert client.stored["config"]["some_other_key"] == {"kept": True}
    assert client.stored["config"]["login"]["password"] == "secret"


def test_the_route_refuses_a_bad_request_and_writes_nothing(client):
    before = copy.deepcopy(client.stored["config"])
    answer = client.post("/update_config", json={"bogus": 1}).get_json()
    assert answer["success"] is False
    assert "Unknown setting: bogus" in answer["error"]
    assert client.stored["config"] == before


def test_the_route_refuses_a_body_that_is_not_json(client):
    answer = client.post("/update_config", data="not json", content_type="text/plain").get_json()
    assert answer["success"] is False
    assert "JSON object" in answer["error"]
