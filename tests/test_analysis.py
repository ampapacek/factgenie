import json
import os
from types import SimpleNamespace

import pandas as pd
import pytest

from factgenie import analysis, annotation_tables
from factgenie.annotators import Registry

CATEGORIES = [{"name": "Wrong"}, {"name": "Other"}]
APP = SimpleNamespace(config={})


def record(example_idx, annotator_id, spans=(), setup="s1", **extra):
    """A saved record. `spans` is a list of category indices; `extra` can set flags, sliders, text_fields, skipped."""
    spans = [{"type": t, "start": 5 * i, "text": f"span{i}", "reason": ""} for i, t in enumerate(spans)]
    return {
        "dataset": "d",
        "split": "test",
        "setup_id": setup,
        "example_idx": example_idx,
        "annotations": spans,
        "flags": [],
        "options": [],
        "sliders": [],
        "text_fields": [],
        "metadata": {"annotator_id": annotator_id},
        **extra,
    }


def make_campaign(path, records, mode="crowdsourcing", assigned=(), categories=CATEGORIES):
    """A campaign directory with these records. `assigned` are extra db.csv rows `(example_idx, annotator, status)`."""
    os.makedirs(path / "files", exist_ok=True)
    annotator_ids = sorted({r["metadata"]["annotator_id"] for r in records} | {a for _, a, _ in assigned})
    group_of = {a: i for i, a in enumerate(annotator_ids)}
    rows = []
    with open(path / "files" / "records.jsonl", "w", encoding="utf-8") as f:
        for r in records:
            r["metadata"]["annotator_group"] = group_of[r["metadata"]["annotator_id"]]
            f.write(json.dumps(r) + "\n")
            rows.append((r["example_idx"], r["metadata"]["annotator_id"], "finished", r["setup_id"]))
    rows += [(i, a, status, "s1") for i, a, status in assigned]
    db = [
        {
            "dataset": "d",
            "split": "test",
            "setup_id": setup,
            "example_idx": i,
            "batch_idx": 0,
            "annotator_group": group_of[a],
            "annotator_id": a,
            "status": status,
            "start": 100,
            "end": 200,
        }
        for i, a, status, setup in rows
    ]
    pd.DataFrame(db).to_csv(path / "db.csv", index=False)
    if mode == "crowdsourcing":
        registry = Registry(str(path))
        for a in annotator_ids:
            registry.register(a)
    metadata = {"id": path.name, "mode": mode, "config": {"annotation_span_categories": categories}}
    annotation_tables.drop(str(path))
    return SimpleNamespace(campaign_id=path.name, dir=str(path), metadata=metadata)


@pytest.fixture
def three(tmp_path):
    """One output annotated by three annotators with 1, 2 and 3 spans (all of category 0)."""
    campaign = make_campaign(
        tmp_path / "three",
        [record(0, "ann-a", [0]), record(0, "ann-b", [0, 0]), record(0, "ann-c", [0, 0, 0])],
    )
    yield campaign
    annotation_tables.drop(campaign.dir)


# -------- the loaders on M6 --------


def test_loaders_give_the_columns_the_iaa_code_reads(three):
    spans = analysis.generate_span_index(APP, three)
    for column in (
        "campaign_id",
        "dataset",
        "split",
        "setup_id",
        "example_idx",
        "annotator_group",
        "annotation_type",
        "annotation_start",
        "annotation_text",
        "annotation_reason",
        "annotator_id",
    ):
        assert column in spans.columns
    assert len(spans) == 6
    assert set(spans["annotator_id"]) == {"ann-a", "ann-b", "ann-c"}
    assert spans["annotation_type"].dtype.kind == "i"

    examples = analysis.generate_example_index(APP, three)
    assert len(examples) == 3
    assert sorted(examples["cat_0"]) == [1, 2, 3] and set(examples["cat_1"]) == {0}
    assert all(isinstance(a, list) for a in examples["annotations"])


def test_span_index_leaves_out_a_category_that_does_not_exist(tmp_path):
    campaign = make_campaign(tmp_path / "c", [record(0, "ann-a", [0, 7])])
    assert list(analysis.generate_span_index(APP, campaign)["annotation_type"]) == [0]


def test_span_index_of_a_campaign_without_spans_is_empty(tmp_path):
    campaign = make_campaign(tmp_path / "c", [record(0, "ann-a")])
    assert analysis.generate_span_index(APP, campaign).empty


def test_compute_span_index_works_on_the_new_loader(three):
    out = analysis.compute_span_index(APP, [three.campaign_id], {three.campaign_id: three})
    assert "annotation_end" in out.columns and len(out) == 6


def test_tables_are_read_once_for_two_requests_and_again_after_a_change(three, monkeypatch):
    calls = []
    real = annotation_tables._build
    monkeypatch.setattr(annotation_tables, "_build", lambda *a: calls.append(1) or real(*a))
    analysis.generate_example_index(APP, three)
    analysis.generate_span_index(APP, three)
    assert len(calls) == 1
    annotation_tables.drop(three.dir)
    analysis.generate_example_index(APP, three)
    assert len(calls) == 2
