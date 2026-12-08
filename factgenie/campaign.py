#!/usr/bin/env python3
import ast
import contextlib
import glob
import json
import logging
import os
import threading
from datetime import datetime

import pandas as pd

from factgenie import CAMPAIGN_DIR, campaign_config, redo
from factgenie.annotation_store import Store, unit_of

logger = logging.getLogger("factgenie")


class CampaignMode:
    CROWDSOURCING = "crowdsourcing"
    LLM_EVAL = "llm_eval"
    LLM_GEN = "llm_gen"
    EXTERNAL = "external"
    HIDDEN = "hidden"


class CampaignStatus:
    IDLE = "idle"
    RUNNING = "running"
    FINISHED = "finished"


class ExampleStatus:
    FREE = "free"
    ASSIGNED = "assigned"
    FINISHED = "finished"


class Campaign:
    @classmethod
    def get_name(cls):
        return cls.__name__

    def __init__(self, campaign_id):
        self.campaign_id = campaign_id
        self.dir = os.path.join(CAMPAIGN_DIR, campaign_id)
        self.db_path = os.path.join(self.dir, "db.csv")
        self.metadata_path = os.path.join(self.dir, "metadata.json")

        self.load_metadata()
        self.load_db()

        self.check_db_consistency()

    def check_db_consistency(self):
        # Detect issues with the database
        if not self.db.empty:
            # Check for duplicate entries based on key columns
            duplicate_columns = ["dataset", "split", "setup_id", "example_idx", "annotator_group"]
            # Make sure all columns exist in the dataframe
            check_columns = [col for col in duplicate_columns if col in self.db.columns]
            if len(check_columns) > 0:  # Only check if relevant columns exist
                duplicates = self.db.duplicated(subset=check_columns, keep=False)
                if duplicates.any():
                    duplicate_rows = self.db[duplicates]
                    logger.warning(
                        f"Duplicated annotator group for an entry found in campaign {self.campaign_id}: rows {duplicate_rows.index.tolist()}"
                    )

    def get_finished_examples(self):
        # load all the JSONL files in the "files" subdirectory
        examples_finished = []

        for jsonl_file in glob.glob(os.path.join(self.dir, "files/*.jsonl")):
            with open(jsonl_file) as f:
                for line in f:
                    example = json.loads(line)
                    examples_finished.append(example)

        return examples_finished

    def update_db(self, db):
        self.db = db
        # write to a temporary file and rename it, so that other processes never read a half-written file
        tmp_path = f"{self.db_path}.tmp-{os.getpid()}-{threading.get_ident()}"
        db.to_csv(tmp_path, index=False)
        os.replace(tmp_path, self.db_path)

    def load_db(self):
        # do not assume db for external campaigns
        if self.metadata.get("mode") == CampaignMode.EXTERNAL and not os.path.exists(self.db_path):
            self.db = pd.DataFrame()
            return

        dtype_dict = {"annotator_id": str, "start": float, "end": float}
        with open(self.db_path) as f:
            self.db = pd.read_csv(f, dtype=dtype_dict)

    def update_metadata(self):
        # write to a temporary file and rename it, so that other processes never read a half-written file
        tmp_path = f"{self.metadata_path}.tmp-{os.getpid()}-{threading.get_ident()}"
        with open(tmp_path, "w") as f:
            json.dump(self.metadata, f, indent=4, ensure_ascii=False)
        os.replace(tmp_path, self.metadata_path)

    def load_metadata(self):
        with open(self.metadata_path) as f:
            self.metadata = json.load(f)
        if "config" in self.metadata:
            self.metadata["config"] = campaign_config.complete(self.metadata["config"], self.metadata.get("mode"))

    def clear_all_outputs(self):
        if not os.path.exists(self.db_path):
            # an external campaign without db.csv: nobody saves into it, so there is nothing to lock against
            self._clear_files_and_db(self.db, None)
            self.update_db(self.db)
        else:
            # in one store transaction, so that a save of another server process does not interleave with the clear
            with self.store().transaction() as tx:
                self._clear_files_and_db(tx.db, tx)
            self.db = tx.db

        self.metadata["status"] = CampaignStatus.IDLE
        self.update_metadata()

    def _clear_files_and_db(self, db, tx):
        # remove files
        for jsonl_file in glob.glob(os.path.join(self.dir, "files/*.jsonl")):
            os.remove(jsonl_file)
        # clearing is a reset: the redo queue and the revision log go too
        for name in (redo.QUEUE, redo.LOG):
            if tx is not None:
                tx.write_file(name, None)
            else:
                path = os.path.join(self.dir, *name.split("/"))
                if os.path.exists(path):
                    os.remove(path)

        db["status"] = ExampleStatus.FREE
        db["annotator_id"] = ""
        db["start"] = None
        db["end"] = None

    def store(self, lock=None):
        """The annotation store of this campaign (M5)."""
        config = self.metadata.get("config") or {}
        return Store(
            self.dir,
            lock if lock is not None else getattr(self, "lock", None),
            save_mode=config.get("save_mode", "batch"),
            on_change=getattr(self, "on_change", None),
        )

    def clear_output_by_idx(self, db_idx):
        """Free one row or a list of rows and remove their records, in one store transaction."""
        indexes = list(db_idx) if isinstance(db_idx, (list, tuple, pd.Index)) else [db_idx]

        with self.store().transaction() as tx:
            for idx in indexes:
                unit = unit_of(tx.db.loc[idx])
                tx.remove(unit, free=True)
                # a pending redo item never points at a freed row
                redo.cancel_unit(tx, unit)
        self.db = tx.db

        if self.metadata.get("status") == CampaignStatus.FINISHED:
            self.metadata["status"] = CampaignStatus.IDLE
            self.update_metadata()

        logger.info(f"Cleared outputs and assignments for {indexes}")


