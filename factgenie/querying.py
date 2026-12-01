#!/usr/bin/env python3
"""
Browse condition filters: per-example rows, the field schema, condition matching and the result.

- `example_rows(scope)`: one row per `(split, example_idx)` with outputs, built from the scope's M6 tables,
  outputs and input parts. Built per request, not cached.
- `schema(scope)`: the fields that follow from the data in scope, with their operators and options.
- `normalize_conditions(conditions, schema=None)`: complete, known conditions only.
- `match_row(row, conditions, mode)`: the match details of one row, or None when it does not match.
- `run(scope, conditions, mode)`: `{"rows": [{split, example_idx, matches}], "count": n}`.

Annotators are named by value (`<campaign_id>/<key>` for human campaigns, `<campaign_id>` for LLM campaigns) and
by key; this module never returns a label or a real ID. The route adds labels per viewer. Free text on the
annotator field searches only `scope.annotator_names`, the names the route says the viewer sees. No Flask.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field

import pandas as pd

from factgenie.annotation_tables import LLM, Tables

ALL, ANY = "all", "any"
MODES = (ALL, ANY)

STATES = ("done", "empty", "skipped")
STATE_LABELS = {"empty": "nothing marked"}  # the UI label of a state; the value stays
# the state of one text list in one annotation (a skipped annotation has none)
LIST_STATES = ("has_items", "nothing_to_add", "not_filled")
LIST_STATE_LABELS = {"has_items": "has items", "nothing_to_add": "nothing to add", "not_filled": "not filled"}

OP_LABELS = {
    "contains": "contains",
    "word": "contains word",
    "not_contains": "does not contain",
    "regex": "matches regex",
    "not_regex": "does not match regex",
    "missing": "is missing",
    "not_missing": "is not missing",
    "eq": "is",
    "neq": "is not",
}
SLIDER_OP_LABELS = {"eq": "=", "lt": "<", "gt": ">", "lte": "≤", "gte": "≥", "missing": "is missing"}

TEXT_OPS = ("contains", "word", "not_contains", "regex", "not_regex", "missing", "not_missing")
ANY_TEXT_OPS = ("contains", "word", "not_contains")
# choice fields: a known value (is, is not) or a typed text (contains, does not contain, regex, not regex)
CHOICE_OPS = ("eq", "neq", "contains", "not_contains", "regex", "not_regex")
SLIDER_OPS = tuple(SLIDER_OP_LABELS)
# state fields (annotation state, text list state): a few fixed values, so only a known value
STATE_OPS = ("eq", "neq")
LIST_OPS = STATE_OPS
VALUELESS_OPS = ("missing", "not_missing")
NEGATIVE_OPS = ("not_contains", "not_regex", "neq", "missing")

SPAN_FIELDS = ("span_text", "span_reason", "span_category")
ANNOTATION_FIELDS = SPAN_FIELDS + ("annotator", "annotation_state", "slider", "list_item")
PART_PREFIX = "part:"
LIST_PREFIX = "list:"  # one field per text list, `list:<label>`; an annotation field

FIELD_LABELS = {
    "span_text": "Span text",
    "span_reason": "Span reason",
    "span_category": "Span category",
    "input_text": "Input text",
    "output": "Output",
    "any_text": "Any text",
    "setup": "Setup",
    "annotator": "Annotator",
    "annotation_state": "Annotation state",
    "slider": "Slider",
    "list_item": "List item",
    "split": "Split",
}
FIELD_OPS = {
    "span_text": TEXT_OPS,
    "span_reason": TEXT_OPS,
    "span_category": CHOICE_OPS,
    "input_text": TEXT_OPS,
    "output": TEXT_OPS,
    "any_text": ANY_TEXT_OPS,
    "setup": CHOICE_OPS,
    "annotator": CHOICE_OPS,
    "annotation_state": STATE_OPS,
    "slider": SLIDER_OPS,
    "list_item": TEXT_OPS,
    LIST_PREFIX: LIST_OPS,
    "split": CHOICE_OPS,
}


class QueryError(ValueError):
    """A condition that cannot be run (an invalid regex). The message is shown to the user."""


@dataclass
class Scope:
    dataset: str
    splits: list
    tables: Tables  # M6, joined over the campaigns in scope
    outputs: pd.DataFrame  # output index rows (dataset, split, setup_id, example_idx, output)
    inputs: dict  # (split, example_idx) -> {"text": str, "parts": {name: str}}
    campaigns: dict  # campaign_id -> metadata (mode, config: categories)
    annotator_names: dict = field(default_factory=dict)  # annotator value -> names text ops search
    example_label: str = "example"


# -----------------
# Helpers
# -----------------


def find_folded(text, needle):
    """`(start, end)` in `text` of the first case-insensitive hit of `needle`, or None.

    The search runs on the casefolded text, which can be longer than the original ("ﬁ" folds to "fi"), so the
    offsets are mapped back character by character.
    """
    needle = needle.casefold()
    if not needle:
        return None
    folded = []
    origin = []  # origin[i]: index in `text` of the character that folded position i comes from
    for index, char in enumerate(text):
        piece = char.casefold()
        folded.append(piece)
        origin.extend([index] * len(piece))
    hit = "".join(folded).find(needle)
    if hit < 0:
        return None
    return origin[hit], origin[hit + len(needle) - 1] + 1


def _text(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value)


def _list(value):
    return value if isinstance(value, list) else []


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(number) else number


def _base_field(name):
    """The name a field's ops are looked up by: `part:` and `list:` fields share theirs."""
    for prefix in (PART_PREFIX, LIST_PREFIX):
        if name.startswith(prefix):
            return prefix
    return name


