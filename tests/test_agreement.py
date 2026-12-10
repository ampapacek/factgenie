"""The Agreement tab of Analyze: `factgenie.agreement` on temporary campaigns."""

import json
import os
import threading
import time

import pytest

from factgenie import agreement, annotation_tables
from factgenie.annotators import Registry
from tests.analysis_helpers import CATEGORIES, make_campaign, record, sliders


@pytest.fixture
def tables_of(tmp_path):
    made = []

    def build(records, mode="crowdsourcing"):
        campaign = make_campaign(tmp_path / f"c{len(made)}", records, mode=mode)
        made.append(campaign)
        registry = Registry(campaign.dir) if mode == "crowdsourcing" else None
        return annotation_tables.tables(campaign.dir, campaign.metadata, registry)

    yield build
    for campaign in made:
        annotation_tables.drop(campaign.dir)


def keys_of(tables):
    return sorted(set(tables.submissions["annotator_key"]))


def test_reasons_of_the_campaign(tables_of):
    assert agreement.agreement(tables_of([]), CATEGORIES) == {"reason": agreement.NO_ANNOTATIONS}
    assert agreement.agreement(tables_of([record(0, "a", [0])]), CATEGORIES)["reason"] == agreement.ONE_ANNOTATOR
    one_each = tables_of([record(0, "a", [0]), record(1, "b", [0])])
    assert agreement.agreement(one_each, CATEGORIES)["reason"] == agreement.NO_SHARED
    # a skipped record is no shared output
    skipped = tables_of([record(0, "a", [0]), record(0, "b", [], skipped=True)])
    assert agreement.agreement(skipped, CATEGORIES)["reason"] == agreement.ONE_ANNOTATOR
    skipped_one = tables_of([record(0, "a", [0]), record(1, "b", [0]), record(0, "b", [], skipped=True)])
    assert agreement.agreement(skipped_one, CATEGORIES)["reason"] == agreement.NO_SHARED


def test_reasons_of_the_selection(tables_of):
    tables = tables_of([record(0, "a", [0]), record(0, "b", [0]), record(1, "c", [0])])
    a, b, c = keys_of(tables)
    assert agreement.agreement(tables, CATEGORIES, [a])["reason"] == agreement.SELECT_TWO
    assert agreement.agreement(tables, CATEGORIES, [a, c])["reason"] == agreement.NO_SHARED_SELECTED
    result = agreement.agreement(tables, CATEGORIES, [a, b])
    assert result["reason"] is None and result["pairs"] == 1 and result["shared_outputs"] == 1


def test_identical_spans_agree_and_an_unused_category_is_undefined(tables_of):
    tables = tables_of([record(0, "a", [0]), record(0, "b", [0]), record(1, "a", []), record(1, "b", [])])
    result = agreement.agreement(tables, CATEGORIES)
    assert result["reason"] is None and result["shared_outputs"] == 2 and result["raters"] == 2
    spans = result["spans"]
    assert spans["average"]["f1"] == {"value": 1.0, "pairs": 1}
    assert spans["average"]["f1_any"] == {"value": 1.0, "pairs": 1}
    assert spans["categories"] == [
        {"category": 0, "value": 1.0, "pairs": 1},
        {"category": 1, "value": None, "pairs": 0},
    ]
    assert spans["pairs"][0]["shared"] == 2


def test_a_span_only_one_side_marked_counts_against_f1(tables_of):
    # output 0: same span; output 1: only `a` marks one; F1 must drop below 1 (it used to ignore output 1)
    tables = tables_of([record(0, "a", [0]), record(0, "b", [0]), record(1, "a", [0]), record(1, "b", [])])
    f1 = agreement.agreement(tables, CATEGORIES)["spans"]["average"]["f1"]["value"]
    assert 0 < f1 < 1
    one_sided = tables_of([record(0, "a", [0]), record(0, "b", [])])
    assert agreement.agreement(one_sided, CATEGORIES)["spans"]["average"]["f1"] == {"value": 0.0, "pairs": 1}


def test_categories_differ_same_is_zero_any_is_one(tables_of):
    tables = tables_of([record(0, "a", [0]), record(0, "b", [1])])
    average = agreement.agreement(tables, CATEGORIES)["spans"]["average"]
    assert average["f1"]["value"] == 0.0 and average["f1_any"]["value"] == 1.0


