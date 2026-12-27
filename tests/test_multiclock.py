"""P10 multiple clocks and resets: divided clocks, extra synchronous reset, reset synchronization inside a block, sync_pulse, cdc_fifo, single reset style.
The test Block Top is tests/fixtures/multiclock (asynchronous reset design; simulation tests in tests/sim/test_multiclock_sim.py).
Extra synchronous resets exist only in synchronous-reset designs, so they are tested with the fixture turned into synchronous reset (_sync_lib)."""
import copy
import json

import pytest

from pipeline.emitter.sdc import emit_sdc
from pipeline.emitter.sv import emit
from pipeline.ir.model import Module, frozen_l1, load_library
from pipeline.ir.pysim import PySim, schedule
from pipeline.spec import check as spec_check
from pipeline.spec.l1 import block_top_l1
from pipeline.spec.parse import load as load_spec
from pipeline.tb.gen import harness_config
from pipeline.validator.checks import errors, validate
from pipeline.validator.structure import frozen_scope
from test_pipeline import LIB, ROOT

FIX = ROOT / "tests" / "fixtures" / "multiclock"


def _raw(name):
    return json.loads((FIX / f"{name}.ir.json").read_text())


def _lib(top=None, src=None):
    lib = {"mc_src": Module(src or _raw("mc_src"))}
    lib["mc_top"] = Module(top or _raw("mc_top"))
    return lib


def _sync_lib():
    """The fixture turned into a synchronous-reset design: reset synchronization removed and the soft reset made an extra synchronous reset (reset.extra)."""
    src, top = _raw("mc_src"), _raw("mc_top")
    for raw in (src, top):
        for d in raw["domains"]:
            d["reset"]["async"] = False
            d["reset"].pop("synchronize", None)
    src["domains"][0]["reset"]["extra"] = [{"port": "soft_rst", "active": "high"}]
    src["ports"] = [p for p in src["ports"] if p.get("name") != "soft_rst"]
    k_buf = next(b for b in src["blocks"] if b["id"] == "k_buf")
    k_buf["body"] = k_buf["body"].replace("if soft_rst:\n    buf_v = False\n    buf_d = 0\nelif", "if")
    top["domains"][0]["reset"]["extra"] = [{"port": "a_soft_rst", "active": "high"}]
    top["ports"] = [p for p in top["ports"] if p.get("name") != "a_soft_rst"]
    top["connections"] = [c for c in top["connections"] if c["id"] != "c_soft"]
    return top, src


def _msgs(m, lib=None):
    return [str(i) for i in validate(m, lib or {m.name: m})]


def test_fixture_passes_validator_with_rdc_warning_only():
    lib = load_library([FIX / "mc_src.ir.json", FIX / "mc_top.ir.json"])
    assert validate(lib["mc_top"], lib) == []
    issues = validate(lib["mc_src"], lib)
    assert errors(issues) == []
    assert [i.message for i in issues] == ["reset domain crossing: fire_q is a register of sys changed by asynchronous reset rst_n (the reset of slow is rst_slow_n)"]


@pytest.mark.parametrize("edit, want", [
    (lambda d: d[1].update(sync_to={"domain": "b", "div": 2}, freq_mhz=37.5) or d[2].update(sync_to={"domain": "a", "div": 1}),
     "chains of division"),
    (lambda d: d[1].update(freq_mhz=40), "freq_mhz(40) differs from a(100) / 2"),
    (lambda d: d[2].update(clock="a_clk"), "sharing clock port a_clk"),
    (lambda d: d[1].update(async_to=["a"]), "a domain of the same clock group is in async_to: a"),
    (lambda d: d[2]["reset"].update(synchronize=True, **{"async": False}), "only with an asynchronous reset (async: true)"),
    (lambda d: d[2]["reset"].update(synchronize=False, **{"async": False}), "must be asynchronous or all synchronous"),
    (lambda d: d[0]["reset"].update(extra=[{"port": "a_soft_rst", "active": "high"}]), "False schema does not allow"),
])
def test_domain_relation_errors(edit, want):
    top = _raw("mc_top")
    edit(top["domains"])
    msgs = _msgs(Module(top), _lib(top))
    assert any(want in s for s in msgs), msgs


