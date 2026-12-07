"""Renders the new-campaign pages and runs the node tests that load them (tests/js/test_form_*.js).

The node tests need the rendered pages: run them through pytest, e.g.
`python -m pytest tests/test_form_pages_js.py`. A node test run by hand takes the
page directory as its argument (`node tests/js/test_form_page.js <dir>`); keep it with
`FORM_PAGES_DIR=<dir> python -m pytest tests/test_form_pages_js.py`.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import factgenie.workflows as workflows
from factgenie.app import app

JS_TESTS = Path(__file__).parent / "js"

LLM_EVAL_CONFIG = {
    "api_provider": "openai",
    "models": ["model-a", "org/model-b"],
    "api_url": "http://localhost:11434",
    "model_args": {"temperature": 0.0, "seed": 42},
    "prompt_strat": "default",
    "prompt_template": "Given {data}, annotate {text}.\n0: Wrong\n1: Other",
    "system_msg": "You are careful & exact <always>.",
    "annotation_overlap_allowed": True,
    "annotation_granularity": "chars",
    "span_matching": "normalized",
    "annotation_span_categories": [
        {
            "name": "Wrong",
            "color": "rgb(214, 39, 40)",
            "description": "A wrong fact",
            "reason_presets": [
                {"label": "Minor", "group": "Severity"},
                {"label": "Major", "code": "Maj", "group": "Severity"},
                {"label": "In the source", "code": "InSource"},
            ],
            "note": "a key without a form field",
        },
        {"name": "Other", "color": "rgb(102, 102, 102)", "description": "Anything else"},
    ],
    "extra_args": {"with_reason": True, "with_occurence_index": True, "remove_suffix": '"', "level": "3"},
    "flags": ["Is it fluent?"],
    "options": [{"label": "Quality", "values": ["good", "bad"]}],
    "sliders": [{"label": "Score", "min": 0, "max": 10, "step": 1}],
    "text_fields": ["Comment"],
    "text_lists": [
        {
            "label": "Missing facts",
            "description": "One fact per item.",
            "empty_confirmation": True,
            "empty_label": "Nothing missing",
            "max_items": 3,
            "choice_groups": [{"label": "Important", "options": [{"label": "Yes", "code": "Imp"}, "No"]}],
        }
    ],
    "extra_fields_prompt_template": "Answer the flags: {text}",
    "custom_key": "kept through the base config",
}

LLM_EVAL_PLAIN = {
    "api_provider": "openai",
    "models": ["model-a"],
    "prompt_template": "Annotate {text}.",
    "annotation_span_categories": [{"name": "Wrong", "color": "rgb(214, 39, 40)", "description": "A wrong fact"}],
    "extra_args": {"with_reason": False},
}

# reason presets with reasons off: no saved config has this, the form must still show the presets
LLM_EVAL_PRESETS_NO_REASON = {
    "api_provider": "openai",
    "models": ["model-a"],
    "prompt_template": "Annotate {text}.",
    "annotation_span_categories": [
        {
            "name": "Wrong",
            "color": "rgb(214, 39, 40)",
            "description": "A wrong fact",
            "reason_presets": [{"label": "Minor"}],
        }
    ],
    "extra_args": {"with_reason": False},
}

LLM_GEN_CONFIG = {
    "api_provider": "ollama",
    "model": "llama3.3:70b",
    "api_url": "http://localhost:11434/",
    "model_args": {"num_ctx": 32768, "temperature": 1.0},
    "system_msg": "You are an expert.",
    "start_with": 'Sure, here is the output:\n"',
    "extra_args": {"remove_suffix": '"'},
    "prompt_strat": "default",
    "prompt_template": "Summarize {data}.",
}

CROWDSOURCING_CONFIG = {
    "annotator_instructions": "Mark the errors.",
    "final_message": "Thanks.",
    "examples_per_batch": 5,
    "annotators_per_example": 2,
    "idle_time": 60,
    "annotation_granularity": "words",
    "annotation_overlap_allowed": True,
    "annotate_reason": True,
    "service": "local",
    "sort_order": "keep-all",
    "annotation_span_categories": [
        {
            "name": "Wrong",
            "color": "rgb(214, 39, 40)",
            "description": "A wrong fact",
            "reason_presets": [{"label": "Severe", "group": "S"}, {"label": "NotSevere", "group": "S"}],
        },
        {"name": "Other", "color": "rgb(102, 102, 102)", "description": "Anything else"},
    ],
    "flags": ["Is it fluent?"],
    "options": [{"label": "Quality", "values": ["good", "bad"]}],
    "sliders": [{"label": "Score", "min": 0, "max": 10, "step": 1}],
    "text_fields": ["Comment"],
    "text_lists": [{"label": "Missing facts", "description": "One per item.", "choice_groups": []}],
    "skip": {"label": "Skip it", "reason": True},
}

CONFIGS = {
    "llm_eval": {
        "full.yaml": LLM_EVAL_CONFIG,
        "plain.yaml": LLM_EVAL_PLAIN,
        "presets-no-reason.yaml": LLM_EVAL_PRESETS_NO_REASON,
    },
    "llm_gen": {"full.yaml": LLM_GEN_CONFIG},
    # "full.yaml" is also an LLM eval config: the preset list holds both; its unknown key is not imported
    "crowdsourcing": {"human.yaml": CROWDSOURCING_CONFIG, "full.yaml": {**CROWDSOURCING_CONFIG, "custom_key": "x"}},
}


def write_configs(base, monkeypatch):
    dirs = {
        "llm_eval": ("LLM_EVAL_CONFIG_DIR", base / "llm-eval"),
        "llm_gen": ("LLM_GEN_CONFIG_DIR", base / "llm-gen"),
        "crowdsourcing": ("CROWDSOURCING_CONFIG_DIR", base / "crowdsourcing"),
    }
    for mode, (attr, path) in dirs.items():
        path.mkdir(parents=True)
        for name, config in CONFIGS[mode].items():
            (path / name).write_text(yaml.safe_dump(config, allow_unicode=True))
        monkeypatch.setattr(workflows, attr, path)


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    """The three new-campaign pages, and the answers of the import route, in one directory."""
    keep = os.environ.get("FORM_PAGES_DIR")
    out = Path(keep) if keep else tmp_path_factory.mktemp("form-pages")
    out.mkdir(parents=True, exist_ok=True)
    monkeypatch = pytest.MonkeyPatch()
    try:
        write_configs(tmp_path_factory.mktemp("form-configs"), monkeypatch)
        monkeypatch.setattr(workflows, "get_local_dataset_overview", lambda app: {})
        monkeypatch.setattr(workflows, "get_model_outputs_overview", lambda app, datasets: {})
        monkeypatch.setattr(workflows, "get_available_data", lambda app, datasets: {})
        monkeypatch.setattr(workflows, "generate_default_id", lambda *args, **kwargs: "new-campaign")
        app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": ""})
        with app.test_client() as client:
            for page, url in [
                ("llm_eval", "/llm_eval/new"),
                ("llm_gen", "/llm_gen/new"),
                ("crowdsourcing", "/crowdsourcing/new"),
            ]:
                response = client.get(url)
                assert response.status_code == 200, url
                (out / f"{page}.html").write_bytes(response.data)
            imports = {
                name: client.post("/llm_eval/import_crowdsourcing_config", json={"name": name}).get_json()
                for name in CONFIGS["crowdsourcing"]
            }
        (out / "imports.json").write_text(json.dumps(imports))
        (out / "configs.json").write_text(json.dumps(CONFIGS))
    finally:
        monkeypatch.undo()
    return out


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(not (JS_TESTS / "node_modules" / "jsdom").is_dir(), reason="run `npm ci` in tests/js first")
@pytest.mark.parametrize("script", sorted(p.name for p in JS_TESTS.glob("test_form_*.js")))
def test_form_page_js(pages, script):
    result = subprocess.run(["node", str(JS_TESTS / script), str(pages)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
