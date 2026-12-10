#!/usr/bin/env python3

"""Several campaigns on one Analyze page (the Joint Analysis View). No Flask.

Campaigns are compared on their shared outputs only: a unit `(dataset, split, setup_id, example_idx)` is shared when
every campaign has at least one non-skipped record of its selected annotators on it. Fields are matched by name: span
categories by `name`, sliders by `label` with equal `min` and `max`, text lists by `label`. What only some campaigns
have, or what differs, is listed as not compared and left out of every number.

A rater of the joint page is `<campaign_id>/<key>`, so the same key in two campaigns stays two raters.
`joint_tables` filters, remaps and prefixes the tables; `joint_statistics` computes what the Spans, Sliders and
Agreement tabs show.
"""

import collections
import threading
from dataclasses import dataclass

import pandas as pd

from factgenie import agreement, analysis, annotation_tables

UNIT = ["dataset", "split", "setup_id", "example_idx"]
SPAN_GROUPS = {"span": [], "setup": ["setup_id"], "dataset": ["dataset", "split"]}


def rater_id(campaign_id, key):
    return f"{campaign_id}/{key}"


def campaign_letter(index):
    """The short label of the campaign at `index` on the page: A, B, ..., Z, AA, AB, ..."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


@dataclass(frozen=True)
class Joint:
    campaign_ids: list  # in page order
    outputs: dict  # campaign_id -> units it has (selected annotators, not skipped), before the intersection
    shared_units: list  # sorted
    categories: list  # the shared span categories (the first campaign's dicts)
    sliders: list  # the matched slider labels, in the first campaign's order
    text_lists: list  # the matched text list definitions (the first campaign's)
    not_compared: list  # [{"kind", "name", "why"}]
    tables: dict  # campaign_id -> Tables of the selected annotators on the shared units, remapped, keys unprefixed
    joined: annotation_tables.Tables  # all of `tables`, keys prefixed with the campaign id


def _units(submissions):
    records = analysis.not_skipped(submissions)
    return set(map(tuple, records[UNIT].itertuples(index=False)))


def _on_units(frame, units):
    if frame.empty or not units:
        return frame.iloc[0:0]
    index = pd.MultiIndex.from_tuples(sorted(units), names=UNIT)
    return frame[pd.MultiIndex.from_frame(frame[UNIT]).isin(index)]


def _only_in(names_by_campaign, name, campaign_ids):
    holders = [campaign_letter(i) for i, c in enumerate(campaign_ids) if name in names_by_campaign[c]]
    return "only in " + ", ".join(holders)


def _match_categories(configs, campaign_ids):
    lists = {
        c: [cat for cat in configs[c].get("annotation_span_categories") or [] if isinstance(cat, dict)]
        for c in campaign_ids
    }
    names = {c: [cat.get("name") for cat in lists[c]] for c in campaign_ids}
    every = [n for n in dict.fromkeys(n for c in campaign_ids for n in names[c])]
    shared = [n for n in every if all(n in names[c] for c in campaign_ids)]
    categories = [lists[campaign_ids[0]][names[campaign_ids[0]].index(n)] for n in shared]
    # campaign -> {own index: shared index}
    remap = {c: {names[c].index(n): i for i, n in enumerate(shared)} for c in campaign_ids}
    missing = [
        {"kind": "category", "name": n, "why": _only_in(names, n, campaign_ids)} for n in every if n not in shared
    ]
    return categories, remap, missing


def _match_sliders(configs, campaign_ids):
    defs = {
        c: {s["label"]: s for s in configs[c].get("sliders") or [] if isinstance(s, dict) and "label" in s}
        for c in campaign_ids
    }
    every = list(dict.fromkeys(label for c in campaign_ids for label in defs[c]))
    matched, missing = [], []
    for label in every:
        if not all(label in defs[c] for c in campaign_ids):
            missing.append({"kind": "slider", "name": label, "why": _only_in(defs, label, campaign_ids)})
        elif len({(defs[c][label].get("min"), defs[c][label].get("max")) for c in campaign_ids}) > 1:
            missing.append({"kind": "slider", "name": label, "why": "different range"})
        else:
            matched.append(label)
    return matched, missing


def _match_text_lists(configs, campaign_ids):
    defs = {
        c: {d["label"]: d for d in configs[c].get("text_lists") or [] if isinstance(d, dict) and d.get("label")}
        for c in campaign_ids
    }
    every = list(dict.fromkeys(label for c in campaign_ids for label in defs[c]))
    matched = [defs[campaign_ids[0]][label] for label in every if all(label in defs[c] for c in campaign_ids)]
    names = {d["label"] for d in matched}
    missing = [
        {"kind": "text list", "name": label, "why": _only_in(defs, label, campaign_ids)}
        for label in every
        if label not in names
    ]
    return matched, missing


def _index(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number == number and number == int(number) else None


def _remap_record(record, remap, sliders, text_lists):
    """A copy of a submission row: spans of matched categories with the shared index, matched sliders and lists."""
    record = dict(record)
    annotations = []
    for a in record.get("annotations") or []:
        category = _index(a.get("type")) if isinstance(a, dict) else None
        if category in remap:
            annotations.append({**a, "type": remap[category]})
    record["annotations"] = annotations
    record["sliders"] = [s for s in record.get("sliders") or [] if isinstance(s, dict) and s.get("label") in sliders]
    record["text_lists"] = [
        t for t in record.get("text_lists") or [] if isinstance(t, dict) and t.get("label") in text_lists
    ]
    return record


def _remap(tables, remap, sliders, text_lists):
    submissions = tables.submissions
    if not submissions.empty:
        rows = [_remap_record(r, remap, set(sliders), text_lists) for r in submissions.to_dict(orient="records")]
        submissions = pd.DataFrame.from_records(rows, columns=submissions.columns, index=submissions.index)
        submissions["span_count"] = submissions["annotations"].apply(lambda anns: sum(1 for a in anns if a.get("text")))
    spans = tables.spans
    if not spans.empty:
        spans = spans[spans["category_idx"].isin(list(remap))].copy()
        spans["category_idx"] = spans["category_idx"].map(remap)
    return annotation_tables.Tables(submissions=submissions, spans=spans, assignments=tables.assignments)


def _prefixed(tables, campaign_id):
    def prefix(frame):
        frame = frame.copy()
        keys = frame["annotator_key"].fillna("").astype(str)
        frame["annotator_key"] = keys.where(keys == "", campaign_id + "/" + keys)
        return frame

    return annotation_tables.Tables(
        submissions=prefix(tables.submissions), spans=prefix(tables.spans), assignments=prefix(tables.assignments)
    )


def joint_tables(tables_by_campaign, configs, selected):
    """The campaigns made comparable.

    `tables_by_campaign` is `{campaign_id: M6 Tables}` in page order, `configs` `{campaign_id: config}` and `selected`
    `{campaign_id: [annotator keys]}` (None or missing: everybody)."""
    campaign_ids = list(tables_by_campaign)
    categories, remap, missing = _match_categories(configs, campaign_ids)
    sliders, missing_sliders = _match_sliders(configs, campaign_ids)
    text_lists, missing_lists = _match_text_lists(configs, campaign_ids)
    list_labels = {d["label"] for d in text_lists}

    chosen = {c: analysis.select_annotators(t, (selected or {}).get(c)) for c, t in tables_by_campaign.items()}
    outputs = {c: _units(t.submissions) for c, t in chosen.items()}
    shared = set.intersection(*outputs.values()) if outputs else set()

    tables = {}
    for c, t in chosen.items():
        on_shared = annotation_tables.Tables(
            submissions=_on_units(t.submissions, shared),
            spans=_on_units(t.spans, shared),
            assignments=_on_units(t.assignments, shared),
        )
        tables[c] = _remap(on_shared, remap[c], sliders, list_labels)
    joined = annotation_tables.join(_prefixed(t, c) for c, t in tables.items())
    return Joint(
        campaign_ids=campaign_ids,
        outputs={c: len(u) for c, u in outputs.items()},
        shared_units=sorted(shared),
        categories=categories,
        sliders=sliders,
        text_lists=text_lists,
        not_compared=missing + missing_sliders + missing_lists,
        tables=tables,
        joined=joined,
    )


def _by_key(frame, group):
    """`{key tuple: rows}` of `frame` grouped by the columns `group` (`{(): frame}` without columns)."""
    if not group:
        return {(): frame}
    if frame.empty:
        return {}
    return {(k if isinstance(k, tuple) else (k,)): rows for k, rows in frame.groupby(group)}


def _span_rows(joint):
    """`{"span" | "setup" | "dataset": rows}`; a row has its group columns, `category`, `outputs` (shared outputs of the
    group) and `campaigns = {campaign_id: {annotation_count, ann_count, avg_count, prevalence}}`. Each non-skipped
    record counts once, as on a campaign's page; the average is over all records of the group (pooled)."""
    shared = pd.DataFrame(joint.shared_units, columns=UNIT)
    records = {
        c: analysis.not_skipped(analysis.example_index_of(t.submissions, joint.categories))
        for c, t in joint.tables.items()
    }
    result = {}
    for name, group in SPAN_GROUPS.items():
        outputs = {key: len(rows) for key, rows in _by_key(shared, group).items()}
        parts = {c: _by_key(r, group) for c, r in records.items()}
        rows = []
        for key, n in outputs.items():
            for i in range(len(joint.categories)):
                row = {**dict(zip(group, key)), "category": i, "outputs": n, "campaigns": {}}
                for c in records:
                    part = parts[c].get(key)
                    count = 0 if part is None else len(part)
                    marks = part[f"cat_{i}"] if count else pd.Series(dtype=int)
                    row["campaigns"][c] = {
                        "annotation_count": count,
                        "ann_count": int(marks.sum()),
                        "avg_count": round(float(marks.sum()) / count, 3) if count else None,
                        "prevalence": round(float((marks > 0).sum()) / count, 3) if count else None,
                    }
                rows.append(row)
        result[name] = rows
    return result


