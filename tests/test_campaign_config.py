import copy
import glob
import json
import os
from pathlib import Path

import pytest
import yaml

from factgenie import campaign_config as cc
from factgenie.campaign_config import (
    ConfigError,
    complete,
    from_form,
    llm_subset,
    normalize,
)

CONFIG_DIR = os.path.join(os.path.dirname(cc.__file__), "config")
MODE_DIRS = {"crowdsourcing": "crowdsourcing", "llm_eval": "llm-eval", "llm_gen": "llm-gen"}

SLIDER = {"label": "Quality", "min": 0, "max": 10, "step": 1}
CATEGORY = {"name": "Wrong", "color": "rgb(214, 39, 40)", "description": "Contradicts the data."}

# Payloads shaped as `gatherConfig` in campaigns.js sends them.
FORM_C = {
    "annotatorInstructions": "Mark the errors.",
    "finalMessage": "",
    "examplesPerBatch": "5",
    "annotatorsPerExample": "2",
    "idleTime": "",
    "annotationGranularity": "words",
    "annotationOverlapAllowed": False,
    "annotateReason": True,
    "service": "local",
    "sortOrder": "keep-all",
    "annotationSpanCategories": [CATEGORY],
    "flags": ["The text is empty."],
    "options": [{"label": "Fluency", "values": ["bad", "ok", "good"]}],
    "sliders": [{"label": "Quality", "min": "0", "max": "10", "step": "1"}],
    "textFields": ["Comment"],
}
FORM_E = {
    "promptStrat": "default",
    "models": ["llama3"],
    "apiProvider": "ollama",
    "promptTemplate": "Find errors in {text}.",
    "systemMessage": "",
    "annotationOverlapAllowed": False,
    "apiUrl": "http://localhost:11434/api/",
    "modelArguments": {"temperature": "0"},
    "extraArguments": {"with_reason": True, "with_occurence_index": False},
    "annotationSpanCategories": [CATEGORY],
    "annotationGranularity": "chars",
    "purpose": "metric",
}
FORM_G = {
    "promptStrat": "default",
    "modelName": "gpt-4o-mini",
    "apiProvider": "openai",
    "promptTemplate": "Describe {data}.",
    "systemMessage": "You write text.",
    "annotationOverlapAllowed": False,
    "apiUrl": "",
    "modelArguments": {},
    "extraArguments": {},
    "startWith": "",
    "purpose": "gen",
}

# Output of upstream's parsers (`parse_crowdsourcing_config`, `parse_llm_eval_config`, `parse_llm_gen_config`
# at b4bfc9a) on the payloads above, recorded before the parsers were changed.
UPSTREAM_C = {
    "annotate_reason": True,
    "annotation_granularity": "words",
    "annotation_overlap_allowed": False,
    "annotation_span_categories": [CATEGORY],
    "annotator_instructions": "Mark the errors.",
    "annotators_per_example": 2,
    "examples_per_batch": 5,
    "final_message": "",
    "flags": ["The text is empty."],
    "idle_time": 120,
    "options": [{"label": "Fluency", "values": ["bad", "ok", "good"]}],
    "service": "local",
    "sliders": [{"label": "Quality", "max": "10", "min": "0", "step": "1"}],
    "sort_order": "keep-all",
    "text_fields": ["Comment"],
    "output_format": "plain",
    "citation_display": None,
    "annotation_view": "rendered",
    "view_switch": "readonly",
}
UPSTREAM_E = {
    "annotation_granularity": "chars",
    "annotation_overlap_allowed": False,
    "span_matching": "exact",
    "additional_context_sources": [],
    "annotation_span_categories": [CATEGORY],
    "api_provider": "ollama",
    "api_url": "http://localhost:11434/api/",
    "extra_args": {"with_occurence_index": False, "with_reason": True},
    "models": ["llama3"],  # upstream: "model": "llama3" (one judge)
    "model_args": {"temperature": "0"},
    "prompt_strat": "default",
    "prompt_template": "Find errors in {text}.",
    "system_msg": "",
    "flags": [],
    "options": [],
    "sliders": [],
    "text_fields": [],
    "extra_fields_prompt_template": None,
}
UPSTREAM_G = {
    "api_provider": "openai",
    "api_url": "",
    "extra_args": {},
    "model": "gpt-4o-mini",
    "model_args": {},
    "prompt_strat": "default",
    "prompt_template": "Describe {data}.",
    "start_with": "",
    "system_msg": "You write text.",
}


def stored_c(**changes):
    config = copy.deepcopy(UPSTREAM_C)
    config.update(changes)
    return config


def stored_e(**changes):
    config = copy.deepcopy(UPSTREAM_E)
    config.update(changes)
    return config


def problems_of(config, mode):
    with pytest.raises(ConfigError) as e:
        normalize(config, mode)
    return e.value.problems


# -----------------
# The table and the tracked YAML files
# -----------------


@pytest.mark.parametrize(
    "path", sorted(glob.glob(os.path.join(CONFIG_DIR, "*", "*.yaml"))), ids=lambda p: os.path.relpath(p, CONFIG_DIR)
)
def test_tracked_yaml_files_pass(path):
    mode = {v: k for k, v in MODE_DIRS.items()}[os.path.basename(os.path.dirname(path))]
    with open(path) as f:
        config = yaml.safe_load(f)
    warnings = []
    normalize(config, mode, warnings)
    assert warnings == []


