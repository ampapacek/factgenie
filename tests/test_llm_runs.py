import json
import time
from types import SimpleNamespace

import pandas as pd
import pytest

import factgenie.campaign as campaign_module
import factgenie.workflows as workflows
from factgenie import llm_runs
from factgenie.campaign import (
    CampaignMode,
    CampaignStatus,
    ExampleStatus,
    LLMCampaignGen,
)

CAMPAIGN_ID = "test-run"


class FakeDataset:
    def get_example(self, split, example_idx):
        return {"text": f"example {example_idx}"}

    def get_parts(self, example):
        return {"id": None, "texts": {}}


class FakeModel:
    def __init__(self, fail_on=None, on_call=None):
        self.calls = []
        self.fail_on = fail_on
        self.on_call = on_call

    def generate_output(self, data, parts=None):
        self.calls.append(data)
        if self.on_call is not None:
            self.on_call(len(self.calls))
        if self.fail_on is not None and len(self.calls) == self.fail_on:
            raise RuntimeError("model failed")
        return {"output": f"output for {data['text']}"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign_module, "CAMPAIGN_DIR", tmp_path)
    monkeypatch.setattr(workflows, "CAMPAIGN_DIR", tmp_path)
    monkeypatch.setattr(workflows, "get_output_index", lambda app, force_reload=False: None)

    campaign_dir = tmp_path / CAMPAIGN_ID
    campaign_dir.mkdir()
    metadata = {
        "id": CAMPAIGN_ID,
        "mode": CampaignMode.LLM_GEN,
        "status": CampaignStatus.IDLE,
        "created": "2026-01-01 00:00:00",
        "config": {"model": "fake-model"},
    }
    (campaign_dir / "metadata.json").write_text(json.dumps(metadata))
    pd.DataFrame(
        {
            "dataset": ["ds", "ds"],
            "split": ["test", "test"],
            "example_idx": [0, 1],
            "annotator_group": [0, 0],
            "annotator_id": ["", ""],
            "status": [ExampleStatus.FREE, ExampleStatus.FREE],
            "start": [None, None],
            "end": [None, None],
        }
    ).to_csv(campaign_dir / "db.csv", index=False)

    app = SimpleNamespace(db={"datasets_obj": {"ds": FakeDataset()}})
    model = FakeModel()
    monkeypatch.setattr(llm_runs.ModelFactory, "from_config", lambda config, mode: model)

    return SimpleNamespace(app=app, campaign=LLMCampaignGen(CAMPAIGN_ID), model=model, dir=campaign_dir)


def read_metadata(setup):
    return json.loads((setup.dir / "metadata.json").read_text())


def write_metadata(setup, **changes):
    metadata = read_metadata(setup)
    metadata.update(changes)
    (setup.dir / "metadata.json").write_text(json.dumps(metadata))


def test_status_of_idle_campaign(setup):
    assert llm_runs.status(setup.app, setup.campaign) == {
        "status": CampaignStatus.IDLE,
        "finished": 0,
        "total": 2,
        "error": None,
    }


def test_fresh_heartbeat_means_running(setup):
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=time.time(), run_id="other")
    assert llm_runs.status(setup.app, setup.campaign)["status"] == CampaignStatus.RUNNING


def test_stale_or_missing_heartbeat_means_idle(setup):
    stale = time.time() - llm_runs.HEARTBEAT_LIMIT_SECONDS - 1
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=stale)
    assert llm_runs.status(setup.app, setup.campaign)["status"] == CampaignStatus.IDLE

    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=None)
    assert llm_runs.status(setup.app, setup.campaign)["status"] == CampaignStatus.IDLE


def test_cleanup_marks_dead_run_idle(setup):
    stale = time.time() - llm_runs.HEARTBEAT_LIMIT_SECONDS - 1
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=stale)
    llm_runs.cleanup(setup.app, setup.campaign)
    assert read_metadata(setup)["status"] == CampaignStatus.IDLE


def test_cleanup_keeps_live_run(setup):
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=time.time())
    llm_runs.cleanup(setup.app, setup.campaign)
    assert read_metadata(setup)["status"] == CampaignStatus.RUNNING


def test_start_runs_all_examples_in_background(setup):
    thread = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN)
    thread.join(timeout=10)
    assert not thread.is_alive()

    assert llm_runs.status(setup.app, setup.campaign) == {
        "status": CampaignStatus.FINISHED,
        "finished": 2,
        "total": 2,
        "error": None,
    }
    assert len(setup.model.calls) == 2
    metadata = read_metadata(setup)
    assert "heartbeat" not in metadata and "run_id" not in metadata

    records = [json.loads(line) for f in (setup.dir / "files").glob("*.jsonl") for line in f.read_text().splitlines()]
    assert sorted(r["example_idx"] for r in records) == [0, 1]


