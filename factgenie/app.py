#!/usr/bin/env python3
import copy
import datetime
import json
import logging
import os
import shutil
import threading
import traceback
import urllib.parse
from math import isnan

import markdown
from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
)
from slugify import slugify
from werkzeug.middleware.proxy_fix import ProxyFix

import factgenie.access as access
import factgenie.agreement as agreement
import factgenie.analysis as analysis
import factgenie.analyze_tabs as analyze_tabs
import factgenie.annotation_tables as annotation_tables
import factgenie.annotator_stats as annotator_stats
import factgenie.annotators as annotators
import factgenie.campaign_config as campaign_config
import factgenie.crowdsourcing as crowdsourcing
import factgenie.example_parts as example_parts
import factgenie.joint_analysis as joint_analysis
import factgenie.llm_campaign as llm_campaign
import factgenie.llm_runs as llm_runs
import factgenie.querying as querying
import factgenie.redo as redo
import factgenie.saved_comparisons as saved_comparisons
import factgenie.utils as utils
import factgenie.workflows as workflows
from factgenie import (
    ANALYZE_COMPARISONS_PATH,
    CAMPAIGN_DIR,
    GAMMA_CACHE_DIR,
    INPUT_DIR,
    PACKAGE_DIR,
    STATIC_DIR,
    TEMPLATES_DIR,
)
from factgenie.annotation_store import StoreError, Unit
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


def login_required(f):
    def wrapper(*args, **kwargs):
        # the pages listed in `login.public_pages` are open without login, everything else needs it
        viewer = access.viewer(app, request)
        if not access.can_open(viewer, access.page_of(request.path), app.config["login"]):
            return redirect(app.config["host_prefix"] + "/login")

        return f(*args, **kwargs)

    wrapper.__name__ = f.__name__
    return wrapper


def campaign_visible_to(viewer, campaign):
    datasets = utils.load_dataset_config()
    configs = [datasets.get(dataset_id, {}) for dataset_id in workflows.campaign_dataset_ids(campaign)]
    return access.can_see_campaign(viewer, campaign.metadata, configs)


def visible_campaign_list(viewer, campaigns):
    """The campaigns of `get_sorted_campaign_list` this viewer may see."""
    datasets = utils.load_dataset_config()
    metadata = {
        campaign_id: {**c["metadata"], "datasets": sorted({str(row["dataset"]) for row in c["data"]})}
        for campaign_id, c in campaigns.items()
    }
    shown = access.visible_campaigns(viewer, metadata, datasets)
    return {campaign_id: c for campaign_id, c in campaigns.items() if campaign_id in shown}


# -----------------
# Flask endpoints
# -----------------
@app.route("/", methods=["GET", "POST"])
@login_required
def index():
    logger.info(f"Main page loaded")

    viewer = access.viewer(app, request)
    login = app.config["login"]
    dim_pages = [page for page in access.PAGES if not access.can_open(viewer, page, login)]

    return render_template(
        "pages/index.html",
        host_prefix=app.config["host_prefix"],
        dim_pages=dim_pages,
        dim_unaccessible_pages=not viewer.logged_in,
    )


@app.route("/analyze", methods=["GET", "POST"])
@login_required
def analyze():
    campaigns = workflows.get_sorted_campaign_list(
        app, modes=[CampaignMode.CROWDSOURCING, CampaignMode.LLM_EVAL, CampaignMode.EXTERNAL]
    )
    viewer = access.viewer(app, request)
    campaigns = visible_campaign_list(viewer, campaigns)

    return render_template(
        "pages/analyze.html",
        campaigns=campaigns,
        comparisons=listed_comparisons(viewer, campaigns),
        logged_in=viewer.logged_in,
        host_prefix=app.config["host_prefix"],
    )


def listed_comparisons(viewer, visible):
    """The saved comparisons the Analyze list shows: `[{name, campaigns, created, url, missing}]`. `missing` lists the
    campaigns that no longer exist (or are hidden). A comparison with a missing campaign is shown only to a logged-in
    viewer, who can delete it; to others it is left out, so they never learn a hidden campaign's ID."""
    shown = []
    for item in saved_comparisons.load(ANALYZE_COMPARISONS_PATH):
        missing = [c for c in item["campaigns"] if c not in visible]
        if missing and not viewer.logged_in:
            continue
        query = urllib.parse.urlencode([("campaign", c) for c in item["campaigns"]])
        shown.append({**item, "missing": missing, "url": f"{app.config['host_prefix']}/analyze/compare?{query}"})
    return shown


@app.route("/analyze/comparisons/save", methods=["POST"])
@login_required
def analyze_comparisons_save():
    """Save the campaigns of a joint page under a name (`{name, campaigns}`); logged-in viewers only."""
    if not access.viewer(app, request).logged_in:
        abort(403)
    data = request.get_json(silent=True) or {}
    campaign_ids = data.get("campaigns") or []
    unknown = [c for c in campaign_ids if workflows.load_campaign(app, campaign_id=c) is None]
    if unknown:
        return utils.error(f"Unknown campaign: {', '.join(unknown)}")
    try:
        entry = saved_comparisons.save(ANALYZE_COMPARISONS_PATH, data.get("name"), campaign_ids)
    except saved_comparisons.Invalid as e:
        return utils.error(str(e))
    return utils.success(f"Saved as \"{entry['name']}\". It is listed on the Analyze page.")


@app.route("/analyze/comparisons/delete", methods=["POST"])
@login_required
def analyze_comparisons_delete():
    """Delete a saved comparison by name (`{name}`); logged-in viewers only."""
    if not access.viewer(app, request).logged_in:
        abort(403)
    name = (request.get_json(silent=True) or {}).get("name")
    if not saved_comparisons.delete(ANALYZE_COMPARISONS_PATH, name):
        return utils.error("No saved comparison has this name.")
    return utils.success()


ANALYZE_TABS = ("spans", "sliders", "annotators", "coverage", "agreement")


