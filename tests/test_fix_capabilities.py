"""Forwarded clock/reset outputs, the port trace of an external failure and the prompt rules that go with them.

The designs here are synthetic; none of them is a benchmark problem.
"""
import copy
import glob
import shutil
import subprocess
from pathlib import Path

import pytest

from experiments.bench.common import dut_trace
from experiments.bench.common.to_spec import BENCH_SPEC_TASK
from pipeline.agents import arbiter, repair
from pipeline.emitter.sv import emit
from pipeline.ir.model import Module
from pipeline.validator.checks import errors, validate

ROOT = Path(__file__).resolve().parents[1]

TICK = {
    "module": "tick_out", "role": "module", "lang": "sv", "params": [],
    "domains": [{"name": "sys", "clock": "osc", "edge": "pos", "reset": {"port": "rst_n", "active": "low", "async": True}}],
    "ports": [{"name": "bus_clk", "dir": "output", "type": "logic", "domain": "sys", "forward": "osc"},
              {"name": "beat", "dir": "output", "type": "logic", "domain": "sys", "kind": "reg", "reset": "1'b0"}],
    "signals": [],
    "blocks": [{"id": "k_beat", "kind": "seq", "domain": "sys", "reads": ["beat"], "writes": ["beat"], "body": "beat <= ~beat;"}],
}


def problems(change=lambda raw: None):
    raw = copy.deepcopy(TICK)
    change(raw)
    return [str(i) for i in errors(validate(Module(raw), {}))]


def test_forwarded_clock_is_valid_and_emitted():
    assert problems() == []
    assert "assign bus_clk = osc;" in emit(Module(copy.deepcopy(TICK)), {}).text


def test_forwarded_reset_is_valid():
    def to_reset(raw):
        raw["ports"][0]["forward"] = "rst_n"
    assert problems(to_reset) == []


def test_forward_must_name_a_clock_or_reset():
    def to_data(raw):
        raw["ports"][0]["forward"] = "beat"
    assert any("must name a clock or reset" in p for p in problems(to_data))


def test_forwarded_output_has_one_driver_and_is_not_read():
    def drive(raw):
        raw["blocks"].append({"id": "k_bus", "kind": "comb", "reads": [], "writes": ["bus_clk"], "body": "bus_clk = 1'b0;"})
    assert any("several drivers" in p for p in problems(drive))

    def read(raw):
        raw["blocks"][0]["reads"].append("bus_clk")
        raw["blocks"][0]["body"] = "beat <= ~beat & bus_clk;"
    assert any("not read in logic" in p for p in problems(read))


DUT = """module delay_line (
  input logic clk,
  input logic [3:0] din,
  output logic [3:0] dout
);
  always_ff @(posedge clk) dout <= din;
endmodule
"""

BENCH = """module tb;
  logic clk = 0; logic [3:0] din = 0; logic [3:0] dout;
  delay_line dut (.clk(clk), .din(din), .dout(dout));
  always #5 clk = ~clk;
  initial begin
    repeat (8) @(negedge clk) din = din + 4'd1;
    $finish;
  end
endmodule
"""


def test_port_names_and_missing_top():
    assert dut_trace.port_names(DUT, "delay_line") == ["clk", "din", "dout"]
    assert dut_trace.instrument(DUT, "other") is None


def test_window_around_time_or_tail():
    lines = [f"{t} a={t}" for t in range(0, 1000, 10)]
    got = dut_trace.window(lines, 500)
    assert got[0] == "200 a=200" and got[-1] == "540 a=540"
    assert dut_trace.window(lines, 10**9) == lines[-dut_trace.BEFORE:]
    assert dut_trace.window(lines, None) == lines[-dut_trace.BEFORE:]


@pytest.mark.skipif(not shutil.which("iverilog"), reason="iverilog is not installed")
def test_trace_records_only_design_ports(tmp_path):
    dut = tmp_path / "delay_line.sv"
    dut.write_text(DUT)
    bench = tmp_path / "tb.sv"
    bench.write_text(BENCH)

    def simulate(item, files, work):
        work.mkdir(parents=True, exist_ok=True)
        subprocess.run(["iverilog", "-g2012", "-o", str(work / "s.vvp"), *map(str, files), str(bench)], check=True)
        run = subprocess.run(["vvp", str(work / "s.vvp")], cwd=work, check=True, capture_output=True, text=True)
        (work / "sim.log").write_text(run.stdout)

    lines = dut_trace.collect(None, [dut], "delay_line", tmp_path / "eval", {}, simulate)
    assert lines and all(set(w.split("=")[0] for w in line.split()[1:]) == {"clk", "din", "dout"} for line in lines)
    assert any("din=8" in line for line in lines)
    assert dut_trace.MARK not in dut.read_text()   # the graded file is untouched


def test_one_line_per_time_step_except_time_zero():
    assert dut_trace.settle(["0 a=1", "0 a=2", "5 a=3", "5 a=4"]) == ["0 a=1", "0 a=2", "5 a=4"]


def test_agents_are_told_reports_can_mislead():
    for prompt in (repair.TASK, arbiter.JUDGE_TASK):
        assert "partial or mislabelled" in prompt and "trace" in prompt
    assert "Named standards with partial tables" in BENCH_SPEC_TASK