def _is_annotation_field(name):
    return name in ANNOTATION_FIELDS or name.startswith(LIST_PREFIX)


def _list_field(label):
    states = [{"value": v, "label": LIST_STATE_LABELS[v]} for v in LIST_STATES]
    return _field(LIST_PREFIX + label, "state", label=f"List: {label}", options=states)


def _int_or_none(value):
    number = _number(value)
    return int(number) if number is not None and number == int(number) else None


def annotator_value(campaign_id, kind, key):
    """The annotator's value in options and conditions: `<campaign_id>/<key>`, or `<campaign_id>` for LLM."""
    return str(campaign_id) if kind == LLM else f"{campaign_id}/{key}"


def _category_names(campaigns):
    names = {}
    for campaign_id, metadata in (campaigns or {}).items():
        categories = ((metadata or {}).get("config") or {}).get("annotation_span_categories") or []
        names[campaign_id] = [
            c.get("name", str(i)) if isinstance(c, dict) else str(c) for i, c in enumerate(categories)
        ]
    return names


def _category_name(names, campaign_id, idx):
    idx = _int_or_none(idx)
    if idx is None:
        return ""
    known = names.get(campaign_id, [])
    return known[idx] if 0 <= idx < len(known) else str(idx)


def _config_list_labels(campaigns):
    """campaign_id -> the labels of the text lists in its config, in config order."""
    labels = {}
    for campaign_id, metadata in (campaigns or {}).items():
        lists = ((metadata or {}).get("config") or {}).get("text_lists") or []
        labels[campaign_id] = [t["label"] for t in lists if isinstance(t, dict) and isinstance(t.get("label"), str)]
    return labels


def _lists_of(record_lists, configured):
    """`{label: {"state", "items"}}` of one submission: every configured list, then any other list in the record.
    `items` are the item texts with text, in order."""
    lists = {label: {"state": "not_filled", "items": []} for label in configured}
    for text_list in _list(record_lists):
        if not isinstance(text_list, dict) or not isinstance(text_list.get("label"), str):
            continue
        items = [_text(item.get("text")) for item in _list(text_list.get("items")) if isinstance(item, dict)]
        items = [text for text in items if text.strip()]
        if items:
            state = "has_items"
        elif text_list.get("empty_confirmed") is True:
            state = "nothing_to_add"
        else:
            state = "not_filled"
        lists[text_list["label"]] = {"state": state, "items": items}
    return lists


def _field_texts(items):
    """The filled values of text fields or options (label and value)."""
    texts = []
    for item in _list(items):
        if isinstance(item, dict) and _text(item.get("value")).strip():
            texts.append(f"{_text(item.get('label'))} {_text(item.get('value'))}".strip())
    return texts


