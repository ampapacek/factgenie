#!/usr/bin/env python3

import json
import logging
import os
import sys
import traceback
from collections import defaultdict

import pandas as pd

from factgenie import (
    annotation_record,
    annotation_tables,
    annotators,
    campaign_config,
    example_parts,
)
from factgenie.campaign import CampaignMode

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))

logger = logging.getLogger("factgenie")


def campaign_tables(app, campaign):
    """The M6 tables of one campaign, from M6's cache. The registry (M3) is read only for human campaigns."""
    registry = None
    if campaign.metadata["mode"] == CampaignMode.CROWDSOURCING:
        registry = annotators.Registry(campaign.dir, app.config.get("annotator_aliases") or [])
    return annotation_tables.tables(campaign.dir, campaign.metadata, registry)


def example_index_of(submissions, annotation_span_categories):
    """One row per saved record (the M6 `submissions`) with `cat_<i>`: the number of spans of category i."""
    example_index = submissions.copy()
    for i in range(len(annotation_span_categories)):
        example_index[f"cat_{i}"] = example_index["annotations"].apply(
            lambda anns, i=i: sum(1 for a in anns if isinstance(a, dict) and a.get("text") and a.get("type") == i)
        )
    return example_index


def span_index_of(tables, annotation_span_categories):
    """One row per span of the M6 tables, with `annotation_type` (the category index) and `annotator_id`.
    A span with a category outside the campaign's categories is left out."""
    span_index = tables.spans.rename(columns={"category_idx": "annotation_type"})
    span_index = span_index.dropna(subset=["annotation_start", "annotation_type"])
    span_index = span_index[span_index["annotation_type"].between(0, len(annotation_span_categories) - 1)]
    span_index = span_index.copy()
    span_index["annotation_type"] = span_index["annotation_type"].astype(int)
    span_index["annotation_start"] = span_index["annotation_start"].astype(int)

    unit = ["split", "dataset", "setup_id", "example_idx", "annotator_group"]
    ids = tables.submissions[unit + ["annotator_id"]].drop_duplicates(unit)
    return span_index.merge(ids, on=unit, how="left").reset_index(drop=True)


def generate_example_index(app, campaign):
    logger.info(f"Preparing example index for campaign {campaign.campaign_id}")
    categories = campaign.metadata["config"]["annotation_span_categories"]
    return example_index_of(campaign_tables(app, campaign).submissions, categories)


def generate_span_index(app, campaign):
    logger.info(f"Preparing span index for campaign {campaign.campaign_id}")
    categories = campaign.metadata["config"]["annotation_span_categories"]
    return span_index_of(campaign_tables(app, campaign), categories)


def compute_ann_counts(df):
    """
    Compute annotation counts for each annotation type (separately for each dataset, split, setup_id).
    """
    logger.info("Computing annotation counts")

    # Create multi-index groupby once
    grouped = df.groupby(["dataset", "split", "setup_id", "annotation_type"]).size().reset_index(name="ann_count")

    # Create complete multi-index for all combinations
    idx = pd.MultiIndex.from_product(
        [df["dataset"].unique(), df["split"].unique(), df["setup_id"].unique(), sorted(df["annotation_type"].unique())],
        names=["dataset", "split", "setup_id", "annotation_type"],
    )

    # Reindex to include all combinations with zeros
    results = (
        grouped.set_index(["dataset", "split", "setup_id", "annotation_type"]).reindex(idx, fill_value=0).reset_index()
    )

    return results


GROUP = ["dataset", "split", "setup_id"]


def annotator_names(example_index):
    """One name per annotator of the rows: the registry key, or `g<group>` where there is none (LLM campaigns).
    Used only to group rows on the server; it is never sent to a page."""
    key = example_index["annotator_key"].fillna("").astype(str)
    return key.where(key != "", "g" + example_index["annotator_group"].astype(str))


def not_skipped(submissions):
    return submissions[submissions["state"] != annotation_record.SKIPPED]