def test_sync_design_extra_reset_checks():
    top, src = _sync_lib()
    lib = _lib(top, src)
    assert errors(validate(lib["mc_src"], lib)) == [] and validate(lib["mc_top"], lib) == []
    top["domains"][0]["reset"]["extra"] = [{"port": "a_rst_n", "active": "low"}]
    assert any("the main reset port is used again as an extra reset" in s for s in _msgs(Module(top), _lib(top, src)))
    top, src = _sync_lib()
    del top["domains"][0]["reset"]["extra"]
    msgs = _msgs(Module(top), _lib(top, src))
    assert any("extra resets (['high']) of child domain" in s and "extra resets ([]) of the connected a" in s for s in msgs), msgs


def test_single_reset_style_across_hierarchy():
    """One reset style per design: connecting a synchronous-reset child to an asynchronous-reset parent domain is V2."""
    _, src = _sync_lib()
    msgs = _msgs(Module(_raw("mc_top")), _lib(src=src))
    assert any("child domain sys (synchronous reset) is connected to asynchronous reset domain a" in s for s in msgs), msgs


def test_synchronize_only_in_tops_and_domain_map_keeps_relations():
    src = _raw("mc_src")
    src["domains"][0]["reset"]["synchronize"] = True
    assert any("only allowed in top and block_top" in s for s in _msgs(Module(src)))
    top = _raw("mc_top")
    top["instances"][0]["domain_map"] = {"sys": "a", "slow": "a"}   # connect the divided domain to the base domain
    msgs = _msgs(Module(top), _lib(top))
    assert any("child domain slow is divided by 2 from sys" in s for s in msgs), msgs
    src = _raw("mc_src")
    src["domains"][1]["reset"]["port"] = "rst_n"   # two child domains share one reset port → the parent must give one net
    msgs = _msgs(Module(_raw("mc_top")), _lib(src=src))
    assert any("different nets (a_rst_sync_n, a2_rst_sync_n) are connected to the domains sharing child port rst_n" in s for s in msgs), msgs


def test_same_group_reads_and_reset_port_reads():
    src = _raw("mc_src")
    m = Module(src)
    assert "rst_n" in m.readable() and m.same_clock("sys", "slow") and m.clock_root("slow") == ("sys", 2)
    k_cnt = next(b for b in src["blocks"] if b["id"] == "k_cnt")
    k_cnt["body"] = "if fire_q and rst_n:\n    cnt = cnt + 1"   # seq does not read reset ports
    assert any("a reset port is read only in comb blocks" in s for s in _msgs(Module(src)))
    src = _raw("mc_src")
    del src["domains"][1]["sync_to"]   # different groups cannot be read without synchronization
    assert any("reads a signal of another clock group: fire_q" in s for s in _msgs(Module(src)))


def test_cell_checks():
    top = _raw("mc_top")
    p = next(b for b in top["blocks"] if b["id"] == "p_x")
    p["src_domain"] = None
    assert any("pulse makes a toggle with the sending clock" in s for s in _msgs(Module(top), _lib(top)))
    top = _raw("mc_top")
    next(b for b in top["blocks"] if b["id"] == "p_x").update(src="in_data")
    assert any("pulse synchronizes 1 bit only" in s for s in _msgs(Module(top), _lib(top)))
    top = _raw("mc_top")
    next(s for s in top["signals"] if s["name"] == "x_data")["type"] = "logic [6:0]"
    assert any("src.data and dst.data types differ" in s for s in _msgs(Module(top), _lib(top)))
    top = _raw("mc_top")
    next(b for b in top["blocks"] if b["id"] == "f_x")["src_domain"] = "b"   # the src signal is in domain a
    msgs = _msgs(Module(top), _lib(top))
    assert any("src.valid(x_valid, ['a']) must be a signal of domain b" in s for s in msgs), msgs
    assert any("no synchronizer cell is needed within the same clock group (b, b)" in s for s in msgs)
    top = _raw("mc_top")
    next(b for b in top["blocks"] if b["id"] == "f_x")["depth"] = 3
    assert any(s.startswith("[V1]") for s in _msgs(Module(top), _lib(top)))


