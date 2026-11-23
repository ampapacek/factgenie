#!/usr/bin/env python3
"""
Redo: asking annotators to annotate chosen examples again, starting from their saved record.

- The queue `redo_queue.json` (in the campaign folder) holds one item per request: the unit, its annotator (the
  row's owner, in the registry's spelling), a status (`pending`, `completed`, `cancelled`), the shared
  instruction and the match details of the admin's filter (keys only, without the annotator).
- The revision log `files/revisions/revision_log.jsonl` keeps every record a redo save replaced.
- Everything that changes the queue or the log runs inside an M5 transaction (`tx`), so the record, `db.csv`, the
  queue and the log change together or not at all. The functions read and write both files through
  `tx.read_file` / `tx.write_file`.

No Flask, no campaign folder lookup: callers open the transaction.
"""

import datetime
import json
import os
import uuid

from factgenie import annotators
from factgenie.annotation_store import FINISHED, StoreError, unit_of

QUEUE = "redo_queue.json"
LOG = "files/revisions/revision_log.jsonl"
VERSION = 2

PENDING, COMPLETED, CANCELLED = "pending", "completed", "cancelled"
STATUSES = (PENDING, COMPLETED, CANCELLED)


class RedoError(ValueError):
    """A refused redo action. The message is shown to the user as is."""


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# -----------------
# The queue as data
# -----------------


def load(text):
    """The queue of a file's text; an empty queue for None (no file yet)."""
    if text is None or not text.strip():
        return {"version": VERSION, "items": []}
    try:
        queue = json.loads(text)
    except ValueError as e:
        raise RedoError(f"The redo queue cannot be read: {e}")
    if not isinstance(queue, dict) or queue.get("version") != VERSION or not isinstance(queue.get("items"), list):
        raise RedoError("The redo queue has an unknown format; run scripts/migrate_campaigns.py.")
    return queue


def dump(queue):
    return json.dumps(queue, indent=2, ensure_ascii=False) + "\n"


def read(campaign_dir):
    """The queue of a campaign folder, read without the lock (every write is a rename)."""
    try:
        with open(os.path.join(str(campaign_dir), QUEUE), encoding="utf-8") as f:
            return load(f.read())
    except FileNotFoundError:
        return load(None)


def item_by_id(queue, redo_id):
    return next((item for item in queue["items"] if item.get("redo_id") == redo_id), None)


def items_for(queue, annotator_id, include_completed=False):
    """The annotator's pending items (and completed ones with `include_completed`), ordered by unit."""
    wanted = (PENDING, COMPLETED) if include_completed else (PENDING,)
    items = [
        item
        for item in queue["items"]
        if item.get("status") in wanted and annotators.same_id(item.get("annotator_id"), annotator_id)
    ]
    return sorted(items, key=lambda item: tuple(unit_of(item)))


def counts(queue):
    """`{annotator_id: {"pending": n, "completed": n}}` of the items not cancelled."""
    out = {}
    for item in queue["items"]:
        if item.get("status") in (PENDING, COMPLETED):
            entry = out.setdefault(str(item.get("annotator_id")), {PENDING: 0, COMPLETED: 0})
            entry[item["status"]] += 1
    return out


def unit_statuses(queue):
    """`{unit: item}` with the item that tells a unit's redo status: the pending one, else the latest completed,
    else the latest cancelled. For the admin table and for the redo badges of Analyze coverage."""
    rank = {CANCELLED: 0, COMPLETED: 1, PENDING: 2}
    out = {}
    for item in queue["items"]:
        unit = unit_of(item)
        old = out.get(unit)
        if old is None or rank.get(item.get("status"), -1) >= rank.get(old.get("status"), -1):
            out[unit] = item
    return out


def statuses(campaign_dir):
    """`{(unit, annotator_id): status}` of a campaign: the redo status of each unit and its annotator, as
    `unit_statuses` decides it. For the redo badges of Analyze coverage (per campaign, example and annotator)."""
    return {
        (unit, str(item.get("annotator_id"))): item.get("status")
        for unit, item in unit_statuses(read(campaign_dir)).items()
    }


def _current_item(queue, unit, annotator_id):
    """The unit's pending or completed item of this annotator (the latest one), or None."""
    found = [
        item
        for item in queue["items"]
        if item.get("status") in (PENDING, COMPLETED)
        and unit_of(item) == unit
        and annotators.same_id(item.get("annotator_id"), annotator_id)
    ]
    return found[-1] if found else None


# -----------------
# Changes, inside a transaction
# -----------------


def read_queue(tx):
    return load(tx.read_file(QUEUE))


def write_queue(tx, queue):
    tx.write_file(QUEUE, dump(queue))


