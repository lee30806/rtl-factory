"""PAPER_EVAL_PLAN section 6 harness defect fixes: self-checking TB detection (D6), grading environment defect classification (D7), original ChipVerilog input (D8), token records (D9)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXP_ROOT = (ROOT / "experiments") if (ROOT / "experiments").exists() else (ROOT / "src" / "rtl_factory")
PIPELINE_ROOT = (ROOT / "pipeline") if (ROOT / "pipeline").exists() else (ROOT / "src" / "rtl_factory" / "pipeline")
GOLDEN_ROOT = (ROOT / "tests" / "golden") if (ROOT / "tests" / "golden").exists() else Path("/Users/sjlee/Workspace/Project/rtl-factory/tests/golden")

if (ROOT / "experiments").exists():
    from experiments.bench.adapters import chipverilog as cv  # noqa: E402
    from experiments.bench.adapters import realbench as rb_adapter  # noqa: E402
    from experiments.bench.common.runner import add_usage, dir_usage, task_usage, header_directives  # noqa: E402
    from experiments.bench.common import to_spec as ts  # noqa: E402
    from experiments.bench.common import metrics as bench_metrics  # noqa: E402
    from experiments.bench.common import schema as bench_schema  # noqa: E402
    from experiments.bench.common import modules as bench_modules  # noqa: E402
    from experiments.bench.common import mismatch_trace as mt  # noqa: E402
else:
    from src.rtl_factory.bench.adapters import chipverilog as cv  # noqa: E402
    from src.rtl_factory.bench.adapters import realbench as rb_adapter  # noqa: E402
    from src.rtl_factory.bench.common.runner import add_usage, dir_usage, task_usage, header_directives  # noqa: E402
    from src.rtl_factory.bench.common import to_spec as ts  # noqa: E402
    from src.rtl_factory.bench.common import metrics as bench_metrics  # noqa: E402
    from src.rtl_factory.bench.common import schema as bench_schema  # noqa: E402
    from src.rtl_factory.bench.common import modules as bench_modules  # noqa: E402
    from src.rtl_factory.bench.common import mismatch_trace as mt  # noqa: E402
from pipeline.agents.runner import parse_usage  # noqa: E402

CV_JSONL = ROOT / "build" / "cvdp_datasets" / "cvdp_chipverilog.jsonl"
needs_cv = pytest.mark.skipif(not (CV_JSONL.exists() and (cv.CV_ROOT / "Src").exists()), reason="no ChipVerilog dataset")





def test_grader_defect_only_for_tool_verdicts():
    assert "equivalence tool" in cv.grader_defect({"status": "equivalence_error", "reason": "No SAT model for $mem_v2"})
    assert cv.grader_defect({"status": "reference_fail"})
    for st in ("pass", "compile_fail", "function_fail", "interface_fail", "elaboration_fail"):
        assert cv.grader_defect({"status": st}) == ""                     # failures the candidate must fix go to Repair


def test_scheduler_stops_repair_on_grader_defect():
    """grader_defect of an external grading result is carried on E2 items, and there is a branch stopping before Repair when every failure is a grading defect."""
    src = (PIPELINE_ROOT / "scheduler" / "run.py").read_text(encoding="utf-8")
    assert '"grader_defect": "" if ext_ok else str(ext_r.get("grader_defect") or "")' in src
    i_stop, i_repair = src.index('self.review("GRADER_DEFECT"'), src.index('if st.get(used, 0) >= cap:')
    assert i_stop < i_repair


@needs_cv
def test_chipverilog_raw_prompt_is_paper_description(tmp_path: Path):
    raw = {it.id: it for it in cv.load_chipverilog(CV_JSONL, tmp_path, "raw")}
    conv = {it.id: it for it in cv.load_chipverilog(CV_JSONL, tmp_path, "cvdp")}
    assert len(raw) == 64 and raw.keys() == conv.keys()
    fpu = raw["cvdp_chipverilog_fpu_0004"]
    assert fpu.prompt_text == (cv.CV_ROOT / "Src/double_fpu/des/verilog/fpu_double/description.txt").read_text(encoding="utf-8")
    alu = raw["cvdp_chipverilog_alu_0021"]
    assert alu.prompt_text == (cv.CV_ROOT / "Src/mips_16/des/alu/description.txt").read_text(encoding="utf-8")
    assert any(raw[k].prompt_text != conv[k].prompt_text for k in raw)   # the converted version differs by the added guidance
    with pytest.raises(ValueError):
        cv.load_chipverilog(CV_JSONL, tmp_path, "other")


def test_parse_usage_from_claude_json():
    out = json.dumps({"type": "result", "result": "done", "total_cost_usd": 0.02,
                      "usage": {"input_tokens": 10, "output_tokens": 4, "cache_read_input_tokens": 100,
                                "cache_creation_input_tokens": 50, "service_tier": "standard"}})
    assert parse_usage(out) == {"input_tokens": 10, "output_tokens": 4, "cache_read_input_tokens": 100,
                                "cache_creation_input_tokens": 50, "cost_usd": 0.02}
    assert parse_usage("plain text reply") == {} and parse_usage("{not json") == {}


def test_usage_sums_task_records(tmp_path: Path):
    rec = {"runs": [{"usage": {"input_tokens": 1, "output_tokens": 2}}, {"attempt": 2}, {"usage": {"input_tokens": 3, "output_tokens": 4}}]}
    assert task_usage(rec) == {"input_tokens": 4, "output_tokens": 6, "runs_with_usage": 2}
    for sub in ("run/tasks", "ext1/run/tasks"):
        d = tmp_path / sub
        d.mkdir(parents=True)
        (d / "author.json").write_text(json.dumps(rec), encoding="utf-8")
    (tmp_path / "run" / "tasks" / "broken.json").write_text("{", encoding="utf-8")
    assert dir_usage(tmp_path) == {"input_tokens": 8, "output_tokens": 12, "runs_with_usage": 4}
    assert add_usage({"cost_usd": 0.1}, {"cost_usd": 0.2}, {}) == {"cost_usd": 0.3}


DESC = """Module m is a byte controller.

module m (
    input             clk,
    input             nReset,
    input      [ 3:0] cmd,      // command
           cmd_ack,  // ack
    input             rst
);

Input ports:
    clk: System clock.
    nReset: Asynchronous active-low reset. Resets state immediately.
    cmd[3:0]: Command.
    rst: Synchronous active-high reset.

Output ports:
    cmd_ack: One-cycle acknowledge.
