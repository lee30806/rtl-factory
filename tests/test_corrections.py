"""Dataset corrections: applied to the loaded item only, exactly once, and every stored file is well formed."""
from __future__ import annotations

import json

import pytest

from experiments.bench.common import corrections
from experiments.bench.common.schema import BenchItem, EvalSpec


def _setup(tmp_path, edits):
    data = tmp_path / "dataset"
    data.mkdir()
    (data / "testbench.v").write_text("check(1);\n")
    (tmp_path / "c" / "rtllm").mkdir(parents=True)
    (tmp_path / "c" / "rtllm" / "p.json").write_text(json.dumps({"edits": edits}))
    item = BenchItem("rtllm", "p", "s", "top", "width is 4.", "module top(); endmodule",
                     eval=EvalSpec(tb_files=[str(data / "testbench.v")]))
    return item, data


def test_prompt_and_testbench_edits_leave_the_dataset_alone(tmp_path):
    item, data = _setup(tmp_path, [{"file": "prompt.txt", "old": "width is 4", "new": "width is 8"},
                                   {"file": "prompt.txt", "old": "", "new": "Reset is active low."},
                                   {"file": "testbench.v", "old": "check(1)", "new": "check(2)"}])
    assert corrections.apply(item, "rtllm", tmp_path / "out" / "_corrected", tmp_path / "c") == 3
    assert item.prompt_text == "width is 8.\n\n## Clarifications\nReset is active low.\n"
    assert (data / "testbench.v").read_text() == "check(1);\n"
    assert item.eval.tb_files[0] != str(data / "testbench.v")
    assert open(item.eval.tb_files[0]).read() == "check(2);\n"


def test_an_edit_that_no_longer_matches_is_an_error(tmp_path):
    item, _ = _setup(tmp_path, [{"file": "prompt.txt", "old": "width is 5", "new": "x"}])
    with pytest.raises(ValueError, match="occurs 0 times"):
        corrections.apply(item, "rtllm", tmp_path / "out", tmp_path / "c")


def test_stored_corrections_are_well_formed():
    files = list(corrections.ROOT.glob("*/*.json"))
    assert files
    for path in files:
        for edit in json.loads(path.read_text(encoding="utf-8"))["edits"]:
            assert edit["file"] and edit["new"] != edit["old"], path