def analyze_annotators(viewer, campaign, tables):
    """The annotators of a campaign as a page may see them: `[{id, key, kind, label, alias?}]`, one per registry key
    that holds a record or an assignment. `id` is `<campaign_id>/<key>`, the value of a Browse filter on the annotator.
    An LLM campaign has one entry per judge, named after its model. No real ID but the one `access` allows."""
    campaign_id = campaign.metadata["id"]
    if campaign.metadata["mode"] != CampaignMode.CROWDSOURCING:
        groups = sorted({int(g) for g in tables.assignments["annotator_group"]}) or [0]
        return [
            {
                "id": f"{campaign_id}/{campaign_config.judge_key(g)}",
                "kind": "llm",
                **access.judge_for(viewer, campaign.metadata, g, campaign_id),
            }
            for g in groups
        ]
    used = set(tables.submissions["annotator_key"]) | set(tables.assignments["annotator_key"])
    entries = [e for e in annotator_registry(campaign).entries() if e["key"] in used]
    return [
        {"id": f"{campaign_id}/{e['key']}", "kind": "human", **access.annotator_for(viewer, campaign.metadata, e)}
        for e in entries
    ]


def analyze_selection(viewer, campaign, tables, prefixed=False):
    """`(annotators, keys, selected)` of an Analyze request: the annotators as `analyze_annotators` gives them, their
    keys and the keys of the `annotator` arguments. All are selected by default; a submitted form (`filter=1`) may
    untick all of them. With `prefixed` (the joint page) an `annotator` argument is `<campaign_id>/<key>` and only
    those of this campaign count; the keys returned are still the campaign's own."""
    annotators_here = analyze_annotators(viewer, campaign, tables)
    keys = [a["key"] for a in annotators_here if a["key"]]
    args = request.args.getlist("annotator")
    if prefixed:
        start = f"{campaign.metadata['id']}/"
        args = [a[len(start) :] for a in args if a.startswith(start)]
    selected = [k for k in args if k in keys]
    if not selected and request.args.get("filter") != "1":
        selected = keys
    return annotators_here, keys, selected


def analyze_campaign(viewer, campaign_id):
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    # a hidden campaign is answered like an unknown one
    if campaign is None or not campaign_visible_to(viewer, campaign):
        abort(404)
    return campaign


@app.route("/analyze/detail/<campaign_id>", methods=["GET", "POST"])
@login_required
def analyze_detail(campaign_id):
    viewer = access.viewer(app, request)
    campaign = analyze_campaign(viewer, campaign_id)

    config = campaign.metadata["config"]
    human = campaign.metadata["mode"] == CampaignMode.CROWDSOURCING
    tables = campaign_tables(campaign)
    annotators_here, keys, selected = analyze_selection(viewer, campaign, tables)
    none_selected = len(keys) >= 2 and not selected
    tab = request.args.get("tab")
    slider_order = [s["label"] for s in config.get("sliders") or [] if isinstance(s, dict) and "label" in s]

    text_lists = config.get("text_lists") or []
    statistics = analysis.compute_statistics(
        tables, config["annotation_span_categories"], selected, slider_order, text_lists
    )
    datasets = {d: workflows.get_dataset(app, d) for d in workflows.campaign_dataset_ids(campaign)}
    datasets = {d: dataset for d, dataset in datasets.items() if dataset is not None}
    labels = {dataset.part_config["example_label"] for dataset in datasets.values()}
    if statistics.get("sliders"):
        rows = statistics["sliders"]["by_example"]
        keys_of_rows = [(row["dataset"], row["split"], row["example_idx"]) for row in rows]
        analysis.attach_previews(statistics["sliders"], analysis.example_previews(datasets, keys_of_rows))
    # several LLM judges are compared like annotators; one judge alone has no table (as before judges)
    if keys and (human or len(keys) >= 2):
        statistics["by_annotator"] = annotator_stats.by_annotator(
            tables.submissions, slider_order, with_lists=bool(text_lists)
        )
    if human and keys:
        statistics["coverage"] = annotator_stats.coverage(
            tables.submissions, tables.assignments, redo.statuses(campaign.dir)
        )

    filtered = len(selected) < len(keys)
    tabs = ["spans"]
    # the Sliders tab stays when the selected annotators have no slider value but others do
    if statistics.get("sliders") or (filtered and analysis.slider_stats(tables.submissions) is not None):
        tabs.append("sliders")
    if statistics.get("by_annotator"):
        tabs.append("annotators")
    if statistics.get("coverage"):
        tabs.append("coverage")
    # always shown: when nothing can be compared, the tab says why
    if not none_selected:
        statistics["agreement"] = agreement.agreement(
            tables, config["annotation_span_categories"], selected, slider_order
        )
    tabs.append("agreement")
    # the extra tabs of the config come after the built-in ones
    custom_tabs = analyze_tabs.custom_tabs(analysis.select_annotators(tables, selected), config)
    if custom_tabs:
        statistics["custom_tabs"] = custom_tabs
        tabs += [t["id"] for t in custom_tabs]

    return render_template(
        "pages/analyze_detail.html",
        statistics=statistics,
        campaign=campaign,
        page_metadata=access.analyze_page_metadata(campaign.metadata),
        logged_in=viewer.logged_in,
        page={
            "tabs": tabs,
            "tab": tab if tab in tabs else "spans",
            "annotators": annotators_here,
            "can_show_names": viewer.logged_in and any(a["kind"] == "human" for a in annotators_here),
            "can_filter": len(keys) >= 2,
            "selected": selected,
            "filtered": filtered,
            "none_selected": none_selected,
            "example_label": labels.pop() if len(labels) == 1 else example_parts.DEFAULT_LABEL,
        },
        host_prefix=app.config["host_prefix"],
    )