# -----------------
# Rows
# -----------------


def example_rows(scope, per="example"):
    """One row per `(split, example_idx)` that has outputs in scope, in split order and then by index.

    `per="unit"`: one row per submission instead (one annotator's record of one setup), with only that
    submission in `submissions` and only its setup's output in `outputs`; ordered like the examples, then by
    campaign, setup, annotator group.
    """
    if per not in ("example", "unit"):
        raise ValueError(f"Unknown row kind {per!r}")
    outputs = scope.outputs
    if outputs is None or outputs.empty:
        if per == "example":
            return []
        outputs = pd.DataFrame(columns=["dataset", "split", "setup_id", "example_idx", "output"])
    splits = [str(s) for s in scope.splits]
    outputs = outputs[
        (outputs["dataset"].astype(str) == str(scope.dataset)) & outputs["split"].astype(str).isin(splits)
    ]

    names = _category_names(scope.campaigns)
    list_labels = _config_list_labels(scope.campaigns)
    spans_by_unit = defaultdict(list)
    for span in scope.tables.spans.to_dict(orient="records"):
        unit = (span["campaign_id"], span["split"], span["setup_id"], span["example_idx"], span["annotator_group"])
        spans_by_unit[unit].append(
            {
                "category": _category_name(names, span["campaign_id"], span["category_idx"]),
                "text": _text(span["annotation_text"]),
                "reason": _text(span["annotation_reason"]),
                "start": _int_or_none(span["annotation_start"]),
            }
        )

    subs_by_example = defaultdict(list)
    submissions = scope.tables.submissions
    if not submissions.empty:
        submissions = submissions[submissions["dataset"].astype(str) == str(scope.dataset)]
    for sub in submissions.to_dict(orient="records"):
        unit = (sub["campaign_id"], sub["split"], sub["setup_id"], sub["example_idx"], sub["annotator_group"])
        subs_by_example[(str(sub["split"]), int(sub["example_idx"]))].append(
            {
                "campaign_id": sub["campaign_id"],
                "kind": sub["kind"],
                "setup_id": _text(sub["setup_id"]),
                "annotator_group": sub["annotator_group"],
                "annotator_key": _text(sub["annotator_key"]),
                "annotator": annotator_value(sub["campaign_id"], sub["kind"], _text(sub["annotator_key"])),
                "state": sub["state"],
                "sliders": _list(sub["sliders"]),
                "texts": _field_texts(sub["text_fields"]) + _field_texts(sub["options"]),
                "lists": (
                    {}
                    if sub["state"] == "skipped"
                    else _lists_of(sub.get("text_lists"), list_labels.get(sub["campaign_id"], []))
                ),
                "spans": spans_by_unit.get(unit, []),
            }
        )

    by_example = defaultdict(list)
    for out in outputs.to_dict(orient="records"):
        by_example[(str(out["split"]), int(out["example_idx"]))].append(
            {"setup_id": _text(out["setup_id"]), "text": _text(out.get("output"))}
        )

    def row(split, example_idx, outs, submissions):
        inputs = scope.inputs.get((split, example_idx)) or {}
        outs = sorted(outs, key=lambda o: o["setup_id"])
        return {
            "dataset": str(scope.dataset),
            "split": split,
            "example_idx": example_idx,
            "input_text": _text(inputs.get("text")),
            "parts": {str(k): _text(v) for k, v in (inputs.get("parts") or {}).items()},
            "outputs": outs,
            "setups": sorted({o["setup_id"] for o in outs if o["setup_id"]}),
            "submissions": submissions,
            "annotator_names": scope.annotator_names,
        }

    order = {split: i for i, split in enumerate(splits)}
    rows = []
    if per == "unit":
        keys = {k for k in subs_by_example if k[0] in order}
        for split, example_idx in sorted(keys, key=lambda k: (order[k[0]], k[1])):
            subs = subs_by_example[(split, example_idx)]
            for sub in sorted(subs, key=lambda u: (str(u["campaign_id"]), u["setup_id"], int(u["annotator_group"]))):
                outs = [o for o in by_example.get((split, example_idx), []) if o["setup_id"] == sub["setup_id"]]
                rows.append(row(split, example_idx, outs, [sub]))
        return rows

    for split, example_idx in sorted(by_example, key=lambda k: (order.get(k[0], len(order)), k[1])):
        rows.append(
            row(split, example_idx, by_example[(split, example_idx)], subs_by_example.get((split, example_idx), []))
        )
    return rows


