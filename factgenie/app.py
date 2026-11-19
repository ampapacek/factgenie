#!/usr/bin/env python3
import datetime
import json
import logging
import os
import shutil
import threading
import traceback
import urllib.parse
from math import isnan

from flask import (
    Flask,
    Response,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
)
from slugify import slugify
from werkzeug.middleware.proxy_fix import ProxyFix

import factgenie.analysis as analysis
import factgenie.annotators as annotators
import factgenie.campaign_config as campaign_config
import factgenie.crowdsourcing as crowdsourcing
import factgenie.llm_campaign as llm_campaign
import factgenie.llm_runs as llm_runs
import factgenie.utils as utils
import factgenie.workflows as workflows
from factgenie import CAMPAIGN_DIR, INPUT_DIR, PACKAGE_DIR, STATIC_DIR, TEMPLATES_DIR
from factgenie.campaign import CampaignMode, CampaignStatus, ExampleStatus
from factgenie.models import ModelFactory
from factgenie.prompting import extra_fields

app = Flask("factgenie", template_folder=TEMPLATES_DIR, static_folder=STATIC_DIR)
app.db = {}
app.db["datasets_obj"] = {}
app.db["annotation_index"] = None
app.db["annotation_index_cache"] = {}
app.db["output_index"] = None
app.db["output_index_cache"] = {}
# reentrant: the idle check holds it and clears rows through a store transaction, which takes it again
app.db["lock"] = threading.RLock()
app.wsgi_app = ProxyFix(app.wsgi_app, x_host=1)

logger = logging.getLogger("factgenie")


# -----------------
# Jinja filters
# -----------------
@app.template_filter("ctime")
def timectime(timestamp):
    try:
        s = datetime.datetime.fromtimestamp(timestamp)
        return s.strftime("%Y-%m-%d %H:%M:%S")
    except:
        return timestamp


@app.template_filter("elapsed")
def time_elapsed(batch):
    start_timestamp = batch["start"]
    end_timestamp = batch["end"]
    try:
        if end_timestamp:
            s = datetime.datetime.fromtimestamp(start_timestamp)
            e = datetime.datetime.fromtimestamp(end_timestamp)
            diff = str(e - s)
            return diff.split(".")[0]
        else:

            s = datetime.datetime.fromtimestamp(start_timestamp)
            diff = str(datetime.datetime.now() - s)
            return diff.split(".")[0]
    except:
        return ""


@app.template_filter("annotate_url")
def annotate_url(current_url):
    # get the base url (without any "browse", "crowdsourcing" or "crowdsourcing/campaign" in it)
    parsed = urllib.parse.urlparse(current_url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"
    host_prefix = app.config["host_prefix"]
    return f"{base_url}{host_prefix}/annotate"


@app.template_filter("prettify_json")
def prettify_json(value):
    return json.dumps(value, sort_keys=True, indent=4, separators=(",", ": "), ensure_ascii=False)


# -----------------
# Decorators
# -----------------
# Very simple decorator to protect routes


def is_view_allowed(path):
    # if view pages are locked, do not allow any page
    if app.config["login"].get("lock_view_pages", True):
        return False

    # otherwise allow to view the main page, browse and analyze pages
    if path == "/" or path.startswith("/browse") or path.startswith("/analyze"):
        return True

    # and lock the rest of pages
    return False


def login_required(f):
    def wrapper(*args, **kwargs):
        # the browse/analyze pages are allowed without login
        if app.config["login"]["active"] and not is_view_allowed(request.path):
            auth = request.cookies.get("auth")
            if not auth:
                return redirect(app.config["host_prefix"] + "/login")
            username, password = auth.split(":")
            if not utils.check_login(app, username, password):
                return redirect(app.config["host_prefix"] + "/login")

        return f(*args, **kwargs)

    wrapper.__name__ = f.__name__
    return wrapper


# -----------------
# Flask endpoints
# -----------------
@app.route("/", methods=["GET", "POST"])
@login_required
def index():
    logger.info(f"Main page loaded")

    dim_unaccessible_pages = app.config["login"]["active"] and app.config["login"].get("lock_view_pages") == False

    return render_template(
        "pages/index.html",
        host_prefix=app.config["host_prefix"],
        dim_unaccessible_pages=dim_unaccessible_pages,
    )


@app.route("/analyze", methods=["GET", "POST"])
@login_required
def analyze():
    campaigns = workflows.get_sorted_campaign_list(
        app, modes=[CampaignMode.CROWDSOURCING, CampaignMode.LLM_EVAL, CampaignMode.EXTERNAL]
    )

    return render_template(
        "pages/analyze.html",
        campaigns=campaigns,
        host_prefix=app.config["host_prefix"],
    )


@app.route("/analyze/detail/<campaign_id>", methods=["GET", "POST"])
@login_required
def analyze_detail(campaign_id):
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)

    statistics = analysis.compute_statistics(app, campaign)

    return render_template(
        "pages/analyze_detail.html",
        statistics=statistics,
        campaign=campaign,
        host_prefix=app.config["host_prefix"],
    )


