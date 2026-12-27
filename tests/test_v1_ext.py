"""Extension of items excluded from v1 (2026-10-19): falling-edge domains, inout pads (executor tristate, simultaneous drive conflict), function/task, SVA.
Parts without simulation (Validator, Emitter, translator, executor, SPEC tables)."""
import copy
import json

import pytest

from pipeline.ir.model import Module
from pipeline.ir.pysim import schedule
from pipeline.tb.gen import harness_config
from pipeline.validator.checks import errors, validate
from test_pipeline import ROOT

NE = ROOT / "tests" / "fixtures" / "negedge"


def _ne(name="ported/ne_top"):
    return json.loads((NE / f"{name}.ir.json").read_text())


def _msgs(raw, lib=None):
    m = Module(raw)
    return [str(i) for i in errors(validate(m, {n: Module(r) for n, r in (lib or {}).items()}))]


# ---------------------------------------------------------------- falling-edge domains
def test_neg_domain_fixture_passes_and_harness_marks_neg_edge():
    for name in ("ported/ne_top", "ne_top_py"):
        assert _msgs(_ne(name)) == []
    cfg = harness_config(Module(_ne()))
    assert cfg["neg_edge"] == ["clk_neg"]
    assert "neg_edge" not in harness_config(Module(json.loads((ROOT / "tests/fixtures/multiclock/mc_top.ir.json").read_text())))


def test_neg_domain_relation_errors():
    raw = _ne()
    raw["domains"][1]["sync_to"]["div"] = 2   # division relations only between rising edges
    assert any("a division relation is only used between rising edge domains" in e for e in _msgs(raw))
    raw = _ne()
    raw["domains"][1]["reset"]["synchronize"] = True
    assert any("reset.synchronize is used only in rising edge domains" in e for e in _msgs(raw))


def test_neg_domain_rejects_cells_and_edge_mismatch_in_domain_map():
    raw = _ne()
    raw["signals"].append({"name": "x_s", "kind": "wire", "type": "logic"})
    raw["blocks"].append({"id": "s_x", "kind": "cdc_sync", "src": "m_ready", "src_domain": None, "dst": "x_s",
                          "dst_domain": "clk_neg", "style": "2ff"})
    assert any("synchronizer cells go only between rising edge domains" in e for e in _msgs(raw))
    child = _ne()
    parent = {"module": "p", "role": "module", "params": [],
              "domains": [{"name": "sys", "clock": "clk", "edge": "pos", "reset": {"port": "rst_n", "active": "low", "async": True}}],
              "ports": [], "instances": [{"name": "u", "module": "ne_top", "domain_map": {"clk": "sys", "clk_neg": "sys"}}]}
    assert any("with a different edge" in e for e in _msgs(parent, {"ne_top": child}))


def test_schedule_neg_domain_on_falling_edge():
    ev = schedule({"a": 10, "b": 10}, 30, falling={"b"})
    assert ev == [(0, {"a"}), (5, {"b"}), (10, {"a"}), (15, {"b"}), (20, {"a"}), (25, {"b"}), (30, {"a"})]


# ---------------------------------------------------------------- inout pads: executor tristate
INOUT = ROOT / "tests" / "fixtures" / "port" / "inout" / "ported"


def _py_lib(top: str):
    """Python fragment version of the inout Block Top and child module (the executor runs only lang: py modules)."""
    lib = {n: json.loads((INOUT / f"{n}.ir.json").read_text()) for n in ("od_ctrl", "od_top", "pp_core", "pp_top")}
    bodies = {"od_ctrl": "shift = cat(shift[6:0], sda_i)\nsda_oe = shift[3] ^ shift[0]",
              "pp_core": "q = pad_i\npad_oe = ~pad_oe\npad_o = pad_o + 1"}
    for n, body in bodies.items():
        lib[n]["lang"] = "py"
        blk = lib[n]["blocks"][0]
        blk["body"] = body
        del blk["reads"], blk["writes"]
    child = "od_ctrl" if top == "od_top" else "pp_core"
    return {n: Module(lib[n]) for n in (child, top)}


def test_pysim_runs_tristate_with_pad_model():
    from pipeline.ir.pysim import PySim
    lib = _py_lib("pp_top")
    sim = PySim(lib["pp_top"], lib)
    assert set(sim.inputs()) == {"rst_n", "pad_pad_o", "pad_pad_oe"} and set(sim.outputs()) == {"q", "pad_pad_val"}
    sim.set({"rst_n": 0, "pad_pad_oe": 0})
    sim.step()
    sim.settle()
    assert sim.val["pad_pad_val"] == 0xF                       # nobody drives: pull-up
    sim.set({"pad_pad_o": 0x5, "pad_pad_oe": 1})
    sim.settle()
    assert sim.val["pad_pad_val"] == 0x5 and sim.val["pad_i"] == 0x5   # outside device drives
    sim.set({"rst_n": 1, "pad_pad_oe": 0})
    sim.step()                                                  # the block outputs pad_oe=1, pad_o=1
    assert sim.val["u_core.pad_oe"] == 1 and sim.val["pad_pad_val"] == 0x1
    sim.set({"pad_pad_o": 0x8, "pad_pad_oe": 1})
    sim.settle()
    assert sim.val["pad_pad_val"] == 0x1                        # block drive wins (weak outside drive)
    od = _py_lib("od_top")
    sim = PySim(od["od_top"], od)
    sim.set({"rst_n": 0, "sda_pad_oe": 0})
    sim.step()
    sim.settle()
    assert sim.val["sda_pad_val"] == 1                          # open-drain: pull-up when released


