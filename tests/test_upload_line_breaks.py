import json
from types import SimpleNamespace

from factgenie import workflows


def test_literal_backslash_n_is_stored_as_a_line_break(tmp_path, monkeypatch):
    monkeypatch.setattr(workflows, "OUTPUT_DIR", tmp_path / "outputs")
    dataset = SimpleNamespace(id="ds", examples={"test": ["a", "b"]})

    workflows.upload_model_outputs(dataset, "test", "setup", "first\\n\\nsecond\nplain line\n")

    with open(tmp_path / "outputs" / "ds" / "test-setup.jsonl") as f:
        outputs = [json.loads(line)["output"] for line in f]

    assert outputs == ["first\n\nsecond", "plain line"]