def select_annotators(tables, keys):
    """The tables of the annotators with these keys. A key that no annotator of the campaign has is ignored; with
    no known key left, everybody stays."""
    known = set(tables.submissions["annotator_key"].astype(str)) - {""}
    keys = {str(k) for k in keys or []} & known
    if not keys:
        return tables
    return annotation_tables.Tables(
        submissions=tables.submissions[tables.submissions["annotator_key"].isin(keys)],
        spans=tables.spans[tables.spans["annotator_key"].isin(keys)],
        assignments=tables.assignments[tables.assignments["annotator_key"].isin(keys)],
    )


def compute_averages(ann_counts, example_index):
    """Add `example_count` (distinct outputs), `annotation_count` (their non-skipped records), `avg_count` and
    `prevalence` to the counts of every (dataset, split, setup, category). Each non-skipped record counts once (an
    empty record counts: "nothing here" was the answer)."""
    logger.info("Computing average annotation counts")

    records = not_skipped(example_index)
    counts = (
        records.groupby(GROUP)
        .agg(example_count=("example_idx", "nunique"), annotation_count=("example_idx", "size"))
        .reset_index()
    )
    ann_counts = ann_counts.merge(counts, on=GROUP, how="left")
    ann_counts[["example_count", "annotation_count"]] = ann_counts[["example_count", "annotation_count"]].fillna(0)
    ann_counts = ann_counts.astype({"example_count": int, "annotation_count": int})

    groups = {key: rows for key, rows in records.groupby(GROUP)} if not records.empty else {}

    def averages(row):
        rows = groups.get((row["dataset"], row["split"], row["setup_id"]))
        if rows is None:
            return pd.Series({"avg_count": 0.0, "prevalence": 0.0})
        n = len(rows)
        has = rows[f"cat_{row['annotation_type']}"]
        return pd.Series({"avg_count": has.sum() / n, "prevalence": (has > 0).sum() / n})

    if ann_counts.empty:
        ann_counts["avg_count"] = []
        ann_counts["prevalence"] = []
        return ann_counts
    ann_counts[["avg_count", "prevalence"]] = ann_counts.apply(averages, axis=1).round(3)
    return ann_counts


AGGREGATES = {
    "avg_count": "mean",
    "ann_count": "sum",
    "example_count": "sum",
    "annotation_count": "sum",
    "prevalence": "mean",
}


def aggregate_ann_counts(ann_counts, groupby):
    if groupby == "span":
        aggregated = ann_counts.groupby("annotation_type").agg(AGGREGATES).reset_index().to_dict(orient="records")

    elif groupby == "setup":
        # keep individual annotation categories, but aggregate setup_ids for each dataset, split
        aggregated = (
            ann_counts.groupby(["setup_id", "annotation_type"]).agg(AGGREGATES).reset_index().to_dict(orient="records")
        )

    elif groupby == "dataset":
        # keep individual annotation categories, but aggregate datasets for each split, setup_id
        aggregated = (
            ann_counts.groupby(["dataset", "split", "annotation_type"])
            .agg(AGGREGATES)
            .reset_index()
            .to_dict(orient="records")
        )

    # round to three decimal places
    for a in aggregated:
        a["avg_count"] = round(a["avg_count"], 3)
        a["prevalence"] = round(a["prevalence"], 3)

    return aggregated


