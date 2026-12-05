import pytest

from factgenie import llm_campaign
from factgenie.campaign import CampaignMode


def test_failed_creation_raises_the_original_error_and_removes_the_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_campaign, "CAMPAIGN_DIR", str(tmp_path))

    def failing_db(*args, **kwargs):
        raise RuntimeError("the real cause")

    monkeypatch.setattr(llm_campaign, "generate_llm_campaign_db", failing_db)

    with pytest.raises(RuntimeError, match="the real cause"):
        llm_campaign.create_llm_campaign(None, CampaignMode.LLM_EVAL, "my-campaign", {}, [], {})

    assert not (tmp_path / "my-campaign").exists()


def test_cleanup_tolerates_a_missing_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_campaign, "CAMPAIGN_DIR", str(tmp_path))

    def failing_db(*args, **kwargs):
        # the folder is already gone when the cleanup runs
        (tmp_path / "my-campaign" / "files").rmdir()
        (tmp_path / "my-campaign").rmdir()
        raise RuntimeError("the real cause")

    monkeypatch.setattr(llm_campaign, "generate_llm_campaign_db", failing_db)

    with pytest.raises(RuntimeError, match="the real cause"):
        llm_campaign.create_llm_campaign(None, CampaignMode.LLM_EVAL, "my-campaign", {}, [], {})