def _extra_field_rows(statistics_by_campaign):
    """`[{label, value, counts: {campaign_id: count}}]` of the Extra fields table, labels in order of appearance."""
    rows = {}
    for c, statistics in statistics_by_campaign.items():
        for label, counts in (statistics.get("extra_fields") or {}).items():
            for value, count in counts.items():
                rows.setdefault((str(label), str(value)), {})[c] = int(count)
    return [{"label": label, "value": value, "counts": counts} for (label, value), counts in rows.items()]


def _slider_rows(statistics_by_campaign, labels):
    """`{"labels", "overall", "by_setup", "by_example"}` with `campaigns = {campaign_id: {"avg", "count"}}` per row, or
    None without a value."""
    sliders = {c: s.get("sliders") for c, s in statistics_by_campaign.items() if s.get("sliders")}
    if not sliders:
        return None
    seen = {r["label"] for s in sliders.values() for r in s["overall"]}
    labels = [label for label in labels if label in seen]

    def cell(row):
        return {"avg": row["avg"], "count": row["count"]}

    overall = [
        {
            "label": label,
            "campaigns": {c: cell(r) for c, s in sliders.items() for r in s["overall"] if r["label"] == label},
        }
        for label in labels
    ]
    setups = sorted({r["setup_id"] for s in sliders.values() for r in s["by_setup"]})
    by_setup = []
    for setup in setups:
        for label in labels:
            campaigns = {
                c: cell(r)
                for c, s in sliders.items()
                for r in s["by_setup"]
                if r["setup_id"] == setup and r["label"] == label
            }
            if campaigns:
                by_setup.append({"setup_id": setup, "label": label, "campaigns": campaigns})
    by_example = {}
    for c, s in sliders.items():
        for r in s["by_example"]:
            key = (r["dataset"], r["split"], r["setup_id"], r["example_idx"])
            row = by_example.setdefault(key, dict(zip(UNIT, key), sliders={}))
            for label, v in r["sliders"].items():
                row["sliders"].setdefault(label, {})[c] = {"avg": v["avg"], "count": v["count"]}
    return {
        "labels": labels,
        "overall": overall,
        "by_setup": by_setup,
        "by_example": [by_example[k] for k in sorted(by_example)],
    }