def annotator_registry(campaign):
    return annotators.Registry(campaign.dir, app.config.get("annotator_aliases") or [])


def render_access_page(campaign_id, annotator_id):
    # an unknown but usable name is offered for registration; empty or reserved names are not shown
    prefill_id = "" if annotators.is_reserved(annotator_id) else annotator_id
    host_prefix = app.config["host_prefix"]
    return render_template(
        "crowdsourcing/annotate_auth.html",
        host_prefix=host_prefix,
        campaign_id=campaign_id,
        prefill_id=prefill_id,
        redirect_template=f"{host_prefix}/annotate/{urllib.parse.quote(campaign_id)}?annotatorId=__ANNOTATOR__",
    )


@app.route("/annotate/<campaign_id>", methods=["GET", "POST"])
def annotate(campaign_id):
    workflows.refresh_indexes(app)

    # only for preview purposes, batch index is otherwise randomly generated
    batch_idx = request.args.get("batch_idx", None)
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)

    service = campaign.metadata["config"]["service"]
    service_ids = crowdsourcing.get_service_ids(service, request.args)
    preferences = {"hide_instructions_next_time": False}

    if batch_idx is not None:
        # the operator's preview of a given batch: never assigned, never saved
        service_ids["annotator_id"] = annotators.PREVIEW_ID
    elif service == "local":
        entry = annotator_registry(campaign).get(service_ids["annotator_id"])
        if entry is None:
            return render_access_page(campaign_id, service_ids["annotator_id"])
        service_ids["annotator_id"] = entry["id"]
        preferences["hide_instructions_next_time"] = entry["hide_instructions_next_time"]
    elif service_ids["annotator_id"] != annotators.PREVIEW_ID:
        # Prolific and MTurk annotators get their entry at first sight
        entry = annotator_registry(campaign).ensure(service_ids["annotator_id"])
        service_ids["annotator_id"] = entry["id"]
        preferences["hide_instructions_next_time"] = entry["hide_instructions_next_time"]

    metadata = campaign.metadata
    show_saved_items = request.args.get("show_saved_items") == "1"
    annotation_set = crowdsourcing.get_annotator_batch(
        app, campaign, service_ids, batch_idx=batch_idx, show_saved_items=show_saved_items
    )

    if not annotation_set:
        # no more available examples
        return render_template(
            "crowdsourcing/closed.html",
            host_prefix=app.config["host_prefix"],
        )

    return utils.render_from_folder(
        f"annotate.html",
        custom_folder=f"{PACKAGE_DIR}/campaigns/{campaign.campaign_id}/pages",
        host_prefix=app.config["host_prefix"],
        annotation_set=annotation_set,
        annotator_id=service_ids["annotator_id"],
        is_preview=service_ids["annotator_id"] == annotators.PREVIEW_ID,
        show_saved_items=show_saved_items,
        annotator_preferences=preferences,
        metadata=metadata,
    )


def load_human_campaign(campaign_id):
    campaign = workflows.load_campaign(app, campaign_id=campaign_id) if campaign_id else None
    if campaign is None or campaign.metadata.get("mode") != CampaignMode.CROWDSOURCING:
        raise annotators.IdentityError("Unknown campaign.")
    return campaign


def annotator_answer(entry):
    return jsonify(
        success=True,
        annotator_id=entry["id"],
        key=entry["key"],
        hide_instructions_next_time=entry["hide_instructions_next_time"],
    )


@app.route("/annotator/exists", methods=["GET"])
def annotator_exists():
    try:
        campaign = load_human_campaign(request.args.get("campaign_id"))
    except annotators.IdentityError as e:
        return utils.error(str(e))
    entry = annotator_registry(campaign).get(request.args.get("annotator_id"))
    return jsonify(success=True, exists=entry is not None, annotator_id=entry["id"] if entry else None)


