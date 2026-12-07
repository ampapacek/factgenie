#!/usr/bin/env python3

import datetime
import hashlib
import json
import logging
import os
import random
import re
import shutil
import time

import markdown
import pandas as pd
from flask import jsonify
from jinja2 import Template

import factgenie.annotation_record as annotation_record
import factgenie.annotation_store as annotation_store
import factgenie.annotators as annotators
import factgenie.campaign_config as campaign_config
import factgenie.redo as redo
import factgenie.utils as utils
import factgenie.workflows as workflows
from factgenie import CAMPAIGN_DIR, PREVIEW_STUDY_ID, TEMPLATES_DIR
from factgenie.annotation_store import StoreError, unit_of
from factgenie.campaign import CampaignMode, ExampleStatus

logger = logging.getLogger("factgenie")


def create_crowdsourcing_campaign(app, campaign_id, config, campaign_data):
    # create a new directory
    if os.path.exists(os.path.join(CAMPAIGN_DIR, campaign_id)):
        return jsonify({"error": "Campaign already exists"})

    try:
        os.makedirs(os.path.join(CAMPAIGN_DIR, campaign_id, "files"), exist_ok=True)

        # create the annotation CSV
        db = generate_crowdsourcing_campaign_db(app, campaign_data, config=config)
        db.to_csv(os.path.join(CAMPAIGN_DIR, campaign_id, "db.csv"), index=False)

        # save metadata
        with open(os.path.join(CAMPAIGN_DIR, campaign_id, "metadata.json"), "w") as f:
            json.dump(
                {
                    "id": campaign_id,
                    "mode": CampaignMode.CROWDSOURCING,
                    "config": config,
                    "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                },
                f,
                indent=4,
                ensure_ascii=False,
            )

        # prepare the crowdsourcing HTML page
        create_crowdsourcing_page(campaign_id, config)

        workflows.load_campaign(app, campaign_id)
    except Exception as e:
        # cleanup
        shutil.rmtree(os.path.join(CAMPAIGN_DIR, campaign_id))
        raise e


def create_crowdsourcing_page(campaign_id, config):
    final_page_path = os.path.join(CAMPAIGN_DIR, campaign_id, "pages", "annotate.html")

    os.makedirs(os.path.dirname(final_page_path), exist_ok=True)

    # assemble the crowdsourcing page
    parts = []
    for part in ["header", "body", "footer"]:
        part_path = os.path.join(TEMPLATES_DIR, CampaignMode.CROWDSOURCING, "annotate_{}.html".format(part))

        with open(part_path, "r") as f:
            parts.append(f.read())

    # the page is rendered by Jinja on every request, so the placeholder becomes the instance's prefix then
    instructions_html = link_static_files(markdown.markdown(config["annotator_instructions"]), "{{ host_prefix }}")

    # format only the body, keeping the unfilled templates in header and footer
    template = Template(parts[1])

    rendered_content = template.render(
        instructions=instructions_html,
        annotation_span_categories=config.get("annotation_span_categories", []),
        flags=generate_flags(config.get("flags", [])),
        options=generate_options(config.get("options", [])),
        sliders=generate_sliders(config.get("sliders", [])),
        text_fields=generate_text_fields(config.get("text_fields", [])),
    )

    # concatenate with header and footer
    content = parts[0] + rendered_content + parts[2]

    with open(final_page_path, "w") as f:
        f.write(content)


def link_static_files(html: str, prefix: str) -> str:
    """Put `prefix` before every src or href attribute that starts with /static/."""
    return re.sub(r"""\b(src|href)=(["'])/static/""", lambda m: f"{m.group(1)}={m.group(2)}{prefix}/static/", html)


def generate_text_fields(text_fields):
    if not text_fields:
        return ""

    text_fields_segment = "<div class='mt-2 mb-3'>"
    for i, text_field in enumerate(text_fields):
        text_fields_segment += f"""
            <div class="form-group crowdsourcing-text mb-4">
                <label for="textbox-crowdsourcing-{i}"><b>{text_field}</b></label>
                <textarea rows="3" class="form-control textbox-crowdsourcing" id="textbox-crowdsourcing-{i}"></textarea>
            </div>
        """
    text_fields_segment += "</div>"
    return text_fields_segment


def generate_options(options):
    if not options:
        return ""

    options_segment = "<div class='mt-2 mb-3'>"
    for i, option in enumerate(options):
        options_segment += f"""
            <div class="form-group crowdsourcing-option option-select mb-4">
                <div><label for="select-crowdsourcing-{i}"><b>{option["label"]}</b></label></div>
                <select class="form-select select-crowdsourcing mb-1" id="select-crowdsourcing-{i}">
                    <option value="" selected disabled>Select an option...</option>
        """
        for j, value in enumerate(option["values"]):
            options_segment += f"""<option class="select-crowdsourcing-{i}-value" value="{j}">{value}</option>
            """
        options_segment += """
                </select>
            </div>
        """

    return options_segment


def generate_sliders(sliders):
    if not sliders:
        return ""

    sliders_segment = "<div class='mt-2 mb-3'>"
    for i, slider in enumerate(sliders):
        sliders_segment += f"""
            <div class="form-group crowdsourcing-slider mb-4">
                <label for="slider-crowdsourcing-{i}"><b>{slider["label"]}</b></label>
                <input type="range" class="form-range slider-crowdsourcing" id="slider-crowdsourcing-{i}" min="{slider["min"]}" max="{slider["max"]}" step="{slider["step"]}">
                <div class="d-flex justify-content-between">
                    <div class="text-muted small"><span>{slider["min"]}</span></div>
                    <div><span id="slider-crowdsourcing-{i}-value" class="slider-crowdsourcing-value" data-default-value="?"></span></div>
                    <div class="text-muted small"><span>{slider["max"]}</span></div>
                </div>
            </div>
        """
    sliders_segment += "</div>"
    sliders_segment += """<script src="{{ host_prefix }}/static/js/render-sliders.js"></script>"""
    return sliders_segment


def generate_flags(flags):
    if not flags:
        return ""

    flags_segment = "<div class='mb-4'><p><b>Please check if you agree with any of the following statements:</b></p>"
    for i, flag in enumerate(flags):
        flags_segment += f"""
            <div class="form-check crowdsourcing-flag">
                <input class="form-check-input" type="checkbox" value="{i}" id="checkbox-{i}">
                <label class="form-check-label" for="checkbox-{i}">
                    {flag}
                </label>
            </div>
        """
    flags_segment += "</div>"

    return flags_segment


def generate_crowdsourcing_campaign_db(app, campaign_data, config):
    # load all outputs
    all_examples = []

    examples_per_batch = config["examples_per_batch"]
    annotators_per_example = config["annotators_per_example"]
    sort_order = config["sort_order"]

    for c in campaign_data:
        for i in workflows.get_output_ids(app, c["dataset"], c["split"], c["setup_id"]):
            all_examples.append(
                {
                    "dataset": c["dataset"],
                    "split": c["split"],
                    "example_idx": i,
                    "setup_id": c["setup_id"],
                }
            )

    # deterministic shuffling
    random.seed(42)

    # shuffle all examples and setups
    if sort_order == "shuffle-all":
        random.shuffle(all_examples)
    # sort examples by example_idx, shuffle setups
    elif sort_order == "sort-example-ids-shuffle-setups":
        random.shuffle(all_examples)
        all_examples = sorted(all_examples, key=lambda x: (x["example_idx"], x["dataset"], x["split"]))
    # sort examples by example_idx, keep the setup order
    elif sort_order == "sort-example-ids-keep-setups":
        all_examples = sorted(all_examples, key=lambda x: (x["example_idx"], x["dataset"], x["split"]))
    # keep all examples and setups in the default order
    elif sort_order == "keep-all":
        pass
    else:
        raise ValueError(f"Unknown sort order {sort_order}")

    df = pd.DataFrame.from_records(all_examples)

    # create a column for batch index and assign each example to a batch
    df["batch_idx"] = df.index // examples_per_batch
    batch_count = int(df["batch_idx"].max()) + 1 if not df.empty else 0

    # Create multiple copies of the dataframe for each annotator group
    dfs = []
    for annotator_group in range(annotators_per_example):
        df_copy = df.copy()
        df_copy["annotator_group"] = annotator_group
        # Offset by the actual number of batches so that the batch ids stay contiguous
        df_copy["batch_idx"] += annotator_group * batch_count
        dfs.append(df_copy)

    # Combine all dataframes
    df = pd.concat(dfs, ignore_index=True)

    df["annotator_id"] = ""
    df["status"] = ExampleStatus.FREE
    df["start"] = None
    df["end"] = None

    return df


def get_service_ids(service, args):
    """The service parameters of an annotation link; the annotator ID is normalized.

    Prolific and MTurk: a missing, empty or reserved ID means preview (`PREVIEW_STUDY_ID`).
    Local: an empty or reserved ID becomes "", and the route sends the person to the access page.
    """
    # we always need to have at least the annotator_id
    service_ids = {
        "annotator_id": None,
    }
    if service == "local":
        service_ids["annotator_id"] = args.get("annotatorId", "")
    elif service == "prolific":
        service_ids["annotator_id"] = args.get("PROLIFIC_PID", PREVIEW_STUDY_ID)
        service_ids["session_id"] = args.get("SESSION_ID", PREVIEW_STUDY_ID)
        service_ids["study_id"] = args.get("STUDY_ID", PREVIEW_STUDY_ID)
    elif service == "mturk":
        service_ids["annotator_id"] = args.get("workerId", PREVIEW_STUDY_ID)
        service_ids["session_id"] = args.get("assignmentId", PREVIEW_STUDY_ID)
        service_ids["study_id"] = args.get("hitId", PREVIEW_STUDY_ID)
    else:
        raise ValueError(f"Unknown service {service}")

    annotator_id = annotators.normalize_id(service_ids["annotator_id"])
    if annotators.is_reserved(annotator_id):
        annotator_id = "" if service == "local" else PREVIEW_STUDY_ID
    service_ids["annotator_id"] = annotator_id

    return service_ids


def parse_crowdsourcing_config(config, base=None, warnings=None):
    return campaign_config.from_form(config, CampaignMode.CROWDSOURCING, base, warnings)


def select_batch(db, seed, annotator_id, batch_order="random"):
    # If the annotator already has any examples with ExampleStatus.ASSIGNED, return that batch
    if annotator_id != PREVIEW_STUDY_ID:
        own_assigned = annotators.id_series_equals(db["annotator_id"], annotator_id) & (
            db["status"] == ExampleStatus.ASSIGNED
        )
        if own_assigned.any():
            assigned_batch = db.loc[own_assigned].iloc[0]
            logging.info(f"Reusing batch {assigned_batch['batch_idx']}")
            return assigned_batch["batch_idx"]

    free_batches = db[db["status"] == ExampleStatus.FREE]

    # With more annotator groups, the same example is in several batches:
    # do not offer an example this annotator has already taken
    if annotator_id != PREVIEW_STUDY_ID:
        key_cols = ["dataset", "split", "setup_id", "example_idx"]
        own_taken = annotators.id_series_equals(db["annotator_id"], annotator_id) & (db["status"] != ExampleStatus.FREE)
        taken = db.loc[own_taken, key_cols]
        if not taken.empty:
            taken_keys = set(map(tuple, taken.to_numpy()))
            free_keys = pd.Series(list(map(tuple, free_batches[key_cols].to_numpy())), index=free_batches.index)
            free_batches = free_batches[~free_keys.isin(taken_keys)]

    if batch_order == "sequential":
        return select_sequential_batch(free_batches, db)

    # Choose from the batches with the lowest annotator group
    eligible_batches = free_batches.groupby("batch_idx")["annotator_group"].min()

    eligible_batches = eligible_batches[eligible_batches == eligible_batches.min()]

    eligible_examples = free_batches[free_batches["batch_idx"].isin(eligible_batches.index)]

    # Randomly select an example (with its batch) from the eligible ones
    if not eligible_examples.empty:
        selected_example = eligible_examples.sample(n=1, random_state=seed).iloc[0]
        selected_batch_idx = selected_example["batch_idx"]

        logging.info(f"Selected batch {selected_batch_idx}")
        return selected_batch_idx
    else:
        raise ValueError("No available batches")


def select_sequential_batch(free_batches, db):
    """The free batch of the lowest position (rank of batch_idx inside its annotator group),
    then the lowest annotator group, then the lowest batch_idx. Raises ValueError when nothing is free."""
    if free_batches.empty:
        raise ValueError("No available batches")

    # positions come from the whole table, so they do not shift when earlier batches are taken
    batches = db[["annotator_group", "batch_idx"]].drop_duplicates()
    batches["position"] = batches.groupby("annotator_group")["batch_idx"].rank(method="dense") - 1
    free = free_batches[["annotator_group", "batch_idx"]].drop_duplicates()
    free = free.merge(batches, on=["annotator_group", "batch_idx"])
    selected = free.sort_values(["position", "annotator_group", "batch_idx"]).iloc[0]

    logging.info(f"Selected batch {selected['batch_idx']} (position {int(selected['position'])})")
    return selected["batch_idx"]


def is_per_example(campaign):
    """Whether the campaign saves each example when it is marked complete (the preview never does)."""
    return campaign.metadata.get("config", {}).get("save_mode", "batch") == "per_example"


def item_of_row(row):
    return {
        "dataset": str(row["dataset"]),
        "split": str(row["split"]),
        "setup_id": str(row["setup_id"]),
        "example_idx": int(row["example_idx"]),
        "batch_idx": int(row["batch_idx"]),
        "annotator_group": int(row["annotator_group"]),
    }


def form_item(row, record, categories=None):
    """The page item of a row with a saved record: the unit, `saved`, and the record's content for the form.

    Takes whatever record it is given (7c's saved items, redo). With `categories` (the campaign's span
    categories), spans of an unknown category are dropped with one log line.
    """
    item = item_of_row(row)
    item["saved"] = True
    if record:
        spans = record.get("annotations", [])
        if categories is not None and isinstance(spans, list):
            kept = [span for span in spans if _known_category(span, len(categories))]
            if len(kept) != len(spans):
                logger.warning(
                    f"Dropped {len(spans) - len(kept)} span(s) of an unknown category from the form of "
                    f"{row['dataset']}/{row['split']}/{row['setup_id']}/{row['example_idx']}"
                )
            spans = kept
        item["annotations"] = spans
        item["flags"] = record.get("flags", [])
        item["options"] = record.get("options", [])
        item["sliders"] = record.get("sliders", [])
        item["textFields"] = record.get("text_fields", [])
        item["textLists"] = record.get("text_lists", [])
        if record.get("skipped") is True:
            item["skipped"] = True
            if record.get("skip_reason"):
                item["skipReason"] = record["skip_reason"]
    return item


def _known_category(span, count):
    try:
        return 0 <= int(span.get("type")) < count
    except (AttributeError, TypeError, ValueError):
        return False


def get_examples_for_batch(db, batch_idx, per_example_of=None):
    """The page items of a batch. In per-example mode `per_example_of` is (annotator_id, {unit: record}, span
    categories): only the annotator's own rows are sent, a finished one with its record."""
    annotator_batch = []

    # find all examples for this batch and annotator group
    batch_examples = db[db["batch_idx"] == batch_idx]

    for _, row in batch_examples.iterrows():
        if per_example_of is None:
            annotator_batch.append(item_of_row(row))
            continue

        annotator_id, records, categories = per_example_of
        if not annotators.same_id(row["annotator_id"], annotator_id):
            continue
        if row["status"] == ExampleStatus.FINISHED:
            annotator_batch.append(form_item(row, records.get(unit_of(row)), categories))
        else:
            annotator_batch.append(item_of_row(row))

    return annotator_batch


def select_batch_with_saved_items(db, annotator_id):
    """The batch of the annotator's latest finished row, or None when nothing is saved yet."""
    own_finished = annotators.id_series_equals(db["annotator_id"], annotator_id) & (
        db["status"] == ExampleStatus.FINISHED
    )
    if not own_finished.any():
        return None
    finished = db.loc[own_finished]
    latest = finished.sort_values(["end", "batch_idx"], na_position="first").iloc[-1]
    return latest["batch_idx"]


def get_redo_items(app, campaign, annotator_id, include_completed=False):
    """The annotator's redo items as page items, each filled from the unit's record, or [] when there are none.

    An item is served only while its row is finished and its record belongs to the annotator. Nothing is assigned
    or changed. `include_completed` adds the items already redone (for "Show saved items").
    """
    if annotators.is_reserved(annotator_id):
        return []
    categories = campaign.metadata.get("config", {}).get("annotation_span_categories") or []
    out = []
    # a transaction without changes writes nothing; it gives one consistent view of queue, rows and records
    with campaign.store(lock=app.db["lock"]).transaction() as tx:
        queue = redo.load(tx.read_file(redo.QUEUE))
        for entry in redo.items_for(queue, annotator_id, include_completed):
            unit = unit_of(entry)
            try:
                row = tx.db.loc[tx.row(unit)]
            except StoreError:
                row = None
            record = tx.record(unit)
            owner = (record or {}).get("metadata", {}).get("annotator_id")
            if row is None or row["status"] != ExampleStatus.FINISHED or not annotators.same_id(owner, annotator_id):
                logger.warning(f"Redo item {entry['redo_id']} of {campaign.campaign_id} cannot be served")
                continue
            item = form_item(row, record, categories)
            item["saved"] = entry["status"] == redo.COMPLETED
            # the spans were made on the stored output; the page shows that one
            item["output"] = record.get("output")
            item["redo"] = {
                "id": entry["redo_id"],
                "status": entry["status"],
                "instruction": entry.get("instruction") or "",
                "matches": entry.get("matches") or [],
            }
            out.append(item)
    return out


def make_seed(start, service_ids):
    # 32 bits of a hash of the start time and the service ids (what numpy accepts as a random state)
    digest = hashlib.sha256((str(start) + str(list(service_ids.values()))).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big")


def get_annotator_batch(app, campaign, service_ids, batch_idx=None, show_saved_items=False):
    """The batch the annotator works on, assigned to them. In per-example mode (never for the preview) a reused
    batch only assigns the rows that are not finished, and only the annotator's own rows are sent, the finished
    ones with their records. `show_saved_items` serves the batch of the annotator's latest finished row, or the
    current batch when nothing is saved yet."""
    # read, select, assign and write in one store transaction: it holds the app lock and the file lock that keeps
    # out the other server processes, and loads db.csv fresh; the preview changes nothing, so nothing is written
    store = campaign.store(lock=app.db["lock"])
    with store.transaction() as tx:
        db = tx.db
        annotator_id = service_ids["annotator_id"]
        per_example = is_per_example(campaign) and annotator_id != PREVIEW_STUDY_ID

        logger.info(f"Acquiring lock for {annotator_id}")
        start = int(time.time())
        seed = make_seed(start, service_ids)
        reviewing = False

        if not batch_idx:
            # usual case: an annotator opened the annotation page, we need to select the batch
            if per_example and show_saved_items:
                batch_idx = select_batch_with_saved_items(db, annotator_id)
                reviewing = batch_idx is not None
            if batch_idx is None:
                try:
                    batch_idx = select_batch(db, seed, annotator_id, campaign.metadata["config"]["batch_order"])
                except ValueError as e:
                    logger.info(str(e))
                    # no available batches
                    return []
        else:
            # preview mode with the specific batch
            batch_idx = int(batch_idx)

        mask = db["batch_idx"] == batch_idx

        # we do not block the example if we are in preview mode
        if annotator_id != PREVIEW_STUDY_ID:
            if per_example:
                # finished rows stay as they are; rows of another annotator are never taken over
                own = annotators.id_series_equals(db["annotator_id"], annotator_id)
                free = db["status"] == ExampleStatus.FREE
                assign_mask = mask & (free | (own & (db["status"] == ExampleStatus.ASSIGNED)))
                if reviewing:
                    # looking at saved items must not take the free rows of that batch
                    assign_mask = assign_mask & own
            else:
                assign_mask = mask
            db.loc[assign_mask, "status"] = ExampleStatus.ASSIGNED
            db.loc[assign_mask, "start"] = start
            db.loc[assign_mask, "annotator_id"] = annotator_id

        per_example_of = None
        if per_example:
            records = {unit: record for unit, record in store.records()}
            categories = campaign.metadata["config"].get("annotation_span_categories") or []
            per_example_of = (annotator_id, records, categories)
        annotator_batch = get_examples_for_batch(db, batch_idx, per_example_of)
        logging.info(f"Releasing lock for {annotator_id}")

    campaign.db = tx.db
    return annotator_batch


def preview_message(app):
    return (
        '<div class="alert alert-info" role="alert"><p>This is a preview. No annotations were saved. '
        f'Click <a href="{app.config["host_prefix"]}/crowdsourcing"><b>here</b></a> to go back to the campaign view.</p>'
        "<p><i>This message will not be displayed to the annotators.</i></p></div>"
    )


def preview_submission(app, campaign, annotation_set):
    """The read-only completion of the operator's preview: the items are checked as a real submit would check
    them (one batch, known examples, outputs found), then the final message is shown. Nothing is written."""
    try:
        with campaign.store(lock=app.db["lock"]).transaction() as tx:
            # the preview page always sends a whole batch
            rows = submission_rows(tx, annotation_set, batch_mode=True)
            for item, idx in zip(annotation_set, rows):
                submission_content(app, campaign, tx.db.loc[idx], item)
            # nothing is saved, so the transaction ends without writing
    except StoreError as e:
        return utils.error(str(e))

    final_message_html = markdown.markdown(campaign.metadata["config"]["final_message"])
    return utils.success(message=final_message_html + preview_message(app))


def submission_rows(tx, annotation_set, batch_mode):
    """The db.csv row of each item, matched by unit. Refuses a set that does not map one to one onto rows and,
    in batch mode, one that does not cover exactly the rows of one batch."""
    if not annotation_set:
        raise StoreError("No annotations were sent.")

    rows = []
    for item in annotation_set:
        idx = tx.row(unit_of(item))
        if idx in rows:
            raise StoreError(f"Example {item.get('example_idx')} was sent twice.")
        rows.append(idx)

    if batch_mode:
        batches = tx.db.loc[rows, "batch_idx"].unique()
        if len(batches) != 1:
            raise StoreError("The annotations sent belong to several batches.")
        batch_rows = tx.db.index[tx.db["batch_idx"] == batches[0]]
        if set(batch_rows) != set(rows):
            raise StoreError(
                f"The annotations sent do not cover batch {batches[0]}: {len(rows)} of {len(batch_rows)} examples."
            )
    return rows


class NotAssigned(StoreError):
    """The batch belongs to another annotator now; the page shows the message and offers no retry."""


NOT_ASSIGNED_MESSAGE = (
    "This batch was given to another annotator after a long pause; your annotations were not saved. "
    "Download them below and send them to the organizer."
)


def check_row_owner(row, annotator_id, is_backup_import):
    """Raises StoreError if this annotator may not save the record of this row.

    A normal submit also takes a free row: the idle check freed it while the annotator was still working and nobody
    has been given it since.
    """
    owner = row["annotator_id"]
    if is_backup_import:
        # a backup goes to free rows and to rows of the same annotator
        if row["status"] != ExampleStatus.FREE and not annotators.same_id(owner, annotator_id):
            raise StoreError(f"Batch {row['batch_idx']} is held by another annotator; nothing was imported.")
        return
    if row["status"] == ExampleStatus.FREE:
        return
    if not annotators.same_id(owner, annotator_id):
        raise NotAssigned(NOT_ASSIGNED_MESSAGE)


def submission_content(app, campaign, row, item):
    """The saved content of one item (M2), with the output it annotates. Problems are logged."""
    output = workflows.get_output_for_setup(
        dataset=row["dataset"],
        split=row["split"],
        setup_id=row["setup_id"],
        example_idx=row["example_idx"],
        app=app,
        force_reload=False,
    )
    if output is None:
        raise StoreError(f"No output found for example {row['example_idx']} of {row['dataset']}/{row['split']}.")

    problems = []
    content = annotation_record.from_submission(item, output["output"], campaign.metadata["config"], problems)
    for problem in problems:
        logger.warning(
            f"Annotation with a problem: {campaign.campaign_id}, batch {row['batch_idx']}, "
            f"example {row['example_idx']}: {problem}"
        )
    return content


def save_annotations(app, campaign_id, annotation_set, annotator_id, is_backup_import=False):
    """Save a submission through the annotation store: all of it or nothing, each item on the row of its unit."""
    campaign = workflows.load_campaign(app, campaign_id=campaign_id)

    try:
        annotation_store.check_annotator(annotator_id)
        if any(isinstance(item, dict) and "redo" in item for item in annotation_set or []):
            raise StoreError("Redo items are saved one by one with Save or Keep.")
        registry = annotators.Registry(campaign.dir, app.config.get("annotator_aliases") or [])
        if is_backup_import:
            annotator_id = registry.resolve(annotator_id)

        store = campaign.store(lock=app.db["lock"])
        with store.transaction() as tx:
            rows = submission_rows(tx, annotation_set, batch_mode=store.save_mode == "batch")
            for idx in rows:
                check_row_owner(tx.db.loc[idx], annotator_id, is_backup_import)
            if is_backup_import:
                # an imported backup may come from a name the registry does not know yet
                annotator_id = registry.ensure(annotator_id)["id"]

            now = int(time.time())
            for item, idx in zip(annotation_set, rows):
                if tx.db.loc[idx, "status"] == ExampleStatus.FREE:
                    # freed by the idle check during a long pause: this annotator takes it back
                    tx.db.loc[idx, "annotator_id"] = annotator_id
                    tx.db.loc[idx, "start"] = now
                if is_backup_import:
                    tx.db.loc[idx, "annotator_id"] = annotator_id
                    if pd.isna(tx.db.loc[idx, "start"]):
                        tx.db.loc[idx, "start"] = now
                tx.db.loc[idx, "end"] = now
                row = tx.db.loc[idx]

                content = submission_content(app, campaign, row, item)
                record = workflows.build_record(CampaignMode.CROWDSOURCING, campaign, row, content)
                tx.save(unit_of(row), record)
    except (StoreError, annotators.IdentityError) as e:
        logger.info(f"Annotations for {campaign_id} by {annotator_id} refused: {e}")
        return utils.error(str(e), **({"reason": "not_assigned"} if isinstance(e, NotAssigned) else {}))
    except Exception as e:
        logger.exception(f"Annotations for {campaign_id} by {annotator_id} could not be saved")
        return utils.error(f"Annotations could not be saved: {e}")

    campaign.db = tx.db
    batches = sorted(set(int(b) for b in tx.db.loc[rows, "batch_idx"]))
    logger.info(
        f"Annotations for {campaign_id} (batch {', '.join(map(str, batches))}, annotator {annotator_id}) "
        f"saved{' from backup import' if is_backup_import else ''}."
    )

    final_message_html = markdown.markdown(campaign.metadata["config"]["final_message"])

    return utils.success(message=final_message_html)


def save_annotation_item(app, campaign_id, item, annotator_id):
    """Per-example mode: save one example when the annotator marks it complete (a one-item `save_annotations`)."""
    if annotator_id == PREVIEW_STUDY_ID:
        return utils.error("Preview mode is read-only. Preview annotations are not saved.")
    if not isinstance(item, dict):
        return utils.error("No annotation was sent.")

    campaign = workflows.load_campaign(app, campaign_id=campaign_id)
    if not is_per_example(campaign):
        return utils.error("This campaign does not save examples one by one.")

    answer = save_annotations(app, campaign_id, [item], annotator_id)
    payload = answer.get_json()
    if payload.get("success") is not True:
        return answer

    return jsonify(success=True, item=item_of_row(item), message="Annotation saved.", final_message=payload["message"])


def save_redo_item(app, campaign, redo_id, item, annotator_id, keep=False):
    """Save one redo item: the record, `db.csv`, the queue and the revision log in one transaction.

    The new record is built as a normal save builds it, on the old record's stored output (what the spans were made
    on); the row keeps its `end`. With `keep`, only the item is marked done.
    """
    if annotators.is_reserved(annotator_id):
        return utils.error("Annotations cannot be saved under this annotator ID.")
    if not keep and not isinstance(item, dict):
        return utils.error("No annotation was sent.")
    try:
        with campaign.store(lock=app.db["lock"]).transaction() as tx:
            entry = redo.item_by_id(redo.read_queue(tx), redo_id)
            if entry is None:
                raise redo.RedoError("This redo item does not exist.")
            unit = unit_of(entry)
            new_record = None
            if not keep:
                if redo.as_unit(item) != unit:
                    raise redo.RedoError("The annotation does not belong to this redo item.")
                old_record = tx.record(unit)
                if old_record is None:
                    raise redo.RedoError("The example has no saved annotation.")
                row = tx.db.loc[tx.row(unit)]
                problems = []
                content = annotation_record.from_submission(
                    item, old_record.get("output"), campaign.metadata["config"], problems
                )
                for problem in problems:
                    logger.warning(f"Redo annotation with a problem: {campaign.campaign_id}, {redo_id}: {problem}")
                new_record = workflows.build_record(CampaignMode.CROWDSOURCING, campaign, row, content)
            redo.save(tx, redo_id, annotator_id, new_record)
            remaining = len(redo.items_for(redo.read_queue(tx), annotator_id))
            row = tx.db.loc[tx.row(unit)]
    except (redo.RedoError, StoreError) as e:
        logger.info(f"Redo item {redo_id} of {campaign.campaign_id} by {annotator_id} refused: {e}")
        return utils.error(str(e))

    campaign.db = tx.db
    logger.info(f"Redo item {redo_id} of {campaign.campaign_id} {'kept' if keep else 'saved'} by {annotator_id}.")
    return jsonify(success=True, item=item_of_row(row), remaining=remaining)