def test_table_rows_have_known_modes_and_stored_names():
    for name, row in cc.KEYS.items():
        assert row.name == name
        assert set(row.modes) <= set(cc.MODES)
    forms = [row.form for row in cc.KEYS.values() if row.form]
    assert len(forms) == len(set(forms))


# -----------------
# from_form against upstream's parsers
# -----------------


@pytest.mark.parametrize(
    "payload, mode, expected",
    [(FORM_C, "crowdsourcing", UPSTREAM_C), (FORM_E, "llm_eval", UPSTREAM_E), (FORM_G, "llm_gen", UPSTREAM_G)],
    ids=["crowdsourcing", "llm_eval", "llm_gen"],
)
def test_form_payload_gives_upstream_parser_result(payload, mode, expected):
    warnings = []
    if mode == "crowdsourcing":
        # keys upstream does not have
        expected = {
            **expected,
            "batch_order": "random",
            "pseudonymize_annotators": True,
            "save_mode": "batch",
            "text_lists": [],
        }
    if mode == "llm_eval":
        expected = {**expected, "pseudonymize_annotators": False, "text_lists": []}  # not in upstream either
    if mode in ("crowdsourcing", "llm_eval"):
        expected = {**expected, "analyze_tabs": []}
    assert from_form(copy.deepcopy(payload), mode, warnings=warnings) == expected
    assert warnings == []  # `purpose` and llm_gen's `annotationOverlapAllowed` are ignored silently


def test_form_differs_from_upstream_on_purpose():
    # Upstream left a missing granularity of a crowdsourcing config as None; the default is now "words".
    payload = {k: v for k, v in FORM_C.items() if k != "annotationGranularity"}
    assert from_form(payload, "crowdsourcing")["annotation_granularity"] == "words"
    # Upstream turned 0 into the default; now it is refused.
    with pytest.raises(ConfigError) as e:
        from_form({**FORM_C, "examplesPerBatch": "0"}, "crowdsourcing")
    assert e.value.problems == ["Examples per batch: must be at least 1 (0)"]


def test_form_base_keys_survive_and_form_wins():
    base = stored_c(data_view_width=70, examples_per_batch=20, annotator_instructions="From the file.")
    out = from_form(FORM_C, "crowdsourcing", base=base)
    assert out["data_view_width"] == 70
    assert out["examples_per_batch"] == 5
    assert out["annotator_instructions"] == "Mark the errors."

    # an empty int field keeps the file's value
    assert from_form({**FORM_C, "examplesPerBatch": ""}, "crowdsourcing", base=base)["examples_per_batch"] == 20


def test_form_unknown_key_is_ignored_and_reported():
    warnings = []
    out = from_form({**FORM_C, "saveMod": "x"}, "crowdsourcing", warnings=warnings)
    assert "saveMod" not in out and "save_mod" not in out
    assert warnings == ["saveMod: unknown key"]


def test_base_unknown_key_is_kept_and_reported():
    warnings = []
    out = from_form(FORM_C, "crowdsourcing", base=stored_c(save_mod="x"), warnings=warnings)
    assert out["save_mod"] == "x"
    assert warnings == ["save_mod: unknown key"]


def test_form_bad_int_is_a_problem():
    with pytest.raises(ConfigError) as e:
        from_form({**FORM_C, "idleTime": "soon"}, "crowdsourcing")
    assert e.value.problems == ["Idle time: must be an integer"]


# -----------------
# normalize
# -----------------


def test_normalize_unknown_key_is_kept_with_warning():
    warnings = []
    out = normalize(stored_c(save_mod="x"), "crowdsourcing", warnings)
    assert out["save_mod"] == "x"
    assert warnings == ["save_mod: unknown key"]


def test_normalize_key_of_another_mode_is_unknown():
    warnings = []
    out = normalize(stored_e(service="local"), "llm_eval", warnings)
    assert out["service"] == "local"
    assert warnings == ["service: unknown key"]


def test_unknown_key_switch_makes_it_an_error(monkeypatch):
    monkeypatch.setattr(cc, "UNKNOWN_KEY_IS_ERROR", True)
    assert problems_of(stored_c(save_mod="x"), "crowdsourcing") == ["save_mod: unknown key"]


def test_all_problems_in_one_error():
    config = stored_c(
        save_mod="x",
        annotate_reason="yes",
        service="email",
        sliders=[{"label": "Quality", "min": 5, "max": 1, "step": 1}],
        annotation_span_categories=[{"name": "Wrong", "description": ""}],
    )
    with pytest.raises(ConfigError) as e:
        normalize(config, "crowdsourcing")
    assert sorted(e.value.problems) == sorted(
        [
            "annotate_reason: must be true or false",
            "service: must be one of local, prolific, mturk ('email')",
            "sliders[0]: min must be below max (5 >= 1)",
            "annotation_span_categories[0].color: required",
        ]
    )
    message = str(e.value)
    assert message.startswith("Campaign config is not valid (4 problems):\n- ")
    assert "\n- sliders[0]: min must be below max (5 >= 1)" in message


def test_single_problem_message():
    with pytest.raises(ConfigError) as e:
        normalize(stored_c(sort_order="random"), "crowdsourcing")
    assert str(e.value).startswith("Campaign config is not valid (1 problem):\n- sort_order: must be one of")


def test_required_keys():
    config = stored_e()
    del config["models"]
    del config["annotation_span_categories"]
    assert sorted(problems_of(config, "llm_eval")) == ["annotation_span_categories: required", "models: required"]