def _group_matrix(matrix, campaign_ids):
    """Order the raters of the By pair matrix by campaign (page order) and add `groups = [{campaign_id, raters}]`."""
    order = {c: i for i, c in enumerate(campaign_ids)}

    def campaign_of(rater):
        return rater.split("/", 1)[0]

    raters = sorted(
        matrix["raters"],
        key=lambda r: (order.get(campaign_of(r), len(order)), agreement._rater_order(r.split("/", 1)[-1])),
    )
    matrix["raters"] = raters
    matrix["groups"] = [
        {"campaign_id": c, "raters": [r for r in raters if campaign_of(r) == c]}
        for c in campaign_ids
        if any(campaign_of(r) == c for r in raters)
    ]
    return matrix


def rater_campaigns(joint):
    """`{rater id: campaign_id}` of the raters of the joined tables."""
    keys = joint.joined.submissions["annotator_key"].astype(str)
    return {k: k.split("/", 1)[0] for k in keys if k}


def joint_agreement(joint):
    """The Agreement tab: `agreement.agreement` on the joined tables, plus `groups` (the averages across campaigns and
    within each campaign, `agreement.pair_groups`) and the matrix grouped by campaign. The tables hold only the
    selected annotators already."""
    result = agreement.agreement(joint.joined, joint.categories, None, joint.sliders)
    if result.get("reason"):
        return result
    group_of = rater_campaigns(joint)
    spans = (result.get("spans") or {}).get("pairs") or []
    result["groups"] = {
        "spans": agreement.pair_groups(spans, group_of, joint.campaign_ids, ["f1", "f1_any"]),
        "sliders": [
            {
                "label": row["label"],
                "groups": agreement.pair_groups(
                    [r for r in result["sliders"]["pairs"] if r["label"] == row["label"]],
                    group_of,
                    joint.campaign_ids,
                    ["mad", "r"],
                ),
            }
            for row in (result.get("sliders") or {}).get("average", [])
        ],
    }
    result["matrix"] = _group_matrix(result["matrix"], joint.campaign_ids)
    return result