@app.route("/annotator/register", methods=["POST"])
@app.route("/annotator/login", methods=["POST"])
@app.route("/annotator/update_preferences", methods=["POST"])
def annotator_action():
    data = request.get_json(silent=True) or {}
    action = request.path.rsplit("/", 1)[-1]
    try:
        registry = annotator_registry(load_human_campaign(data.get("campaign_id")))
        annotator_id = data.get("annotator_id")
        if action == "register":
            entry = registry.register(annotator_id)
            logger.info(f"Annotator {entry['id']} registered for {data.get('campaign_id')}")
        elif action == "login":
            entry = registry.get(annotator_id)
            if entry is None:
                raise annotators.IdentityError("Annotator not found. Register first.")
        else:
            entry = registry.set_hide_instructions(annotator_id, data.get("hide_instructions_next_time") is True)
    except annotators.IdentityError as e:
        return utils.error(str(e))
    return annotator_answer(entry)


@app.route("/app_config", methods=["GET"])
@login_required
def app_config():
    return render_template(
        "pages/app_config.html",
        app_config=app.config,
        host_prefix=app.config["host_prefix"],
    )


@app.route("/browse", methods=["GET", "POST"])
@login_required
def browse():
    dataset_id = request.args.get("dataset")
    split = request.args.get("split")
    example_idx = request.args.get("example_idx")
    setup_id = request.args.get("setup_id")
    ann_campaign = request.args.get("ann_campaign")

    if dataset_id and split and example_idx:
        display_example = {"dataset": dataset_id, "split": split, "example_idx": int(example_idx)}
        logger.info(f"Serving permalink {dataset_id} / {split} / {example_idx}")
    else:
        display_example = None

    workflows.refresh_indexes(app)
    datasets = workflows.get_local_dataset_overview(app)
    datasets = {k: v for k, v in datasets.items() if v["enabled"]}

    if not datasets:
        return render_template(
            "pages/no_datasets.html",
            host_prefix=app.config["host_prefix"],
        )
    return render_template(
        "pages/browse.html",
        display_example=display_example,
        highlight_setup_id=setup_id,
        highlight_ann_campaign=ann_campaign,
        datasets=datasets,
        host_prefix=app.config["host_prefix"],
    )


@app.route("/clear_campaign", methods=["POST"])
@login_required
def clear_campaign():
    data = request.get_json()
    campaign_id = data.get("campaignId")

    campaign = workflows.load_campaign(app, campaign_id=campaign_id)

    if campaign.metadata.get("mode") in (CampaignMode.LLM_EVAL, CampaignMode.LLM_GEN):
        try:
            llm_runs.clear_outputs(campaign)
        except llm_runs.RunActive as e:
            return utils.error(str(e))
    else:
        campaign.clear_all_outputs()
        # clearing is a reset: old links go to the access page again and keys restart at a1
        annotator_registry(campaign).clear()

    return utils.success()


@app.route("/clear_output", methods=["GET", "POST"])
@login_required
def clear_output():
    data = request.get_json()
    campaign_id = data.get("campaignId")
    idx = int(data.get("idx"))

    campaign = workflows.load_campaign(app, campaign_id=campaign_id)

    if campaign.metadata.get("mode") in (CampaignMode.LLM_EVAL, CampaignMode.LLM_GEN):
        try:
            llm_runs.clear_outputs(campaign, idx)
        except llm_runs.RunActive as e:
            return utils.error(str(e))
    else:
        campaign.clear_output(idx)

    return utils.success()


@app.route("/crowdsourcing", methods=["GET", "POST"])
@login_required
def crowdsourcing_page():
    llm_configs = workflows.load_configs(mode=CampaignMode.LLM_EVAL)
    crowdsourcing_configs = workflows.load_configs(mode=CampaignMode.CROWDSOURCING)
    campaigns = workflows.get_sorted_campaign_list(app, modes=[CampaignMode.CROWDSOURCING])

    return render_template(
        "pages/crowdsourcing.html",
        campaigns=campaigns,
        llm_configs=llm_configs,
        crowdsourcing_configs=crowdsourcing_configs,
        is_password_protected=app.config["login"]["active"],
        host_prefix=app.config["host_prefix"],
    )


@app.route("/crowdsourcing/detail/<campaign_id>", methods=["GET", "POST"])
@login_required
def crowdsourcing_detail(campaign_id):
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    overview = campaign.get_overview()
    stats = campaign.get_stats()

    return render_template(
        "pages/crowdsourcing_detail.html",
        mode=CampaignMode.CROWDSOURCING,
        campaign_id=campaign_id,
        overview=overview,
        stats=stats,
        metadata=campaign.metadata,
        host_prefix=app.config["host_prefix"],
    )