def test_models_is_a_list_of_distinct_names():
    assert problems_of(stored_e(models=[]), "llm_eval") == ["models: must name at least one model"]
    assert problems_of(stored_e(models="llama3"), "llm_eval") == ["models: must be a list"]
    assert problems_of(stored_e(models=["a", ""]), "llm_eval") == ["models[1]: must be a non-empty string"]
    assert problems_of(stored_e(models=["a", "b", "a"]), "llm_eval") == ["models: model 'a' is used twice"]
    assert normalize(stored_e(models=["a", "b"]), "llm_eval")["models"] == ["a", "b"]


def test_model_is_a_key_of_llm_gen_only():
    warnings = []
    normalize(stored_e(model="llama3"), "llm_eval", warnings)
    assert warnings == ["model: unknown key"]
    assert problems_of({k: v for k, v in UPSTREAM_G.items() if k != "model"}, "llm_gen") == ["model: required"]


def test_judge_config_and_label():
    config = stored_e(models=["a", "b"], model_args={"temperature": "0"})
    judge = cc.judge_config(config, 1)
    assert judge["model"] == "b" and "models" not in judge
    judge["model_args"]["temperature"] = 0.0  # the model client changes its config in place
    assert config["model_args"] == {"temperature": "0"}
    assert cc.judge_key(1) == "g1"
    assert cc.judge_label(config, 0, "camp") == "a"
    assert cc.judge_label(config, 2, "camp") == "camp"
    assert cc.judge_label(None, 0, "camp") == "camp"


def test_crowdsourcing_needs_a_category_or_another_answer():
    empty = {"annotation_span_categories": [], "flags": [], "text_fields": [], "options": [], "sliders": []}
    message = "annotation_span_categories: needs at least one category (or, instead, a flag, option, slider, text field or text list)"
    assert problems_of(stored_c(**empty), "crowdsourcing") == [message]
    assert problems_of({"service": "local", "sort_order": "keep-all"}, "crowdsourcing") == [message]
    for key, value in [
        ("annotation_span_categories", [CATEGORY]),
        ("flags", ["Is it empty?"]),
        ("text_fields", ["Comment"]),
        ("options", [{"label": "Fluency", "values": ["ok"]}]),
        ("sliders", [SLIDER]),
        ("text_lists", [{"label": "Missing"}]),
    ]:
        normalize(stored_c(**{**empty, key: value}), "crowdsourcing")


def test_duplicate_names_are_named_in_the_problem():
    other = {**CATEGORY, "name": "Other"}
    assert problems_of(stored_c(annotation_span_categories=[CATEGORY, other, CATEGORY, CATEGORY]), "crowdsourcing") == [
        "annotation_span_categories: two categories are named 'Wrong'"
    ]
    assert problems_of(stored_e(annotation_span_categories=[CATEGORY, CATEGORY]), "llm_eval") == [
        "annotation_span_categories: two categories are named 'Wrong'"
    ]
    presets = [{"label": "Typo", "code": "a"}, {"label": "Typo", "code": "b"}]
    category = {**CATEGORY, "reason_presets": presets}
    assert problems_of(stored_c(annotation_span_categories=[category]), "crowdsourcing") == [
        "annotation_span_categories[0].reason_presets: two presets are named 'Typo'"
    ]
    assert problems_of(stored_e(annotation_span_categories=[category]), "llm_eval") == [
        "annotation_span_categories[0].reason_presets: two presets are named 'Typo'"
    ]
    for key, twice in [
        ("flags", ["Empty?", "Empty?"]),
        ("text_fields", ["Note", "Note"]),
        ("options", [{"label": "Fluency", "values": ["ok"]}] * 2),
        ("sliders", [SLIDER, SLIDER]),
    ]:
        label = twice[0] if isinstance(twice[0], str) else twice[0]["label"]
        name = key.replace("_", " ")
        assert problems_of(stored_c(**{key: twice}), "crowdsourcing") == [f"{key}: two {name} are named {label!r}"]
    # the same label in different kinds of field is fine: each kind has its own list in a result
    ok = stored_c(flags=["Quality"], text_fields=["Quality"], sliders=[SLIDER])
    assert normalize(ok, "crowdsourcing")["flags"] == ["Quality"]


def test_llm_eval_needs_a_category():
    assert problems_of(stored_e(annotation_span_categories=[]), "llm_eval") == [
        "annotation_span_categories: needs at least one category"
    ]
    assert normalize(stored_c(annotation_span_categories=[]), "crowdsourcing")["annotation_span_categories"] == []


def test_model_args_inner_keys_are_free():
    out = normalize(stored_e(model_args={"anything": [1, 2]}, extra_args={"x": None}), "llm_eval")
    assert out["model_args"] == {"anything": [1, 2]}


def test_registries():
    assert problems_of(stored_e(api_provider="nosuch"), "llm_eval")[0].startswith("api_provider: must be one of")
    assert problems_of(stored_e(prompt_strat="nosuch"), "llm_eval")[0].startswith("prompt_strat: must be one of")
    # deprecated suffixes are accepted and stored as sent
    assert normalize(stored_e(api_provider="ollama_metric"), "llm_eval")["api_provider"] == "ollama_metric"


def test_type_is_renamed_with_warning():
    config = stored_e()
    config["type"] = config.pop("api_provider")
    warnings = []
    out = normalize(config, "llm_eval", warnings)
    assert out["api_provider"] == "ollama" and "type" not in out
    assert warnings == ["type: deprecated, renamed to api_provider"]