def test_frozen_scope_keys_unchanged_without_cdc_fifo():
    assert not any(k.endswith("/cdc_fifo") for k in frozen_scope(LIB))
    lib = load_library([FIX / "mc_src.ir.json", FIX / "mc_top.ir.json"])
    assert "mc_top/cdc_fifo" in frozen_scope(lib)


def test_emitter_rst_sync_and_cells():
    lib = load_library([FIX / "mc_src.ir.json", FIX / "mc_top.ir.json"])
    src = emit(lib["mc_src"], lib).text
    assert "    if (!rst_n) begin\n      fire_q <= 1'b0;" in src and "else if (soft_rst)" not in src
    assert "always_ff @(posedge clk_slow or negedge rst_slow_n) begin" in src
    top = emit(lib["mc_top"], lib).text
    assert "rst_sync u_rst_sync_a (.clk(a_clk), .rst_n(a_rst_n), .rst_n_sync(a_rst_sync_n));" in top
    assert "rst_sync u_rst_sync_a2 (.clk(a2_clk), .rst_n(a_rst_n), .rst_n_sync(a2_rst_sync_n));" in top
    assert "cdc_fifo #(.WIDTH($bits(out_data)), .DEPTH(4)) u_f_x (" in top
    assert ".src_clk(a_clk), .src_rst_n(a_rst_sync_n), .src_valid(x_valid)" in top and ".dst_rst_n(b_rst_n)" in top
    assert ("sync_pulse u_p_x (.src_clk(a2_clk), .src_rst_n(a2_rst_sync_n), .dst_clk(b_clk), .dst_rst_n(b_rst_n), "
            ".d(pulse_in), .q(pulse_out));") in top
    assert ".rst_n(a_rst_sync_n),\n    .clk_slow(a2_clk),\n    .rst_slow_n(a2_rst_sync_n)," in top and "ASYNC_RST" not in top


def test_emitter_sync_design_extra_reset_and_sync_cells():
    """Synchronous-reset design: extra synchronous reset branch, sensitivity without reset, standard cells synchronous too (ASYNC_RST=0)."""
    top, src = _sync_lib()
    lib = _lib(top, src)
    text = emit(lib["mc_src"], lib).text
    assert "    end else if (soft_rst) begin\n      fire_q <= 1'b0;" in text
    assert "always_ff @(posedge clk_slow) begin" in text and "negedge" not in text
    text = emit(lib["mc_top"], lib).text
    assert "rst_sync" not in text and "negedge" not in text
    assert "cdc_fifo #(.WIDTH($bits(out_data)), .DEPTH(4), .ASYNC_RST(1'b0)) u_f_x (" in text
    assert "sync_pulse #(.ASYNC_RST(1'b0)) u_p_x (.src_clk(a2_clk), .src_rst_n(a_rst_n)," in text
    assert ".soft_rst(a_soft_rst)," in text


def test_emitter_shared_child_ports_once():
    """If two child domains share clock and reset ports (same clock, div 1) the instance pins appear once."""
    src = _raw("mc_src")
    src["domains"][1].update(clock="clk", sync_to={"domain": "sys", "div": 1})
    src["domains"][1]["reset"]["port"] = "rst_n"
    top = _raw("mc_top")
    top["domains"][1].update(clock="a_clk", sync_to={"domain": "a", "div": 1}, freq_mhz=100)
    top["domains"][1]["reset"] = copy.deepcopy(top["domains"][0]["reset"])
    top["instances"][0]["domain_map"] = {"sys": "a", "slow": "a"}
    lib = _lib(top, src)
    assert errors(validate(lib["mc_src"], lib)) == [] and validate(lib["mc_top"], lib) == []
    text = emit(lib["mc_top"], lib).text
    inst = text[text.index("mc_src u_src"):]
    assert inst.count(".clk(a_clk)") == 1 and inst.count(".rst_n(") == 1
    sdc = emit_sdc(lib["mc_top"], lib)
    assert sdc.count("[get_ports a_clk]") == 1 and "# domains/a2: shares clock port a_clk with a (same clock)" in sdc


