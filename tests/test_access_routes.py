import pytest

from factgenie.app import app


@pytest.fixture
def client():
    app.config.update({"TESTING": True, "host_prefix": "", "login": {"active": True, "username": "u", "password": "p"}})
    with app.test_client() as client:
        yield client


def set_pages(pages):
    app.config["login"]["public_pages"] = pages


def login(client):
    client.set_cookie("auth", "u:p")


def test_index_closed_redirects_to_login(client):
    set_pages([])
    response = client.get("/")
    assert response.status_code == 302 and response.location.endswith("/login")


def test_index_open_dims_pages_that_stay_closed(client):
    set_pages(["browse"])
    html = client.get("/").get_data(as_text=True)
    assert "locked-grey" in html
    card_of = lambda name: html.split(f'/{name}"')[0].rsplit('<div class="card text', 1)[1]
    assert "locked-grey" not in card_of("browse")
    assert "locked-grey" in card_of("analyze")


def test_logged_in_viewer_is_not_dimmed(client):
    set_pages([])
    login(client)
    assert "locked-grey" not in client.get("/").get_data(as_text=True)


def test_export_routes_stay_login_only(client):
    set_pages(["browse", "analyze"])
    for url in ("/export_dataset?dataset_id=x", "/export_outputs", "/export_campaign_outputs/x", "/manage"):
        response = client.get(url)
        assert response.status_code == 302 and response.location.endswith("/login"), url


def test_old_key_is_ignored_and_pages_stay_closed(client):
    app.config["login"].pop("public_pages", None)
    app.config["login"]["lock_view_pages"] = False
    try:
        assert client.get("/analyze").status_code == 302
    finally:
        app.config["login"].pop("lock_view_pages")


# -- hidden datasets and campaigns

import pandas as pd

import factgenie.analysis as analysis
import factgenie.annotation_tables as annotation_tables
import factgenie.utils as utils
import factgenie.workflows as workflows

DATASETS = {
    "open": {"hidden_from_regular_users": False},
    "secret": {"hidden_from_regular_users": True},
}


class FakeCampaign:
    def __init__(self, campaign_id, datasets, hidden=False):
        self.campaign_id = campaign_id
        self.dir = "/nonexistent-campaign-dir"
        self.metadata = {
            "id": campaign_id,
            "mode": "crowdsourcing",
            "hidden_from_regular_users": hidden,
            "config": {"annotation_span_categories": []},
        }
        self.db = pd.DataFrame({"dataset": datasets})


@pytest.fixture
def hidden_setup(client, monkeypatch):
    set_pages(["browse", "analyze"])
    overview = {
        name: {"enabled": True, "name": name, "splits": ["test"], "example_count": {"test": 1}, **cfg}
        for name, cfg in DATASETS.items()
    }
    overview["off"] = {**overview["open"], "enabled": False}
    campaigns = {
        "c-open": FakeCampaign("c-open", ["open"]),
        "c-secret-data": FakeCampaign("c-secret-data", ["open", "secret"]),
        "c-hidden": FakeCampaign("c-hidden", ["open"], hidden=True),
    }
    monkeypatch.setattr(workflows, "refresh_indexes", lambda app: None)
    monkeypatch.setattr(workflows, "get_local_dataset_overview", lambda app: overview)
    monkeypatch.setattr(utils, "load_dataset_config", lambda: DATASETS)
    monkeypatch.setattr(workflows, "load_campaign", lambda app, campaign_id: campaigns.get(campaign_id))
    empty = annotation_tables.join([])
    monkeypatch.setattr(analysis, "campaign_tables", lambda app, campaign: empty)
    return client


def test_browse_hides_hidden_dataset_from_logged_out_viewer(hidden_setup):
    html = hidden_setup.get("/browse").get_data(as_text=True)
    assert 'value="open"' in html and 'value="secret"' not in html


def test_browse_logged_in_sees_hidden_dataset(hidden_setup):
    login(hidden_setup)
    assert 'value="secret"' in hidden_setup.get("/browse").get_data(as_text=True)


@pytest.mark.parametrize("dataset", ["secret", "off", "nonexistent"])
def test_browse_one_notice_and_status_for_hidden_disabled_and_unknown(hidden_setup, dataset):
    response = hidden_setup.get(f"/browse?dataset={dataset}&split=test&example_idx=0")
    assert response.status_code == 404
    html = response.get_data(as_text=True)
    assert "This dataset is not available. Sign in if you expect it to be." in html
    assert 'data-bs-dismiss="alert"' in html


