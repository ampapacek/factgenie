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


# -------- span averages --------


def stats_of(campaign, **kwargs):
    return analysis.compute_statistics(analysis.campaign_tables(APP, campaign), CATEGORIES, **kwargs)


def row_of(statistics, category=0, setup="s1"):
    rows = [r for r in statistics["ann_counts"]["full"] if r["annotation_type"] == category and r["setup_id"] == setup]
    assert len(rows) == 1
    return rows[0]


def test_each_annotation_counts_once_not_each_output(three):
    row = row_of(stats_of(three))
    assert row["ann_count"] == 6
    assert row["example_count"] == 1 and row["annotation_count"] == 3
    # upstream's numbers for these data would be 6 and 3
    assert row["avg_count"] == 2.0 and row["prevalence"] == 1.0


def test_one_annotator_per_output_gives_upstream_numbers(tmp_path):
    campaign = make_campaign(
        tmp_path / "c",
        [record(0, "ann-a", [0, 0]), record(1, "ann-a", []), record(2, "ann-b", [0]), record(3, "ann-b")],
    )
    row = row_of(stats_of(campaign))
    assert row["example_count"] == row["annotation_count"] == 4
    assert row["avg_count"] == 0.75 and row["prevalence"] == 0.5  # 3 spans / 4 outputs, 2 of 4 outputs affected


def test_each_annotator_equally_weighs_annotators_equally(tmp_path):
    records = [record(i, "ann-a", [0]) for i in range(10)] + [record(10, "ann-b", [])]
    campaign = make_campaign(tmp_path / "c", records)
    each_annotation = row_of(stats_of(campaign))
    each_annotator = row_of(stats_of(campaign, averaging="annotator"))
    assert each_annotation["avg_count"] == round(10 / 11, 3)
    assert each_annotator["avg_count"] == 0.5 and each_annotator["prevalence"] == 0.5
    assert each_annotator["ann_count"] == 10


def test_skipped_records_are_left_out_and_empty_ones_count(tmp_path):
    records = [
        record(0, "ann-a", [0]),
        record(1, "ann-a", [], skipped=True),
        record(2, "ann-a", []),
        record(3, "ann-a", [], flags=[{"label": "x", "value": True}]),
    ]
    campaign = make_campaign(tmp_path / "c", records)
    statistics = stats_of(campaign)
    row = row_of(statistics)
    assert row["annotation_count"] == 3 and row["example_count"] == 3
    assert row["avg_count"] == round(1 / 3, 3)
    # the skipped record is left out of the extra fields too
    assert statistics["extra_fields"]["x"] == {True: 1}


def test_an_old_averaging_value_is_the_default(three):
    assert stats_of(three, averaging="pooled") == stats_of(three)
    assert analysis.averaging_of("annotator") == "annotator" and analysis.averaging_of(None) == "annotation"


def test_the_annotator_filter_takes_keys_and_ignores_others(three):
    tables = analysis.campaign_tables(APP, three)
    keys = sorted(set(tables.submissions["annotator_key"]))
    assert len(keys) == 3 and all(keys)
    one = stats_of(three, selected_keys=[keys[1]])
    assert row_of(one)["ann_count"] == 2 and row_of(one)["annotation_count"] == 1
    for unknown in (["ann-b"], ["nobody"], [""], []):  # a real ID, an alias-like value, nothing
        assert row_of(stats_of(three, selected_keys=unknown))["ann_count"] == 6


def test_a_campaign_without_records_has_no_statistics(tmp_path):
    campaign = make_campaign(tmp_path / "c", [], assigned=[(0, "ann-a", "assigned")])
    assert stats_of(campaign) == {}


def test_only_empty_records_have_extra_fields_but_no_span_table(tmp_path):
    campaign = make_campaign(tmp_path / "c", [record(0, "ann-a")])
    statistics = stats_of(campaign)
    assert "ann_counts" not in statistics and statistics["extra_fields"] == {}
