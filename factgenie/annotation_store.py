#!/usr/bin/env python3
"""
The annotation store (M5): the one place that writes the record files of a campaign and the `db.csv` changes that
go with them.

- A unit is `(annotator_group, dataset, split, setup_id, example_idx)`; `unit_of` reads it from a `db.csv` row,
  a stored record or an item sent by the browser. Each unit has at most one record.
- Changes happen inside `with store.transaction() as tx:`. The transaction holds the lock, loads `db.csv` fresh and
  indexes the record files; `tx.save` and `tx.remove` only change memory. At the end the touched record files are
  written first (temporary file and rename), then the side files, then `db.csv`. If anything fails, the touched
  files are put back, `db.csv` stays as it was and `StoreError` is raised: nothing is half saved.
- Side files (`SIDE_FILES`: the redo queue and the revision log) join a transaction through `tx.write_file` and
  `tx.read_file`, so a caller can change them together with the records.
- `record` and `records` read without the lock: every write is a rename, so a reader never sees half a file.

The module does not import Flask and does not know where campaigns live; callers pass the campaign folder and
the lock (the app's lock in the server, so that assignment, idle freeing and saving never interleave).
"""

import contextlib
import glob
import json
import math
import os
import threading
import time
from collections import namedtuple

import pandas as pd

from factgenie import annotators

try:
    import fcntl
except ImportError:  # Windows: only the single-process dev server, the thread lock is enough
    fcntl = None

Unit = namedtuple("Unit", "annotator_group dataset split setup_id example_idx")

SAVE_MODES = ("batch", "per_example")
LOCK_FILE = "store.lock"
FILES_DIR = "files"

# the files next to the records that a transaction may write, relative to the campaign folder
SIDE_FILES = ("redo_queue.json", "files/revisions/revision_log.jsonl")

FREE = "free"
FINISHED = "finished"

_DB_DTYPES = {"annotator_id": str, "start": float, "end": float}

# the outermost transaction of each campaign folder in this thread: a nested transaction joins it
_active = threading.local()
# without fcntl: one lock for all campaigns of this process
_fallback_lock = threading.RLock()


class StoreError(Exception):
    """A refused or failed save. The message is shown to the user as is."""


def _missing(value):
    return value is None or (isinstance(value, float) and math.isnan(value))


def _field(obj, name):
    try:
        value = obj[name]
    except (KeyError, IndexError, TypeError):
        value = None
    if _missing(value) or (isinstance(value, str) and not value.strip()):
        raise StoreError(f"The annotated example has no {name}.")
    return value


def _as_int(value, name):
    try:
        if isinstance(value, str):
            return int(value.strip())
        number = float(value)
        if number != int(number):
            raise ValueError
        return int(number)
    except (TypeError, ValueError):
        raise StoreError(f"The {name} of the annotated example is not a number: {value!r}.")


def unit_of(obj):
    """The unit of a `db.csv` row (Series or dict), a stored record or an item sent by the browser.

    A record takes its group from `metadata.annotator_group` (default 0). An llm_gen record has no `setup_id`;
    its rows carry the campaign ID there, so the record's `metadata.campaign_id` stands in.
    Raises StoreError when a field is missing.
    """
    metadata = obj.get("metadata") if hasattr(obj, "get") else None
    if isinstance(metadata, dict):
        group = metadata.get("annotator_group", 0)
        group = 0 if _missing(group) else group
        setup_id = obj.get("setup_id")
        if _missing(setup_id) or setup_id == "":
            setup_id = metadata.get("campaign_id")
        setup_id = _field({"setup_id": setup_id}, "setup_id")
    else:
        group = _field(obj, "annotator_group")
        setup_id = _field(obj, "setup_id")

    return Unit(
        annotator_group=_as_int(group, "annotator_group"),
        dataset=str(_field(obj, "dataset")),
        split=str(_field(obj, "split")),
        setup_id=str(setup_id),
        example_idx=_as_int(_field(obj, "example_idx"), "example_idx"),
    )


def check_annotator(annotator_id):
    """Raises StoreError if records may not be saved under this ID (empty, preview or placeholder)."""
    if annotators.is_reserved(annotator_id):
        raise StoreError("Annotations cannot be saved under this annotator ID.")


def _later_key(record):
    """Order of two records of one unit: `time_last_saved`, then `metadata.end_timestamp`."""

    def number(value):
        try:
            value = float(value)
        except (TypeError, ValueError):
            return -math.inf
        return -math.inf if math.isnan(value) else value

    metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
    return (number(record.get("time_last_saved")), number(metadata.get("end_timestamp")))


def _record_files(campaign_dir):
    return sorted(glob.glob(os.path.join(campaign_dir, FILES_DIR, "*.jsonl")))


def _read_lines(path):
    with open(path, encoding="utf-8") as f:
        return [line.rstrip("\n") for line in f if line.strip()]


def _parse(line):
    """(unit, record) of one line; (None, None) for a line that is not a readable record (kept as it is)."""
    try:
        record = json.loads(line)
        return unit_of(record), record
    except (ValueError, StoreError, AttributeError, TypeError):
        return None, None