def test_browse_permalink_of_visible_dataset_has_no_notice(hidden_setup):
    response = hidden_setup.get("/browse?dataset=open&split=test&example_idx=0")
    assert response.status_code == 200 and "browse-notice" not in response.get_data(as_text=True)


def test_analyze_lists_only_visible_campaigns(hidden_setup, monkeypatch):
    monkeypatch.setattr(
        workflows,
        "get_sorted_campaign_list",
        lambda app, modes: {
            c: {"metadata": campaign.metadata, "stats": {}, "data": workflows.get_campaign_data(campaign)}
            for c, campaign in {
                "c-open": FakeCampaign("c-open", ["open"]),
                "c-secret-data": FakeCampaign("c-secret-data", ["secret"]),
                "c-hidden": FakeCampaign("c-hidden", ["open"], hidden=True),
            }.items()
        },
    )
    captured = {}
    monkeypatch.setattr("factgenie.app.render_template", lambda template, **kw: captured.update(kw) or "ok")
    hidden_setup.get("/analyze")
    assert set(captured["campaigns"]) == {"c-open"}
    login(hidden_setup)
    hidden_setup.get("/analyze")
    assert set(captured["campaigns"]) == {"c-open", "c-secret-data", "c-hidden"}


@pytest.mark.parametrize("campaign_id", ["c-secret-data", "c-hidden", "c-unknown"])
def test_analyze_detail_hides_campaigns_like_unknown_ones(hidden_setup, campaign_id):
    assert hidden_setup.get(f"/analyze/detail/{campaign_id}").status_code == 404


def test_analyze_detail_of_visible_campaign_opens(hidden_setup, monkeypatch):
    monkeypatch.setattr("factgenie.app.render_template", lambda template, **kw: "ok")
    assert hidden_setup.get("/analyze/detail/c-open").status_code == 200
    login(hidden_setup)
    assert hidden_setup.get("/analyze/detail/c-hidden").status_code == 200


def test_set_routes_need_login(hidden_setup):
    for url, body in (
        ("/set_dataset_hidden_from_regular_users", {"datasetId": "open", "hidden": True}),
        ("/set_campaign_hidden_from_regular_users", {"campaignId": "c-open", "hidden": True}),
        ("/set_campaign_pseudonymize_annotators", {"campaignId": "c-open", "pseudonymize": False}),
    ):
        assert hidden_setup.post(url, json=body).status_code == 302


def test_set_dataset_hidden_writes_the_flag(hidden_setup, monkeypatch):
    saved = {}
    config = {"open": {"class": "x"}}
    monkeypatch.setattr(utils, "load_dataset_config", lambda: config)
    monkeypatch.setattr(utils, "save_dataset_config", lambda c: saved.update(c))
    login(hidden_setup)
    response = hidden_setup.post("/set_dataset_hidden_from_regular_users", json={"datasetId": "open", "hidden": True})
    assert response.get_json()["success"] is True
    assert saved["open"]["hidden_from_regular_users"] is True


def test_set_campaign_flags_write_metadata(hidden_setup):
    campaign = workflows.load_campaign(None, "c-open")
    campaign.update_metadata = lambda: None
    login(hidden_setup)
    hidden_setup.post("/set_campaign_hidden_from_regular_users", json={"campaignId": "c-open", "hidden": True})
    hidden_setup.post("/set_campaign_pseudonymize_annotators", json={"campaignId": "c-open", "pseudonymize": False})
    assert campaign.metadata["hidden_from_regular_users"] is True
    assert campaign.metadata["config"]["pseudonymize_annotators"] is False
    response = hidden_setup.post("/set_campaign_hidden_from_regular_users", json={"campaignId": "nope", "hidden": True})
    assert response.get_json()["success"] is False


# -- /example


class HumanFake(FakeCampaign):
    def __init__(self, rows, config=None):
        super().__init__("c-human", [r["dataset"] for r in rows])
        self.db = pd.DataFrame(rows)
        self.dir = "unused"
        self.metadata["config"] = config or {}


