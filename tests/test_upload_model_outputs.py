import factgenie.app as factgenie_app
import factgenie.utils as utils
import factgenie.workflows as workflows


class FakeDataset:
    id = "ds"


def post_outputs(client, dataset="ds"):
    return client.post(
        "/upload_model_outputs",
        json={"dataset": dataset, "split": "test", "setup_id": "setup", "outputs": "a\nb"},
    )


def test_unloaded_dataset_is_loaded_on_upload(monkeypatch):
    app = factgenie_app.app
    monkeypatch.setitem(app.config, "login", {"active": False})
    monkeypatch.setitem(app.db, "datasets_obj", {})
    monkeypatch.setattr(utils, "load_dataset_config", lambda: {"ds": {"class": "basic.Dummy"}})
    monkeypatch.setattr(workflows, "instantiate_dataset", lambda dataset_id, config: FakeDataset())
    uploaded = []
    monkeypatch.setattr(workflows, "upload_model_outputs", lambda *args: uploaded.append(args))

    response = post_outputs(app.test_client())

    assert response.get_json()["success"] is True
    assert len(uploaded) == 1
    assert isinstance(app.db["datasets_obj"]["ds"], FakeDataset)


def test_unknown_dataset_gets_an_error_message(monkeypatch):
    app = factgenie_app.app
    monkeypatch.setitem(app.config, "login", {"active": False})
    monkeypatch.setitem(app.db, "datasets_obj", {})
    monkeypatch.setattr(utils, "load_dataset_config", lambda: {})

    response = post_outputs(app.test_client(), dataset="missing")

    body = response.get_json()
    assert body["success"] is False
    assert "missing" in body["error"]
