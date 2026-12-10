#!/usr/bin/env python3

"""Agreement between the annotators of one campaign: the Agreement tab of Analyze. No Flask.

The raters are the annotators of the campaign by `annotator_key`: the registry key of a human, `g<group>` of an LLM
judge. Only non-skipped records count. Two raters are compared on their shared outputs, the outputs both of them
annotated. An average is over the pairs where the number is defined; a number that cannot be computed is None (the
page shows "—"), never 0.

Spans: F1 from `iaa/f1.py` (same category and any category, and per category). Gamma from `iaa/gamma.py` (when
`pygamma-agreement` is installed) is slow, seconds per campaign, so it is a call of its own (`gamma_scores`) that the
page makes when the tab is opened. Sliders: mean absolute difference and Pearson correlation per slider.
"""

import collections
import copy
import hashlib
import importlib.util
import itertools
import json
import logging
import math
import os
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

from factgenie import analysis, annotation_record
from factgenie.iaa import f1, gamma

logger = logging.getLogger("factgenie")


class _NoSolverNotice(logging.Filter):
    """`pygamma-agreement` logs "CBC solver not installed. Using GLPK." on the root logger for every pair it aligns.
    GLPK gives the same result, so the line is noise."""

    def filter(self, record):
        return not str(record.msg).startswith("CBC solver not installed")


logging.getLogger().addFilter(_NoSolverNotice())

UNIT = ["dataset", "split", "setup_id", "example_idx"]

# Why the tab has no tables. The page turns these into a sentence.
NO_ANNOTATIONS = "no_annotations"  # nothing saved yet (skipped records left out)
ONE_ANNOTATOR = "one_annotator"  # one rater in the campaign
NO_SHARED = "no_shared"  # several raters, but no output that two of them annotated
SELECT_TWO = "select_two"  # the annotator selection leaves fewer than two raters
NO_SHARED_SELECTED = "no_shared_selected"  # the selected raters share no output


def gamma_available():
    """Whether the gamma packages are installed. Only looks them up: importing `pygamma_agreement` takes seconds, so
    `iaa/gamma.py` does it when gamma is computed."""
    return all(importlib.util.find_spec(name) is not None for name in ("pyannote.core", "pygamma_agreement"))


# By pair: a slider correlation over fewer shared values than this is shown in a lighter colour
FEW_SHARED = 5
FEW_SHARED_WEIGHT = 0.4


def _rater_units(submissions):
    """`{rater: set of units}` of the non-skipped records."""
    records = analysis.not_skipped(submissions)
    units = {}
    for key, group in records.groupby(records["annotator_key"].astype(str)):
        if key:
            units[key] = set(map(tuple, group[UNIT].itertuples(index=False)))
    return units


def _pairs(units):
    """`[(a, b, shared units)]` for every pair of raters with at least one shared output, raters in sorted order."""
    pairs = []
    for a, b in itertools.combinations(sorted(units, key=_rater_order), 2):
        shared = units[a] & units[b]
        if shared:
            pairs.append((a, b, sorted(shared)))
    return pairs


def _rater_order(key):
    # judges `g<n>` by number, everybody else by key
    if key.startswith("g") and key[1:].isdigit():
        return (0, int(key[1:]), "")
    return (1, 0, key)


def _summary(values):
    """`{"value": the mean of the defined values, "pairs": how many there are}`."""
    defined = [v for v in values if v is not None]
    return {"value": _mean(defined), "pairs": len(defined)}


def _mean(values):
    values = [v for v in values if v is not None]
    if not values:
        return None
    return round(float(np.mean(values)), 3)


def _span_frame(tables, categories):
    """The spans in the form `iaa/f1.py` and `iaa/gamma.py` read: the rater in `campaign_id`, `annotator_group` 0.
    Those modules pair `(campaign_id, group)`; inside one campaign the rater takes the campaign's place."""
    spans = analysis.span_index_of(tables, categories)
    spans = spans[spans["annotator_key"].astype(str) != ""].copy()
    spans["annotation_end"] = spans["annotation_start"] + spans["annotation_text"].astype(str).str.len()
    spans = spans[spans["annotation_end"] > spans["annotation_start"]]
    spans["campaign_id"] = spans["annotator_key"].astype(str)
    spans["annotator_group"] = 0
    spans["annotator_group_id"] = spans["campaign_id"]
    return spans.reset_index(drop=True)