ASSIGNED_ROWS = [
    {"dataset": "secret", "split": "test", "example_idx": 0, "status": "assigned", "annotator_id": "Bob"},
    {"dataset": "secret", "split": "test", "example_idx": 1, "status": "finished", "annotator_id": "Bob"},
    {"dataset": "secret", "split": "test", "example_idx": 2, "status": "free", "annotator_id": ""},
]


@pytest.fixture
def example_setup(hidden_setup, monkeypatch):
    import factgenie.annotators as annotators

    human = HumanFake(ASSIGNED_ROWS)
    monkeypatch.setattr(
        workflows, "load_campaign", lambda app, campaign_id: human if campaign_id == "c-human" else None
    )
    monkeypatch.setattr(workflows, "generate_campaign_index", lambda app, force_reload=False: {"c-human": human})
    annotation = {"campaign_id": "c-human", "annotator_id": "Bob", "annotator_group": 0, "jsonl_file": "/p/Bob.jsonl"}
    monkeypatch.setattr(
        workflows,
        "get_example_data",
        lambda app, dataset, split, idx, setup_id=None: {
            "html": None,
            "raw_data": {},
            "generated_outputs": [{"setup_id": "m", "annotations": [dict(annotation)]}],
        },
    )
    entry = {"id": "Bob", "key": "a1", "alias": "Annotator 1"}
    monkeypatch.setattr(annotators.Registry, "get", lambda self, raw_id: entry if raw_id == "Bob" else None)
    return hidden_setup


def example_url(dataset, idx=0, **extra):
    query = "&".join(f"{k}={v}" for k, v in {"dataset": dataset, "split": "test", "example_idx": idx, **extra}.items())
    return f"/example?{query}"


def test_example_hidden_dataset_refused_even_with_mode_annotate(example_setup):
    # mode=annotate in the query string does not open a hidden dataset
    for extra in ({}, {"mode": "annotate"}):
        response = example_setup.get(example_url("secret", **extra))
        assert response.status_code == 404
        assert "Bob" not in response.get_data(as_text=True)


def test_example_hidden_dataset_works_for_the_assigned_annotator(example_setup):
    for idx in (0, 1):  # assigned, finished
        response = example_setup.get(example_url("secret", idx, campaign="c-human", annotator_id="bob"))
        assert response.status_code == 200, idx


def test_example_hidden_dataset_refused_without_assignment(example_setup):
    assert example_setup.get(example_url("secret", 2, campaign="c-human", annotator_id="Bob")).status_code == 404
    assert example_setup.get(example_url("secret", 0, campaign="c-human", annotator_id="Eve")).status_code == 404
    assert example_setup.get(example_url("secret", 7, campaign="c-human", annotator_id="Bob")).status_code == 404
    assert example_setup.get(example_url("secret", 0, campaign="c-nope", annotator_id="Bob")).status_code == 404


def test_example_annotator_page_gets_no_annotations(example_setup):
    app.config["login"]["public_pages"] = []
    response = example_setup.get(example_url("secret", 0, campaign="c-human", annotator_id="Bob"))
    assert response.get_json()["generated_outputs"][0]["annotations"] == []
    assert "Bob" not in response.get_data(as_text=True)


def test_example_logged_out_viewer_of_open_browse_sees_alias_only(example_setup):
    data = example_setup.get(example_url("open")).get_json()
    annotation = data["generated_outputs"][0]["annotations"][0]
    assert annotation["annotator"] == {"key": "a1", "label": "Annotator 1"}
    assert "Bob" not in str(data) and "annotator_id" not in annotation
    assert data["can_show_names"] is False


def test_example_logged_out_sees_real_id_when_campaign_allows(example_setup):
    campaign = workflows.load_campaign(None, "c-human")
    campaign.metadata["config"]["pseudonymize_annotators"] = False
    annotation = example_setup.get(example_url("open")).get_json()["generated_outputs"][0]["annotations"][0]
    assert annotation["annotator"]["label"] == "Bob"


def test_example_logged_in_gets_name_and_alias(example_setup):
    login(example_setup)
    data = example_setup.get(example_url("secret")).get_json()
    assert data["generated_outputs"][0]["annotations"][0]["annotator"] == {
        "key": "a1",
        "label": "Bob",
        "alias": "Annotator 1",
    }
    assert data["can_show_names"] is True
