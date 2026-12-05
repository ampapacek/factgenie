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

import itertools
import logging
import math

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
    try:
        import pyannote.core  # noqa: F401
        import pygamma_agreement  # noqa: F401
    except ImportError:
        return False
    return True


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
    """The mean gamma over the shared outputs where both raters marked spans, or None."""
    if spans.empty:
        return None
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
    return round(float(np.mean(scores)), 3) if scores else None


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

    `cells[a][b]` is the value of the pair (both ways), `shade[a][b]` 0..1 how good it is (for the colour), `mean[a]`
    the average of `a` with the others. A slider measure shows two numbers: the mean absolute difference (`cells`,
    which also gives the colour) and the correlation (`second`). Gamma has no values here (`lazy`): the page fills
    them in when `gamma_scores` answers."""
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

    def add(group, measure_id, label, values, second=None, lower_is_better=False, lazy=False):
        cells = both_ways(values)
        defined = [v for v in values.values() if v is not None]
        top = max(defined, default=0) or 1
        shade = {
            a: {b: (1 - v / top if lower_is_better else max(0.0, v)) for b, v in row.items() if v is not None}
            for a, row in cells.items()
        }
        measure = {
            "group": group,
            "id": measure_id,
            "label": label,
            "cells": cells,
            "shade": shade,
            "mean": {a: _mean(row.values()) for a, row in cells.items()},
            "second": None,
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
                {pair: _mean(r["mad"] for r in of_pair) for pair, of_pair in by_pair.items()},
                second={pair: _mean(r["r"] for r in of_pair) for pair, of_pair in by_pair.items()},
                lower_is_better=True,
            )
        for index, row in enumerate(sliders["average"]):
            of_label = [r for r in rows if r["label"] == row["label"]]
            add(
                "Sliders",
                f"slider-{index}",
                row["label"],
                {(r["a"], r["b"]): r["mad"] for r in of_label},
                second={(r["a"], r["b"]): r["r"] for r in of_label},
                lower_is_better=True,
            )
    return {"raters": raters, "shared": shared, "measures": measures}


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


def gamma_scores(tables, categories, selected_keys=None):
    """Gamma of the span agreement: `{"average": {"value", "pairs"}, "pairs": [{"a", "b", "gamma"}]}`, or None when
    the packages are missing or there is nothing to compare. A pair's gamma is the mean over the shared outputs where
    both marked spans (as `iaa/gamma.py` computes it); None when there is no such output."""
    if not gamma_available():
        return None
    reason, tables, pairs = _selected_pairs(tables, selected_keys)
    if reason:
        return None
    spans = _span_frame(tables, categories)
    rows = []
    for a, b, shared in pairs:
        value = _gamma(_pair_spans(spans, a, b, shared), a, b, pd.DataFrame(shared, columns=UNIT))
        rows.append({"a": a, "b": b, "gamma": value})
    return {"average": _summary(r["gamma"] for r in rows), "pairs": rows}
