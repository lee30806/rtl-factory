"""Measured cell timing, arbiter citations, header provenance, section 9 consistency and the two-clock memory the original states."""
import json
import shutil
import subprocess

import pytest

from experiments.bench.common import to_spec as ts
from experiments.bench.common.schema import BenchItem
from pipeline.agents.arbiter import unknown_citations
from pipeline.agents.task import provided_files
from pipeline.emitter.sv import emit
from pipeline.ir.model import Module
from pipeline.validator.checks import errors, validate

needs_sim = pytest.mark.skipif(not shutil.which("iverilog"), reason="iverilog not installed")

CELLS = """module pipe3(input clk, input rst, input enable, input [7:0] a, output reg [7:0] y);
  reg [7:0] s0, s1;
  always @(posedge clk) if (rst) begin s0 <= 0; s1 <= 0; y <= 0; end else if (enable) begin s0 <= a; s1 <= s0; y <= s1; end
endmodule
module iter(input clk, input rst, input start, input [7:0] a, output reg [7:0] y);
  reg [4:0] n; reg busy; reg [7:0] acc;
  always @(posedge clk)
    if (rst) begin n <= 0; busy <= 0; acc <= 0; y <= 0; end
    else if (start) begin n <= 0; busy <= 1; acc <= 0; end
    else if (busy) begin acc <= acc + a; n <= n + 1; if (n == 9) begin busy <= 0; y <= acc + a; end end
endmodule
"""


@needs_sim
def test_provided_cells_come_with_measured_timing(tmp_path):
    cell = tmp_path / "cells.v"
    cell.write_text(CELLS, encoding="utf-8")
    files = provided_files([str(cell)])
    text = files["cells/timing.md"].read_text(encoding="utf-8")
    pipe, iterative = text.split("## pipe3")[1], text.split("## iter")[1].split("## pipe3")[0]
    assert "held at 1: outputs settle after up to 3 rising edges" in pipe and "DEPENDS" in pipe
    assert "1 for 1 cycle(s): outputs settle after up to 11 rising edges" in iterative
    assert "held at 1: no output change" not in iterative and "DEPENDS" in iterative


def test_citations_of_sections_headings_and_id_lists_are_accepted():
    spec = "## 9. Implementation constraints\n\n#### Instances stated in the original\n\n## Appendix A\n\n### Clarifications\n"
    known = {"FR-WIN-01", "FR-POL-01", "Q-12"}
    ok = ["FR-WIN-01", "SPEC section 9 Instances stated in the original", "Clarifications: Required internal names", "FR-WIN-01, FR-POL-01 (window)"]
    assert unknown_citations(ok, known, spec) == []
    assert len(unknown_citations(["FR-WIN-09", "FR-WIN-01, FR-XX-02", "the design"], known, spec)) == 3


def test_only_a_header_cut_from_existing_rtl_is_rewritten_for_missing_ports(tmp_path):
    fixed = BenchItem(benchmark="cvdp", id="x", category="c", top="m", prompt_text="", header_sv="module m(input a); endmodule")
    assert ts.ensure_header(fixed, tmp_path, None, missing=[{"port": "b"}]) is None
    from_rtl = BenchItem.from_dict({**fixed.to_dict(), "header_from_rtl": True})
    assert ts.ensure_header(from_rtl, tmp_path, None) is None          # unchanged until a port is found missing
    written = tmp_path / "header_writer" / "header.sv"
    written.parent.mkdir()
    written.write_text("module m(input a, output b); endmodule", encoding="utf-8")
    ts.ensure_header(from_rtl, tmp_path, None)                          # a resumed run keeps the extended header
    assert from_rtl.header_sv == str(written.resolve())


def test_review_accepts_added_condition_findings(tmp_path):
    (tmp_path / "out").mkdir()
    finding = {"kind": "added_condition", "original": "A read happens when stb and cyc are high", "problem": "SPEC also requires we=0"}
    (tmp_path / ts.REVIEW_OUT).write_text(json.dumps({"findings": [finding]}), encoding="utf-8")
    assert not ts.review_check("A read happens when stb and cyc are high.")(tmp_path)


def _two_clock(crossing):
    write = {"id": "k_w1", "kind": "seq", "domain": "sv", "reads": ["addr", "wd"], "writes": ["mem"], "body": "mem[addr] <= wd;"}
    if crossing:
        write["crossing"] = [{"signal": s, "method": "stated", "quote": "data is latched at the positive edge of strobe"} for s in ("addr", "wd")]
    return {"module": "m", "role": "block_top", "lang": "sv", "params": [], "signals": [],
            "domains": [{"name": "sys", "clock": "pclk", "edge": "pos", "async_to": ["sv"]}, {"name": "sv", "clock": "strobe", "edge": "pos", "async_to": ["sys"]}],
            "ports": [{"name": "addr", "dir": "input", "type": "logic [1:0]", "domain": "sys"}, {"name": "wd", "dir": "input", "type": "logic [7:0]", "domain": "sys"},
                      {"name": "res", "dir": "input", "type": "logic [7:0]", "domain": "sys"}, {"name": "q", "dir": "output", "type": "logic [7:0]", "domain": "sys", "kind": "reg"}],
            "blocks": [{"id": "mem", "kind": "memory", "name": "mem", "word_type": "logic [7:0]", "depth": 4, "impl": "inferred",
                        "ports": [{"name": "w0", "kind": "write", "domain": "sys"}, {"name": "w1", "kind": "write", "domain": "sv"}, {"name": "r0", "kind": "read", "domain": "sys"}]},
                       {"id": "k_w0", "kind": "seq", "domain": "sys", "reads": ["res"], "writes": ["mem"], "body": "mem[0] <= res;"}, write,
                       {"id": "k_r", "kind": "seq", "domain": "sys", "reads": ["mem", "addr"], "writes": ["q"], "body": "q <= mem[addr];"}]}


@pytest.mark.skipif(not shutil.which("verilator"), reason="verilator not installed")
def test_a_stated_two_clock_memory_passes_lint(tmp_path):
    assert not errors(validate(Module(_two_clock(True)), {}))
    assert "lint_off" not in emit(Module(_two_clock(False)), {}).text
    rtl = tmp_path / "m.sv"
    rtl.write_text(emit(Module(_two_clock(True)), {}).text, encoding="utf-8")
    res = subprocess.run(["verilator", "--lint-only", "-Wall", str(rtl)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