def test_start_raises_when_already_running(setup):
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=time.time(), run_id="other")
    with pytest.raises(llm_runs.AlreadyRunning):
        llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)
    assert setup.model.calls == []


def test_stale_heartbeat_allows_restart(setup):
    stale = time.time() - llm_runs.HEARTBEAT_LIMIT_SECONDS - 1
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=stale, run_id="dead")
    final = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)
    assert final == CampaignStatus.FINISHED
    assert len(setup.model.calls) == 2


def test_pause_stops_the_loop_before_the_next_example(setup):
    # the pause comes from "another worker": it only changes metadata.json
    other_worker_campaign = LLMCampaignGen(CAMPAIGN_ID)
    setup.model.on_call = lambda n: llm_runs.pause(setup.app, other_worker_campaign) if n == 1 else None

    final = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert final == CampaignStatus.IDLE
    assert len(setup.model.calls) == 1
    # the example in progress during the pause is still saved
    assert llm_runs.status(setup.app, setup.campaign)["finished"] == 1
    assert llm_runs.status(setup.app, setup.campaign)["status"] == CampaignStatus.IDLE


def test_result_of_a_superseded_run_is_dropped(setup):
    # while the first example is processed, the run is declared dead and a new run claims the campaign
    def take_over(n):
        if n == 1:
            write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=time.time(), run_id="newer")

    setup.model.on_call = take_over
    llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert len(setup.model.calls) == 1
    metadata = read_metadata(setup)
    assert metadata["run_id"] == "newer" and metadata["status"] == CampaignStatus.RUNNING
    assert llm_runs.status(setup.app, setup.campaign)["finished"] == 0


def test_error_is_recorded_as_last_error(setup):
    setup.model.fail_on = 2
    final = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert final == CampaignStatus.IDLE
    result = llm_runs.status(setup.app, setup.campaign)
    assert result["status"] == CampaignStatus.IDLE
    assert result["finished"] == 1
    assert "fake-model: 1 example(s) failed" in result["error"]
    assert "Error processing example ds-test-1" in result["error"]
    assert "model failed" in result["error"]


def add_free_rows(setup, groups):
    """Replace db.csv by one free row per entry of `groups` (the annotator group of the row)."""
    pd.DataFrame(
        {
            "dataset": ["ds"] * len(groups),
            "split": ["test"] * len(groups),
            "example_idx": list(range(len(groups))),
            "annotator_group": groups,
            "annotator_id": [""] * len(groups),
            "status": [ExampleStatus.FREE] * len(groups),
            "start": [None] * len(groups),
            "end": [None] * len(groups),
        }
    ).to_csv(setup.dir / "db.csv", index=False)
    setup.campaign.load_db()


def test_a_failed_example_does_not_stop_the_run(setup):
    add_free_rows(setup, [0, 0, 0, 0])
    setup.model.fail_on = 1
    final = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert final == CampaignStatus.IDLE
    assert len(setup.model.calls) == 4
    db = pd.read_csv(setup.dir / "db.csv")
    assert list(db["status"]) == [ExampleStatus.FREE] + [ExampleStatus.FINISHED] * 3
    assert "1 example(s) failed" in read_metadata(setup)["last_error"]


def test_a_judge_failing_in_a_row_is_skipped_and_the_others_go_on(setup, monkeypatch):
    class BrokenModel(FakeModel):
        def generate_output(self, data):
            self.calls.append(data)
            raise RuntimeError("provider down")

    broken, working = BrokenModel(), FakeModel()
    models = iter([broken, working])
    monkeypatch.setattr(llm_runs.ModelFactory, "from_config", lambda config, mode: next(models))
    monkeypatch.setattr(llm_runs, "judge_configs", lambda config, mode: [{"model": "bad"}, {"model": "good"}])
    # no outputs to evaluate in this setup: the judge gets the example itself
    monkeypatch.setattr(
        llm_runs,
        "_process_example",
        lambda app, mode, cid, row, ds, model, config: model.generate_output(data={"text": row["example_idx"]}),
    )
    add_free_rows(setup, [0, 1, 0, 1, 0, 1, 0, 1, 0, 1])

    final = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert final == CampaignStatus.IDLE
    assert len(broken.calls) == llm_runs.MAX_FAILURES_IN_A_ROW
    assert len(working.calls) == 5
    db = pd.read_csv(setup.dir / "db.csv")
    assert (db[db.annotator_group == 1]["status"] == ExampleStatus.FINISHED).all()
    assert (db[db.annotator_group == 0]["status"] == ExampleStatus.FREE).all()
    error = read_metadata(setup)["last_error"]
    assert "bad: 3 example(s) failed" in error and "were skipped" in error
    assert "provider down" in error and "good" not in error


