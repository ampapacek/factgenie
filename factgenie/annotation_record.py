#!/usr/bin/env python3
"""
One saved annotation record in one place: how it is built from what the annotation page sent, and what state it is in.

Plain functions on plain dicts; no Flask.

- `from_submission(submission, output, config, problems=None)`: the saved content of one example.
- `state(record)`: SKIPPED, EMPTY or DONE for a saved record (a JSONL line or an annotation index row).
- `spans_with_text(annotations)`: the spans that have text.
- `has_text(record)`: whether a text field of the record is filled in.
- `slider_values(record)`: `{label: float}` of the numeric slider values of the record.
- `list_items(record)`: `[(list label, item)]` of the text list items of the record.
"""

from uuid import uuid4

from factgenie import campaign_config

SKIPPED, EMPTY, DONE = "skipped", "empty", "done"

# The keys of a record that hold what the annotator filled in.
CONTENT_KEYS = ("annotations", "flags", "options", "sliders", "text_fields", "text_lists")


def _as_text(value):
    return "" if value is None else str(value)


def spans_with_text(annotations):
    """The spans of a record that have text (the ones that count as content)."""
    return [a for a in annotations or [] if isinstance(a, dict) and a.get("text")]


def _checked_spans(annotations, config, problems):
    """
    The spans with text. An empty `reason_presets` is removed; other preset problems are reported and the span is
    saved as sent.
    """
    spans = []
    categories = config.get("annotation_span_categories")
    categories = categories if isinstance(categories, list) else []
    for i, span in enumerate(spans_with_text(annotations)):
        if span.get("reason_presets") == []:
            span = {k: v for k, v in span.items() if k != "reason_presets"}
        spans.append(span)
        if "reason_presets" not in span:
            continue
        span_type = span.get("type")
        in_range = isinstance(span_type, int) and not isinstance(span_type, bool) and 0 <= span_type < len(categories)
        category = categories[span_type] if in_range else None
        for problem in campaign_config.preset_problems(category, span["reason_presets"]):
            problems.append(f"annotations[{i}].reason_presets: {problem}")
    return spans


def _filled_text_fields(text_fields):
    return [t for t in text_fields or [] if isinstance(t, dict) and _as_text(t.get("value")).strip()]


def _checked_flags(flags):
    return [f for f in flags or [] if isinstance(f, dict) and f.get("value") is True]


def _as_list(value):
    return value if isinstance(value, list) else []


def list_items(record):
    """`[(list label, item)]` of the text list items of a record that have text, in stored order."""
    return [
        (text_list.get("label"), item)
        for text_list in _as_list(record.get("text_lists"))
        if isinstance(text_list, dict)
        for item in _as_list(text_list.get("items"))
        if isinstance(item, dict) and _as_text(item.get("text")).strip()
    ]


def _confirmed_lists(record):
    """The text lists of a record whose "nothing to add" confirmation is ticked."""
    return [t for t in _as_list(record.get("text_lists")) if isinstance(t, dict) and t.get("empty_confirmed") is True]


def _checked_choices(choices, groups, path, problems):
    """The choices of one item, one per configured group in config order; unknown groups are kept at the end."""
    choices = [c for c in _as_list(choices) if isinstance(c, dict)]
    by_label = {c.get("label"): c for c in choices}
    out = []
    for group in groups:
        values = _as_list(by_label.get(group.get("label"), {}).get("values"))
        options = _as_list(group.get("options"))
        labels = [option.get("label") if isinstance(option, dict) else option for option in options]
        where = f"{path}.choices[{group.get('label')!r}]"
        for value in values:
            if value not in labels:
                problems.append(f"{where}: {value!r} is not an option")
        if not group.get("multiple") and len(values) > 1:
            problems.append(f"{where}: more than one value in a single-select group")
        if group.get("required") and not values:
            problems.append(f"{where}: required, no value chosen")
        out.append({"label": group.get("label"), "values": values})
    known = {group.get("label") for group in groups}
    for choice in choices:
        if choice.get("label") not in known:
            problems.append(f"{path}.choices[{choice.get('label')!r}]: unknown choice group")
            out.append(choice)
    return out


def _checked_text_list(sent, definition, path, ids, problems):
    """One list of a submission: blank rows dropped, missing item IDs filled, choices in config order."""
    groups = [g for g in _as_list(definition.get("choice_groups")) if isinstance(g, dict)] if definition else []
    items = []
    for i, item in enumerate(_as_list(sent.get("items"))):
        if not isinstance(item, dict) or not _as_text(item.get("text")).strip():
            continue
        item_path = f"{path}.items[{i}]"
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            item_id = uuid4().hex
            while item_id in ids["sent"] or item_id in ids["used"]:
                item_id = uuid4().hex
        elif item_id in ids["used"]:
            problems.append(f"{item_path}.id: {item_id!r} is used twice")
        ids["used"].add(item_id)
        choices = _checked_choices(item.get("choices"), groups, item_path, problems)
        items.append({"id": item_id, "text": _as_text(item.get("text")).strip(), "choices": choices})
    confirmed = sent.get("empty_confirmed") is True
    if definition:
        if definition.get("max_items") is not None and len(items) > definition["max_items"]:
            problems.append(f"{path}: {len(items)} items, at most {definition['max_items']} allowed")
        if confirmed and items:
            problems.append(f"{path}: confirmed as empty, but has items")
        if confirmed and not definition.get("empty_confirmation"):
            problems.append(f"{path}: confirmed as empty, but the list has no confirmation")
        if definition.get("required") and not items and not confirmed:
            problems.append(f"{path}: required, no item and no confirmation")
    label = definition["label"] if definition else sent.get("label")
    return {"label": label, "empty_confirmed": confirmed, "items": items}