def test_sdc_divided_clock_groups_and_rst_sync():
    lib = load_library([FIX / "mc_src.ir.json", FIX / "mc_top.ir.json"])
    sdc = emit_sdc(lib["mc_top"], lib)
    assert "# domains/a2: divided by 2 from a (same source, rising edge aligned)\ncreate_clock -name a2 -period 20.0 [get_ports a2_clk]" in sdc
    assert "set_clock_groups -asynchronous -group [get_clocks {a a2}] -group [get_clocks {b}]" in sdc
    assert "# a -> b: covered by the asynchronous clock group (u_f_x/wq1/D)" in sdc and "# b -> a: covered by the asynchronous clock group (u_f_x/rq1/D)" in sdc
    assert "# a2 -> b: covered by the asynchronous clock group (u_p_x/s1/D)" in sdc
    assert "set_false_path -from [get_ports a_rst_n] -through [get_pins u_rst_sync_a/rst_n]" in sdc
    # without asynchronous groups, limit up to the synchronizer pin of the cell to one destination period (both directions for FIFO)
    top = _raw("mc_top")
    for d in top["domains"]:
        d.pop("async_to", None)
    sdc = emit_sdc(Module(top), _lib(top))
    assert "set_clock_groups" not in sdc
    assert "set_max_delay 13.333 -from [get_clocks a] -to [get_pins u_f_x/wq1/D]" in sdc
    assert "set_max_delay 10.0 -from [get_clocks b] -to [get_pins u_f_x/rq1/D]" in sdc
    assert "set_max_delay 13.333 -from [get_clocks a2] -to [get_pins u_p_x/s1/D]" in sdc


def test_spec_to_l1_matches_fixture_and_passes_spec_check():
    spec = load_spec(FIX / "mc_top.spec.md")
    ir, prov = block_top_l1(spec)
    assert frozen_l1(ir) == frozen_l1(_raw("mc_top"))
    assert ir["domains"][1]["sync_to"] == {"domain": "a", "div": 2} and ir["domains"][0]["reset"]["synchronize"] is True
    assert spec_check.run(spec)["gate"] == "pass"


def test_spec_same_clock_port_is_synchronous():
    spec = load_spec(FIX / "mc_top.spec.md")
    t = spec.sections[2].tables[0]
    row = next(r for r in t.rows if r[0] == "a2")
    row[1], row[2], row[6] = "a_clk", "100 MHz", "–"
    ir, _ = block_top_l1(spec)
    assert ir["domains"][1]["sync_to"] == {"domain": "a", "div": 1}


def _top_sim():
    lib = load_library([FIX / "mc_src.ir.json", FIX / "mc_top.ir.json"])
    return PySim(lib["mc_top"], lib)


def test_pysim_rst_sync_and_soft_reset():
    sim = _top_sim()
    sim.set({"a_rst_n": 0, "b_rst_n": 0, "in_valid": 1, "in_data": 7})
    sim.step()
    assert sim.outputs()["in_ready"] == 0
    sim.set({"a_rst_n": 1, "b_rst_n": 1})
    sim.settle()
    assert sim.val["u_rst_sync_a.out"] == 0 and sim.outputs()["in_ready"] == 0
    sim.step({"a"})
    assert sim.val["u_rst_sync_a.s1"] == 1 and sim.outputs()["in_ready"] == 0   # synchronous deassert: second edge
    sim.step({"a"})
    assert sim.outputs()["in_ready"] == 1 and sim.val["u_src.rst_n"] == 1
    sim.step({"a"})   # in_valid is 1, so one byte is accepted
    assert sim.val["u_src.buf_v"] == 1 and sim.val["u_src.buf_d"] == 8
    sim.set({"a_soft_rst": 1})
    sim.settle()
    assert sim.outputs()["in_ready"] == 0   # comb reads the extra reset
    sim.step({"a"})
    assert sim.val["u_src.buf_v"] == 0 and sim.val["u_src.buf_d"] == 0   # the soft reset (behavior) acts at the edge