def test_the_failure_summary_names_judges_by_number_in_llm_eval():
    failures = {1: {"failed": 2, "in_a_row": 2, "last": "Error processing example x: boom"}}
    summary = llm_runs.failure_summary(failures, set(), ["model-a", "model-b"], CampaignMode.LLM_EVAL)
    assert summary.startswith("Judge 2 (model-b): 2 example(s) failed. Last error: Error processing example x: boom")
    assert llm_runs.failure_summary({}, set(), ["model-a"], CampaignMode.LLM_EVAL) == ""


def test_a_success_resets_the_failures_in_a_row(setup):
    add_free_rows(setup, [0] * 6)
    failing = {1, 2, 4, 5}
    setup.model.on_call = lambda n: (_ for _ in ()).throw(RuntimeError("flaky")) if n in failing else None
    llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert len(setup.model.calls) == 6
    assert "4 example(s) failed" in read_metadata(setup)["last_error"]
    assert "were skipped" not in read_metadata(setup)["last_error"]


def test_restart_clears_last_error(setup):
    write_metadata(setup, last_error="old error")
    llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)
    assert llm_runs.status(setup.app, setup.campaign)["error"] is None


def test_temperature_hint_for_unsupported_params():
    row = {"dataset": "ds", "split": "test", "example_idx": 0}
    error = RuntimeError("litellm.UnsupportedParamsError: this model does not support temperature=0.")
    assert "exclude the `temperature` parameter" in llm_runs.format_error(row, error)

    other = llm_runs.format_error(row, ValueError("something else failed"))
    assert "something else failed" in other and "temperature" not in other


def finish_examples(setup, indexes):
    """Mark examples finished the way the run loop does: db row first, record file second."""
    db = pd.read_csv(setup.dir / "db.csv")
    for n, i in enumerate(indexes):
        db.loc[db.example_idx == i, ["status", "end"]] = [ExampleStatus.FINISHED, 100.0 + n]
    db.to_csv(setup.dir / "db.csv", index=False)


def save_record(setup, i):
    with open(setup.dir / "files" / "records.jsonl", "a") as f:
        f.write(json.dumps({"dataset": "ds", "split": "test", "example_idx": i, "output": f"out {i}"}) + "\n")


def test_status_returns_only_new_finished_examples(setup):
    (setup.dir / "files").mkdir(exist_ok=True)
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=time.time(), run_id="other")

    # without `seen` the reply stays small
    assert "results" not in llm_runs.status_with_results(setup.app, setup.campaign)

    first = llm_runs.status_with_results(setup.app, setup.campaign, seen=0)
    assert first["results"] == [] and first["seen"] == 0

    finish_examples(setup, [1])
    save_record(setup, 1)
    reply = llm_runs.status_with_results(setup.app, setup.campaign, seen=0)
    assert [r["example_idx"] for r in reply["results"]] == [1]
    assert reply["results"][0]["record"] == "out 1" and reply["results"][0]["dataset"] == "ds"
    assert reply["seen"] == 1 and reply["finished"] == 1

    finish_examples(setup, [1, 0])
    # example 0 is finished in db.csv but its record is not saved yet: it is not announced
    assert llm_runs.status_with_results(setup.app, setup.campaign, seen=1)["results"] == []
    save_record(setup, 0)
    reply = llm_runs.status_with_results(setup.app, setup.campaign, seen=1)
    assert [r["example_idx"] for r in reply["results"]] == [0]
    assert reply["seen"] == 2
    assert llm_runs.status_with_results(setup.app, setup.campaign, seen=2)["results"] == []


def test_clearing_outputs_is_refused_during_a_live_run(setup):
    finish_examples(setup, [0])
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=time.time(), run_id="other")

    with pytest.raises(llm_runs.RunActive):
        llm_runs.clear_outputs(setup.campaign)
    with pytest.raises(llm_runs.RunActive):
        llm_runs.clear_outputs(setup.campaign, 0)
    with pytest.raises(llm_runs.RunActive):
        llm_runs.refuse_if_alive(setup.campaign)

    assert llm_runs.status(setup.app, setup.campaign)["finished"] == 1
    assert read_metadata(setup)["status"] == CampaignStatus.RUNNING