def _add_text_list_stats(extra_fields_stats, records_lists, definitions):
    """Per list: `items` (their count) and the count of its empty label; per choice group `"<list> / <group>"`: the
    count of each value, "—" for an item without one."""
    empty_labels = {d.get("label"): d.get("empty_label") for d in definitions or [] if isinstance(d, dict)}
    for text_lists in records_lists:
        for text_list in text_lists if isinstance(text_lists, list) else []:
            if not isinstance(text_list, dict) or not text_list.get("label"):
                continue
            label = text_list["label"]
            items = [item for _, item in annotation_record.list_items({"text_lists": [text_list]})]
            counts = extra_fields_stats.setdefault(label, defaultdict(int))
            counts["items"] += len(items)
            if text_list.get("empty_confirmed") is True:
                counts[empty_labels.get(label) or campaign_config.TEXT_LIST_EMPTY_LABEL] += 1
            for item in items:
                for choice in item.get("choices") or []:
                    if not isinstance(choice, dict):
                        continue
                    group_counts = extra_fields_stats.setdefault(f"{label} / {choice.get('label')}", defaultdict(int))
                    for value in choice.get("values") or ["—"]:
                        group_counts[value] += 1


def compute_extra_fields_stats(example_index, text_lists=()):
    """Value counts of every flag, option, slider and text field label; with `text_lists` (the campaign's list
    definitions), also the counts of its lists."""
    extra_fields_stats = {}

    try:
        for field in ["flags", "options", "sliders", "text_fields"]:
            # each of `example_index[field]` is a list of dicts
            # each dict contains `label` and `value` keys
            # we want to count the number of occurrences of each `value` for each unique `label`
            # and then assign the dictionary with these counts to extra_fields_stats[label]

            if field not in example_index.columns:
                continue

            # find unique labels
            labels = set()
            for example in example_index[field]:
                for d in example:
                    labels.add(d["label"])

            # create a dictionary for each label
            for label in labels:
                extra_fields_stats[label] = defaultdict(int)

            # count the occurrences of each value for each label
            for example in example_index[field]:
                for d in example:
                    extra_fields_stats[d["label"]][d["value"]] += 1
    except Exception as e:
        logger.error(f"Error while computing extra fields statistics: {e}")
        traceback.print_exc()

    if text_lists and "text_lists" in example_index.columns:
        _add_text_list_stats(extra_fields_stats, example_index["text_lists"], text_lists)
    return extra_fields_stats


def _summary(values, names):
    """count, annotators, min, max, avg and spread (population standard deviation) of the values of one slider;
    `names` are their annotators."""
    series = pd.Series(values, dtype=float)
    return {
        "count": int(len(series)),
        "annotators": int(len(set(names))),
        "min": round(float(series.min()), 3),
        "max": round(float(series.max()), 3),
        "avg": round(float(series.mean()), 3),
        "spread": round(float(series.std(ddof=0)), 3),
    }


def slider_stats(submissions, slider_order=()):
    """The slider values of the non-skipped records: `{"labels", "overall", "by_setup", "by_example"}`, or None when
    there is no slider value.

    `overall` and `by_setup` have one row per slider (and setup) with `_summary`; `by_example` has one row per
    (dataset, split, setup, example) with `sliders = {label: {count, avg, min, max}}` over the annotations of the
    output. Sliders come in the order of `slider_order` (the campaign config), then the others sorted."""
    records = not_skipped(submissions)
    rows = []
    for record, name in zip(records.to_dict(orient="records"), annotator_names(records) if len(records) else []):
        for label, value in annotation_record.slider_values(record).items():
            rows.append(
                {
                    **{k: record[k] for k in GROUP + ["example_idx"]},
                    "label": label,
                    "value": value,
                    "annotator": name,
                }
            )
    if not rows:
        return None
    values = pd.DataFrame(rows)

    labels = [label for label in dict.fromkeys(slider_order) if label in set(values["label"])]
    labels += sorted(set(values["label"]) - set(labels))

    def summaries(group):
        return {label: _summary(g["value"], g["annotator"]) for label, g in group.groupby("label")}

    overall = [{"label": label, **summary} for label, summary in summaries(values).items()]
    overall.sort(key=lambda r: labels.index(r["label"]))

    by_setup = []
    for setup_id, group in values.groupby("setup_id", sort=True):
        by_setup += [{"setup_id": setup_id, "label": label, **s} for label, s in summaries(group).items()]
    by_setup.sort(key=lambda r: (r["setup_id"], labels.index(r["label"])))

    by_example = []
    for key, group in values.groupby(GROUP + ["example_idx"], sort=True):
        sliders = {}
        for label, g in group.groupby("label"):
            sliders[label] = {
                "count": int(len(g)),
                "avg": round(float(g["value"].mean()), 3),
                "min": round(float(g["value"].min()), 3),
                "max": round(float(g["value"].max()), 3),
            }
        by_example.append(
            {"dataset": key[0], "split": key[1], "setup_id": key[2], "example_idx": int(key[3]), "sliders": sliders}
        )
    return {"labels": labels, "overall": overall, "by_setup": by_setup, "by_example": by_example}


