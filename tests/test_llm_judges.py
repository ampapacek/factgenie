"""Several LLM judges in one llm_eval campaign: one model per annotator group."""

import json
from types import SimpleNamespace

import pandas as pd
import pytest

import factgenie.campaign as campaign_module
import factgenie.workflows as workflows
from factgenie import access, annotation_tables, llm_campaign, llm_runs
from factgenie.campaign import (
    CampaignMode,
    CampaignStatus,
    ExampleStatus,
    LLMCampaignEval,
)

CAMPAIGN_ID = "judges"
MODELS = ["model-a", "model-b"]


class FakeDataset:
    id = "ds"

    def get_example(self, split, example_idx):
        return {"text": f"example {example_idx}"}


class FakeModel:
    def __init__(self, name, calls):
        self.name = name
        self.calls = calls


def test_db_has_one_row_per_output_and_judge(monkeypatch):
    monkeypatch.setattr(workflows, "get_output_ids", lambda app, dataset, split, setup_id: [0, 1])
    data = [{"dataset": "ds", "split": "test", "setup_id": "s1"}]
    db = llm_campaign.generate_llm_campaign_db(
        None, CampaignMode.LLM_EVAL, {"ds": FakeDataset()}, CAMPAIGN_ID, data, {"models": MODELS}
    )
    assert list(db.columns) == [
        "dataset",
        "split",
        "example_idx",
        "setup_id",
        "annotator_id",
        "annotator_group",
        "status",
        "start",
        "end",
    ]
    assert list(zip(db["example_idx"], db["annotator_group"])) == [(0, 0), (1, 0), (0, 1), (1, 1)]
    assert set(db["status"]) == {ExampleStatus.FREE} and set(db["annotator_id"]) == {""}


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign_module, "CAMPAIGN_DIR", tmp_path)
    monkeypatch.setattr(workflows, "CAMPAIGN_DIR", tmp_path)
    monkeypatch.setattr(workflows, "get_output_index", lambda app, force_reload=False: None)

    campaign_dir = tmp_path / CAMPAIGN_ID
    (campaign_dir / "files").mkdir(parents=True)
    metadata = {
        "id": CAMPAIGN_ID,
        "mode": CampaignMode.LLM_EVAL,
        "status": CampaignStatus.IDLE,
        "created": "2026-01-01 00:00:00",
        "config": {
            "models": MODELS,
            "pseudonymize_annotators": True,
            "annotation_span_categories": [{"name": "E", "color": "red", "description": ""}],
        },
    }
    (campaign_dir / "metadata.json").write_text(json.dumps(metadata))
    pd.DataFrame(
        [
            {
                "dataset": "ds",
                "split": "test",
                "example_idx": i,
                "setup_id": "s1",
                "annotator_id": "",
                "annotator_group": group,
                "status": ExampleStatus.FREE,
                "start": None,
                "end": None,
            }
            for group in range(len(MODELS))
            for i in range(2)
        ]
    ).to_csv(campaign_dir / "db.csv", index=False)

    calls = []
    monkeypatch.setattr(llm_runs.ModelFactory, "from_config", lambda config, mode: FakeModel(config["model"], calls))

    def process(app, mode, campaign_id, row, datasets, model, config=None):
        model.calls.append((model.name, int(row["example_idx"])))
        return {"output": f"output {row['example_idx']}", "annotations": [{"text": model.name}]}

    monkeypatch.setattr(llm_runs, "_process_example", process)
    app = SimpleNamespace(db={"datasets_obj": {"ds": FakeDataset()}})
    return SimpleNamespace(app=app, campaign=LLMCampaignEval(CAMPAIGN_ID), dir=campaign_dir, calls=calls)


def records(campaign):
    return [json.loads(line) for f in sorted((campaign.dir / "files").iterdir()) for line in f.read_text().splitlines()]


def test_each_row_is_run_by_the_model_of_its_group(campaign):
    status = llm_runs.start(campaign.app, campaign.campaign, CampaignMode.LLM_EVAL, background=False)
    assert status == CampaignStatus.FINISHED
    assert sorted(campaign.calls) == [("model-a", 0), ("model-a", 1), ("model-b", 0), ("model-b", 1)]

    saved = {(r["example_idx"], r["metadata"]["annotator_group"]): r for r in records(campaign)}
    assert len(saved) == 4
    for (idx, group), record in saved.items():
        assert record["metadata"]["annotator_id"] == MODELS[group]
        assert record["annotations"] == [{"text": MODELS[group]}]
    db = pd.read_csv(campaign.dir / "db.csv")
    assert list(db["annotator_id"]) == ["model-a", "model-a", "model-b", "model-b"]

    # the detail page tells the judges apart
    results = llm_runs.finished_results(campaign.campaign)
    assert sorted((r["example_idx"], r["annotator_group"]) for r in results) == [(0, 0), (0, 1), (1, 0), (1, 1)]
    overview = campaign.campaign.get_overview()
    assert [(row["judge"], row["record"]) for row in overview] == [
        (MODELS[g], str([{"text": MODELS[g]}])) for g in (0, 0, 1, 1)
    ]


def test_clearing_one_row_keeps_the_other_judge(campaign):
    llm_runs.start(campaign.app, campaign.campaign, CampaignMode.LLM_EVAL, background=False)
    overview = campaign.campaign.get_overview()
    row = next(r for r in overview if r["example_idx"] == 0 and r["annotator_group"] == 1)

    llm_runs.clear_outputs(campaign.campaign, row["db_idx"])

    left = {(r["example_idx"], r["metadata"]["annotator_group"]) for r in records(campaign)}
    assert left == {(0, 0), (1, 0), (1, 1)}
    db = pd.read_csv(campaign.dir / "db.csv")
    assert list(db["status"]) == [ExampleStatus.FINISHED] * 2 + [ExampleStatus.FREE, ExampleStatus.FINISHED]


def test_judges_are_separate_annotators_in_the_tables_and_on_pages(campaign):
    llm_runs.start(campaign.app, campaign.campaign, CampaignMode.LLM_EVAL, background=False)
    annotation_tables.drop(str(campaign.dir))
    tables = annotation_tables.tables(campaign.dir, campaign.campaign.metadata)
    assert sorted(set(tables.submissions["annotator_key"])) == ["g0", "g1"]
    assert sorted(set(tables.assignments["annotator_key"])) == ["g0", "g1"]

    from factgenie.app import analyze_annotators

    viewer = SimpleNamespace(logged_in=False)
    assert analyze_annotators(viewer, campaign.campaign, tables) == [
        {"id": f"{CAMPAIGN_ID}/g0", "key": "g0", "kind": "llm", "label": "Judge 1"},
        {"id": f"{CAMPAIGN_ID}/g1", "key": "g1", "kind": "llm", "label": "Judge 2"},
    ]

    example = {
        "generated_outputs": [
            {
                "annotations": [
                    {"campaign_id": CAMPAIGN_ID, "annotator_id": MODELS[g], "annotator_group": g} for g in (0, 1)
                ]
            }
        ]
    }
    login = {"active": True, "public_pages": ["browse"]}
    payload = access.example_payload(
        access.Viewer(logged_in=False),
        example,
        {CAMPAIGN_ID: campaign.campaign.metadata},
        login,
        lambda campaign_id, annotator_id: None,
    )
    annotators = [a["annotator"] for a in payload["generated_outputs"][0]["annotations"]]
    assert annotators == [{"key": "g0", "label": "Judge 1"}, {"key": "g1", "label": "Judge 2"}]