@app.route("/analyze/agreement/gamma/<campaign_id>", methods=["GET"])
@login_required
def analyze_agreement_gamma(campaign_id):
    """Gamma of the Agreement tab, asked by the page when the tab is opened (it takes seconds to minutes):
    `agreement.gamma_job` for the annotator selection of the request, so `{"pending": true, "done", "total"}` until a
    background thread has it; the page asks again then. `null` when there is nothing to compute."""
    viewer = access.viewer(app, request)
    campaign = analyze_campaign(viewer, campaign_id)
    tables = campaign_tables(campaign)
    _, _, selected = analyze_selection(viewer, campaign, tables)
    if not selected:
        return jsonify(None)
    categories = campaign.metadata["config"]["annotation_span_categories"]
    return jsonify(agreement.gamma_job(tables, categories, selected, GAMMA_CACHE_DIR))


def analyze_compare_request(viewer):
    """The campaigns of a joint Analyze request (`campaign` arguments, in order) made comparable:
    `(campaigns, page_annotators, selected_ids, none_selected, filtered, joint, source)`, `source` the campaigns'
    tables and selected annotator keys (`(tables, selected)`, for `joint_analysis.cached_joint_statistics`). 400 for
    fewer than two distinct
    campaigns, 404 when one is unknown or hidden (as for one campaign). A rater is `<campaign_id>/<key>`; its label
    follows the access rules of its campaign and is shown under its campaign's letter, not prefixed with it."""
    campaign_ids = list(dict.fromkeys(c for c in request.args.getlist("campaign") if c))
    if len(campaign_ids) < 2:
        abort(400, description="Choose two or more different campaigns to compare.")
    campaigns = [analyze_campaign(viewer, campaign_id) for campaign_id in campaign_ids]

    tables, selected, page_annotators, selected_ids = {}, {}, [], []
    none_selected = filtered = False
    for campaign in campaigns:
        campaign_id = campaign.metadata["id"]
        tables[campaign_id] = campaign_tables(campaign)
        annotators_here, keys, chosen = analyze_selection(viewer, campaign, tables[campaign_id], prefixed=True)
        selected[campaign_id] = chosen
        none_selected = none_selected or (bool(keys) and not chosen)
        filtered = filtered or len(chosen) < len(keys)
        selected_ids += [joint_analysis.rater_id(campaign_id, k) for k in chosen]
        for a in annotators_here:
            page_annotators.append({**a, "key": a["id"], "campaign": campaign_id})
    configs = {c.metadata["id"]: c.metadata["config"] for c in campaigns}
    joint = joint_analysis.joint_tables(tables, configs, selected)
    return campaigns, page_annotators, selected_ids, none_selected, filtered, joint, (tables, selected)


@app.route("/analyze/compare", methods=["GET"])
@login_required
def analyze_compare():
    """Several campaigns on one Analyze page, compared on the outputs all of them annotated."""
    viewer = access.viewer(app, request)
    campaigns, page_annotators, selected_ids, none_selected, filtered, joint, source = analyze_compare_request(viewer)

    # a copy: the previews below are added to it, the cached result stays as computed
    statistics = {} if none_selected else copy.deepcopy(joint_analysis.cached_joint_statistics(joint, *source))
    if statistics.get("sliders"):
        datasets = {}
        for campaign in campaigns:
            for d in workflows.campaign_dataset_ids(campaign):
                datasets.setdefault(d, workflows.get_dataset(app, d))
        rows = statistics["sliders"]["by_example"]
        keys_of_rows = [(row["dataset"], row["split"], row["example_idx"]) for row in rows]
        previews = analysis.example_previews({d: v for d, v in datasets.items() if v is not None}, keys_of_rows)
        analysis.attach_previews(statistics["sliders"], previews)
        labels = {v.part_config["example_label"] for v in datasets.values() if v is not None}
    else:
        labels = set()

    tabs = ["spans"] + (["sliders"] if joint.sliders else []) + ["agreement"]
    tab = request.args.get("tab")
    page_campaigns = [
        {
            "id": c.metadata["id"],
            "letter": joint_analysis.campaign_letter(i),
            "mode": c.metadata["mode"],
            "outputs": joint.outputs[c.metadata["id"]],
        }
        for i, c in enumerate(campaigns)
    ]
    return render_template(
        "pages/analyze_compare.html",
        statistics=statistics,
        joint={"categories": joint.categories, "sliders": joint.sliders, "not_compared": joint.not_compared},
        logged_in=viewer.logged_in,
        page={
            "tabs": tabs,
            "tab": tab if tab in tabs else "spans",
            "campaigns": page_campaigns,
            "annotators": page_annotators,
            "can_show_names": viewer.logged_in and any(a["kind"] == "human" for a in page_annotators),
            "can_filter": len(page_annotators) > len(campaigns),
            "selected": selected_ids,
            "filtered": filtered,
            "none_selected": none_selected,
            "categories": joint.categories,
            "gamma_url": f"{app.config['host_prefix']}/analyze/compare/agreement/gamma",
            "saved_as": saved_comparisons.name_of(ANALYZE_COMPARISONS_PATH, [c["id"] for c in page_campaigns]),
            "example_label": labels.pop() if len(labels) == 1 else example_parts.DEFAULT_LABEL,
        },
        host_prefix=app.config["host_prefix"],
    )


