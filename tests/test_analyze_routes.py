import json
import re
import time

import pytest

import factgenie.agreement as agreement
import factgenie.app as app_module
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
    llm.metadata["config"].update(models=["model-x"], pseudonymize_annotators=True)
    judges = make_campaign(
        tmp_path / "judges", [record(0, "model-a", [0]), record(0, "model-b", [0, 1])], mode="llm_eval"
    )
    judges.metadata["config"].update(models=["model-a", "model-b"], pseudonymize_annotators=True)
    campaigns = {"human": human, "llm": llm, "judges": judges}
    monkeypatch.setattr(utils, "load_dataset_config", lambda: DATASETS)
    monkeypatch.setattr(app_module, "ANALYZE_COMPARISONS_PATH", str(tmp_path / "analyze_comparisons.yml"))
    monkeypatch.setattr(app_module, "GAMMA_CACHE_DIR", tmp_path / "gamma-cache")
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


def gamma_of(client, url, timeout=60):
    """The answer of a gamma route once its background job is done."""
    deadline = time.time() + timeout
    while True:
        result = client.get(url).get_json()
        if not (result and result.get("pending")):
            return result
        assert time.time() < deadline, "gamma job did not finish"
        time.sleep(0.05)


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
    assert page["tabs"] == ["spans", "sliders", "annotators", "coverage", "agreement"] and page["tab"] == "coverage"
    assert re.search(r'class="nav-link active" id="tab-coverage"', html)
    assert page_of(setup.get("/analyze/detail/human?tab=nonsense").get_data(as_text=True))["tab"] == "spans"
    assert page["can_filter"] is True


def test_llm_campaign_has_no_annotator_tabs_and_no_controls(setup):
    html = setup.get("/analyze/detail/llm?tab=coverage").get_data(as_text=True)
    page = page_of(html)
    assert page["tabs"] == ["spans", "agreement"] and page["tab"] == "spans" and page["can_filter"] is False
    assert "analyze-filter" not in html
    assert page["annotators"] == [{"id": "llm/g0", "key": "g0", "kind": "llm", "label": "Judge 1"}]
    assert page["can_show_names"] is False


def test_llm_judges_are_annotators_that_can_be_filtered(setup):
    page = page_of(setup.get("/analyze/detail/judges").get_data(as_text=True))
    assert page["annotators"] == [
        {"id": "judges/g0", "key": "g0", "kind": "llm", "label": "Judge 1"},
        {"id": "judges/g1", "key": "g1", "kind": "llm", "label": "Judge 2"},
    ]
    assert page["can_filter"] is True and page["can_show_names"] is False
    assert page["tabs"] == ["spans", "annotators", "agreement"]

    html = setup.get("/analyze/detail/judges?annotator=g1").get_data(as_text=True)
    assert page_of(html)["selected"] == ["g1"]
    statistics = json.loads(re.search(r"window\.statistics = (\{.*\});", html).group(1))
    assert sum(r["ann_count"] for r in statistics["ann_counts"]["full"]) == 2  # model-b's two spans
    assert [r["key"] for r in statistics["by_annotator"]] == ["g0", "g1"]


def test_llm_judges_show_their_model_to_a_logged_in_viewer_and_when_real_ids_are_open(setup):
    login(setup)
    page = page_of(setup.get("/analyze/detail/judges").get_data(as_text=True))
    assert [(a["label"], a["alias"]) for a in page["annotators"]] == [("model-a", "Judge 1"), ("model-b", "Judge 2")]
    setup.delete_cookie("auth")
    for campaign in (workflows.load_campaign(None, "judges"),):
        campaign.metadata["config"]["pseudonymize_annotators"] = False
    page = page_of(setup.get("/analyze/detail/judges").get_data(as_text=True))
    assert [a["label"] for a in page["annotators"]] == ["model-a", "model-b"]
    assert all("alias" not in a for a in page["annotators"])


