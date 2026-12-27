"""Submission environment: keeping header preprocessor lines, cause classification, allowed scope of environment fixes, including provided modules."""

from pathlib import Path

from experiments.bench.adapters.cvdp import bundle_used
from experiments.bench.common import env_fix
from experiments.bench.common.schema import BenchItem, EvalSpec


def _item(tmp_path: Path, benchmark="realbench") -> BenchItem:
    tb = tmp_path / "tb"
    tb.mkdir()
    (tb / "defs.v").write_text("`define WIDTH 16\n")
    (tb / "helper.v").write_text("module helper(input a);\nendmodule\n")
    (tb / "t_ref.sv").write_text("`define SECRET 1\n")
    (tb / "t_tb.sv").write_text("`define TBONLY 1\n")
    return BenchItem(benchmark=benchmark, id="x", category="c", top="t", prompt_text="DEPTH is 8.", header_sv="",
                     incdirs=[str(tb)], cells=[str(tb / "helper.v")], reference_rtl=[str(tb / "t_ref.sv")],
                     eval=EvalSpec(kind="realbench", tb_files=[str(tb / "t_tb.sv")]))


def test_header_lines_keep_only_directives_and_allowed_includes(tmp_path):
    header = ('`timescale 1ns/1ps\n`include "defs.v"\n`include "t_ref.sv"\n`include "missing.v"\n'
              "module t(input a);\n  assign b = secret;\n`define AFTER 2\nendmodule\n")
    assert env_fix.header_lines(_item(tmp_path), header) == '`timescale 1ns/1ps\n`include "defs.v"\n`define AFTER 2'
    assert env_fix.include_files(_item_cvdp()) == {}


def _item_cvdp():
    return BenchItem(benchmark="cvdp", id="x", category="c", top="t", prompt_text="", header_sv="")


def test_failure_cause(tmp_path):
    item = _item(tmp_path)
    cause = lambda log, **r: env_fix.failure_cause(item, {"ok": False, **r}, log, "module t(input a, output y);")
    assert cause("%Error: tb.sv:1:1: Define or directive not defined: '`WIDTH'\n%Error: Exiting due to 1 error(s)") == "submission"
    assert cause("%Error: tb.sv:1:1: Define or directive not defined: '`NOBODY'") == "code"
    assert cause("x.sv:3: error: Unknown module type: helper\n2 error(s) during elaboration.") == "submission"
    assert cause("x.sv:3: error: Unknown module type: ghost") == "code"
    assert cause("%Error: tb.sv:9:4: Instance attempts to connect to 'y', but it is a variable") == "code"
    assert cause("AttributeError: t contains no child object named state_ff") == "code"
    assert cause("", stage="tool_error") == "grading"
    assert cause("Mismatch at cycle 3") == "code"
    assert cause("%Error: t.sv:2:1: syntax error\n%Error: tb.sv:9:4: Pin not found: 'zz'") == "code"


def test_env_edit_is_limited_to_provided_files_and_stated_values(tmp_path):
    item = _item(tmp_path)
    log = "Define or directive not defined: '`DEPTH'\nDefine or directive not defined: '`OTHER'"
    got = env_fix.allowed_lines(item, {"includes": ["defs.v", "t_ref.sv", "t_tb.sv", "helper.v", "../x.v"],
                                       "defines": {"DEPTH": "8", "OTHER": "8", "UNASKED": "8"}}, log, "")
    assert got == ['`include "defs.v"', "`define DEPTH 8"]
    assert env_fix.allowed_lines(item, {"defines": {"DEPTH": "9"}}, log, "") == []


def test_bundle_used_adds_only_referenced_uncompiled_modules(tmp_path):
    f = tmp_path / "lib.sv"
    f.write_text("module a(input x);\n  b u_b(.x(x));\nendmodule\nmodule b(input x);\nendmodule\nmodule unused(input x);\nendmodule\n")
    out = bundle_used("module top(input x);\n  a u_a(.x(x));\n  // unused u(.x(x));\nendmodule", [f], set())
    assert "module a(" in out and "module b(" in out and "module unused" not in out
    assert bundle_used("module top;\n  a u_a(.x(x));\nendmodule", [f], {"a"}).count("module") == 2  # module/endmodule of top only


def test_next_lines_picks_the_defining_file_without_an_agent(tmp_path):
    item = _item(tmp_path)
    log = "Define or directive not defined: '`WIDTH'"
    assert env_fix.next_lines(item, tmp_path / "env1", log, "", None, False) == ['`include "defs.v"']


def test_environment_causes_do_not_start_a_spec_revision(tmp_path, monkeypatch):
    from experiments.bench.common import runner

    monkeypatch.setattr(runner, "has_external_tb", lambda _item: True)
    scored = lambda cause: {"bench_pass_chosen": False, "bench_pass_any": False, "rep": {"status": "failed"},
                            "candidates": {"c0": {"bench_eval": {"ok": False, "stage": "compile", "cause": cause}}}}
    item = _item(tmp_path)
    assert runner.ext_fix_trigger(item, scored("submission")) is None
    assert runner.ext_fix_trigger(item, scored("grading")) is None
    assert runner.ext_fix_trigger(item, scored("code")) == "external_fail"


def test_port_errors_in_the_design_or_named_in_the_prompt_are_code(tmp_path):
    item = _item(tmp_path)
    cause = lambda log: env_fix.failure_cause(item, {"ok": False}, log, "module t(input a);")
    assert cause("%Error: /x/t.sv:592:6: Instance attempts to connect to 'empty', but it is a variable") == "code"
    assert cause("%Error: /x/t_testbench.sv:9:4: Instance attempts to connect to 'zz', but it is a variable") == "grading"
    assert cause("AttributeError: t contains no child object named DEPTH") == "code"


def test_environment_lines_are_kept_per_problem_and_added_to_the_top_file(tmp_path):
    item = _item(tmp_path)
    top = tmp_path / "t.sv"
    top.write_text("module t;\nendmodule\n")

    def evaluate(_item, files, eval_dir):
        ok = '`include "defs.v"' in files[0].read_text()
        return {"ok": True} if ok else {"ok": False, "cause": "submission", "log_tail": "Define or directive not defined: '`WIDTH'"}

    run = tmp_path / "prob" / "ext2" / "run"
    assert env_fix.graded(item, [top], tmp_path / "ev", run, evaluate, None, False)["ok"]
    assert (tmp_path / "prob" / env_fix.ENV_FILE).read_text().strip() == '`include "defs.v"'


def test_repair_is_skipped_only_for_environment_failures():
    from pipeline.scheduler.run import env_cause

    ext = lambda cause: {"verifier": "ext", "ok": False, "cause": cause}
    assert env_cause({"e1": [], "e2": [ext("grading")]}) == "grading"
    assert env_cause({"e1": [], "e2": [ext("code")]}) is None
    assert env_cause({"e1": [], "e2": [ext("grading"), {"verifier": 0, "ok": False}]}) is None
    assert env_cause({"e1": ["lint"], "e2": [ext("grading")]}) is None