@app.route("/crowdsourcing/create", methods=["POST"])
@login_required
def crowdsourcing_create():
    data = request.get_json()

    campaign_id = slugify(data.get("campaignId"))
    campaign_data = data.get("campaignData")
    config = data.get("config")

    warnings = []

    try:
        config = crowdsourcing.parse_crowdsourcing_config(config, data.get("baseConfig"), warnings)
        crowdsourcing.create_crowdsourcing_campaign(app, campaign_id, config, campaign_data)
        workflows.load_campaign(app, campaign_id=campaign_id)
    except campaign_config.ConfigError as e:
        return utils.error(str(e))
    except Exception as e:
        traceback.print_exc()
        return utils.error(f"Error while creating campaign: {e}")

    return jsonify(success=True, warnings=warnings)


@app.route("/crowdsourcing/new", methods=["GET", "POST"])
@login_required
def crowdsourcing_new():
    datasets = workflows.get_local_dataset_overview(app)
    datasets = {k: v for k, v in datasets.items() if v["enabled"]}

    available_data = workflows.get_model_outputs_overview(app, datasets)
    configs = workflows.load_configs(mode=CampaignMode.CROWDSOURCING)
    default_prompts = utils.load_default_prompts()

    default_campaign_id = workflows.generate_default_id(app=app, mode=CampaignMode.CROWDSOURCING, prefix="campaign")

    return render_template(
        "pages/crowdsourcing_new.html",
        default_campaign_id=default_campaign_id,
        default_prompts=default_prompts,
        datasets=datasets,
        available_data=available_data,
        configs=configs,
        host_prefix=app.config["host_prefix"],
    )


@app.route("/delete_campaign", methods=["POST"])
@login_required
def delete_campaign():
    data = request.get_json()
    campaign_id = data.get("campaignId")

    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if campaign is not None and campaign.metadata.get("mode") in (CampaignMode.LLM_EVAL, CampaignMode.LLM_GEN):
        try:
            llm_runs.refuse_if_alive(campaign)
        except llm_runs.RunActive as e:
            return utils.error(str(e))

    shutil.rmtree(os.path.join(CAMPAIGN_DIR, campaign_id))
    symlink_dir = os.path.join(TEMPLATES_DIR, "campaigns", campaign_id)

    if os.path.exists(symlink_dir):
        shutil.rmtree(symlink_dir)

    return utils.success()


@app.route("/delete_dataset", methods=["POST"])
@login_required
def delete_dataset():
    data = request.get_json()
    dataset_id = data.get("datasetId")
    workflows.delete_dataset(app, dataset_id)

    return utils.success()


@app.route("/delete_model_outputs", methods=["POST"])
@login_required
def delete_model_outputs():
    data = request.get_json()

    # get dataset, split, setup
    dataset_id = data.get("dataset")
    split = data.get("split")
    setup_id = data.get("setup_id")

    dataset = app.db["datasets_obj"][dataset_id]
    workflows.delete_model_outputs(dataset, split, setup_id)

    return utils.success()


@app.route("/download_dataset", methods=["POST"])
@login_required
def download_dataset():
    data = request.get_json()
    dataset_id = data.get("datasetId")

    try:
        workflows.download_dataset(app, dataset_id)
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": f"Error while downloading dataset: {e.__class__.__name__}: {e}"})

    return utils.success()


@app.route("/duplicate_config", methods=["POST"])
def duplicate_config():
    data = request.get_json()
    filename = data.get("filename")
    mode_from = data.get("modeFrom")
    mode_to = data.get("modeTo")
    campaign_id = data.get("campaignId")

    campaign_index = workflows.generate_campaign_index(app, force_reload=False)

    if mode_from == mode_to:
        campaign = campaign_index[campaign_id]
        config = campaign.metadata["config"]
    else:
        # currently we only support copying the annotation_span_categories between modes
        campaign = campaign_index[campaign_id]
        llm_config = campaign.metadata["config"]
        config = {"annotation_span_categories": llm_config["annotation_span_categories"]}

    utils.save_config(filename, config, mode=mode_to)

    return utils.success()


@app.route("/duplicate_eval", methods=["POST"])
def duplicate_eval():
    data = request.get_json()
    mode = data.get("mode")
    campaign_id = data.get("campaignId")
    new_campaign_id = slugify(data.get("newCampaignId"))

    ret = llm_campaign.duplicate_llm_campaign(app, mode, campaign_id, new_campaign_id)

    return ret


def sanitize_json(json_val):
    if isinstance(json_val, dict):
        return {k: sanitize_json(v) for k, v in json_val.items()}
    elif isinstance(json_val, list):
        return [sanitize_json(v) for v in json_val]
    elif isinstance(json_val, float) and isnan(json_val):
        return None
    else:
        return json_val