def test_analyze_page_embeds_only_the_config_keys_its_scripts_read(setup):
    workflows.load_campaign(None, "judges").metadata["config"]["system_msg"] = "secret system message"
    for logged_in in (False, True):
        if logged_in:
            login(setup)
        html = setup.get("/analyze/detail/judges").get_data(as_text=True)
        embedded = json.loads(re.search(r"window\.metadata = (\{.*\});", html).group(1))
        assert embedded["id"] == "judges"
        assert set(embedded["config"]) <= {"annotation_span_categories", "text_lists"}
        assert "secret system message" not in html


def test_logged_out_analyze_page_never_names_the_model(setup):
    html = setup.get("/analyze/detail/judges").get_data(as_text=True)
    assert "model-a" not in html and "model-b" not in html and "Judge 1" in html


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
    assert "sliders" in page["tabs"] and html.count("No annotator selected.") == 3  # Spans, Sliders, Agreement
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


RAG_CATEGORIES = [{"name": "Missing", "color": "red", "reason_presets": [{"label": "Not in Seafile", "code": "S"}]}]
RAG_TAB = {"title": "RAG <errors>", "type": "buckets", "buckets": [{"label": "Collection", "all_of": ["S"]}]}


def rag_campaign(tmp_path, monkeypatch, tabs):
    spans = [{"type": 0, "start": 0, "text": "gap", "reason": "", "reason_presets": ["S"]}]
    campaign = make_campaign(
        tmp_path / "rag",
        [record(0, REAL_IDS[0], annotations=spans), record(1, REAL_IDS[1], annotations=spans)],
        categories=RAG_CATEGORIES,
    )
    campaign.metadata["config"]["analyze_tabs"] = tabs
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: campaign if campaign_id == "rag" else None)
    return campaign


def statistics_of(html):
    import json

    return json.loads(re.search(r"window\.statistics = (\{.*\});", html).group(1))


def test_without_analyze_tabs_only_the_built_in_tabs(setup):
    login(setup)
    html = setup.get("/analyze/detail/human").get_data(as_text=True)
    assert not any(t.startswith("custom-") for t in page_of(html)["tabs"])
    assert "custom_tabs" not in statistics_of(html)


def test_custom_tab_comes_after_the_built_in_ones_and_opens_by_url(setup, tmp_path, monkeypatch):
    rag_campaign(tmp_path, monkeypatch, [RAG_TAB])
    login(setup)
    html = setup.get("/analyze/detail/rag?tab=custom-1").get_data(as_text=True)
    page = page_of(html)
    assert page["tabs"] == ["spans", "annotators", "coverage", "agreement", "custom-1"] and page["tab"] == "custom-1"
    assert re.search(r'class="nav-link active" id="tab-custom-1"', html)
    assert "RAG &lt;errors&gt;" in html and "RAG <errors>" not in html.split("<script>")[0]
    tab = statistics_of(html)["custom_tabs"][0]
    assert tab["buckets"][0]["counts"] == {"s1": {"items": 2, "outputs": 2}}
    # the annotator filter narrows the tab
    html = setup.get("/analyze/detail/rag?tab=custom-1&annotator=a1").get_data(as_text=True)
    assert statistics_of(html)["custom_tabs"][0]["buckets"][0]["counts"]["s1"]["items"] == 1


def test_hand_broken_tab_config_shows_a_warning(setup, tmp_path, monkeypatch):
    broken = {**RAG_TAB, "buckets": [{"label": "Collection", "all_of": ["Gone"]}]}
    rag_campaign(tmp_path, monkeypatch, [broken])
    response = setup.get("/analyze/detail/rag?tab=custom-1")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "unknown code &#39;Gone&#39;" in html and "custom-tab-warnings" in html
    assert "No span or list item carries a code of this tab." in html


def test_custom_tab_has_no_real_annotator_id_for_a_public_viewer(setup, tmp_path, monkeypatch):
    rag_campaign(tmp_path, monkeypatch, [RAG_TAB])
    html = setup.get("/analyze/detail/rag?tab=custom-1").get_data(as_text=True)
    assert "custom-1" in page_of(html)["tabs"]
    for real_id in REAL_IDS:
        assert real_id not in html


