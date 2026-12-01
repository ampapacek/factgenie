import json

import pandas as pd
import pytest

from factgenie import access
from factgenie.access import Viewer

IN = Viewer(logged_in=True)
OUT = Viewer(logged_in=False)
ACTIVE = {"active": True}


def cfg(pages=None):
    return {"active": True, "public_pages": pages}


# -- public_pages


@pytest.mark.parametrize(
    "value, expected",
    [
        (["browse", "analyze"], {"browse", "analyze"}),
        ("browse,analyze", {"browse", "analyze"}),
        (" browse , ", {"browse"}),
        ("", set()),
        ([], set()),
        (None, set()),
    ],
)
def test_public_pages_parsing(value, expected):
    assert access.public_pages({"public_pages": value}) == expected


def test_public_pages_missing_key_means_closed():
    assert access.public_pages({"lock_view_pages": False}) == frozenset()
    assert access.public_pages(None) == frozenset()


@pytest.mark.parametrize("value", ["false", ["browse", "export"], 5])
def test_public_pages_rejects_bad_values(value):
    with pytest.raises(ValueError):
        access.public_pages({"public_pages": value})


# -- can_open


@pytest.mark.parametrize("pages", [[], ["browse"], ["browse", "analyze"]])
@pytest.mark.parametrize("page", ["index", "browse", "analyze", None])
def test_can_open_table(pages, page):
    assert access.can_open(IN, page, cfg(pages))
    if page == "index":
        expected = bool(pages)
    else:
        expected = page in pages
    assert access.can_open(OUT, page, cfg(pages)) == expected


def test_can_open_everything_when_login_is_off():
    assert access.can_open(OUT, "browse", {"active": False})
    assert access.can_open(OUT, None, {"active": False})


def test_page_of():
    assert access.page_of("/") == "index"
    assert access.page_of("/browse") == "browse"
    assert access.page_of("/analyze/detail/x") == "analyze"
    assert access.page_of("/browser") is None
    assert access.page_of("/export_dataset") is None


# -- datasets and campaigns

HIDDEN = {"hidden_from_regular_users": True}
SHOWN = {"hidden_from_regular_users": False}


def test_can_see_dataset():
    assert not access.can_see_dataset(OUT, {})  # unknown dataset
    assert not access.can_see_dataset(OUT, {**SHOWN, "enabled": False})
    assert access.can_see_dataset(IN, {**SHOWN, "enabled": False})
    assert access.can_see_dataset(OUT, SHOWN)
    assert not access.can_see_dataset(OUT, HIDDEN)
    assert access.can_see_dataset(IN, HIDDEN)


def test_can_see_campaign():
    assert access.can_see_campaign(OUT, {}, [SHOWN])
    assert not access.can_see_campaign(OUT, HIDDEN, [SHOWN])
    assert not access.can_see_campaign(OUT, {}, [SHOWN, HIDDEN])
    assert access.can_see_campaign(OUT, {}, None)
    assert access.can_see_campaign(IN, HIDDEN, [HIDDEN])


def test_visible_filters():
    datasets = {"a": SHOWN, "b": HIDDEN, "d": {**SHOWN, "enabled": False}}
    campaigns = {
        "c1": {"datasets": ["a"]},
        "c2": {"datasets": ["a", "b"]},
        "c3": {**HIDDEN, "datasets": ["a"]},
        "c4": {},
        "c5": {"datasets": ["d"]},  # disabled dataset: hidden from logged-out viewers, as on personal/main
        "c6": {"datasets": ["gone"]},  # unknown dataset: likewise
    }
    assert set(access.visible_datasets(OUT, datasets)) == {"a"}
    assert set(access.visible_datasets(IN, datasets)) == {"a", "b", "d"}
    assert set(access.visible_campaigns(OUT, campaigns, datasets)) == {"c1", "c4"}
    assert set(access.visible_campaigns(IN, campaigns, datasets)) == {"c1", "c2", "c3", "c4", "c5", "c6"}
    assert access.visible_scope(OUT, campaigns, datasets) == ({"c1", "c4"}, {"a"})


# -- real IDs


@pytest.mark.parametrize(
    "viewer, config, expected",
    [
        (IN, {}, True),
        (IN, {"pseudonymize_annotators": True}, True),
        (OUT, {}, False),
        (OUT, {"pseudonymize_annotators": True}, False),
        (OUT, {"pseudonymize_annotators": False}, True),
        (IN, {"pseudonymize_annotators": False}, True),
    ],
)
def test_can_see_real_ids(viewer, config, expected):
    assert access.can_see_real_ids(viewer, {"config": config}) is expected
    assert access.can_see_real_ids(viewer, {}) is viewer.logged_in


