"""Pass counting for a structural top, stub-graded failures and the prompt lines about lint and spec.md."""
from __future__ import annotations

import json
from pathlib import Path

from experiments.bench.adapters import chipverilog as cv
from experiments.bench.common import ext_fix, runner
from experiments.bench.common.schema import BenchItem, EvalSpec
from pipeline.agents import repair, roles as roles_mod


def test_block_top_empty_chosen_pass_at_1(tmp_path: Path, monkeypatch):
    """When Architect produces a structural block_top (children=0), rep['chosen']=={} and rep['candidates']=={}.
    run_and_score() must still treat c0 passing the external TB as bench_pass_chosen=True and select_golden by pipeline."""
    run_dir = tmp_path / "run"
    eval_root = tmp_path / "eval"
    (run_dir / "rtl").mkdir(parents=True)
    (run_dir / "verify").mkdir(parents=True)
    sv_file = run_dir / "rtl" / "cordic.sv"
    sv_file.write_text("module cordic(input logic clk); endmodule\n", encoding="utf-8")

    spec_path = tmp_path / "spec.md"
    spec_path.write_text("# SPEC\n", encoding="utf-8")

    fake_rep = {
        "status": "pass",
        "chosen": {},
        "candidates": {},
        "review": [],
        "agent_runs": 1,
        "sim_model": False,
    }
    monkeypatch.setattr(runner, "run_pipeline_unattended", lambda *a, **kw: (fake_rep, []))
    monkeypatch.setattr(runner, "extract_candidate_rtl", lambda *a, **kw: [sv_file])
    monkeypatch.setattr(runner, "evaluate_ppa", lambda *a, **kw: {"synth_ok": True, "cells": 10, "comb_loops": 0})
    monkeypatch.setattr(
        runner.env_fix,
        "graded",
        lambda *a, **kw: {"ok": True, "kind": "chipverilog", "status": "pass", "stage": "sim"},
    )

    item = BenchItem("chipverilog", "cvdp_chipverilog_cordic_0001", "standalone", "cordic", "prompt", "module cordic(); endmodule")
    roles = roles_mod.Roles(agents={}, counts={"author": 1}, limits={}, author_langs=["sv"])
    scored = runner.run_and_score(item, run_dir, eval_root, spec_path, roles, [], isolate=False, skip_verifier=True)

    assert scored["candidates"]["c0"]["pipeline_ok"] is True
    assert scored["bench_pass_chosen"] is True
    assert scored["bench_pass_any"] is True
    assert scored["golden"] == {"chosen": {}, "by": "pipeline", "candidate": 0}


def test_chipverilog_evaluate_marks_stub_modules_as_grader_defect(tmp_path: Path, monkeypatch):
    """Missing-submodule stubs must populate grader_defect even for compile_fail or function_fail,
    while grader_defect(r) without stubs remains empty for compile_fail/function_fail."""
    assert cv.grader_defect({"status": "compile_fail"}) == ""
    assert cv.grader_defect({"status": "function_fail"}) == ""

    ref = tmp_path / "or1200_dc_ram.v"
    ref.write_text("module or1200_dc_ram(); endmodule\n", encoding="utf-8")
    cand = tmp_path / "cand.sv"
    cand.write_text("module or1200_dc_ram(); endmodule\n", encoding="utf-8")

    monkeypatch.setattr(
        cv,
        "_verify",
        lambda *a, **kw: (
            {
                "status": "compile_fail",
                "flow": "compile_gate",
                "generated_stub_modules": json.dumps(["dc_ram_sub", "or1200_spram_1024x32_bw"]),
                "reason": "missing submodule",
            },
            tmp_path / "adir",
            "compile_fail log",
        ),
    )
    item = BenchItem(
        "chipverilog",
        "cvdp_chipverilog_or1200_dc_ram_0032",
        "standalone",
        "or1200_dc_ram",
        "prompt",
        "module or1200_dc_ram(); endmodule",
        reference_rtl=[str(ref)],
        eval=EvalSpec(kind="chipverilog"),
    )
    res = cv.evaluate(item, [cand], tmp_path / "eval")
    assert res["ok"] is False
    assert res["stub_modules"] == ["dc_ram_sub", "or1200_spram_1024x32_bw"]
    assert "missing_submodules" in res["grader_defect"]


def test_ext_fix_trigger_stops_on_stub_modules(tmp_path: Path):
    """ext_fix_trigger() returns None when all candidates have stub_modules, avoiding wasted ext_fix rounds."""
    ref = tmp_path / "ref.v"
    ref.write_text("module top(); endmodule\n", encoding="utf-8")
    item = BenchItem(
        "chipverilog",
        "cvdp_chipverilog_or1200_dc_ram_0032",
        "standalone",
        "or1200_dc_ram",
        "prompt",
        "module or1200_dc_ram(); endmodule",
        reference_rtl=[str(ref)],
        eval=EvalSpec(kind="chipverilog"),
    )
    stub_scored = {
        "bench_pass_chosen": False,
        "bench_pass_any": False,
        "golden_pass": False,
        "rep": {"status": "failed"},
        "candidates": {
            "c0": {"bench_eval": {"ok": False, "stage": "compile", "status": "compile_fail", "stub_modules": ["dc_ram_sub"]}},
        },
    }
    assert runner.ext_fix_trigger(item, stub_scored) is None

    eq_err_no_stub = {
        "bench_pass_chosen": False,
        "bench_pass_any": False,
        "golden_pass": False,
        "rep": {"status": "failed"},
        "candidates": {
            "c0": {"bench_eval": {"ok": False, "stage": "sim", "status": "equivalence_error", "stub_modules": []}},
        },
    }
    assert runner.ext_fix_trigger(item, eq_err_no_stub) == "external_fail"


def test_prompts_forbid_editing_the_spec_and_escalating_lint():
    assert "E1 lint-only" in repair.TASK
    assert "Never modify `spec.md` in place" in ext_fix.TASK