@app.route("/example", methods=["GET", "POST"])
def render_example():
    dataset_id = request.args.get("dataset")
    split = request.args.get("split")
    example_idx = max(int(request.args.get("example_idx")), 0)
    setup_id = request.args.get("setup_id", None)

    try:
        example_data = workflows.get_example_data(app, dataset_id, split, example_idx, setup_id)
        example_data = sanitize_json(example_data)
        return jsonify(example_data)
    except Exception as e:
        print("EXCEPT")
        traceback.print_exc()
        logger.error(f"Error while getting example data: {e}")
        logger.error(f"{dataset_id=}, {split=}, {example_idx=}")
        return utils.error(
            f"Error\n\t{e.__class__.__name__}: {e}\nwhile getting example data: {dataset_id=}, {split=}, {example_idx=}"
        )


@app.route("/export_campaign_outputs/<campaign_id>", methods=["GET", "POST"])
@login_required
def export_campaign_outputs(campaign_id):
    return workflows.export_campaign_outputs(campaign_id)


@app.route("/export_dataset", methods=["POST", "GET"])
@login_required
def export_dataset():
    dataset_id = request.args.get("dataset_id")

    return workflows.export_dataset(app, dataset_id)


@app.route("/export_outputs", methods=["POST", "GET"])
@login_required
def export_outputs():
    dataset_id = request.args.get("dataset")
    split = request.args.get("split")
    setup_id = request.args.get("setup_id")

    return workflows.export_outputs(app, dataset_id, split, setup_id)


@app.route("/files/<path:filename>", methods=["GET", "POST"])
def download_file(filename):
    # serving external files for datasets
    return send_from_directory(INPUT_DIR, filename)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]
        if utils.check_login(app, username, password):
            # redirect to the home page ("/")
            resp = make_response(redirect(app.config["host_prefix"] + "/"))
            resp.set_cookie("auth", f"{username}:{password}", path="/")
            return resp
        else:
            return "Login failed", 401
    return render_template("pages/login.html", host_prefix=app.config["host_prefix"])


@app.route("/logout", methods=["GET"])
def logout():
    resp = make_response(redirect(app.config["host_prefix"] + "/"))
    resp.set_cookie("auth", "", expires=0, path="/")
    return resp


@app.route("/llm_eval", methods=["GET", "POST"])
@app.route("/llm_gen", methods=["GET", "POST"])
@login_required
def llm_campaign_page():
    mode = utils.get_mode_from_path(request.path)

    campaigns = workflows.get_sorted_campaign_list(app, modes=[mode])

    llm_configs = workflows.load_configs(mode=mode)
    crowdsourcing_configs = workflows.load_configs(mode=CampaignMode.CROWDSOURCING)

    return render_template(
        f"pages/llm_campaign.html",
        mode=mode,
        llm_configs=llm_configs,
        crowdsourcing_configs=crowdsourcing_configs,
        campaigns=campaigns,
        host_prefix=app.config["host_prefix"],
    )


@app.route("/llm_eval/create", methods=["GET", "POST"])
@app.route("/llm_gen/create", methods=["GET", "POST"])
@login_required
def llm_campaign_create():
    mode = utils.get_mode_from_path(request.path)
    data = request.get_json()

    campaign_id = slugify(data.get("campaignId"))
    campaign_data = data.get("campaignData")
    config = data.get("config")

    warnings = []

    datasets = app.db["datasets_obj"]

    try:
        if mode == CampaignMode.LLM_EVAL:
            config = llm_campaign.parse_llm_eval_config(config, data.get("baseConfig"), warnings)
        elif mode == CampaignMode.LLM_GEN:
            config = llm_campaign.parse_llm_gen_config(config, data.get("baseConfig"), warnings)

        llm_campaign.create_llm_campaign(app, mode, campaign_id, config, campaign_data, datasets)
        workflows.load_campaign(app, campaign_id=campaign_id)
    except campaign_config.ConfigError as e:
        return utils.error(str(e))
    except Exception as e:
        traceback.print_exc()
        return utils.error(f"Error while creating campaign: {e}")

    return jsonify(success=True, warnings=warnings)


@app.route("/llm_eval/import_crowdsourcing_config", methods=["POST"])
@login_required
def llm_eval_import_crowdsourcing_config():
    """The part of a saved crowdsourcing config that an LLM evaluation campaign can use, with what was left out."""
    name = (request.get_json() or {}).get("name")
    config = workflows.load_configs(mode=CampaignMode.CROWDSOURCING).get(name)
    if config is None:
        return utils.error(f"Crowdsourcing config {name} not found")

    warnings = []
    try:
        config = campaign_config.normalize(config, CampaignMode.CROWDSOURCING, warnings)
    except campaign_config.ConfigError as e:
        return utils.error(str(e))

    subset, left_out = campaign_config.llm_subset(config)
    return jsonify(success=True, config=subset, left_out=left_out, warnings=warnings)