def _pair_spans(spans, a, b, shared):
    pair = spans[spans["campaign_id"].isin([a, b])]
    shared_index = pd.MultiIndex.from_tuples(shared, names=UNIT)
    return pair[pd.MultiIndex.from_frame(pair[UNIT]).isin(shared_index)]


def _f1(spans, a, b, example_list, match_mode, categories):
    """`(overall, {category: f1})`; None where neither rater marked anything (in that category)."""
    if spans.empty:
        return None, {c: None for c in range(len(categories))}
    metrics = f1.compute_f1_scores(
        span_index=spans,
        annotator_groups=[(a, 0), (b, 0)],
        example_list=example_list,
        match_mode=match_mode,
        category_breakdown=True,
    )
    per_category = {}
    for c in range(len(categories)):
        m = metrics.get("categories", {}).get(c)
        per_category[c] = m["f1"] if m and (m["ref_length"] or m["hyp_length"]) else None
    overall = metrics["f1"] if metrics["ref_length"] or metrics["hyp_length"] else None
    return overall, per_category


def _gamma(spans, a, b, example_list):
    """`(gamma, failed)`: the mean gamma over the shared outputs where both raters marked spans, or None; `failed` is
    True when it is None because the computation raised, not because there was no such output."""
    if spans.empty:
        return None, False
    result = gamma.compute_gamma_scores(
        span_index=spans,
        annotator_groups=[(a, 0), (b, 0)],
        example_list=example_list,
        alpha=1.0,
        beta=1.0,
        delta_empty=1.0,
        soft_gamma=True,
        save_plots_dir=None,
        progress=False,
    )
    scores = [s for s in result.get("gamma_scores", []) if s is not None and not math.isnan(s)]
    if not scores:
        return None, bool(result.get("failed_count"))
    return round(float(np.mean(scores)), 3), False


def _span_agreement(tables, categories, pairs):
    spans = _span_frame(tables, categories)
    rows = []
    for a, b, shared in pairs:
        example_list = pd.DataFrame(shared, columns=UNIT)
        pair_spans = _pair_spans(spans, a, b, shared)
        f1_same, by_category = _f1(pair_spans, a, b, example_list, "hard", categories)
        f1_any, _ = _f1(pair_spans, a, b, example_list, "soft", categories)
        rows.append({"a": a, "b": b, "shared": len(shared), "f1": f1_same, "f1_any": f1_any, "categories": by_category})

    average = {"f1": _summary(r["f1"] for r in rows), "f1_any": _summary(r["f1_any"] for r in rows)}
    by_category = [{"category": c, **_summary(r["categories"][c] for r in rows)} for c in range(len(categories))]
    return {"average": average, "categories": by_category, "pairs": rows}


def _slider_values(submissions):
    """`{(rater, unit): {label: value}}` of the non-skipped records."""
    records = analysis.not_skipped(submissions)
    values = {}
    for record in records.to_dict(orient="records"):
        key = str(record.get("annotator_key") or "")
        if key:
            unit = tuple(record[c] for c in UNIT)
            values.setdefault((key, unit), {}).update(annotation_record.slider_values(record))
    return values


def _correlation(xs, ys):
    """Pearson's r, or None with fewer than two values or a side that never changes."""
    if len(xs) < 2 or len(set(xs)) < 2 or len(set(ys)) < 2:
        return None
    return round(float(np.corrcoef(xs, ys)[0, 1]), 3)


def _slider_agreement(submissions, pairs, slider_order):
    values = _slider_values(submissions)
    labels_seen = {label for v in values.values() for label in v}
    if not labels_seen:
        return None
    labels = [label for label in dict.fromkeys(slider_order) if label in labels_seen]
    labels += sorted(labels_seen - set(labels))

    rows = []
    for a, b, shared in pairs:
        for label in labels:
            xs, ys = [], []
            for unit in shared:
                x = values.get((a, unit), {}).get(label)
                y = values.get((b, unit), {}).get(label)
                if x is not None and y is not None:
                    xs.append(x)
                    ys.append(y)
            if not xs:
                continue
            mad = round(float(np.mean(np.abs(np.array(xs) - np.array(ys)))), 3)
            rows.append({"a": a, "b": b, "label": label, "shared": len(xs), "mad": mad, "r": _correlation(xs, ys)})
    if not rows:
        return None

    average = []
    for label in labels:
        of_label = [r for r in rows if r["label"] == label]
        if not of_label:
            continue
        rs = [r["r"] for r in of_label if r["r"] is not None]
        average.append(
            {
                "label": label,
                "pairs": len(of_label),
                "mad": _mean(r["mad"] for r in of_label),
                "r": _mean(rs),
                "r_pairs": len(rs),
            }
        )
    return {"average": average, "pairs": rows}