def test_pysim_sync_design_extra_reset_and_cell_reset():
    """Synchronous-reset design: extra synchronous reset and cell reset enter at the edge (values hold until the edge even with reset asserted)."""
    top, src = _sync_lib()
    sim = PySim(Module(top), _lib(top, src))
    sim.set({"a_rst_n": 0, "b_rst_n": 0})
    sim.step()
    sim.set({"a_rst_n": 1, "b_rst_n": 1, "in_valid": 1, "in_data": 7, "out_ready": 0})
    sim.settle()
    assert sim.outputs()["in_ready"] == 1   # immediately without reset synchronization
    for _ in range(3):
        sim.step({"a"})
    assert sim.val["u_src.buf_v"] == 1 and sim.val["u_f_x.wbin"] != 0
    sim.set({"a_rst_n": 0})
    sim.settle()
    assert sim.val["u_f_x.wbin"] != 0   # synchronous reset: unchanged before the edge
    sim.step({"a"})
    assert sim.val["u_f_x.wbin"] == 0 and sim.val["u_src.buf_v"] == 0
    sim.set({"a_rst_n": 1})
    sim.step({"a"})
    sim.set({"a_soft_rst": 1})
    sim.settle()
    assert sim.outputs()["in_ready"] == 0   # comb reads the extra reset
    sim.step({"a"})
    assert sim.val["u_src.buf_v"] == 0 and sim.val["u_src.buf_d"] == 0   # the extra synchronous reset acts at the edge


def test_pysim_pulse_and_fifo_cross_domains():
    sim = _top_sim()
    per = {"a": 10000, "a2": 20000, "b": 13000}
    ev = schedule(per, 2_000_000)
    assert ev[0] == (0, {"a", "a2", "b"}) and ev[1] == (10000, {"a"}) and ev[2] == (13000, {"b"})
    sim.set({"a_rst_n": 0, "b_rst_n": 0})
    for _, r in ev[:6]:
        sim.step(r)
    sim.set({"a_rst_n": 1, "b_rst_n": 1, "out_ready": 1, "in_valid": 1, "in_data": 0x41})
    sent, got, pulses, a2_edges = 0, [], 0, 0
    for _, r in ev[6:]:
        push = "a" in r and sim.outputs()["in_ready"]   # byte accepted at this edge
        sim.step(r)
        if push:
            sent += 1
            sim.set({"in_data": 0x41 + sent})
        if "a2" in r:
            a2_edges += 1
            sim.set({"pulse_in": int(a2_edges == 3)})   # one-cycle pulse after a2 reset synchronization (2 edges) releases
        if "b" in r:
            pulses += sim.outputs()["pulse_out"]
            if sim.outputs()["out_valid"]:
                got.append(sim.outputs()["out_data"])
    assert pulses == 1
    assert len(got) >= 10 and got == [0x42 + i for i in range(len(got))]


def test_harness_config_multiclock_keys():
    cfg = harness_config(Module(_sync_lib()[0]))
    assert cfg["clock_sync"] == {"a2": ("a", 2)} and cfg["extra_resets"] == {"a": [("a_soft_rst", 1)]}
    assert "extra_resets" not in harness_config(Module(_raw("mc_top")))
    single = harness_config(LIB["pkt_parser"])
    assert "clock_sync" not in single and "extra_resets" not in single