def test_defaults_filled_and_null_means_default():
    config = {"service": "local", "sort_order": "keep-all", "flags": None, "sliders": [SLIDER]}
    out = normalize(config, "crowdsourcing")
    assert out["examples_per_batch"] == 10
    assert out["annotation_granularity"] == "words"
    assert out["flags"] == []
    assert out["final_message"] is None
    assert "data_view_width" not in out


def test_sliders_accept_numbers_and_numeric_strings_stored_as_sent():
    sliders = [{"label": "A", "min": "0", "max": 1.5, "step": "0.5"}]
    assert normalize(stored_c(sliders=sliders), "crowdsourcing")["sliders"] == sliders
    problems = problems_of(stored_c(sliders=[{"label": "A", "min": "", "max": "x", "step": 0}]), "crowdsourcing")
    assert sorted(problems) == sorted(
        [
            "sliders[0]: step must be above 0 (0)",
            "sliders[0].max: must be a number",
            "sliders[0].min: must be a number",
        ]
    )


def test_data_view_width():
    assert normalize(stored_c(data_view_width=60), "crowdsourcing")["data_view_width"] == 60
    assert problems_of(stored_c(data_view_width=100), "crowdsourcing") == [
        "data_view_width: must be a number above 0 and below 100 (100)"
    ]


def test_element_unknown_key_is_kept_with_warning():
    category = {**CATEGORY, "shortcut": "w"}
    warnings = []
    out = normalize(stored_c(annotation_span_categories=[category]), "crowdsourcing", warnings)
    assert out["annotation_span_categories"] == [category]
    assert warnings == ["annotation_span_categories[0].shortcut: unknown key"]


def test_other_modes_pass_through():
    config = {"anything": 1}
    assert normalize(config, "external") is config
    assert from_form(config, "external") is config
    assert complete(config, "external") is config


def test_not_a_mapping():
    assert problems_of(["a"], "llm_gen") == ["(config): must be a mapping"]


# -----------------
# complete
# -----------------


def test_complete_fills_defaults_and_keeps_unknown_keys():
    config = {"service": "local", "save_mod": "x", "final_message": "Bye."}
    out = complete(config, "crowdsourcing")
    assert out["save_mod"] == "x"
    assert out["final_message"] == "Bye."
    assert out["annotation_granularity"] == "words"
    assert out["flags"] == []
    assert "sort_order" not in out
    assert config == {"service": "local", "save_mod": "x", "final_message": "Bye."}


def test_batch_order_values():
    assert normalize(stored_c(batch_order="sequential"), "crowdsourcing")["batch_order"] == "sequential"
    assert normalize(stored_c(batch_order="random"), "crowdsourcing")["batch_order"] == "random"
    assert len(problems_of(stored_c(batch_order="bogus"), "crowdsourcing")) == 1


def test_batch_order_from_form_and_complete():
    assert from_form({**FORM_C, "batchOrder": "sequential"}, "crowdsourcing")["batch_order"] == "sequential"
    assert complete({"service": "local"}, "crowdsourcing")["batch_order"] == "random"


def test_complete_never_raises():
    broken = {"examples_per_batch": "many", "sliders": "none", "annotation_granularity": None}
    out = complete(broken, "crowdsourcing")
    assert out["examples_per_batch"] == "many"
    assert out["annotation_granularity"] == "words"
    assert complete(None, "llm_eval") is None
    assert complete(["x"], "llm_gen") == ["x"]


# -----------------
# llm_subset
# -----------------


def test_llm_subset():
    config = normalize(
        stored_c(annotation_span_categories=[{**CATEGORY, "shortcut": "w"}], data_view_width=60, annotate_reason=True),
        "crowdsourcing",
    )
    subset, left_out = llm_subset(config)
    assert subset == {
        "system_msg": "Mark the errors.",
        "extra_args": {"with_reason": True},
        "annotation_granularity": "words",
        "annotation_overlap_allowed": False,
        "annotation_span_categories": [CATEGORY],
        "flags": UPSTREAM_C["flags"],
        "options": UPSTREAM_C["options"],
        "sliders": UPSTREAM_C["sliders"],
        "text_fields": UPSTREAM_C["text_fields"],
        "text_lists": [],
        "analyze_tabs": [],
    }
    assert left_out == ["annotation_span_categories[0].shortcut: not used by LLM evaluation"]


def test_llm_subset_names_unknown_keys():
    _, left_out = llm_subset({"save_mod": "x"})
    assert left_out == ["save_mod: unknown key"]


# -----------------
# skip and reason presets
# -----------------


def test_skip_accepted_with_defaults():
    out = normalize(stored_c(skip={}), "crowdsourcing")
    assert out["skip"] == {"label": "Skip this example", "reason": False}
    skip = {"label": "Cannot judge", "reason": True, "reason_label": "Why?"}
    assert normalize(stored_c(skip=skip), "crowdsourcing")["skip"] == skip
    assert "skip" not in normalize(stored_c(), "crowdsourcing")


def test_skip_rejected():
    assert problems_of(stored_c(skip=[{"label": "A"}]), "crowdsourcing") == ["skip: must be a mapping"]
    assert sorted(problems_of(stored_c(skip={"label": "", "reason": "yes"}), "crowdsourcing")) == [
        "skip.label: must be a non-empty string",
        "skip.reason: must be true or false",
    ]
    warnings = []
    normalize(stored_e(skip={}), "llm_eval", warnings)
    assert warnings == ["skip: unknown key"]


