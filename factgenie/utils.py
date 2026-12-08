#!/usr/bin/env python3
import copy
import json
import logging
import os
import queue
import urllib
from pathlib import Path

import yaml
from flask import jsonify, render_template_string
from pydantic import ValidationError
from slugify import slugify
from tqdm import tqdm

from factgenie import (
    CROWDSOURCING_CONFIG_DIR,
    DATASET_CONFIG_PATH,
    DEFAULT_PROMPTS_CONFIG_PATH,
    LLM_EVAL_CONFIG_DIR,
    LLM_GEN_CONFIG_DIR,
    MAIN_CONFIG_PATH,
    RESOURCES_CONFIG_PATH,
)
import factgenie.access as access
from factgenie.campaign import CampaignMode

logger = logging.getLogger("factgenie")


def success(message=None):
    resp = jsonify(success=True, message=message)
    return resp


def error(err, **extra):
    resp = jsonify(success=False, error=err, **extra)
    return resp


def is_plain_filename(name):
    """Whether `name` is a bare file name: a non-empty string without a path separator, `..` or a NUL."""
    if not isinstance(name, str) or not name or name in (".", ".."):
        return False
    return not any(c in name for c in ("/", "\\", "\0")) and ".." not in name


def get_mode_from_path(path):
    # if path begins with /llm_eval, return llm_eval
    # else if path begins with /llm_gen, return llm_gen
    if path.startswith("/llm_eval"):
        return CampaignMode.LLM_EVAL
    elif path.startswith("/llm_gen"):
        return CampaignMode.LLM_GEN


def load_resources_config():
    with open(RESOURCES_CONFIG_PATH) as f:
        config = yaml.safe_load(f)

    return config


def load_dataset_config():
    if not DATASET_CONFIG_PATH.exists():
        with open(DATASET_CONFIG_PATH, "w") as f:
            logger.info("Creating an empty dataset config file")
            f.write("---\n")

    with open(DATASET_CONFIG_PATH) as f:
        config = yaml.safe_load(f)

    # slugify all keys
    if config is not None:
        config = {slugify(k): v for k, v in config.items()}

    if config is None:
        config = {}

    return config


def load_default_prompts():
    with open(DEFAULT_PROMPTS_CONFIG_PATH, "r") as f:
        prompts = yaml.safe_load(f)

    return prompts


def save_dataset_config(config):
    with open(DATASET_CONFIG_PATH, "w") as f:
        yaml.dump(config, f, indent=2, allow_unicode=True)


def load_app_config():
    with open(MAIN_CONFIG_PATH) as f:
        return yaml.safe_load(f) or {}


def save_app_config(config):
    with open(MAIN_CONFIG_PATH, "w") as f:
        yaml.dump(config, f, indent=2, allow_unicode=True)


class AppConfigError(ValueError):
    pass


LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def merged_app_config(current, update):
    """`current` (the content of config.yml) with the keys of the settings page from `update` put in.

    Keys the settings page does not own stay as they are. An unknown key or a value of the wrong type is an
    AppConfigError and nothing is changed. An empty password keeps the stored one.
    """
    if not isinstance(update, dict):
        raise AppConfigError("The settings must be a JSON object.")

    sections = {
        "logging": {"level": str, "flask_debug": bool},
        "login": {"active": bool, "public_pages": list, "username": str, "password": str},
        "api_keys": None,  # any names, string values
    }
    top = {"host_prefix": str, "annotator_aliases": list}

    unknown = sorted(set(update) - set(sections) - set(top))
    if unknown:
        raise AppConfigError(f"Unknown setting: {', '.join(unknown)}.")

    merged = copy.deepcopy(current or {})

    for key, kind in top.items():
        if key in update:
            if not isinstance(update[key], kind):
                raise AppConfigError(f"Setting {key} has the wrong type.")
            merged[key] = update[key]

    for section, fields in sections.items():
        if section not in update:
            continue
        values = update[section]
        if not isinstance(values, dict):
            raise AppConfigError(f"Setting {section} must be an object.")
        target = dict(merged.get(section) or {})
        for name, value in values.items():
            if fields is None:
                if not isinstance(value, str):
                    raise AppConfigError(f"Setting {section}.{name} must be a string.")
            elif name not in fields:
                raise AppConfigError(f"Unknown setting: {section}.{name}.")
            elif not isinstance(value, fields[name]):
                raise AppConfigError(f"Setting {section}.{name} has the wrong type.")
            if section == "login" and name == "password" and value == "":
                continue
            target[name] = value
        merged[section] = target

    if any(not isinstance(word, str) for word in merged.get("annotator_aliases") or []):
        raise AppConfigError("Annotator aliases must be words.")
    level = (merged.get("logging") or {}).get("level", "INFO")
    if level not in LOG_LEVELS:
        raise AppConfigError(f"Unknown logging level {level}.")
    login = merged.get("login") or {}
    try:
        login["public_pages"] = sorted(access.public_pages(login))
    except ValueError as e:
        raise AppConfigError(str(e))
    if login.get("active") and not (login.get("username") and login.get("password")):
        raise AppConfigError("Password protection needs a username and a password.")

    return merged