def example_previews(datasets, keys):
    """`{(dataset, split, example_idx): {"id": str | None, "text": str}}` for these examples.

    `datasets` is `{dataset_id: Dataset}`. `text` is `example_parts.preview_text`: the dataset's `preview_part`, else
    its first part, else the beginning of the input text. An example that cannot be read has `{"id": None, "text": ""}`.
    """
    previews = {}
    for dataset_id, split, example_idx in dict.fromkeys(keys):
        previews[(dataset_id, split, example_idx)] = {"id": None, "text": ""}
        dataset = datasets.get(dataset_id)
        if dataset is None:
            continue
        try:
            example = dataset.get_example(split, example_idx)
            parts = dataset.get_parts(example) or {}
            texts = parts.get("texts") or {}
            preview_part = dataset.part_config.get("preview_part")
            input_text = ""
            if not any(texts.values()):
                try:
                    html = dataset.render(example=example)
                except Exception:
                    html = None
                if html is None:
                    html = example if isinstance(example, str) else json.dumps(example, ensure_ascii=False)
                input_text = example_parts.text_of(str(html))
            previews[(dataset_id, split, example_idx)] = {
                "id": parts.get("id"),
                "text": example_parts.preview_text(texts, preview_part, input_text),
            }
        except Exception as e:
            logger.warning(f"Cannot read the example {dataset_id}/{split}/{example_idx} for a preview: {e}")
    return previews


def attach_previews(sliders, previews):
    """Put `preview = {"id", "text"}` on every `by_example` row of `slider_stats` (in place)."""
    for row in (sliders or {}).get("by_example", []):
        row["preview"] = previews.get((row["dataset"], row["split"], row["example_idx"]), {"id": None, "text": ""})


def compute_statistics(tables, categories, selected_keys=None, slider_order=(), text_lists=()):
    """The statistics of the Spans and Sliders tabs: `{"ann_counts", "extra_fields", "sliders"}` (a key is missing when
    there is nothing to show). `tables` are the M6 tables of the campaign, `categories` its span categories,
    `selected_keys` the annotator keys to keep (None: everybody), `slider_order` the slider labels of the campaign
    config, `text_lists` its text list definitions. No Flask."""
    statistics = {}

    tables = select_annotators(tables, selected_keys)
    span_index = span_index_of(tables, categories)
    example_index = example_index_of(tables.submissions, categories)

    if not span_index.empty:
        annotation_counts = compute_ann_counts(span_index)
        annotation_counts = compute_averages(annotation_counts, example_index)
        annotation_counts = annotation_counts.fillna(0.0)

        statistics["ann_counts"] = {
            "full": annotation_counts.to_dict(orient="records"),
            "span": aggregate_ann_counts(annotation_counts, "span"),
            "setup": aggregate_ann_counts(annotation_counts, "setup"),
            "dataset": aggregate_ann_counts(annotation_counts, "dataset"),
        }

    sliders = slider_stats(tables.submissions, slider_order)
    if sliders:
        statistics["sliders"] = sliders

    example_index = not_skipped(example_index)
    if not example_index.empty:
        statistics["extra_fields"] = compute_extra_fields_stats(example_index, text_lists)

    return statistics