def test_no_spans_on_shared_outputs_is_no_span_table(tables_of):
    tables = tables_of([record(0, "a", []), record(0, "b", []), record(1, "a", [0])])
    result = agreement.agreement(tables, CATEGORIES)
    assert result["reason"] is None and result["spans"] is None and result["gamma"] is False
    assert result["sliders"] is None


def test_slider_numbers(tables_of):
    records = [record(i, "a", [], sliders=sliders(Q=x, Flat=5)) for i, x in enumerate([1, 2, 3])]
    records += [record(i, "b", [], sliders=sliders(Q=y, Flat=y)) for i, y in enumerate([2, 4, 6])]
    result = agreement.agreement(tables_of(records), CATEGORIES, slider_order=["Q"])
    by_label = {r["label"]: r for r in result["sliders"]["average"]}
    assert [r["label"] for r in result["sliders"]["average"]] == ["Q", "Flat"]
    assert by_label["Q"] == {"label": "Q", "pairs": 1, "mad": 2.0, "r": 1.0, "r_pairs": 1}
    # `a` always gives 5: no correlation, but a difference
    assert by_label["Flat"]["r"] is None and by_label["Flat"]["mad"] == 1.667 and by_label["Flat"]["r_pairs"] == 0


def test_one_shared_slider_value_has_a_difference_but_no_correlation(tables_of):
    tables = tables_of([record(0, "a", [], sliders=sliders(Q=1)), record(0, "b", [], sliders=sliders(Q=4))])
    (row,) = agreement.agreement(tables, CATEGORIES)["sliders"]["pairs"]
    assert row["shared"] == 1 and row["mad"] == 3.0 and row["r"] is None


def test_averages_are_over_pairs_and_pairs_without_shared_outputs_are_left_out(tables_of):
    # a-b share output 0 (same span), a-c share output 1 (different categories), b-c share nothing
    tables = tables_of([record(0, "a", [0]), record(0, "b", [0]), record(1, "a", [0]), record(1, "c", [1])])
    result = agreement.agreement(tables, CATEGORIES)
    assert result["pairs"] == 2 and result["raters"] == 3 and result["shared_outputs"] == 2
    assert result["spans"]["average"]["f1"] == {"value": 0.5, "pairs": 2}


def test_llm_judges_are_raters(tables_of):
    tables = tables_of([record(0, "m1", [0]), record(0, "m2", [0])], mode="llm_eval")
    result = agreement.agreement(tables, CATEGORIES, ["g0", "g1"])
    assert result["reason"] is None
    assert (result["spans"]["pairs"][0]["a"], result["spans"]["pairs"][0]["b"]) == ("g0", "g1")


def test_gamma_scores(tables_of):
    pytest.importorskip("pygamma_agreement")
    tables = tables_of([record(0, "a", [0, 1]), record(0, "b", [0, 1]), record(1, "a", [0]), record(1, "b", [])])
    assert agreement.agreement(tables, CATEGORIES)["gamma"] is True
    result = agreement.gamma_scores(tables, CATEGORIES)
    assert result["average"]["pairs"] == 1 and result["average"]["value"] is not None
    (pair,) = result["pairs"]
    assert pair["gamma"] is not None and pair["gamma"] > 0.5

    one_sided = tables_of([record(0, "a", [0]), record(0, "b", [])])
    assert agreement.gamma_scores(one_sided, CATEGORIES)["pairs"][0]["gamma"] is None
    assert agreement.gamma_scores(tables_of([record(0, "a", [0])]), CATEGORIES) is None


def test_gamma_is_left_out_without_the_package(tables_of, monkeypatch):
    monkeypatch.setattr(agreement, "gamma_available", lambda: False)
    tables = tables_of([record(0, "a", [0]), record(0, "b", [0])])
    assert agreement.agreement(tables, CATEGORIES)["gamma"] is False
    assert agreement.gamma_scores(tables, CATEGORIES) is None