def _scan(campaign_dir):
    """The latest record of each unit, in a stable order (file name, then line)."""
    latest = {}
    for path in _record_files(campaign_dir):
        try:
            lines = _read_lines(path)
        except FileNotFoundError:  # deleted by a save in the meantime
            continue
        for line in lines:
            unit, record = _parse(line)
            if unit is None:
                continue
            if unit not in latest or _later_key(record) >= _later_key(latest[unit]):
                latest[unit] = record
    return latest


# writing steps, module functions so that tests can make them fail
def _replace(src, dst):
    os.replace(src, dst)


def _remove(path):
    os.remove(path)


def _write_db(db, path):
    tmp_path = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        db.to_csv(tmp_path, index=False)
        _replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _load_db(path):
    with open(path) as f:
        return pd.read_csv(f, dtype=_DB_DTYPES)


class Store:
    def __init__(self, campaign_dir, lock, save_mode="batch", on_change=None):
        if save_mode not in SAVE_MODES:
            raise ValueError(f"Unknown save mode {save_mode!r}")
        self.dir = str(campaign_dir)
        self.lock = lock if lock is not None else contextlib.nullcontext()
        self.save_mode = save_mode
        self.on_change = on_change
        self.db_path = os.path.join(self.dir, "db.csv")

    # -- reading, without the lock

    def record(self, unit):
        """The unit's record, or None. With several (before the migration), the later one."""
        return _scan(self.dir).get(unit)

    def records(self):
        """(unit, record) for every unit that has a record."""
        return iter(_scan(self.dir).items())

    # -- writing

    @contextlib.contextmanager
    def transaction(self):
        active = getattr(_active, "txs", None)
        if active is None:
            active = _active.txs = {}
        key = os.path.realpath(self.dir)

        if key in active:
            # a nested transaction joins the outer one and is committed with it
            yield active[key]
            return

        with self.lock, self._file_lock():
            tx = Tx(self)
            active[key] = tx
            try:
                yield tx
            finally:
                del active[key]
            changed = tx._commit()

        if changed and self.on_change is not None:
            self.on_change(self.dir)

    def save(self, unit, record):
        with self.transaction() as tx:
            tx.save(unit, record)

    def remove(self, unit, free=True):
        with self.transaction() as tx:
            tx.remove(unit, free=free)

    @contextlib.contextmanager
    def _file_lock(self):
        """Keeps out the other server processes (the server runs several workers)."""
        if fcntl is None:
            with _fallback_lock:
                yield
            return
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, LOCK_FILE), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


