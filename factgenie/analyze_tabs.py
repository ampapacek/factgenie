#!/usr/bin/env python3
"""
The extra Analyze tabs a campaign config asks for (`analyze_tabs`). No Flask.

- `custom_tabs(tables, config)`: every tab of a known type, computed on the (annotator-filtered) M6 tables, with the
  problems of the config attached as warnings.
- `TYPES`: the computation of each tab type; each takes `(tables, config, tab)` and returns a JSON-able dict.

Items are spans (codes: their `reason_presets`) and text list items (codes: the codes of their chosen answers, see
`campaign_config.list_answer_code`). An item enters a tab when it could carry a code the tab's rules name: a span when
it carries one, a list item when its list offers one as an answer code, even if the item answered nothing. Skipped
records are left out. Counts are per setup; setups are never summed.
"""

import re

from factgenie import annotation_record, campaign_config

UNCLASSIFIED = "Unclassified"


def _dicts(value):
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _strings(value):
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _chosen(tab, key, names):
    """The names the tab selects: all when the key is absent, the given ones otherwise (`[]`: none)."""
    if tab.get(key) is None:
        return set(names)
    return set(_strings(tab.get(key)))


def _matches(bucket, codes):
    all_of, any_of = _strings(bucket.get("all_of")), _strings(bucket.get("any_of"))
    if not all_of and not any_of:
        return False
    return all(c in codes for c in all_of) and (not any_of or any(c in codes for c in any_of))


def _span_items(spans, config, tab, tab_codes):
    """`{unit: [(codes, item)]}` of the spans that enter the tab."""
    categories = _dicts(config.get("annotation_span_categories"))
    chosen = _chosen(tab, "categories", [c.get("name") for c in categories])
    out = {}
    for span in spans.to_dict(orient="records"):
        idx = span["category_idx"]
        if idx is None or idx != idx or not 0 <= int(idx) < len(categories):
            continue
        category = categories[int(idx)]
        codes = set(_strings(span["reason_presets"]))
        if category.get("name") not in chosen or not codes & tab_codes:
            continue
        label_of = {campaign_config.preset_code(p): p.get("label") for p in _dicts(category.get("reason_presets"))}
        presets = ", ".join(label_of.get(c) or c for c in _strings(span["reason_presets"]))
        detail = " · ".join(part for part in (presets, span["annotation_reason"]) if part)
        item = {"kind": "span", "source": category.get("name"), "text": span["annotation_text"], "detail": detail}
        out.setdefault(_unit(span), []).append((codes, item))
    return out


def _list_items(record, config, tab, tab_codes):
    """`[(codes, item)]` of the list items of one record that enter the tab."""
    definitions = {t.get("label"): t for t in _dicts(config.get("text_lists"))}
    chosen = _chosen(tab, "lists", definitions)
    out = []
    for label, item in annotation_record.list_items(record):
        definition = definitions.get(label)
        if definition is None or label not in chosen:
            continue
        groups = _dicts(definition.get("choice_groups"))
        offered = {
            campaign_config.list_answer_code(g, o) for g in groups for o in g.get("options") or [] if o is not None
        }
        if not offered & tab_codes:
            continue
        values = {c.get("label"): _strings(c.get("values")) for c in _dicts(item.get("choices"))}
        codes, answers = set(), []
        for group in groups:
            chosen_values = values.get(group.get("label"), [])
            options = {(o.get("label") if isinstance(o, dict) else o): o for o in group.get("options") or []}
            codes.update(campaign_config.list_answer_code(group, options[v]) for v in chosen_values if v in options)
            answers.append(f"{group.get('label')}: {', '.join(chosen_values) or '—'}")
        detail = " · ".join(answers)
        out.append((codes, {"kind": "item", "source": label, "text": str(item.get("text")), "detail": detail}))
    return out


def _unit(row):
    return (row["dataset"], row["split"], row["setup_id"], int(row["example_idx"]), int(row["annotator_group"]))


