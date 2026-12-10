#!/usr/bin/env python3
"""
Background runs of LLM campaigns (llm_eval and llm_gen).

The campaign's metadata.json is the only source of truth about a run, so that any web worker
(process) can answer, pause or start a run that another worker started:

- a running campaign has `status: running`, a `heartbeat` time and a `run_id`,
- the run loop updates the heartbeat before every example and stops as soon as the file no longer
  says `running` with its own `run_id` (this is how pause reaches the worker that runs the loop),
- the heartbeat is also refreshed by a small thread while one example is processed, so a slow example
  does not make the campaign look idle,
- a heartbeat older than HEARTBEAT_LIMIT_SECONDS means the run died: the campaign counts as idle,
- an error is stored as `last_error`.

Every read-modify-write of metadata.json happens under an exclusive lock on a lock file next to it.
"""

import contextlib
import json
import logging
import os
import shutil
import threading
import time
import traceback
import uuid
from types import SimpleNamespace

import factgenie.campaign_config as campaign_config
import factgenie.workflows as workflows
from factgenie import OUTPUT_DIR, example_parts
from factgenie.campaign import (
    CampaignMode,
    CampaignStatus,
    ExampleStatus,
    record_problems,
)
from factgenie.llm_campaign import load_additional_context_for_example
from factgenie.models import ModelFactory

try:
    import fcntl
except ImportError:  # not available on Windows, where only the single-process dev server is used
    fcntl = None

logger = logging.getLogger("factgenie")

# a run whose heartbeat is older than this is considered dead (one example with a slow model can take long)
HEARTBEAT_LIMIT_SECONDS = 5 * 60

LOCK_FILENAME = "run.lock"

_thread_lock = threading.Lock()


class AlreadyRunning(Exception):
    pass


class RunActive(Exception):
    """The requested change is refused because a live run owns the campaign."""


