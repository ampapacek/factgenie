import json
import logging
import os
from types import SimpleNamespace

import pandas as pd
import pytest

import factgenie.workflows as workflows
from factgenie import annotation_tables as at
from factgenie.annotation_store import Store, Unit
from factgenie.annotators import Registry
from factgenie.campaign import CampaignMode

ROWS = [
    # example_idx, batch_idx, annotator_id, status
    (0, 0, "ann.one", "finished"),
    (1, 0, "ann.one", "finished"),
    (2, 1, "Zoë", "assigned"),
    (3, 1, "", "free"),
]


def make_campaign(path, rows=ROWS, campaign_id="camp-a", mode="crowdsourcing", setup_id="s1"):
    os.makedirs(path / "files", exist_ok=True)
    pd.DataFrame(
        [
            {
                "dataset": "ds",
                "split": "test",
                "setup_id": setup_id,
                "example_idx": example_idx,
                "batch_idx": batch_idx,
                "annotator_group": 0,
                "annotator_id": annotator_id,
                "status": status,
                "start": 100 if annotator_id else None,
                "end": 200 if status == "finished" else None,
            }
            for example_idx, batch_idx, annotator_id, status in rows
        ]
    ).to_csv(path / "db.csv", index=False)
    metadata = {"id": campaign_id, "mode": mode, "config": {}}
    (path / "metadata.json").write_text(json.dumps(metadata))
    return metadata


def record(example_idx, annotator_id, setup_id="s1", **content):
    rec = {
        "dataset": "ds",
        "split": "test",
        "setup_id": setup_id,
        "example_idx": example_idx,
        "annotations": [],
        "flags": [],
        "options": [],
        "sliders": [],
        "text_fields": [],
        "metadata": {"annotator_id": annotator_id, "annotator_group": 0, "campaign_id": "camp-a"},
    }
    rec.update(content)
    return rec


