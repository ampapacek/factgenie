import re

import pytest

import factgenie.utils as utils
import factgenie.workflows as workflows
from factgenie import annotation_tables
from factgenie.app import app
from tests.analysis_helpers import make_campaign, record, sliders

REAL_IDS = ("real.person.one", "Zoë.second", "third.real")
DATASETS = {"d": {"enabled": True}}


class FakeDataset:
    part_config = {"example_label": "story", "preview_part": None}

    def get_example(self, split, example_idx):
        return {"i": example_idx}

    def get_parts(self, example):
        return {"id": f"id-{example['i']}", "texts": {"intro": f"Preview of story {example['i']}"}}

    def render(self, example):
        return "<p>input</p>"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    app.config.update(
        {
            "TESTING": True,
            "host_prefix": "",
            "login": {"active": True, "username": "u", "password": "p", "public_pages": ["analyze"]},
        }
    )
    human = make_campaign(
        tmp_path / "human",
        [
            record(0, REAL_IDS[0], [0], sliders=sliders(Quality=3)),
            record(1, REAL_IDS[0], [], skipped=True),
            record(0, REAL_IDS[1], [0, 0], sliders=sliders(Quality=7)),
        ],
        assigned=[(1, REAL_IDS[2], "assigned")],
    )
    human.metadata["config"]["sliders"] = [{"label": "Quality"}]
    llm = make_campaign(tmp_path / "llm", [record(0, "model-x", [0])], mode="llm_eval")
    llm.metadata["config"]["model"] = "model-x"
    campaigns = {"human": human, "llm": llm}
    monkeypatch.setattr(utils, "load_dataset_config", lambda: DATASETS)
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: campaigns.get(campaign_id))
    monkeypatch.setattr(workflows, "get_dataset", lambda app, dataset_id: FakeDataset())
    monkeypatch.setattr(
        workflows,
        "get_sorted_campaign_list",
        lambda app, modes: {
            c.campaign_id: {"metadata": c.metadata, "stats": c.get_stats(), "data": workflows.get_campaign_data(c)}
            for c in campaigns.values()
        },
    )
    with app.test_client() as client:
        yield client
    for campaign in campaigns.values():
        annotation_tables.drop(campaign.dir)


def login(client):
    client.set_cookie("auth", "u:p")


def page_of(html):
    """The `window.page` object of a rendered Analyze page."""
    import json

    return json.loads(re.search(r"window\.page = (\{.*\});", html).group(1))


def test_public_page_has_no_real_annotator_id_anywhere(setup):
    response = setup.get("/analyze/detail/human")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for real_id in REAL_IDS:
        assert real_id not in html
    page = page_of(html)
    assert page["can_show_names"] is False
    assert all("alias" not in a for a in page["annotators"])
    assert [a["label"] for a in page["annotators"]] == ["Annotator 1", "Annotator 2", "Annotator 3"]
    assert "toggle-names-btn" not in html


def test_public_analyze_list_has_no_real_id_and_no_download(setup):
    html = setup.get("/analyze").get_data(as_text=True)
    assert "export_campaign_outputs" not in html
    for real_id in REAL_IDS:
        assert real_id not in html


def test_logged_in_viewer_gets_labels_aliases_and_the_toggle(setup):
    login(setup)
    html = setup.get("/analyze/detail/human").get_data(as_text=True)
    page = page_of(html)
    assert page["can_show_names"] is True
    by_label = {a["label"]: a for a in page["annotators"]}
    first = by_label[REAL_IDS[0]]
    assert first["alias"].startswith("Annotator ") and first["id"] == f"human/{first['key']}"
    assert set(by_label) == set(REAL_IDS)
    assert "toggle-names-btn" in html


def test_downloads_are_for_logged_in_viewers(setup):
    detail = lambda: setup.get("/analyze/detail/human").get_data(as_text=True)
    assert "export_campaign_outputs/human" not in detail()
    login(setup)
    assert "export_campaign_outputs/human" in detail()
    assert "export_campaign_outputs/human" in setup.get("/analyze").get_data(as_text=True)