@app.route("/llm_eval/extra_fields_prompt", methods=["POST"])
@login_required
def llm_eval_extra_fields_prompt():
    """The default follow-up prompt for the extra fields of a form payload (camelCase keys, as the form sends them)."""
    data = request.get_json() or {}
    config = {
        "flags": data.get("flags"),
        "options": data.get("options"),
        "sliders": data.get("sliders"),
        "text_fields": data.get("textFields"),
    }
    with_context = data.get("promptStrat") == "sentence_split"
    # `{annotations}` is what a saved prompt uses for the model's annotations; the strategy fills in its own field
    prompt = extra_fields.followup_prompt(config, with_context, annotations_field="annotations")
    return jsonify(prompt=prompt, enabled=extra_fields.enabled(config))


@app.route("/llm_eval/detail/<campaign_id>", methods=["GET", "POST"])
@app.route("/llm_gen/detail/<campaign_id>", methods=["GET", "POST"])
@login_required
def llm_campaign_detail(campaign_id):
    workflows.refresh_indexes(app)

    mode = utils.get_mode_from_path(request.path)
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)

    run_status = llm_runs.status(app, campaign)
    # a run whose heartbeat is too old is shown as idle
    metadata = dict(campaign.metadata, status=run_status["status"])

    # counted before the overview is read, so the page never misses a result (a repeated one is harmless)
    results_seen = len(llm_runs.finished_results(campaign))

    overview = campaign.get_overview()

    finished_examples = [x for x in overview if x["status"] == ExampleStatus.FINISHED]

    return render_template(
        f"pages/llm_campaign_detail.html",
        results_seen=results_seen,
        mode=mode,
        campaign_id=campaign_id,
        overview=overview,
        finished_examples=finished_examples,
        metadata=metadata,
        run_status=run_status,
        host_prefix=app.config["host_prefix"],
    )


@app.route("/llm_eval/new", methods=["GET", "POST"])
@app.route("/llm_gen/new", methods=["GET", "POST"])
@login_required
def llm_campaign_new():
    mode = utils.get_mode_from_path(request.path)

    datasets = workflows.get_local_dataset_overview(app)
    datasets = {k: v for k, v in datasets.items() if v["enabled"]}

    if mode == CampaignMode.LLM_EVAL:
        available_data = workflows.get_model_outputs_overview(app, datasets)
    else:
        available_data = workflows.get_available_data(app, datasets)

    # get a list of available metrics
    llm_configs = workflows.load_configs(mode=mode)
    model_apis = list(ModelFactory.get_model_apis().keys())
    prompt_strats = list(ModelFactory.get_prompt_strategies()[mode].keys())

    if "default" in prompt_strats:
        prompt_strats.remove("default")
        prompt_strats = ["default"] + prompt_strats

    default_campaign_id = workflows.generate_default_id(app, mode=mode, prefix=mode.replace("_", "-"))
    default_prompts = utils.load_default_prompts()

    return render_template(
        f"pages/llm_campaign_new.html",
        mode=mode,
        datasets=datasets,
        default_campaign_id=default_campaign_id,
        default_prompts=default_prompts,
        available_data=available_data,
        configs=llm_configs,
        crowdsourcing_configs=(
            workflows.load_configs(mode=CampaignMode.CROWDSOURCING) if mode == CampaignMode.LLM_EVAL else {}
        ),
        model_apis=model_apis,
        prompt_strats=prompt_strats,
        host_prefix=app.config["host_prefix"],
    )


@app.route("/llm_eval/run", methods=["POST"])
@app.route("/llm_gen/run", methods=["POST"])
@login_required
def llm_campaign_run():
    mode = utils.get_mode_from_path(request.path)
    data = request.get_json()
    campaign_id = data.get("campaignId")

    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if campaign is None:
        return utils.error(f"Unknown campaign {campaign_id}")

    try:
        llm_runs.start(app, campaign, mode)
    except llm_runs.AlreadyRunning as e:
        return utils.error(str(e))
    except Exception as e:
        traceback.print_exc()
        return utils.error(f"Error while running campaign: {e}")

    return jsonify(success=True, status=CampaignStatus.RUNNING)


