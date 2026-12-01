import json
import os
from types import SimpleNamespace

import pandas as pd
import pytest

import factgenie.utils as utils
import factgenie.workflows as workflows
from factgenie import annotation_tables, querying
from factgenie.annotators import Registry
from factgenie.app import app

DATASETS = {
    "demo": {"enabled": True},
    "ext": {"enabled": True},
    "secret": {"enabled": True, "hidden_from_regular_users": True},
}
REAL_IDS = ("real.person.one", "Zoë.real")


class FakeDataset:
    part_config = {"example_label": "story"}

    def get_parts(self, example):
        return {"id": None, "texts": {}}

    def get_example(self, split, example_idx):
        return {"text": f"Input <b>number</b> {example_idx} about bridges"}

    def render(self, example):
        return f"<div>{example['text']}</div>"


def write_campaign(path, campaign_id, mode, dataset, pseudonymize=True):
    os.makedirs(path / "files", exist_ok=True)
    is_human = mode == "crowdsourcing"
    ids = REAL_IDS if is_human else ("model-x", "model-x")
    pd.DataFrame(
        [
            {
                "dataset": dataset,
                "split": "test",
                "setup_id": "s1",
                "example_idx": i,
                "batch_idx": 0,
                "annotator_group": i,
                "annotator_id": ids[i],
                "status": "finished",
                "start": 1,
                "end": 2,
            }
            for i in range(2)
        ]
    ).to_csv(path / "db.csv", index=False)
    with open(path / "files" / "records.jsonl", "w", encoding="utf-8") as f:
        for i in range(2):
            record = {
                "dataset": dataset,
                "split": "test",
                "setup_id": "s1",
                "example_idx": i,
                "annotations": [{"type": 0, "start": 0, "text": "Output", "reason": f"reason {i}"}],
                "flags": [],
                "options": [],
                "sliders": [],
                "text_fields": [],
                "metadata": {"annotator_id": ids[i], "annotator_group": i, "campaign_id": campaign_id},
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    if is_human:
        registry = Registry(str(path))
        for real_id in REAL_IDS:
            registry.register(real_id)
    config = {"annotation_span_categories": [{"name": "Incorrect"}], "pseudonymize_annotators": pseudonymize}
    metadata = {"id": campaign_id, "mode": mode, "config": config}
    annotation_tables.drop(path)
    return SimpleNamespace(
        campaign_id=campaign_id,
        dir=str(path),
        metadata=metadata,
        db=pd.read_csv(path / "db.csv", dtype={"annotator_id": str}),
    )


@pytest.fixture
def setup(tmp_path, monkeypatch):
    app.config.update(
        {
            "TESTING": True,
            "host_prefix": "",
            "login": {"active": True, "username": "u", "password": "p", "public_pages": ["browse"]},
        }
    )
    campaigns = {
        "human": write_campaign(tmp_path / "human", "human", "crowdsourcing", "demo"),
        "open-names": write_campaign(tmp_path / "open", "open-names", "crowdsourcing", "demo", pseudonymize=False),
        "llm": write_campaign(tmp_path / "llm", "llm", "llm_eval", "demo"),
        "secret-camp": write_campaign(tmp_path / "secret", "secret-camp", "crowdsourcing", "secret"),
        "ext-camp": write_campaign(tmp_path / "ext", "ext-camp", "external", "ext"),
    }
    campaigns["llm"].metadata["config"]["models"] = ["vendor/model-x", "vendor/model-y"]
    outputs = pd.DataFrame(
        [
            {"dataset": d, "split": "test", "setup_id": "s1", "example_idx": i, "output": f"Output text {i}"}
            for d in ("demo", "secret", "ext")
            for i in range(2)
        ]
    )
    monkeypatch.setattr(utils, "load_dataset_config", lambda: DATASETS)
    monkeypatch.setattr(workflows, "generate_campaign_index", lambda app, force_reload=False: campaigns)
    monkeypatch.setattr(workflows, "get_output_index", lambda app, force_reload=False: outputs)
    monkeypatch.setattr(workflows, "get_dataset", lambda app, dataset_id: FakeDataset())
    with app.test_client() as client:
        yield client
    for campaign in campaigns.values():
        annotation_tables.drop(campaign.dir)


def login(client):
    client.set_cookie("auth", "u:p")


def schema(client, dataset="demo"):
    return client.get(f"/browse/query/schema?dataset={dataset}&split=test")


def run(client, conditions, dataset="demo", **extra):
    return client.post(
        "/browse/query/filter", json={"dataset": dataset, "splits": ["test"], "conditions": conditions, **extra}
    )


def annotator_options(client):
    fields = schema(client).get_json()["schema"]["fields"]
    return {o["value"]: o for o in next(f for f in fields if f["name"] == "annotator")["options"]}


def test_the_state_option_says_nothing_marked_and_the_schema_carries_the_dataset_label(setup):
    body = schema(setup).get_json()["schema"]
    state = next(f for f in body["fields"] if f["name"] == "annotation_state")
    assert {o["value"]: o["label"] for o in state["options"]} == {
        "done": "done",
        "empty": "nothing marked",
        "skipped": "skipped",
    }
    assert body["example_label"] == "story" and "example_label_plural" not in body


def test_routes_follow_public_pages(setup):
    app.config["login"]["public_pages"] = []
    assert schema(setup).status_code == 302
    assert run(setup, []).status_code == 302
    app.config["login"]["public_pages"] = ["browse"]
    assert schema(setup).status_code == 200
    assert run(setup, []).get_json()["count"] == 2


def test_analyze_alone_does_not_open_the_routes(setup):
    app.config["login"]["public_pages"] = ["analyze"]
    assert schema(setup).status_code == 302


def test_hidden_dataset_is_404_for_a_logged_out_viewer(setup):
    assert schema(setup, "secret").status_code == 404
    assert run(setup, [], dataset="secret").status_code == 404
    assert schema(setup, "unknown").status_code == 404
    login(setup)
    assert schema(setup, "secret").status_code == 200


def test_logged_out_viewer_gets_aliases_where_pseudonymized_and_ids_where_not(setup):
    options = annotator_options(setup)
    assert options["human/a1"]["label"] == "Annotator 1" and "alias" not in options["human/a1"]
    assert options["open-names/a1"]["label"] == "real.person.one"
    assert options["llm/g0"]["label"] == "Judge 1" and "alias" not in options["llm/g0"]
    assert "secret-camp/a1" not in options

    rows = run(setup, [{"field": "span_text", "op": "contains", "value": "output"}]).get_json()["rows"]
    labels = {(d["annotator"]["campaign_id"], d["annotator"]["label"]) for r in rows for d in r["matches"]}
    assert ("human", "Annotator 1") in labels and ("open-names", "real.person.one") in labels
    assert ("llm", "Judge 1") in labels


def test_logged_in_viewer_gets_alias_as_well(setup):
    login(setup)
    options = annotator_options(setup)
    assert options["human/a1"]["label"] == "real.person.one" and options["human/a1"]["alias"] == "Annotator 1"
    detail = run(setup, [{"field": "annotator", "op": "eq", "value": "human/a2"}]).get_json()["rows"][0]["matches"][0]
    assert detail["annotator"] == {"campaign_id": "human", "key": "a2", "label": "Zoë.real", "alias": "Annotator 2"}


def test_no_response_carries_a_real_id_where_m4_says_no(setup):
    # the pseudonymized human campaign and the LLM campaign; the campaign that shows names is left out
    conditions = [{"field": "any_text", "op": "contains", "value": "e"}]
    text = setup.get("/browse/query/schema?dataset=demo&split=test&campaign=human&campaign=llm").get_data(as_text=True)
    response = run(setup, conditions, campaigns=["human", "llm"])
    assert response.get_json()["count"] == 2
    text += response.get_data(as_text=True)
    for real_id in REAL_IDS:
        assert real_id not in text and json.dumps(real_id)[1:-1] not in text
    assert "real.person" not in text and "annotator_id" not in text


def test_free_text_on_annotator_does_not_search_hidden_ids(setup):
    hidden = [{"field": "annotator", "op": "contains", "value": "zoe"}]
    assert run(setup, hidden, campaigns=["human"]).get_json()["count"] == 0
    by_id = [{"field": "annotator", "op": "contains", "value": "Zoë"}]
    assert run(setup, by_id, campaigns=["human"]).get_json()["count"] == 0
    by_alias = [{"field": "annotator", "op": "contains", "value": "annotator 2"}]
    assert run(setup, by_alias, campaigns=["human"]).get_json()["count"] == 1
    login(setup)
    assert run(setup, by_id, campaigns=["human"], show_names=True).get_json()["count"] == 1


def test_typed_text_on_annotator_searches_only_the_names_on_screen(setup):
    login(setup)
    by_id = [{"field": "annotator", "op": "contains", "value": "zoë"}]
    by_alias = [{"field": "annotator", "op": "contains", "value": "annotator 2"}]
    # aliases on screen (the default): the real ID is not searched, so a search cannot tie an alias to it
    assert run(setup, by_id, campaigns=["human"]).get_json()["count"] == 0
    assert run(setup, by_alias, campaigns=["human"]).get_json()["count"] == 1
    # real IDs on screen: both
    assert run(setup, by_id, campaigns=["human"], show_names=True).get_json()["count"] == 1
    assert run(setup, by_alias, campaigns=["human"], show_names=True).get_json()["count"] == 1
    # only a viewer who gets the real IDs can ask for them
    setup.delete_cookie("auth")
    assert run(setup, by_id, campaigns=["human"], show_names=True).get_json()["count"] == 0


def test_judges_are_pseudonymized_like_human_annotators(setup):
    options = annotator_options(setup)
    assert options["llm/g0"]["label"] == "Judge 1" and options["llm/g1"]["label"] == "Judge 2"
    text = setup.get("/browse/query/schema?dataset=demo&split=test&campaign=llm").get_data(as_text=True)
    text += run(setup, [], campaigns=["llm"]).get_data(as_text=True)
    assert "model-x" not in text and "model-y" not in text

    by_model = [{"field": "annotator", "op": "contains", "value": "model-x"}]
    by_alias = [{"field": "annotator", "op": "contains", "value": "judge 1"}]
    assert run(setup, by_model, campaigns=["llm"]).get_json()["count"] == 0
    assert run(setup, by_alias, campaigns=["llm"]).get_json()["count"] == 1
    assert run(setup, by_model, campaigns=["llm"], show_names=True).get_json()["count"] == 0


def test_judges_show_their_model_when_the_campaign_shows_real_ids(setup):
    for campaign in workflows.generate_campaign_index(app).values():
        if campaign.campaign_id == "llm":
            campaign.metadata["config"]["pseudonymize_annotators"] = False
    options = annotator_options(setup)
    assert options["llm/g0"]["label"] == "vendor/model-x" and "alias" not in options["llm/g0"]
    by_model = [{"field": "annotator", "op": "contains", "value": "model-x"}]
    assert run(setup, by_model, campaigns=["llm"]).get_json()["count"] == 1


def test_real_ids_switch_on_an_llm_campaign_shows_the_models_to_a_logged_out_viewer(setup):
    campaign = workflows.load_campaign(app, "llm")
    campaign.update_metadata = lambda: None
    login(setup)
    response = setup.post("/set_campaign_pseudonymize_annotators", json={"campaignId": "llm", "pseudonymize": False})
    assert response.get_json()["success"] is True
    assert campaign.metadata["config"]["pseudonymize_annotators"] is False
    setup.delete_cookie("auth")
    assert annotator_options(setup)["llm/g0"]["label"] == "vendor/model-x"


def test_llm_campaign_without_the_key_shows_the_models(setup):
    del workflows.load_campaign(app, "llm").metadata["config"]["pseudonymize_annotators"]
    assert annotator_options(setup)["llm/g0"]["label"] == "vendor/model-x"


def test_logged_in_viewer_sees_the_model_and_can_switch_to_the_alias(setup):
    login(setup)
    option = annotator_options(setup)["llm/g0"]
    assert option["label"] == "vendor/model-x" and option["alias"] == "Judge 1"
    by_model = [{"field": "annotator", "op": "contains", "value": "model-x"}]
    by_alias = [{"field": "annotator", "op": "contains", "value": "judge 1"}]
    assert run(setup, by_model, campaigns=["llm"]).get_json()["count"] == 0  # aliases on screen
    assert run(setup, by_alias, campaigns=["llm"]).get_json()["count"] == 1
    assert run(setup, by_model, campaigns=["llm"], show_names=True).get_json()["count"] == 1


def test_state_fields_take_only_is_and_is_not(setup):
    fields = {f["name"]: f for f in schema(setup).get_json()["schema"]["fields"]}
    assert [o["name"] for o in fields["annotation_state"]["ops"]] == ["eq", "neq"]
    typed = [{"field": "annotation_state", "op": "contains", "value": "skip"}]
    assert querying.normalize_conditions(typed) == []


def test_input_text_comes_from_the_rendered_input(setup):
    rows = run(setup, [{"field": "input_text", "op": "contains", "value": "number 1 about"}]).get_json()["rows"]
    assert [r["example_idx"] for r in rows] == [1]


def test_regex_error_is_success_false(setup):
    response = run(setup, [{"field": "span_reason", "op": "regex", "value": "("}])
    assert response.status_code == 400
    body = response.get_json()
    assert body["success"] is False and "Invalid regex" in body["error"]


def test_external_campaigns_are_queried(setup):
    # campaigns imported with mode "external" (e.g. upstream's quintd1 annotations) count like the others
    fields = schema(setup, dataset="ext").get_json()["schema"]["fields"]
    category = next(f for f in fields if f["name"] == "span_category")
    assert [o["label"] for o in category["options"]] == ["Incorrect"]
    response = run(setup, [{"field": "span_reason", "op": "contains", "value": "reason"}], dataset="ext")
    assert response.get_json()["count"] == 2


def test_schema_lists_the_campaigns_of_the_dataset_the_viewer_may_see(setup):
    assert schema(setup).get_json()["campaigns"] == ["human", "llm", "open-names"]
    assert schema(setup, "ext").get_json()["campaigns"] == ["ext-camp"]
    restricted = setup.get("/browse/query/schema?dataset=demo&split=test&campaign=llm").get_json()
    assert restricted["campaigns"] == ["llm"]

    workflows.generate_campaign_index(app)["human"].metadata["hidden_from_regular_users"] = True
    assert schema(setup).get_json()["campaigns"] == ["llm", "open-names"]
    login(setup)
    assert schema(setup).get_json()["campaigns"] == ["human", "llm", "open-names"]
