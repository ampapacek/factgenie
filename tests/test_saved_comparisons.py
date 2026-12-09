import pytest
import yaml

from factgenie import saved_comparisons


def test_missing_file_is_an_empty_list(tmp_path):
    assert saved_comparisons.load(tmp_path / "none.yml") == []


def test_save_keeps_order_and_replaces_a_taken_name(tmp_path):
    path = tmp_path / "data" / "comparisons.yml"
    saved_comparisons.save(path, "A", ["c1", "c2"])
    saved_comparisons.save(path, " B ", ["c2", "c3", "c2", ""])
    saved_comparisons.save(path, "A", ["c3", "c1"])
    items = saved_comparisons.load(path)
    assert [(i["name"], i["campaigns"]) for i in items] == [("B", ["c2", "c3"]), ("A", ["c3", "c1"])]
    assert all(i["created"] for i in items)
    # only names and campaign IDs are stored, no numbers
    assert set(yaml.safe_load(path.read_text())[0]) == {"name", "campaigns", "created"}
    assert not list(path.parent.glob(".analyze_comparisons-*"))


@pytest.mark.parametrize("name, campaigns", [("", ["a", "b"]), ("  ", ["a", "b"]), ("x", ["a"]), ("x", ["a", "a"])])
def test_invalid_comparisons_are_refused(tmp_path, name, campaigns):
    with pytest.raises(saved_comparisons.Invalid):
        saved_comparisons.save(tmp_path / "c.yml", name, campaigns)
    assert not (tmp_path / "c.yml").exists()


def test_delete(tmp_path):
    path = tmp_path / "c.yml"
    saved_comparisons.save(path, "A", ["a", "b"])
    saved_comparisons.save(path, "B", ["a", "c"])
    assert saved_comparisons.delete(path, "A")
    assert not saved_comparisons.delete(path, "A")
    assert [i["name"] for i in saved_comparisons.load(path)] == ["B"]


def test_load_skips_broken_entries(tmp_path):
    path = tmp_path / "c.yml"
    path.write_text(yaml.safe_dump([{"name": "ok", "campaigns": ["a", "b"]}, {"name": "no campaigns"}, "junk"]))
    assert [i["name"] for i in saved_comparisons.load(path)] == ["ok"]


def test_name_of_finds_the_same_campaigns_in_any_order(tmp_path):
    path = tmp_path / "c.yml"
    saved_comparisons.save(path, "A", ["a", "b"])
    assert saved_comparisons.name_of(path, ["b", "a"]) == "A"
    assert saved_comparisons.name_of(path, ["a", "b", "c"]) is None
    assert saved_comparisons.name_of(tmp_path / "none.yml", ["a", "b"]) is None
