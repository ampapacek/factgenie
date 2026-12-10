#!/usr/bin/env python3
"""
The campaign config in one place: which keys a campaign config of each mode has, how they are checked, and their
defaults.

Stored configs (`metadata.json`, the YAML files in `factgenie/config/`) use snake_case; only the web form sends
camelCase, and `from_form` is the one place that translates it.

- `from_form(payload, mode, base=None, warnings=None)`: a form payload laid over a loaded YAML config.
- `normalize(config, mode, warnings=None)`: a stored-spelling config (YAML file, CLI, edit dialog).
- `complete(config, mode)`: fills defaults on load; never raises.
- `llm_subset(config)`: the part of a crowdsourcing config an LLM evaluation campaign can use.
- `dataset_rendering(dataset_config, warnings=None)`: the rendering keys of a `datasets.yml` entry.
- `preset_code(preset)`, `preset_problems(category, codes)`: reason presets of a category and the codes on a span.
- `llm_asks_presets(config)`, `clean_llm_codes(category, codes)`: whether an LLM judge is asked for preset codes, and
  the codes a judge returned for one span, cleaned.
- `list_answer_code(group, option)`, `campaign_codes(config)`: the code of a text list answer; every code of a campaign.
- `analyze_tab_problems(config)`: what is wrong with the extra Analyze tabs of a config (also run by `normalize`).
- `judge_config(config, group)`, `judge_key(group)`, `judge_label(config, group, fallback)`: one judge (model) of an LLM evaluation
  campaign.

`from_form` and `normalize` collect every problem and raise one `ConfigError`. Unknown keys are not problems: they
are kept (or ignored, for a form key) and reported as "<path>: unknown key" in the optional `warnings` list.
"""
import copy
import math
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

CROWDSOURCING = "crowdsourcing"
LLM_EVAL = "llm_eval"
LLM_GEN = "llm_gen"
MODES = (CROWDSOURCING, LLM_EVAL, LLM_GEN)

C = (CROWDSOURCING,)
E = (LLM_EVAL,)
CE = (CROWDSOURCING, LLM_EVAL)
EG = (LLM_EVAL, LLM_GEN)

# Switch: when True, an unknown key is a problem (`ConfigError`) instead of a warning.
UNKNOWN_KEY_IS_ERROR = False

# Form keys the browser sends that no server code reads.
IGNORED_FORM_KEYS = {"purpose"}

SORT_ORDERS = ("shuffle-all", "sort-example-ids-shuffle-setups", "sort-example-ids-keep-setups", "keep-all")
BATCH_ORDERS = ("random", "sequential")
SAVE_MODES = ("batch", "per_example")
SERVICES = ("local", "prolific", "mturk")
GRANULARITIES = ("words", "chars")
OUTPUT_FORMATS = ("plain", "markdown")
CITATION_DISPLAYS = ("superscript", "none")
ANNOTATION_VIEWS = ("rendered", "raw")
VIEW_SWITCHES = ("off", "readonly", "full")


class _Required:
    def __repr__(self):
        return "REQUIRED"


class _Absent:
    def __repr__(self):
        return "ABSENT"


REQUIRED = _Required()  # no default: the key must be given
ABSENT = _Absent()  # no default: the key may be missing and is not filled


class ByMode(dict):
    """A default that depends on the mode."""


class ConfigError(ValueError):
    """A campaign config that is not valid. `problems` lists each problem as "<path>: <message>"."""

    def __init__(self, problems):
        self.problems = list(problems)
        n = len(self.problems)
        lines = [f"Campaign config is not valid ({n} problem{'' if n == 1 else 's'}):"]
        lines += [f"- {p}" for p in self.problems]
        super().__init__("\n".join(lines))


class _Report:
    def __init__(self, mode):
        self.mode = mode
        self.problems = []
        self.warnings = []

    def problem(self, path, message):
        self.problems.append(f"{path}: {message}")

    def unknown_key(self, path):
        # The one place that decides what an unknown key is.
        (self.problems if UNKNOWN_KEY_IS_ERROR else self.warnings).append(f"{path}: unknown key")

    def finish(self, warnings):
        if warnings is not None:
            warnings.extend(self.warnings)
        if self.problems:
            raise ConfigError(self.problems)


# -----------------
# Checks: each takes (value, path, report) and returns the value to store.
# -----------------