def test_clearing_outputs_works_when_idle_and_for_a_dead_run(setup):
    finish_examples(setup, [0, 1])
    write_metadata(setup, status=CampaignStatus.FINISHED)
    llm_runs.clear_outputs(setup.campaign)
    assert llm_runs.status(setup.app, setup.campaign)["finished"] == 0
    assert read_metadata(setup)["status"] == CampaignStatus.IDLE

    finish_examples(setup, [0, 1])
    stale = time.time() - llm_runs.HEARTBEAT_LIMIT_SECONDS - 1
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=stale)
    llm_runs.clear_outputs(setup.campaign)
    assert llm_runs.status(setup.app, setup.campaign)["finished"] == 0


def test_stale_cached_campaign_does_not_reset_a_running_campaign(setup):
    # the cached object was read while the campaign was idle; a run started on another worker since
    cached = setup.campaign
    assert cached.metadata["status"] == CampaignStatus.IDLE
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=time.time(), run_id="other")

    llm_runs.update_config(cached, {"model": "changed-model"})

    metadata = read_metadata(setup)
    assert metadata["config"] == {"model": "changed-model"}
    assert metadata["status"] == CampaignStatus.RUNNING
    assert metadata["run_id"] == "other" and "heartbeat" in metadata


def test_overwriting_a_campaign_is_refused_during_a_live_run(setup, monkeypatch):
    from factgenie import llm_campaign

    monkeypatch.setattr(llm_campaign, "CAMPAIGN_DIR", setup.dir.parent)
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=time.time(), run_id="other")
    before = {p.name: p.read_text() for p in setup.dir.iterdir() if p.is_file() and p.name != llm_runs.LOCK_FILENAME}

    with pytest.raises(llm_runs.RunActive):
        llm_campaign.create_llm_campaign(setup.app, CampaignMode.LLM_GEN, CAMPAIGN_ID, {}, [], {}, overwrite=True)

    assert {
        p.name: p.read_text() for p in setup.dir.iterdir() if p.is_file() and p.name != llm_runs.LOCK_FILENAME
    } == before


def test_overwriting_a_campaign_works_for_a_dead_run(setup, monkeypatch):
    from factgenie import llm_campaign

    monkeypatch.setattr(llm_campaign, "CAMPAIGN_DIR", setup.dir.parent)
    monkeypatch.setattr(llm_campaign, "generate_llm_campaign_db", lambda *a, **k: pd.DataFrame({"status": []}))
    stale = time.time() - llm_runs.HEARTBEAT_LIMIT_SECONDS - 1
    write_metadata(setup, status=CampaignStatus.RUNNING, heartbeat=stale, run_id="dead")
    (setup.dir / "old-file.txt").write_text("old")

    llm_campaign.create_llm_campaign(
        setup.app, CampaignMode.LLM_GEN, CAMPAIGN_ID, {"model": "new"}, [], {}, overwrite=True
    )

    assert not (setup.dir / "old-file.txt").exists()
    metadata = read_metadata(setup)
    assert metadata["status"] == CampaignStatus.IDLE and metadata["config"] == {"model": "new"}


def test_slow_example_keeps_the_heartbeat_fresh(setup, monkeypatch):
    monkeypatch.setattr(llm_runs, "HEARTBEAT_LIMIT_SECONDS", 0.5)
    seen = []

    def slow(n):
        if n == 1:
            # longer than the limit; without the background beat the campaign would look idle
            for _ in range(8):
                time.sleep(0.15)
                seen.append(llm_runs.status(setup.app, setup.campaign)["status"])

    setup.model.on_call = slow
    final = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert final == CampaignStatus.FINISHED
    assert seen and all(s == CampaignStatus.RUNNING for s in seen)


def test_pause_during_a_slow_example_is_still_noticed(setup, monkeypatch):
    monkeypatch.setattr(llm_runs, "HEARTBEAT_LIMIT_SECONDS", 0.5)

    def slow_then_pause(n):
        if n == 1:
            time.sleep(0.4)
            llm_runs.pause(setup.app, LLMCampaignGen(CAMPAIGN_ID))
            time.sleep(0.3)  # the beat thread must not revive the run

    setup.model.on_call = slow_then_pause
    final = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert final == CampaignStatus.IDLE
    assert len(setup.model.calls) == 1