def test_by_pair_matrix(tables_of, monkeypatch):
    monkeypatch.setattr(agreement, "gamma_available", lambda: False)
    # a-b agree on output 0, a-c disagree on output 1, b-c share nothing
    records = [record(0, "a", [0], sliders=sliders(Q=1, P=2)), record(0, "b", [0], sliders=sliders(Q=3, P=2))]
    records += [record(1, "a", [0], sliders=sliders(Q=5)), record(1, "c", [1], sliders=sliders(Q=5))]
    tables = tables_of(records)
    a, b, c = keys_of(tables)
    matrix = agreement.agreement(tables, CATEGORIES)["matrix"]
    assert matrix["raters"] == [a, b, c]
    assert matrix["shared"] == {a: {b: 1, c: 1}, b: {a: 1}, c: {a: 1}}
    measures = {m["id"]: m for m in matrix["measures"]}
    assert "gamma" not in measures  # left out without the package

    f1 = measures["f1"]
    assert f1["cells"][a] == {b: 1.0, c: 0.0} and f1["cells"][b] == {a: 1.0}  # both ways, no cell without overlap
    assert f1["mean"] == {a: 0.5, b: 1.0, c: 0.0}

    (q,) = [m for m in matrix["measures"] if m["label"] == "Q"]
    # sliders show r first (undefined with one shared value), then the difference and the count
    assert q["signed"] and q["cells"][a] == {b: None, c: None} and q["second"][a] == {b: 2.0, c: 0.0}
    assert q["counts"][a] == {b: 1, c: 1} and q["shade"][a] == {}
    # all sliders: a-b average Q (2.0) and P (0.0); a-c has only Q
    assert measures["sliders-all"]["second"][a] == {b: 1.0, c: 0.0}
    assert not f1["signed"] and f1["counts"] is None
    assert [m["group"] for m in matrix["measures"]][:2] == ["Spans", "Spans"]


def test_by_pair_slider_colour_follows_r(tables_of, monkeypatch):
    monkeypatch.setattr(agreement, "gamma_available", lambda: False)
    # a-b rank 6 outputs alike, a-c opposite on 6, b-d alike on only 3 (fewer than FEW_SHARED)
    up, down = [1, 2, 3, 4, 5, 1], [5, 4, 3, 2, 1, 5]
    records = [record(i, "a", [0], sliders=sliders(Q=v)) for i, v in enumerate(up)]
    records += [record(i, "b", [0], sliders=sliders(Q=v + 1)) for i, v in enumerate(up)]
    records += [record(i, "c", [0], sliders=sliders(Q=v)) for i, v in enumerate(down)]
    records += [record(i, "d", [0], sliders=sliders(Q=v + 2)) for i, v in enumerate(up[:3])]
    tables = tables_of(records)
    a, b, c, d = keys_of(tables)
    matrix = agreement.agreement(tables, CATEGORIES)["matrix"]
    (q,) = [m for m in matrix["measures"] if m["label"] == "Q"]
    assert q["cells"][a][b] == 1.0 and q["second"][a][b] == 1.0  # always one point apart, same ranking
    assert q["shade"][a][b] == 1.0 and q["shade"][a][c] < 0  # opposite ranking: red
    assert q["counts"][b][d] == 3 and q["shade"][b][d] == pytest.approx(agreement.FEW_SHARED_WEIGHT)
    assert matrix["few_shared"] == agreement.FEW_SHARED


def test_gamma_available_does_not_import_the_gamma_package():
    import subprocess
    import sys

    code = "import sys; from factgenie import agreement; agreement.gamma_available(); print('pygamma_agreement' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip().splitlines()[-1] == "False"


def test_gamma_is_computed_once_for_the_same_annotations(tables_of, monkeypatch):
    pytest.importorskip("pygamma_agreement")
    agreement._gamma_cache.clear()
    calls = []
    real = agreement._gamma
    monkeypatch.setattr(agreement, "_gamma", lambda *args: calls.append(1) or real(*args))
    tables = tables_of([record(0, "a", [0, 1]), record(0, "b", [0, 1])])
    first = agreement.gamma_scores(tables, CATEGORIES)
    first["pairs"].clear()  # a caller changing its copy does not change the cache
    second = agreement.gamma_scores(tables, CATEGORIES)
    assert len(calls) == 1 and len(second["pairs"]) == 1

    changed = tables_of([record(0, "a", [0, 1]), record(0, "b", [0])])
    agreement.gamma_scores(changed, CATEGORIES)
    assert len(calls) == 2
    agreement._gamma_cache.clear()