"""


def test_header_from_description_trusts_port_sections():
    """Follow the Output ports section even if ANSI inheritance in the original declaration makes an output port input [3:0] (ChipVerilog i2c_master_bit_ctrl)."""
    hdr, fixed = cv.header_from_description(DESC, "m")
    assert "output cmd_ack" in hdr and "input [ 3:0] cmd" in hdr and hdr.index("clk") < hdr.index("rst")
    assert fixed == ["cmd_ack: declaration input[ 3:0] → section output"]
    nonansi = "module n (a, b, y);\nInput ports:\n    a: x\n    b[7:0]: y\nOutput ports:\n    y[7:0]: z\n"
    assert cv.header_from_description(nonansi, "n") == ("module n (\n    input a,\n    input [7:0] b,\n    output [7:0] y\n);\nendmodule\n", [])
    assert cv.header_from_description("no declaration here", "n")[0] == ""


@needs_cv
def test_chipverilog_rebuilds_only_broken_i2c_headers(tmp_path: Path):
    items = cv.load_chipverilog(CV_JSONL, tmp_path)
    fixed = sorted(it.id for it in items if it.eval.extra.get("header_lessons"))
    assert fixed == ["cvdp_chipverilog_i2c_master_bit_ctrl_0013", "cvdp_chipverilog_i2c_master_byte_ctrl_0014",
                     "cvdp_chipverilog_i2c_master_top_0015"]


def test_reset_traits_follow_port_line_and_multibit_is_not_clock(tmp_path: Path):
    infer_reset_and_clock_traits, port_reset_traits = ts.infer_reset_and_clock_traits, ts.port_reset_traits
    assert port_reset_traits(DESC, "nReset") == ("low", True)
    assert port_reset_traits(DESC, "rst") == ("high", False)
    assert port_reset_traits(DESC, "clk") == (None, None)
    # an "Asynchronous" somewhere in the document does not attach to rst: synchronous if the port description line says so
    assert infer_reset_and_clock_traits(DESC, "clk", "rst")[1:] == ("high", False)


@needs_cv
def test_i2c_domain_reset_is_the_async_one(tmp_path: Path):
    extract_header_l1 = ts.extract_header_l1
    it = next(i for i in cv.load_chipverilog(CV_JSONL, tmp_path / "src") if i.id == "cvdp_chipverilog_i2c_master_bit_ctrl_0013")
    l1, _, notes = extract_header_l1(it, tmp_path / "x")
    assert [(d["clock"], d["reset"]["port"], d["reset"]["active"], d["reset"]["async"]) for d in l1["domains"]] == [("clk", "nReset", "low", True)]
    assert any("several resets" in x for x in notes["lessons"])


def test_header_extracts_without_rejected_cell(tmp_path: Path):
    """If slang rejects only the provided cell (an ANSI output port redeclared as `reg` in the body), extract the header without the cell."""
    cell = tmp_path / "cellx.v"
    cell.write_text("module cellx(input clk, input d, output reg q);\n  reg q;\n  always @(posedge clk) q <= d;\nendmodule\n")
    header = "module t(input clk, input d, output q);\nendmodule\n"
    it = bench_schema.BenchItem("chipverilog", "x", "multi_module", "t", "q follows d on the rising edge of clk.", header,
                                cells=[str(cell)])
    l1, _, notes = ts.extract_header_l1(it, tmp_path / "x")
    assert [p["name"] for p in l1["ports"] if p["name"] != "clk"] == ["d", "q"]
    assert any("without cells" in x and "cellx.v" in x for x in notes["lessons"])


def test_conditional_macros_use_the_active_branch(tmp_path: Path):
    """A macro split by `ifdef takes the value of the enabled branch (e203 config.v: 32 bits, not the commented-out 16-bit branch)."""
    from pipeline.importer.sources import Design, Inputs
    (tmp_path / "cfg.v").write_text("//`define USE16\n/* `define USE16 */\n`define USE32\n"
                                    "`ifdef USE16\n `define W 16\n`elsif USE32\n `define W 32\n`else\n `define W 8\n`endif\n"
                                    "`ifndef USE32\n `define X 1\n`endif\n")
    top = tmp_path / "t.sv"
    top.write_text('`include "cfg.v"\nmodule t(input [`W-1:0] a, output [`W-1:0] y);\n  assign y = a;\nendmodule\n')
    macros = Design(Inputs([top], "t", {}, [tmp_path], {})).macros
    assert macros["W"].value == "32" and "X" not in macros


def test_header_directives_go_to_top_file_end_not_grader(tmp_path: Path):
    """The header's `define is put at the end of the Block Top file by the rtl-factory emission stage, not by the grader (keeps source map line numbers)."""
    BenchItem = bench_schema.BenchItem
    from pipeline.scheduler.run import with_directives
    it = BenchItem("chipverilog", "x", "standalone", "t", "", "`define W 16\n`ifdef A\nmodule t(input [`W:0] a);\nendmodule\n")
    assert header_directives(it) == "`define W 16"
    body = "module t;\nendmodule\n"
    out = with_directives(body, True, "`define W 16")
    assert out.startswith(body.rstrip("\n")) and out.rstrip().endswith("`define W 16")
    assert with_directives(body, False, "`define W 16") == body and with_directives(body, True, "") == body
    src = (EXP_ROOT / "bench" / "adapters" / "chipverilog.py").read_text(encoding="utf-8")
    assert "hdr_defs" not in src                       # the grader does not fix candidates


# --- 6.2 second round of fixes (E1~E6) ---

def test_mixed_timescale_gets_default_without_waiver(tmp_path: Path):
    """If only a cell has `timescale, give that value as default to modules without one to remove TIMESCALEMOD (without a warning exception). E1"""
    import shutil
    from pipeline.verify.run import LINT_ARGS, lint, mixed_timescale
    (tmp_path / "cellx.v").write_text("`timescale 1ns / 100ps\nmodule cellx(input a, output y); assign y = a; endmodule\n")
    (tmp_path / "top.sv").write_text("module top(input a, output y); cellx u(.a(a), .y(y)); endmodule\n")
    files = [tmp_path / "top.sv", tmp_path / "cellx.v"]
    assert mixed_timescale(files) == ("1ns", "100ps") and mixed_timescale(files[:1]) is None
    assert "-Wno-TIMESCALEMOD" not in LINT_ARGS
    if shutil.which("verilator"):
        assert lint(files, "top").ok


@needs_cv
def test_header_gets_cell_includes_when_macros_used(tmp_path: Path):
    """If the header uses macros, put the findable `include of the cell before the header: same ports even when extracted without the cell. E2"""
    extract_header_l1 = ts.extract_header_l1
    it = next(i for i in cv.load_chipverilog(CV_JSONL, tmp_path / "src") if "if_stage" in i.id)
    with_cells = [p["name"] for p in extract_header_l1(it, tmp_path / "a")[0]["ports"]]
    it.cells = []
    assert [p["name"] for p in extract_header_l1(it, tmp_path / "b")[0]["ports"]] == with_cells


def _tree(conns):
    top = {"module": "t", "role": "block_top", "instances": [{"name": "u_a", "module": "a"}, {"name": "u_b", "module": "b"}],
           "connections": conns}
    kids = {m: {"module": m, "role": "module", "ports": [{"name": "i", "dir": "input", "type": "logic"},
                                                          {"name": "o", "dir": "output", "type": "logic"}]} for m in ("a", "b")}
    return top, kids


def test_architect_rejects_instance_with_no_connected_output():
    from pipeline.agents.architect import dangling_instances
    top, kids = _tree([{"from": "self.x", "to": "u_a.i"}, {"from": "u_a.o", "to": "u_b.i"}, {"from": "self.x", "to": "u_b.i"}])
    errs = dangling_instances(top, kids)
    assert len(errs) == 1 and "u_b" in errs[0]                                  # nobody receives u_b's result (E3)
    top["connections"].append({"from": "u_b.o", "to": "self.y"})
    assert dangling_instances(top, kids) == []


def test_stage_budget_must_match_spec_latency(tmp_path: Path):
    """Stage counts are not changed at module boundaries: with a serial connection and a fixed latency in SPEC section 6, the stage_budget sum = latency. E4"""
    from pipeline.agents.architect import CONTRACTS, spec_latency, stage_budget_errors
    spec = tmp_path / "spec.md"
    spec.write_text("# t SPEC\n\n## 6. Timing and performance\n\n- TIM-01 (required) The output changes 3 cycles after the edge that received the input.\n", encoding="utf-8")
    assert spec_latency(spec) == 3
    spec.write_text("# t SPEC\n\n## 6. Timing and performance\n\n- TIM-01 (required) Latency is implementation dependent (not verified).\n", encoding="utf-8")
    assert spec_latency(spec) is None
    top, _ = _tree([{"from": "self.x", "to": "u_a.i"}, {"from": "u_a.o", "to": "u_b.i"}, {"from": "u_b.o", "to": "self.y"}])
    (tmp_path / CONTRACTS).parent.mkdir(parents=True, exist_ok=True)
    assert "stage_budget" in stage_budget_errors(top, tmp_path, 3)[0]
    (tmp_path / CONTRACTS).write_text(json.dumps({"contracts": [], "stage_budget": {"u_a": 2, "u_b": 2}}))
    assert "≠" in stage_budget_errors(top, tmp_path, 3)[0]
    (tmp_path / CONTRACTS).write_text(json.dumps({"contracts": [], "stage_budget": {"u_a": 2, "u_b": 1}}))
    assert stage_budget_errors(top, tmp_path, 3) == [] and stage_budget_errors(top, tmp_path, None) == []