def test_a_failed_record_write_leaves_the_example_unfinished(setup, monkeypatch):
    def failing_save_record(**kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(workflows, "save_record", failing_save_record)
    final = llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert final == CampaignStatus.IDLE
    result = llm_runs.status(setup.app, setup.campaign)
    assert result["finished"] == 0 and "disk full" in result["error"]
    assert (pd.read_csv(setup.dir / "db.csv")["status"] == ExampleStatus.FREE).all()


def test_the_record_is_written_before_the_row_is_finished(setup, monkeypatch):
    real_save_record = workflows.save_record
    seen = []

    def save_record(**kwargs):
        seen.append(list(pd.read_csv(setup.dir / "db.csv")["status"]))
        return real_save_record(**kwargs)

    monkeypatch.setattr(workflows, "save_record", save_record)
    llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert seen == [[ExampleStatus.FREE, ExampleStatus.FREE], [ExampleStatus.FINISHED, ExampleStatus.FREE]]


def records_in_files(setup):
    return [
        json.loads(line) for path in (setup.dir / "files").glob("*.jsonl") for line in path.read_text().splitlines()
    ]


def test_clearing_a_paused_campaign_discards_the_example_in_progress(setup):
    # the first example finishes; while the second is processed the user pauses and clears all outputs
    def pause_and_clear(n):
        if n == 2:
            llm_runs.pause(setup.app, LLMCampaignGen(CAMPAIGN_ID))
            llm_runs.clear_outputs(LLMCampaignGen(CAMPAIGN_ID))

    setup.model.on_call = pause_and_clear
    llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    assert (pd.read_csv(setup.dir / "db.csv")["status"] == ExampleStatus.FREE).all()
    assert records_in_files(setup) == []
    assert "run_id" not in read_metadata(setup)


def test_clearing_one_example_of_a_paused_campaign_is_not_overwritten_by_the_run(setup):
    db = pd.read_csv(setup.dir / "db.csv")
    db["setup_id"] = CAMPAIGN_ID
    db.to_csv(setup.dir / "db.csv", index=False)

    def pause_and_clear(n):
        if n == 2:
            llm_runs.pause(setup.app, LLMCampaignGen(CAMPAIGN_ID))
            llm_runs.clear_outputs(LLMCampaignGen(CAMPAIGN_ID), idx=0)

    setup.model.on_call = pause_and_clear
    llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    db = pd.read_csv(setup.dir / "db.csv")
    assert list(db["status"]) == [ExampleStatus.FREE, ExampleStatus.FREE]
    assert records_in_files(setup) == []


def test_every_finished_row_has_a_record_after_pause_and_clear(setup):
    def pause_and_clear(n):
        if n == 2:
            llm_runs.pause(setup.app, LLMCampaignGen(CAMPAIGN_ID))
            llm_runs.clear_outputs(LLMCampaignGen(CAMPAIGN_ID))

    setup.model.on_call = pause_and_clear
    llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    finished = (pd.read_csv(setup.dir / "db.csv")["status"] == ExampleStatus.FINISHED).sum()
    assert finished == len(records_in_files(setup))


def test_the_run_changes_only_its_own_row(setup):
    # another process finishes row 1 while the run processes row 0: the run must not undo that
    def other_process(n):
        if n == 1:
            db = pd.read_csv(setup.dir / "db.csv")
            db.loc[1, "status"] = ExampleStatus.ASSIGNED
            db.to_csv(setup.dir / "db.csv", index=False)

    setup.model.on_call = other_process
    llm_runs.start(setup.app, setup.campaign, CampaignMode.LLM_GEN, background=False)

    db = pd.read_csv(setup.dir / "db.csv")
    assert db.loc[0, "status"] == ExampleStatus.FINISHED
    assert db.loc[1, "status"] == ExampleStatus.ASSIGNED


def test_finished_results_carry_the_problems_of_the_record(setup):
    (setup.dir / "files").mkdir(exist_ok=True)
    write_metadata(setup, mode=CampaignMode.LLM_EVAL)
    finish_examples(setup, [0, 1])
    records = [
        {
            "dataset": "ds",
            "split": "test",
            "setup_id": "",
            "example_idx": i,
            "annotations": [],
            "metadata": {"annotator_group": 0, **extra},
        }
        for i, extra in enumerate(
            [{"span_problems": ["span 'x' not found in the output"], "text_lists_problems": ["bad <b>"]}, {}]
        )
    ]
    with open(setup.dir / "files" / "records.jsonl", "w") as f:
        f.writelines(json.dumps(r) + "\n" for r in records)

    results = llm_runs.finished_results(setup.campaign)
    assert [r["problems"] for r in results] == [["span 'x' not found in the output", "bad <b>"], []]