def compute_span_index(app, selected_campaigns, campaigns, combinations=None):
    span_index = []

    # deduplicate
    selected_campaigns = list(set(selected_campaigns))

    for campaign_id in selected_campaigns:
        df = generate_span_index(app, campaigns[campaign_id])

        # filter out examples that are not in the selected combinations (dataset, split, setup_id)
        if combinations:
            df = df[df.apply(lambda x: (x["dataset"], x["split"], x["setup_id"]) in combinations, axis=1)]

        # Make sure that annotation_start is an integer
        df["annotation_start"] = df["annotation_start"].astype(int)
        df["annotation_end"] = df["annotation_start"] + df["annotation_text"].str.len()
        df["annotator_group_id"] = df.apply(
            lambda x: format_group_id(x["campaign_id"], str(x["annotator_group"])), axis=1
        )
        span_index.append(df)

    span_index = pd.concat(span_index, ignore_index=True)

    columns_to_drop = [
        "annotation_span_categories",
        # "annotator_id",
        "annotation_granularity",
        "annotation_overlap_allowed",
        "output_format",
        "citation_display",
        "flags",
        "options",
        "sliders",
        "text_fields",
        "text_lists",
        "text_list_empty_labels",
        "jsonl_file",
        # "annotation_text",
    ]

    # Only drop columns that exist in the DataFrame
    existing_columns = [col for col in columns_to_drop if col in span_index.columns]
    span_index = span_index.drop(columns=existing_columns)

    span_index["annotator_group"] = span_index["annotator_group"].astype(int)

    return span_index


def assert_common_categories(campaign_ids, campaign_index):
    """Verify that all campaigns share the same annotation categories."""
    common_category_names = None

    for campaign_id in campaign_ids:
        campaign = campaign_index[campaign_id]
        categories = campaign.metadata["config"]["annotation_span_categories"]
        category_names = [category["name"] for category in categories]

        if common_category_names is None:
            common_category_names = category_names
        elif common_category_names != category_names:
            logger.error(
                f"Annotation span categories do not match across campaigns: {common_category_names} vs {category_names}"
            )
            return False

    category_list = ", ".join([f"{i}: {category_name}" for i, category_name in enumerate(common_category_names)])
    logger.info(f"Categories: {category_list}")
    return True


def format_group_id(campaign_id, group):
    """Format annotator group ID."""
    if group is None:
        return f"{campaign_id}-anngroup-all"

    return f"{campaign_id}-anngroup-{group}"


def get_common_examples(first_campaign_data, second_campaign_data, first_group=None, second_group=None):
    """Find common examples between two annotator groups.

    If a group is None, all examples from that campaign are considered regardless of group.
    """
    # Filter examples for first group (or all if first_group is None)
    if first_group is None:
        first_examples = first_campaign_data[first_campaign_data["status"] == "finished"][
            ["dataset", "split", "setup_id"]
        ].drop_duplicates()
    else:
        first_examples = first_campaign_data[
            (first_campaign_data["annotator_group"] == first_group) & (first_campaign_data["status"] == "finished")
        ][["dataset", "split", "setup_id"]].drop_duplicates()

    # Filter examples for second group (or all if second_group is None)
    if second_group is None:
        second_examples = second_campaign_data[second_campaign_data["status"] == "finished"][
            ["dataset", "split", "setup_id"]
        ].drop_duplicates()
    else:
        second_examples = second_campaign_data[
            (second_campaign_data["annotator_group"] == second_group) & (second_campaign_data["status"] == "finished")
        ][["dataset", "split", "setup_id"]].drop_duplicates()

    # Find intersection using merge
    common = pd.merge(first_examples, second_examples, how="inner")

    # Convert to list of tuples
    return list(map(tuple, common.values))