def test_form_skip_null_removes_skip_of_the_base():
    base = stored_c(skip={"label": "Cannot judge", "reason": True})
    assert "skip" not in from_form({**FORM_C, "skip": None}, "crowdsourcing", base=base)
    assert "skip" not in from_form({**FORM_C, "skip": None}, "crowdsourcing")
    # a form without the field keeps the base's skip
    assert from_form(FORM_C, "crowdsourcing", base=base)["skip"] == {"label": "Cannot judge", "reason": True}


def test_form_skip_stored_in_snake_case_with_defaults():
    skip = {"label": "Cannot judge", "reason": True, "reasonLabel": "Why?"}
    out = from_form({**FORM_C, "skip": skip}, "crowdsourcing")
    assert out["skip"] == {"label": "Cannot judge", "reason": True, "reason_label": "Why?"}

    out = from_form({**FORM_C, "skip": {"label": "", "reason": False, "reasonLabel": ""}}, "crowdsourcing")
    assert out["skip"] == {"label": "Skip this example", "reason": False}


def test_form_skip_bad_value_is_a_problem():
    with pytest.raises(ConfigError) as e:
        from_form({**FORM_C, "skip": {"label": "Skip", "reason": "yes"}}, "crowdsourcing")
    assert e.value.problems == ["Skip, reason: must be true or false"]


def test_reason_presets_accepted():
    presets = [{"label": "Wrong number", "code": "num", "group": "facts"}, {"label": "Typo"}]
    category = {**CATEGORY, "reason_presets": presets}
    warnings = []
    out = normalize(stored_c(annotation_span_categories=[category]), "crowdsourcing", warnings)
    assert out["annotation_span_categories"][0]["reason_presets"] == presets  # stored as sent
    assert warnings == []


@pytest.mark.parametrize(
    "presets, problem",
    [
        ([{"label": "A", "code": "a\nb"}], "[0].code: must be a non-empty string without a line break"),
        ([{"label": "A", "code": "  "}], "[0].code: must be a non-empty string without a line break"),
        ([{"label": "A", "code": "x"}, {"label": "B", "code": "x"}], "[1]: code 'x' is already used by"),
        ([{"label": "A"}, {"label": "B", "code": "A"}], "[1]: code 'A' is already used by"),
        ([{"label": "A", "group": "two words"}], "[0].group: must be an identifier"),
        ([{"code": "a"}], "[0].label: required"),
        ("A, B", ": must be a list"),
    ],
)
def test_reason_presets_rejected(presets, problem):
    category = {**CATEGORY, "reason_presets": presets}
    problems = problems_of(stored_c(annotation_span_categories=[category]), "crowdsourcing")
    assert len(problems) == 1
    assert problems[0].startswith("annotation_span_categories[0].reason_presets" + problem)


def test_codes_may_have_spaces_and_brackets_and_are_trimmed():
    presets = [{"label": "A", "code": " Top 10 [x] "}, {"label": "B", "code": "NotInTop10"}]
    category = {**CATEGORY, "reason_presets": presets}
    out = normalize(stored_c(annotation_span_categories=[category]), "crowdsourcing")
    assert [p["code"] for p in out["annotation_span_categories"][0]["reason_presets"]] == ["Top 10 [x]", "NotInTop10"]


def test_list_answer_code_defaults_to_group_and_answer_label():
    group = {"label": "Top 10", "options": [{"label": "Ano", "code": None}, {"label": "Ne", "code": "NotInTop10"}]}
    assert cc.list_answer_code(group, group["options"][0]) == "Top 10=Ano"
    assert cc.list_answer_code(group, group["options"][1]) == "NotInTop10"
    assert cc.list_answer_code("Top 10", "Ano") == "Top 10=Ano"


def test_campaign_codes_collects_presets_and_list_answers():
    config = {
        "annotation_span_categories": [
            {**CATEGORY, "reason_presets": [{"label": "Typo"}, {"label": "Wrong number", "code": "num"}]},
            CATEGORY,
        ],
        "text_lists": [
            {
                "label": "L",
                "choice_groups": [
                    {"label": "Top 10", "options": [{"label": "Ano", "code": None}, {"label": "Ne", "code": "N"}]},
                    {"label": "G", "options": ["X"]},
                ],
            }
        ],
    }
    assert cc.campaign_codes(config) == {"Typo", "num", "Top 10=Ano", "N", "G=X"}
    assert cc.campaign_codes({}) == set()


def test_llm_subset_drops_skip_and_keeps_presets():
    category = {**CATEGORY, "name": "With presets", "reason_presets": [{"label": "Typo"}]}
    config = normalize(stored_c(annotation_span_categories=[category], skip={}), "crowdsourcing")
    subset, left_out = llm_subset(config)
    assert subset["annotation_span_categories"] == [category]
    assert not any(line.startswith("skip:") for line in left_out)
    assert not any("reason_presets" in line for line in left_out)


# The table the node test of span-reasons.js reads too, so the two defaults of a code stay the same.
PRESET_CODES = json.loads((Path(__file__).parent / "js" / "preset_codes.json").read_text())


@pytest.mark.parametrize("row", PRESET_CODES)
def test_preset_code_defaults_to_the_label(row):
    assert cc.preset_code(row["preset"]) == row["code"]