def _matrix(pairs, spans, sliders, categories):
    """The By pair view: one rater-by-rater matrix per measure, measures in groups ("Spans", "Sliders").

    `cells[a][b]` is the value of the pair (both ways), `shade[a][b]` how good it is (for the colour), `mean[a]`
    the average of `a` with the others. Span measures shade 0..1 (green). A slider measure (`signed`) shows the
    correlation r (`cells`, shade -1..1: green above 0, red below, lighter with fewer than `FEW_SHARED` shared values),
    then the mean absolute difference (`second`) and the number of shared values (`counts`). Gamma has no values here
    (`lazy`): the page fills them in when `gamma_scores` answers."""
    raters = sorted({r for a, b, _ in pairs for r in (a, b)}, key=_rater_order)
    shared = {r: {} for r in raters}
    for a, b, units in pairs:
        shared[a][b] = shared[b][a] = len(units)

    def both_ways(values):
        cells = {r: {} for r in raters}
        for (a, b), value in values.items():
            cells[a][b] = cells[b][a] = value
        return cells

    measures = []

    def add(group, measure_id, label, values, second=None, counts=None, lazy=False):
        cells = both_ways(values)
        count_cells = both_ways(counts) if counts is not None else None

        def shade_of(a, b, v):
            if count_cells is None:
                return max(0.0, v)
            # r, signed; fewer shared values than FEW_SHARED make it lighter: r is unreliable there
            return v * (1.0 if (count_cells[a].get(b) or 0) >= FEW_SHARED else FEW_SHARED_WEIGHT)

        shade = {a: {b: shade_of(a, b, v) for b, v in row.items() if v is not None} for a, row in cells.items()}
        measure = {
            "group": group,
            "id": measure_id,
            "label": label,
            "cells": cells,
            "shade": shade,
            "mean": {a: _mean(row.values()) for a, row in cells.items()},
            "second": None,
            "signed": count_cells is not None,
            "counts": count_cells,
            "lazy": lazy,
        }
        if second is not None:
            second_cells = both_ways(second)
            measure["second"] = second_cells
            measure["second_mean"] = {a: _mean(row.values()) for a, row in second_cells.items()}
        measures.append(measure)

    if spans:
        add("Spans", "f1", "All categories: F1, same category", {(r["a"], r["b"]): r["f1"] for r in spans["pairs"]})
        add(
            "Spans",
            "f1_any",
            "All categories: F1, any category",
            {(r["a"], r["b"]): r["f1_any"] for r in spans["pairs"]},
        )
        add("Spans", "gamma", "All categories: gamma (γ)", {}, lazy=True)
        for c, category in enumerate(categories):
            name = category.get("name", c) if isinstance(category, dict) else c
            add(
                "Spans",
                f"category-{c}",
                f"F1 of {name}",
                {(r["a"], r["b"]): r["categories"][c] for r in spans["pairs"]},
            )
    if sliders:
        rows = sliders["pairs"]
        by_pair = {}
        for r in rows:
            by_pair.setdefault((r["a"], r["b"]), []).append(r)
        if len(sliders["average"]) > 1:
            add(
                "Sliders",
                "sliders-all",
                "All sliders (average)",
                {pair: _mean(r["r"] for r in of_pair) for pair, of_pair in by_pair.items()},
                second={pair: _mean(r["mad"] for r in of_pair) for pair, of_pair in by_pair.items()},
                # the outputs with a value of any slider
                counts={pair: max(r["shared"] for r in of_pair) for pair, of_pair in by_pair.items()},
            )
        for index, row in enumerate(sliders["average"]):
            of_label = [r for r in rows if r["label"] == row["label"]]
            add(
                "Sliders",
                f"slider-{index}",
                row["label"],
                {(r["a"], r["b"]): r["r"] for r in of_label},
                second={(r["a"], r["b"]): r["mad"] for r in of_label},
                counts={(r["a"], r["b"]): r["shared"] for r in of_label},
            )
    return {"raters": raters, "shared": shared, "measures": measures, "few_shared": FEW_SHARED}


