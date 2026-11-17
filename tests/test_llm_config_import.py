import pytest
import yaml

import factgenie.workflows as workflows
from factgenie.app import app

URL = "/llm_eval/import_crowdsourcing_config"

GOOD = {
    "service": "local",
    "sort_order": "keep-all",
    "annotator_instructions": "Mark the errors.",
    "annotation_span_categories": [{"name": "Wrong", "color": "#ff0000", "description": "wrong fact"}],
    "flags": ["Unclear"],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workflows, "CROWDSOURCING_CONFIG_DIR", tmp_path)
    app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": ""})
    with app.test_client() as client:
        client.config_dir = tmp_path
        yield client


def save(client, name, config):
    with open(client.config_dir / name, "w") as f:
        yaml.safe_dump(config, f)


def test_good_config(client):
    save(client, "good.yaml", GOOD)
    answer = client.post(URL, json={"name": "good.yaml"}).get_json()
    assert answer["success"] is True
    config = answer["config"]
    assert config["system_msg"] == "Mark the errors."
    assert config["annotation_span_categories"] == [{"name": "Wrong", "color": "#ff0000", "description": "wrong fact"}]
    assert config["flags"] == ["Unclear"]
    assert any(line.startswith("service:") for line in answer["left_out"])
    assert answer["warnings"] == []


def test_left_out_is_reported_with_status_200(client):
    config = {
        **GOOD,
        "skip": {"label": "Skip", "reason": False},
        "annotate_reason": True,
        "mystery": 1,
        "annotation_span_categories": [
            {"name": "Wrong", "color": "#ff0000", "reason_presets": [{"label": "Other"}]},
        ],
    }
    save(client, "extra.yaml", config)
    response = client.post(URL, json={"name": "extra.yaml"})
    assert response.status_code == 200
    answer = response.get_json()
    assert answer["success"] is True
    left_out = "\n".join(answer["left_out"])
    assert "skip:" in left_out
    assert "annotation_span_categories[0].reason_presets: not used" in left_out
    assert "mystery: unknown key" in left_out
    assert "skip" not in answer["config"]
    assert "reason_presets" not in answer["config"]["annotation_span_categories"][0]
    assert answer["warnings"] == ["mystery: unknown key"]


def test_invalid_config_answers_error(client):
    save(client, "bad.yaml", {**GOOD, "service": "email"})
    answer = client.post(URL, json={"name": "bad.yaml"}).get_json()
    assert answer["success"] is False
    assert "service" in answer["error"]


def test_unknown_config_name(client):
    answer = client.post(URL, json={"name": "nope.yaml"}).get_json()
    assert answer["success"] is False
    assert "nope.yaml" in answer["error"]
