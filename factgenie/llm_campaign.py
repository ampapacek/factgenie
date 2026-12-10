#!/usr/bin/env python3

import ast
import datetime
import difflib
import json
import logging
import os
import shutil
import time
import traceback

import pandas as pd
import requests
import urllib3
from flask import jsonify
from slugify import slugify

import factgenie.campaign_config as campaign_config
import factgenie.utils as utils
import factgenie.workflows as workflows
from factgenie import CAMPAIGN_DIR, OUTPUT_DIR, TEMPLATES_DIR
from factgenie.campaign import CampaignMode, CampaignStatus, ExampleStatus

logger = logging.getLogger("factgenie")
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"


def create_llm_campaign(app, mode, campaign_id, config, campaign_data, datasets, overwrite=False):
    campaign_id = slugify(campaign_id)

    # create a new directory
    if os.path.exists(os.path.join(CAMPAIGN_DIR, campaign_id)):
        if not overwrite:
            raise ValueError(f"Campaign {campaign_id} already exists")
        else:
            from factgenie import (
                llm_runs,  # imported here: llm_runs imports this module
            )

            llm_runs.remove_campaign_dir(os.path.join(CAMPAIGN_DIR, campaign_id))

    try:
        os.makedirs(os.path.join(CAMPAIGN_DIR, campaign_id, "files"), exist_ok=True)

        # create the annotation CSV
        db = generate_llm_campaign_db(app, mode, datasets, campaign_id, campaign_data, config)
        db_path = os.path.join(CAMPAIGN_DIR, campaign_id, "db.csv")
        logger.info(f"DB with {len(db)} free examples created for {campaign_id} at {db_path}")
        db.to_csv(db_path, index=False)

        # save metadata
        metadata_path = os.path.join(CAMPAIGN_DIR, campaign_id, "metadata.json")
        logger.info(f"Metadata for {campaign_id} saved at {metadata_path}")
        with open(metadata_path, "w") as f:
            json.dump(
                {
                    "id": campaign_id,
                    "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "mode": mode,
                    "status": CampaignStatus.IDLE,
                    "config": config,
                },
                f,
                indent=4,
                ensure_ascii=False,
            )
    except Exception as e:
        # cleanup
        # the folder may be missing (e.g. if it could not be created): that must not hide the original error
        shutil.rmtree(os.path.join(CAMPAIGN_DIR, campaign_id), ignore_errors=True)
        raise e