# -----------------
# Schema
# -----------------


def _ops(names, labels=OP_LABELS):
    return [{"name": name, "label": labels[name]} for name in names]


def _field(name, kind, label=None, **extra):
    ops = SLIDER_OP_LABELS if kind == "number" else OP_LABELS
    spec = {"name": name, "label": label or FIELD_LABELS[name], "kind": kind}
    spec["ops"] = _ops(FIELD_OPS.get(_base_field(name), TEXT_OPS), ops)
    if name in SPAN_FIELDS:
        spec["span"] = True
    spec.update(extra)
    return spec


def schema(scope, rows=None):
    """The fields of this scope. Annotator options carry `value`, `campaign_id`, `key` and `kind`, no label."""
    rows = example_rows(scope) if rows is None else rows
    submissions = [sub for row in rows for sub in row["submissions"]]
    spans = [span for sub in submissions for span in sub["spans"]]

    part_names = []
    for row in rows:
        for name in row["parts"]:
            if name not in part_names:
                part_names.append(name)
    setups = sorted({setup for row in rows for setup in row["setups"]})
    categories = sorted({span["category"] for span in spans if span["category"]})
    slider_labels = sorted(
        {
            _text(slider.get("label"))
            for sub in submissions
            if sub["state"] != "skipped"
            for slider in sub["sliders"]
            if isinstance(slider, dict) and _text(slider.get("label")) and _number(slider.get("value")) is not None
        }
    )
    list_labels = []
    for sub in submissions:
        for label in sub["lists"]:
            if label not in list_labels:
                list_labels.append(label)
    annotators = {}
    for sub in submissions:
        annotators.setdefault(
            sub["annotator"],
            {
                "value": sub["annotator"],
                "campaign_id": sub["campaign_id"],
                "key": sub["annotator_key"],
                "annotator_group": _int_or_none(sub["annotator_group"]),
                "kind": sub["kind"],
            },
        )
    splits = [str(s) for s in scope.splits]

    def options(values):
        return [{"value": v, "label": v} for v in values]

    states = [{"value": v, "label": STATE_LABELS.get(v, v)} for v in STATES]

    fields = []
    if spans:
        fields.append(_field("span_text", "text"))
    if any(span["reason"].strip() for span in spans):
        fields.append(_field("span_reason", "text"))
    if spans:
        fields.append(_field("span_category", "choice", options=options(categories)))
    fields.append(_field("input_text", "text"))
    fields += [_field(PART_PREFIX + name, "text", label=f"Input part: {name}") for name in part_names]
    fields.append(_field("output", "text"))
    fields.append(_field("any_text", "text"))
    if len(setups) >= 2:
        fields.append(_field("setup", "choice", options=options(setups)))
    if submissions:
        fields.append(_field("annotator", "choice", options=sorted(annotators.values(), key=lambda a: a["value"])))
        fields.append(_field("annotation_state", "state", options=states))
    if slider_labels:
        fields.append(_field("slider", "number", labels=slider_labels))
    fields += [_list_field(label) for label in list_labels]
    if list_labels:
        fields.append(_field("list_item", "text"))
    if len(splits) >= 2:
        fields.append(_field("split", "choice", options=options(splits)))

    return {
        "fields": fields,
        "example_label": scope.example_label,
    }


def label_schema(field_names=()):
    """Field and operator labels only, for a page that shows match details but has no filter (the redo items of
    the annotation page). Same constants as `schema`; `field_names` adds the input parts it names."""
    states = [{"value": v, "label": STATE_LABELS.get(v, v)} for v in STATES]
    fields = [_field(name, "number" if name == "slider" else "text") for name in FIELD_LABELS]
    for field in fields:
        if field["name"] == "annotation_state":
            field.update(kind="state", options=states)
    for name in field_names:
        if name.startswith(PART_PREFIX) and _known_field(name):
            fields.append(_field(name, "text", label=f"Input part: {name[len(PART_PREFIX):]}"))
        elif name.startswith(LIST_PREFIX) and _known_field(name):
            fields.append(_list_field(name[len(LIST_PREFIX) :]))
    return {"fields": fields}