def test_latency_hint_is_a_lower_bound_from_stage_annotations():
    """If the original marks registers Stage-N, give the minimum stage count as a hint, and if section 6 does not fix it or fixes less, require rewriting. Equal or more passes. E5"""
    latency_hint, latency_hint_errors = ts.latency_hint, ts.latency_hint_errors
    prompt = "reg out_0: Stage-0 pipeline copy of the output.\nreg out_1: Stage-1 pipeline copy of the output.\n"
    assert latency_hint(prompt)[0] == 2
    assert latency_hint("source_1, source_2, source_3 feed the pipeline hazard check")[0] is None   # suffixes alone without stage numbers do not decide
    head = "# t SPEC\n\n## 6. Timing and performance\n\n"
    assert latency_hint_errors(head + "- TIM-01 (required) Latency is implementation dependent (not verified).\n", prompt)
    assert latency_hint_errors(head + "- TIM-01 (required) Output 1 cycle after the input.\n", prompt)
    assert latency_hint_errors(head + "- TIM-01 (required) Output 3 cycles after the input.\n", prompt) == []


def test_summary_counts_grader_defect_items():
    summarize = bench_metrics.summarize
    BenchResult = bench_schema.BenchResult
    bad = BenchResult("chipverilog", "a", "s", "a", True, candidates={
        "c0": {"bench_eval": {"ok": False, "status": "equivalence_error", "grader_defect": "x"}},
        "c1": {"bench_eval": {"ok": False, "status": "equivalence_timeout", "grader_defect": "y"}}})
    mixed = BenchResult("chipverilog", "b", "s", "b", True, candidates={
        "c0": {"bench_eval": {"ok": False, "status": "equivalence_error", "grader_defect": "x"}},
        "c1": {"bench_eval": {"ok": False, "status": "function_fail", "grader_defect": ""}}})
    assert summarize([bad, mixed])["counts"]["grader_defect_items"] == 1


def test_clock_reset_from_code_annotations_and_port_lines():
    """Clocks and resets are found first by usage (sensitivity list, header comment, first words of port description); names are the last resort."""
    CLK_RE, RST_RE, clock_reset_evidence = ts.CLK_RE, ts.RST_RE, ts.clock_reset_evidence
    code = "always @(posedge clk or negedge rst_n) begin : P\n if (rst_n == 1'b0) q <= 0; else q <= d; end"
    ev = clock_reset_evidence(["rst_n", "d"], "", [code])               # rst_n is a reset even though the cell's clk is not a top port
    assert ev["resets"] == {"rst_n": {"active": "low", "async": True}} and ev["clocks"] == {}
    ev = clock_reset_evidence(["hclk", "hrst"], "", ["always @(posedge hclk) if (hrst) q <= 0;"])
    assert ev["clocks"] == {"hclk": "pos"} and ev["resets"]["hrst"] == {"active": "high", "async": False}
    # an example sensitivity list without a body is not used since it is unknown which is the reset
    assert clock_reset_evidence(["clk", "rst"], "Use `always @(posedge clk or negedge rst)`). - State", [])["clocks"] == {}
    hdr = "endmodule\n// @clock pclk posedge\n// @reset presetn active-low async\n"
    ev = clock_reset_evidence(["pclk", "presetn"], "", [], hdr)
    assert ev["clocks"] == {"pclk": "pos"} and ev["resets"]["presetn"] == {"active": "low", "async": True}
    prose = ("Inputs:\n    sys_c: System clock.\n    rb: Asynchronous active-low reset.\n"
             "    scl_i: External I2C SCL clock line input.\n    ena: Core enable. Cleared by reset.\n")
    ev = clock_reset_evidence(["sys_c", "rb", "scl_i", "ena"], prose)
    assert set(ev["clocks"]) == {"sys_c"} and set(ev["resets"]) == {"rb"}
    assert all(CLK_RE.search(n) for n in ("pclk", "hclk", "aclk")) and all(RST_RE.search(n) for n in ("presetn", "hresetn"))
    assert not RST_RE.search("preset")                                    # distinguished from value load signals


def test_reset_lesson_matches_final_judgment(tmp_path: Path):
    """If the header comment fixes an asynchronous reset, do not leave a sentence-guess LESSON such as 'decided synchronous'."""
    BenchItem = bench_schema.BenchItem
    extract_header_l1 = ts.extract_header_l1
    hdr = ("module t (input pclk, input presetn, input [7:0] d, output reg [7:0] q);\nendmodule\n"
           "// @clock pclk posedge\n// @reset presetn active-low async\n")
    l1, _, notes = extract_header_l1(BenchItem("cvdp", "t", "cid003", "t", "A register.", hdr), tmp_path)
    assert l1["domains"][0]["reset"] == {"port": "presetn", "active": "low", "async": True}
    resets = [x for x in notes["lessons"] if "presetn" in x]
    assert resets and all("is asynchronous" in x and "is synchronous" not in x for x in resets)


def test_prompt_doc_structure_reset_extraction_and_domain_refine(tmp_path: Path):
    """Without finished RTL, extract clock/reset structure from Markdown document blocks and natural language sentences, and allow the SpecWriter to correct section 2 reset attributes."""
    BenchItem = bench_schema.BenchItem
    extract_header_l1, infer_reset_and_clock_traits = ts.extract_header_l1, ts.infer_reset_and_clock_traits
    from pipeline.agents import spec_writer
    from pipeline.importer import spec_tables
    from pipeline.spec.l1 import block_top_l1
    from pipeline.spec.parse import load as load_spec

    # 1) RealBench Markdown block ("**Reset:`RST`**\n- Type: Asynchronous\n- Active Level: High (`1`)")
    rb_crc = (
        "## Interface\n- CLK (input): Clock.\n- RST (input): The reset signal. When asserted high (1), initializes CRC.\n"
        "## Clock and Reset\n**Clock :`CLK`**\n- Type: Synchronous\n\n**Reset:`RST`**\n- Type: Asynchronous\n- Active Level: High (`1`)\n"
    )
    lessons: list[str] = []
    assert infer_reset_and_clock_traits(rb_crc, "CLK", "RST", lessons=lessons) == ("pos", "high", True)
    assert lessons == []

    # 2) Markdown emphasis ("**asynchronous** reset method") and no contamination from "active low" of unrelated ports
    rb_wb = "This module uses a synchronous design and an **asynchronous** reset method. When `wb_rst_i` is asserted, it resets."
    assert infer_reset_and_clock_traits(rb_wb, "wb_clk_i", "wb_rst_i", lessons=lessons) == ("pos", "high", True)
    rb_sd = "Data start bit is active low.\n**Reset Condition (`rst` High)**:\n**Normal Operation (`rst` Low)**:\n"
    assert infer_reset_and_clock_traits(rb_sd, "sd_clk", "rst")[1] == "high"

    # 3) RTLLM traffic_light / calendar / freq_divbyfrac / LFSR natural language sentences
    tl = "rst_n: Reset signal (active low).\nThe counter is decremented by 1 on every positive edge of the clock or negative edge of the reset signal."
    assert infer_reset_and_clock_traits(tl, "clk", "rst_n", lessons=lessons) == ("pos", "low", True)
    assert infer_reset_and_clock_traits("The active low reset signal rst_n asynchronously initializes the counter.", "clk", "rst_n") == ("pos", "low", True)
    assert lessons == []
    # a behavior description ("if rst is high at the clock edge") does not state synchronous: asynchronous default + LESSON (the ChipVerilog register_file reference is asynchronous)
    assert infer_reset_and_clock_traits("On the rising edge of the clock (clk), if the reset (rst) is high, clear.", "clk", "rst", lessons=lessons) == ("pos", "high", True)
    assert len(lessons) == 1 and "default" in lessons[0]
    lessons.clear()

    # 4) with finished RTL code (including combinational assign), return the code structure as is without injecting a dummy sequential block
    _inject_dummy_seq_if_empty = ts._inject_dummy_seq_if_empty
    comb_rtl = "module comb_m(input clk, input rst, input a, output y);\n  assign y = a;\nendmodule\n"
    (tmp_path / "comb").mkdir(exist_ok=True)
    aug = _inject_dummy_seq_if_empty(comb_rtl, "comb_m", rb_crc, [], {}, {}, tmp_path / "comb")
    assert "always" not in aug.read_text(encoding="utf-8")

    # 5) interface_diff and allow_domain_refine: external ports and parameters fixed but section 2 reset synchrony/polarity changes allowed
    base_spec = GOLDEN_ROOT / "axis_cobs_decode" / "block_spec.md"
    ir = json.loads((GOLDEN_ROOT / "axis_cobs_decode" / "ir" / "axis_cobs_decode.ir.json").read_text())
    head, rest = base_spec.read_text().split("\n## 2.", 1)
    async_md = spec_tables.tables_md(ir).replace("| high | synchronous |", "| high | asynchronous |")
    spec_text = head + "\n" + async_md + rest[rest.index("\n## 5."):].replace("From the clock after `rst`=1 is seen, while `rst`=1", "While `rst`=1")
    p = tmp_path / "refined.md"
    p.write_text(spec_text, encoding="utf-8")
    assert spec_writer.gate(p, ir, allow_domain_refine=False) != []
    assert spec_writer.gate(p, ir, allow_domain_refine=True) == []
    bad_port = tmp_path / "bad_port.md"
    bad_port.write_text(spec_text.replace("| sys | clk |", "| sys | clk2 |", 1), encoding="utf-8")
    assert any(e.startswith("[sections 2-4]") for e in spec_writer.gate(bad_port, ir, allow_domain_refine=True))