def _checked_text_lists(text_lists, config, problems):
    """
    The text lists of a submission: one entry per configured list in config order, then any unknown list as sent.
    Rule breaks (the page prevents them) are reported and saved as sent.
    """
    definitions = [d for d in _as_list(config.get("text_lists")) if isinstance(d, dict)]
    if text_lists is not None and not isinstance(text_lists, list):
        problems.append("textLists: must be a list")
    sent = [t for t in _as_list(text_lists) if isinstance(t, dict)]
    by_label = {}
    for t in sent:
        if t.get("label") in by_label:
            problems.append(f"textLists[{t.get('label')!r}]: sent twice, the first is kept")
        by_label.setdefault(t.get("label"), t)
    # New IDs avoid every sent one; "used" notices a sent ID that is given twice.
    sent_ids = {
        item["id"]
        for t in sent
        for item in _as_list(t.get("items"))
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
    }
    ids = {"sent": sent_ids, "used": set()}
    out = []
    for definition in definitions:
        label = definition.get("label")
        path = f"textLists[{label!r}]"
        out.append(_checked_text_list(by_label.get(label, {}), definition, path, ids, problems))
    known = {d.get("label") for d in definitions}
    for label, t in by_label.items():
        if label not in known:
            path = f"textLists[{label!r}]"
            problems.append(f"{path}: unknown list")
            out.append(_checked_text_list(t, None, path, ids, problems))
    return out


def from_submission(submission, output, config, problems=None):
    """
    The saved content of one example, from one entry of the browser's annotation_set.
    `config` is the campaign config (completed by M1). Never raises because of the content;
    anything odd is appended to `problems` as "<path>: <message>" and the caller logs it.
    """
    if problems is None:
        problems = []
    config = config or {}

    if submission.get("skipped") is not True:
        return {
            "annotations": _checked_spans(submission.get("annotations"), config, problems),
            "flags": submission.get("flags", []),
            "options": submission.get("options", []),
            "sliders": submission.get("sliders", []),
            "text_fields": submission.get("textFields", []),
            "text_lists": _checked_text_lists(submission.get("textLists"), config, problems),
            "time_last_saved": submission.get("timeLastSaved"),
            "time_last_accessed": submission.get("timeLastAccessed"),
            "output": output,
        }

    skip = config.get("skip")
    if not skip:
        problems.append("skipped: the campaign has no skip element")

    dropped = []
    n_spans = len(spans_with_text(submission.get("annotations")))
    n_flags = len(_checked_flags(submission.get("flags")))
    n_fields = len(_filled_text_fields(submission.get("textFields")))
    n_items = len(list_items({"text_lists": submission.get("textLists")}))
    n_confirmed = len(_confirmed_lists({"text_lists": submission.get("textLists")}))
    for n, what in (
        (n_spans, "span"),
        (n_flags, "checked flag"),
        (n_fields, "filled text field"),
        (n_items, "list item"),
        (n_confirmed, "list confirmation"),
    ):
        if n:
            dropped.append(f"{n} {what}{'' if n == 1 else 's'}")
    if dropped:
        problems.append(f"skipped: the entry has content, dropped: {', '.join(dropped)}")

    record = {key: [] for key in CONTENT_KEYS}
    record["skipped"] = True

    reason = _as_text(submission.get("skipReason")).strip()
    if reason:
        if isinstance(skip, dict) and not skip.get("reason"):
            problems.append("skipReason: a reason was given, but the skip element does not ask for one")
        record["skip_reason"] = reason

    record["time_last_saved"] = submission.get("timeLastSaved")
    record["time_last_accessed"] = submission.get("timeLastAccessed")
    record["output"] = output
    return record


def state(record):
    """SKIPPED, EMPTY or DONE for one saved record (a JSONL line or an annotation index row)."""
    if record.get("skipped") is True:
        return SKIPPED
    if (
        spans_with_text(record.get("annotations"))
        or _filled_text_fields(record.get("text_fields"))
        or _checked_flags(record.get("flags"))
        or list_items(record)
        or _confirmed_lists(record)
    ):
        return DONE
    return EMPTY


def has_text(record):
    """Whether the record has a filled text field (whitespace only does not count)."""
    return bool(_filled_text_fields(record.get("text_fields")))


def slider_values(record):
    """`{label: value}` of the sliders of a record. A value that is not a finite number (None, "", text) is left out."""
    values = {}
    for slider in record.get("sliders") or []:
        if not isinstance(slider, dict) or slider.get("label") is None:
            continue
        value = slider.get("value")
        if isinstance(value, bool) or value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number != number or number in (float("inf"), float("-inf")):
            continue
        values[str(slider["label"])] = number
    return values
