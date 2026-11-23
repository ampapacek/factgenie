"""Helpers of the Analyze tests: a temporary campaign directory with given records."""

import json
import os
from types import SimpleNamespace

import pandas as pd

from factgenie import annotation_tables
from factgenie.annotators import Registry

CATEGORIES = [{"name": "Wrong"}, {"name": "Other"}]
APP = SimpleNamespace(config={})
DB_COLUMNS = [
    "dataset",
    "split",
    "setup_id",
    "example_idx",
    "batch_idx",
    "annotator_group",
    "annotator_id",
    "status",
    "start",
    "end",
]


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
    pd.DataFrame(db, columns=DB_COLUMNS).to_csv(path / "db.csv", index=False)
    if mode == "crowdsourcing":
        registry = Registry(str(path))
        for a in annotator_ids:
            registry.register(a)
    metadata = {"id": path.name, "mode": mode, "config": {"annotation_span_categories": categories}}
    annotation_tables.drop(str(path))
    metadata["created"] = "2026-01-01"
    return SimpleNamespace(
        campaign_id=path.name,
        dir=str(path),
        metadata=metadata,
        db=pd.read_csv(path / "db.csv", dtype={"annotator_id": str}),
        get_stats=lambda: {"finished": 1, "assigned": 0, "free": 0, "total": 1},
    )


def sliders(**values):
    return [{"label": label, "value": value} for label, value in values.items()]