def test_agreement_tab_is_always_shown_and_says_why_it_is_empty(setup):
    html = setup.get("/analyze/detail/llm?tab=agreement").get_data(as_text=True)
    assert page_of(html)["tab"] == "agreement"
    assert statistics_of(html)["agreement"] == {"reason": "one_annotator"}
    assert 'data-reason="one_annotator"' in html and "Only one judge has annotated" in html

    html = setup.get("/analyze/detail/judges?annotator=g1&tab=agreement").get_data(as_text=True)
    assert statistics_of(html)["agreement"] == {"reason": "select_two"}
    assert "Select at least two judges" in html


def test_agreement_tab_compares_the_shared_output_without_real_ids(setup):
    html = setup.get("/analyze/detail/human?tab=agreement").get_data(as_text=True)
    result = statistics_of(html)["agreement"]
    assert result["reason"] is None and result["pairs"] == 1 and result["shared_outputs"] == 1
    assert "agreement-summary" in html and "agreement-matrix-measure" not in html and "agreement-sliders" in html
    for real_id in REAL_IDS:
        assert real_id not in html


def test_agreement_tab_with_no_annotator_selected(setup):
    html = setup.get("/analyze/detail/human?tab=agreement&filter=1").get_data(as_text=True)
    assert "agreement" not in statistics_of(html) and "No annotator selected." in html


def test_gamma_route_follows_the_selection_and_names_only_keys(setup):
    pytest.importorskip("pygamma_agreement")
    agreement._gamma_cache.clear()
    first = setup.get("/analyze/agreement/gamma/judges").get_json()
    assert first == {"pending": True, "done": 0, "total": 1}
    result = gamma_of(setup, "/analyze/agreement/gamma/judges")
    assert [(p["a"], p["b"]) for p in result["pairs"]] == [("g0", "g1")]
    assert setup.get("/analyze/agreement/gamma/judges?annotator=g1").get_json() is None
    assert setup.get("/analyze/agreement/gamma/judges?filter=1").get_json() is None
    assert setup.get("/analyze/agreement/gamma/nonexistent").status_code == 404


# ----- several campaigns on one page (`/analyze/compare`) -----


def test_compare_needs_two_distinct_campaigns(setup):
    assert setup.get("/analyze/compare?campaign=human").status_code == 400
    assert setup.get("/analyze/compare?campaign=human&campaign=human").status_code == 400
    assert setup.get("/analyze/compare/agreement/gamma?campaign=human").status_code == 400


def test_compare_with_an_unknown_or_hidden_campaign_is_a_404(setup):
    assert setup.get("/analyze/compare?campaign=human&campaign=unknown").status_code == 404
    assert setup.get("/analyze/compare/agreement/gamma?campaign=human&campaign=unknown").status_code == 404
    llm = workflows.load_campaign(None, "llm")
    llm.metadata["hidden_from_regular_users"] = True
    try:
        assert setup.get("/analyze/compare?campaign=human&campaign=llm").status_code == 404
        login(setup)
        assert setup.get("/analyze/compare?campaign=human&campaign=llm").status_code == 200
    finally:
        llm.metadata.pop("hidden_from_regular_users")


def test_compare_page_for_a_logged_out_viewer_has_no_real_id(setup):
    response = setup.get("/analyze/compare?campaign=human&campaign=judges")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for secret in REAL_IDS + ("model-a", "model-b"):
        assert secret not in html
    page = page_of(html)
    assert [c["letter"] + c["id"] for c in page["campaigns"]] == ["Ahuman", "Bjudges"]
    assert [a["label"] for a in page["annotators"]] == [
        "Annotator 1",
        "Annotator 2",
        "Annotator 3",
        "Judge 1",
        "Judge 2",
    ]
    assert all("alias" not in a for a in page["annotators"])
    assert {a["key"] for a in page["annotators"]} >= {"judges/g0", "judges/g1"}
    assert page["tabs"] == ["spans", "agreement"]  # the slider is only in the human campaign
    assert "toggle-names-btn" not in html


