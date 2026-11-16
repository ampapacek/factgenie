import pandas as pd
import pytest

import factgenie.crowdsourcing as crowdsourcing
from factgenie.campaign import ExampleStatus


def make_db(n_examples, examples_per_batch, annotators_per_example, monkeypatch):
    monkeypatch.setattr(
        crowdsourcing.workflows, "get_output_ids", lambda app, dataset, split, setup_id: list(range(n_examples))
    )
    config = {
        "examples_per_batch": examples_per_batch,
        "annotators_per_example": annotators_per_example,
        "sort_order": "keep-all",
    }
    campaign_data = [{"dataset": "ds", "split": "test", "setup_id": "setup"}]
    return crowdsourcing.generate_crowdsourcing_campaign_db(None, campaign_data, config)


@pytest.mark.parametrize("n_examples", [10, 11])
def test_batch_ids_are_contiguous(n_examples, monkeypatch):
    db = make_db(n_examples, 5, 2, monkeypatch)
    ids = sorted(db["batch_idx"].unique())
    assert ids == list(range(len(ids)))