PRESET_CATEGORY = {
    **CATEGORY,
    "reason_presets": [
        {"label": "Wrong number", "code": "num", "group": "facts"},
        {"label": "Wrong name", "group": "facts"},
        {"label": "Typo"},
    ],
}


@pytest.mark.parametrize(
    "codes, problems",
    [
        (["num", "Typo"], []),
        ([], []),
        ("num", ["must be a list of strings"]),
        (["num", 3], ["must be a list of strings"]),
        (["Typo", "Typo"], ["code 'Typo' is given twice"]),
        (["Wrong number"], ["code 'Wrong number' is not a preset of the category"]),
        (["num", "Wrong name"], ["codes 'num' and 'Wrong name' are both in group 'facts'"]),
    ],
)
def test_preset_problems(codes, problems):
    assert cc.preset_problems(PRESET_CATEGORY, codes) == problems


def test_preset_problems_without_a_category_or_presets():
    assert cc.preset_problems(None, ["a"]) == ["code 'a' is not a preset of the category"]
    assert cc.preset_problems(CATEGORY, ["a"]) == ["code 'a' is not a preset of the category"]
    assert cc.preset_problems(None, []) == []


def test_presets_without_annotate_reason_give_a_warning():
    category = {**CATEGORY, "name": "With presets", "reason_presets": [{"label": "Typo"}]}
    config = stored_c(annotation_span_categories=[CATEGORY, category], annotate_reason=False)
    warnings = []
    normalize(config, "crowdsourcing", warnings)
    assert warnings == ["annotation_span_categories[1].reason_presets: not shown, because annotate_reason is false"]

    warnings = []
    normalize({**config, "annotate_reason": True}, "crowdsourcing", warnings)
    assert warnings == []

    # the form goes through the same check
    warnings = []
    from_form(
        {**FORM_C, "annotateReason": False, "annotationSpanCategories": [category]}, "crowdsourcing", None, warnings
    )
    assert len(warnings) == 1


@pytest.mark.parametrize(
    "codes, kept, problems",
    [
        (["Typo", "num"], ["num", "Typo"], []),  # kept in the category's preset order
        ([], [], []),
        ([" Typo ", "Typo", ""], ["Typo"], []),  # trimmed, repeats and empty strings dropped silently
        ("num", [], ["not a list"]),
        (["num", 3], ["num"], ["3 is not a string"]),
        (["Wrong number", "Typo"], ["Typo"], ["code 'Wrong number' is not a preset of the category"]),
        (
            ["num", "Wrong name", "Typo"],
            ["Typo"],
            ["codes 'num' and 'Wrong name' are both in group 'facts'; both dropped"],
        ),
    ],
)
def test_clean_llm_codes(codes, kept, problems):
    assert cc.clean_llm_codes(PRESET_CATEGORY, codes) == (kept, problems)


def test_clean_llm_codes_three_of_one_group_and_no_presets():
    category = {
        **CATEGORY,
        "reason_presets": [{"label": "A", "group": "g"}, {"label": "B", "group": "g"}, {"label": "C", "group": "g"}],
    }
    assert cc.clean_llm_codes(category, ["C", "A", "B"]) == (
        [],
        ["codes 'C', 'A' and 'B' are all in group 'g'; all dropped"],
    )
    assert cc.clean_llm_codes(CATEGORY, ["A"]) == ([], ["the category has no presets"])
    assert cc.clean_llm_codes(None, ["A"]) == ([], ["the category has no presets"])
    assert cc.clean_llm_codes(CATEGORY, []) == ([], [])


@pytest.mark.parametrize(
    "extra_args, with_presets, asked",
    [
        ({}, True, True),
        ({"with_reason": True}, True, True),
        ({"with_reason": False}, True, False),
        ({}, False, False),
        ({"with_reason": False}, False, False),
    ],
)
def test_llm_asks_presets(extra_args, with_presets, asked):
    category = {**CATEGORY, "name": "With presets", "reason_presets": [{"label": "Typo"}]} if with_presets else CATEGORY
    config = {"extra_args": extra_args, "annotation_span_categories": [CATEGORY, category]}
    assert cc.llm_asks_presets(config) is asked


def test_llm_presets_without_reason_give_a_warning():
    category = {**CATEGORY, "name": "With presets", "reason_presets": [{"label": "Typo"}]}
    config = {**copy.deepcopy(UPSTREAM_E), "annotation_span_categories": [CATEGORY, category]}
    warnings = []
    normalize({**config, "extra_args": {"with_reason": False}}, "llm_eval", warnings)
    assert warnings == [
        "annotation_span_categories[1].reason_presets: not asked, because extra_args.with_reason is false"
    ]
    warnings = []
    normalize(config, "llm_eval", warnings)
    assert warnings == []


def test_span_matching_is_checked_and_survives_the_form():
    base = {"span_matching": "fuzzy"}
    assert from_form(copy.deepcopy(FORM_E), "llm_eval", base)["span_matching"] == "fuzzy"
    assert from_form({**FORM_E, "spanMatching": "normalized"}, "llm_eval", base)["span_matching"] == "normalized"

    with pytest.raises(ConfigError, match="span_matching"):
        normalize({**copy.deepcopy(UPSTREAM_E), "span_matching": "loose"}, "llm_eval")