# -----------------
# Conditions
# -----------------


def _known_field(name):
    base = _base_field(name)
    if base != name:
        return len(name) > len(base)
    return name in FIELD_OPS


def normalize_span_group(value):
    try:
        return str(max(1, int(_text(value).strip())))
    except ValueError:
        return "1"


def normalize_conditions(conditions, schema=None):
    """The complete conditions with known fields and ops; with `schema`, only its fields and their ops."""
    allowed = None
    if schema is not None:
        allowed = {f["name"]: {op["name"] for op in f["ops"]} for f in schema.get("fields", [])}
    out = []
    for condition in conditions if isinstance(conditions, list) else []:
        if not isinstance(condition, dict):
            continue
        name = _text(condition.get("field")).strip()
        op = _text(condition.get("op")).strip()
        slider_label = _text(condition.get("sliderLabel") or condition.get("slider_label")).strip()
        if name.startswith("slider:"):
            name, slider_label = "slider", name.partition(":")[2].strip()
        if not _known_field(name):
            continue
        ops = allowed.get(name) if allowed is not None else set(FIELD_OPS.get(_base_field(name), TEXT_OPS))
        if not ops or op not in ops:
            continue
        value = condition.get("value")
        value = "" if value is None else value
        if op not in VALUELESS_OPS and _text(value).strip() == "":
            continue
        normalized = {"field": name, "op": op, "value": _text(value)}
        if name == "slider":
            if not slider_label:
                continue
            normalized["sliderLabel"] = slider_label
        if name in SPAN_FIELDS:
            normalized["spanGroup"] = normalize_span_group(condition.get("spanGroup") or condition.get("span_group"))
        out.append(normalized)
    return out


# -----------------
# Matching
# -----------------


