import json
import os
import threading
import unicodedata

import pandas as pd
import pytest

from factgenie import PREVIEW_STUDY_ID
from factgenie.annotators import (
    PLACEHOLDER_ID,
    PREVIEW_ID,
    IdentityError,
    Registry,
    id_series_equals,
    is_reserved,
    normalize_id,
    public,
    same_id,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("  Anna  ", "Anna"),
        ("Anna  Maria", "Anna_Maria"),
        ("Anna\t\nMaria", "Anna_Maria"),
        ("a/b", "a_b"),
        ("a\\b", "a_b"),
        ("a//b", "a__b"),
        (None, ""),
        (float("nan"), ""),
        ("nan", ""),
        ("NaN", ""),
        ("<NA>", ""),
        ("<na>", ""),
        ("", ""),
        ("   ", ""),
        ("None", "None"),
        ("none", "none"),
        ("AnNa", "AnNa"),
        (42, "42"),
    ],
)
def test_normalize_id(raw, expected):
    assert normalize_id(raw) == expected


def test_normalize_id_gives_nfc():
    decomposed = unicodedata.normalize("NFD", "Šárka")
    assert decomposed != "Šárka"
    assert normalize_id(decomposed) == "Šárka"


@pytest.mark.parametrize("raw", ["  Anna  Maria ", "a/b\\c", "nan", "Šárka", "x y/z"])
def test_normalize_id_is_idempotent(raw):
    once = normalize_id(raw)
    assert normalize_id(once) == once


def test_preview_id_is_the_package_constant():
    assert PREVIEW_ID == PREVIEW_STUDY_ID


@pytest.mark.parametrize(
    "raw", [PREVIEW_ID, PREVIEW_ID.upper(), PLACEHOLDER_ID, PLACEHOLDER_ID.lower(), "", None, "nan", "  "]
)
def test_is_reserved(raw):
    assert is_reserved(raw)


@pytest.mark.parametrize("raw", ["Anna", "none", "preview"])
def test_is_not_reserved(raw):
    assert not is_reserved(raw)


def test_same_id_ignores_case_and_cleans():
    assert same_id("Anna", "anna")
    assert same_id(" Anna Maria", "anna_maria")
    assert not same_id("Anna", "Hanna")


def test_id_series_equals():
    series = pd.Series(["Anna", "anna ", "Bob", None, float("nan"), ""])
    assert id_series_equals(series, "ANNA").tolist() == [True, True, False, False, False, False]
    assert id_series_equals(series, "").tolist() == [False] * 6


def test_register_then_get_in_other_case(tmp_path):
    registry = Registry(tmp_path)
    entry = registry.register("Anna")
    assert entry == {"id": "Anna", "key": "a1", "alias": "Annotator 1", "hide_instructions_next_time": False}
    assert registry.get("anna")["id"] == "Anna"
    assert registry.resolve("ANNA") == "Anna"
    assert registry.resolve(" New Person ") == "New_Person"
    assert registry.get("Bob") is None


def test_register_existing_name_in_other_case_is_refused(tmp_path):
    registry = Registry(tmp_path)
    registry.register("Anna")
    with pytest.raises(IdentityError, match="already exists"):
        registry.register("anna")
    assert len(registry.entries()) == 1


@pytest.mark.parametrize("raw", [PREVIEW_ID, PLACEHOLDER_ID, PLACEHOLDER_ID.lower(), "", "  ", None, "nan"])
def test_reserved_and_empty_are_refused(tmp_path, raw):
    registry = Registry(tmp_path)
    with pytest.raises(IdentityError):
        registry.register(raw)
    with pytest.raises(IdentityError):
        registry.ensure(raw)
    assert not os.path.exists(tmp_path / "annotators.json")


def test_keys_in_order_of_arrival_and_restart_after_clear(tmp_path):
    registry = Registry(tmp_path)
    keys = [registry.register(name)["key"] for name in ["Cyril", "Anna", "Bob"]]
    assert keys == ["a1", "a2", "a3"]
    assert [e["id"] for e in registry.entries()] == ["Cyril", "Anna", "Bob"]
    assert [e["alias"] for e in registry.entries()] == ["Annotator 1", "Annotator 2", "Annotator 3"]

    registry.clear()
    assert registry.entries() == []
    assert registry.register("Dora")["key"] == "a1"


