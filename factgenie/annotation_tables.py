#!/usr/bin/env python3
"""
Annotation tables (M6): the records of one campaign as three plain tables, keyed by unit and annotator key.

- `submissions`: one row per unit with a record (M5 `Store.records()`), with its state (M2) and content.
- `spans`: one row per span with text.
- `assignments`: one row per `db.csv` row, free rows included.

`tables(campaign_dir, metadata, registry)` builds them and keeps them in a cache stamped by the files they come
from; `drop(campaign_dir)` forgets one campaign (called by the store hook after a save); `join(table_sets)` puts
several campaigns together for a search over all of them.

The module knows nothing about filters or viewers and never returns labels: annotators are named by their
registry key (M3); the real ID is kept in `annotator_id` for callers that may show it. No Flask.
"""

import logging
import math
import os
import threading
from dataclasses import dataclass

import pandas as pd

from factgenie import annotation_record, campaign_config
from factgenie.annotation_store import FILES_DIR, Store

logger = logging.getLogger("factgenie")

HUMAN, LLM = "human", "llm"
LLM_EVAL_MODE = "llm_eval"

SUBMISSION_COLUMNS = [
    "campaign_id",
    "kind",
    "dataset",
    "split",
    "setup_id",
    "example_idx",
    "annotator_group",
    "annotator_key",
    "annotator_id",
    "batch_idx",
    "state",
    "span_count",
    "annotations",
    "flags",
    "options",
    "sliders",
    "text_fields",
    "text_lists",
    "skip_reason",
    "time_last_saved",
]
SPAN_COLUMNS = [
    "campaign_id",
    "dataset",
    "split",
    "setup_id",
    "example_idx",
    "annotator_group",
    "annotator_key",
    "category_idx",
    "annotation_start",
    "annotation_text",
    "annotation_reason",
    "reason_presets",
    "span_id",
]
ASSIGNMENT_COLUMNS = [
    "campaign_id",
    "kind",
    "dataset",
    "split",
    "setup_id",
    "example_idx",
    "annotator_group",
    "annotator_key",
    "annotator_id",
    "batch_idx",
    "status",
    "start",
    "end",
]

# the files a campaign's tables come from, next to `files/`
STAMPED_FILES = ("db.csv", "annotators.json")


@dataclass(frozen=True)
class Tables:
    submissions: pd.DataFrame
    spans: pd.DataFrame
    assignments: pd.DataFrame


_cache = {}
_cache_lock = threading.Lock()


def _missing(value):
    return value is None or (isinstance(value, float) and math.isnan(value))


def _list(value):
    return value if isinstance(value, list) else []