@app.route("/analyze/compare/agreement/gamma", methods=["GET"])
@login_required
def analyze_compare_agreement_gamma():
    """Gamma of the Agreement tab of the joint page, with the same arguments as the page: `joint_analysis.joint_gamma`
    as a background job (`{"pending": true, ...}` until it is ready, as for one campaign) or `null`."""
    viewer = access.viewer(app, request)
    _, _, _, none_selected, _, joint, _ = analyze_compare_request(viewer)
    if none_selected or not joint.shared_units:
        return jsonify(None)
    return jsonify(joint_analysis.joint_gamma(joint, GAMMA_CACHE_DIR))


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
    if batch_idx is not None:
        if not access.viewer(app, request).logged_in:
            # a visitor gets the normal flow: the operator's preview is for a logged-in viewer only
            batch_idx = None
        elif not batch_idx.strip().isdigit():
            return "The batch index must be a whole number.", 400
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if campaign is None or campaign.metadata.get("mode") != CampaignMode.CROWDSOURCING:
        return "This annotation campaign does not exist or is not open.", 404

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
    annotation_set = []
    redo_mode = False
    if batch_idx is None and service_ids["annotator_id"] != annotators.PREVIEW_ID:
        # pending redo items come before new work; `redo=1` ("Show saved items" in redo) adds the redone ones
        annotation_set = crowdsourcing.get_redo_items(
            app, campaign, service_ids["annotator_id"], include_completed=request.args.get("redo") == "1"
        )
        redo_mode = bool(annotation_set)
    if not redo_mode:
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
        show_saved_items=show_saved_items or request.args.get("redo") == "1",
        redo_mode=redo_mode,
        redo_label_schema=(
            querying.label_schema(
                {d.get("field", "") for item in annotation_set for d in item.get("redo", {}).get("matches", [])}
            )
            if redo_mode
            else None
        ),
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
                # the page switches to Register with the name kept (a first-time visitor often starts on Login)
                return utils.error("Annotator not found. Register first.", reason="not_registered")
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

    workflows.refresh_indexes(app)
    datasets = workflows.get_local_dataset_overview(app)
    datasets = {k: v for k, v in datasets.items() if v["enabled"]}
    datasets = access.visible_datasets(access.viewer(app, request), datasets)

    notice = None
    display_example = None
    if dataset_id and dataset_id not in datasets:
        # one answer for a hidden, a disabled and an unknown dataset: nothing says which of the three it is
        notice = "This dataset is not available. Sign in if you expect it to be."
    elif dataset_id and split and example_idx:
        display_example = {"dataset": dataset_id, "split": split, "example_idx": int(example_idx)}
        logger.info(f"Serving permalink {dataset_id} / {split} / {example_idx}")

    if not datasets:
        return render_template(
            "pages/no_datasets.html",
            host_prefix=app.config["host_prefix"],
        )
    page = render_template(
        "pages/browse.html",
        display_example=display_example,
        highlight_setup_id=setup_id,
        highlight_ann_campaign=ann_campaign,
        datasets=datasets,
        notice=notice,
        host_prefix=app.config["host_prefix"],
    )
    return page, (404 if notice else 200)


@app.route("/browse/find_example")
@login_required
def browse_find_example():
    """The index of the example with this ID in the split. `null` for no such example and for a dataset the viewer
    may not see (hidden, disabled and unknown datasets give the same answer)."""
    dataset_id = request.args.get("dataset")
    configs = {k: v for k, v in utils.load_dataset_config().items() if v.get("enabled", True)}
    example_idx = None
    if dataset_id in access.visible_datasets(access.viewer(app, request), configs):
        dataset = workflows.get_dataset(app, dataset_id)
        if dataset is not None:
            example_idx = dataset.find_example_by_id(request.args.get("split"), request.args.get("example_id"))
    return jsonify(success=True, example_idx=example_idx)


@app.route("/browse/instructions")
@login_required
def browse_instructions():
    """What each campaign the viewer may see that has saved annotations for this dataset and split asked of its
    annotators: the instructions of a human campaign as HTML, the prompts of an LLM evaluation campaign as text.
    They are as public as Browse is. An empty list for a dataset the viewer may not see."""
    dataset_id = request.args.get("dataset")
    split = request.args.get("split")
    viewer = access.viewer(app, request)
    configs = {k: v for k, v in utils.load_dataset_config().items() if v.get("enabled", True)}
    if dataset_id not in access.visible_datasets(viewer, configs):
        return jsonify(success=True, instructions=[])

    index = workflows.get_annotation_index(app, force_reload=False)
    if index.empty:
        return jsonify(success=True, instructions=[])
    scoped = index[(index["dataset"] == slugify(dataset_id)) & (index["split"] == slugify(str(split)))]
    campaigns = {
        slugify(campaign_id): campaign
        for campaign_id, campaign in workflows.generate_campaign_index(app, force_reload=False).items()
    }

    instructions = []
    for campaign_id in sorted(scoped["campaign_id"].unique()):
        campaign = campaigns.get(campaign_id)
        if campaign is None or not campaign_visible_to(viewer, campaign):
            continue
        item = {"campaign_id": campaign.metadata.get("id", campaign_id)}
        config = campaign.metadata.get("config", {})
        mode = campaign.metadata.get("mode")
        if mode == CampaignMode.CROWDSOURCING:
            text = config.get("annotator_instructions") or ""
            if not text.strip():
                continue
            item["html"] = crowdsourcing.link_static_files(markdown.markdown(text), app.config["host_prefix"])
        elif mode == CampaignMode.LLM_EVAL:
            prompts = [
                ("System message", config.get("system_msg")),
                ("Prompt", config.get("prompt_template")),
            ]
            if extra_fields.enabled(config):
                prompts.append(
                    ("Follow-up prompt", extra_fields.followup_prompt(config, annotations_field="annotations"))
                )
            item["prompts"] = [{"label": label, "text": text} for label, text in prompts if str(text or "").strip()]
            if not item["prompts"]:
                continue
        else:
            continue
        instructions.append(item)
    return jsonify(success=True, instructions=instructions)


@app.route("/clear_campaign", methods=["POST"])
@login_required
def clear_campaign():
    data = request.get_json(silent=True) or {}
    campaign_id = data.get("campaignId")
    if not campaign_id:
        return utils.error("Missing campaignId."), 400

    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if campaign is None:
        return utils.error("Unknown campaign."), 404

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
    data = request.get_json(silent=True) or {}
    campaign_id = data.get("campaignId")
    try:
        idx = int(data.get("idx"))
    except (TypeError, ValueError):
        return utils.error("Missing or invalid idx."), 400
    if not campaign_id:
        return utils.error("Missing campaignId."), 400

    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if campaign is None:
        return utils.error("Unknown campaign."), 404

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
    if campaign is None or not campaign_visible_to(access.viewer(app, request), campaign):
        abort(404)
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