def test_llm_campaign_shows_its_models_unless_it_pseudonymizes():
    assert access.can_see_real_ids(OUT, {"mode": "llm_eval", "config": {}}) is True
    assert access.can_see_real_ids(OUT, {"mode": "llm_eval", "config": {"pseudonymize_annotators": True}}) is False
    assert access.can_see_real_ids(OUT, {"mode": "crowdsourcing", "config": {}}) is False
    assert access.can_see_real_ids(OUT, {"mode": "external", "config": {}}) is False


def test_label_for():
    entry = {"id": "real.name", "key": "a1", "alias": "Annotator 1"}
    assert access.label_for(OUT, {"config": {}}, entry) == {"key": "a1", "label": "Annotator 1"}
    assert access.label_for(IN, {"config": {}}, entry) == {"key": "a1", "label": "real.name"}
    assert access.label_for(OUT, {"config": {"pseudonymize_annotators": False}}, entry)["label"] == "real.name"


def test_judge_for_follows_the_real_id_rule_of_humans():
    campaign = {"config": {"models": ["vendor/a", "vendor/b"]}}
    assert access.judge_for(OUT, campaign, 1, "c") == {"key": "g1", "label": "Judge 2"}
    assert access.judge_for(IN, campaign, 1, "c") == {"key": "g1", "label": "vendor/b", "alias": "Judge 2"}
    open_ids = {"config": {"models": ["vendor/a"], "pseudonymize_annotators": False}}
    assert access.judge_for(OUT, open_ids, 0, "c") == {"key": "g0", "label": "vendor/a"}
    assert access.judge_for(IN, open_ids, 0, "c") == {"key": "g0", "label": "vendor/a", "alias": "Judge 1"}


def test_judge_for_a_column_without_a_judge_is_named_by_the_fallback():
    assert access.judge_for(OUT, {"config": {}}, None, "c") == {"key": "", "label": "c"}


def test_annotator_for_adds_the_alias_only_for_a_logged_in_viewer():
    entry = {"id": "real.name", "key": "a1", "alias": "Annotator 1"}
    assert access.annotator_for(OUT, {"config": {}}, entry) == {"key": "a1", "label": "Annotator 1"}
    assert access.annotator_for(IN, {"config": {}}, entry) == {
        "key": "a1",
        "label": "real.name",
        "alias": "Annotator 1",
    }
    public = access.annotator_for(OUT, {"config": {"pseudonymize_annotators": False}}, entry)
    assert public == {"key": "a1", "label": "real.name"}


# -- /example


def db():
    return pd.DataFrame(
        [
            {"dataset": "d", "split": "s", "example_idx": 0, "status": "assigned", "annotator_id": "Bob"},
            {"dataset": "d", "split": "s", "example_idx": 1, "status": "finished", "annotator_id": "Bob"},
            {"dataset": "d", "split": "s", "example_idx": 2, "status": "free", "annotator_id": ""},
        ]
    )


def test_find_assignment():
    assert access.find_assignment(db(), "d", "s", "0", "bob") is not None
    assert access.find_assignment(db(), "d", "s", 1, "Bob") is not None
    assert access.find_assignment(db(), "d", "s", 2, "Bob") is None  # free
    assert access.find_assignment(db(), "d", "s", 0, "Alice") is None  # another annotator
    assert access.find_assignment(db(), "d", "s", 5, "Bob") is None  # another example
    assert access.find_assignment(db(), "d", "s", 2, "") is None
    assert access.find_assignment(None, "d", "s", 0, "Bob") is None


def test_can_load_example():
    assert access.can_load_example(IN, HIDDEN)
    assert access.can_load_example(OUT, SHOWN)
    assert not access.can_load_example(OUT, HIDDEN)
    assert access.can_load_example(OUT, HIDDEN, assignment={"status": "assigned"})


def test_can_load_example_has_no_mode_argument():
    # the old bypass was `mode=annotate` in the query string: nothing like it can be passed
    with pytest.raises(TypeError):
        access.can_load_example(OUT, HIDDEN, mode="annotate")


def example(real_ids=("Bob", "Eve")):
    annotations = [
        {
            "campaign_id": "c1",
            "annotator_id": real_ids[0],
            "annotator_group": 0,
            "jsonl_file": f"/x/{real_ids[0]}.jsonl",
        },
        {"campaign_id": "c2", "annotator_id": real_ids[1], "annotator_group": 0, "jsonl_file": "/x/y.jsonl"},
        {"campaign_id": "llm", "annotator_id": None, "annotator_group": 0},
    ]
    return {"html": "<p>x</p>", "generated_outputs": [{"setup_id": "m", "annotations": annotations}]}