@app.route("/llm_campaign/update_metadata", methods=["POST"])
@login_required
def llm_campaign_update_config():
    data = request.get_json()

    campaign_id = data.get("campaignId")
    config = data.get("config")

    config = llm_campaign.parse_campaign_config(config)
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    warnings = []

    try:
        config = campaign_config.normalize(config, campaign.metadata["mode"], warnings)
    except campaign_config.ConfigError as e:
        return utils.error(str(e))

    # re-reads the file under the run lock: another worker may have changed the run state since caching
    llm_runs.update_config(campaign, config)

    return jsonify(success=True, warnings=warnings)


@app.route("/llm_campaign/validate_model", methods=["POST"])
@login_required
def llm_campaign_validate_model():
    data = request.get_json() or {}
    provider = data.get("provider")
    model_name = data.get("model")

    if provider != "openrouter":
        return jsonify(
            success=True,
            available=True,
            lookup_failed=False,
            suggestions=[],
            message=None,
        )

    result = llm_campaign.validate_openrouter_model(model_name)
    return jsonify(success=True, **result)


@app.route("/llm_campaign/status/<campaign_id>", methods=["GET"])
@login_required
def llm_campaign_status(campaign_id):
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if campaign is None:
        return utils.error(f"Unknown campaign {campaign_id}")

    seen = request.args.get("seen", type=int)
    return jsonify(success=True, **llm_runs.status_with_results(app, campaign, seen))


@app.route("/llm_campaign/pause", methods=["POST"])
@login_required
def llm_campaign_pause():
    data = request.get_json()
    campaign_id = data.get("campaignId")

    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if campaign is None:
        return utils.error(f"Unknown campaign {campaign_id}")

    llm_runs.pause(app, campaign)

    return jsonify(success=True, status=CampaignStatus.IDLE)


@app.route("/manage", methods=["GET", "POST"])
@login_required
def manage():
    datasets = workflows.get_local_dataset_overview(app)

    datasets_enabled = {k: v for k, v in datasets.items() if v["enabled"]}
    model_outputs = workflows.get_model_outputs_overview(app, datasets_enabled)

    resources = utils.load_resources_config()

    # set as `downloaded` the datasets that are already downloaded
    for dataset_id in resources.keys():
        resources[dataset_id]["downloaded"] = dataset_id in datasets

    campaigns = workflows.get_sorted_campaign_list(
        app, modes=[CampaignMode.CROWDSOURCING, CampaignMode.LLM_EVAL, CampaignMode.LLM_GEN, CampaignMode.EXTERNAL]
    )

    return render_template(
        "pages/manage.html",
        datasets=datasets,
        resources=resources,
        host_prefix=app.config["host_prefix"],
        model_outputs=model_outputs,
        campaigns=campaigns,
    )


@app.route("/save_config", methods=["POST"])
def save_config():
    data = request.get_json()
    filename = data.get("filename")
    config = data.get("config")
    mode = data.get("mode")

    base = data.get("baseConfig")
    warnings = []

    try:
        if mode == CampaignMode.LLM_EVAL:
            config = llm_campaign.parse_llm_eval_config(config, base, warnings)
        elif mode == CampaignMode.LLM_GEN:
            config = llm_campaign.parse_llm_gen_config(config, base, warnings)
        elif mode == CampaignMode.CROWDSOURCING:
            config = crowdsourcing.parse_crowdsourcing_config(config, base, warnings)
        else:
            return utils.error(f"Invalid mode: {mode}")
    except campaign_config.ConfigError as e:
        return utils.error(str(e))

    utils.save_config(filename, config, mode=mode)

    return jsonify(success=True, warnings=warnings)


@app.route("/save_generation_outputs", methods=["GET", "POST"])
@login_required
def save_generation_outputs():
    data = request.get_json()
    campaign_id = data.get("campaignId")
    model_name = slugify(data.get("modelName"))

    llm_campaign.save_generation_outputs(app, campaign_id, model_name)

    return utils.success()


@app.route("/submit_annotations", methods=["POST"])
def submit_annotations():
    data = request.get_json()
    campaign_id = data["campaign_id"]
    annotation_set = data["annotation_set"]
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if campaign is None:
        return utils.error(f"Unknown campaign {campaign_id}")
    annotator_id = annotator_registry(campaign).resolve(data["annotator_id"])

    if annotator_id == annotators.PREVIEW_ID:
        # the operator's preview: checked like a real submit, nothing saved (the store would refuse it anyway)
        return crowdsourcing.preview_submission(app, campaign, annotation_set)

    logger.info(f"Received annotations for {campaign_id} by {annotator_id}")

    return crowdsourcing.save_annotations(app, campaign_id, annotation_set, annotator_id)