class _Matcher:
    def __init__(self):
        self.regexes = {}

    def regex(self, pattern):
        if pattern not in self.regexes:
            try:
                self.regexes[pattern] = re.compile(pattern, re.IGNORECASE)
            except re.error as exc:
                raise QueryError(f"Invalid regex {pattern!r}: {exc}") from exc
        return self.regexes[pattern]

    def word(self, query):
        """The pattern of a whole word or phrase (no letter or digit right before or after), or None when empty."""
        query = _text(query).strip()
        if not query:
            return None
        return self.regex(r"(?<!\w)" + re.escape(query) + r"(?!\w)")

    def hits(self, value, op, query):
        """`(start, end)` of every hit in one text (contains, word, regex)."""
        text = _text(value)
        if op == "regex":
            return [m.span() for m in self.regex(_text(query)).finditer(text) if m.end() > m.start()]
        if op == "word":
            regex = self.word(query)
            return [m.span() for m in regex.finditer(text)] if regex else []
        if op == "contains":
            found, rest, offset = [], text, 0
            while True:
                hit = find_folded(rest, _text(query))
                if not hit:
                    return found
                found.append((offset + hit[0], offset + hit[1]))
                rest, offset = rest[hit[1] :], offset + hit[1]
        return []

    def text(self, values, op, query):
        """Whether the texts match (a list: any for positive ops, all for negative ops)."""
        texts = [_text(v) for v in (values if isinstance(values, list) else [values])]
        present = [t for t in texts if t.strip()]
        if op == "missing":
            return not present
        if op == "not_missing":
            return bool(present)
        if op == "regex":
            regex = self.regex(_text(query))
            return any(regex.search(t) for t in present)
        if op == "not_regex":
            regex = self.regex(_text(query))
            return not any(regex.search(t) for t in present)
        if op == "word":
            regex = self.word(query)
            return regex is not None and any(regex.search(t) for t in present)
        needle = _text(query).casefold()
        folded = [t.casefold() for t in texts]
        if op == "contains":
            return any(needle in t for t in folded)
        if op == "not_contains":
            return all(needle not in t for t in folded)
        if op == "eq":
            return any(t == needle for t in folded)
        if op == "neq":
            return all(t != needle for t in folded)
        return False

    def matched_text(self, value, op, query):
        text = _text(value)
        if not text.strip() or op in NEGATIVE_OPS or op == "not_missing":
            return ""
        if op == "contains":
            found = find_folded(text, _text(query))
            return text[found[0] : found[1]] if found else ""
        if op == "eq":
            return text if text.casefold() == _text(query).casefold() else ""
        if op in ("regex", "word"):
            match = (self.regex(_text(query)) if op == "regex" else self.word(query)).search(text)
            return match.group(0) if match else ""
        return ""

    def annotator(self, sub, names, op, query):
        """Value equality on is / is not; typed text over the names the viewer sees (`Scope.annotator_names`)."""
        visible = list(names.get(sub["annotator"], []))
        if op in ("eq", "neq"):
            same = _text(query).casefold() == sub["annotator"].casefold() or self.text(visible, "eq", query)
            return same if op == "eq" else not same
        if not visible:
            return op in NEGATIVE_OPS
        return self.text(visible, op, query)

    def slider(self, sub, condition):
        """The matching slider of one submission ({label, value}), or None."""
        label = condition["sliderLabel"]
        if sub["state"] == "skipped":
            return {"label": label, "value": ""} if condition["op"] == "missing" else None
        sliders = [s for s in sub["sliders"] if isinstance(s, dict) and _text(s.get("label")) == label]
        values = [(s, _number(s.get("value"))) for s in sliders]
        if condition["op"] == "missing":
            if not values or any(v is None for _, v in values):
                return {"label": label, "value": ""}
            return None
        target = _number(condition["value"])
        if target is None:
            return None
        compare = {
            "eq": lambda v: v == target,
            "lt": lambda v: v < target,
            "gt": lambda v: v > target,
            "lte": lambda v: v <= target,
            "gte": lambda v: v >= target,
        }[condition["op"]]
        for slider, v in values:
            if v is not None and compare(v):
                return {"label": label, "value": slider.get("value")}
        return None


def _detail(condition, target, sub=None, matched_text="", **extra):
    detail = {
        "field": condition["field"],
        "op": condition["op"],
        "value": condition.get("value", ""),
        "target": target,
        "matched_text": matched_text or "",
    }
    for key in ("spanGroup", "sliderLabel"):
        if condition.get(key):
            detail[key] = condition[key]
    if sub is not None:
        detail["setup_id"] = sub["setup_id"]
        detail["annotator"] = {
            "campaign_id": sub["campaign_id"],
            "key": sub["annotator_key"],
            "annotator_group": _int_or_none(sub["annotator_group"]),
        }
    detail.update(extra)
    return detail


def _span_value(span, name):
    return {"span_text": span["text"], "span_reason": span["reason"], "span_category": span["category"]}[name]


def _span_detail(m, condition, sub, span):
    matched = m.matched_text(_span_value(span, condition["field"]), condition["op"], condition["value"])
    return _detail(
        condition,
        "span",
        sub,
        matched,
        span_text=span["text"],
        category=span["category"],
        reason=span["reason"],
        start=span["start"],
    )