def test_internal_pipeline_bugfixes_and_sv_testbench_mode(tmp_path: Path):
    """1) visibility of external cells (cells/) to the Verifier, 2) Arbiter accepts scenario ID (SC-01) and other_verifiers_passed,
    3) Verifier SV testbench (tb_lang='sv') gate and sim_sv E2 execution."""
    import shutil
    from pipeline.agents import arbiter, roles as roles_mod, verifier
    from pipeline.verify.run import sim_sv

    l1 = {
        "module": "crc1",
        "role": "block_top",
        "params": [],
        "domains": [{"name": "sys", "clock": "clk", "edge": "pos", "reset": {"port": "rst", "active": "high", "async": True}}],
        "ports": [
            {"name": "clk", "dir": "input", "type": "logic", "domain": "sys"},
            {"name": "rst", "dir": "input", "type": "logic", "domain": "sys"},
            {"name": "d", "dir": "input", "type": "logic", "domain": "sys"},
            {"name": "q", "dir": "output", "type": "logic", "domain": "sys"},
        ],
    }
    spec = tmp_path / "spec.md"
    spec.write_text(
        "# crc1 SPEC\n\n## 1. Purpose and scope\nA 1-bit flip-flop.\n\n## 2. Clock, reset and power\n"
        "| Domain | Clock port | Edge | Frequency (MHz) | Reset port | Polarity | Sync | Reference domain | Divider |\n|---|---|---|---|---|---|---|---|---|\n"
        "| sys | clk | pos | 100 | rst | high | asynchronous | - | - |\n\n"
        "## 3. Interfaces\n| Port | Direction | Type | Domain | Description |\n|---|---|---|---|---|\n"
        "| clk | input | logic | sys | clock |\n| rst | input | logic | sys | reset |\n| d | input | logic | sys | input |\n| q | output | logic | sys | output |\n\n"
        "## 4. Parameters\nnone\n\n## 5. Functional requirements\n- FR-01 (required) q=0 if rst=1, otherwise q<=d at the rising edge.\n\n"
        "## 6. Timing and performance\n- TIM-01 (required) Output 1 cycle after the input.\n\n## 7. Exceptions and corner cases\nnone\n\n"
        "## 8. Example scenarios\n### SC-01 normal: basic operation\n| cycle | d | q |\n|---|---|---|\n| 1 | 1 | 1 |\n\n"
        "## 9. Implementation constraints\nnone\n\n## 10. Open questions\nnone\n",
        encoding="utf-8",
    )
    # 1) check that the external provided cell (cells/data_mem.v) is included in the Verifier inputs
    ext_cell = tmp_path / "data_mem.v"
    ext_cell.write_text("module data_mem(input clk); endmodule\n", encoding="utf-8")
    vt_py = verifier.make_task("verifier/v0", l1, spec, tb_lang="cocotb", cells=[ext_cell])
    assert "cells/data_mem.v" in vt_py.inputs and "Provided external submodules" in vt_py.text

    # 2) check that the Arbiter also accepts SC-01 (scenario ID) as basis requirement (reqs) and gets test.sv as input
    arb_work = tmp_path / "arb"
    (arb_work / "out").mkdir(parents=True, exist_ok=True)
    (arb_work / "out" / "verdict.json").write_text(
        json.dumps({"verdict": "test_wrong", "reqs": ["SC-01"], "reason": "the clock is driven twice", "proposal": "drive only one clock"}),
        encoding="utf-8",
    )
    assert arbiter.check(spec)(arb_work) == []

    # 3) verify Verifier SV testbench mode (tb_lang='sv') and sim_sv execution
    vt_sv = verifier.make_task("verifier/v0", l1, spec, tb_lang="sv", cells=[ext_cell])
    assert vt_sv.outputs == ["out/test_crc1.sv"] and "cells/data_mem.v" in vt_sv.inputs
    if shutil.which("iverilog") and shutil.which("vvp"):
        sv_work = tmp_path / "sv_v0"
        (sv_work / "out").mkdir(parents=True, exist_ok=True)
        tb_sv = sv_work / "out" / "test_crc1.sv"
        tb_sv.write_text(
            "`timescale 1ns/1ps\n"
            "module test_crc1;\n"
            "  logic clk = 0, rst = 1, d = 0, q;\n"
            "  always #5 clk = ~clk;\n"
            "  crc1 dut(.clk(clk), .rst(rst), .d(d), .q(q));\n"
            "  initial begin\n"
            "    #12; if (q !== 1'b0) begin $display(\"TEST FAILED: [req=FR-01] reset q=%b\", q); $finish; end\n"
            "    @(negedge clk); rst = 0; d = 1;\n"
            "    @(posedge clk); #1; if (q !== 1'b1) begin $display(\"TEST FAILED: [req=SC-01] q=%b\", q); $finish; end\n"
            "    $display(\"TEST PASSED\"); $finish;\n"
            "  end\n"
            "endmodule\n",
            encoding="utf-8",
        )
        assert verifier.check(l1, tb_lang="sv")(sv_work) == []

        good_dut = tmp_path / "crc1_good.sv"
        good_dut.write_text(
            "`timescale 1ns/1ps\nmodule crc1(input logic clk, input logic rst, input logic d, output logic q);\n"
            "  always_ff @(posedge clk or posedge rst) if (rst) q <= 1'b0; else q <= d;\nendmodule\n",
            encoding="utf-8",
        )
        bad_dut = tmp_path / "crc1_bad.sv"
        bad_dut.write_text(
            "`timescale 1ns/1ps\nmodule crc1(input logic clk, input logic rst, input logic d, output logic q);\n"
            "  assign q = 1'b0;\nendmodule\n",
            encoding="utf-8",
        )
        r_ok = sim_sv([good_dut], "crc1", tb_sv, tmp_path / "sim_ok")
        assert r_ok.ok and r_ok.findings == []
        r_fail = sim_sv([bad_dut], "crc1", tb_sv, tmp_path / "sim_fail")
        assert not r_fail.ok and r_fail.findings[0].rule == "AssertionError" and "SC-01" in r_fail.findings[0].message


def test_realbench_cell_module_deduplication(tmp_path: Path):
    """Deduplication check when the same module is in several cell files (rtl/submodules vs tb/) in the RealBench adapter and runner."""
    module_names = bench_modules.module_names

    f1 = tmp_path / "cell1.v"
    f1.write_text("module shared_fifo(input clk); endmodule\n", encoding="utf-8")
    f2 = tmp_path / "cell2.sv"
    f2.write_text("module shared_fifo(input clk); // duplicate\nendmodule\n", encoding="utf-8")
    f3 = tmp_path / "cell3.v"
    f3.write_text("module unique_cell(input clk); endmodule\n", encoding="utf-8")

    raw_cells = [f1, f2, f3]
    seen_mods: set[str] = set()
    deduped = []
    for f in raw_cells:
        mods = module_names(f.read_text(encoding="utf-8"))
        if mods and all(m in seen_mods for m in mods):
            continue
        seen_mods.update(mods)
        deduped.append(f)

    assert deduped == [f1, f3]
    assert seen_mods == {"shared_fifo", "unique_cell"}