def _selected_pairs(tables, selected_keys):
    """`(reason, tables, pairs)`: why there is nothing to compare (None if there is), the tables of the selected
    annotators and their pairs with shared outputs. The campaign is checked before the selection."""
    units = _rater_units(tables.submissions)
    if not units:
        return NO_ANNOTATIONS, tables, []
    if len(units) < 2:
        return ONE_ANNOTATOR, tables, []
    if not _pairs(units):
        return NO_SHARED, tables, []

    tables = analysis.select_annotators(tables, selected_keys)
    units = _rater_units(tables.submissions)
    if len(units) < 2:
        return SELECT_TWO, tables, []
    pairs = _pairs(units)
    if not pairs:
        return NO_SHARED_SELECTED, tables, []
    return None, tables, pairs


def agreement(tables, categories, selected_keys=None, slider_order=()):
    """The Agreement tab: `{"reason": str}` when there is nothing to compare, else
    `{"reason": None, "raters", "shared_outputs", "pairs", "gamma", "spans", "sliders"}`.

    `tables` are the M6 tables of the campaign, `categories` its span categories, `selected_keys` the annotator keys of
    the page's selection (None: everybody), `slider_order` the slider labels of the config. `gamma` says whether
    `gamma_scores` can be asked. `spans` is None when no pair has a span, `sliders` when no pair has a shared slider
    value."""
    reason, tables, pairs = _selected_pairs(tables, selected_keys)
    if reason:
        return {"reason": reason}
    spans = _span_agreement(tables, categories, pairs)
    if all(r["f1"] is None and r["f1_any"] is None for r in spans["pairs"]):
        spans = None
    sliders = _slider_agreement(tables.submissions, pairs, slider_order)
    has_gamma = spans is not None and gamma_available()
    matrix = _matrix(pairs, spans, sliders, categories)
    if not has_gamma:
        matrix["measures"] = [m for m in matrix["measures"] if m["id"] != "gamma"]
    return {
        "reason": None,
        "raters": len({r for a, b, _ in pairs for r in (a, b)}),
        "shared_outputs": len({unit for _, _, shared in pairs for unit in shared}),
        "pairs": len(pairs),
        "gamma": has_gamma,
        "spans": spans,
        "sliders": sliders,
        "matrix": matrix,
    }


def pair_groups(rows, group_of, groups, measures):
    """The pair rows (`{"a", "b", <measure>: value}`) averaged by the groups of their raters (e.g. the campaigns of a
    joint page): `[{"group": None, ...}, {"group": g, ...} for g in groups]`, the first row over the pairs across groups
    (raters of two different groups), the others over the pairs within one group. Each row has
    `{measure: {"value", "pairs"}}` like the averages of `agreement`; a group with no pair has value None, pairs 0.
    `group_of` is `{rater: group}`. The output of `agreement` itself is not changed."""
    across = [r for r in rows if group_of.get(r["a"]) != group_of.get(r["b"])]
    result = [{"group": None, **{m: _summary(r[m] for r in across) for m in measures}}]
    for group in groups:
        within = [r for r in rows if group_of.get(r["a"]) == group_of.get(r["b"]) == group]
        result.append({"group": group, **{m: _summary(r[m] for r in within) for m in measures}})
    return result


GAMMA_CACHE_SIZE = 32
_gamma_cache = collections.OrderedDict()
_gamma_cache_lock = threading.Lock()


def _gamma_key(spans, pairs):
    """What the gamma result depends on: the spans and the pairs with their shared outputs. A changed annotation file
    changes the spans, so the cached result is not used then."""
    columns = UNIT + ["campaign_id", "annotation_start", "annotation_end", "annotation_type"]
    digest = int(pd.util.hash_pandas_object(spans[columns].astype(str), index=False).sum()) if len(spans) else 0
    return (digest, len(spans), tuple((a, b, tuple(map(tuple, shared))) for a, b, shared in pairs))


def _gamma_plan(tables, categories, selected_keys):
    """`(key, spans, pairs)` of a gamma request, or None when there is nothing to compute."""
    if not gamma_available():
        return None
    reason, tables, pairs = _selected_pairs(tables, selected_keys)
    if reason:
        return None
    spans = _span_frame(tables, categories)
    return _gamma_key(spans, pairs), spans, pairs