def new_campaign_id(typed, warnings):
    """The id a new campaign gets: the typed one, slugified; "" when nothing usable is left. Adds a warning to
    `warnings` when the id differs from what was typed."""
    campaign_id = slugify(typed) if isinstance(typed, str) else ""
    if campaign_id and campaign_id != typed:
        warnings.append(f"The campaign ID was changed to '{campaign_id}'.")
    return campaign_id


@app.route("/crowdsourcing/create", methods=["POST"])
@login_required
def crowdsourcing_create():
    data = request.get_json()

    campaign_data = data.get("campaignData")
    config = data.get("config")

    warnings = []
    campaign_id = new_campaign_id(data.get("campaignId"), warnings)
    if not campaign_id:
        return utils.error("Enter a campaign ID.")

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
    data = request.get_json(silent=True) or {}
    campaign_id = data.get("campaignId")
    if not campaign_id:
        return utils.error("Missing campaignId."), 400

    campaign = workflows.load_campaign(app, campaign_id=campaign_id) if utils.is_plain_filename(campaign_id) else None
    if campaign is None:
        return utils.error("Unknown campaign."), 404
    if campaign.metadata.get("mode") in (CampaignMode.LLM_EVAL, CampaignMode.LLM_GEN):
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
    data = request.get_json(silent=True) or {}
    dataset_id = data.get("datasetId")
    if not utils.is_plain_filename(dataset_id):
        return utils.error("Missing or invalid datasetId."), 400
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
@login_required
def duplicate_config():
    data = request.get_json(silent=True) or {}
    filename = data.get("filename")
    if not utils.is_plain_filename(filename):
        return utils.error("Invalid file name."), 400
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
@login_required
def duplicate_eval():
    data = request.get_json(silent=True) or {}
    mode = data.get("mode")
    campaign_id = data.get("campaignId")
    new_campaign_id = slugify(data.get("newCampaignId") or "")
    if not utils.is_plain_filename(campaign_id) or not new_campaign_id:
        return utils.error("Invalid campaign ID."), 400
    if workflows.load_campaign(app, campaign_id=campaign_id) is None:
        return utils.error("Unknown campaign."), 404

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


def example_for_viewer(viewer, example_data):
    """The example data with the annotations and annotator labels this viewer may get."""
    index = workflows.generate_campaign_index(app, force_reload=False)
    campaigns = {slugify(campaign_id): campaign for campaign_id, campaign in index.items()}
    metadata = {campaign_id: campaign.metadata for campaign_id, campaign in campaigns.items()}

    def entry_for(campaign_id, annotator_id):
        campaign = campaigns.get(campaign_id)
        if campaign is None or campaign.metadata.get("mode") != CampaignMode.CROWDSOURCING:
            return None
        return annotator_registry(campaign).get(annotator_id)

    return access.example_payload(viewer, example_data, metadata, app.config["login"], entry_for)


@app.route("/example", methods=["GET", "POST"])
def render_example():
    dataset_id = request.args.get("dataset")
    split = request.args.get("split")
    try:
        example_idx = max(int(request.args.get("example_idx")), 0)
    except (TypeError, ValueError):
        return jsonify(success=False, error="Missing or invalid example_idx."), 400
    setup_id = request.args.get("setup_id", None)

    viewer = access.viewer(app, request)
    dataset_config = utils.load_dataset_config().get(dataset_id, {})
    assignment = None
    campaign_id = request.args.get("campaign")
    if campaign_id and not access.can_see_dataset(viewer, dataset_config):
        # a logged-out annotator may open the examples assigned to them, also in a hidden dataset
        campaign = workflows.load_campaign(app, campaign_id=campaign_id)
        if campaign is not None and campaign.metadata.get("mode") == CampaignMode.CROWDSOURCING:
            assignment = access.find_assignment(
                campaign.db, dataset_id, split, example_idx, request.args.get("annotator_id")
            )

    if not access.can_load_example(viewer, dataset_config, assignment):
        return jsonify(success=False, error="This dataset is not available."), 404

    try:
        example_data = workflows.get_example_data(app, dataset_id, split, example_idx, setup_id)
        example_data = example_for_viewer(viewer, example_data)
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


# -----------------
# Browse condition filters
# -----------------
QUERY_MODES = (CampaignMode.CROWDSOURCING, CampaignMode.LLM_EVAL, CampaignMode.EXTERNAL)


def campaign_tables(campaign):
    """The M6 tables of one campaign (the registry only for human campaigns)."""
    return analysis.campaign_tables(app, campaign)


def _example_inputs(dataset, split, example_idx):
    """`{"text", "parts"}` of one dataset input: the plain text of its rendered view and its named parts."""
    example = dataset.get_example(split, example_idx)
    # one line each, as the input text: a filter matches across the line breaks of a part
    parts = {
        name: " ".join(text.split()) for name, text in ((dataset.get_parts(example) or {}).get("texts") or {}).items()
    }
    try:
        html = dataset.render(example=example)
    except Exception:
        html = None
    if html is None:
        html = example if isinstance(example, str) else json.dumps(example, ensure_ascii=False)
    return {"text": example_parts.text_of(str(html)), "parts": parts}


