"""Viewer access: one place that decides who may see what without a password.

Every rule is a pure function of a `Viewer`, plain config and plain metadata. Routes build the viewer once
(`viewer`, the only function that touches Flask) and apply the answers; no route repeats a rule.

A viewer is "logged in" when login is switched off in the app config (the operator runs a private instance) or
when the request carries valid credentials. Everybody else is logged out and sees only what the config opens.
"""

import copy
from dataclasses import dataclass

from factgenie import annotators, campaign_config

PAGES = ("browse", "analyze")

ASSIGNED = "assigned"
FINISHED = "finished"


@dataclass(frozen=True)
class Viewer:
    logged_in: bool


# -----------------
# The viewer
# -----------------


def viewer(app, request):
    """Who is asking. Logged in: login is off, or the `auth` cookie holds the valid `user:password`."""
    from factgenie import utils

    login = app.config.get("login") or {}
    if not login.get("active"):
        return Viewer(logged_in=True)

    auth = request.cookies.get("auth")
    if not auth or ":" not in auth:
        return Viewer(logged_in=False)
    username, password = auth.split(":", 1)
    return Viewer(logged_in=utils.check_login(app, username, password))


# -----------------
# Pages
# -----------------


def public_pages(login_config):
    """The pages open to everybody: `login.public_pages` as a list or as a comma-separated string.

    A missing key, `None`, `[]` and "" all mean no page is public. An unknown name is a `ValueError`.
    """
    value = (login_config or {}).get("public_pages")
    if value is None:
        return frozenset()
    if isinstance(value, str):
        value = [name for name in value.split(",")]
    if not isinstance(value, (list, tuple, set, frozenset)):
        raise ValueError(f"login.public_pages must be a list of page names, got {value!r}")
    names = {str(name).strip().lower() for name in value if str(name).strip()}
    unknown = sorted(names - set(PAGES))
    if unknown:
        raise ValueError(f"login.public_pages: unknown page {', '.join(unknown)} (use {', '.join(PAGES)})")
    return frozenset(names)


def page_of(path):
    """The page a URL path belongs to: "index", "browse", "analyze", or None (always needs a login)."""
    if path == "/":
        return "index"
    for page in PAGES:
        if path == f"/{page}" or path.startswith(f"/{page}/"):
            return page
    return None


def can_open(v, page, login_config):
    """Whether this viewer may open the page ("index", "browse", "analyze"; None: a login-only page)."""
    if v.logged_in or not (login_config or {}).get("active"):
        return True
    pages = public_pages(login_config)
    if page == "index":
        return bool(pages)
    return page in pages


# -----------------
# Datasets and campaigns
# -----------------


def can_see_dataset(v, dataset_config):
    """Logged out: only a known dataset that is enabled and not hidden."""
    if v.logged_in:
        return True
    cfg = dataset_config or {}
    return bool(cfg) and cfg.get("enabled", True) and not cfg.get("hidden_from_regular_users", False)


def can_see_campaign(v, campaign_metadata, dataset_configs=None):
    """Not hidden itself and none of its datasets hidden. `dataset_configs`: the configs of its datasets."""
    if v.logged_in:
        return True
    if campaign_metadata.get("hidden_from_regular_users", False):
        return False
    return all(can_see_dataset(v, cfg) for cfg in (dataset_configs or []))


def visible_datasets(v, datasets):
    """The datasets (`{id: config}`) this viewer may see."""
    return {dataset_id: cfg for dataset_id, cfg in datasets.items() if can_see_dataset(v, cfg)}


def visible_campaigns(v, campaigns, datasets):
    """The campaigns (`{id: metadata}`) this viewer may see.

    `datasets` is `{dataset_id: config}`; a campaign's datasets come from `metadata["datasets"]` when given
    (a list of ids); an unknown dataset id counts as not visible.
    """
    out = {}
    for campaign_id, metadata in campaigns.items():
        configs = [datasets.get(d, {}) for d in metadata.get("datasets", [])]
        if can_see_campaign(v, metadata, configs):
            out[campaign_id] = metadata
    return out


def visible_scope(v, campaigns, datasets):
    """`(campaign ids, dataset ids)` this viewer may query."""
    return set(visible_campaigns(v, campaigns, datasets)), set(visible_datasets(v, datasets))


# -----------------
# Annotators
# -----------------


def can_see_real_ids(v, campaign_metadata):
    """Logged in, or the campaign says `pseudonymize_annotators: false`. The default depends on the mode: a human
    campaign pseudonymizes, an LLM evaluation campaign shows its models."""
    if v.logged_in:
        return True
    config = campaign_metadata.get("config") or {}
    if "pseudonymize_annotators" in config:
        return config["pseudonymize_annotators"] is False
    return pseudonymize_default(campaign_metadata.get("mode")) is False


def pseudonymize_default(mode):
    """The `pseudonymize_annotators` default of a campaign mode; True for a mode without the key."""
    default = campaign_config.KEYS["pseudonymize_annotators"].default_for(mode)
    return default if isinstance(default, bool) else True