def test_architect_gate_rejects_cell_port_names_not_in_cell(tmp_path: Path):
    """If the L1 of a child module with the same name as a provided cell uses ports (including domain clocks) the cell lacks, the Architect gate reports the actual ports
    (RealBench sd_fifo_tx_filler: wclk/rclk of cell sd_tx_fifo written as clk/sd_clk, compile failure)."""
    from pipeline.agents.architect import cell_port_errors, cell_port_names
    cell = tmp_path / "sd_tx_fifo.v"
    cell.write_text("module sd_tx_fifo(input [31:0] d, input wr, input wclk, output full, input rclk, input rst);\nendmodule\n"
                    "module old_style(a, b);\n input a; output b;\nendmodule\n", encoding="utf-8")
    assert cell_port_names(cell) == {"sd_tx_fifo": ["d", "wr", "wclk", "full", "rclk", "rst"], "old_style": ["a", "b"]}
    ir = {"module": "sd_tx_fifo", "params": [], "role": "module",
          "domains": [{"name": "w", "clock": "clk"}, {"name": "r", "clock": "sd_clk"}],
          "ports": [{"name": "d", "dir": "input", "type": "logic [31:0]", "domain": "w"},
                    {"name": "full", "dir": "output", "type": "logic", "domain": "w"}]}
    errs = cell_port_errors({"sd_tx_fifo": ir}, [cell])
    assert len(errs) == 1 and "['clk', 'sd_clk']" in errs[0] and "wclk" in errs[0]
    ir["domains"] = [{"name": "w", "clock": "wclk"}, {"name": "r", "clock": "rclk"}]
    assert cell_port_errors({"sd_tx_fifo": ir}, [cell]) == []
    assert cell_port_errors({"other": ir}, [cell]) == []


def test_mismatch_trace_summary_and_realbench_hint_formats():
    """First mismatch per signal and window around it. x bits of expected values are not compared. Reads both mismatch phrases of RealBench TBs."""
    if (ROOT / "experiments").exists():
        from experiments.bench.adapters.realbench import diagnose
        from experiments.bench.common import mismatch_trace as mt
    else:
        from src.rtl_factory.bench.adapters.realbench import diagnose
        from src.rtl_factory.bench.common import mismatch_trace as mt
    rows = [{"cyc": i, "time": str(10 * i + 5), "ins": {"en": "1", "ack": "1" if i == 3 else "0"},
             "exp": {"cyc_o": "0" if i >= 4 else "1", "dat": "x" * 4},
             "act": {"cyc_o": "1", "dat": "0101"}} for i in range(8)]
    text = mt.summarize(rows, "clk", "official TB")
    assert "- cyc_o: cycle 4 (time 45), expected 0 actual 1, 4 mismatching sample(s)" in text and "dat" not in text.split("\n")[1]
    assert "\ncyc | ack en | cyc_o\n" in text and "\n4 | 0 1 | 0/1*" in text and "\n3 | 1 1 | 1/1" in text
    assert mt.summarize(rows[:4], "clk") == ""
    log = ("Hint: Output 'a' has 3 mismatches. First mismatch occurred at time 25.\n"
           "Hint: Output m_wb_cyc_o: 473 errors, first at time 265\nHint: Output `'signal`' has no mismatches.\n"
           "Hint: Total mismatched samples is 476 out of 900 samples\n")
    bad, total = diagnose(log)
    assert [(b["output"], b["mismatches"], b["first_time"]) for b in bad] == [("a", 3, 25), ("m_wb_cyc_o", 473, 265)]
    assert total == (476, 900)


@pytest.mark.skipif(not __import__("shutil").which("iverilog"), reason="no iverilog")
def test_equivalence_counterexample_shows_async_reset_difference(tmp_path: Path):
    """Counterexample of equivalence-only problems: run reference (asynchronous reset) and candidate (synchronous reset) on the same inputs and find the first mismatch (register_file)."""
    BenchItem, EvalSpec = bench_schema.BenchItem, bench_schema.EvalSpec
    ref = tmp_path / "des" / "r.v"
    ref.parent.mkdir()
    ref.write_text("module r(input clk, input rst, input [3:0] d, output reg [3:0] q);\n"
                   "always @(posedge clk or posedge rst) if (rst) q <= 0; else q <= d;\nendmodule\n", encoding="utf-8")
    header = "module r(input clk, input rst, input [3:0] d, output [3:0] q);\nendmodule\n"
    item = BenchItem("chipverilog", "r", "standalone", "r", "rst is an active-high reset.", header,
                     reference_rtl=[str(ref)], eval=EvalSpec(kind="chipverilog"))
    cand = "module r(input clk, input rst, input [3:0] d, output reg [3:0] q);\nalways @(posedge clk) if (rst) q <= 0; else q <= d;\nendmodule\n"
    text = cv.counterexample(item, cand, tmp_path / "cex")
    assert "- q: cycle 0" in text and "expected 0 actual x" in text
    assert cv.counterexample(item, ref.read_text(), tmp_path / "cex2") == ""


def test_edge_detection_hint_and_micro_timing_rules():
    """Verify that the standard synchronous one-cycle registered pulse hint is generated for edge detection or pulse prompts."""
    if (ROOT / "experiments").exists():
        from experiments.bench.common.to_spec import edge_detection_hint
    else:
        from src.rtl_factory.bench.common.to_spec import edge_detection_hint

    hint = edge_detection_hint("Design a synchronous edge detector that detects positive and negative edges on an input signal. Assert for one clock cycle.")
    assert hint is not None
    assert "edge detection timing" in hint
    assert "one-cycle synchronous registered pulse" in hint
    assert "unnecessary two-stage shift delay" in hint

    # an ordinary module has no hint
    assert edge_detection_hint("Design a 32-bit ALU.") is None


def test_verifier_check_then_update_guideline():
    """Verify that the Check-then-Update sequential circuit verification rule is stated in the Verifier guide and prompt."""
    guide_path = ROOT / "pipeline" / "agents" / "prompts" / "tb_guide.md"
    if not guide_path.exists():
        guide_path = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "prompts" / "tb_guide.md"
    guide_text = guide_path.read_text(encoding="utf-8")
    assert "Check-then-Update" in guide_text
    assert "\"Check-then-Update\"" in guide_text
    assert "Update-then-Check" in guide_text

    verifier_path = ROOT / "pipeline" / "agents" / "verifier.py"
    if not verifier_path.exists():
        verifier_path = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "verifier.py"
    verifier_text = verifier_path.read_text(encoding="utf-8")
    assert "Check-then-Update principle" in verifier_text
    assert "State update order of sequential reference models" in verifier_text
    assert "Check-then-Update violation" in verifier_text


def test_dataset_prompt_spec_discrepancy_resolution_guidelines():
    """Verify that the ChipVerilog default fall-through, CVDP PISO indexing and RealBench modulo wrap-around guidance
    is stated in to_spec.py, ir_guide.md, author.py and repair.py."""
    if (ROOT / "experiments").exists():
        from experiments.bench.common.to_spec import BENCH_SPEC_TASK
    else:
        from src.rtl_factory.bench.common.to_spec import BENCH_SPEC_TASK

    assert "Keep the architectural default branch for disabled/unimplemented opcodes" in BENCH_SPEC_TASK
    assert "Default principle of natural N-bit counter wrap-around (modulo)" in BENCH_SPEC_TASK
    assert "Handling unreferenced phantom ports" in BENCH_SPEC_TASK

    ir_guide = ROOT / "pipeline" / "agents" / "prompts" / "ir_guide.md"
    if not ir_guide.exists():
        ir_guide = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "prompts" / "ir_guide.md"
    ir_text = ir_guide.read_text(encoding="utf-8")
    assert "PISO (parallel-in serial-out) shift register slice offset" in ir_text
    assert "tmp[(W-1) - k]" in ir_text
    assert "Natural wrap-around of N-bit counters (modulo)" in ir_text

    author = ROOT / "pipeline" / "agents" / "author.py"
    if not author.exists():
        author = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "author.py"
    author_text = author.read_text(encoding="utf-8")
    assert "Follow PISO shift register indexing" in author_text
    assert "Follow natural N-bit counter wrap-around (modulo)" in author_text

    repair = ROOT / "pipeline" / "agents" / "repair.py"
    if not repair.exists():
        repair = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "repair.py"
    repair_text = repair.read_text(encoding="utf-8")
    assert "Fixing PISO slicing, counter wrap and unimplemented-branch errors" in repair_text