def get_ref_hyp_spans(span_index, annotator_groups):
    """Get reference and hypothesis spans for a set of spans."""
    # Unpack annotator groups
    ref_camp_id, ref_group = annotator_groups[0]
    hyp_camp_id, hyp_group = annotator_groups[1]

    # Get reference and hypothesis spans for this example
    ref_spans = span_index[
        (span_index["campaign_id"] == ref_camp_id)
        & (span_index["annotator_group"] == ref_group if ref_group is not None else True)
    ]
    hyp_spans = span_index[
        (span_index["campaign_id"] == hyp_camp_id)
        & (span_index["annotator_group"] == hyp_group if hyp_group is not None else True)
    ]

    return ref_spans, hyp_spans


def get_example_list(
    campaign_index, annotator_groups, include_dataset=None, include_split=None, include_example_id=None
):
    """
    Get list of examples to consider for gamma score computation.

    Args:
        campaign_index: Dictionary mapping campaign_id to campaign object
        annotator_groups: List of tuples (campaign_id, ann_group)
        include_dataset: List of dataset IDs to include (None means include all)
        include_split: List of splits to include (None means include all)
        include_example_id: List of example IDs to include (None means include all)

    Returns:
        DataFrame with columns dataset, split, setup_id, example_idx
    """
    all_examples = []

    # Collect examples from each campaign and annotator group
    for campaign_id, ann_group in annotator_groups:
        campaign = campaign_index[campaign_id]
        campaign_examples = campaign.db.copy()

        # Filter by annotator group if specified
        if ann_group is not None:
            campaign_examples = campaign_examples[campaign_examples["annotator_group"] == ann_group]

        # Filter examples with finished status
        campaign_examples = campaign_examples[campaign_examples["status"] == "finished"]

        # Filter by datasets if specified
        if include_dataset:
            campaign_examples = campaign_examples[campaign_examples["dataset"].isin(include_dataset)]

        # Filter by splits if specified
        if include_split:
            campaign_examples = campaign_examples[campaign_examples["split"].isin(include_split)]

        # Filter by example_ids if specified
        if include_example_id:
            campaign_examples = campaign_examples[campaign_examples["example_idx"].isin(include_example_id)]

        # Check for multiple groups annotating the same examples
        if (
            ann_group is None
            and campaign_examples.duplicated(subset=["dataset", "split", "setup_id", "example_idx"], keep=False).any()
        ):
            logger.warning(
                f"Warning: Campaign {campaign_id} has multiple groups annotating the same example(s) and no annotator groups are specified. This may mix outputs from different annotators, potentially affecting metrics."
            )

        # Keep only relevant columns
        campaign_examples = campaign_examples[["annotator_group", "dataset", "split", "setup_id", "example_idx"]]
        campaign_examples["campaign_id"] = campaign_id

        # Add to the list of all examples
        all_examples.append(campaign_examples)

    # Combine all example sets
    if not all_examples:
        return pd.DataFrame(columns=["dataset", "split", "setup_id", "example_idx"])

    combined_examples = pd.concat(all_examples, ignore_index=True)

    # Filter examples: keep only those that are annotated by ALL given annotator groups.
    # An annotator group is defined as a (campaign_id, annotator_group) tuple.
    # If annotator_group is None, any example from that campaign is acceptable.
    def is_annotated_by_all_groups(group):
        for camp, req_group in annotator_groups:
            if req_group is None:
                if camp not in group["campaign_id"].values:
                    return False
            else:
                if not (((group["campaign_id"] == camp) & (group["annotator_group"] == req_group)).any()):
                    return False
        return True

    # Group by the identifying columns and filter accordingly
    groups = combined_examples.groupby(["dataset", "split", "setup_id", "example_idx"])
    valid_keys = [key for key, group in groups if is_annotated_by_all_groups(group)]

    # Create a DataFrame from the valid example keys
    filtered_examples = pd.DataFrame(valid_keys, columns=["dataset", "split", "setup_id", "example_idx"])

    # Report number of examples skipped
    total_unique = groups.ngroups
    skipped = total_unique - filtered_examples.shape[0]

    if skipped > 0:
        logger.info(f"Skipped {skipped} examples not annotated by all required groups.")

    return filtered_examples
