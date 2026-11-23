import pytest

from factgenie import analysis, annotation_tables, annotator_stats
from tests.analysis_helpers import APP, make_campaign, record, sliders


@pytest.fixture
def campaign(tmp_path):
    """ann-a: 3 outputs (one skipped, one with nothing marked); ann-b: 2 (one with text); ann-c: only assigned."""
    campaign = make_campaign(
        tmp_path / "cov",
        [
            record(0, "ann-a", [0, 0], sliders=sliders(Quality=2)),
            record(1, "ann-a", [], skipped=True),
            record(2, "ann-a", []),
            record(0, "ann-b", [0], sliders=sliders(Quality=6, Other=1), text_fields=[{"label": "c", "value": "hi"}]),
            record(1, "ann-b", [0], setup="s2"),
        ],
        assigned=[(1, "ann-c", "assigned"), (3, "ann-a", "assigned")],
    )
    yield campaign
    annotation_tables.drop(campaign.dir)


def tables_of(campaign):
    return analysis.campaign_tables(APP, campaign)


def keys_of(campaign):
    registry = {r["annotator_id"]: r["annotator_key"] for r in tables_of(campaign).submissions.to_dict("records")}
    return registry


def test_by_annotator_counts_per_key(campaign):
    keys = keys_of(campaign)
    rows = {r["key"]: r for r in annotator_stats.by_annotator(tables_of(campaign).submissions, ["Quality"])}
    a, b = rows[keys["ann-a"]], rows[keys["ann-b"]]
    assert (a["outputs"], a["skipped"], a["avg_spans"], a["outputs_with_text"]) == (2, 1, 1.0, 0)
    assert a["slider_avgs"] == {"Quality": 2.0}
    assert (b["outputs"], b["skipped"], b["outputs_with_text"]) == (2, 0, 1)
    assert list(b["slider_avgs"]) == ["Quality", "Other"]
    assert "ann-c" not in keys and len(rows) == 2  # ann-c has no record


def test_by_annotator_has_no_real_id(campaign):
    rows = annotator_stats.by_annotator(tables_of(campaign).submissions)
    assert "ann-" not in str(rows)
    assert all("annotator_id" not in r for r in rows)


def test_coverage_cells(campaign):
    tables = tables_of(campaign)
    keys = {r["annotator_id"]: r["annotator_key"] for r in tables.assignments.to_dict("records")}
    result = annotator_stats.coverage(tables.submissions, tables.assignments)
    a, b, c = keys["ann-a"], keys["ann-b"], keys["ann-c"]
    assert result["annotators"] == sorted([a, b, c], key=lambda k: (len(k), k))
    rows = {(r["example_idx"], r["setup_id"]): r for r in result["rows"]}
    assert rows[(0, "s1")]["cells"][a]["state"] == "done" and rows[(0, "s1")]["cells"][b]["state"] == "done"
    assert rows[(1, "s1")]["cells"][a]["state"] == "skipped"
    assert rows[(1, "s1")]["cells"][c]["state"] == "assigned"
    assert rows[(2, "s1")]["cells"][a]["state"] == "empty"
    assert rows[(3, "s1")]["cells"][a]["state"] == "assigned"
    assert rows[(0, "s1")]["cells"][a]["start"] == 100 and rows[(0, "s1")]["cells"][a]["end"] == 200
    # never given: no cell
    assert c not in rows[(0, "s1")]["cells"] and b not in rows[(2, "s1")]["cells"]
    assert a not in rows[(1, "s2")]["cells"]


def test_coverage_counts_planned_done_and_totals(campaign):
    tables = tables_of(campaign)
    result = annotator_stats.coverage(tables.submissions, tables.assignments)
    rows = {(r["example_idx"], r["setup_id"]): r for r in result["rows"]}
    assert (rows[(0, "s1")]["done"], rows[(0, "s1")]["planned"], rows[(0, "s1")]["free"]) == (2, 2, 0)
    assert (rows[(1, "s1")]["done"], rows[(1, "s1")]["planned"]) == (0, 2)  # skipped and assigned are not done
    assert rows[(2, "s1")]["done"] == 1  # nothing marked is done
    keys = {r["annotator_id"]: r["annotator_key"] for r in tables.assignments.to_dict("records")}
    assert result["totals"][keys["ann-a"]] == {"done": 2, "skipped": 1, "assigned": 1}


def test_coverage_rows_are_sorted_and_shaded_by_example(campaign):
    tables = tables_of(campaign)
    rows = annotator_stats.coverage(tables.submissions, tables.assignments)["rows"]
    order = [(r["example_idx"], r["setup_id"]) for r in rows]
    assert order == sorted(order)
    shades = {r["example_idx"]: r["shade"] for r in rows}
    assert shades[0] != shades[1] and shades[1] != shades[2]
    assert len({r["shade"] for r in rows if r["example_idx"] == 1}) == 1


def test_coverage_keeps_free_rows(tmp_path):
    import pandas as pd

    campaign = make_campaign(tmp_path / "f", [record(0, "ann-a", [0])])
    db = pd.read_csv(tmp_path / "f" / "db.csv")
    free = db.iloc[[0]].copy()
    free["annotator_group"], free["annotator_id"], free["status"] = 5, None, "free"
    free["example_idx"] = 9
    pd.concat([db, free]).to_csv(tmp_path / "f" / "db.csv", index=False)
    annotation_tables.drop(campaign.dir)
    tables = tables_of(campaign)
    rows = {r["example_idx"]: r for r in annotator_stats.coverage(tables.submissions, tables.assignments)["rows"]}
    assert (rows[9]["free"], rows[9]["planned"], rows[9]["cells"]) == (1, 1, {})


def test_coverage_is_none_without_assignments(tmp_path):
    campaign = make_campaign(tmp_path / "e", [])
    import os

    os.remove(tmp_path / "e" / "db.csv")
    annotation_tables.drop(campaign.dir)
    tables = tables_of(campaign)
    assert annotator_stats.coverage(tables.submissions, tables.assignments) is None


def test_coverage_cells_carry_the_redo_status(campaign):
    from factgenie.annotation_store import Unit

    tables = tables_of(campaign)
    rows = tables.assignments.to_dict("records")
    keys = {r["annotator_id"]: r["annotator_key"] for r in rows}
    group = {(r["annotator_id"], r["example_idx"]): r["annotator_group"] for r in rows}
    statuses = {
        (Unit(group["ann-a", 0], "d", "test", "s1", 0), "ANN-A"): "pending",  # the case of the ID does not matter
        (Unit(group["ann-b", 0], "d", "test", "s1", 0), "ann-b"): "completed",
        (Unit(group["ann-a", 2], "d", "test", "s1", 2), "ann-a"): "cancelled",
        (Unit(0, "d", "test", "s1", 2), "ann-b"): "pending",  # ann-b never had output 2: no cell
        (Unit(group["ann-b", 0], "d", "test", "s1", 0), "ann-a"): "pending",  # ann-a's unit is another group
    }
    rows = {
        (r["example_idx"], r["setup_id"]): r
        for r in annotator_stats.coverage(tables.submissions, tables.assignments, statuses)["rows"]
    }
    cells = rows[(0, "s1")]["cells"]
    assert cells[keys["ann-a"]]["redo"] == "pending" and cells[keys["ann-b"]]["redo"] == "completed"
    assert "redo" not in rows[(2, "s1")]["cells"][keys["ann-a"]]
    assert keys["ann-b"] not in rows[(2, "s1")]["cells"]
    assert "redo" not in rows[(1, "s1")]["cells"][keys["ann-a"]]