def _is_number(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(value)
    if isinstance(value, str):
        try:
            return math.isfinite(float(value))
        except ValueError:
            return False
    return False


def _text_or_null(value, path, report):
    if value is not None and not isinstance(value, str):
        report.problem(path, "must be a string or null")
    return value


def _non_empty_string(value, path, report):
    if not isinstance(value, str) or not value.strip():
        report.problem(path, "must be a non-empty string")
    return value


def _positive_int(value, path, report):
    if isinstance(value, bool) or not isinstance(value, int):
        report.problem(path, "must be an integer")
    elif value < 1:
        report.problem(path, f"must be at least 1 ({value})")
    return value


def _bool(value, path, report):
    if not isinstance(value, bool):
        report.problem(path, "must be true or false")
    return value


def _one_of(values):
    def check(value, path, report):
        if value not in values:
            report.problem(path, f"must be one of {', '.join(values)} ({value!r})")
        return value

    return check


def _one_of_or_null(values):
    def check(value, path, report):
        if value is not None and value not in values:
            report.problem(path, f"must be one of {', '.join(values)} or null ({value!r})")
        return value

    return check


def _free_dict(value, path, report):
    if not isinstance(value, dict):
        report.problem(path, "must be a mapping")
    return value


def _list_of(check_item):
    def check(value, path, report):
        if not isinstance(value, list):
            report.problem(path, "must be a list")
            return value
        return [check_item(item, f"{path}[{i}]", report) for i, item in enumerate(value)]

    return check


def _element(fields, check_whole=None):
    """A mapping with known fields; `fields` maps a field name to (check, required)."""

    def check(value, path, report):
        if not isinstance(value, dict):
            report.problem(path, "must be a mapping")
            return value
        out = dict(value)
        for name, (field_check, required) in fields.items():
            if name in out:
                out[name] = field_check(out[name], f"{path}.{name}", report)
            elif required:
                report.problem(f"{path}.{name}", "required")
        for name in out:
            if name not in fields:
                report.unknown_key(f"{path}.{name}")
        if check_whole is not None:
            check_whole(out, path, report)
        return out

    return check


def _string(value, path, report):
    if not isinstance(value, str):
        report.problem(path, "must be a string")
    return value


def _number(value, path, report):
    if not _is_number(value):
        report.problem(path, "must be a number")
    return value


def _string_list(value, path, report):
    return _list_of(_string)(value, path, report)


_CONTEXT_SOURCE = _element(
    {"field": (_non_empty_string, True), "setup_id": (_non_empty_string, True), "description": (_string, False)}
)


def _slider_range(slider, path, report):
    lo, hi, step = slider.get("min"), slider.get("max"), slider.get("step")
    if _is_number(lo) and _is_number(hi) and float(lo) >= float(hi):
        report.problem(path, f"min must be below max ({lo} >= {hi})")
    if _is_number(step) and float(step) <= 0:
        report.problem(path, f"step must be above 0 ({step})")


def _identifier(value, path, report):
    if not isinstance(value, str) or not value.isidentifier():
        report.problem(path, f"must be an identifier ({value!r})")
    return value


def _code(value, path, report):
    """A code: any non-empty text without a line break, stored trimmed; codes are compared exactly."""
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
        report.problem(path, f"must be a non-empty string without a line break ({value!r})")
        return value
    return value.strip()


_preset = _element({"label": (_non_empty_string, True), "code": (_code, False), "group": (_identifier, False)})


def _reason_presets(value, path, report):
    value = _list_of(_preset)(value, path, report)
    if isinstance(value, list):
        seen = {}
        for i, preset in enumerate(value):
            if not isinstance(preset, dict):
                continue
            code = preset_code(preset)
            if isinstance(code, str) and code in seen:
                report.problem(f"{path}[{i}]", f"code {code!r} is already used by {path}[{seen[code]}]")
            seen.setdefault(code, i)
        _same_names([p.get("label") for p in value if isinstance(p, dict)], path, "presets", report)
    return value


def preset_code(preset):
    """The code a record stores for this preset: `code`, else `label`."""
    return preset.get("code") or preset.get("label")


def preset_problems(category, codes):
    """
    Problems of a span's `reason_presets` against its category, as "<message>" strings: not a list of strings; a code
    twice; a code the category does not list; two codes of one group. Empty when fine.
    """
    if not isinstance(codes, list) or not all(isinstance(code, str) for code in codes):
        return ["must be a list of strings"]
    presets = (category or {}).get("reason_presets") if isinstance(category, dict) else None
    groups = {}
    for preset in presets if isinstance(presets, list) else []:
        if isinstance(preset, dict):
            groups[preset_code(preset)] = preset.get("group")

    problems, seen, group_of_code = [], set(), {}
    for code in codes:
        if code in seen:
            problems.append(f"code {code!r} is given twice")
            continue
        seen.add(code)
        if code not in groups:
            problems.append(f"code {code!r} is not a preset of the category")
            continue
        group = groups[code]
        if group is None:
            continue
        if group in group_of_code:
            problems.append(f"codes {group_of_code[group]!r} and {code!r} are both in group {group!r}")
        else:
            group_of_code[group] = code
    return problems


def _llm_with_reason(config):
    extra_args = config.get("extra_args")
    return (extra_args if isinstance(extra_args, dict) else {}).get("with_reason", True) is not False


def _categories_with_presets(config):
    categories = config.get("annotation_span_categories")
    for i, category in enumerate(categories if isinstance(categories, list) else []):
        if isinstance(category, dict) and category.get("reason_presets"):
            yield i


def llm_asks_presets(config):
    """Whether the judges of an LLM evaluation campaign are asked for preset codes: reasons are asked
    (`extra_args.with_reason`, default true) and some span category has reason presets."""
    return isinstance(config, dict) and _llm_with_reason(config) and any(True for _ in _categories_with_presets(config))


def clean_llm_codes(category, codes):
    """
    The preset codes an LLM judge returned for one span of `category`, cleaned. Returns (kept, problems): `kept` holds
    the known codes in the category's preset order; `problems` says, as "<message>" strings, what was dropped. Not a
    list, non-string items, codes the category does not list and every code of a group with two different codes are
    dropped; empty strings and repeats are dropped silently.
    """
    if not isinstance(codes, list):
        return [], ["not a list"]
    problems, given = [], []
    for code in codes:
        if not isinstance(code, str):
            problems.append(f"{code!r} is not a string")
            continue
        code = code.strip()
        if code and code not in given:
            given.append(code)
    if not given:
        return [], problems

    presets = (category or {}).get("reason_presets") if isinstance(category, dict) else None
    presets = [p for p in presets if isinstance(p, dict)] if isinstance(presets, list) else []
    if not presets:
        return [], problems + ["the category has no presets"]
    group_of = {preset_code(p): p.get("group") for p in presets}

    known = []
    for code in given:
        if code in group_of:
            known.append(code)
        else:
            problems.append(f"code {code!r} is not a preset of the category")
    by_group = {}
    for code in known:
        if group_of[code] is not None:
            by_group.setdefault(group_of[code], []).append(code)
    dropped = set()
    for group, group_codes in by_group.items():
        if len(group_codes) > 1:
            dropped.update(group_codes)
            names = ", ".join(repr(c) for c in group_codes[:-1]) + f" and {group_codes[-1]!r}"
            word = "both" if len(group_codes) == 2 else "all"
            problems.append(f"codes {names} are {word} in group {group!r}; {word} dropped")
    kept = [preset_code(p) for p in presets if preset_code(p) in known and preset_code(p) not in dropped]
    return kept, problems


def _presets_without_reason(config, report):
    """A category with presets in a campaign that does not ask for reasons: the presets are not shown (crowdsourcing)
    or not asked from the judges (LLM evaluation)."""
    if report.mode == CROWDSOURCING:
        if config.get("annotate_reason") is True:
            return
        message = "not shown, because annotate_reason is false"
    elif report.mode == LLM_EVAL:
        if _llm_with_reason(config):
            return
        message = "not asked, because extra_args.with_reason is false"
    else:
        return
    for i in _categories_with_presets(config):
        report.warnings.append(f"annotation_span_categories[{i}].reason_presets: {message}")


def _skip(value, path, report):
    out = _element({"label": (_non_empty_string, False), "reason": (_bool, False), "reason_label": (_string, False)})(
        value, path, report
    )
    if isinstance(out, dict):
        out.setdefault("label", "Skip this example")
        out.setdefault("reason", False)
    return out


# The fields of a category that an LLM evaluation campaign uses.
LLM_CATEGORY_FIELDS = ("name", "color", "description", "reason_presets")

CATEGORY_FIELDS = {
    "name": (_non_empty_string, True),
    "color": (_non_empty_string, True),
    "description": (_text_or_null, False),
    "reason_presets": (_reason_presets, False),
}

_category = _element(CATEGORY_FIELDS)
_option = _element({"label": (_string, True), "values": (_string_list, True)})
_slider = _element(
    {"label": (_string, True), "min": (_number, True), "max": (_number, True), "step": (_number, True)},
    check_whole=_slider_range,
)


TEXT_LIST_EMPTY_LABEL = "Nothing to add"


def _positive_int_or_null(value, path, report):
    return value if value is None else _positive_int(value, path, report)


def _duplicates(labels, path, what, report):
    seen = set()
    for label in labels:
        if isinstance(label, str) and label in seen:
            report.problem(path, f"{what} {label!r} is used twice")
        seen.add(label)


def _same_names(names, path, plural, report):
    """One problem per name that two or more entries (`plural`, e.g. "categories") share."""
    seen, reported = set(), set()
    for name in names:
        if isinstance(name, str) and name in seen and name not in reported:
            report.problem(path, f"two {plural} are named {name!r}")
            reported.add(name)
        seen.add(name)


def _code_or_null(value, path, report):
    return value if value is None else _code(value, path, report)


def _list_option(value, path, report):
    """An option of a choice group: a label, or {label, code}."""
    if isinstance(value, str):
        value = {"label": value}
    out = _element({"label": (_non_empty_string, True), "code": (_code_or_null, False)})(value, path, report)
    if isinstance(out, dict):
        out.setdefault("code", None)
    return out


def list_answer_code(group, option):
    """The code a list item carries when this answer is chosen: the option's `code`, else "<group label>=<option label>".
    `group` is a choice group (or its label), `option` one of its options (a mapping or a label)."""
    group_label = group.get("label") if isinstance(group, dict) else group
    if isinstance(option, dict):
        if option.get("code"):
            return option["code"]
        option = option.get("label")
    return f"{group_label}={option}"


def _dicts(value):
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def campaign_codes(config):
    """Every code an item of the campaign can carry: the preset codes of every span category and the answer codes of
    every choice group of every text list (the default code where an answer has none)."""
    config = config if isinstance(config, dict) else {}
    codes = set()
    for category in _dicts(config.get("annotation_span_categories")):
        codes.update(preset_code(p) for p in _dicts(category.get("reason_presets")) if preset_code(p))
    for text_list in _dicts(config.get("text_lists")):
        for group in _dicts(text_list.get("choice_groups")):
            options = group.get("options") if isinstance(group.get("options"), list) else []
            codes.update(list_answer_code(group, o) for o in options if isinstance(o, (dict, str)))
    return codes


def _choice_group(value, path, report):
    out = _element(
        {
            "label": (_non_empty_string, True),
            "multiple": (_bool, False),
            "required": (_bool, False),
            "default_values": (_string_list, False),
            "options": (_list_of(_list_option), True),
        }
    )(value, path, report)
    if not isinstance(out, dict):
        return out
    for key, default in (("multiple", False), ("required", False), ("default_values", [])):
        out.setdefault(key, default)
    options = out.get("options") if isinstance(out.get("options"), list) else []
    labels = [o.get("label") for o in options if isinstance(o, dict)]
    defaults = out["default_values"] if isinstance(out["default_values"], list) else []
    if "options" in out and not options:
        report.problem(f"{path}.options", "needs at least one option")
    _duplicates(labels, f"{path}.options", "option label", report)
    _duplicates(defaults, f"{path}.default_values", "default", report)
    for value in defaults:
        if isinstance(value, str) and value not in labels:
            report.problem(f"{path}.default_values", f"{value!r} is not an option label")
    if out["multiple"] is False and len(defaults) > 1:
        report.problem(f"{path}.default_values", "a single-select group has at most one default")
    return out


def _text_list(value, path, report):
    out = _element(
        {
            "label": (_non_empty_string, True),
            "description": (_string, False),
            "placeholder": (_string, False),
            "max_items": (_positive_int_or_null, False),
            "required": (_bool, False),
            "empty_confirmation": (_bool, False),
            "empty_label": (_non_empty_string, False),
            "choice_groups": (_list_of(_choice_group), False),
        }
    )(value, path, report)
    if not isinstance(out, dict):
        return out
    defaults = (
        ("description", ""),
        ("placeholder", ""),
        ("max_items", None),
        ("required", False),
        ("empty_confirmation", False),
        ("empty_label", TEXT_LIST_EMPTY_LABEL),
        ("choice_groups", []),
    )
    for key, default in defaults:
        out.setdefault(key, copy.deepcopy(default))
    if out["required"] is True and out["empty_confirmation"] is not True:
        report.problem(path, "a required list needs empty_confirmation")
    groups = out["choice_groups"] if isinstance(out["choice_groups"], list) else []
    _duplicates([g.get("label") for g in groups if isinstance(g, dict)], f"{path}.choice_groups", "label", report)
    return out


def _text_lists(value, path, report):
    """
    Lists the annotator fills below the output, one item per row, each item with optional choice groups:
    [{label, description, placeholder, max_items, required, empty_confirmation, empty_label,
      choice_groups: [{label, multiple, required, default_values, options: [{label, code}]}]}].
    """
    value = _list_of(_text_list)(value, path, report)
    if isinstance(value, list):
        _duplicates([t.get("label") for t in value if isinstance(t, dict)], path, "list label", report)
    return value


def _categories(value, path, report):
    value = _list_of(_category)(value, path, report)
    if report.mode == LLM_EVAL and isinstance(value, list) and not value:
        report.problem(path, "needs at least one category")
    if isinstance(value, list):
        _same_names([c.get("name") for c in value if isinstance(c, dict)], path, "categories", report)
    return value


# The extra answers of a form, by the key that holds them and the name of one.
EXTRA_FIELD_KINDS = (("flags", "flags"), ("text_fields", "text fields"), ("options", "options"), ("sliders", "sliders"))


def _extra_fields_problems(config, report):
    """A crowdsourcing form needs something to fill in; the labels of one kind of extra field are the keys of its
    results, so they must differ."""
    for key, plural in EXTRA_FIELD_KINDS:
        items = config.get(key)
        if isinstance(items, list):
            labels = [i.get("label") if isinstance(i, dict) else i for i in items]
            _same_names(labels, key, plural, report)
    if report.mode == CROWDSOURCING:
        keys = ("annotation_span_categories", "text_lists") + tuple(key for key, _ in EXTRA_FIELD_KINDS)
        if not any(config.get(key) for key in keys) and all(isinstance(config.get(key), list) for key in keys):
            report.problem(
                "annotation_span_categories",
                "needs at least one category (or, instead, a flag, option, slider, text field or text list)",
            )


# The types of an extra Analyze tab (`analyze_tabs.TYPES` computes each).
ANALYZE_TAB_TYPES = ("buckets",)

_bucket = _element(
    {
        "label": (_non_empty_string, True),
        "short": (_string, False),
        "description": (_string, False),
        "all_of": (_list_of(_code), False),
        "any_of": (_list_of(_code), False),
    }
)
_analyze_tab = _element(
    {
        "title": (_non_empty_string, True),
        "type": (_non_empty_string, True),
        "categories": (_string_list, False),
        "lists": (_string_list, False),
        "buckets": (_list_of(_bucket), True),
        "unclassified": (_non_empty_string, False),
    }
)
_analyze_tabs = _list_of(_analyze_tab)


def analyze_tab_problems(config):
    """
    Problems of the `analyze_tabs` of a config against the rest of it, as "<path>: <message>": an unknown type, a
    category or list the campaign does not have, a duplicate title or bucket label, a tab without buckets, a bucket
    without rules, a code that no preset and no list answer of the campaign has. A tab list of the wrong shape (as a
    hand-edited `metadata.json` may have) gives only its shape problems. Empty when fine; never raises.
    """
    config = config if isinstance(config, dict) else {}
    report = _Report(None)
    if config.get("analyze_tabs") is None:
        return []
    tabs = _analyze_tabs(config["analyze_tabs"], "analyze_tabs", report)
    if report.problems:
        return report.problems
    codes = campaign_codes(config)
    categories = {c.get("name") for c in _dicts(config.get("annotation_span_categories"))}
    lists = {t.get("label") for t in _dicts(config.get("text_lists"))}
    _duplicates([t.get("title") for t in _dicts(tabs)], "analyze_tabs", "title", report)
    for i, tab in enumerate(tabs):
        if not isinstance(tab, dict):
            continue
        path = f"analyze_tabs[{i}]"
        if isinstance(tab.get("type"), str) and tab["type"] not in ANALYZE_TAB_TYPES:
            report.problem(f"{path}.type", f"unknown type {tab['type']!r} (known: {', '.join(ANALYZE_TAB_TYPES)})")
        for key, known, what in (("categories", categories, "span category"), ("lists", lists, "text list")):
            for name in tab.get(key) if isinstance(tab.get(key), list) else []:
                if name not in known:
                    report.problem(f"{path}.{key}", f"{name!r} is not a {what} of the campaign")
        buckets = tab.get("buckets")
        if not isinstance(buckets, list):
            continue
        if not buckets:
            report.problem(f"{path}.buckets", "needs at least one bucket")
        _duplicates([b.get("label") for b in _dicts(buckets)], f"{path}.buckets", "label", report)
        for j, bucket in enumerate(buckets):
            if not isinstance(bucket, dict):
                continue
            rules = [(key, bucket.get(key)) for key in ("all_of", "any_of") if isinstance(bucket.get(key), list)]
            if not any(values for _, values in rules):
                report.problem(f"{path}.buckets[{j}]", "needs a code in all_of or any_of")
            for key, values in rules:
                for code in values:
                    if code not in codes:
                        report.problem(f"{path}.buckets[{j}].{key}", f"unknown code {code!r}")
    return report.problems


def _models(value, path, report):
    out = _list_of(_non_empty_string)(value, path, report)
    if isinstance(out, list):
        if not out:
            report.problem(path, "must name at least one model")
        _duplicates(out, path, "model", report)
    return out


def judge_config(config, group):
    """The config one judge of an LLM evaluation campaign runs with: the campaign config with `model` set to the
    judge's model. A judge is the annotator group of the campaign's `db.csv` rows; group i is `models[i]`."""
    out = copy.deepcopy({k: v for k, v in config.items() if k != "models"})
    out["model"] = config["models"][group]
    return out


def judge_key(group):
    """The annotator key of judge `group` in Browse, Analyze and Filters (`g0` is the first model)."""
    return f"g{group}"


def judge_label(config, group, fallback):
    """The model of judge `group` (its name on pages), or `fallback` when the config names none."""
    models = (config or {}).get("models") or []
    return models[group] if isinstance(group, int) and 0 <= group < len(models) else fallback


def _view_width(value, path, report):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 100:
        report.problem(path, f"must be a number above 0 and below 100 ({value!r})")
    return value


def _api_provider(value, path, report):
    if not isinstance(value, str) or not value:
        report.problem(path, "must be a non-empty string")
        return value
    # imported here, so this module stays importable without the model libraries
    from factgenie.models import ModelFactory

    name = value
    for suffix in ("_metric", "_gen"):  # deprecated suffixes, accepted
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    known = ModelFactory.get_model_apis()
    if name not in known:
        report.problem(path, f"must be one of {', '.join(sorted(known))} ({value!r})")
    return value


def _input_parts(value, path, report):
    """The named input parts sent as `{data}`: null (all parts), or a non-empty list of distinct part names."""
    if value is None:
        return value
    value = _list_of(_non_empty_string)(value, path, report)
    if isinstance(value, list):
        if not value:
            report.problem(path, "needs at least one part (null: all parts)")
        _duplicates(value, path, "part", report)
    return value


def _prompt_strat(value, path, report):
    # imported here, so this module stays importable without the model libraries
    from factgenie.models import ModelFactory

    known = ModelFactory.get_prompt_strategies()[report.mode]
    if value not in known:
        report.problem(path, f"must be one of {', '.join(sorted(known))} ({value!r})")
    return value


# -----------------
# Form values
# -----------------

_MISSING = object()
_REMOVE = object()  # the form switched the key off: remove it, also from the base config


def _form_select_or_null(value):
    """An empty select means null (unset)."""
    return None if value == "" else value


def _form_int(value):
    """Form ints arrive as text; an empty field means "not given"."""
    if value is None or value == "":
        return _MISSING
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return value
    return value


def _form_context_sources(value):
    """A list of `{field, setupId, description}` rows: stored as `{field, setup_id, description?}`, the empty
    description left out; an empty list removes the key (also from the base config)."""
    if not isinstance(value, list):
        return value
    if not value:
        return _REMOVE
    out = []
    for row in value:
        if not isinstance(row, dict):
            out.append(row)
            continue
        item = {"field": row.get("field"), "setup_id": row.get("setupId", row.get("setup_id"))}
        if row.get("description"):
            item["description"] = row["description"]
        out.append(item)
    return out


def _form_input_parts(value):
    """`null`: all parts, the key is removed (also from the base config); a list is stored as it is."""
    return _REMOVE if value is None else value


def _form_skip(value):
    """`null`: no skip; `{label, reason, reasonLabel}`: stored in snake_case, empty texts left out."""
    if value is None:
        return _REMOVE
    if not isinstance(value, dict):
        return value
    out = {}
    if value.get("label"):
        out["label"] = value["label"]
    if "reason" in value:
        out["reason"] = value["reason"]
    if value.get("reasonLabel"):
        out["reason_label"] = value["reasonLabel"]
    return out


# -----------------
# The key table
# -----------------


@dataclass(frozen=True)
class Key:
    name: str  # stored (snake_case) name
    form: Optional[str]  # name in the form payload, None if the form has no field
    modes: tuple
    check: Callable
    default: Any = ABSENT
    note: str = ""
    form_parse: Optional[Callable] = None  # turns a form value into a stored one
    alias_of: Optional[str] = None  # deprecated name of another key

    def default_for(self, mode):
        return self.default.get(mode, ABSENT) if isinstance(self.default, ByMode) else self.default


_ROWS = [
    Key("annotator_instructions", "annotatorInstructions", C, _text_or_null, "No instructions needed :)"),
    Key("final_message", "finalMessage", C, _text_or_null, None),
    Key("examples_per_batch", "examplesPerBatch", C, _positive_int, 10, form_parse=_form_int),
    Key("annotators_per_example", "annotatorsPerExample", C, _positive_int, 1, form_parse=_form_int),
    Key("idle_time", "idleTime", C, _positive_int, 120, "minutes", form_parse=_form_int),
    Key("service", "service", C, _one_of(SERVICES), REQUIRED),
    Key("sort_order", "sortOrder", C, _one_of(SORT_ORDERS), REQUIRED),
    Key(
        "batch_order",
        "batchOrder",
        C,
        _one_of(BATCH_ORDERS),
        "random",
        "which free batch an annotator gets next",
        form_parse=_form_select_or_null,
    ),
    Key(
        "save_mode",
        "saveMode",
        C,
        _one_of(SAVE_MODES),
        "batch",
        "whether a batch is saved at its end or each example when it is marked complete",
        form_parse=_form_select_or_null,
    ),
    Key("annotate_reason", "annotateReason", C, _bool, False),
    Key(
        "pseudonymize_annotators",
        "pseudonymizeAnnotators",
        CE,
        _bool,
        ByMode({CROWDSOURCING: True, LLM_EVAL: False}),
        "annotators (judges: their models) are shown under an alias to viewers who are not logged in",
    ),
    Key("annotation_granularity", "annotationGranularity", CE, _one_of(GRANULARITIES), "words"),
    Key("annotation_overlap_allowed", "annotationOverlapAllowed", CE, _bool, False),
    Key(
        "annotation_span_categories",
        "annotationSpanCategories",
        CE,
        _categories,
        ByMode({CROWDSOURCING: [], LLM_EVAL: REQUIRED}),
    ),
    Key("flags", "flags", CE, _list_of(_non_empty_string), []),
    Key("text_fields", "textFields", CE, _list_of(_non_empty_string), []),
    Key("options", "options", CE, _list_of(_option), []),
    Key("sliders", "sliders", CE, _list_of(_slider), [], "numbers or numeric strings, stored as sent"),
    Key("text_lists", "textLists", CE, _text_lists, [], "lists of items below the output, each with choice groups"),
    Key(
        "extra_fields_prompt_template", "extraFieldsPromptTemplate", E, _text_or_null, None, "empty: the default prompt"
    ),
    Key("output_format", "outputFormat", C, _one_of(OUTPUT_FORMATS), "plain", "how the outputs are shown"),
    Key(
        "citation_display",
        "citationDisplay",
        C,
        _one_of_or_null(CITATION_DISPLAYS),
        None,
        "null: superscripts in a rendered view",
        form_parse=_form_select_or_null,
    ),
    Key("annotation_view", "annotationView", C, _one_of(ANNOTATION_VIEWS), "rendered", "the view to annotate in"),
    Key("view_switch", "viewSwitch", C, _one_of(VIEW_SWITCHES), "readonly", "switch to the other view"),
    Key("data_view_width", None, C, _view_width, ABSENT, "percent; the page uses 50 when absent"),
    Key("skip", "skip", C, _skip, ABSENT, "{label, reason, reason_label?}: one skip option", form_parse=_form_skip),
    Key(
        "span_matching",
        "spanMatching",
        E,
        _one_of(("exact", "normalized", "fuzzy")),
        "exact",
        "how a quoted span is found in the text",
    ),
    Key("analyze_tabs", None, CE, _analyze_tabs, [], "YAML only; extra Analyze tabs"),
    Key(
        "additional_context_sources",
        "additionalContextSources",
        E,
        _list_of(_CONTEXT_SOURCE),
        [],
        "{field, setup_id, description}: the same example's output of `setup_id` in the prompt as {context[field]}",
        form_parse=_form_context_sources,
    ),
    Key("api_provider", "apiProvider", EG, _api_provider, REQUIRED),
    Key("type", None, EG, _non_empty_string, ABSENT, "deprecated", alias_of="api_provider"),
    Key("model", "modelName", (LLM_GEN,), _non_empty_string, REQUIRED),
    Key("models", "models", E, _models, REQUIRED, "one judge per model; each annotates every output"),
    Key("prompt_template", "promptTemplate", EG, _non_empty_string, REQUIRED),
    Key(
        "input_parts",
        "inputParts",
        EG,
        _input_parts,
        ABSENT,
        "the named input parts sent as {data}; missing or null: all parts",
        form_parse=_form_input_parts,
    ),
    Key("prompt_strat", "promptStrat", EG, _prompt_strat, "default"),
    Key("system_msg", "systemMessage", EG, _text_or_null, None),
    Key("api_url", "apiUrl", EG, _text_or_null, None),
    Key("model_args", "modelArguments", EG, _free_dict, {}, "inner keys are not checked"),
    Key("extra_args", "extraArguments", EG, _free_dict, {}, "inner keys are not checked"),
    Key("start_with", "startWith", (LLM_GEN,), _text_or_null, None),
]

KEYS = {row.name: row for row in _ROWS}
_FORM_KEYS = {row.form: row for row in _ROWS if row.form}


def _has_default(default):
    return default is not REQUIRED and default is not ABSENT


def _normalize(config, report):
    mode = report.mode
    out = dict(config)

    for row in KEYS.values():
        if row.alias_of and row.name in out and mode in row.modes:
            if row.alias_of in out:
                del out[row.name]
                report.warnings.append(f"{row.name}: deprecated, ignored because {row.alias_of} is set")
            else:
                out = {(row.alias_of if k == row.name else k): v for k, v in out.items()}
                report.warnings.append(f"{row.name}: deprecated, renamed to {row.alias_of}")

    for key, value in list(out.items()):
        row = KEYS.get(key)
        if row is None or mode not in row.modes:
            report.unknown_key(key)
            continue
        default = row.default_for(mode)
        if value is None and _has_default(default) and default is not None:
            out[key] = copy.deepcopy(default)
            continue
        out[key] = row.check(value, key, report)

    for row in KEYS.values():
        if mode not in row.modes or row.name in out or row.alias_of:
            continue
        default = row.default_for(mode)
        if default is REQUIRED:
            report.problem(row.name, "required")
        elif default is not ABSENT:
            out[row.name] = copy.deepcopy(default)

    _presets_without_reason(out, report)
    _extra_fields_problems(out, report)
    # the tabs are checked against the rest of the config once their shape is right
    if not any(p.startswith("analyze_tabs") for p in report.problems):
        report.problems.extend(analyze_tab_problems(out))
    return out


def normalize(config, mode, warnings=None):
    """Check a stored-spelling config and fill its defaults. Raises `ConfigError` listing every problem."""
    if mode not in MODES:
        return config
    report = _Report(mode)
    if not isinstance(config, dict):
        report.problem("(config)", "must be a mapping")
        report.finish(warnings)  # raises
    out = _normalize(config, report)
    report.finish(warnings)
    return out


def from_form(payload, mode, base=None, warnings=None):
    """Turn a form payload (camelCase) into a stored config, laid over `base` (the loaded YAML, snake_case)."""
    if mode not in MODES:
        return payload
    report = _Report(mode)
    payload = payload or {}
    base = base or {}
    if not isinstance(payload, dict):
        report.problem("(form)", "must be a mapping")
    if not isinstance(base, dict):
        report.problem("(base config)", "must be a mapping")
    if report.problems:
        report.finish(warnings)  # raises

    given, removed = {}, set()
    for form_key, value in payload.items():
        if form_key in IGNORED_FORM_KEYS:
            continue
        row = _FORM_KEYS.get(form_key)
        if row is None:
            report.unknown_key(form_key)
            continue
        if mode not in row.modes:
            # the form sends some fields in modes that do not use them
            continue
        if row.form_parse is not None:
            value = row.form_parse(value)
            if value is _MISSING:
                continue
            if value is _REMOVE:
                removed.add(row.name)
                continue
        given[row.name] = value

    merged = {**base, **given}
    for name in removed:
        merged.pop(name, None)
    out = _normalize(merged, report)
    report.problems = [_form_wording(p) for p in report.problems]
    report.finish(warnings)
    return out


# The form shows section titles, not config keys: a problem found in a form payload names the field by its title.
_FORM_TITLES = {
    "annotation_span_categories": "Annotation span categories",
    "api_provider": "API provider",
    "api_url": "API URL",
    "model_args": "Model arguments",
    "extra_args": "Extra arguments",
    "system_msg": "System message",
    "prompt_strat": "Prompting strategy",
    "input_parts": "Input parts",
    "additional_context_sources": "Other outputs in the prompt",
}
# The name of one element of a list, by the key of the list.
_FORM_ITEMS = {
    "annotation_span_categories": "category",
    "reason_presets": "preset",
    "flags": "flag",
    "options": "option",
    "sliders": "slider",
    "text_fields": "text field",
    "text_lists": "text list",
    "choice_groups": "choice",
    "models": "model",
    "input_parts": "part",
    "additional_context_sources": "output",
}
_FORM_PATH = re.compile(
    r"\b(" + "|".join(sorted(map(re.escape, KEYS), key=len, reverse=True)) + r")((?:\[\d+\]|\.\w+)*)"
)


def _form_path(match):
    key, rest = match.group(1), match.group(2)
    words = [_FORM_TITLES.get(key, key.replace("_", " "))]
    last = key
    for part in re.findall(r"\[(\d+)\]|\.(\w+)", rest):
        index, name = part
        if index:
            # "sliders[0]" is "slider 1": the item names its list
            words[-1] = f"{_FORM_ITEMS.get(last, 'item')} {int(index) + 1}"
        else:
            words.append(name.replace("_", " "))
            last = name
    return ", ".join(words)


def _form_wording(problem):
    """'annotation_span_categories[1].name: required' -> 'Category 2, name: required'."""
    text = _FORM_PATH.sub(_form_path, problem)
    return text[:1].upper() + text[1:]


def complete(config, mode):
    """Fill the defaults of a loaded config. Never raises; unknown and broken keys are kept as they are."""
    if mode not in MODES or not isinstance(config, dict):
        return config
    out = dict(config)
    for row in KEYS.values():
        if mode not in row.modes:
            continue
        default = row.default_for(mode)
        if not _has_default(default):
            continue
        if row.name not in out or (out[row.name] is None and default is not None):
            out[row.name] = copy.deepcopy(default)
    return out


def llm_subset(config):
    """
    The part of a normalized crowdsourcing config that an LLM evaluation campaign can use.
    Returns (subset, left_out), where left_out lists each key that was not taken as "<key>: <why>".
    Crowdsourcing-only keys (batches, timing, skip, view) are left out without a line: every
    crowdsourcing config has them, so listing them would only hide the lines worth reading.
    """
    subset, left_out = {}, []
    for key, value in config.items():
        if key == "annotator_instructions":
            subset["system_msg"] = value
        elif key == "annotate_reason":
            subset.setdefault("extra_args", {})["with_reason"] = bool(value)
        elif key == "annotation_span_categories":
            categories = []
            for i, category in enumerate(value or []):
                categories.append({k: v for k, v in category.items() if k in LLM_CATEGORY_FIELDS})
                for k in category:
                    if k not in LLM_CATEGORY_FIELDS:
                        left_out.append(f"{key}[{i}].{k}: not used by LLM evaluation")
            subset[key] = categories
        elif key == "pseudonymize_annotators":
            continue  # the LLM campaign takes its own default (show the models)
        elif key in KEYS and LLM_EVAL in KEYS[key].modes:
            subset[key] = copy.deepcopy(value)
        elif key in KEYS:
            continue
        else:
            left_out.append(f"{key}: unknown key")
    return subset, left_out


def dataset_rendering(dataset_config, warnings=None):
    """
    The rendering keys of a dataset (its entry in `datasets.yml`), with defaults filled. They decide what Browse can
    show. The file has no form and no other checks, so a value outside the lists is reported as a warning (appended to
    `warnings`) and replaced by the fallback the page would use.
    """
    dataset_config = dataset_config if isinstance(dataset_config, dict) else {}
    out = {}
    output_format = dataset_config.get("output_format")
    if output_format is None:
        output_format = "plain"
    elif output_format not in OUTPUT_FORMATS:
        if warnings is not None:
            warnings.append(
                f"output_format: must be one of {', '.join(OUTPUT_FORMATS)} ({output_format!r}), using 'plain'"
            )
        output_format = "plain"
    out["output_format"] = output_format
    citation_display = dataset_config.get("citation_display")
    if citation_display is not None and citation_display not in CITATION_DISPLAYS:
        if warnings is not None:
            warnings.append(
                f"citation_display: must be one of {', '.join(CITATION_DISPLAYS)} or null ({citation_display!r}),"
                " using 'superscript'"
            )
        citation_display = "superscript"
    out["citation_display"] = citation_display
    return out
