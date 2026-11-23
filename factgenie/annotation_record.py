#!/usr/bin/env python3
"""
One saved annotation record in one place: how it is built from what the annotation page sent, and what state it is in.

Plain functions on plain dicts; no Flask.

- `from_submission(submission, output, config, problems=None)`: the saved content of one example.
- `state(record)`: SKIPPED, EMPTY or DONE for a saved record (a JSONL line or an annotation index row).
- `spans_with_text(annotations)`: the spans that have text.
- `has_text(record)`: whether a text field of the record is filled in.
- `slider_values(record)`: `{label: float}` of the numeric slider values of the record.
"""

from factgenie import campaign_config

SKIPPED, EMPTY, DONE = "skipped", "empty", "done"

# The keys of a record that hold what the annotator filled in.
CONTENT_KEYS = ("annotations", "flags", "options", "sliders", "text_fields")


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
    for n, what in ((n_spans, "span"), (n_flags, "checked flag"), (n_fields, "filled text field")):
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
