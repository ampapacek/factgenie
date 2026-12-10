"""The Joint Analysis View: `factgenie.joint_analysis` on temporary campaigns."""

import pytest

from factgenie import agreement, annotation_tables, joint_analysis
from factgenie.annotators import Registry
from tests.analysis_helpers import make_campaign, record, sliders

HUMAN_CATEGORIES = [{"name": "Wrong", "color": "red"}, {"name": "Other", "color": "blue"}, {"name": "Extra"}]
JUDGE_CATEGORIES = [{"name": "Other", "color": "green"}, {"name": "Wrong", "color": "black"}]


@pytest.fixture
def campaigns(tmp_path):
    """A human campaign (2 annotators) and a judge campaign (1 judge) with categories in a different order, a category
    only in the human one, a slider with a different range and a skipped record. Shared outputs: 0 and 1."""
    human = make_campaign(
        tmp_path / "human",
        [
            record(0, "h.one", [0], sliders=sliders(Quality=4, Fluency=3)),
            record(0, "h.two", [0], sliders=sliders(Quality=6)),
            record(1, "h.one", [2], sliders=sliders(Quality=2)),
            record(1, "h.two", [0], skipped=True),
            record(2, "h.one", [1]),
        ],
        categories=HUMAN_CATEGORIES,
    )
    human.metadata["config"]["sliders"] = [
        {"label": "Quality", "min": 0, "max": 10},
        {"label": "Fluency", "min": 1, "max": 5},
    ]
    judge = make_campaign(
        tmp_path / "judge",
        [
            record(0, "model-x", [0], sliders=sliders(Quality=5, Fluency=3)),
            record(1, "model-x", [], sliders=sliders(Quality=2)),
            record(3, "model-x", [1]),
        ],
        mode="llm_eval",
        categories=JUDGE_CATEGORIES,
    )
    judge.metadata["config"]["sliders"] = [
        {"label": "Quality", "min": 0, "max": 10},
        {"label": "Fluency", "min": 1, "max": 7},
    ]
    made = {"human": human, "judge": judge}
    yield made
    for campaign in made.values():
        annotation_tables.drop(campaign.dir)


def tables_of(campaign):
    registry = Registry(campaign.dir) if campaign.metadata["mode"] == "crowdsourcing" else None
    return annotation_tables.tables(campaign.dir, campaign.metadata, registry)


def joint_of(campaigns, ids=("human", "judge"), selected=None):
    return joint_analysis.joint_tables(
        {c: tables_of(campaigns[c]) for c in ids}, {c: campaigns[c].metadata["config"] for c in ids}, selected
    )


def human_keys(campaigns):
    return sorted({k for k in tables_of(campaigns["human"]).submissions["annotator_key"] if k})


def test_shared_units_are_the_intersection_of_non_skipped_outputs(campaigns):
    joint = joint_of(campaigns)
    assert [u[3] for u in joint.shared_units] == [0, 1]
    assert joint.outputs == {"human": 3, "judge": 3}
    for tables in joint.tables.values():
        assert set(tables.submissions["example_idx"]) <= {0, 1}
        assert set(tables.spans["example_idx"]) <= {0, 1}


def test_fields_are_matched_by_name_and_the_rest_is_listed(campaigns):
    joint = joint_of(campaigns)
    assert [c["name"] for c in joint.categories] == ["Wrong", "Other"]
    assert joint.categories[0]["color"] == "red"  # the first campaign's colour
    assert joint.sliders == ["Quality"]
    assert joint.not_compared == [
        {"kind": "category", "name": "Extra", "why": "only in A"},
        {"kind": "slider", "name": "Fluency", "why": "different range"},
    ]


def test_spans_are_remapped_to_the_shared_categories(campaigns):
    joint = joint_of(campaigns)
    judge_spans = joint.tables["judge"].spans
    # the judge's "Other" (its index 0) is index 1 of the shared list
    assert judge_spans[judge_spans["example_idx"] == 0]["category_idx"].tolist() == [1]
    judge_record = joint.tables["judge"].submissions.iloc[0]
    assert [a["type"] for a in judge_record["annotations"]] == [1]
    # the human's "Extra" span on output 1 is dropped (the other span there is of the skipped record)
    human_spans = joint.tables["human"].spans
    assert human_spans[human_spans["example_idx"] == 1]["category_idx"].tolist() == [0]
    assert joint.tables["human"].submissions.iloc[2]["annotations"] == []
    keys = set(joint.joined.submissions["annotator_key"])
    assert keys == {f"human/{k}" for k in human_keys(campaigns)} | {"judge/g0"}


def test_span_rows_have_a_column_group_per_campaign(campaigns):
    statistics = joint_analysis.joint_statistics(joint_of(campaigns))
    assert statistics["shared_outputs"] == 2
    by_category = statistics["spans"]["span"]
    wrong = by_category[0]
    assert wrong["category"] == 0 and wrong["outputs"] == 2
    # human: 3 non-skipped records on outputs 0 and 1, two marked Wrong; judge: 2 records, none Wrong
    assert wrong["campaigns"]["human"] == {
        "annotation_count": 3,
        "ann_count": 2,
        "avg_count": 0.667,
        "prevalence": 0.667,
    }
    assert wrong["campaigns"]["judge"]["ann_count"] == 0
    assert by_category[1]["campaigns"]["judge"] == {
        "annotation_count": 2,
        "ann_count": 1,
        "avg_count": 0.5,
        "prevalence": 0.5,
    }
    assert [r["setup_id"] for r in statistics["spans"]["setup"]] == ["s1", "s1"]