def _query_scope(viewer, dataset_id, splits, campaign_ids=None, show_names=False):
    """The `querying.Scope` of a dataset and splits for this viewer, or None for a dataset it may not see.

    Typed text on the annotator field searches the names on the viewer's screen: the alias while a viewer who can
    switch shows aliases (so a search never ties an alias to a real ID), the label and the alias with `show_names`."""
    dataset_config = utils.load_dataset_config().get(dataset_id)
    if (
        not dataset_config
        or not dataset_config.get("enabled", True)
        or not access.can_see_dataset(viewer, dataset_config)
    ):
        return None, {}
    splits = [str(s) for s in splits if str(s)]

    index = workflows.generate_campaign_index(app, force_reload=False)
    campaigns = {}
    table_sets = []
    for campaign_id, campaign in index.items():
        if campaign is None or campaign.metadata.get("mode") not in QUERY_MODES:
            continue
        if campaign_ids and campaign_id not in campaign_ids:
            continue
        if not campaign_visible_to(viewer, campaign):
            continue
        tables = campaign_tables(campaign)
        tables = annotation_tables.Tables(
            *(
                t[(t["dataset"].astype(str) == dataset_id) & t["split"].astype(str).isin(splits)] if not t.empty else t
                for t in (tables.submissions, tables.spans, tables.assignments)
            )
        )
        if tables.submissions.empty and tables.assignments.empty:
            continue
        campaigns[campaign_id] = campaign
        table_sets.append(tables)

    outputs = workflows.get_output_index(app, force_reload=False)
    if not outputs.empty:
        outputs = outputs[(outputs["dataset"].astype(str) == dataset_id) & outputs["split"].astype(str).isin(splits)]

    dataset = workflows.get_dataset(app, dataset_id)
    inputs = {}
    if dataset is not None:
        for split, example_idx in {(str(s), int(i)) for s, i in zip(outputs["split"], outputs["example_idx"])}:
            try:
                inputs[(split, example_idx)] = _example_inputs(dataset, split, example_idx)
            except Exception as e:
                logger.warning(f"Cannot read the input {dataset_id}/{split}/{example_idx} for a query: {e}")

    # what free text on the annotator field may search: the names on screen, never more than this viewer gets
    names = {}
    entries = {}
    for campaign_id, campaign in campaigns.items():
        if campaign.metadata.get("mode") == CampaignMode.CROWDSOURCING:
            for entry in annotator_registry(campaign).entries():
                entries[(campaign_id, entry["key"])] = entry
                annotator = access.annotator_for(viewer, campaign.metadata, entry)
                value = querying.annotator_value(campaign_id, entry["key"])
                if "alias" in annotator and not show_names:
                    names[value] = [annotator["alias"]]
                else:
                    names[value] = sorted({annotator["label"], annotator.get("alias", annotator["label"])})
        else:
            config = campaign.metadata.get("config") or {}
            for group in range(len(config.get("models") or [None])):
                judge = access.judge_for(viewer, campaign.metadata, group, campaign_id)
                value = querying.annotator_value(campaign_id, judge["key"])
                if "alias" in judge and not show_names:
                    names[value] = [judge["alias"]]
                else:
                    names[value] = sorted({judge["label"], judge.get("alias", judge["label"])})

    scope = querying.Scope(
        dataset=dataset_id,
        splits=splits,
        tables=annotation_tables.join(table_sets),
        outputs=outputs,
        inputs=inputs,
        campaigns={campaign_id: campaign.metadata for campaign_id, campaign in campaigns.items()},
        annotator_names=names,
        example_label=dataset.part_config["example_label"] if dataset is not None else "example",
    )
    return scope, {"campaigns": campaigns, "entries": entries}


def _annotator_label(viewer, context, campaign_id, key, group=None):
    """`{campaign_id, key, label}` (plus `alias` for a logged-in viewer) of one annotator, per M4."""
    campaign = context["campaigns"].get(campaign_id)
    if campaign is None or campaign.metadata.get("mode") != CampaignMode.CROWDSOURCING:
        # an LLM column of Browse is named like access.example_for_viewer names it: its judge's key and model
        metadata = campaign.metadata if campaign is not None else {}
        return {"campaign_id": campaign_id, **access.judge_for(viewer, metadata, group, campaign_id)}
    entry = context["entries"].get((campaign_id, key))
    if entry is None:
        # the same label and key as access.example_for_viewer gives an ID that is not in the registry
        return {"campaign_id": campaign_id, "key": f"g{group}", "label": f"Annotator (group {group})"}
    return {"campaign_id": campaign_id, **access.annotator_for(viewer, campaign.metadata, entry)}


def _query_request():
    data = request.get_json(silent=True) or {} if request.method == "POST" else {}
    dataset_id = data.get("dataset") or request.args.get("dataset", "")
    splits = data.get("splits") or request.args.getlist("split")
    splits = [splits] if isinstance(splits, str) else list(splits or [])
    campaign_ids = data.get("campaigns") or request.args.getlist("campaign")
    campaign_ids = [campaign_ids] if isinstance(campaign_ids, str) else list(campaign_ids or [])
    return data, str(dataset_id), splits, {slugify(c) for c in campaign_ids}


@app.route("/browse/query/schema", methods=["GET"])
@login_required
def browse_query_schema():
    viewer = access.viewer(app, request)
    _, dataset_id, splits, campaign_ids = _query_request()
    scope, context = _query_scope(viewer, dataset_id, splits, campaign_ids)
    if scope is None:
        return jsonify(success=False, error="This dataset is not available."), 404

    # the campaigns with annotations here that the viewer may see: Browse offers them as a choice
    return jsonify(
        success=True, schema=_labelled_schema(viewer, scope, context), campaigns=sorted(context["campaigns"])
    )


def _labelled_schema(viewer, scope, context):
    """`querying.schema` with the annotator options labelled for this viewer."""
    schema = querying.schema(scope)
    for field in schema["fields"]:
        if field["name"] == "annotator":
            field["options"] = [
                {
                    "value": o["value"],
                    **_annotator_label(viewer, context, o["campaign_id"], o["key"], o.get("annotator_group")),
                }
                for o in field["options"]
            ]
    return schema


def _label_details(viewer, context, details):
    for detail in details:
        if "annotator" in detail:
            annotator = detail["annotator"]
            detail["annotator"] = _annotator_label(
                viewer, context, annotator["campaign_id"], annotator["key"], annotator.get("annotator_group")
            )