def test_aliases_from_word_list(tmp_path):
    registry = Registry(tmp_path, aliases=["Prague", " Brno ", ""])
    aliases = [registry.register(f"p{i}")["alias"] for i in range(5)]
    assert aliases == ["Prague", "Brno", "Prague 2", "Brno 2", "Prague 3"]


def test_alias_is_stable_across_reloads_and_config_changes(tmp_path):
    Registry(tmp_path, aliases=["Prague"]).register("Anna")
    later = Registry(tmp_path, aliases=["Ostrava"])
    assert later.get("Anna")["alias"] == "Prague"
    assert later.register("Bob")["alias"] == "Ostrava"


def test_ensure_is_idempotent(tmp_path):
    registry = Registry(tmp_path)
    first = registry.ensure("PID123")
    second = registry.ensure("pid123")
    assert first == second
    assert len(registry.entries()) == 1


def test_set_hide_instructions(tmp_path):
    registry = Registry(tmp_path)
    registry.register("Anna")
    registry.set_hide_instructions("anna", True)
    assert Registry(tmp_path).get("Anna")["hide_instructions_next_time"] is True
    with pytest.raises(IdentityError):
        registry.set_hide_instructions("Bob", True)


def test_file_format(tmp_path):
    Registry(tmp_path).register("Šárka")
    with open(tmp_path / "annotators.json", encoding="utf-8") as f:
        text = f.read()
    assert "Šárka" in text
    assert json.loads(text) == {
        "annotators": [{"id": "Šárka", "key": "a1", "alias": "Annotator 1", "hide_instructions_next_time": False}]
    }


def test_missing_file_is_empty_and_corrupt_file_raises(tmp_path):
    registry = Registry(tmp_path)
    assert registry.entries() == []
    (tmp_path / "annotators.json").write_text("{not json")
    with pytest.raises(ValueError):
        registry.entries()
    with pytest.raises(ValueError):
        registry.register("Anna")


@pytest.mark.parametrize("content", ['[{"id": "Anna", "alias": "Prague"}]', '{"annotators": [{"id": "Anna"}]}'])
def test_old_registry_shapes_are_not_read(tmp_path, content):
    (tmp_path / "annotators.json").write_text(content)
    with pytest.raises(ValueError):
        Registry(tmp_path).entries()


def test_atomic_write_leaves_no_temporary_file(tmp_path):
    registry = Registry(tmp_path)
    for name in ["Anna", "Bob"]:
        registry.register(name)
    registry.set_hide_instructions("Anna", True)
    assert sorted(os.listdir(tmp_path)) == ["annotators.json", "annotators.lock"]


def test_concurrent_registration_gives_distinct_keys_and_aliases(tmp_path):
    names = [f"person{i}" for i in range(20)]
    barrier = threading.Barrier(len(names))

    def register(name):
        barrier.wait()
        Registry(tmp_path, aliases=["Prague", "Brno"]).register(name)

    threads = [threading.Thread(target=register, args=(name,)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    entries = Registry(tmp_path).entries()
    assert sorted(e["id"] for e in entries) == sorted(names)
    assert len({e["key"] for e in entries}) == 20
    assert len({e["alias"] for e in entries}) == 20


def test_public(tmp_path):
    entry = Registry(tmp_path).register("Anna")
    assert public(entry, show_real_id=False) == {"key": "a1", "label": "Annotator 1"}
    assert public(entry, show_real_id=True) == {"key": "a1", "label": "Anna"}


_REGISTER_MANY = """
import sys
from factgenie.annotators import Registry
registry = Registry(sys.argv[1])
for i in range(15):
    registry.ensure(f"{sys.argv[2]}{i}")
"""


@pytest.mark.skipif(os.name == "nt", reason="file lock needs fcntl")
def test_two_processes_keep_every_entry_and_distinct_keys(tmp_path):
    import subprocess
    import sys

    env = {**os.environ, "PYTHONPATH": os.getcwd()}
    procs = [
        subprocess.Popen([sys.executable, "-c", _REGISTER_MANY, str(tmp_path), prefix], env=env)
        for prefix in ("p", "q")
    ]
    assert [proc.wait(timeout=60) for proc in procs] == [0, 0]
    entries = Registry(str(tmp_path)).entries()
    assert len(entries) == 30
    assert len({e["key"] for e in entries}) == 30
    assert len({e["alias"] for e in entries}) == 30