@contextlib.contextmanager
def _locked(campaign):
    """Exclusive lock across threads and processes for the campaign's run state."""
    if fcntl is None:
        with _thread_lock:
            yield
        return

    with open(os.path.join(campaign.dir, LOCK_FILENAME), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _read_metadata(campaign):
    with open(campaign.metadata_path) as f:
        return json.load(f)


def _write_metadata(campaign, metadata):
    campaign.metadata = metadata
    campaign.update_metadata()


def is_alive(metadata, now=None):
    """True if the metadata describes a run whose heartbeat is recent enough."""
    if metadata.get("status") != CampaignStatus.RUNNING:
        return False

    heartbeat = metadata.get("heartbeat")
    if heartbeat is None:
        return False

    now = time.time() if now is None else now
    return now - heartbeat <= HEARTBEAT_LIMIT_SECONDS


def status(app, campaign):
    """Current state of the run, computed from the files only. Refreshes the campaign object."""
    campaign.load_metadata()
    campaign.load_db()
    metadata = campaign.metadata
    db = campaign.db

    run_status = metadata.get("status", CampaignStatus.IDLE)
    if run_status == CampaignStatus.RUNNING and not is_alive(metadata):
        run_status = CampaignStatus.IDLE

    return {
        "status": run_status,
        "finished": int((db["status"] == ExampleStatus.FINISHED).sum()) if not db.empty else 0,
        "total": len(db),
        "error": metadata.get("last_error"),
    }


def _row_key(mode, row, group):
    """The key of a db row or a record; `group` is a callable that reads its annotator group (the judge)."""
    setup_id = str(row.get("setup_id", ""))
    if mode == CampaignMode.LLM_EVAL:
        return (row["dataset"], row["split"], setup_id, row["example_idx"], int(group()))
    return (row["dataset"], row["split"], row["example_idx"])


def finished_results(campaign):
    """
    Finished examples with their saved result, in the order in which they finished, computed from db.csv and the
    saved files (so any worker can answer). Stops at the first finished example without a record (the run loop
    saves the record before it marks the example finished, so only older data can have one), so the list only
    ever grows.
    """
    campaign.load_metadata()
    campaign.load_db()
    db = campaign.db
    if db.empty:
        return []

    mode = campaign.metadata.get("mode")
    records = {}
    for record in campaign.get_finished_examples():
        value = str(record.get("annotations", [])) if mode == CampaignMode.LLM_EVAL else str(record.get("output", ""))
        records[_row_key(mode, record, lambda: record["metadata"]["annotator_group"])] = (
            value,
            record_problems(record) if mode == CampaignMode.LLM_EVAL else [],
        )

    finished = db[db["status"] == ExampleStatus.FINISHED].sort_values("end", kind="stable", na_position="last")

    results = []
    for _, row in finished.iterrows():
        key = _row_key(mode, row, lambda: row["annotator_group"])
        if key not in records:
            break
        results.append(
            {
                "dataset": row["dataset"],
                "split": row["split"],
                "setup_id": str(row.get("setup_id", "")),
                "example_idx": int(row["example_idx"]),
                "annotator_group": int(row["annotator_group"]),
                "record": records[key][0],
                "problems": records[key][1],
            }
        )
    return results


def status_with_results(app, campaign, seen=None):
    """
    The status reply. If the client says how many results it already has (`seen`), the reply also carries
    the new ones: `results` (only those after the first `seen`) and `seen` (the count to send next time).
    """
    reply = status(app, campaign)
    if seen is not None:
        results = finished_results(campaign)
        reply["results"] = results[seen:]
        reply["seen"] = len(results)
    return reply


def is_run_alive(campaign):
    return is_alive(_read_metadata(campaign))


def refuse_if_alive(campaign):
    if is_run_alive(campaign):
        raise RunActive(f"Campaign {campaign.campaign_id} is running. Pause it first.")


def clear_outputs(campaign, idx=None):
    """Clear all outputs (idx=None) or the output of one example, from fresh files. Refused during a live run."""
    with _locked(campaign):
        metadata = _read_metadata(campaign)
        if is_alive(metadata):
            raise RunActive(f"Campaign {campaign.campaign_id} is running. Pause it before clearing outputs.")
        # the paused run may still be processing an example: without its run id the run discards that result
        metadata.pop("run_id", None)
        _write_metadata(campaign, metadata)
        campaign.metadata = metadata
        campaign.load_db()
        if idx is None:
            campaign.clear_all_outputs()
        else:
            campaign.clear_output(idx)


def remove_campaign_dir(campaign_dir):
    """Delete a campaign folder (for overwriting it), refused while a live run owns it."""
    shell = SimpleNamespace(
        dir=campaign_dir,
        campaign_id=os.path.basename(campaign_dir),
        metadata_path=os.path.join(campaign_dir, "metadata.json"),
    )
    with _locked(shell):
        try:
            metadata = _read_metadata(shell)
        except (OSError, ValueError):
            metadata = {}
        if is_alive(metadata):
            raise RunActive(f"Campaign {shell.campaign_id} is running. Pause it before overwriting it.")
        shutil.rmtree(campaign_dir)


def update_config(campaign, config):
    """Replace the config in the current file content, leaving the run state as the run loop wrote it."""
    with _locked(campaign):
        metadata = _read_metadata(campaign)
        metadata["config"] = config
        _write_metadata(campaign, metadata)


def cleanup(app, campaign):
    """Mark a campaign whose run died (stale heartbeat) as idle."""
    with _locked(campaign):
        metadata = _read_metadata(campaign)
        if metadata.get("status") == CampaignStatus.RUNNING and not is_alive(metadata):
            metadata["status"] = CampaignStatus.IDLE
            metadata.pop("heartbeat", None)
            _write_metadata(campaign, metadata)


def _claim(campaign):
    """Atomically mark the campaign as running. Raises AlreadyRunning if another run is alive."""
    with _locked(campaign):
        metadata = _read_metadata(campaign)
        if is_alive(metadata):
            raise AlreadyRunning(f"Campaign {campaign.campaign_id} is already running.")

        run_id = uuid.uuid4().hex
        now = time.time()
        metadata["status"] = CampaignStatus.RUNNING
        metadata["last_run"] = int(now)
        metadata["heartbeat"] = now
        metadata["run_id"] = run_id
        metadata.pop("last_error", None)
        _write_metadata(campaign, metadata)

    return run_id


def _beat(campaign, run_id):
    """True if the file still says that this run is running; refreshes the heartbeat."""
    with _locked(campaign):
        metadata = _read_metadata(campaign)
        if metadata.get("status") != CampaignStatus.RUNNING or metadata.get("run_id") != run_id:
            return False
        metadata["heartbeat"] = time.time()
        _write_metadata(campaign, metadata)
        return True


@contextlib.contextmanager
def _keep_beating(campaign, run_id):
    """Refresh the heartbeat in the background while one (possibly very slow) example is processed."""
    stop = threading.Event()

    def beat_until_stopped():
        while not stop.wait(HEARTBEAT_LIMIT_SECONDS / 5):
            try:
                if not _beat(campaign, run_id):
                    return  # paused or taken over: the run loop notices before its next example
            except Exception:
                logger.exception("Heartbeat refresh failed")

    thread = threading.Thread(target=beat_until_stopped, daemon=True, name=f"llm-beat-{campaign.campaign_id}")
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def _end_run(campaign, run_id, error=None):
    """Set the final status, unless the run was paused or taken over in the meantime."""
    with _locked(campaign):
        metadata = _read_metadata(campaign)
        if metadata.get("run_id") != run_id:
            return metadata.get("status")

        db = campaign.db
        all_finished = not db.empty and (db["status"] == ExampleStatus.FINISHED).all()

        if metadata.get("status") == CampaignStatus.RUNNING:
            metadata["status"] = CampaignStatus.FINISHED if all_finished and error is None else CampaignStatus.IDLE
        if error is not None:
            metadata["last_error"] = error
        metadata.pop("heartbeat", None)
        metadata.pop("run_id", None)
        _write_metadata(campaign, metadata)
        return metadata["status"]


def start(app, campaign, mode, background=True):
    """
    Start a run of the campaign. Raises AlreadyRunning if a live run exists (in any process).

    With background=False the run loop runs in the caller (used by the CLI) and the final status is returned.
    """
    # the run gets its own campaign object, freshly read from the files (another worker may have changed them),
    # so that requests reading the cached object do not share it with the thread
    campaign = campaign.__class__(campaign.campaign_id)

    models = [
        ModelFactory.from_config(config, mode=mode) for config in judge_configs(campaign.metadata["config"], mode)
    ]
    run_id = _claim(campaign)

    if not background:
        return run_loop(app, campaign, mode, models, run_id)

    thread = threading.Thread(
        target=run_loop, args=(app, campaign, mode, models, run_id), daemon=True, name=f"llm-run-{campaign.campaign_id}"
    )
    thread.start()
    return thread


def judge_configs(config, mode):
    """The config of each model of the campaign, by annotator group: one per judge (llm_eval), or the config itself."""
    if mode == CampaignMode.LLM_EVAL:
        return [campaign_config.judge_config(config, group) for group in range(len(config["models"]))]
    return [config]


def pause(app, campaign):
    """Ask the run to stop. The loop notices it before the next example, in whichever process it runs."""
    with _locked(campaign):
        metadata = _read_metadata(campaign)
        if metadata.get("status") == CampaignStatus.RUNNING:
            metadata["status"] = CampaignStatus.IDLE
            metadata.pop("heartbeat", None)
            _write_metadata(campaign, metadata)


def _process_example(app, mode, campaign_id, row, datasets, model, config=None):
    dataset_id = row["dataset"]
    split = row["split"]
    example_idx = row["example_idx"]
    dataset = datasets[dataset_id]
    example = dataset.get_example(split, example_idx)
    # `{data}`: the chosen input parts as plain text (the example as it is without parts); `{parts[name]}`: one part
    data, parts = example_parts.prompt_input(
        example, dataset.get_parts(example)["texts"], (config or {}).get("input_parts")
    )

    if mode == CampaignMode.LLM_EVAL:
        setup_id = row.get("setup_id")
        generated_output = workflows.get_output_for_setup(
            dataset_id, split, example_idx, setup_id, app=app, force_reload=False
        )
        if generated_output is None:
            expected_path = OUTPUT_DIR / setup_id / f"{dataset_id}-{split}.jsonl"
            raise FileNotFoundError(
                f"No output found for dataset={dataset_id!r}, split={split!r}, "
                f"example_idx={example_idx}, setup_id={setup_id!r}.\n"
                f"Expected output file: {expected_path}\n"
                f"Generate outputs first (e.g. run the iron pipeline for this setup_id) "
                f"or check that the campaign db.csv references the correct setup_id."
            )
        context = load_additional_context_for_example(app, dataset_id, split, example_idx, config)
        extra = {"context": context} if context else {}
        res = model.generate_output(data=data, text=generated_output["output"], parts=parts, **extra)
        # keep the annotated text in the object
        res["output"] = generated_output["output"]
    else:
        res = model.generate_output(data=data, parts=parts)

    return res


# after this many failed examples in a row, the rest of the judge's examples are skipped in the run
MAX_FAILURES_IN_A_ROW = 3


def format_error(row, error):
    error_text = f"{error.__class__.__name__}: {str(error)}"
    message = f"Error processing example {row['dataset']}-{row['split']}-{row['example_idx']}: {error_text}"

    if "UnsupportedParamsError" in error_text and "temperature" in error_text:
        message += "\nHint: exclude the `temperature` parameter from Model arguments for this model."

    return message


def _save_result(mode, campaign, run_id, i, res, annotator_id, start):
    """
    Save the record and finish row `i` of the freshly read db.csv, leaving other rows as other code left them.
    False (nothing saved) if the run is no longer current: a newer run took over, or the outputs were cleared
    while the example was processed. The current example of a merely paused run is still saved.
    """
    with _locked(campaign):
        metadata = _read_metadata(campaign)
        if metadata.get("run_id") != run_id:
            return False
        campaign.metadata = metadata

        # the record first, then db.csv: a failed write leaves the example unfinished, never finished without
        # its record
        with campaign.store().transaction() as tx:
            if tx.db.loc[i, "status"] != ExampleStatus.FREE:
                return True  # taken meanwhile by other code: keep its state
            finished_row = tx.db.loc[i].copy()
            finished_row["annotator_id"] = annotator_id
            finished_row["start"] = start
            finished_row["end"] = float(time.time())
            finished_row["status"] = ExampleStatus.FINISHED
            workflows.save_record(mode=mode, campaign=campaign, row=finished_row, result=res)
            tx.db.loc[i, ["annotator_id", "start", "end", "status"]] = finished_row[
                ["annotator_id", "start", "end", "status"]
            ].values
        campaign.db = tx.db
    return True


def run_loop(app, campaign, mode, models, run_id):
    """Process all free examples of a claimed campaign; a row is run by `models[annotator_group]`.
    Returns the final campaign status."""
    campaign_id = campaign.campaign_id
    config = campaign.metadata["config"]
    datasets = app.db["datasets_obj"]
    db = campaign.db

    logger.info(f"Starting LLM campaign \033[1m{campaign_id}\033[0m | {config.get('api_provider', None)}")
    logger.info(f"=" * 50)
    judges = [judge["model"] for judge in judge_configs(config, mode)]
    logger.info(f"\033[1mModel\033[0m: {', '.join(judges)}")
    logger.info(f"\033[1mAPI URL\033[0m: {config.get('api_url')}")
    logger.info(f"\033[1mModel args\033[0m: {config.get('model_args')}")
    logger.info(f"\033[1mSystem message\033[0m: \"{config.get('system_msg')}\"")
    logger.info(f"\033[1mAnnotation span categories\033[0m:")

    for cat in config.get("annotation_span_categories", []):
        logger.info(f"[{cat['name']}] {cat['description']}")

    logger.info(f"=" * 50)

    row = None
    failures = {}  # judge group -> {"failed": n, "in_a_row": n, "last": message}
    skipped = set()  # judge groups whose examples are skipped for the rest of this run
    try:
        # regenerate output index
        workflows.get_output_index(app, force_reload=True)

        for i, row in db[db.status == ExampleStatus.FREE].iterrows():
            group = int(row["annotator_group"])
            if group in skipped:
                continue

            # stops when the campaign was paused, possibly by another process
            if not _beat(campaign, run_id):
                break

            model = models[group]
            start = float(time.time())

            # a failed example stays free (a new start retries it) and the run goes on with the next one
            try:
                with _keep_beating(campaign, run_id):
                    res = _process_example(app, mode, campaign_id, row, datasets, model, config)
            except Exception as e:
                logger.exception(f"{campaign_id}: example failed")
                record = failures.setdefault(group, {"failed": 0, "in_a_row": 0, "last": ""})
                record["failed"] += 1
                record["in_a_row"] += 1
                record["last"] = format_error(row, e)
                if record["in_a_row"] >= MAX_FAILURES_IN_A_ROW:
                    logger.warning(f"{campaign_id}: {judges[group]} failed {MAX_FAILURES_IN_A_ROW}x in a row, skipped")
                    skipped.add(group)
                continue

            if group in failures:
                failures[group]["in_a_row"] = 0

            if not _save_result(mode, campaign, run_id, i, res, judges[group], start):
                break

            stats = campaign.get_stats()
            logger.info(f"-" * 50)
            logger.info(f"{campaign_id}: {stats['finished']}/{stats['total']} examples")
            logger.info(f"-" * 50)

    except Exception as e:
        traceback.print_exc()
        message = format_error(row, e) if row is not None else f"{e.__class__.__name__}: {str(e)}"
        summary = failure_summary(failures, skipped, judges, mode)
        return _end_run(campaign, run_id, error=f"{summary}\n{message}" if summary else message)

    summary = failure_summary(failures, skipped, judges, mode)
    return _end_run(campaign, run_id, error=summary or None)


def failure_summary(failures, skipped, judges, mode):
    """One line per judge with failed examples, "" when nothing failed."""
    lines = []
    for group in sorted(failures):
        record = failures[group]
        name = f"Judge {group + 1} ({judges[group]})" if mode == CampaignMode.LLM_EVAL else judges[group]
        line = f"{name}: {record['failed']} example(s) failed"
        if group in skipped:
            line += f", its other examples were skipped after {MAX_FAILURES_IN_A_ROW} failures in a row"
        lines.append(f"{line}. Last error: {record['last']}")
    if lines:
        lines.append("Failed and skipped examples stay unfinished; Start runs them again.")
    return "\n".join(lines)