def _row_and_record(tx, unit):
    """The finished row of a unit and its record; RedoError when the unit cannot be redone
    (not finished, or no saved record)."""
    try:
        idx = tx.row(unit)
    except StoreError as e:
        raise RedoError(str(e))
    row = tx.db.loc[idx]
    if row["status"] != FINISHED:
        raise RedoError("The example is not finished.")
    record = tx.record(unit)
    if record is None:
        raise RedoError("The example has no saved annotation.")
    owner = str(row["annotator_id"])
    record_owner = (record.get("metadata") or {}).get("annotator_id")
    if not annotators.same_id(owner, record_owner):
        raise RedoError("The saved annotation belongs to another annotator than the row.")
    return row, record


def add(tx, units, instruction="", matches=None):
    """Queue each unit for its annotator (the row's owner; never sent by the browser).

    A unit with a pending item gets the new instruction and matches ("unchanged"); one with a completed item is
    reopened; otherwise a new item is made. A unit that is not finished or has no record is refused.
    Returns `{added, reopened, unchanged, refused: [{unit, reason}]}`.
    """
    matches = matches or {}
    instruction = (instruction or "").strip()
    queue = read_queue(tx)
    result = {"added": 0, "reopened": 0, "unchanged": 0, "refused": []}
    stamp = now()
    for unit in dict.fromkeys(units):
        try:
            row, _ = _row_and_record(tx, unit)
        except RedoError as e:
            result["refused"].append({"unit": unit._asdict(), "reason": str(e)})
            continue
        annotator_id = str(row["annotator_id"])
        item = _current_item(queue, unit, annotator_id)
        if item is None:
            queue["items"].append(
                {
                    "redo_id": f"redo_{uuid.uuid4().hex}",
                    **unit._asdict(),
                    "annotator_id": annotator_id,
                    "status": PENDING,
                    "created_at": stamp,
                    "saved_at": None,
                    "reopened_at": None,
                    "completed_count": 0,
                    "instruction": instruction,
                    "matches": list(matches.get(unit, [])),
                }
            )
            result["added"] += 1
            continue
        if item["status"] == COMPLETED:
            item["status"] = PENDING
            item["reopened_at"] = stamp
            result["reopened"] += 1
        else:
            result["unchanged"] += 1
        item["instruction"] = instruction
        item["matches"] = list(matches.get(unit, []))
    write_queue(tx, queue)
    return result


def cancel(tx, redo_ids):
    """Cancel the pending items among `redo_ids`. Returns how many were cancelled."""
    queue = read_queue(tx)
    wanted = set(redo_ids)
    cancelled = 0
    for item in queue["items"]:
        if item.get("redo_id") in wanted and item.get("status") == PENDING:
            item["status"] = CANCELLED
            cancelled += 1
    if cancelled:
        write_queue(tx, queue)
    return cancelled


def cancel_unit(tx, unit):
    """Cancel the pending items of a unit whose record is removed (the row is freed)."""
    if tx.read_file(QUEUE) is None:
        return 0
    queue = read_queue(tx)
    ids = [item["redo_id"] for item in queue["items"] if item.get("status") == PENDING and unit_of(item) == unit]
    return cancel(tx, ids) if ids else 0


def save(tx, redo_id, annotator_id, new_record=None):
    """Finish one redo item. With `new_record`, the old record goes to the revision log and the new one replaces
    it (the row keeps its `end`); without it ("Keep"), only the item changes. Returns the item."""
    queue = read_queue(tx)
    item = item_by_id(queue, redo_id)
    if item is None:
        raise RedoError("This redo item does not exist.")
    if item.get("status") == CANCELLED:
        raise RedoError("This redo item was cancelled.")
    if not annotators.same_id(item.get("annotator_id"), annotator_id):
        raise RedoError("This redo item belongs to another annotator.")
    unit = unit_of(item)
    row, old_record = _row_and_record(tx, unit)
    if not annotators.same_id(row["annotator_id"], annotator_id):
        raise RedoError("The example is no longer assigned to this annotator.")

    stamp = now()
    if new_record is not None:
        entry = {
            "revision_id": f"rev_{uuid.uuid4().hex}",
            "redo_id": redo_id,
            **unit._asdict(),
            "annotator_id": item["annotator_id"],
            "archived_at": stamp,
            "record": old_record,
        }
        log = tx.read_file(LOG) or ""
        tx.write_file(LOG, log + json.dumps(entry, ensure_ascii=False) + "\n")
        try:
            tx.save(unit, new_record)
        except StoreError as e:
            raise RedoError(str(e))

    item["status"] = COMPLETED
    item["saved_at"] = stamp
    item["completed_count"] = int(item.get("completed_count") or 0) + 1
    write_queue(tx, queue)
    return item


def revisions(text):
    """The entries of a revision log's text."""
    return [json.loads(line) for line in (text or "").splitlines() if line.strip()]


def as_unit(obj):
    """A `Unit` of a dict sent by the browser; RedoError when it is not one."""
    try:
        return unit_of(obj)
    except StoreError as e:
        raise RedoError(str(e))