def test_a_failed_gamma_is_not_a_zero(tables_of, monkeypatch):
    pa = pytest.importorskip("pygamma_agreement")
    agreement._gamma_cache.clear()

    def raises(self, *args, **kwargs):
        raise RuntimeError("alignment failed")

    monkeypatch.setattr(pa.Continuum, "compute_gamma", raises)
    tables = tables_of([record(0, "a", [0, 1]), record(0, "b", [0, 1])])
    (pair,) = agreement.gamma_scores(tables, CATEGORIES)["pairs"]
    assert pair["gamma"] is None and pair["failed"] is True
    agreement._gamma_cache.clear()


# ----- gamma as a background job (`gamma_job`) -----


def wait_for_job(tables, cache_dir, timeout=30):
    deadline = time.time() + timeout
    while True:
        result = agreement.gamma_job(tables, CATEGORIES, None, cache_dir)
        if not (result and result.get("pending")):
            return result
        assert time.time() < deadline, "gamma job did not finish"
        time.sleep(0.02)


@pytest.fixture
def fake_gamma(monkeypatch):
    """`_gamma` without pygamma: 0.5 for every pair, after `gate` is set."""
    agreement._gamma_cache.clear()
    monkeypatch.setattr(agreement, "gamma_available", lambda: True)
    gate = threading.Event()
    calls = []

    def fake(spans, a, b, example_list):
        assert gate.wait(10)
        calls.append((a, b))
        return 0.5, False

    monkeypatch.setattr(agreement, "_gamma", fake)
    yield gate, calls
    gate.set()
    agreement._gamma_cache.clear()


def test_gamma_job_is_pending_then_ready(tables_of, fake_gamma, tmp_path):
    gate, calls = fake_gamma
    tables = tables_of([record(0, "a", [0]), record(0, "b", [0]), record(0, "c", [0])])
    assert agreement.gamma_job(tables, CATEGORIES, None, tmp_path) == {"pending": True, "done": 0, "total": 3}
    # asked again while it runs: no second job
    assert agreement.gamma_job(tables, CATEGORIES, None, tmp_path)["pending"] is True
    gate.set()
    result = wait_for_job(tables, tmp_path)
    assert [p["gamma"] for p in result["pairs"]] == [0.5, 0.5, 0.5] and result["average"]["value"] == 0.5
    assert len(calls) == 3 and not list(tmp_path.glob("*.running"))


def test_gamma_job_result_is_shared_through_the_file(tables_of, fake_gamma, tmp_path):
    gate, calls = fake_gamma
    gate.set()
    tables = tables_of([record(0, "a", [0]), record(0, "b", [0])])
    wait_for_job(tables, tmp_path)
    agreement._gamma_cache.clear()  # another worker process: nothing in memory
    assert agreement.gamma_job(tables, CATEGORIES, None, tmp_path)["pairs"][0]["gamma"] == 0.5
    assert len(calls) == 1


def test_gamma_job_of_another_process_reports_its_progress(tables_of, fake_gamma, tmp_path):
    gate, calls = fake_gamma
    tables = tables_of([record(0, "a", [0]), record(0, "b", [0])])
    key, _, _ = agreement._gamma_plan(tables, CATEGORIES, None)
    _, marker = agreement._job_files(tmp_path, key)
    marker.write_text(json.dumps({"done": 0, "total": 1}))
    assert agreement.gamma_job(tables, CATEGORIES, None, tmp_path) == {"pending": True, "done": 0, "total": 1}
    assert calls == []

    # a marker nobody touched for long is a dead job: it is started again
    old = time.time() - agreement.GAMMA_JOB_STALE_SECONDS - 1
    os.utime(marker, (old, old))
    gate.set()
    assert wait_for_job(tables, tmp_path)["pairs"][0]["gamma"] == 0.5
    assert len(calls) == 1


def test_gamma_job_with_nothing_to_compare(tables_of, fake_gamma, tmp_path):
    assert agreement.gamma_job(tables_of([record(0, "a", [0])]), CATEGORIES, None, tmp_path) is None