def test_co_verify_and_external_tb_priority_guidelines():
    """The Arbiter guide states the external TB top priority (Priority 1) instruction,
    and scheduler.run.Run and runner support the co_verify option by default."""
    arbiter_path = ROOT / "pipeline" / "agents" / "arbiter.py"
    if not arbiter_path.exists():
        arbiter_path = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "arbiter.py"
    arbiter_text = arbiter_path.read_text(encoding="utf-8")
    assert "the external testbench is the official grading reference (Ground Truth) and has top priority (Priority 1)" in arbiter_text
    assert "external_tb.ok == true" in arbiter_text
    assert "external_tb.ok == false" in arbiter_text
    assert "must judge `test_wrong`" in arbiter_text
    assert "must judge `rtl_wrong`" in arbiter_text

    scheduler_path = ROOT / "pipeline" / "scheduler" / "run.py"
    if not scheduler_path.exists():
        scheduler_path = ROOT / "src" / "rtl_factory" / "pipeline" / "scheduler" / "run.py"
    scheduler_text = scheduler_path.read_text(encoding="utf-8")
    assert "co_verify: bool = True" in scheduler_text
    assert "CO_VERIFY_PASS" in scheduler_text
    assert "co_verify_ext_pass" in scheduler_text


def test_no_web_search_and_spec_first_guidelines():
    """Verify that all agents apply the WebSearch/WebFetch ban and the SPEC-first principle."""
    runner_path = ROOT / "pipeline" / "agents" / "runner.py"
    if not runner_path.exists():
        runner_path = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "runner.py"
    runner_text = runner_path.read_text(encoding="utf-8")
    assert "Web search (WebSearch, search_web) and external URL access (WebFetch) are strictly forbidden" in runner_text
    assert "SPEC-First principle" in runner_text

    claude_json = ROOT / "config" / "agents" / "agents.claude.json"
    if not claude_json.exists():
        claude_json = ROOT / "src" / "rtl_factory" / "config" / "agents" / "agents.claude.json"
    claude_data = json.loads(claude_json.read_text(encoding="utf-8"))
    for ag in claude_data["agents"]:
        assert "--disallowed-tools" in ag["command"]
        idx = ag["command"].index("--disallowed-tools")
        assert "WebSearch WebFetch" in ag["command"][idx + 1]

    for role_file in ("repair.py", "author.py", "verifier.py", "arbiter.py", "architect.py", "spec_writer.py"):
        p = ROOT / "pipeline" / "agents" / role_file
        if not p.exists():
            p = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / role_file
        txt = p.read_text(encoding="utf-8")
        assert "NO WebSearch / NO WebFetch" in txt or "Web search and external reverse engineering are absolutely forbidden" in txt
        assert "SPEC-First" in txt

    guide_path = ROOT / "pipeline" / "agents" / "prompts" / "ir_guide.md"
    if not guide_path.exists():
        guide_path = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "prompts" / "ir_guide.md"
    guide_text = guide_path.read_text(encoding="utf-8")
    assert "Unused input ports (preserving L1 and avoiding UNUSEDSIGNAL warnings)" in guide_text
    assert "unused_sink" in guide_text


def test_temporary_scratch_files_auto_cleanup_on_success():
    """Even with leftover temporary files after the agent passes check, they are cleaned up automatically and judged success."""
    to_spec_p = ROOT / "experiments" / "bench" / "common" / "to_spec.py"
    if not to_spec_p.exists():
        to_spec_p = ROOT / "src" / "rtl_factory" / "bench" / "common" / "to_spec.py"
    to_spec_text = to_spec_p.read_text(encoding="utf-8")
    assert "Strictly keep the write scope and clean up temporary files" in to_spec_text

    task_p = ROOT / "pipeline" / "agents" / "task.py"
    if not task_p.exists():
        task_p = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "task.py"
    task_text = task_p.read_text(encoding="utf-8")
    assert "critical_stray = [v for v in stray if not v.startswith(\"added: \")]" in task_text
    assert "p.unlink(missing_ok=True)" in task_text


def test_spec_priority_over_schema_and_dynamic_reset():
    """SPEC-first principle (SPEC requirements over Schema/Lint) and probe V3 allowing dynamic reset."""
    for role_file in ("repair.py", "author.py", "verifier.py", "arbiter.py", "architect.py", "spec_writer.py"):
        p = ROOT / "pipeline" / "agents" / role_file
        if not p.exists():
            p = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / role_file
        txt = p.read_text(encoding="utf-8")
        assert "SPEC requirements take top priority" in txt
        assert "SPEC-First vs Schema/Lint Constraints" in txt

    guide_path = ROOT / "pipeline" / "agents" / "prompts" / "ir_guide.md"
    if not guide_path.exists():
        guide_path = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / "prompts" / "ir_guide.md"
    guide_text = guide_path.read_text(encoding="utf-8")
    assert "Dynamic resets and SPEC priority over the schema" in guide_text

    to_spec_p = ROOT / "experiments" / "bench" / "common" / "to_spec.py"
    if not to_spec_p.exists():
        to_spec_p = ROOT / "src" / "rtl_factory" / "bench" / "common" / "to_spec.py"
    to_spec_text = to_spec_p.read_text(encoding="utf-8")
    assert "SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints):" in to_spec_text

    # check that probe.py checks reset with a wire instead of localparam so dynamic ternary reset expressions pass
    probe_p = ROOT / "pipeline" / "validator" / "probe.py"
    if not probe_p.exists():
        probe_p = ROOT / "src" / "rtl_factory" / "pipeline" / "validator" / "probe.py"
    probe_text = probe_p.read_text(encoding="utf-8")
    assert "wire {s.type} __rst_{s.name} = ({s.reset});" in probe_text

    # check that pysim.supported() returns a skip reason instead of crashing with FragError on a lang: py module with a dynamic reset expression (non-literal reset)
    from pipeline.ir.model import Module
    from pipeline.ir.pysim import supported
    dyn_py_ir = {
        "module": "dyn_rst_m",
        "role": "module",
        "lang": "py",
        "params": [],
        "domains": [{"name": "clk_d", "clock": "clk", "reset": {"port": "rst", "active": "high", "async": True}}],
        "ports": [
            {"name": "except_prefix", "dir": "input", "type": "logic", "domain": "clk_d"},
            {"name": "q", "dir": "output", "type": "logic [29:0]", "domain": "clk_d", "kind": "reg",
             "reset": "(except_prefix ? 30'h3c00_003f : 30'h0000_003f)"}
        ],
        "signals": [],
        "blocks": [{"id": "b_seq", "kind": "seq", "domain": "clk_d", "reads": [], "writes": ["q"], "body": "q = q + 1"}]
    }
    m = Module(dyn_py_ir)
    why = supported(m, {"dyn_rst_m": m})
    assert why is not None and "cannot read the constant" in why