@app.route("/browse/query/filter", methods=["POST"])
@login_required
def browse_query_filter():
    viewer = access.viewer(app, request)
    data, dataset_id, splits, campaign_ids = _query_request()
    scope, context = _query_scope(viewer, dataset_id, splits, campaign_ids, show_names=data.get("show_names") is True)
    if scope is None:
        return jsonify(success=False, error="This dataset is not available."), 404

    try:
        result = querying.run(scope, data.get("conditions") or [], data.get("mode") or querying.ALL)
    except querying.QueryError as e:
        return jsonify(success=False, error=str(e)), 400

    for row in result["rows"]:
        _label_details(viewer, context, row["matches"])
    return jsonify(success=True, rows=sanitize_json(result["rows"]), count=result["count"])


# -----------------
# Redo (admin)
# -----------------


def _redo_campaign(campaign_id):
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if (
        campaign is None
        or campaign.metadata.get("mode") != CampaignMode.CROWDSOURCING
        or not campaign_visible_to(access.viewer(app, request), campaign)
    ):
        abort(404)
    return campaign


def _redo_units(viewer, campaign, data):
    """`(rows, context)`: the campaign's finished units with a record that match the filter in `data`, one row per
    unit with its matches (keys only), the dataset and the datasets to choose from. Raises QueryError."""
    campaign.load_db()
    datasets = workflows.campaign_dataset_ids(campaign)
    dataset_id = data.get("dataset") if data.get("dataset") in datasets else (datasets[0] if datasets else "")
    db = campaign.db
    splits = sorted({str(s) for s in db.loc[db["dataset"].astype(str) == dataset_id, "split"]}) if len(db) else []
    # the redo page shows the alias and the ID side by side
    scope, context = _query_scope(viewer, dataset_id, splits, {campaign.campaign_id}, show_names=True)
    context.update(dataset=dataset_id, datasets=datasets, scope=scope)
    if scope is None:
        return [], context
    result = querying.run(scope, data.get("conditions") or [], data.get("mode") or querying.ALL, per="unit")

    finished = {}
    for a in scope.tables.assignments.to_dict(orient="records"):
        if a["campaign_id"] == campaign.campaign_id and a["status"] == ExampleStatus.FINISHED:
            key = (int(a["annotator_group"]), str(a["split"]), str(a["setup_id"]), int(a["example_idx"]))
            finished[key] = a
    rows = []
    for found in result["rows"]:
        sub = found["submission"]
        if sub["campaign_id"] != campaign.campaign_id or sub["kind"] != annotation_tables.HUMAN:
            continue
        group = int(sub["annotator_group"])
        assignment = finished.get((group, found["split"], sub["setup_id"], int(found["example_idx"])))
        if assignment is None:
            continue
        unit = Unit(group, dataset_id, found["split"], sub["setup_id"], int(found["example_idx"]))
        rows.append({"unit": unit, "assignment": assignment, "submission": sub, "matches": found["matches"]})
    return rows, context


@app.route("/redo/<campaign_id>/rows", methods=["POST"])
@login_required
def redo_rows(campaign_id):
    viewer = access.viewer(app, request)
    campaign = _redo_campaign(campaign_id)
    data = request.get_json(silent=True) or {}
    try:
        found, context = _redo_units(viewer, campaign, data)
    except querying.QueryError as e:
        return jsonify(success=False, error=str(e)), 400
    if context["scope"] is None:
        return jsonify(success=False, error="The campaign's dataset is not available."), 404

    statuses = redo.unit_statuses(redo.read(campaign.dir))
    rows = []
    for f in found:
        item = statuses.get(f["unit"])
        if item is not None and not annotators.same_id(item.get("annotator_id"), f["assignment"]["annotator_id"]):
            item = None  # an item of an earlier annotator of a freed row
        _label_details(viewer, context, f["matches"])
        sub = f["submission"]
        rows.append(
            {
                **f["unit"]._asdict(),
                "batch_idx": f["assignment"]["batch_idx"],
                "annotator": _annotator_label(viewer, context, campaign.campaign_id, sub["annotator_key"]),
                "state": sub["state"],
                "redo": {"redo_id": item["redo_id"], "status": item["status"]} if item else None,
                "matches": f["matches"],
            }
        )
    counts = []
    registry = annotator_registry(campaign)
    for annotator_id, count in redo.counts(redo.read(campaign.dir)).items():
        entry = registry.get(annotator_id)
        annotator = (
            {"campaign_id": campaign.campaign_id, **access.annotator_for(viewer, campaign.metadata, entry)}
            if entry
            else {"label": annotator_id}
        )
        counts.append({"annotator": annotator, **count})
    return jsonify(
        success=True,
        rows=sanitize_json(rows),
        counts=counts,
        schema=_labelled_schema(viewer, context["scope"], context),
        dataset=context["dataset"],
        datasets=context["datasets"],
    )


@app.route("/redo/<campaign_id>/items", methods=["POST"])
@login_required
def redo_add_items(campaign_id):
    viewer = access.viewer(app, request)
    campaign = _redo_campaign(campaign_id)
    data = request.get_json(silent=True) or {}
    try:
        units = [redo.as_unit(u) for u in data.get("units") or []]
        # the matches are computed here again, so nothing the browser sends is stored as a match
        found, _ = _redo_units(viewer, campaign, data)
    except (redo.RedoError, querying.QueryError) as e:
        return jsonify(success=False, error=str(e)), 400
    if not units:
        return jsonify(success=False, error="No examples were selected."), 400
    matches = {f["unit"]: [{k: v for k, v in d.items() if k != "annotator"} for d in f["matches"]] for f in found}
    try:
        with campaign.store(lock=app.db["lock"]).transaction() as tx:
            result = redo.add(tx, units, data.get("instruction") or "", matches)
    except (redo.RedoError, StoreError) as e:
        return jsonify(success=False, error=str(e)), 400
    return jsonify(success=True, **sanitize_json(result))