class ExternalCampaign(Campaign):
    def get_stats(self):
        return {}


class HumanCampaign(Campaign):
    def __init__(self, campaign_id, scheduler, lock=None):
        super().__init__(campaign_id)
        self.lock = lock if lock is not None else contextlib.nullcontext()

        scheduler.add_job(
            self.check_idle_time, "interval", minutes=1, id=f"idle_time_{self.campaign_id}", replace_existing=True
        )

    def check_idle_time(self):
        # runs in the scheduler thread: decide and free inside one store transaction (app lock and file lock), so
        # that a row another thread or server process has finished in the meantime is not freed
        with self.store().transaction() as tx:
            current_time = datetime.now()
            idle_indexes = []

            for db_index, example in tx.db.iterrows():
                if (
                    example.status == ExampleStatus.ASSIGNED
                    and (current_time - datetime.fromtimestamp(example.start)).total_seconds()
                    > self.metadata["config"]["idle_time"] * 60
                ):
                    idle_indexes.append(db_index)

            for db_index in idle_indexes:
                logger.info(
                    f"Freeing example {tx.db.loc[db_index, 'example_idx']} for {self.campaign_id} due to idle time"
                )
            if idle_indexes:
                # joins this transaction
                self.clear_output_by_idx(idle_indexes)
        self.db = tx.db

    def get_stats(self):
        batch_stats = pd.DataFrame(self.get_overview(), columns=["status"])

        return {
            "total": len(batch_stats),
            "assigned": len(batch_stats[batch_stats["status"] == ExampleStatus.ASSIGNED]),
            "finished": len(batch_stats[batch_stats["status"] == ExampleStatus.FINISHED]),
            "free": len(batch_stats[batch_stats["status"] == ExampleStatus.FREE]),
        }

    def clear_output(self, idx):
        # reload and write inside the lock, so that we do not overwrite what the request threads have written
        with self.lock:
            self.load_db()
            examples_for_batch = self.db[self.db["batch_idx"] == idx]
            self.clear_output_by_idx(list(examples_for_batch.index))

    @staticmethod
    def _batch_status(statuses):
        """The status of a batch. Rows that are partly finished (per-example saving) make it `assigned`."""
        statuses = [str(status) for status in statuses if pd.notnull(status) and str(status)]
        if not statuses:
            return ExampleStatus.FREE
        if all(status == ExampleStatus.FINISHED for status in statuses):
            return ExampleStatus.FINISHED
        if any(status in (ExampleStatus.ASSIGNED, ExampleStatus.FINISHED) for status in statuses):
            return ExampleStatus.ASSIGNED
        return ExampleStatus.FREE

    @staticmethod
    def _first_non_empty(values):
        for value in values:
            if pd.notnull(value) and str(value):
                return value
        return ""

    def get_overview(self):
        self.load_db()
        df = self.db.copy()
        # replace NaN with empty string
        df = df.where(pd.notnull(df), "")

        # Group by batch_idx and annotator_group
        if "batch_idx" not in df.columns:
            df["batch_idx"] = df["example_idx"]

        # keep the timestamps numeric while aggregating: a batch that mixes finished and assigned rows
        # would otherwise compare "" with floats in min/max
        for col in ["start", "end"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")

        grouped = df.groupby(["batch_idx"])

        # Aggregate the necessary columns
        overview_df = grouped.agg(
            example_list=pd.NamedAgg(
                column="example_idx",
                aggfunc=lambda x: x.index.map(
                    lambda idx: {
                        "dataset": df.at[idx, "dataset"],
                        "split": df.at[idx, "split"],
                        "setup_id": df.at[idx, "setup_id"],
                        "example_idx": df.at[idx, "example_idx"],
                        "annotator_group": df.at[idx, "annotator_group"],
                    }
                ).tolist(),
            ),
            example_cnt=pd.NamedAgg(column="example_idx", aggfunc="count"),
            finished_cnt=pd.NamedAgg(column="status", aggfunc=lambda x: int((x == ExampleStatus.FINISHED).sum())),
            status=pd.NamedAgg(column="status", aggfunc=self._batch_status),
            annotator_id=pd.NamedAgg(column="annotator_id", aggfunc=self._first_non_empty),
            start=pd.NamedAgg(column="start", aggfunc="min"),
            end=pd.NamedAgg(column="end", aggfunc="max"),
        ).reset_index()

        for col in ["status", "annotator_id"]:
            overview_df[col] = overview_df[col].astype(df[col].dtype)

        # show missing timestamps as empty strings, as before
        for col in ["start", "end"]:
            overview_df[col] = overview_df[col].astype(object).where(overview_df[col].notnull(), "")

        return overview_df.to_dict(orient="records")


PROBLEM_FIELDS = ("span_problems", "reason_presets_problems", "text_lists_problems")


def record_problems(record):
    """What went wrong when an LLM answer was turned into this record (empty for older records and for fine ones)."""
    metadata = record.get("metadata") or {}
    return [problem for field in PROBLEM_FIELDS for problem in metadata.get(field) or []]


class LLMCampaign(Campaign):
    def get_stats(self):
        return {
            "total": len(self.db),
            "finished": len(self.db[self.db["status"] == ExampleStatus.FINISHED]),
            "free": len(self.db[self.db["status"] == ExampleStatus.FREE]),
        }

    def clear_output(self, idx):
        """Free one `db.csv` row (`idx` is its row index: `db_idx` of the overview) and remove its record."""
        self.clear_output_by_idx(idx)


class LLMCampaignEval(LLMCampaign):
    def get_overview(self):
        self.load_db()
        overview_db = self.db.copy()
        overview_db["output"] = ""
        overview_db["db_idx"] = overview_db.index
        config = self.metadata.get("config") or {}
        overview_db["judge"] = [campaign_config.judge_label(config, int(g), "") for g in overview_db["annotator_group"]]

        # get the finished examples
        finished_examples = self.get_finished_examples()
        example_index = {
            (
                ex["dataset"],
                ex["split"],
                ex["setup_id"],
                ex["example_idx"],
                int(ex["metadata"]["annotator_group"]),
            ): str(ex)
            for ex in finished_examples
        }
        overview_db["record"] = {}
        problems = {}

        for i, row in self.db.iterrows():
            key = (row["dataset"], row["split"], row["setup_id"], row["example_idx"], int(row["annotator_group"]))
            example = ast.literal_eval(example_index.get(key, "{}"))

            annotations = example.get("annotations", [])
            overview_db.at[i, "record"] = str(annotations)
            problems[i] = record_problems(example)

        overview_db["problems"] = [problems.get(i, []) for i in overview_db.index]
        overview_db = overview_db.to_dict(orient="records")

        return overview_db


class LLMCampaignGen(LLMCampaign):
    # Enables showing the generated outputs on the campaign detail page even though the outputs are not yet exported
    def get_overview(self):
        finished_examples = self.get_finished_examples()

        example_index = {(ex["dataset"], ex["split"], ex["example_idx"]): str(ex) for ex in finished_examples}

        self.load_db()
        overview_db = self.db.copy()
        overview_db["record"] = ""
        overview_db["db_idx"] = overview_db.index

        for i, row in self.db.iterrows():
            key = (row["dataset"], row["split"], row["example_idx"])
            example = ast.literal_eval(example_index.get(key, "{}"))

            overview_db.at[i, "record"] = str(example.get("output", ""))

        overview_db = overview_db.to_dict(orient="records")
        return overview_db