def test_zero_leakage_isolation_and_log_sanitization(tmp_path: Path):
    """Masking reference RTL and host dataset paths, blocking raw equivalence.log, larger mismatch_trace MAX_INPUTS, Zero-Leakage instructions."""
    if (ROOT / "experiments").exists():
        from experiments.bench.common import ext_fix as ef
    else:
        from src.rtl_factory.bench.common import ext_fix as ef

    BenchItem = bench_schema.BenchItem
    ref_path = "/Users/sjlee/Workspace/Project/pymtl/build/datasets/ChipVerilog/Des/or1200/or1200_genpc/or1200_genpc.v"
    item = BenchItem("chipverilog", "or1200_genpc", "standalone", "or1200_genpc", "prompt", "module or1200_genpc(); endmodule",
                     reference_rtl=[ref_path])

    # 1) sanitize_log_text masks the reference RTL path and dataset path with <REDACTED_REF>
    raw_log = f"3. Executing Verilog-2005 frontend: {ref_path}\nParsing /opt/build/datasets/RealBench/aes/rtl/aes.v"
    clean_log = ef.sanitize_log_text(raw_log, item)
    assert ref_path not in clean_log
    assert "or1200_genpc.v" not in clean_log
    assert "/datasets/RealBench" not in clean_log
    assert "<REDACTED_REF>" in clean_log

    # 2) make_task passes what failed, without paths of the reference
    spec_f = tmp_path / "spec.md"
    spec_f.write_text("# or1200_genpc SPEC\n", encoding="utf-8")
    cands = {"c0": {"rtl": [], "result": {"ok": False, "stage": "sim", "diagnosis": f"fail at {ref_path}"}}}
    task = ef.make_task(item, "external_fail", spec_f, "tables", "module or1200_genpc(); endmodule", cands, {})
    assert ref_path not in str(task.inputs["candidates/c0/result.json"])
    assert not any(k == "tb" or k.endswith(".log") for k in task.inputs)

    # 3) mismatch_trace.MAX_INPUTS >= 32 (prevents control signals being cut off in modules with 16 or more inputs)
    assert mt.MAX_INPUTS >= 32

    # 4) all agents and ext_fix, to_spec state the Zero-Leakage Isolation rule
    assert "Zero-Leakage Isolation" in ef.TASK
    assert "Zero-Leakage Isolation" in ts.BENCH_SPEC_TASK
    for role_file in ("repair.py", "author.py", "verifier.py", "arbiter.py", "architect.py", "spec_writer.py"):
        p = ROOT / "pipeline" / "agents" / role_file
        if not p.exists():
            p = ROOT / "src" / "rtl_factory" / "pipeline" / "agents" / role_file
        assert "Zero-Leakage Isolation" in p.read_text(encoding="utf-8")









def test_ppa_synthesis_timeout_is_a_result_not_a_crash(tmp_path, monkeypatch):
    import subprocess

    from experiments.bench.common import runner

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(runner.shutil, "which", lambda _: "/usr/bin/yosys")
    monkeypatch.setattr(runner.subprocess, "run", slow)
    assert runner.evaluate_ppa([tmp_path / "a.sv"], "a", tmp_path / "ppa")["synth_ok"] is False


def test_cell_port_names_keeps_names_containing_type_like_prefixes(tmp_path):
    from pipeline.agents.architect import cell_port_names

    cell = tmp_path / "m.v"
    cell.write_text("module m(input branch_taken, input wire start_tx_fifo, input register_in, output reg [1:0] sig_trap,\n"
                    "         input state_t st, input cnt_t);\nendmodule\n")
    assert cell_port_names(cell)["m"] == ["branch_taken", "start_tx_fifo", "register_in", "sig_trap", "st", "cnt_t"]


def test_ext_fix_stops_when_grader_cannot_decide():
    """Equivalence check timeout and reference compile failure give no basis to fix, so do not revise. Tool verdict errors (equivalence_error) and a single timeout continue."""
    from experiments.bench.common import runner
    from experiments.bench.common.schema import BenchItem

    item = BenchItem(benchmark="cvdp", id="x", category="c", top="x", prompt_text="p", header_sv="")
    runner_has_tb = runner.has_external_tb
    runner.has_external_tb = lambda _item: True
    try:
        def scored(**ev):
            return {"bench_pass_chosen": False, "bench_pass_any": False, "rep": {"status": "failed"},
                    "candidates": {"c0": {"bench_eval": {"ok": False, **ev}}}}
        assert runner.ext_fix_trigger(item, scored(stage="sim", status="equivalence_timeout")) is None
        assert runner.ext_fix_trigger(item, scored(stage="sim", status="reference_fail")) is None
        assert runner.ext_fix_trigger(item, scored(stage="sim", status="equivalence_error")) == "external_fail"
        assert runner.ext_fix_trigger(item, scored(stage="sim_timeout")) == "external_fail"
        assert runner.sim_timed_out(scored(stage="sim_timeout")) and not runner.sim_timed_out(scored(stage="sim"))
    finally:
        runner.has_external_tb = runner_has_tb


def test_table_ports_missing_from_header_are_added_only_for_the_top_table():
    """Ports only in the Block Top table of the original are added to the header; names dropped by a child module table or header ifdef are not."""
    from experiments.bench.common.to_spec import add_table_ports

    header = "module t (\n    input clk,\n    input [7:0] a,\n    output y\n);\nendmodule\n"
    table = lambda rows: "| Port Type | Width | Name | Description |\n| --- | --- | --- | --- |\n" + "".join(
        f"| {d} | {w} | {n} | x |\n" for d, w, n in rows)
    top = [("Input", "1", "clk"), ("Input", "8", "a"), ("Output", "1", "y"), ("Output", "16", "en_reg")]
    lessons: list[str] = []
    out = add_table_ports(header, header, table(top + [("Output", "1", "extra")] * 0 + [("Input", "1", "clk")]), "t", lessons)
    assert "output [15:0] en_reg\n);" in out and "output y,\n" in out and "en_reg" in lessons[0]
    sub = [("Input", "1", "clk"), ("Output", "1", "s1"), ("Output", "1", "s2")]
    assert add_table_ports(header, header, table(sub), "t", []) == header
    assert add_table_ports(header, header + "// en_reg", table(top + [("Input", "1", "clk")]), "t", []) == header


def test_lint_only_repairs_have_their_own_budget():
    """A Repair made before any test ran must not use up the Repair of a test failure."""
    src = (ROOT / "pipeline" / "scheduler" / "run.py").read_text(encoding="utf-8")
    assert '("repairs", limit) if failed else ("lint_repairs", self.roles.limits.get("lint_repair_per_candidate", 2))' in src
    assert "st[used] = st.get(used, 0) + 1" in src and 'st["repairs"] -= 1' not in src


def test_register_name_numbers_alone_do_not_force_a_latency():
    prompt = "A fixed-latency pipeline with regs product_1, product_2, product_7."
    assert ts.latency_hint(prompt)[0] == 7
    assert ts.latency_hint_errors("# t SPEC\n\n## 6. Timing and performance\n\n- TIM-01 (required) Output 3 cycles after the input.\n", prompt) == []


def test_parameter_default_derived_from_other_parameters_is_kept(tmp_path: Path):
    from experiments.bench.common.schema import BenchItem

    item = BenchItem(benchmark="x", id="x", category="", top="m", prompt_text="p", reference_rtl=[],
                     header_sv="module m #(parameter A = 16, parameter B = 16, parameter C = A + B) (input [A-1:0] a, input [B-1:0] b, output [C-1:0] y);\nendmodule\n")
    top, _, _ = ts.extract_header_l1(item, tmp_path / "l1")
    assert {p["name"]: p["default"] for p in top["params"]} == {"A": "16", "B": "16", "C": "A + B"}


def test_cvdp_hookup_picks_the_file_to_write_and_localizes_container_paths(tmp_path: Path):
    from experiments.bench.adapters import cvdp

    assert cvdp.rtl_targets(["docs/spec.md", "rtl/pulse.v"]) == ["rtl/pulse.v"]
    sources = ["rtl/wrap.v", "rtl/core.v"]
    assert cvdp.design_top("wrap", ["rtl/core.v"], sources) == "core"          # the test runs a provided wrapper
    assert cvdp.design_top("core", ["rtl/core.v"], sources) == "core"
    assert cvdp.design_top("wrap", ["rtl/wrap.v"], sources) == "wrap"
    f = tmp_path / "t.py"
    f.write_text('a = load("/src/code.txt")\n`include "/code/rtl/d.vh"\n# see docs/src/x\n')
    cvdp.localize_paths([f], tmp_path)
    assert f.read_text() == f'a = load("{tmp_path}/src/code.txt")\n`include "{tmp_path}/rtl/d.vh"\n# see docs/src/x\n'


def test_provided_files_add_the_headers_the_cells_depend_on(tmp_path: Path):
    from pipeline.agents.task import STUB_DIR, provided_files

    (tmp_path / "inc").mkdir()
    (tmp_path / "cell.v").write_text('`include "cfg.v"\nmodule cell_a(input [`W-1:0] a);\nendmodule\n')
    (tmp_path / "inc" / "cfg.v").write_text("`define BASE 8\n")
    (tmp_path / "inc" / "global.vh").write_text("`define W 8\n")
    (tmp_path / "inc" / "unrelated.vh").write_text("`define Z 1\n")
    (tmp_path / "inc" / "tb.v").write_text("`define W 9\nmodule tb; endmodule\n")
    got = provided_files([tmp_path / "cell.v", *STUB_DIR.glob("*.sv")], [tmp_path / "inc"])
    assert set(got) == {"cells/cell.v", "cells/cfg.v", "cells/global.vh"}
    assert provided_files(list(STUB_DIR.glob("*.sv"))) == {}


