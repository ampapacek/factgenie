#!/usr/bin/env python3
import importlib
import inspect
import json
import logging
import os
import zipfile
from abc import ABC, abstractmethod
from collections import defaultdict
from pathlib import Path

import requests
from slugify import slugify

from factgenie import INPUT_DIR, OUTPUT_DIR, example_parts

logger = logging.getLogger("factgenie")


def get_dataset_classes():
    module_name = "factgenie.datasets"
    module = importlib.import_module(module_name)

    classes = {}

    # for each submodule, find all classes subclassing `Dataset`
    for name, obj in inspect.getmembers(module):
        if inspect.ismodule(obj):
            submodule = obj
            for name, obj in inspect.getmembers(submodule):
                if inspect.isclass(obj) and issubclass(obj, Dataset) and obj != Dataset:
                    submodule_name = obj.__module__[len(module_name) + 1 :]
                    classes[f"{submodule_name}.{obj.__name__}"] = obj

    return classes


class Dataset(ABC):
    """
    Abstract class for datasets.
    """

    # whether `parts` and `id_field` of `datasets.yml` name fields of a dict example (see `get_parts`)
    has_part_fields = False

    def __init__(self, dataset_id, **kwargs):
        self.id = dataset_id
        self.data_path = INPUT_DIR / self.id

        self.splits = kwargs.get("splits", ["train", "dev", "test"])
        self.description = kwargs.get("description", "")

        warnings = []
        self.part_config = example_parts.config(kwargs, warnings, has_fields=self.has_part_fields)
        for warning in warnings:
            logger.warning(f"Dataset {self.id} in datasets.yml: {warning}")

        # Initialize placeholder for examples, to be loaded lazily
        # self.examples will store the actual loaded data for each split,
        # initially None.
        self.examples = {split: None for split in self.splits}

    # --------------------------------
    # TODO: implement in subclasses
    # --------------------------------

    @abstractmethod
    def load_examples(self, split, data_path):
        """
        Load the data for the dataset.

        Parameters
        ----------
        split : str
            Split to load the data for.
        data_path : str
            Path to the data directory.

        Returns
        -------
        examples : list
            List of examples for the given split.
        """
        pass

    @abstractmethod
    def render(self, example):
        """
        Render the example in HTML.

        Parameters
        ----------
        example : dict
            Example to render.

        Returns
        -------
        html : str
            HTML representation of the example.

        """
        pass

    @classmethod
    def download(
        cls,
        dataset_id,
        data_download_dir,
        out_download_dir,
        annotation_download_dir,
        splits,
        outputs,
        dataset_config,
        **kwargs,
    ):
        """
        Download the dataset (optionally along with model outputs and annotations) from an external source.

        Does not need to be implemented if the dataset is added locally into the `data` directory.

        Parameters
        ----------
        dataset_id : str
            ID of the dataset.
        data_download_dir : str
            Path to the directory where the dataset should be downloaded.
        out_download_dir : str
            Path to the directory where the outputs should be downloaded (optional).
        annotation_download_dir : str
            Path to the directory where the annotations should be downloaded (optional).
        splits : list
            List of splits to download.
        outputs : list
            List of outputs to download.
        dataset_config : dict
            Dataset configuration.
        """
        pass

    # --------------------------------
    # end TODO
    # --------------------------------

    def _ensure_split_loaded(self, split):
        """Ensures data for the given split is loaded."""
        if split not in self.splits:
            raise ValueError(f"Split '{split}' is not configured for this dataset. Available splits: {self.splits}")

        if self.examples.get(split) is None:
            examples_for_split = self.load_examples(split=split, data_path=self.data_path)
            # Assumes postprocess_data takes a list of examples for one split
            # and returns a list of postprocessed examples for that split.
            self.examples[split] = self.postprocess_data(examples=examples_for_split)

    def postprocess_data(self, examples):
        """
        Postprocess the data after loading.

        Parameters
        ----------
        examples : list
            List of examples for a single split.
        """
        return examples

    def get_example(self, split, example_idx):
        """
        Get the example at the given index for the given split.
        """
        self._ensure_split_loaded(split)
        if self.examples[split] is None:
            # This case implies load_examples or postprocess_data returned None
            # for a valid split, which might indicate an issue or an intentionally empty split.
            raise IndexError(f"Examples for split '{split}' are None, cannot retrieve index {example_idx}.")
        return self.examples[split][example_idx]

    def get_example_count(self, split=None):
        """
        Get the number of examples in the dataset.
        """
        if split is None:
            total_count = 0
            for s_key in self.splits:  # Iterate over configured splits
                self._ensure_split_loaded(s_key)
                if self.examples[s_key] is not None:
                    total_count += len(self.examples[s_key])
            return total_count
        else:
            if split not in self.splits:
                raise ValueError(f"Split '{split}' is not configured for this dataset. Available splits: {self.splits}")
            self._ensure_split_loaded(split)
            if self.examples[split] is not None:
                return len(self.examples[split])
            return 0  # Count is 0 if examples for the split are None or empty after loading

    def get_splits(self):
        """
        Get the list of splits in the dataset.
        """
        return self.splits

    def get_description(self):
        """
        Get the string with description of the dataset.
        """
        return self.description

    def get_parts(self, example):
        """
        The optional parts of an example: `{"id": str | None, "texts": {name: text}}`. No parts by default.
        """
        return {"id": None, "texts": {}}

    def get_part_names(self):
        """
        The names of the named parts of the dataset, in the order they first appear: the configured part fields, or
        the parts found in the examples of every split (read once, then kept). Empty for a dataset without parts.
        """
        if self.has_part_fields:
            return list(self.part_config["parts"])
        if getattr(self, "_part_names", None) is None:
            names = []
            for split in self.splits:
                self._ensure_split_loaded(split)
                for example in self.examples[split] or []:
                    for name in self.get_parts(example)["texts"]:
                        if name not in names:
                            names.append(name)
            self._part_names = names
        return list(self._part_names)

    def find_example_by_id(self, split, example_id):
        """
        The index of the first example of the split with this ID, or None (no ID, unknown ID or unknown split).
        """
        if example_id is None or split not in self.splits:
            return None
        self._ensure_split_loaded(split)
        for example_idx, example in enumerate(self.examples[split] or []):
            if self.get_parts(example)["id"] == str(example_id):
                return example_idx
        return None