@app.route("/redo/<campaign_id>/cancel", methods=["POST"])
@login_required
def redo_cancel(campaign_id):
    campaign = _redo_campaign(campaign_id)
    data = request.get_json(silent=True) or {}
    try:
        with campaign.store(lock=app.db["lock"]).transaction() as tx:
            cancelled = redo.cancel(tx, [str(i) for i in data.get("redo_ids") or []])
    except (redo.RedoError, StoreError) as e:
        return jsonify(success=False, error=str(e)), 400
    return jsonify(success=True, cancelled=cancelled)


def _json_download(payload, name):
    response = app.response_class(json.dumps(payload, indent=2, ensure_ascii=False), mimetype="application/json")
    response.headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@app.route("/redo/<campaign_id>/queue.json", methods=["GET"])
@login_required
def redo_queue_json(campaign_id):
    campaign = _redo_campaign(campaign_id)
    return _json_download(redo.read(campaign.dir), f"{campaign.campaign_id}-redo-queue.json")


@app.route("/redo/<campaign_id>/revisions.json", methods=["GET"])
@login_required
def redo_revisions_json(campaign_id):
    campaign = _redo_campaign(campaign_id)
    try:
        with open(os.path.join(campaign.dir, *redo.LOG.split("/")), encoding="utf-8") as f:
            entries = redo.revisions(f.read())
    except FileNotFoundError:
        entries = []
    return _json_download(entries, f"{campaign.campaign_id}-revisions.json")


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
    # serving external files for datasets (`/files/<dataset>/<split>/...`, the assets of HTML examples): a
    # logged-out viewer gets the files of a visible dataset and of a dataset an annotation campaign uses, because
    # annotators are logged out and their pages show these files
    dataset_id = filename.split("/", 1)[0]
    viewer = access.viewer(app, request)
    if not access.can_see_dataset(viewer, utils.load_dataset_config().get(dataset_id, {})):
        index = workflows.generate_campaign_index(app, force_reload=False)
        used = {
            d
            for campaign in index.values()
            if campaign.metadata.get("mode") == CampaignMode.CROWDSOURCING
            for d in workflows.campaign_dataset_ids(campaign)
        }
        if dataset_id not in used:
            return "This file is not available.", 404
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
            return (
                render_template(
                    "pages/login.html",
                    host_prefix=app.config["host_prefix"],
                    error="Incorrect username or password.",
                    username=username,
                ),
                401,
            )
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

    campaign_data = data.get("campaignData")
    config = data.get("config")

    warnings = []
    campaign_id = new_campaign_id(data.get("campaignId"), warnings)
    if not campaign_id:
        return utils.error("Enter a campaign ID.")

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
        "text_lists": data.get("textLists"),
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
    # the form offers the named input parts of the selected datasets (`input_parts`)
    for dataset_id, overview in datasets.items():
        overview["part_names"] = workflows.dataset_part_names(app, dataset_id)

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
    # the rows of db.csv belong to the judges by position, so the model list stays as it was created
    if config.get("models") != campaign.metadata["config"].get("models"):
        return utils.error("The models of a campaign cannot be changed. Duplicate the campaign to use other models.")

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
@login_required
def save_config():
    data = request.get_json(silent=True) or {}
    filename = data.get("filename")
    if not utils.is_plain_filename(filename):
        return utils.error("Invalid file name."), 400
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

    return jsonify(success=True, warnings=warnings, config=config)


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


@app.route("/redo/save_item", methods=["POST"])
def redo_save_item():
    data = request.get_json() or {}
    campaign = workflows.load_campaign(app, campaign_id=data.get("campaign_id"))
    if campaign is None or campaign.metadata.get("mode") != CampaignMode.CROWDSOURCING:
        return utils.error(f"Unknown campaign {data.get('campaign_id')}")
    annotator_id = annotator_registry(campaign).resolve(data.get("annotator_id"))
    return crowdsourcing.save_redo_item(
        app, campaign, data.get("redo_id"), data.get("item"), annotator_id, keep=data.get("keep") is True
    )


@app.route("/set_dataset_enabled", methods=["POST"])
@login_required
def set_dataset_enabled():
    data = request.get_json()
    dataset_id = data.get("datasetId")
    enabled = data.get("enabled")

    workflows.set_dataset_enabled(app, dataset_id, enabled)

    return utils.success()


@app.route("/set_dataset_hidden_from_regular_users", methods=["POST"])
@login_required
def set_dataset_hidden_from_regular_users():
    data = request.get_json()
    workflows.set_dataset_hidden_from_regular_users(app, data.get("datasetId"), data.get("hidden"))

    return utils.success()


@app.route("/set_campaign_hidden_from_regular_users", methods=["POST"])
@login_required
def set_campaign_hidden_from_regular_users():
    data = request.get_json()
    try:
        workflows.set_campaign_hidden_from_regular_users(app, data.get("campaignId"), data.get("hidden"))
    except ValueError as e:
        return utils.error(str(e))

    return utils.success()


@app.route("/set_campaign_pseudonymize_annotators", methods=["POST"])
@login_required
def set_campaign_pseudonymize_annotators():
    data = request.get_json()
    try:
        workflows.set_campaign_pseudonymize_annotators(app, data.get("campaignId"), data.get("pseudonymize"))
    except ValueError as e:
        return utils.error(str(e))

    return utils.success()


@app.route("/update_config", methods=["POST"])
@login_required
def update_config():
    try:
        try:
            merged = utils.merged_app_config(utils.load_app_config(), request.get_json(silent=True))
        except utils.AppConfigError as e:
            return utils.error(str(e))
        utils.save_app_config(merged)
        app.config.update(merged)
        for service, key in merged.get("api_keys", {}).items():
            if key != "":
                os.environ[service] = key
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