def duplicate_llm_campaign(app, mode, campaign_id, new_campaign_id):
    # copy the directory except for the annotations
    old_campaign_dir = os.path.join(CAMPAIGN_DIR, campaign_id)
    new_campaign_dir = os.path.join(CAMPAIGN_DIR, new_campaign_id)

    # if new campaign dir exists, return error
    if os.path.exists(new_campaign_dir):
        return utils.error("Campaign already exists")

    shutil.copytree(old_campaign_dir, new_campaign_dir, ignore=shutil.ignore_patterns("files"))

    # copy the db
    old_db = pd.read_csv(os.path.join(old_campaign_dir, "db.csv"))
    new_db = old_db.copy()
    new_db["status"] = ExampleStatus.FREE

    # clean the columns
    new_db["annotator_id"] = ""
    new_db["start"] = None
    new_db["end"] = None

    new_db.to_csv(os.path.join(new_campaign_dir, "db.csv"), index=False)

    # update the metadata
    metadata_path = os.path.join(new_campaign_dir, "metadata.json")
    with open(metadata_path) as f:
        metadata = json.load(f)

    metadata["id"] = new_campaign_id
    metadata["created"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    metadata["status"] = CampaignStatus.IDLE

    with open(metadata_path, "w") as f:
        json.dump(metadata, f, indent=4, ensure_ascii=False)

    return utils.success()


def generate_llm_campaign_db(app, mode, datasets, campaign_id, campaign_data, config):
    """One free row per example (llm_gen) or per output and judge (llm_eval). A judge is an annotator group: the row
    of `models[i]` has `annotator_group` i (`campaign_config.judge_config`)."""
    judges = len(config["models"]) if mode == CampaignMode.LLM_EVAL else 1
    all_examples = []

    for c in campaign_data:
        dataset = datasets[c["dataset"]]

        # for llm_gen, setup_id based on the generation model
        if mode == CampaignMode.LLM_EVAL:
            setup_id = c["setup_id"]
            ids = workflows.get_output_ids(app, dataset.id, c["split"], setup_id)
        elif mode == CampaignMode.LLM_GEN:
            setup_id = campaign_id
            ids = list(range(dataset.get_example_count(c["split"])))

        for group in range(judges):
            for i in ids:
                all_examples.append(
                    {
                        "dataset": c["dataset"],
                        "split": c["split"],
                        "example_idx": i,
                        "setup_id": setup_id,
                        "annotator_group": group,
                    }
                )

    df = pd.DataFrame.from_records(all_examples)
    groups = df.pop("annotator_group") if not df.empty else 0

    df["annotator_id"] = ""
    df["annotator_group"] = groups
    df["status"] = ExampleStatus.FREE
    df["start"] = None
    df["end"] = None

    return df


def fetch_openrouter_model_ids(timeout=10):
    response = requests.get(OPENROUTER_MODELS_URL, headers={"Accept": "application/json"}, timeout=timeout)
    response.raise_for_status()

    payload = response.json()
    models = payload.get("data")
    if not isinstance(models, list):
        raise ValueError("OpenRouter response did not contain a valid `data` list.")

    model_ids = []
    for model in models:
        model_id = model.get("id")
        if isinstance(model_id, str) and model_id:
            model_ids.append(model_id)

    if not model_ids:
        raise ValueError("OpenRouter response did not contain any model IDs.")

    return sorted(set(model_ids))


def suggest_openrouter_models(model_name, model_ids, limit=3):
    normalized_to_original = {model_id.lower(): model_id for model_id in model_ids}
    lower_matches = difflib.get_close_matches(model_name.lower(), normalized_to_original.keys(), n=limit, cutoff=0.5)
    return [normalized_to_original[match] for match in lower_matches]


def load_additional_context_for_example(app, dataset_id, split, example_idx, config):
    """The outputs of the `additional_context_sources` setups for one example, as {field: output}.

    An example without the output gets an empty string, so the run goes on (with a warning in the log).
    """
    context = {}
    for source in (config or {}).get("additional_context_sources") or []:
        output = workflows.get_output_for_setup(
            dataset_id, split, example_idx, source["setup_id"], app=app, force_reload=False
        )
        if output is None:
            logger.warning(
                f"No output {source['setup_id']!r} for {dataset_id}/{split}/{example_idx}: "
                f"{{context[{source['field']}]}} is empty."
            )
            context[source["field"]] = ""
            continue
        context[source["field"]] = output["output"]
    return context


def validate_openrouter_model(model_name):
    model_name = (model_name or "").strip()

    if not model_name:
        return {
            "available": False,
            "lookup_failed": False,
            "suggestions": [],
            "message": "Please enter an OpenRouter model name.",
        }

    try:
        model_ids = fetch_openrouter_model_ids()
    except (requests.RequestException, ValueError) as exc:
        logger.warning(f"OpenRouter model lookup failed for {model_name}: {exc}")
        return {
            "available": False,
            "lookup_failed": True,
            "suggestions": [],
            "message": f"Could not verify OpenRouter model availability: {exc}",
        }

    if model_name in model_ids:
        return {
            "available": True,
            "lookup_failed": False,
            "suggestions": [],
            "message": f"OpenRouter model `{model_name}` is available.",
        }

    suggestions = suggest_openrouter_models(model_name, model_ids)
    message = f"OpenRouter model `{model_name}` was not found in the OpenRouter model list."
    if suggestions:
        message += " Did you mean: " + ", ".join(f"`{suggestion}`" for suggestion in suggestions) + "?"

    return {
        "available": False,
        "lookup_failed": False,
        "suggestions": suggestions,
        "message": message,
    }


def parse_llm_gen_config(config, base=None, warnings=None):
    return campaign_config.from_form(config, CampaignMode.LLM_GEN, base, warnings)


def parse_llm_eval_config(config, base=None, warnings=None):
    return campaign_config.from_form(config, CampaignMode.LLM_EVAL, base, warnings)


def parse_campaign_config(config):
    def parse_value(value):
        # the edit dialog sends text: true/false in any case are yes/no values, as a JSON-like
        # spelling is easy to type and Python's literal syntax only knows True/False
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        try:
            # Try to parse the value as a literal (int, list, dict, etc.)
            parsed_value = ast.literal_eval(value)
            return parsed_value
        except (ValueError, SyntaxError):
            # If parsing fails, return the value as a string
            return value

    parsed_config = {key: parse_value(value) for key, value in config.items()}
    return parsed_config


def save_generation_outputs(app, campaign_id, setup_id):
    """
    Load the files from the `GENERATIONS_DIR` and save them in the appropriate subdirectory in `OUTPUT_DIR`.
    """

    campaign = workflows.load_campaign(app, campaign_id)
    metadata = campaign.metadata

    # load the metadata
    with open(CAMPAIGN_DIR / campaign_id / "metadata.json") as f:
        metadata = json.load(f)

    # load the outputs
    outputs = []

    for file in os.listdir(CAMPAIGN_DIR / campaign_id / "files"):
        if file.endswith(".jsonl"):
            with open(CAMPAIGN_DIR / campaign_id / "files" / file) as f:
                for line in f:
                    record = json.loads(line)
                    # replace the campaign_id with the desired setup_id
                    record["setup_id"] = setup_id

                    outputs.append(record)

    # save the outputs
    path = OUTPUT_DIR / setup_id
    os.makedirs(path, exist_ok=True)

    with open(path / f"{campaign_id}.jsonl", "w") as f:
        for example in outputs:
            f.write(json.dumps(example, ensure_ascii=False) + "\n")

    return utils.success()