# ---------------------------------------------------------------- function/task
V1X = ROOT / "tests" / "fixtures" / "v1ext"


def _fn(name="fn_mod"):
    return json.loads((V1X / f"{name}.ir.json").read_text())


def test_function_fixture_passes_and_emits_functions_with_sourcemap():
    from pipeline.emitter.sv import emit
    from pipeline.validator.structure import comb_paths
    for name in ("fn_mod", "fn_mod_py"):
        assert _msgs(_fn(name)) == []
    m = Module(_fn("fn_mod_py"))
    e = emit(m)
    assert "function automatic logic [7:0] mix(input logic [7:0] x, input logic [7:0] w);" in e.text
    assert "task" not in e.text and "rot = mix(acc, 8'd1);" in e.text and "return" not in e.text   # last return is name assignment so Yosys can read it
    nodes = {x["node"] for x in e.sourcemap if x.get("fragment")}
    assert {"functions/mix", "functions/mix/body", "assertions/p_z"} <= nodes
    assert any(x["node"] == "functions/rot/body" and "py_line" in x for x in e.sourcemap)   # Python fragment line mapping
    assert ("a", "z") in comb_paths(m, {})


@pytest.mark.parametrize("edit, want", [
    (lambda r: r["functions"][0].update(body="t = x + y;\nreturn t;"), "reads or writes module signals directly"),
    (lambda r: r["functions"][0].update(body="t <= x;\nreturn t;"), "only blocking (=)"),
    (lambda r: r["functions"][0].update(body="x = 8'd0;\nreturn x;"), "writes to an input argument"),
    (lambda r: r["functions"][0].update(body="t = rot(x, 3'd1);\nreturn t;"), "only previously defined functions"),
    (lambda r: r["functions"][0].update(body="t = x;\n@(posedge t[0]);\nreturn t;"), "timing control"),
    (lambda r: r["functions"][0]["vars"].append({"name": "a", "type": "logic"}), "clashes with another name in the module"),
])
def test_function_errors(edit, want):
    raw = _fn()
    edit(raw)
    msgs = _msgs(raw)
    assert any(want in x for x in msgs), msgs


TASK = {"name": "split", "kind": "task", "args": [{"name": "x", "dir": "input", "type": "logic [7:0]"},
                                                  {"name": "hi", "dir": "output", "type": "logic [3:0]"}],
        "body": "hi = x[7:4];"}


def test_task_and_unsynthesizable_system_calls_are_rejected():
    """Synthesis RTL uses no task or PLI (system tasks, $display, $random, etc.) (user rule of 2026-10-22).
    Constant functions ($clog2, $bits, $signed, etc.) are used. SVA is moved outside SYNTHESIS by the Emitter, so not looked at."""
    raw = _fn()
    raw["functions"].append(TASK)
    assert any("tasks are not used" in x for x in _msgs(raw))
    for body, bad in [("y = mix(a, b);\n$display(\"%d\", y);", "$display"), ("y = 8'($random);", "$random"),
                      ("y = 8'($time);", "$time")]:
        raw = _fn()
        raw["blocks"][0]["body"] = body
        assert any("unsynthesizable system function" in x and bad in x for x in _msgs(raw)), (body, _msgs(raw))
    raw = _fn()
    raw["blocks"][0]["body"] = "y = mix(a, b) ^ 8'($clog2(16)) ^ 8'($bits(a));"
    assert _msgs(raw) == []
    raw = _fn()
    raw["functions"][0]["body"] = "t = x + w;\n$display(t);\nreturn t;"
    assert any("unsynthesizable system function" in x for x in _msgs(raw))


def test_python_fragment_function_errors():
    raw = _fn("fn_mod_py")
    raw["functions"][0]["body"] = "t = x + a\nreturn t"          # module signal inside a function
    assert "unknown name a" in Module(raw).lower_errors[0][1]


def test_repair_can_patch_functions_and_assertions():
    from pipeline.patch.apply import apply
    raw = _fn()
    res = apply(raw, [{"op": "set", "target": "functions/mix", "field": "body", "value": "t = x - w;\nreturn t;"},
                      {"op": "set", "target": "assertions/p_y", "field": "expr", "value": "y == mix(a, b)"}])
    assert res.ok and res.ir["functions"][0]["body"].startswith("t = x - w")
    top = json.loads((INOUT / "od_top.ir.json").read_text())
    assert not apply(top, [{"op": "add", "target": "functions", "value": {"name": "f"}}]).ok   # top is frozen


