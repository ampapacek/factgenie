import pandas as pd

import factgenie.workflows as workflows


class FakeApp:
    def __init__(self, annotation_index):
        self.db = {"annotation_index": annotation_index}


def test_remove_annotations_drops_rows_of_the_file():
    index = pd.DataFrame({"jsonl_file": ["a.jsonl", "b.jsonl"], "example_idx": [0, 1]})
    app = FakeApp(index)
    workflows.remove_annotations(app, "a.jsonl")
    assert app.db["annotation_index"]["jsonl_file"].tolist() == ["b.jsonl"]


def test_remove_annotations_ignores_an_index_without_jsonl_file_column():
    app = FakeApp(pd.DataFrame())
    workflows.remove_annotations(app, "a.jsonl")
    assert app.db["annotation_index"].empty


def test_remove_annotations_ignores_a_missing_index():
    app = FakeApp(None)
    workflows.remove_annotations(app, "a.jsonl")
    assert app.db["annotation_index"] is None