def _gamma_compute(spans, pairs, progress=None):
    rows = []
    for i, (a, b, shared) in enumerate(pairs):
        value, failed = _gamma(_pair_spans(spans, a, b, shared), a, b, pd.DataFrame(shared, columns=UNIT))
        rows.append({"a": a, "b": b, "gamma": value, "failed": failed})
        if progress:
            progress(i + 1, len(pairs))
    return {"average": _summary(r["gamma"] for r in rows), "pairs": rows}


def _remember(key, result):
    with _gamma_cache_lock:
        _gamma_cache[key] = copy.deepcopy(result)
        _gamma_cache.move_to_end(key)
        while len(_gamma_cache) > GAMMA_CACHE_SIZE:
            _gamma_cache.popitem(last=False)


def _recalled(key):
    with _gamma_cache_lock:
        if key in _gamma_cache:
            _gamma_cache.move_to_end(key)
            return copy.deepcopy(_gamma_cache[key])
    return None


def gamma_scores(tables, categories, selected_keys=None):
    """Gamma of the span agreement: `{"average": {"value", "pairs"}, "pairs": [{"a", "b", "gamma"}]}`, or None when
    the packages are missing or there is nothing to compare. A pair's gamma is the mean over the shared outputs where
    both marked spans (as `iaa/gamma.py` computes it); None when there is no such output, or when the computation
    raised (`failed` is True then, the page says so instead of showing a number). It takes seconds, so the
    last `GAMMA_CACHE_SIZE` results are kept in the process; the caller may change the returned dict. Computes in the
    calling thread: the web routes use `gamma_job`."""
    plan = _gamma_plan(tables, categories, selected_keys)
    if plan is None:
        return None
    key, spans, pairs = plan
    result = _recalled(key)
    if result is None:
        result = _gamma_compute(spans, pairs)
        _remember(key, result)
    return result


# A job whose marker file was not touched for this long is taken as dead (its worker was stopped) and started again.
GAMMA_JOB_STALE_SECONDS = 600


def _job_files(cache_dir, key):
    digest = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()[:32]
    return Path(cache_dir) / f"{digest}.json", Path(cache_dir) / f"{digest}.running"


def _write_json(path, value):
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value), encoding="utf-8")
    os.replace(tmp, path)


def _claim(marker):
    """Create the marker of a job; False when another thread or process runs it (a stale marker is taken over)."""
    try:
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age = time.time() - marker.stat().st_mtime
        except FileNotFoundError:
            return _claim(marker)
        if age < GAMMA_JOB_STALE_SECONDS:
            return False
        logger.warning(f"Gamma job {marker.name} looks dead (no progress for {int(age)} s): starting it again.")
        _write_json(marker, {"done": 0, "total": None})
        return True
    os.close(fd)
    return True


def _run_job(key, spans, pairs, result_file, marker):
    try:
        result = _gamma_compute(
            spans, pairs, progress=lambda done, total: _write_json(marker, {"done": done, "total": total})
        )
        _remember(key, result)
        _write_json(result_file, result)
    except Exception:
        logger.exception("Gamma job failed.")
        _write_json(result_file, None)
    finally:
        marker.unlink(missing_ok=True)


def gamma_job(tables, categories, selected_keys, cache_dir):
    """Gamma for a web request that must not wait for it: the result of `gamma_scores` (None when there is nothing to
    compute) once it is ready, else `{"pending": True, "done", "total"}` (pairs computed so far) while a background
    thread computes it. The result is kept as a file in `cache_dir`, so all worker processes share one computation
    and it survives a restart; the file name comes from the spans and pairs, so changed annotations start a new
    job."""
    plan = _gamma_plan(tables, categories, selected_keys)
    if plan is None:
        return None
    key, spans, pairs = plan
    result = _recalled(key)
    if result is not None:
        return result
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    result_file, marker = _job_files(cache_dir, key)
    if result_file.exists():
        result = json.loads(result_file.read_text(encoding="utf-8"))
        if result is not None:
            _remember(key, result)
        return copy.deepcopy(result)
    if _claim(marker):
        threading.Thread(
            target=_run_job, args=(key, spans, pairs, result_file, marker), name="gamma-job", daemon=True
        ).start()
        return {"pending": True, "done": 0, "total": len(pairs)}
    try:
        progress = json.loads(marker.read_text(encoding="utf-8") or "{}")
    except (FileNotFoundError, ValueError):
        progress = {}
    return {"pending": True, "done": progress.get("done") or 0, "total": len(pairs)}