class Tx:
    """One transaction; use only inside `with store.transaction() as tx:`.

    `db` is `db.csv`, loaded fresh under the lock. Callers may change other columns of a row (`start`, `end`,
    `annotator_id`); everything is written at the end of the outermost transaction.
    """

    def __init__(self, store):
        self.store = store
        self.db = _load_db(store.db_path)
        self._db_loaded = self.db.copy()

        # path -> list of [unit or None, line]; a removed line becomes None
        self._files = {}
        self._index = {}  # unit -> [(path, position)]
        for path in _record_files(store.dir):
            entries = []
            for line in _read_lines(path):
                unit, _ = _parse(line)
                if unit is not None:
                    self._index.setdefault(unit, []).append((path, len(entries)))
                entries.append([unit, line])
            self._files[path] = entries
        self._touched = set()
        self._rows = None
        self._side = {}  # side file name -> new text, None to delete

    # -- rows

    def row(self, unit):
        """The index of the unit's row in `db`; StoreError if there is none or several."""
        if self._rows is None:
            self._rows = {}
            for idx, row in zip(self.db.index, self.db.to_dict(orient="records")):
                try:
                    self._rows.setdefault(unit_of(row), []).append(idx)
                except StoreError:
                    continue
        rows = self._rows.get(unit, [])
        if not rows:
            raise StoreError(f"Example {_describe(unit)} is not part of this campaign.")
        if len(rows) > 1:
            raise StoreError(f"Example {_describe(unit)} has several rows in the campaign table.")
        return rows[0]

    # -- records

    def record(self, unit):
        """The unit's record as this transaction sees it (the later one if several), or None."""
        found = self._live(unit)
        if not found:
            return None
        path, pos = found[-1]
        return json.loads(self._files[path][pos][1])

    def save(self, unit, record):
        """Replace the unit's record (or add it) and mark its row finished."""
        metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
        annotator_id = metadata.get("annotator_id")
        check_annotator(annotator_id)
        if unit_of(record) != unit:
            raise StoreError(f"The record does not belong to example {_describe(unit)}.")

        idx = self.row(unit)
        line = json.dumps(record, allow_nan=True, ensure_ascii=False)

        found = self._live(unit)
        if found:
            # keep the place of the later record; drop the others
            path, pos = found[-1]
            for other_path, other_pos in found[:-1]:
                self._drop(other_path, other_pos)
            self._files[path][pos] = [unit, line]
            self._index[unit] = [(path, pos)]
        else:
            path = self._file_for(idx, annotator_id)
            entries = self._files.setdefault(path, [])
            self._index[unit] = [(path, len(entries))]
            entries.append([unit, line])
        self._touched.add(path)

        self.db.loc[idx, "status"] = FINISHED
        self.db.loc[idx, "annotator_id"] = str(annotator_id)

    def remove(self, unit, free=True):
        """Remove the unit's records; with `free`, set its row back to free."""
        for path, pos in self._live(unit):
            self._drop(path, pos)
        self._index.pop(unit, None)
        if free:
            idx = self.row(unit)
            self.db.loc[idx, "status"] = FREE
            self.db.loc[idx, "annotator_id"] = ""
            self.db.loc[idx, "start"] = None
            self.db.loc[idx, "end"] = None

    # -- side files

    def read_file(self, name):
        """The text of a side file as this transaction sees it (its own write first), or None if there is none."""
        path = self._side_path(name)
        if name in self._side:
            return self._side[name]
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def write_file(self, name, text):
        """Write a side file (`None` deletes it) when the transaction commits."""
        self._side_path(name)
        if text is not None and not isinstance(text, str):
            raise TypeError("A side file is written as text.")
        self._side[name] = text

    def _side_path(self, name):
        if name not in SIDE_FILES:
            raise StoreError(f"The store does not write the file {name!r}.")
        return os.path.join(self.store.dir, *name.split("/"))

    # -- internals

    def _live(self, unit):
        """Positions of the unit's records, the later one last."""
        found = [(p, i) for p, i in self._index.get(unit, []) if self._files[p][i][0] is not None]
        records = [json.loads(self._files[p][i][1]) for p, i in found]
        order = sorted(range(len(found)), key=lambda k: (_later_key(records[k]), k))
        return [found[k] for k in order]

    def _drop(self, path, pos):
        self._files[path][pos] = [None, None]
        self._touched.add(path)

    def _file_for(self, idx, annotator_id):
        """The file of a new record: the annotator's file of this batch if there is one, else a new name."""
        row = self.db.loc[idx]
        batch_idx = row["batch_idx"] if "batch_idx" in self.db.columns else row["example_idx"]

        if "batch_idx" in self.db.columns:
            same_batch = self.db[(self.db["batch_idx"] == batch_idx) & (self.db.index != idx)]
            for other_idx, other in same_batch.iterrows():
                try:
                    other_unit = unit_of(other)
                except StoreError:
                    continue
                for path, pos in self._index.get(other_unit, []):
                    entry = self._files[path][pos]
                    if entry[0] is None:
                        continue
                    other_record = json.loads(entry[1])
                    if annotators.same_id(other_record.get("metadata", {}).get("annotator_id"), annotator_id):
                        return path

        when = row["start"] if self.store.save_mode == "per_example" else row["end"]
        when = int(time.time() if _missing(when) else when)
        group = int(row["annotator_group"]) if "annotator_group" in self.db.columns else 0
        name = f"{int(batch_idx)}-{group}-{annotator_id}-{when}.jsonl"
        return os.path.join(self.store.dir, FILES_DIR, name)

    def _commit(self):
        """Write the touched record files, then the side files, then db.csv. Returns whether anything was written."""
        db_changed = not self.db.equals(self._db_loaded)
        if not self._touched and not self._side and not db_changed:
            return False

        files_dir = os.path.join(self.store.dir, FILES_DIR)
        os.makedirs(files_dir, exist_ok=True)

        # (path, new text or None to delete), in writing order
        writes = []
        for path in sorted(self._touched):
            lines = [line for unit, line in self._files[path] if line is not None]
            # a record file the store empties is deleted
            writes.append((path, "\n".join(lines) + "\n" if lines else None))
        for name in sorted(self._side):
            writes.append((self._side_path(name), self._side[name]))

        # old content of the touched files only (None: the file did not exist)
        originals = {}
        for path, _ in writes:
            try:
                with open(path, "rb") as f:
                    originals[path] = f.read()
            except FileNotFoundError:
                originals[path] = None

        done = []
        tmp_paths = []
        try:
            for path, text in writes:
                done.append(path)
                if text is None:
                    if originals[path] is not None:
                        _remove(path)
                    continue
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp_path = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
                tmp_paths.append(tmp_path)
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(text)
                _replace(tmp_path, path)

            if db_changed:
                _write_db(self.db, self.store.db_path)
        except Exception as e:
            for path in done:
                original = originals[path]
                if original is None:
                    if os.path.exists(path):
                        os.remove(path)
                else:
                    with open(path, "wb") as f:
                        f.write(original)
            for tmp_path in tmp_paths:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            raise StoreError(f"Annotations could not be saved: {e}") from e

        return True


def _describe(unit):
    return f"{unit.dataset}/{unit.split}/{unit.setup_id}/{unit.example_idx} (group {unit.annotator_group})"