def test_compare_page_has_what_its_script_fills(setup):
    login(setup)
    html = setup.get("/analyze/compare?campaign=human&campaign=judges").get_data(as_text=True)
    # analyze.js calls `Analyze.renderJoint` on `#analyze-compare` inside `#analyze-page` and fills these
    for element in ('id="analyze-page"', 'id="analyze-compare"', 'id="joint-span-tables"', 'id="agreement-groups"'):
        assert element in html
    assert "/static/js/analyze.js" in html and "/static/js/annotator-columns.js" in html
    assert re.search(
        r'id="joint-summary">Compared on <b>1</b> output\s+that all campaigns annotated \(outputs per campaign before this restriction:\s+A 1, B 1\)',
        html,
    )
    assert "Not compared: slider <i>Quality</i> (only in A)" in html
    # the letter legend is repeated above the Agreement tables (across/within and by pair)
    legend = '<div class="small text-muted joint-legend mb-1"><b>A</b> = human · <b>B</b> = judges</div>'
    assert html.count(legend) == 2
    assert html.index(legend, html.index('id="pane-agreement"')) < html.index('id="agreement-groups"')
    assert "joint-legend" not in setup.get("/analyze/detail/human?tab=agreement").get_data(as_text=True)
    statistics = json.loads(re.search(r"window\.statistics = (\{.*\});", html).group(1))
    assert statistics["spans"]["span"][0]["campaigns"].keys() == {"human", "judges"}
    assert statistics["agreement"]["matrix"]["raters"][-2:] == ["judges/g0", "judges/g1"]
    page = page_of(html)
    assert page["gamma_url"] == "/analyze/compare/agreement/gamma"
    assert page["can_show_names"] is True
    assert any(a["label"] == REAL_IDS[0] and a["alias"].startswith("Annotator") for a in page["annotators"])


def test_compare_annotator_filter_takes_prefixed_ids(setup):
    login(setup)
    html = setup.get("/analyze/compare?campaign=human&campaign=judges&filter=1&annotator=judges/g0").get_data(
        as_text=True
    )
    page = page_of(html)
    assert page["none_selected"] is True and page["selected"] == ["judges/g0"]
    assert "Select at least one annotator of each campaign." in html
    keys = [
        a["key"]
        for a in page_of(setup.get("/analyze/compare?campaign=human&campaign=judges").get_data(True))["annotators"]
    ]
    human_key = next(k for k in keys if k.startswith("human/"))
    url = f"/analyze/compare?campaign=human&campaign=judges&filter=1&annotator={human_key}&annotator=judges/g0"
    page = page_of(setup.get(url).get_data(as_text=True))
    assert page["selected"] == [human_key, "judges/g0"] and page["filtered"] is True
    # a key without its campaign prefix selects nothing
    page = page_of(setup.get("/analyze/compare?campaign=human&campaign=judges&filter=1&annotator=g0").get_data(True))
    assert page["none_selected"] is True


def test_compare_without_shared_output_says_so(setup, tmp_path, monkeypatch):
    other = make_campaign(tmp_path / "other", [record(5, "model-z", [0])], mode="llm_eval")
    load = workflows.load_campaign
    monkeypatch.setattr(
        workflows, "load_campaign", lambda app, campaign_id: other if campaign_id == "other" else load(app, campaign_id)
    )
    html = setup.get("/analyze/compare?campaign=human&campaign=other").get_data(as_text=True)
    assert 'id="joint-no-shared"' in html and 'id="analyze-tabs"' not in html
    assert setup.get("/analyze/compare/agreement/gamma?campaign=human&campaign=other").get_json() is None
    annotation_tables.drop(other.dir)