# source: https://github.com/lhotse-speech/lhotse/blob/bc2c0a294b1437b90d1581d4f214348d2f8bfc12/lhotse/utils.py#L465
def resumable_download(
    url,
    filename,
    force_download,
    completed_file_size=None,
    missing_ok=True,
):
    os.makedirs(os.path.dirname(filename), exist_ok=True)

    # Check if the file exists and get its size
    file_exists = os.path.exists(filename)
    if file_exists:
        if force_download:
            logging.info(f"Removing existing file and downloading from scratch because force_download=True: {filename}")
            os.unlink(filename)
            file_size = 0
        else:
            file_size = os.path.getsize(filename)

        if completed_file_size and file_size == completed_file_size:
            return
    else:
        file_size = 0

    # Set the request headers to resume downloading
    # Also set user-agent header to stop picky servers from complaining with 403
    ua_headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_12_4) AppleWebKit/603.1.30 (KHTML, like Gecko) Version/10.1 Safari/603.1.30",
    }

    headers = {
        "Range": "bytes={}-".format(file_size),
        **ua_headers,
    }

    # Create a request object with the URL and headers
    req = urllib.request.Request(url, headers=headers)

    # Open the file for writing in binary mode and seek to the end
    # r+b is needed in order to allow seeking at the beginning of a file
    # when downloading from scratch
    mode = "r+b" if file_exists else "wb"
    with open(filename, mode) as f:

        def _download(rq, size):
            f.seek(size, 0)
            # just in case some garbage was written to the file, truncate it
            f.truncate()

            # Open the URL and read the contents in chunks
            with urllib.request.urlopen(rq) as response:
                chunk_size = 1024
                total_size = int(response.headers.get("content-length", 0)) + size
                with tqdm(
                    total=total_size,
                    initial=size,
                    unit="B",
                    unit_scale=True,
                    desc=str(filename),
                ) as pbar:
                    while True:
                        chunk = response.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        pbar.update(len(chunk))

        try:
            _download(req, file_size)
        except urllib.error.HTTPError as e:
            # "Request Range Not Satisfiable" means the requested range
            # starts after the file ends OR that the server does not support range requests.
            if e.code == 404 and missing_ok:
                logging.warning(f"{url} does not exist (error 404). Skipping this file.")
                if Path(filename).is_file():
                    os.remove(filename)
            elif e.code == 416:
                content_range = e.headers.get("Content-Range", None)
                if content_range is None:
                    # sometimes, the server actually supports range requests
                    # but does not return the Content-Range header with 416 code
                    # This is out of spec, but let us check twice for pragmatic reasons.
                    head_req = urllib.request.Request(url, method="HEAD")
                    head_res = urllib.request.urlopen(head_req)
                    if head_res.headers.get("Accept-Ranges", "none") != "none":
                        content_length = head_res.headers.get("Content-Length")
                        content_range = f"bytes */{content_length}"

                if content_range == f"bytes */{file_size}":
                    # If the content-range returned by server also matches the file size,
                    # then the file is already downloaded
                    logging.info(f"File already downloaded: {filename}")
                else:
                    logging.info("Server does not support range requests - attempting downloading from scratch")
                    _download(urllib.request.Request(url, headers=ua_headers), 0)
            else:
                raise e


def check_login(app, username, password):
    c_username = app.config["login"]["username"]
    c_password = app.config["login"]["password"]
    assert isinstance(c_username, str) and isinstance(
        c_password, str
    ), "Invalid login credentials 'username' and 'password' should be strings. Escape them with quotes in the yaml config."
    return username == c_username and password == c_password


def save_config(filename, config, mode):
    # https://github.com/yaml/pyyaml/issues/121#issuecomment-1018117110
    def yaml_multiline_string_pipe(dumper, data):
        text_list = [line.rstrip() for line in data.splitlines()]
        fixed_data = "\n".join(text_list)
        if len(text_list) > 1:
            return dumper.represent_scalar("tag:yaml.org,2002:str", fixed_data, style="|")
        return dumper.represent_scalar("tag:yaml.org,2002:str", fixed_data)

    yaml.add_representer(str, yaml_multiline_string_pipe)

    if mode == CampaignMode.LLM_EVAL:
        save_dir = LLM_EVAL_CONFIG_DIR
    elif mode == CampaignMode.LLM_GEN:
        save_dir = LLM_GEN_CONFIG_DIR
    else:
        save_dir = CROWDSOURCING_CONFIG_DIR

    with open(os.path.join(save_dir, filename), "w") as f:
        yaml.dump(config, f, indent=2, allow_unicode=True)


def render_from_folder(template_path, custom_folder, **context):
    template_file = os.path.join(custom_folder, template_path)
    with open(template_file, "r") as f:
        template_content = f.read()
    return render_template_string(template_content, **context)
