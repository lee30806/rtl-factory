"""Shipped example testbenches, the port trace for SPEC revision, memory initial values and the grader's front end in lint."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from experiments.bench.adapters import cvdp
from experiments.bench.common import ext_fix
from experiments.bench.common.schema import BenchItem, EvalSpec
from pipeline.emitter.sv import emit
from pipeline.ir.model import Module
from pipeline.validator.checks import errors, validate
from pipeline.verify.run import lint

ROOT = Path(__file__).resolve().parents[1]


def test_a_shipped_testbench_is_an_example_not_a_cell(tmp_path):
    rec = {"id": "cvdp_x", "categories": ["cid007"], "prompt": "Optimize the adder.", "track": "agentic", "targets": ["rtl/top.sv"],
           "context": {"verif/adder_tb.sv": "module adder_tb; top dut(.a(1'b0)); endmodule\n", "rtl/lib.sv": "module lib(input logic a); endmodule\n"},
           "files": {"src/.env": "TOPLEVEL = top\n"}}
    item = cvdp.to_item(rec, tmp_path)
    assert [p.rsplit("/", 1)[-1] for p in item.cells] == ["lib.sv"]
    assert "Example testbench shipped with the problem `verif/adder_tb.sv`" in item.prompt_text and "module adder_tb;" in item.prompt_text
    assert not any(p.endswith("adder_tb.sv") for p in item.eval.extra["context_rtl"])


def test_spec_revision_gets_the_port_trace(tmp_path):
    item = BenchItem("cvdp", "x", "cid003", "top", "p", "module top(); endmodule", eval=EvalSpec(kind="cvdp"))
    spec = tmp_path / "spec.md"
    spec.write_text("# SPEC\n")
    result = {"ok": False, "stage": "sim", "diagnosis": "d", "trace": ["10 q=0"]}
    task = ext_fix.make_task(item, "external_fail", spec, "t", "h", {"c0": {"rtl": [], "result": result}}, {})
    assert json.loads(task.inputs["candidates/c0/result.json"])["trace"] == ["10 q=0"]


@pytest.mark.skipif(not (shutil.which("iverilog") and shutil.which("verilator")), reason="simulators are not installed")
def test_lint_reports_code_the_grading_simulator_rejects(tmp_path):
    src = tmp_path / "top.sv"   # Verilator accepts the inside operator; Icarus does not
    src.write_text("module top(input logic [3:0] a, output logic y);\n  assign y = a inside {4'd1, 4'd2};\nendmodule\n")
    result = lint([src], "top")
    assert not result.ok and any(f.tool == "iverilog" for f in result.findings), result.findings


@pytest.mark.skipif(not shutil.which("verilator"), reason="verilator is not installed")
def test_a_memory_can_state_its_initial_value(tmp_path):
    ir = json.loads((ROOT / "tests" / "fixtures" / "py" / "py_ram.ir.json").read_text())
    mem = next(b for b in ir["blocks"] if b["kind"] == "memory")
    mem["init"] = "'0"
    module = Module(ir)
    assert not errors(validate(module, {}))
    text = emit(module, {}).text
    assert f"{mem['name']}[rtlf_i] = '0;" in text
    (tmp_path / f"{ir['module']}.sv").write_text(text)
    result = lint([tmp_path / f"{ir['module']}.sv"], ir["module"])
    assert result.ok, result.findings