def label_for(v, campaign_metadata, entry):
    """`{key, label}` of a registry entry; the label is the alias unless the viewer may see real IDs."""
    return annotators.public(entry, can_see_real_ids(v, campaign_metadata))


def annotator_for(v, campaign_metadata, entry):
    """What this viewer gets of one annotator: `label_for`, plus `alias` for a logged-in viewer (who can switch)."""
    annotator = label_for(v, campaign_metadata, entry)
    if v.logged_in:
        annotator["alias"] = entry["alias"]
    return annotator


def judge_alias(group):
    """The pseudonym of judge `group` (the model of an LLM campaign): `Judge 1` for the first model."""
    return f"Judge {group + 1}"


def judge_for(v, campaign_metadata, group, fallback):
    """What this viewer gets of one judge: `{key, label}`, the label being the model name only when the viewer may see
    real IDs (like `label_for`), else `judge_alias`. A logged-in viewer also gets `alias` (like `annotator_for`).
    A `group` that is no judge of the config (`None`) is named `fallback`, which is no secret, and has no alias."""
    config = (campaign_metadata or {}).get("config")
    key = "" if group is None else campaign_config.judge_key(group)
    if group is None:
        return {"key": key, "label": fallback}
    judge = {"key": key, "label": judge_alias(group)}
    if can_see_real_ids(v, campaign_metadata or {}):
        judge["label"] = campaign_config.judge_label(config, group, fallback)
    if v.logged_in:
        judge["alias"] = judge_alias(group)
    return judge


ANALYZE_PAGE_CONFIG_KEYS = ("annotation_span_categories", "text_lists")


def analyze_page_metadata(campaign_metadata):
    """The campaign metadata the Analyze page embeds for its scripts: the ID, the mode and the config keys they read.
    Nothing else of the config (prompts, API settings, the judges' models) reaches the page."""
    config = campaign_metadata.get("config") or {}
    return {
        "id": campaign_metadata.get("id"),
        "mode": campaign_metadata.get("mode"),
        "config": {k: config[k] for k in ANALYZE_PAGE_CONFIG_KEYS if k in config},
    }


# -----------------
# /example
# -----------------


def find_assignment(db, dataset, split, example_idx, annotator_id):
    """The `db.csv` row (a dict) of this example held by this annotator as assigned or finished, or None."""
    if db is None or len(db) == 0 or not annotators.normalize_id(annotator_id):
        return None
    for row in db.to_dict(orient="records"):
        if (
            str(row.get("dataset")) == str(dataset)
            and str(row.get("split")) == str(split)
            and str(row.get("example_idx")) == str(example_idx)
            and row.get("status") in (ASSIGNED, FINISHED)
            and annotators.same_id(row.get("annotator_id"), annotator_id)
        ):
            return row
    return None


def can_load_example(v, dataset_config, assignment=None):
    """A visible dataset: yes. A hidden one: only for the annotator it was assigned to (`assignment` found)."""
    if can_see_dataset(v, dataset_config):
        return True
    return assignment is not None


def example_payload(v, example_data, campaign_metadata_by_id, login_config, entry_for):
    """A copy of the example data that is safe for this viewer.

    Annotations are removed unless the viewer may open Browse. Kept annotations lose `annotator_id` and
    `jsonl_file` and carry `kind` ("human" or "llm") and `annotator = {key, label}` (from `annotator_for`; a model or an
    unregistered ID gets a label of its own); a logged-in viewer also gets `alias` for registered annotators
    (so the page can switch between names and aliases). `entry_for(campaign_id, annotator_id)` returns the
    registry entry or None. `can_show_names` is true only for a logged-in viewer with an annotator in the payload: only then are both
    the alias and the real ID sent, so only then is there anything to switch (a logged-out viewer gets no toggle).
    """
    data = copy.deepcopy(example_data)
    show_annotations = can_open(v, "browse", login_config)
    can_show_names = False

    for output in data.get("generated_outputs", []):
        kept = []
        for annotation in output.get("annotations", []) if show_annotations else []:
            raw_id = annotation.pop("annotator_id", None)
            annotation.pop("jsonl_file", None)
            metadata = campaign_metadata_by_id.get(annotation.get("campaign_id"))
            entry = entry_for(annotation.get("campaign_id"), raw_id) if raw_id and metadata else None
            human = (metadata or {}).get("mode") == "crowdsourcing"
            annotation["kind"] = "human" if human else "llm"
            group = annotation.get("annotator_group")
            if entry is not None:
                annotation["annotator"] = annotator_for(v, metadata, entry)
                can_show_names = can_show_names or v.logged_in
            elif human:  # a record whose ID is not in the registry
                annotation["annotator"] = {"key": f"g{group}", "label": f"Annotator (group {group})"}
            else:
                annotation["annotator"] = judge_for(v, metadata, group, annotation.get("campaign_id"))
                can_show_names = can_show_names or v.logged_in
            kept.append(annotation)
        output["annotations"] = kept

    data["can_show_names"] = can_show_names
    return data
