import json

import pytest

import factgenie.utils as utils
import factgenie.workflows as workflows
from factgenie.app import app
from factgenie.datasets import basic
from factgenie.datasets import dataset as dataset_module

CONFIG = {
    "open": {"hidden_from_regular_users": False},
    "secret": {"hidden_from_regular_users": True},
    "off": {"enabled": False},
}


@pytest.fixture
def client():
    app.config.update({"TESTING": True, "host_prefix": "", "login": {"active": True, "username": "u", "password": "p"}})
    app.config["login"]["public_pages"] = ["browse"]
    with app.test_client() as client:
        yield client


def login(client):
    client.set_cookie("auth", "u:p")


@pytest.fixture
def datasets(tmp_path, monkeypatch):
    """Three small HTML datasets (`open`, `secret`, `off`), two splits each, with example IDs."""
    monkeypatch.setattr(dataset_module, "INPUT_DIR", tmp_path)
    objects = {}
    for name in CONFIG:
        for split, ids in (("train", ["a", "b"]), ("dev", ["c", "b"])):
            folder = tmp_path / name / split
            folder.mkdir(parents=True)
            for i, example_id in enumerate(ids):
                (folder / f"{i}.html").write_text(f'<meta name="example-id" content="{example_id}"><p>{name}</p>')
        objects[name] = basic.HTMLDataset(name, splits=["train", "dev"])
    monkeypatch.setattr(utils, "load_dataset_config", lambda: CONFIG)
    monkeypatch.setattr(workflows, "get_dataset", lambda app, dataset_id: objects.get(dataset_id))
    return objects


def find(client, dataset, split="dev", example_id="b"):
    return client.get(f"/browse/find_example?dataset={dataset}&split={split}&example_id={example_id}")


def test_find_example_found_and_absent(client, datasets):
    assert find(client, "open").get_json() == {"success": True, "example_idx": 1}
    assert find(client, "open", "train", "a").get_json()["example_idx"] == 0
    assert find(client, "open", example_id="a").get_json()["example_idx"] is None
    assert find(client, "open", split="nope").get_json()["example_idx"] is None


def test_find_example_gives_one_answer_for_hidden_disabled_and_unknown(client, datasets):
    answers = [find(client, name).get_json() for name in ("secret", "off", "nonexistent")]
    assert answers == [{"success": True, "example_idx": None}] * 3


def test_find_example_logged_in_sees_the_hidden_dataset(client, datasets):
    login(client)
    assert find(client, "secret").get_json()["example_idx"] == 1
    assert find(client, "off").get_json()["example_idx"] is None


def test_find_example_closed_browse_redirects_to_login(client, datasets):
    app.config["login"]["public_pages"] = []
    response = find(client, "open")
    assert response.status_code == 302 and response.location.endswith("/login")


def test_example_carries_example_id(client, datasets, monkeypatch):
    monkeypatch.setattr(workflows, "get_outputs", lambda *a, **k: [])
    payload = json.loads(client.get("/example?dataset=open&split=dev&example_idx=0").get_data(as_text=True))
    assert payload["example_id"] == "c"


class FakeCampaign:
    def __init__(self, directory, mode, config=None):
        self.dir = directory
        self.metadata = {"mode": mode, "config": config or {}}


@pytest.fixture
def annotated(client, datasets, tmp_path, monkeypatch):
    """One output with a registered human annotation, an unregistered one and an LLM one."""
    from factgenie import annotators

    (tmp_path / "human").mkdir()
    (tmp_path / "llm").mkdir()
    annotators.Registry(tmp_path / "human").register("RealName")
    campaigns = {
        "human": FakeCampaign(tmp_path / "human", "crowdsourcing"),
        "llm": FakeCampaign(tmp_path / "llm", "llm_eval", {"model": "model-x"}),
    }
    rows = [
        {"campaign_id": "human", "annotator_id": "RealName", "annotator_group": 0, "jsonl_file": "x"},
        {"campaign_id": "human", "annotator_id": "LegacyName", "annotator_group": 1, "jsonl_file": "x"},
        {"campaign_id": "llm", "annotator_id": "model-x-llm", "annotator_group": 0, "jsonl_file": "x"},
    ]
    monkeypatch.setattr(workflows, "generate_campaign_index", lambda app, force_reload=False: campaigns)
    monkeypatch.setattr(workflows, "get_outputs", lambda *a, **k: [{"setup_id": "m", "output": "text"}])
    monkeypatch.setattr(workflows, "get_annotations", lambda *a, **k: [dict(row) for row in rows])
    return client


def annotations_of(client):
    data = client.get("/example?dataset=open&split=dev&example_idx=0").get_json()
    return data, data["generated_outputs"][0]["annotations"]


def test_every_annotation_has_a_kind_and_an_annotator(annotated):
    data, annotations = annotations_of(annotated)
    assert [a["kind"] for a in annotations] == ["human", "human", "llm"]
    assert annotations[0]["annotator"]["label"].startswith("Annotator ")
    assert annotations[1]["annotator"] == {"key": "g1", "label": "Annotator (group 1)"}
    assert annotations[2]["annotator"] == {"key": "g0", "label": "model-x"}
    assert not data["can_show_names"]


def test_no_raw_id_for_a_logged_out_viewer(annotated):
    data, _ = annotations_of(annotated)
    text = json.dumps(data)
    assert "RealName" not in text and "LegacyName" not in text and "annotator_id" not in text


def test_logged_in_viewer_gets_name_and_alias_of_a_registered_annotator(annotated):
    login(annotated)
    data, annotations = annotations_of(annotated)
    assert annotations[0]["annotator"]["label"] == "RealName" and annotations[0]["annotator"]["alias"]
    assert data["can_show_names"]