# ---------------------------------------------------------------- SVA
@pytest.mark.parametrize("edit, want", [
    (lambda r: r["assertions"][0].update(reads=["y"]), "reads signals not in reads"),
    (lambda r: r["assertions"][0].update(expr="y = 8'd0"), "SVA"),
    (lambda r: r["assertions"][0].update(domain="nope"), "undefined domain"),
    (lambda r: r["assertions"][1].update(id="p_y"), "duplicate id"),
])
def test_assertion_errors(edit, want):
    raw = _fn()
    edit(raw)
    msgs = _msgs(raw)
    assert any(want in x for x in msgs), msgs


def test_assertion_domain_and_role_rules():
    raw = copy.deepcopy(_ne())   # signals of the same clock group (falling-edge domain) are readable
    raw["assertions"] = [{"id": "p_conv", "kind": "assert", "domain": "clk", "reads": ["m_data", "n_in"], "expr": "m_data != 8'd0 || n_in == 4'd0"}]
    assert _msgs(raw) == []
    from pipeline.emitter.sv import emit
    text = emit(Module(raw)).text
    assert "wire clk_sva_rst = !rst_n;" in text and "p_conv: assert property (@(posedge clk) disable iff (clk_sva_rst)" in text
    raw["assertions"][0].update(reset_disable=False, domain="clk_neg")
    assert "p_conv: assert property (@(negedge clk) (m_data" in emit(Module(raw)).text
    top = json.loads((INOUT / "od_top.ir.json").read_text())
    top["assertions"] = [{"id": "p", "kind": "assert", "domain": "sys", "reads": [], "expr": "1'b1"}]
    assert any("[V1]" in x for x in _msgs(top))   # not allowed in top and block_top


def test_sva_log_parsing_and_classification():
    from pipeline.classifier.classify import classify_findings
    from pipeline.verify.run import parse_sva
    log = ("0.00ns INFO cocotb.regression running tb_x.t_a (1/2)\n"
           "[SVA] FAIL module=core id=p_hold kind=assert at top.u_core.p_hold\n"
           "[SVA] FAIL module=core id=p_hold kind=assert at top.u_core.p_hold\n"
           "90.00ns INFO cocotb.regression running tb_x.t_b (2/2)\n"
           "[SVA] FAIL module=core id=m_in kind=assume at top.u_core.m_in\n")
    fs = parse_sva(log)
    assert [(f.test, f.rule, f.file, f.message) for f in fs] == [
        ("t_a", "SVA_ASSERT", "core.sv", "assertions/p_hold (core, top.u_core.p_hold) assert failed 2 time(s)"),
        ("t_b", "SVA_ASSUME", "core.sv", "assertions/m_in (core, top.u_core.m_in) assume failed 1 time(s)")]
    c = classify_findings(fs, {}, {})
    assert [(x.type, x.route, x.module, x.node) for x in c] == [
        ("sim_mismatch", "repair", "core", "assertions/p_hold"), ("tb_error", "verifier", "core", "assertions/m_in")]


# ---------------------------------------------------------------- harness: overwrite allowed by SPEC
def test_valid_ready_checker_allow_overwrite():
    pytest.importorskip("cocotb")
    from types import SimpleNamespace as NS
    from pipeline.tb.lib import ValidReadyChecker
    dut = NS(m_valid=NS(value=0), m_ready=NS(value=0), m_data=NS(value=0))
    b = {"name": "m", "domain": "sys", "valid": "m_valid", "ready": "m_ready", "data": ["m_data"]}

    def run(overwrite):
        c = ValidReadyChecker(dut, b)
        c.overwrite_ok = overwrite
        for cyc, (v, d) in enumerate([(1, 0xA1), (1, 0x3C), (0, 0x3C)]):   # ready 0: data changes, then valid drops
            dut.m_valid.value, dut.m_data.value = v, d
            c.sample(cyc)
        return [x["rule"] for x in c.violations]
    assert run(False) == ["data changed before ready", "valid dropped before ready"]
    assert run(True) == ["valid dropped before ready"]   # even with overwrite allowed, holding valid is still checked


def test_mismatch_report_without_failure_cycle():
    """If an expected value the test added without a cycle never arrives (missing, cycle None), the report does not die and looks at the end of the trace
    (2026-10-20 axis_async_fifo R6)."""
    from pipeline.tb.report import mismatch_report
    m = Module(_fn())
    res = {"test": "t", "scoreboard": {"kind": "missing", "stream": "y", "expected": {"y": 1}, "got": None, "cycle": None,
                                       "domain": None, "req": None, "expected_since": None, "expected_domain": None},
           "protocol": [], "properties": []}
    trace = [{"domain": "sys", "cycle": c, "values": {"y": c}} for c in range(30)]
    rep = mismatch_report(m, res, trace)
    assert rep["first_failure"]["anchor"] == 29 and rep["fanin"]["values"][-1]["cycle"] == 29