def test_pseudonymize_annotators_form_switch_and_default():
    # the form checkbox "Show real annotator IDs to everyone" is sent inverted as pseudonymizeAnnotators
    stored = from_form({**FORM_C, "pseudonymizeAnnotators": False}, "crowdsourcing", None)
    assert stored["pseudonymize_annotators"] is False
    stored = from_form({**FORM_C, "pseudonymizeAnnotators": True}, "crowdsourcing", None)
    assert stored["pseudonymize_annotators"] is True
    assert complete({}, "crowdsourcing")["pseudonymize_annotators"] is True
    assert complete({"pseudonymize_annotators": False}, "crowdsourcing")["pseudonymize_annotators"] is False


def test_llm_campaigns_show_their_models_by_default():
    assert complete({}, "llm_eval")["pseudonymize_annotators"] is False
    assert (
        normalize({**copy.deepcopy(UPSTREAM_E), "pseudonymize_annotators": True}, "llm_eval")["pseudonymize_annotators"]
        is True
    )
    # a human campaign's choice does not carry over to an LLM campaign made from it
    subset, left_out = llm_subset({"pseudonymize_annotators": True})
    assert "pseudonymize_annotators" not in subset and left_out == []


def test_save_mode_values():
    assert normalize(stored_c(save_mode="per_example"), "crowdsourcing")["save_mode"] == "per_example"
    assert normalize(stored_c(save_mode="batch"), "crowdsourcing")["save_mode"] == "batch"
    assert len(problems_of(stored_c(save_mode="bogus"), "crowdsourcing")) == 1


def test_save_mode_from_form_and_complete():
    assert from_form({**FORM_C, "saveMode": "per_example"}, "crowdsourcing")["save_mode"] == "per_example"
    assert from_form(FORM_C, "crowdsourcing")["save_mode"] == "batch"
    assert complete({"service": "local"}, "crowdsourcing")["save_mode"] == "batch"
    with pytest.raises(ConfigError):
        from_form({**FORM_C, "saveMode": "bogus"}, "crowdsourcing")


# -----------------
# analyze_tabs
# -----------------

CODED_CATEGORY = {**CATEGORY, "reason_presets": [{"label": "Not in Seafile", "code": "NotInSeafile"}, {"label": "X"}]}
CODED_LIST = {
    "label": "Missing",
    "choice_groups": [{"label": "Top 10", "options": [{"label": "Ano", "code": None}, {"label": "Ne", "code": "N"}]}],
}


def tab(**changes):
    out = {"title": "RAG", "type": "buckets", "buckets": [{"label": "Seafile", "all_of": ["NotInSeafile"]}]}
    out.update(changes)
    return out


def coded_c(*tabs):
    return stored_c(annotation_span_categories=[CODED_CATEGORY], text_lists=[CODED_LIST], analyze_tabs=list(tabs))


def test_analyze_tabs_accepted_with_codes_trimmed():
    bucket = {"label": "B", "short": "b", "description": "d", "all_of": [" NotInSeafile "], "any_of": ["Top 10=Ano"]}
    config = coded_c(tab(categories=["Wrong"], lists=["Missing"], buckets=[bucket], unclassified="Rest"))
    out = normalize(config, "crowdsourcing")
    assert out["analyze_tabs"][0]["buckets"][0]["all_of"] == ["NotInSeafile"]
    assert cc.analyze_tab_problems(out) == []
    assert normalize(stored_c(), "crowdsourcing")["analyze_tabs"] == []


@pytest.mark.parametrize(
    "tabs, problem",
    [
        ([tab(type="pie")], "analyze_tabs[0].type: unknown type 'pie' (known: buckets)"),
        ([tab(), tab()], "analyze_tabs: title 'RAG' is used twice"),
        ([tab(categories=["Nope"])], "analyze_tabs[0].categories: 'Nope' is not a span category of the campaign"),
        ([tab(lists=["Nope"])], "analyze_tabs[0].lists: 'Nope' is not a text list of the campaign"),
        ([tab(buckets=[])], "analyze_tabs[0].buckets: needs at least one bucket"),
        (
            [tab(buckets=[{"label": "A", "all_of": ["N"]}, {"label": "A", "any_of": ["N"]}])],
            "analyze_tabs[0].buckets: label 'A' is used twice",
        ),
        ([tab(buckets=[{"label": "A", "all_of": []}])], "analyze_tabs[0].buckets[0]: needs a code in all_of or any_of"),
        (
            [tab(buckets=[{"label": "A", "all_of": ["NotInTop1O"]}])],
            "analyze_tabs[0].buckets[0].all_of: unknown code 'NotInTop1O'",
        ),
        ([tab(buckets=[{"label": "A", "any_of": ["Top 10=Maybe"]}])], "analyze_tabs[0].buckets[0].any_of: unknown"),
        ([{"title": "T", "type": "buckets"}], "analyze_tabs[0].buckets: required"),
        (
            [tab(buckets=[{"label": "A", "all_of": ["a\nb"]}])],
            "analyze_tabs[0].buckets[0].all_of[0]: must be a non-empty",
        ),
        ("RAG", "analyze_tabs: must be a list"),
    ],
)
def test_analyze_tabs_rejected(tabs, problem):
    config = stored_c(annotation_span_categories=[CODED_CATEGORY], text_lists=[CODED_LIST], analyze_tabs=tabs)
    problems = problems_of(config, "crowdsourcing")
    assert len(problems) == 1, problems
    assert problems[0].startswith(problem)


