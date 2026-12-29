"""Failures caused by the tools (grading tool, generator) do not revise the SPEC and are counted apart."""
from __future__ import annotations

from experiments.bench.common import metrics, runner
from experiments.bench.common.schema import BenchItem, BenchResult, EvalSpec


def _item(tmp_path):
    ref = tmp_path / "ref.v"
    ref.write_text("module top(); endmodule\n")
    return BenchItem("chipverilog", "x", "standalone", "top", "prompt", "module top(); endmodule",
                     reference_rtl=[str(ref)], eval=EvalSpec(kind="chipverilog"))


def _scored(evals, review=(), pipeline_ok=False):
    return {"bench_pass_chosen": False, "bench_pass_any": False, "golden_pass": False,
            "rep": {"status": "failed", "review": [{"code": c, "message": "m"} for c in review]},
            "candidates": {f"c{i}": {"bench_eval": e, "pipeline_ok": pipeline_ok} for i, e in enumerate(evals)}}


def test_grading_tool_error_does_not_revise_the_spec(tmp_path):
    bad = {"ok": False, "stage": "sim", "status": "equivalence_error", "grader_defect": "equivalence_error: no SAT model"}
    assert runner.ext_fix_trigger(_item(tmp_path), _scored([bad])) is None
    other = {"ok": False, "stage": "sim", "status": "function_fail", "grader_defect": ""}
    assert runner.ext_fix_trigger(_item(tmp_path), _scored([bad, other])) == "external_fail"


def test_generator_defect_does_not_revise_the_spec(tmp_path):
    fail = {"ok": False, "stage": "sim", "status": "function_fail"}
    assert runner.ext_fix_trigger(_item(tmp_path), _scored([fail], review=["GENERATOR_BUG"])) is None
    assert runner.ext_fix_trigger(_item(tmp_path), _scored([fail], review=["GENERATOR_BUG"], pipeline_ok=True)) == "external_fail"


def test_generator_defects_are_counted():
    r = BenchResult("chipverilog", "x", "standalone", "top", True, pipeline_status="failed", review_codes=["GENERATOR_BUG"])
    summary = metrics.summarize([r])
    assert summary["counts"]["generator_defect_items"] == 1


def test_spec_is_kept_only_when_every_ruling_blames_code_or_structure(tmp_path):
    scored = _scored([{"ok": False, "stage": "sim", "diagnosis": "expected 1 got 0"}])
    scored["eval_root"] = tmp_path / "eval"
    (tmp_path / "run").mkdir()
    assert runner.code_fault_feedback(scored) is None
    judged = tmp_path / "run" / "judgments.json"
    judged.write_text('[{"module": "m", "verdict": "code_wrong", "reason": "r", "fix": "f"}]')
    feedback = runner.code_fault_feedback(scored)
    assert feedback["judgments"][0]["fix"] == "f" and "expected 1 got 0" in feedback["failures"][0]
    judged.write_text('[{"module": "m", "verdict": "code_wrong"}, {"module": "m", "verdict": "spec_wrong"}]')
    assert runner.code_fault_feedback(scored) is None