def _submission_details(m, row, sub, conditions):
    """Details of one submission matching all conditions (span groups each on one span), or None."""
    details = []
    groups = defaultdict(list)
    for condition in conditions:
        if condition["field"] in SPAN_FIELDS:
            groups[condition["spanGroup"]].append(condition)
    for group in groups.values():
        hits = [
            span
            for span in sub["spans"]
            if all(m.text(_span_value(span, c["field"]), c["op"], c["value"]) for c in group)
        ]
        if not hits:
            return None
        details += [_span_detail(m, c, sub, span) for span in hits for c in group]

    for condition in conditions:
        name, op, value = condition["field"], condition["op"], condition["value"]
        if name in SPAN_FIELDS:
            continue
        if name == "setup":
            if not m.text(sub["setup_id"], op, value):
                return None
            details.append(_detail(condition, "setup", sub, m.matched_text(sub["setup_id"], op, value)))
        elif name == "annotation_state":
            if not m.text(sub["state"], op, value):
                return None
            details.append(_detail(condition, "annotation", sub, m.matched_text(sub["state"], op, value)))
        elif name == "annotator":
            if not m.annotator(sub, row["annotator_names"], op, value):
                return None
            details.append(_detail(condition, "annotation", sub))
        elif name == "slider":
            slider = m.slider(sub, condition)
            if slider is None:
                return None
            details.append(
                _detail(condition, "slider", sub, slider_label=slider["label"], slider_value=slider["value"])
            )
        elif name.startswith(LIST_PREFIX):
            # a skipped annotation, or one of a campaign without this list, never matches
            text_list = sub["lists"].get(name[len(LIST_PREFIX) :])
            if text_list is None or not m.text(text_list["state"], op, value):
                return None
            details.append(_detail(condition, "annotation", sub, list=name[len(LIST_PREFIX) :]))
        elif name == "list_item":
            found = _list_item_details(m, sub, condition)
            if found is None:
                return None
            details += found
    return details


def _list_items(sub):
    """`(list label, item number from 1, text)` of every list item of one submission."""
    return [
        (label, n, text) for label, text_list in sub["lists"].items() for n, text in enumerate(text_list["items"], 1)
    ]


def _list_item_details(m, sub, condition):
    """The "List item" details of one submission (one per matching item), or None. Skipped ones never match."""
    op, value = condition["op"], condition["value"]
    if not sub["lists"]:
        return None
    items = _list_items(sub)
    if not m.text([text for _, _, text in items], op, value):
        return None
    if op in NEGATIVE_OPS:
        return [_detail(condition, "annotation", sub)]
    return [
        _detail(condition, "list_item", sub, m.matched_text(text, op, value), list=label, item=n)
        for label, n, text in items
        if m.text(text, op, value)
    ]


def _blocks(row):
    """The text blocks of one row for "Any text": (target, text, extra, submission)."""
    blocks = [("input", row["input_text"], {}, None)]
    blocks += [("part", text, {"part": name}, None) for name, text in row["parts"].items()]
    blocks += [("output", out["text"], {"setup_id": out["setup_id"]}, None) for out in row["outputs"]]
    for sub in row["submissions"]:
        for span in sub["spans"]:
            extra = {"span_text": span["text"], "category": span["category"], "start": span["start"]}
            blocks.append(("span", span["text"], extra, sub))
            blocks.append(("span", span["reason"], {**extra, "reason": span["reason"]}, sub))
        blocks += [("annotation", text, {}, sub) for text in sub["texts"]]
        blocks += [("list_item", text, {"list": label, "item": n}, sub) for label, n, text in _list_items(sub)]
    return blocks


def _any_text_details(m, row, blocks, condition):
    """The "Any text" details of one row, each hit listed once.

    A hit inside a part is not listed again for the whole input; a span whose text and reason both match is listed
    once; an output is listed only when it has a hit that no matching span of that output covers.
    """
    op, value = condition["op"], condition["value"]
    in_part = any(target == "part" and m.text(text, op, value) for target, text, _, _ in blocks)
    details, seen_spans, covered = [], set(), {}
    for target, text, extra, sub in blocks:
        if target == "input" and in_part or not m.text(text, op, value):
            continue
        if target == "span":
            key = (sub["campaign_id"], sub["annotator_key"], sub["annotator_group"], sub["setup_id"], extra["start"])
            if key in seen_spans:
                continue
            seen_spans.add(key)
            start = _int_or_none(extra["start"])
            if "reason" not in extra and start is not None:
                covered.setdefault(sub["setup_id"], []).append((start, start + len(text)))
        detail = _detail(condition, target, sub, m.matched_text(text, op, value))
        detail.update(extra)
        details.append(detail)

    def uncovered(detail):
        out = next((o for o in row["outputs"] if o["setup_id"] == detail["setup_id"]), None)
        spans = covered.get(detail["setup_id"], [])
        hits = m.hits(out["text"], op, value) if out else []
        return not hits or any(not any(s <= a and b <= e for s, e in spans) for a, b in hits)

    return [d for d in details if d["target"] != "output" or uncovered(d)]