def buckets_tab(tables, config, tab):
    """
    Items sorted into the tab's buckets: each entered item goes to the first bucket whose rules match its codes (all
    of `all_of`, at least one of `any_of`), else to the rest bucket (listed last, only when it holds items).
    `{title, type, warnings, setups, empty, buckets: [{label, short, description, unclassified, counts: {setup: {items,
    outputs}}, entries: [{dataset, split, setup_id, example_idx, annotator_key, items: [{kind, source, text,
    detail}]}]}]}`.
    """
    buckets = _dicts(tab.get("buckets"))
    tab_codes = {c for b in buckets for key in ("all_of", "any_of") for c in _strings(b.get(key))}
    rest = {"label": tab.get("unclassified") or UNCLASSIFIED, "short": "", "description": "", "unclassified": True}
    out_buckets = [
        {"label": b.get("label"), "short": b.get("short") or "", "description": b.get("description") or ""}
        for b in buckets
    ] + [rest]

    submissions = tables.submissions[tables.submissions["state"] != annotation_record.SKIPPED]
    spans = _span_items(tables.spans, config, tab, tab_codes)
    setups = list(dict.fromkeys(submissions["setup_id"]))
    entries = [{} for _ in out_buckets]  # per bucket: unit -> entry
    for record in submissions.to_dict(orient="records"):
        unit = _unit(record)
        for codes, item in spans.get(unit, []) + _list_items(record, config, tab, tab_codes):
            i = next((i for i, b in enumerate(buckets) if _matches(b, codes)), len(buckets))
            entry = entries[i].setdefault(
                unit,
                {
                    "dataset": record["dataset"],
                    "split": record["split"],
                    "setup_id": record["setup_id"],
                    "example_idx": int(record["example_idx"]),
                    "annotator_key": record["annotator_key"],
                    "items": [],
                },
            )
            entry["items"].append(item)

    for bucket, by_unit in zip(out_buckets, entries):
        bucket.setdefault("unclassified", False)
        bucket["entries"] = list(by_unit.values())
        bucket["counts"] = {}
        for setup in setups:
            mine = [e for e in bucket["entries"] if e["setup_id"] == setup]
            outputs = {(e["dataset"], e["split"], e["example_idx"]) for e in mine}
            bucket["counts"][setup] = {"items": sum(len(e["items"]) for e in mine), "outputs": len(outputs)}
    if not out_buckets[-1]["entries"]:
        out_buckets.pop()
    empty = not any(b["entries"] for b in out_buckets)
    return {
        "title": tab.get("title"),
        "type": "buckets",
        "warnings": [],
        "setups": setups,
        "empty": empty,
        "buckets": out_buckets,
    }


TYPES = {"buckets": buckets_tab}

_TAB_PATH = re.compile(r"^analyze_tabs\[(\d+)\]")


def custom_tabs(tables, config):
    """
    The extra tabs of a campaign, `[{id: "custom-<n>", ...}]` in config order, one per tab of a known type. The
    problems of the stored config (`campaign_config.analyze_tab_problems`) go to the tab they name as `warnings`; a
    problem of no shown tab goes to the first one.
    """
    config = config if isinstance(config, dict) else {}
    tabs = config.get("analyze_tabs")
    problems = campaign_config.analyze_tab_problems(config)
    out, index_of = [], {}
    for i, tab in enumerate(tabs if isinstance(tabs, list) else []):
        if not isinstance(tab, dict) or tab.get("type") not in TYPES:
            continue
        index_of[i] = len(out)
        out.append({"id": f"custom-{len(out) + 1}", **TYPES[tab["type"]](tables, config, tab)})
    for problem in problems if out else []:
        match = _TAB_PATH.match(problem)
        target = index_of.get(int(match.group(1)), 0) if match else 0
        out[target]["warnings"].append(problem)
    return out