def test_sliders_have_a_column_per_campaign(campaigns):
    sliders = joint_analysis.joint_statistics(joint_of(campaigns))["sliders"]
    assert sliders["labels"] == ["Quality"]
    assert sliders["overall"] == [
        {"label": "Quality", "campaigns": {"human": {"avg": 4.0, "count": 3}, "judge": {"avg": 3.5, "count": 2}}}
    ]
    first = sliders["by_example"][0]
    assert first["example_idx"] == 0 and first["sliders"]["Quality"]["judge"] == {"avg": 5.0, "count": 1}
    assert "Fluency" not in first["sliders"]


def test_agreement_splits_across_and_within_campaigns(campaigns):
    result = joint_analysis.joint_statistics(joint_of(campaigns))["agreement"]
    assert result["reason"] is None and result["raters"] == 3 and result["pairs"] == 3
    across, human, judge = result["groups"]["spans"]
    assert across["group"] is None and across["f1"] == {"value": 0.0, "pairs": 2}
    assert across["f1_any"] == {"value": 1.0, "pairs": 2}
    assert human == {"group": "human", "f1": {"value": 1.0, "pairs": 1}, "f1_any": {"value": 1.0, "pairs": 1}}
    # one judge: no pair within its campaign
    assert judge == {"group": "judge", "f1": {"value": None, "pairs": 0}, "f1_any": {"value": None, "pairs": 0}}
    quality = result["groups"]["sliders"][0]
    assert quality["label"] == "Quality"
    across, human, judge = quality["groups"]
    assert across["mad"] == {"value": 0.75, "pairs": 2}
    assert human["mad"] == {"value": 2.0, "pairs": 1}
    assert judge["mad"]["pairs"] == 0


def test_by_pair_matrix_groups_raters_by_campaign_in_page_order(campaigns):
    result = joint_analysis.joint_statistics(joint_of(campaigns, ids=("judge", "human")))["agreement"]
    matrix = result["matrix"]
    assert matrix["raters"][0] == "judge/g0"
    assert [g["campaign_id"] for g in matrix["groups"]] == ["judge", "human"]
    assert [len(g["raters"]) for g in matrix["groups"]] == [1, 2]


def test_annotator_selection_is_applied_before_the_shared_outputs(campaigns):
    first, second = human_keys(campaigns)
    # h.two skipped output 1, so with h.two alone only output 0 is shared
    joint = joint_of(campaigns, selected={"human": [second]})
    assert [u[3] for u in joint.shared_units] == [0]
    result = joint_analysis.joint_statistics(joint)["agreement"]
    assert result["raters"] == 2 and result["groups"]["spans"][1]["f1"]["pairs"] == 0


def test_no_shared_output(tmp_path, campaigns):
    other = make_campaign(tmp_path / "other", [record(7, "model-y", [0])], mode="llm_eval")
    campaigns["other"] = other
    joint = joint_of(campaigns, ids=("human", "other"))
    assert joint.shared_units == [] and joint.outputs == {"human": 3, "other": 1}
    assert joint_analysis.joint_statistics(joint) == {"shared_outputs": 0}


def test_one_campaign_agreement_output_is_unchanged_by_pair_groups(campaigns):
    tables = tables_of(campaigns["human"])
    result = agreement.agreement(tables, HUMAN_CATEGORIES)
    assert "groups" not in result


def test_pair_groups():
    rows = [{"a": "x/1", "b": "x/2", "v": 1.0}, {"a": "x/1", "b": "y/1", "v": 0.5}, {"a": "x/2", "b": "y/1", "v": None}]
    group_of = {"x/1": "x", "x/2": "x", "y/1": "y"}
    assert agreement.pair_groups(rows, group_of, ["x", "y"], ["v"]) == [
        {"group": None, "v": {"value": 0.5, "pairs": 1}},
        {"group": "x", "v": {"value": 1.0, "pairs": 1}},
        {"group": "y", "v": {"value": None, "pairs": 0}},
    ]


def test_campaign_letters():
    assert [joint_analysis.campaign_letter(i) for i in (0, 1, 25, 26)] == ["A", "B", "Z", "AA"]


def test_statistics_are_cached_while_the_tables_stay_the_same(campaigns, monkeypatch):
    calls = []
    real = joint_analysis.joint_statistics
    monkeypatch.setattr(joint_analysis, "joint_statistics", lambda joint: calls.append(1) or real(joint))
    joint_analysis._statistics_cache.clear()
    source = {c: tables_of(campaigns[c]) for c in ("human", "judge")}
    selected = {"human": human_keys(campaigns), "judge": ["g0"]}
    first = joint_analysis.cached_joint_statistics(joint_of(campaigns), source, selected)
    assert joint_analysis.cached_joint_statistics(joint_of(campaigns), source, selected) is first
    assert len(calls) == 1

    # another selection, or tables rebuilt after a file changed: computed again
    joint_analysis.cached_joint_statistics(joint_of(campaigns), source, {**selected, "judge": []})
    rebuilt = {**source, "judge": annotation_tables.Tables(**vars(source["judge"]))}
    joint_analysis.cached_joint_statistics(joint_of(campaigns), rebuilt, selected)
    assert len(calls) == 3
    joint_analysis._statistics_cache.clear()