def test_campaign_export_needs_a_login(setup):
    response = setup.get("/export_campaign_outputs/human")
    assert response.status_code == 302 and response.location.endswith("/login")


def test_manage_has_a_download_button(setup, monkeypatch):
    login(setup)
    monkeypatch.setattr(workflows, "get_local_dataset_overview", lambda app: {})
    monkeypatch.setattr(workflows, "get_model_outputs_overview", lambda app, datasets: [])
    monkeypatch.setattr(utils, "load_resources_config", lambda: {})
    html = setup.get("/manage").get_data(as_text=True)
    assert "export_campaign_outputs/human" in html


def test_tabs_follow_the_data_and_tab_opens_one(setup):
    login(setup)
    html = setup.get("/analyze/detail/human?tab=coverage").get_data(as_text=True)
    page = page_of(html)
    assert page["tabs"] == ["spans", "sliders", "annotators", "coverage"] and page["tab"] == "coverage"
    assert re.search(r'class="nav-link active" id="tab-coverage"', html)
    assert page_of(setup.get("/analyze/detail/human?tab=nonsense").get_data(as_text=True))["tab"] == "spans"
    assert page["can_filter"] is True


def test_llm_campaign_has_no_annotator_tabs_and_no_controls(setup):
    html = setup.get("/analyze/detail/llm?tab=coverage").get_data(as_text=True)
    page = page_of(html)
    assert page["tabs"] == ["spans"] and page["tab"] == "spans" and page["can_filter"] is False
    assert "analyze-filter" not in html
    assert page["annotators"] == [{"id": "llm", "key": "", "kind": "llm", "label": "model-x"}]
    assert page["can_show_names"] is False


def test_annotator_filter_is_read_from_the_url(setup):
    login(setup)
    html = setup.get("/analyze/detail/human?annotator=a2&annotator=bogus&averaging=annotator").get_data(as_text=True)
    page = page_of(html)
    assert page["selected"] == ["a2"] and page["filtered"] is True
    assert "averaging" not in page and "Average over" not in html
    statistics = re.search(r"window\.statistics = (\{.*\});", html).group(1)
    import json

    full = json.loads(statistics)["ann_counts"]["full"]
    assert [r["ann_count"] for r in full if r["annotation_type"] == 0] == [1]  # a2 is real.person.one: one span
    # an old link with a real ID shows everybody
    page = page_of(setup.get(f"/analyze/detail/human?annotator={REAL_IDS[0]}").get_data(as_text=True))
    assert page["selected"] == ["a1", "a2", "a3"] and page["filtered"] is False


def test_all_annotators_are_ticked_by_default_and_none_ticked_shows_a_message(setup):
    login(setup)
    html = setup.get("/analyze/detail/human").get_data(as_text=True)
    page = page_of(html)
    assert page["selected"] == ["a1", "a2", "a3"] and not page["filtered"] and not page["none_selected"]
    assert len(re.findall(r'name="annotator" value="a\d"\s+id="spans-annotator-a\d" checked', html)) == 3
    assert "No annotator selected" not in html
    # the form sends filter=1; with nothing ticked the tabs stay and say so
    html = setup.get("/analyze/detail/human?filter=1&tab=sliders").get_data(as_text=True)
    page = page_of(html)
    assert page["none_selected"] is True and page["selected"] == []
    assert "sliders" in page["tabs"] and html.count("No annotator selected.") == 2
    assert "full-table" not in html and 'id="slider-overall"' not in html


def test_slider_rows_carry_previews_and_coverage_has_no_annotator_id(setup):
    html = setup.get("/analyze/detail/human").get_data(as_text=True)
    import json

    statistics = json.loads(re.search(r"window\.statistics = (\{.*\});", html).group(1))
    row = statistics["sliders"]["by_example"][0]
    assert row["preview"] == {"id": "id-0", "text": "Preview of story 0"}
    assert statistics["coverage"]["annotators"] == ["a1", "a2", "a3"]
    assert "annotator_id" not in json.dumps(statistics)
    assert page_of(html)["example_label"] == "story"


def test_hidden_campaign_is_a_404(setup):
    assert setup.get("/analyze/detail/unknown").status_code == 404