def _int_or_none(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or number != int(number):
        return None
    return int(number)


def _stamp(campaign_dir):
    """(name, mtime_ns, size) of every file the tables are built from."""
    paths = [os.path.join(campaign_dir, name) for name in STAMPED_FILES]
    files_dir = os.path.join(campaign_dir, FILES_DIR)
    if os.path.isdir(files_dir):
        paths += [os.path.join(files_dir, name) for name in sorted(os.listdir(files_dir))]
    stamp = []
    for path in paths:
        try:
            st = os.stat(path)
        except FileNotFoundError:
            continue
        if os.path.isfile(path):
            stamp.append((os.path.relpath(path, campaign_dir), st.st_mtime_ns, st.st_size))
    return tuple(stamp)


def _kind(metadata):
    return LLM if (metadata or {}).get("mode") == LLM_EVAL_MODE else HUMAN


class _Keys:
    """Annotator ID -> registry key, warning once per campaign about an ID without an entry."""

    def __init__(self, campaign_id, registry):
        self.campaign_id = campaign_id
        self.registry = registry
        self.warned = False

    def __call__(self, annotator_id):
        if self.registry is None or _missing(annotator_id) or not str(annotator_id).strip():
            return ""
        entry = self.registry.get(annotator_id)
        if entry is None:
            if not self.warned:
                logger.warning(f"Campaign {self.campaign_id}: an annotator ID has no entry in the registry")
                self.warned = True
            return ""
        return entry["key"]


def _read_db(campaign_dir):
    path = os.path.join(campaign_dir, "db.csv")
    if not os.path.exists(path):
        return pd.DataFrame()
    return pd.read_csv(path, dtype={"annotator_id": str})


def _unit_key(group, dataset, split, setup_id, example_idx):
    return (int(group), str(dataset), str(split), str(setup_id), int(example_idx))


def _build(campaign_dir, metadata, registry):
    campaign_id = str((metadata or {}).get("id") or os.path.basename(os.path.normpath(campaign_dir)))
    kind = _kind(metadata)
    keys = _Keys(campaign_id, registry if kind == HUMAN else None)
    db = _read_db(campaign_dir)

    assignments = []
    batch_of = {}
    for row in db.to_dict(orient="records"):
        group = _int_or_none(row.get("annotator_group"))
        example_idx = _int_or_none(row.get("example_idx"))
        if group is None or example_idx is None:
            continue
        annotator_id = "" if _missing(row.get("annotator_id")) else str(row.get("annotator_id"))
        batch_idx = _int_or_none(row.get("batch_idx")) if kind == HUMAN else None
        unit = _unit_key(group, row.get("dataset"), row.get("split"), row.get("setup_id"), example_idx)
        batch_of[unit] = batch_idx
        assignments.append(
            {
                "campaign_id": campaign_id,
                "kind": kind,
                "dataset": str(row.get("dataset")),
                "split": str(row.get("split")),
                "setup_id": str(row.get("setup_id")),
                "example_idx": example_idx,
                "annotator_group": group,
                "annotator_key": keys(annotator_id) if kind == HUMAN else campaign_config.judge_key(group),
                "annotator_id": annotator_id,
                "batch_idx": batch_idx,
                "status": None if _missing(row.get("status")) else str(row.get("status")),
                "start": None if _missing(row.get("start")) else row.get("start"),
                "end": None if _missing(row.get("end")) else row.get("end"),
            }
        )

    submissions = []
    spans = []
    for unit, record in Store(campaign_dir, lock=None).records():
        record_metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
        annotator_id = record_metadata.get("annotator_id")
        annotator_id = "" if _missing(annotator_id) else str(annotator_id)
        annotator_key = keys(annotator_id) if kind == HUMAN else campaign_config.judge_key(unit.annotator_group)
        texts = annotation_record.spans_with_text(record.get("annotations"))
        base = {
            "campaign_id": campaign_id,
            "dataset": unit.dataset,
            "split": unit.split,
            "setup_id": unit.setup_id,
            "example_idx": unit.example_idx,
            "annotator_group": unit.annotator_group,
            "annotator_key": annotator_key,
        }
        submissions.append(
            {
                **base,
                "kind": kind,
                "annotator_id": annotator_id,
                "batch_idx": batch_of.get(tuple(unit)),
                "state": annotation_record.state(record),
                "span_count": len(texts),
                "annotations": _list(record.get("annotations")),
                "flags": _list(record.get("flags")),
                "options": _list(record.get("options")),
                "sliders": _list(record.get("sliders")),
                "text_fields": _list(record.get("text_fields")),
                "text_lists": _list(record.get("text_lists")),
                "skip_reason": record.get("skip_reason") or "",
                "time_last_saved": record.get("time_last_saved"),
            }
        )
        for span in texts:
            spans.append(
                {
                    **base,
                    "category_idx": _int_or_none(span.get("type")),
                    "annotation_start": _int_or_none(span.get("start")),
                    "annotation_text": str(span.get("text")),
                    "annotation_reason": str(span.get("reason") or ""),
                    "reason_presets": _list(span.get("reason_presets")),
                    "span_id": span.get("id"),
                }
            )

    return Tables(
        submissions=pd.DataFrame.from_records(submissions, columns=SUBMISSION_COLUMNS),
        spans=pd.DataFrame.from_records(spans, columns=SPAN_COLUMNS),
        assignments=pd.DataFrame.from_records(assignments, columns=ASSIGNMENT_COLUMNS),
    )


def tables(campaign_dir, metadata, registry=None):
    """The three tables of one campaign, from the cache when no source file changed.

    `metadata` is the campaign's `metadata.json` (its `id` and `mode` are used); `registry` is its M3 registry
    (None for LLM campaigns: a row's key is its judge, `campaign_config.judge_key(annotator_group)`, and `annotator_id` the model).
    """
    key = os.path.realpath(str(campaign_dir))
    stamp = _stamp(key)
    with _cache_lock:
        cached = _cache.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    built = _build(key, metadata, registry)
    with _cache_lock:
        _cache[key] = (stamp, built)
    return built


def drop(campaign_dir):
    """Forget the cached tables of one campaign."""
    with _cache_lock:
        _cache.pop(os.path.realpath(str(campaign_dir)), None)


def join(table_sets):
    """One `Tables` of several campaigns (row order: campaign by campaign)."""
    table_sets = list(table_sets)

    def concat(name, columns):
        frames = [getattr(t, name) for t in table_sets if not getattr(t, name).empty]
        if not frames:
            return pd.DataFrame(columns=columns)
        return pd.concat(frames, ignore_index=True)

    return Tables(
        submissions=concat("submissions", SUBMISSION_COLUMNS),
        spans=concat("spans", SPAN_COLUMNS),
        assignments=concat("assignments", ASSIGNMENT_COLUMNS),
    )
