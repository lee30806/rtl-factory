"""Revision rounds are not wasted: files to be modified are authored, the best revision is graded, a rejected design gets a round."""
from __future__ import annotations

import json

from experiments.bench.adapters import cvdp
from experiments.bench.common import runner
from experiments.bench.common.schema import BenchItem, EvalSpec


def test_a_file_to_be_modified_is_not_a_frozen_cell(tmp_path):
    rec = {"id": "cvdp_x", "categories": ["cid003"], "prompt": "Change the counter.", "track": "agentic", "targets": ["rtl/sub.sv"],
           "context": {"rtl/sub.sv": "module sub(input logic a); endmodule\n", "rtl/lib.sv": "module lib(input logic a); endmodule\n"},
           "files": {"src/.env": "TOPLEVEL = top\n"}}
    item = cvdp.to_item(rec, tmp_path)
    assert [p.rsplit("/", 1)[-1] for p in item.cells] == ["lib.sv"]
    assert item.eval.extra["target_context_rtl"][0].endswith("sub.sv")   # still added at grading if the design leaves it out


def test_a_design_rejected_before_grading_gets_a_round(tmp_path):
    item = BenchItem("cvdp", "x", "cid003", "top", "p", "module top(); endmodule", eval=EvalSpec(kind="cvdp", tb_files=["t.py"]))
    scored = {"bench_pass_chosen": False, "bench_pass_any": False, "golden_pass": False, "eval_root": tmp_path / "eval",
              "rep": {"status": "failed", "review": [], "candidates": {"m/c0": {"status": "failed", "reason": "Author failed: width"}}},
              "candidates": {"c0": {"bench_eval": {"ok": False, "skipped": "no IR generated"}, "pipeline_ok": False}}}
    assert runner.ext_fix_trigger(item, scored) == "rejected"
    assert runner.rejection_feedback(scored)["failures"] == ["m/c0: Author failed: width"]


def test_the_best_revision_is_graded_when_none_passes(tmp_path):
    ir = lambda n: {"module": "m", "n": n}
    state = {"status": "failed", "ir": ir(2), "best": {"fail": 1, "score": 14, "irs": {"m": ir(1)}}}
    assert runner.final_ir("m", state) == ir(1)
    assert runner.final_ir("m", {**state, "status": "pass"}) == ir(2)
    assert runner.final_ir("m", {"status": "failed", "ir": ir(2)}) == ir(2)
