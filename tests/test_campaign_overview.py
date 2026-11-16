import pandas as pd

from factgenie.campaign import ExampleStatus, HumanCampaign


def make_campaign(rows):
    campaign = object.__new__(HumanCampaign)
    campaign.load_db = lambda: None
    campaign.db = pd.DataFrame(
        rows,
        columns=[
            "dataset",
            "split",
            "setup_id",
            "example_idx",
            "batch_idx",
            "annotator_group",
            "annotator_id",
            "status",
            "start",
            "end",
        ],
    )
    campaign.db["annotator_id"] = campaign.db["annotator_id"].astype(str)
    return campaign


def row(example_idx, batch_idx, status, annotator_id, start, end):
    return ["ds", "test", "setup", example_idx, batch_idx, 0, annotator_id, status, start, end]


def test_overview_of_a_batch_with_a_finished_and_an_assigned_row():
    campaign = make_campaign(
        [
            row(0, 0, ExampleStatus.FINISHED, "a", 100.0, 200.0),
            row(1, 0, ExampleStatus.ASSIGNED, "a", 150.0, None),
        ]
    )
    overview = campaign.get_overview()
    assert len(overview) == 1
    assert overview[0]["example_cnt"] == 2
    assert overview[0]["start"] == 100.0
    assert overview[0]["end"] == 200.0


def test_overview_shows_missing_timestamps_as_empty_strings():
    campaign = make_campaign(
        [
            row(0, 0, ExampleStatus.FREE, "", None, None),
            row(1, 1, ExampleStatus.FINISHED, "a", 100.0, 200.0),
        ]
    )
    overview = campaign.get_overview()
    assert overview[0]["start"] == ""
    assert overview[0]["end"] == ""
    assert overview[1]["start"] == 100.0