STATISTICS_CACHE_SIZE = 8
_statistics_cache = collections.OrderedDict()
_statistics_cache_lock = threading.Lock()


def cached_joint_statistics(joint, source_tables, selected):
    """`joint_statistics`, kept for the last `STATISTICS_CACHE_SIZE` requests of the process. `source_tables` are the
    campaigns' tables as `annotation_tables.tables` gives them: it returns the same objects until a source file
    changes, so the entry is used only while every one of them is still the same object. `selected` is the annotator
    selection. The caller must not change the result."""
    key = (tuple(source_tables), tuple((c, tuple(k)) for c, k in sorted(selected.items())))
    with _statistics_cache_lock:
        entry = _statistics_cache.get(key)
        if entry is not None and all(entry[0][c] is t for c, t in source_tables.items()):
            _statistics_cache.move_to_end(key)
            return entry[1]
    result = joint_statistics(joint)
    with _statistics_cache_lock:
        _statistics_cache[key] = (dict(source_tables), result)
        _statistics_cache.move_to_end(key)
        while len(_statistics_cache) > STATISTICS_CACHE_SIZE:
            _statistics_cache.popitem(last=False)
    return result


def joint_statistics(joint):
    """What the three tabs read: `{"shared_outputs", "spans", "extra_fields", "sliders", "agreement"}`. With no shared
    output only `shared_outputs` (0). The annotator selection is already in `joint`."""
    if not joint.shared_units:
        return {"shared_outputs": 0}
    per_campaign = {
        c: analysis.compute_statistics(t, joint.categories, None, joint.sliders, joint.text_lists)
        for c, t in joint.tables.items()
    }
    spans = _span_rows(joint)
    has_spans = any(v["ann_count"] for r in spans["span"] for v in r["campaigns"].values())
    return {
        "shared_outputs": len(joint.shared_units),
        "spans": spans if has_spans else None,
        "extra_fields": _extra_field_rows(per_campaign),
        "sliders": _slider_rows(per_campaign, joint.sliders),
        "agreement": joint_agreement(joint),
    }


def joint_gamma(joint, cache_dir=None):
    """Gamma of the Agreement tab (`agreement.gamma_scores` on the joined tables) with `groups` like the other measures,
    or None. With `cache_dir` it does not wait: `agreement.gamma_job`, so `{"pending": True, ...}` until it is ready."""
    if cache_dir is None:
        result = agreement.gamma_scores(joint.joined, joint.categories)
    else:
        result = agreement.gamma_job(joint.joined, joint.categories, None, cache_dir)
    if result is None or result.get("pending"):
        return result
    result["groups"] = agreement.pair_groups(result["pairs"], rater_campaigns(joint), joint.campaign_ids, ["gamma"])
    return result