METADATA = {
    "c1": {"mode": "crowdsourcing", "config": {}},
    "c2": {"mode": "crowdsourcing", "config": {"pseudonymize_annotators": False}},
    "llm": {"mode": "llm_eval", "config": {"models": ["model-x"], "pseudonymize_annotators": True}},
}
ENTRIES = {
    ("c1", "Bob"): {"id": "Bob", "key": "a1", "alias": "Annotator 1"},
    ("c2", "Eve"): {"id": "Eve", "key": "a1", "alias": "Annotator 1"},
}


def entry_for(campaign_id, annotator_id):
    return ENTRIES.get((campaign_id, annotator_id))


def payload(v, pages):
    return access.example_payload(v, example(), METADATA, cfg(pages), entry_for)


def test_payload_closed_browse_has_no_annotations():
    data = payload(OUT, [])
    assert data["generated_outputs"][0]["annotations"] == []
    assert not data["can_show_names"]
    assert "Bob" not in json.dumps(data)


def test_payload_open_browse_logged_out_uses_aliases_and_allowed_real_ids():
    data = payload(OUT, ["browse"])
    annotations = data["generated_outputs"][0]["annotations"]
    assert annotations[0]["annotator"] == {"key": "a1", "label": "Annotator 1"}
    assert annotations[1]["annotator"]["label"] == "Eve"  # pseudonymize_annotators: false
    assert annotations[2]["annotator"] == {"key": "g0", "label": "Judge 1"}  # a model is pseudonymized too
    assert "model-x" not in json.dumps(data)
    assert "Bob" not in json.dumps(data)
    assert "annotator_id" not in json.dumps(data)
    assert not data["can_show_names"]  # a logged-out viewer gets no toggle


def test_payload_marks_the_kind_of_every_annotation():
    annotations = payload(OUT, ["browse"])["generated_outputs"][0]["annotations"]
    assert [a["kind"] for a in annotations] == ["human", "human", "llm"]


def test_payload_unregistered_human_and_unnamed_model_get_labels_of_their_own():
    data = example()
    data["generated_outputs"][0]["annotations"][0]["annotator_group"] = 3
    data["generated_outputs"][0]["annotations"][0]["annotator_id"] = "Zed"
    metadata = {**METADATA, "llm": {"mode": "llm_eval", "config": {}}}
    out = access.example_payload(IN, data, metadata, cfg([]), entry_for)
    first, _, llm = out["generated_outputs"][0]["annotations"]
    assert first["annotator"] == {"key": "g3", "label": "Annotator (group 3)"}
    assert llm["annotator"] == {"key": "g0", "label": "llm", "alias": "Judge 1"}
    assert "Zed" not in json.dumps(out)


def test_payload_logged_in_gets_the_model_name_and_alias_of_a_judge():
    llm = payload(IN, [])["generated_outputs"][0]["annotations"][2]
    assert llm["annotator"] == {"key": "g0", "label": "model-x", "alias": "Judge 1"}
    assert payload(IN, [])["can_show_names"]


def test_payload_judge_shows_its_model_when_the_campaign_shows_real_ids():
    metadata = {
        **METADATA,
        "llm": {"mode": "llm_eval", "config": {"models": ["model-x"], "pseudonymize_annotators": False}},
    }
    data = access.example_payload(OUT, example(), metadata, cfg(["browse"]), entry_for)
    assert data["generated_outputs"][0]["annotations"][2]["annotator"] == {"key": "g0", "label": "model-x"}


def test_payload_logged_out_all_pseudonymized_has_no_names_toggle():
    data = access.example_payload(OUT, example(), {**METADATA, "c2": {"config": {}}}, cfg(["browse"]), entry_for)
    assert not data["can_show_names"]
    assert "Eve" not in json.dumps(data) and "Bob" not in json.dumps(data)


def test_payload_logged_in_has_name_and_alias():
    data = payload(IN, [])
    first = data["generated_outputs"][0]["annotations"][0]
    assert first["annotator"] == {"key": "a1", "label": "Bob", "alias": "Annotator 1"}
    assert data["can_show_names"]


def test_payload_does_not_change_the_input():
    original = example()
    access.example_payload(OUT, original, METADATA, cfg(["browse"]), entry_for)
    assert original == example()