@app.route("/save_annotation_item", methods=["POST"])
def save_annotation_item():
    data = request.get_json() or {}
    campaign = workflows.load_campaign(app, campaign_id=data.get("campaign_id"))
    if campaign is None:
        return utils.error(f"Unknown campaign {data.get('campaign_id')}")
    annotator_id = annotator_registry(campaign).resolve(data.get("annotator_id"))

    return crowdsourcing.save_annotation_item(app, campaign.campaign_id, data.get("annotation"), annotator_id)


@app.route("/set_dataset_enabled", methods=["POST"])
@login_required
def set_dataset_enabled():
    data = request.get_json()
    dataset_id = data.get("datasetId")
    enabled = data.get("enabled")

    workflows.set_dataset_enabled(app, dataset_id, enabled)

    return utils.success()


@app.route("/update_config", methods=["POST"])
@login_required
def update_config():
    try:
        data = request.get_json()
        app.config.update(data)
        utils.save_app_config(data)
        return utils.success()
    except Exception as e:
        traceback.print_exc()
        return utils.error(f"Error while updating config: {e.__class__.__name__}: {e}")


@app.route("/upload_dataset", methods=["POST"])
@login_required
def upload_dataset():
    data = request.get_json()
    dataset_id = slugify(data.get("name"))
    dataset_name = data.get("name")
    dataset_description = data.get("description")
    dataset_format = data.get("format")
    dataset_data = data.get("dataset")

    try:
        workflows.upload_dataset(app, dataset_id, dataset_name, dataset_description, dataset_format, dataset_data)
    except Exception as e:
        traceback.print_exc()
        return utils.error(f"Error while uploading dataset: {e}")

    return utils.success()


@app.route("/upload_model_outputs", methods=["POST"])
@login_required
def upload_model_outputs():
    logger.info(f"Received model outputs")
    data = request.get_json()
    dataset_id = data["dataset"]
    split = data["split"]
    setup_id = data["setup_id"]
    model_outputs = data["outputs"]

    dataset = app.db["datasets_obj"].get(dataset_id)
    if dataset is None:
        # datasets are loaded on first use, so this process may not have it in memory yet
        dataset_config = utils.load_dataset_config().get(dataset_id)
        if dataset_config is None:
            return utils.error(f"Unknown dataset: {dataset_id}")

        try:
            dataset = workflows.instantiate_dataset(dataset_id, dataset_config)
            app.db["datasets_obj"][dataset_id] = dataset
        except Exception as e:
            traceback.print_exc()
            return utils.error(f"Error while loading dataset {dataset_id}: {e}")

    try:
        workflows.upload_model_outputs(dataset, split, setup_id, model_outputs)
    except Exception as e:
        traceback.print_exc()
        return utils.error(f"Error while adding model outputs: {e}")

    return utils.success()


@app.route("/import_annotations", methods=["POST"])
@login_required
def import_annotations():
    """
    Process uploaded backup file
    """
    try:
        file = request.files["backup_file"]
        # Validate file type
        if not file.filename.endswith(".json"):
            return utils.error("Invalid file type. Only JSON backup files are allowed.")

        # Read and parse the backup file
        try:
            backup_data = json.loads(file.read().decode("utf-8"))
        except json.JSONDecodeError as e:
            return utils.error(f"Invalid JSON format: {str(e)}")

        # Validate backup data structure
        required_fields = ["campaign_id", "annotator_id", "annotation_set", "timestamp"]
        missing_fields = [field for field in required_fields if field not in backup_data]
        if missing_fields:
            return utils.error(f'Invalid backup file format. Missing fields: {", ".join(missing_fields)}')

        # Extract data from backup
        campaign_id = backup_data["campaign_id"]
        campaign = workflows.load_campaign(app, campaign_id=campaign_id)
        if campaign is None:
            return utils.error(f"Unknown campaign {campaign_id}")
        annotator_id = annotator_registry(campaign).resolve(backup_data["annotator_id"])
        annotation_set = backup_data["annotation_set"]
        timestamp = backup_data["timestamp"]

        # Log the import attempt
        logger.info(f"Importing annotations for campaign {campaign_id} by {annotator_id} from backup dated {timestamp}")

        # Attempt to save the annotations using the existing save function
        result = crowdsourcing.save_annotations(app, campaign_id, annotation_set, annotator_id, is_backup_import=True)

        if result.json.get("success"):
            logger.info(f"Successfully imported backup annotations for {campaign_id}/{annotator_id}")
        else:
            error_msg = result.json.get("error")
            logger.error(f"Failed to import backup annotations: {error_msg}")
            return utils.error(error_msg)

    except Exception as e:
        logger.exception(f"Error importing annotations: {str(e)}")

    return utils.success(
        message=f"Backup annotations for campaign {campaign_id} by {annotator_id} imported successfully."
    )