def write_records(path, name, records):
    with open(path / "files" / name, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


SPANS = [
    {"type": 0, "start": 3, "text": "castle", "reason": "not in the input", "reason_presets": ["p1"]},
    {"type": "x", "start": 10, "text": "tower"},
    {"type": 1, "start": 20, "text": ""},
]


@pytest.fixture
def campaign(tmp_path):
    metadata = make_campaign(tmp_path)
    registry = Registry(str(tmp_path))
    registry.register("ann.one")
    registry.register("Zoë")
    write_records(
        tmp_path,
        "batch-0.jsonl",
        [
            record(0, "ann.one", annotations=SPANS),
            record(1, "ann.one", skipped=True, skip_reason="unreadable"),
        ],
    )
    write_records(tmp_path, "batch-1.jsonl", [record(2, "Zoë", sliders=[{"label": "Fluency", "value": 3}])])
    at.drop(tmp_path)
    yield SimpleNamespace(dir=tmp_path, metadata=metadata, registry=registry)
    at.drop(tmp_path)


def build(c):
    return at.tables(c.dir, c.metadata, c.registry)


def test_the_three_tables_have_their_columns(campaign):
    t = build(campaign)
    assert list(t.submissions.columns) == at.SUBMISSION_COLUMNS
    assert list(t.spans.columns) == at.SPAN_COLUMNS
    assert list(t.assignments.columns) == at.ASSIGNMENT_COLUMNS


def test_submissions_carry_state_and_span_count_from_m2(campaign):
    subs = build(campaign).submissions.set_index("example_idx")
    assert subs.loc[0, "state"] == "done" and subs.loc[0, "span_count"] == 2
    assert subs.loc[1, "state"] == "skipped" and subs.loc[1, "skip_reason"] == "unreadable"
    assert subs.loc[2, "state"] == "empty"
    assert set(subs["kind"]) == {"human"}


def test_annotators_are_named_by_registry_key(campaign):
    t = build(campaign)
    subs = t.submissions.set_index("example_idx")
    assert subs.loc[0, "annotator_key"] == "a1"
    assert subs.loc[2, "annotator_key"] == "a2"
    assert set(t.spans["annotator_key"]) == {"a1"}
    assert "annotator_id" not in t.spans.columns


def test_an_id_without_registry_entry_gets_an_empty_key_and_one_warning(campaign, caplog):
    write_records(campaign.dir, "batch-2.jsonl", [record(3, "stranger"), record(4, "stranger.two")])
    with caplog.at_level(logging.WARNING, logger="factgenie"):
        subs = build(campaign).submissions.set_index("example_idx")
    assert subs.loc[3, "annotator_key"] == "" and subs.loc[4, "annotator_key"] == ""
    assert len([r for r in caplog.records if "registry" in r.getMessage()]) == 1


def test_spans_keep_text_only_and_category_index_as_int(campaign):
    spans = build(campaign).spans
    assert spans["annotation_text"].tolist() == ["castle", "tower"]
    assert spans["category_idx"].tolist()[0] == 0
    assert pd.isna(spans["category_idx"].tolist()[1])
    assert spans["annotation_start"].tolist() == [3, 10]
    assert spans["reason_presets"].tolist()[0] == ["p1"]


def test_batch_idx_is_joined_from_db_csv(campaign):
    subs = build(campaign).submissions.set_index("example_idx")
    assert subs.loc[0, "batch_idx"] == 0 and subs.loc[2, "batch_idx"] == 1


def test_assignments_hold_every_db_row_with_free_rows(campaign):
    a = build(campaign).assignments.set_index("example_idx")
    assert len(a) == 4
    assert a.loc[3, "status"] == "free" and a.loc[3, "annotator_key"] == "" and a.loc[3, "annotator_id"] == ""
    assert a.loc[2, "annotator_key"] == "a2"


def test_llm_campaign_has_kind_llm_judge_key_and_no_batch(tmp_path):
    metadata = make_campaign(
        tmp_path, rows=[(0, 0, "model-x-camp-l", "finished")], campaign_id="camp-l", mode="llm_eval"
    )
    write_records(tmp_path, "out.jsonl", [record(0, "model-x-camp-l", annotations=SPANS[:1])])
    at.drop(tmp_path)
    t = at.tables(tmp_path, metadata, None)
    sub = t.submissions.iloc[0]
    assert sub["kind"] == "llm" and sub["annotator_key"] == "g0" and sub["annotator_id"] == "model-x-camp-l"
    assert sub["batch_idx"] is None or pd.isna(sub["batch_idx"])
    assert t.assignments.iloc[0]["kind"] == "llm" and t.assignments.iloc[0]["annotator_key"] == "g0"
    at.drop(tmp_path)


def test_files_in_subfolders_are_ignored(campaign):
    os.makedirs(campaign.dir / "files" / "old")
    (campaign.dir / "files" / "old" / "backup.jsonl").write_text(json.dumps(record(9, "ann.one")) + "\n")
    assert 9 not in build(campaign).submissions["example_idx"].tolist()


def test_cache_hit_when_nothing_changed(campaign):
    assert build(campaign) is build(campaign)


def test_cache_miss_after_a_write_of_another_size_in_the_same_second(campaign):
    first = build(campaign)
    path = campaign.dir / "files" / "batch-1.jsonl"
    st = os.stat(path)
    write_records(campaign.dir, "batch-1.jsonl", [record(2, "Zoë", text_fields=[{"label": "c", "value": "ok"}])])
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    second = build(campaign)
    assert second is not first
    assert second.submissions.set_index("example_idx").loc[2, "state"] == "done"


def test_cache_miss_after_drop(campaign):
    first = build(campaign)
    at.drop(campaign.dir)
    assert build(campaign) is not first


def test_a_save_through_the_store_hook_drops_the_cache(campaign, monkeypatch):
    app = SimpleNamespace(db={})
    monkeypatch.setattr(workflows, "LLMCampaignEval", lambda campaign_id: SimpleNamespace())
    hooked = workflows.instantiate_campaign(app, "camp-a", CampaignMode.LLM_EVAL)

    first = build(campaign)
    store = Store(campaign.dir, None, on_change=hooked.on_change)
    with store.transaction() as tx:
        tx.save(Unit(0, "ds", "test", "s1", 1), record(1, "ann.one", flags=[{"label": "f", "value": True}]))
    dropped = os.path.realpath(campaign.dir) not in at._cache
    assert dropped and app.db["annotation_index_stale"] is True
    assert build(campaign) is not first


def test_join_of_two_campaigns(campaign, tmp_path_factory):
    other_dir = tmp_path_factory.mktemp("other")
    metadata = make_campaign(other_dir, rows=[(0, 0, "x", "finished")], campaign_id="camp-b", setup_id="s2")
    registry = Registry(str(other_dir))
    registry.register("x")
    write_records(other_dir, "b.jsonl", [record(0, "x", setup_id="s2", annotations=SPANS[:1])])
    joined = at.join([build(campaign), at.tables(other_dir, metadata, registry)])
    assert sorted(set(joined.submissions["campaign_id"])) == ["camp-a", "camp-b"]
    assert len(joined.spans) == 3 and len(joined.assignments) == 5
    empty = at.join([])
    assert list(empty.submissions.columns) == at.SUBMISSION_COLUMNS and empty.submissions.empty
    at.drop(other_dir)