def test_analyze_tab_problems_of_a_hand_broken_config_never_raise():
    problems = cc.analyze_tab_problems({"analyze_tabs": [3, {"title": "T", "type": "buckets", "buckets": "x"}]})
    assert problems == ["analyze_tabs[0]: must be a mapping", "analyze_tabs[1].buckets: must be a list"]
    assert cc.analyze_tab_problems(None) == []
    assert cc.analyze_tab_problems({"analyze_tabs": None}) == []
    broken = {"analyze_tabs": [tab(buckets=[{"label": "A", "all_of": ["Gone"]}])]}
    assert cc.analyze_tab_problems(broken) == ["analyze_tabs[0].buckets[0].all_of: unknown code 'Gone'"]


def test_analyze_tabs_survive_the_form_and_an_unknown_code_blocks_it():
    tabs = [tab(buckets=[{"label": "A", "all_of": ["Typo"]}])]
    category = {**CATEGORY, "name": "With presets", "reason_presets": [{"label": "Typo"}]}
    form = {**FORM_C, "annotationSpanCategories": [category]}
    assert from_form(copy.deepcopy(form), "crowdsourcing", {"analyze_tabs": tabs})["analyze_tabs"] == tabs
    with pytest.raises(ConfigError, match="unknown code 'Typo'"):
        from_form(copy.deepcopy(FORM_C), "crowdsourcing", {"analyze_tabs": tabs})


def test_analyze_tabs_go_to_an_llm_config():
    config = normalize(coded_c(tab()), "crowdsourcing")
    subset, _ = llm_subset(config)
    assert subset["analyze_tabs"] == [tab()]
    # the LLM categories keep their presets, so the tab's codes are known there too
    out = normalize({**copy.deepcopy(UPSTREAM_E), **subset}, "llm_eval")
    assert out["analyze_tabs"] == [tab()]


def test_form_problems_name_the_form_fields():
    wording = cc._form_wording
    assert wording("annotation_span_categories[1].name: required") == "Category 2, name: required"
    assert (
        wording(
            "annotation_span_categories[0].reason_presets[2]: code 'a' is already used by annotation_span_categories[0].reason_presets[0]"
        )
        == "Category 1, preset 3: code 'a' is already used by category 1, preset 1"
    )
    assert wording("text_lists[0].choice_groups[1].default_values: x") == "Text list 1, choice 2, default values: x"
    assert wording("api_provider: required") == "API provider: required"


# -----------------
# input_parts: the named input parts an LLM campaign sends as {data}
# -----------------

GEN = {"api_provider": "openai", "model": "m", "prompt_template": "{data}"}
GEN_FORM = {"apiProvider": "openai", "modelName": "m", "promptTemplate": "{data}"}


def test_input_parts_is_optional_and_null_means_all():
    assert "input_parts" not in normalize(GEN, "llm_gen")
    assert normalize({**GEN, "input_parts": None}, "llm_gen")["input_parts"] is None
    assert normalize({**GEN, "input_parts": ["question"]}, "llm_gen")["input_parts"] == ["question"]


def test_input_parts_must_be_a_non_empty_list_of_distinct_names():
    assert problems_of({**GEN, "input_parts": []}, "llm_gen") == [
        "input_parts: needs at least one part (null: all parts)"
    ]
    assert problems_of({**GEN, "input_parts": "question"}, "llm_gen") == ["input_parts: must be a list"]
    assert problems_of({**GEN, "input_parts": ["question", ""]}, "llm_gen") == [
        "input_parts[1]: must be a non-empty string"
    ]
    assert problems_of({**GEN, "input_parts": ["a", "a"]}, "llm_gen") == ["input_parts: part 'a' is used twice"]


def test_input_parts_is_a_key_of_llm_campaigns_only():
    warnings = []
    normalize(
        {"service": "local", "sort_order": "keep-all", "flags": ["f"], "input_parts": ["q"]}, "crowdsourcing", warnings
    )
    assert warnings == ["input_parts: unknown key"]


def test_form_input_parts():
    assert from_form({**GEN_FORM, "inputParts": ["question"]}, "llm_gen")["input_parts"] == ["question"]
    # null (every part ticked, or no parts) removes the key, also the one of the loaded config
    assert "input_parts" not in from_form(
        {**GEN_FORM, "inputParts": None}, "llm_gen", base={"input_parts": ["sources"]}
    )
    # a form that does not send the key keeps the loaded config's value
    assert from_form(GEN_FORM, "llm_gen", base={"input_parts": ["sources"]})["input_parts"] == ["sources"]
    with pytest.raises(ConfigError) as e:
        from_form({**GEN_FORM, "inputParts": []}, "llm_gen")
    assert e.value.problems == ["Input parts: needs at least one part (null: all parts)"]


def test_form_context_sources():
    form = {**FORM_E, "additionalContextSources": [{"field": "reference", "setupId": "ref", "description": ""}]}
    assert from_form(form, "llm_eval")["additional_context_sources"] == [{"field": "reference", "setup_id": "ref"}]
    form["additionalContextSources"][0]["description"] = "by historians"
    assert from_form(form, "llm_eval")["additional_context_sources"][0]["description"] == "by historians"
    # no rows removes the key, also the one of the loaded config
    base = {"additional_context_sources": [{"field": "a", "setup_id": "s"}]}
    out = from_form({**FORM_E, "additionalContextSources": []}, "llm_eval", base=base)
    assert out.get("additional_context_sources", []) == []
    with pytest.raises(ConfigError):
        from_form({**FORM_E, "additionalContextSources": [{"field": "", "setupId": "s"}]}, "llm_eval")
