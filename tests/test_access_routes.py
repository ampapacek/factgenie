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