def test_compare_gamma_route_names_only_prefixed_keys(setup):
    url = "/analyze/compare/agreement/gamma?campaign=human&campaign=judges"
    assert setup.get(url).status_code == 200
    result = gamma_of(setup, url)
    text = json.dumps(result)
    for secret in REAL_IDS + ("model-a", "model-b"):
        assert secret not in text
    if result is not None:  # pygamma-agreement may be missing
        assert [g["group"] for g in result["groups"]] == [None, "human", "judges"]
        assert all("/" in p["a"] and "/" in p["b"] for p in result["pairs"])


def test_analyze_list_offers_the_comparison(setup):
    html = setup.get("/analyze").get_data(as_text=True)
    assert 'id="compare-btn"' in html
    assert html.count('class="form-check-input compare-campaign"') == 3


# ----- saved comparisons -----


def save_comparison(client, name, campaigns):
    return client.post("/analyze/comparisons/save", json={"name": name, "campaigns": campaigns}).get_json()


def test_saved_comparison_is_listed_and_opens_the_joint_page(setup):
    login(setup)
    assert save_comparison(setup, "Judge vs humans", ["human", "judges"])["success"]
    html = setup.get("/analyze").get_data(as_text=True)
    assert 'id="saved-comparisons"' in html
    assert "/analyze/compare?campaign=human&amp;campaign=judges" in html
    assert "Judge vs humans" in html
    assert "delete-comparison" in html


def test_saving_needs_login_a_name_and_two_known_campaigns(setup):
    assert setup.post("/analyze/comparisons/save", json={"name": "x", "campaigns": ["human", "llm"]}).status_code in (
        302,
        403,
    )
    login(setup)
    assert not save_comparison(setup, " ", ["human", "llm"])["success"]
    assert not save_comparison(setup, "x", ["human", "human"])["success"]
    assert "unknown" in save_comparison(setup, "x", ["human", "unknown"])["error"]
    assert 'id="saved-comparisons"' not in setup.get("/analyze").get_data(as_text=True)


def test_deleting_a_saved_comparison(setup):
    login(setup)
    save_comparison(setup, "One", ["human", "llm"])
    assert setup.post("/analyze/comparisons/delete", json={"name": "One"}).get_json()["success"]
    assert not setup.post("/analyze/comparisons/delete", json={"name": "One"}).get_json()["success"]
    assert 'id="saved-comparisons"' not in setup.get("/analyze").get_data(as_text=True)


def test_comparison_with_a_hidden_campaign_is_not_listed_for_a_logged_out_viewer(setup):
    login(setup)
    save_comparison(setup, "Hidden one", ["human", "llm"])
    save_comparison(setup, "Visible one", ["human", "judges"])
    llm = workflows.load_campaign(None, "llm")
    llm.metadata["hidden_from_regular_users"] = True
    try:
        html = setup.get("/analyze").get_data(as_text=True)
        assert "Hidden one" in html
        setup.delete_cookie("auth")
        html = setup.get("/analyze").get_data(as_text=True)
        assert "Visible one" in html
        assert "Hidden one" not in html
        assert "delete-comparison" not in html
        assert setup.post("/analyze/comparisons/delete", json={"name": "Visible one"}).status_code in (302, 403)
    finally:
        llm.metadata.pop("hidden_from_regular_users")


def test_comparison_with_a_deleted_campaign_can_only_be_deleted(setup, tmp_path):
    (tmp_path / "analyze_comparisons.yml").write_text(
        "- name: Old one\n  campaigns: [human, gone]\n- name: Fine\n  campaigns: [human, llm]\n"
    )
    html = setup.get("/analyze").get_data(as_text=True)
    assert "Fine" in html and "Old one" not in html and "gone" not in html
    login(setup)
    html = setup.get("/analyze").get_data(as_text=True)
    assert "Cannot" in html and "gone no longer exists" in html
    assert "/analyze/compare?campaign=human&amp;campaign=gone" not in html
    assert setup.post("/analyze/comparisons/delete", json={"name": "Old one"}).get_json()["success"]
