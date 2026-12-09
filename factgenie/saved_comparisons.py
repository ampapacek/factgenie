"""Saved comparisons of the Analyze list: a name and the IDs of the campaigns the joint page compares.

They live in one YAML file, a list of `{name, campaigns, created}`. Only the campaign IDs are stored, never numbers:
the joint page computes them when it is opened. A name is unique; saving under a taken name replaces that entry.
"""

import datetime
import os
import tempfile
import threading

import yaml

_lock = threading.Lock()


class Invalid(ValueError):
    """A comparison that cannot be saved; the message is shown to the user."""


def load(path):
    """The saved comparisons, in the order they were saved. A missing or empty file is an empty list."""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        items = yaml.safe_load(f) or []
    return [
        {"name": str(item["name"]), "campaigns": [str(c) for c in item["campaigns"]], "created": item.get("created")}
        for item in items
        if isinstance(item, dict) and item.get("name") and isinstance(item.get("campaigns"), list)
    ]


def name_of(path, campaign_ids):
    """The name a comparison of these campaigns (in any order) is saved under, or None."""
    wanted = set(campaign_ids)
    return next((item["name"] for item in load(path) if set(item["campaigns"]) == wanted), None)


def save(path, name, campaign_ids):
    """Add a comparison, or replace the one with the same name. Returns the stored entry."""
    name = (name or "").strip()
    campaign_ids = list(dict.fromkeys(c for c in campaign_ids or [] if c))
    if not name:
        raise Invalid("Give the comparison a name.")
    if len(campaign_ids) < 2:
        raise Invalid("A comparison needs two or more different campaigns.")
    entry = {
        "name": name,
        "campaigns": campaign_ids,
        "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    with _lock:
        items = [item for item in load(path) if item["name"] != name]
        _write(path, items + [entry])
    return entry


def delete(path, name):
    """Remove the comparison with this name. Returns whether there was one."""
    with _lock:
        items = load(path)
        kept = [item for item in items if item["name"] != name]
        if len(kept) == len(items):
            return False
        _write(path, kept)
    return True


def _write(path, items):
    """Write the whole list at once (a temporary file renamed over the old one)."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".analyze_comparisons-", suffix=".yml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            yaml.safe_dump(items, f, allow_unicode=True, sort_keys=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