def test_round_badness_orders_rounds_by_closeness_to_passing():
    from experiments.bench.common.runner import round_badness

    def scored(**e):
        return {"candidates": {"c0": {"bench_eval": {"ok": False, **e}}}}
    order = [scored(ok=True), scored(stage="sim", mismatches=2), scored(stage="sim", failed_tests=["a", "b", "c"]),
             scored(stage="sim"), scored(stage="compile"), scored()]
    assert [round_badness(x) for x in order] == sorted(round_badness(x) for x in order)
    assert len({round_badness(x) for x in order}) == len(order)


def test_architect_failure_gives_one_round_with_its_reasons():
    from experiments.bench.common.runner import rejection_feedback

    scored = {"rep": {"candidates": {}, "review": [{"code": "ARCHITECT_FAILED", "message": "the Architect could not build the module tree: [V5] x"}]}}
    assert rejection_feedback(scored)["failures"] == ["the Architect could not build the module tree: [V5] x"]


def test_counterexample_compiles_provided_submodules(tmp_path: Path):
    from experiments.bench.adapters import chipverilog
    from experiments.bench.common.schema import BenchItem, EvalSpec

    (tmp_path / "cell.v").write_text("module inv(input a, output y);\n  assign y = ~a;\nendmodule\n")
    (tmp_path / "ref.v").write_text("module top(input a, output y);\n  inv u(.a(a), .y(y));\nendmodule\n")
    item = BenchItem(benchmark="chipverilog", id="t", category="", top="top", prompt_text="", header_sv="module top(input a, output y);\nendmodule\n",
                     reference_rtl=[str(tmp_path / "ref.v")], cells=[str(tmp_path / "cell.v")], eval=EvalSpec(kind="chipverilog"))
    assert "y" in chipverilog.counterexample(item, "module top(input a, output y);\n  assign y = a;\nendmodule\n", tmp_path / "cex")


def test_control_names_with_clk_are_not_clocks_and_a_named_edge_is():
    assert ts.CTRL_SUFFIX_RE.search("clk_gate_en") and ts.CTRL_SUFFIX_RE.search("baud_clk_tick")
    assert not ts.CTRL_SUFFIX_RE.search("clk_i") and not ts.CTRL_SUFFIX_RE.search("sd_clk_i_pad")
    ev = ts.clock_reset_evidence(["history_valid", "sram_valid"], "Updates on every gated rising edge of the `history_valid` clock.\n"
                                      "At positive edge of `sram_valid`, data is latched.")
    assert ev["clocks"] == {"history_valid": "pos"}


def test_header_keeps_a_parameter_defined_from_others():
    text = "`NBW_MULT = DATA_WIDTH + COEFF_WIDTH` and `DEPTH = 8`"
    flat = ts.flattened_parameters(text, {"DATA_WIDTH": "16", "COEFF_WIDTH": "16", "NBW_MULT": "32", "DEPTH": "16"})
    assert flat == [("NBW_MULT", "DATA_WIDTH + COEFF_WIDTH")]
    # a formula that does not give the header number is not followed
    assert not ts.flattened_parameters(text, {"DATA_WIDTH": "8", "COEFF_WIDTH": "16", "NBW_MULT": "32"})


def test_provided_cells_of_submodules_are_kept_as_external_modules(tmp_path):
    cell = tmp_path / "inv.sv"
    cell.write_text("module inv(input logic a, output logic y);\n  assign y = ~a;\nendmodule\n", encoding="utf-8")
    from pipeline.scheduler.run import Run
    sched = Run.__new__(Run)
    sched.cells, sched.inc_args = [cell], []
    children = sched.add_cells({"module": "top"}, {"wrap": {"module": "wrap", "role": "module"}})
    assert children["inv"]["role"] == "external" and children["inv"]["rtl_files"] == [str(cell.resolve())]
    assert [p["name"] for p in children["inv"]["ports"]] == ["a", "y"]


def test_both_clock_edges_named_in_the_text_are_both_used():
    text = "One pulse on the positive edge of clk, another on the negative edge of clk."
    assert ts.edges_named(text, "clk") == {"pos", "neg"}
    assert ts.infer_reset_and_clock_traits(text, "clk", None)[0] == "both"
    assert ts.edges_named("Registers update on the rising edge of clk.", "clk") == {"pos"}
    spec = "## 2. Clocks\n| sys | clk | falling |\n## 5. Functional\n- REQ-01 A on the rising edge of clk, B on the falling edge of clk.\n"
    assert ts.clock_table_errors(spec) and not ts.clock_table_errors(spec.replace("falling |", "falling |\n| p | clk | rising |", 1))


def test_review_findings_must_quote_the_original(tmp_path):
    (tmp_path / "out").mkdir()
    check = ts.review_check("The counter wraps at 7.")
    f = tmp_path / ts.REVIEW_OUT
    f.write_text(json.dumps({"findings": [{"kind": "missing", "original": "wraps at 7", "problem": "no wrap"}]}))
    assert check(tmp_path) == []
    f.write_text(json.dumps({"findings": [{"kind": "missing", "original": "wraps at 9", "problem": "no wrap"}]}))
    assert check(tmp_path)


def test_review_reports_a_required_port_the_header_lacks(tmp_path):
    prompt = "Add the output `store_count` to the module."
    (tmp_path / "out").mkdir()
    finding = {"kind": "port", "port": "store_count", "original": "Add the output `store_count` to the module.", "problem": "not in header"}
    (tmp_path / ts.REVIEW_OUT).write_text(json.dumps({"findings": [finding]}), encoding="utf-8")
    assert not ts.review_check(prompt)(tmp_path)
    assert ts.missing_ports([finding], "module m(input logic a);") and not ts.missing_ports([finding], "module m(output store_count);")
    (tmp_path / ts.REVIEW_OUT).write_text(json.dumps({"findings": [dict(finding, port="made_up")]}), encoding="utf-8")
    assert ts.review_check(prompt)(tmp_path)
    (tmp_path / "out" / "header.sv").write_text("module m(input logic a); endmodule\n", encoding="utf-8")
    assert any("store_count" in e for e in ts.header_check("m", prompt, ["store_count"])(tmp_path))


def test_equivalence_timeout_is_refuted_only_by_a_real_mismatch(tmp_path, monkeypatch):
    verdict = {"ok": False, "kind": "chipverilog", "status": "equivalence_timeout", "stage": "tool_error", "grader_defect": "timeout"}
    monkeypatch.setattr(cv, "counterexample", lambda *a: "")
    assert cv.refute(None, "", tmp_path, verdict) == verdict
    monkeypatch.setattr(cv, "counterexample", lambda *a: "y: cycle 3, expected 1 actual 0")
    out = cv.refute(None, "", tmp_path, verdict)
    assert out["status"] == "function_fail" and not out["ok"] and not out["grader_defect"] and "cycle 3" in out["diagnosis"]


def test_internal_signals_are_traced_through_submodules_nearest_first():
    code = ("module sub (\n  input logic clk,\n  input logic [3:0] a,\n  output logic [3:0] q\n);\n  logic [3:0] stage;\n"
            "  always_ff @(posedge clk) begin\n    stage <= a;\n    q <= stage;\n  end\nendmodule\n"
            "module m (\n  input logic clk,\n  input logic [3:0] d,\n  output logic [3:0] y\n);\n  logic [3:0] mid;\n  logic unused_cnt;\n  logic [7:0] mem [4];\n"
            "  sub u_s (.clk(clk), .a(d), .q(mid));\n  assign y = mid;\nendmodule\n")
    names, deps = rb_adapter.signal_graph([code], "m")
    assert names == ["mid", "unused_cnt", "u_s.stage", "u_s.q"]
    assert rb_adapter.nearest(["y"], names, deps) == ["mid", "u_s.q", "u_s.stage", "unused_cnt"]