def _row_condition_details(m, row, condition):
    """Details of one example-level condition, or None. Annotation fields look at any submission."""
    name, op, value = condition["field"], condition["op"], condition["value"]

    if _is_annotation_field(name):
        details = []
        for sub in row["submissions"]:
            found = _submission_details(m, row, sub, [condition])
            if found is not None:
                details += found or [_detail(condition, "annotation", sub)]
        return details or None

    if name == "setup":
        if not m.text(row["setups"], op, value):
            return None
        if op in NEGATIVE_OPS:
            return [_detail(condition, "setup")]
        hits = [s for s in row["setups"] if m.text(s, op, value)]
        return [_detail(condition, "setup", None, m.matched_text(s, op, value), setup_id=s) for s in hits]

    if name == "split":
        if not m.text(row["split"], op, value):
            return None
        return [_detail(condition, "example", None, m.matched_text(row["split"], op, value))]

    if name == "input_text" or name.startswith(PART_PREFIX):
        if name == "input_text":
            text, target, extra = row["input_text"], "input", {}
        else:
            part = name[len(PART_PREFIX) :]
            text, target, extra = row["parts"].get(part, ""), "part", {"part": part}
        if not m.text(text, op, value):
            return None
        return [_detail(condition, target, None, m.matched_text(text, op, value), **extra)]

    if name == "output":
        details = [
            _detail(condition, "output", None, m.matched_text(out["text"], op, value), setup_id=out["setup_id"])
            for out in row["outputs"]
            if m.text(out["text"], op, value)
        ]
        return details or None

    if name == "any_text":
        blocks = _blocks(row)
        if not m.text([text for _, text, _, _ in blocks], op, value):
            return None
        if op in NEGATIVE_OPS:
            return [_detail(condition, "example")]
        return _any_text_details(m, row, blocks, condition)

    return None


def match_row(row, conditions, mode=ALL, matcher=None):
    """The match details of one row, or None when it does not match. `conditions` are normalized.

    Match all: the annotation conditions (span fields, annotator, state, slider, and setup when one of these
    is present) must hold in one submission, the others on the example. Match any: one condition is enough.
    """
    m = matcher or _Matcher()
    if not conditions:
        return []

    if mode == ANY:
        details = []
        for condition in conditions:
            details += _row_condition_details(m, row, condition) or []
        return details or None

    scoped = any(_is_annotation_field(c["field"]) for c in conditions)
    annotation_conditions = [
        c for c in conditions if _is_annotation_field(c["field"]) or (scoped and c["field"] == "setup")
    ]
    example_conditions = [c for c in conditions if c not in annotation_conditions]

    details = []
    if annotation_conditions:
        for sub in row["submissions"]:
            found = _submission_details(m, row, sub, annotation_conditions)
            if found is not None:
                details += found or [_detail({"field": "annotation", "op": "match", "value": ""}, "annotation", sub)]
        if not details:
            return None

    for condition in example_conditions:
        found = _row_condition_details(m, row, condition)
        if found is None:
            return None
        details += found
    return details


def run(scope, conditions, mode=ALL, per="example"):
    """The matching rows of the scope and their count. No conditions: every row, with no matches.

    `per="unit"`: one result per submission, with its `submission` (`campaign_id`, `setup_id`, `annotator_group`,
    `annotator_key`, `kind`, `state`; keys only).
    """
    if mode not in MODES:
        mode = ALL
    rows = example_rows(scope, per=per)
    # not against the schema: a condition on a field without data in scope matches nothing instead of vanishing
    conditions = normalize_conditions(conditions)
    m = _Matcher()
    for condition in conditions:
        if condition["op"] in ("regex", "not_regex"):
            m.regex(condition["value"])

    result = []
    for row in rows:
        matches = match_row(row, conditions, mode, m)
        if matches is None:
            continue
        found = {"split": row["split"], "example_idx": row["example_idx"], "matches": matches}
        if per == "unit":
            sub = row["submissions"][0]
            keys = ("campaign_id", "setup_id", "annotator_group", "annotator_key", "kind", "state")
            found["submission"] = {key: sub[key] for key in keys}
        result.append(found)
    return {"rows": result, "count": len(result)}
