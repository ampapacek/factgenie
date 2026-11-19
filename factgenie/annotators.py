"""Annotator identity: one place that decides who an annotator is.

Every annotator ID is cleaned once where it enters (`normalize_id`) and then compared
without regard to case (`same_id`). Each human campaign keeps a registry of its annotators
in `<campaign_dir>/annotators.json`: one entry `{id, key, alias, hide_instructions_next_time}`
per person, in order of arrival. The key (`a1`, `a2`, ...) is opaque and is what URLs and
element IDs carry; the alias is a display name that never reveals the real ID.

The module does not import Flask and does not read the app config: callers pass the
campaign directory and the alias word list (`annotator_aliases` in `config.yml`).
"""

import contextlib
import json
import math
import os
import re
import tempfile
import threading
import unicodedata

try:
    import fcntl
except ImportError:  # Windows: the thread lock alone
    fcntl = None

from factgenie import PREVIEW_STUDY_ID

PREVIEW_ID = PREVIEW_STUDY_ID
PLACEHOLDER_ID = "FILL_YOUR_NAME_HERE"
RESERVED_IDS = (PREVIEW_ID, PLACEHOLDER_ID)

REGISTRY_FILE = "annotators.json"

_EMPTY_VALUES = {"nan", "<na>"}
_RESERVED_FOLDED = {r.casefold() for r in RESERVED_IDS}
_KEY_RE = re.compile(r"^a(\d+)$")

# read-modify-write of annotators.json happens under _locked(): a thread lock for this process and a file
# lock next to the registry for the other server processes (the server runs several workers)
_LOCK = threading.Lock()
LOCK_FILE = "annotators.lock"


@contextlib.contextmanager
def _locked(path):
    with _LOCK:
        if fcntl is None:
            yield
            return
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(os.path.join(os.path.dirname(path), LOCK_FILE), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


class IdentityError(ValueError):
    """A refused identity operation. The message is safe to show to the annotator."""


def normalize_id(value):
    """Clean an annotator ID: empty markers give "", whitespace runs, `/` and `\\` become `_`, NFC.

    Case is kept. `None`, NaN, "nan" and "<na>" (any case) are empty; "none" is a normal name.
    """
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    text = unicodedata.normalize("NFC", str(value)).strip()
    if text.casefold() in _EMPTY_VALUES:
        return ""
    text = re.sub(r"\s+", "_", text)
    return text.replace("/", "_").replace("\\", "_")


def is_reserved(annotator_id):
    """True for an empty ID and for the preview and placeholder IDs, in any case."""
    normalized = normalize_id(annotator_id)
    return normalized == "" or normalized.casefold() in _RESERVED_FOLDED


def same_id(a, b):
    """Whether two raw IDs name the same annotator (normalized, case ignored)."""
    return normalize_id(a).casefold() == normalize_id(b).casefold()


def id_series_equals(series, annotator_id):
    """Boolean mask of a `db["annotator_id"]` column: rows of this annotator, by the `same_id` rule.

    An empty ID matches nothing (empty cells are free rows, not an annotator).
    """
    target = normalize_id(annotator_id).casefold()
    if not target:
        return series.map(lambda value: False).astype(bool)
    return series.map(lambda value: normalize_id(value).casefold() == target).astype(bool)


def public(entry, show_real_id):
    """What other people may see of an annotator: the key and the alias (or the real ID if allowed)."""
    return {"key": entry["key"], "label": entry["id"] if show_real_id else entry["alias"]}


class Registry:
    """The annotators of one human campaign, stored in `<campaign_dir>/annotators.json`."""

    def __init__(self, campaign_dir, aliases=()):
        self.path = os.path.join(campaign_dir, REGISTRY_FILE)
        self.aliases = [str(word).strip() for word in (aliases or []) if str(word).strip()]

    # -- reading

    def get(self, raw_id):
        """The entry of this annotator (matched case-insensitively), or None."""
        normalized = normalize_id(raw_id)
        if not normalized:
            return None
        return _find(self._load(), normalized)

    def resolve(self, raw_id):
        """The canonical ID: the registry spelling when known, else the normalized input."""
        entry = self.get(raw_id)
        return entry["id"] if entry else normalize_id(raw_id)

    def entries(self):
        """All entries in key order (= order of arrival)."""
        return self._load()

    # -- writing

    def register(self, raw_id):
        """Create the entry of a new annotator. Refuses reserved, empty and existing names."""
        normalized = _usable(raw_id)
        with _locked(self.path):
            entries = self._load()
            if _find(entries, normalized):
                raise IdentityError(f'The name "{normalized}" already exists. Use Login instead.')
            return self._append(entries, normalized)

    def ensure(self, raw_id):
        """The entry of this annotator, created at first sight (Prolific/MTurk, backup import)."""
        normalized = _usable(raw_id)
        with _locked(self.path):
            entries = self._load()
            entry = _find(entries, normalized)
            if entry:
                return entry
            return self._append(entries, normalized)

    def set_hide_instructions(self, raw_id, value):
        """Remember whether this annotator wants the instructions hidden next time."""
        normalized = normalize_id(raw_id)
        with _locked(self.path):
            entries = self._load()
            entry = _find(entries, normalized) if normalized else None
            if entry is None:
                raise IdentityError("Annotator not found. Register first.")
            entry["hide_instructions_next_time"] = bool(value)
            self._save(entries)
            return dict(entry)

    def clear(self):
        """Forget every annotator of the campaign; the next key is `a1` again."""
        with _locked(self.path):
            if os.path.exists(self.path):
                os.remove(self.path)

    # -- internals

    def _append(self, entries, annotator_id):
        number = 1 + max((_key_number(e["key"]) for e in entries), default=0)
        entry = {
            "id": annotator_id,
            "key": f"a{number}",
            "alias": self._next_alias(entries, number),
            "hide_instructions_next_time": False,
        }
        entries.append(entry)
        self._save(entries)
        return dict(entry)

    def _next_alias(self, entries, number):
        if not self.aliases:
            return f"Annotator {number}"
        used = {e.get("alias") for e in entries}
        round_ = 1
        while True:
            for word in self.aliases:
                candidate = word if round_ == 1 else f"{word} {round_}"
                if candidate not in used:
                    return candidate
            round_ += 1

    def _load(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as f:
            try:
                data = json.load(f)
            except json.JSONDecodeError as e:
                raise ValueError(f"Annotator registry {self.path} is not valid JSON: {e}") from e
        entries = data.get("annotators") if isinstance(data, dict) else None
        if not isinstance(entries, list) or not all(isinstance(e, dict) and "id" in e and "key" in e for e in entries):
            raise ValueError(f"Annotator registry {self.path} has an unexpected shape")
        return entries

    def _save(self, entries):
        directory = os.path.dirname(self.path)
        fd, tmp_path = tempfile.mkstemp(prefix=".annotators-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"annotators": entries}, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, self.path)
        except BaseException:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise


def _usable(raw_id):
    normalized = normalize_id(raw_id)
    if is_reserved(normalized):
        raise IdentityError("This name cannot be used.")
    return normalized


def _find(entries, normalized):
    folded = normalized.casefold()
    for entry in entries:
        if entry["id"].casefold() == folded:
            return entry
    return None


def _key_number(key):
    match = _KEY_RE.match(str(key))
    return int(match.group(1)) if match else 0
