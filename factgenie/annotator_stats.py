#!/usr/bin/env python3
"""
Statistics by annotator for human campaigns: the By annotator and Coverage tabs of Analyze.

Plain functions on the M6 tables; no Flask. Annotators are named by their registry key and never by a label or a real
ID: the page puts the names on.

- `by_annotator(submissions, slider_order)`: one row per annotator.
- `coverage(submissions, assignments, redo_statuses)`: outputs by annotators, with the state (and redo status) of
  every cell.
"""

import math

from factgenie import annotation_record, annotators
from factgenie.annotation_store import Unit

DONE, EMPTY, SKIPPED, ASSIGNED = annotation_record.DONE, annotation_record.EMPTY, annotation_record.SKIPPED, "assigned"
FREE = "free"
FINISHED_STATES = (DONE, EMPTY)  # a record with nothing marked is still finished work
REDO_BADGES = ("pending", "completed")  # the redo statuses a cell shows; a cancelled redo shows nothing


def _key_order(key):
    return (len(key), key)


def _number_or_none(value):
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return value.item() if hasattr(value, "item") else value


def by_annotator(submissions, slider_order=(), with_lists=False):
    """One row per annotator key: `{key, outputs, skipped, avg_spans, outputs_with_text, slider_avgs}`, and
    `list_items` (the number of text list items) when `with_lists`.

    `outputs` are the records that are not skipped, `avg_spans` their mean span count, `outputs_with_text` those with
    a filled text field, `slider_avgs` the mean of every slider (`{label: avg}`, in the order of `slider_order`, then
    the others sorted). Records of an annotator without a registry key are left out."""
    rows = []
    records = submissions[submissions["annotator_key"].astype(str) != ""]
    for key in sorted(set(records["annotator_key"]), key=_key_order):
        mine = records[records["annotator_key"] == key]
        done = mine[mine["state"] != SKIPPED].to_dict(orient="records")
        values = {}
        for record in done:
            for label, value in annotation_record.slider_values(record).items():
                values.setdefault(label, []).append(value)
        labels = [label for label in dict.fromkeys(slider_order) if label in values]
        labels += sorted(set(values) - set(labels))
        rows.append(
            {
                "key": key,
                "outputs": len(done),
                "skipped": int((mine["state"] == SKIPPED).sum()),
                "avg_spans": round(sum(r["span_count"] for r in done) / len(done), 3) if done else 0.0,
                "outputs_with_text": sum(1 for r in done if annotation_record.has_text(r)),
                "slider_avgs": {label: round(sum(values[label]) / len(values[label]), 3) for label in labels},
            }
        )
        if with_lists:
            rows[-1]["list_items"] = sum(len(annotation_record.list_items(r)) for r in done)
    return rows


def _id_of(annotator_id):
    return annotators.normalize_id(annotator_id).casefold()


def coverage(submissions, assignments, redo_statuses=None):
    """The outputs of a campaign by its annotators, or None when the campaign has no `db.csv` rows.

    `{"annotators": [key], "rows": [row], "totals": {key: {done, skipped, assigned}}}`; a row is
    `{dataset, split, setup_id, example_idx, shade, done, planned, free, cells}`:
    - `planned`: the `db.csv` rows of the output (one per annotator group), `free` those nobody holds yet, `done`
      the finished cells (a record with nothing marked counts: the annotator finished the output).
    - `cells[key]`: `{state, start, end}` with state `done`, `empty` (done, nothing marked), `skipped` or `assigned`
      (given, not saved); `start` and `end` are the times of the annotator's batch. An output that was never given
      to an annotator has no cell for them. A cell whose unit is in redo for its annotator also has `redo`: `pending`
      or `completed` (`redo_statuses` is `redo.statuses()`: `{(unit, annotator_id): status}`).
    - `shade`: 0 or 1, alternating from one example to the next, so the setups of one example read together.
    """
    if assignments is None or assignments.empty:
        return None

    unit_columns = ["annotator_group", "dataset", "split", "setup_id", "example_idx"]
    redo = {
        (unit, _id_of(annotator_id)): status
        for (unit, annotator_id), status in (redo_statuses or {}).items()
        if status in REDO_BADGES
    }
    records = {}
    for record in submissions.to_dict(orient="records"):
        records[tuple(str(record[c]) for c in unit_columns)] = record

    outputs = {}
    annotators = set()
    for row in assignments.to_dict(orient="records"):
        output = (str(row["dataset"]), str(row["split"]), int(row["example_idx"]), str(row["setup_id"]))
        entry = outputs.setdefault(output, {"planned": 0, "free": 0, "cells": {}})
        entry["planned"] += 1
        key = str(row["annotator_key"] or "")
        if row["status"] == FREE or not key:
            if row["status"] == FREE:
                entry["free"] += 1
            continue
        record = records.get(tuple(str(row[c]) for c in unit_columns))
        cell = entry["cells"][key] = {
            "state": record["state"] if record is not None else ASSIGNED,
            "start": _number_or_none(row.get("start")),
            "end": _number_or_none(row.get("end")),
        }
        if redo:
            unit = Unit(
                int(row["annotator_group"]),
                str(row["dataset"]),
                str(row["split"]),
                str(row["setup_id"]),
                int(row["example_idx"]),
            )
            status = redo.get((unit, _id_of(row.get("annotator_id"))))
            if status:
                cell["redo"] = status
        annotators.add(key)

    shade, last_example = 0, None
    rows = []
    totals = {key: {DONE: 0, SKIPPED: 0, ASSIGNED: 0} for key in annotators}
    for output in sorted(outputs, key=lambda o: (o[0], o[1], o[2], o[3])):
        example = output[:3]
        if last_example is not None and example != last_example:
            shade = 1 - shade
        last_example = example
        entry = outputs[output]
        for key, cell in entry["cells"].items():
            totals[key][DONE if cell["state"] in FINISHED_STATES else cell["state"]] += 1
        rows.append(
            {
                "dataset": output[0],
                "split": output[1],
                "example_idx": output[2],
                "setup_id": output[3],
                "shade": shade,
                "done": sum(1 for c in entry["cells"].values() if c["state"] in FINISHED_STATES),
                "planned": entry["planned"],
                "free": entry["free"],
                "cells": entry["cells"],
            }
        )
    return {"annotators": sorted(annotators, key=_key_order), "rows": rows, "totals": totals}
