import copy
import glob
from pathlib import Path

import pytest

from pipeline.ir.model import Module, load_library
from pipeline.validator.checks import errors, validate
from pipeline.validator.structure import comb_paths, frozen_scope, v11_frozen

ROOT = Path(__file__).resolve().parents[1]
LIB = load_library(sorted(glob.glob(str(ROOT / "tests" / "fixtures" / "*.ir.json"))))


def blk(raw, bid):
    return next(b for b in raw["blocks"] if b["id"] == bid)


def issues_for(name, f):
    raw = copy.deepcopy(LIB[name].raw)
    f(raw)
    lib = dict(LIB)
    lib[name] = Module(raw)
    return [str(i) for i in validate(lib[name], lib)]


def latch(r):
    blk(r, "k_hit")["body"] = "if (s_valid) sync_hit = (s_data == SYNC_BYTE); s_ready = 1'b1;"


def loop(r):
    r["signals"] += [{"name": "a", "kind": "wire", "type": "logic"}, {"name": "b", "kind": "wire", "type": "logic"}]
    r["blocks"] += [{"id": "k_a", "kind": "comb", "reads": ["b"], "writes": ["a"], "body": "a = b;"},
                    {"id": "k_b", "kind": "comb", "reads": ["a"], "writes": ["b"], "body": "b = a;"}]


def mixed_reset(r):
    r["signals"].append({"name": "tmp", "kind": "reg", "type": "logic", "domain": "sys"})
    k = blk(r, "k_cnt")
    k["writes"].append("tmp")
    k["body"] += " tmp <= s_valid;"


def two_domains(r):
    r["domains"].append({"name": "fast", "clock": "clk2", "edge": "pos", "reset": {"port": "rst2_n", "active": "low", "async": True}})
    r["signals"].append({"name": "f_reg", "kind": "reg", "type": "logic", "domain": "fast", "reset": "1'b0"})
    r["blocks"].append({"id": "k_f", "kind": "seq", "domain": "fast", "reads": ["f_reg"], "writes": ["f_reg"], "body": "f_reg <= ~f_reg;"})


def cross_read(r):
    two_domains(r)
    k = blk(r, "k_cnt")
    k["reads"].append("f_reg")
    k["body"] += " if (f_reg) pkt_valid <= 1'b1;"


def async_read(r):
    r["ports"].append({"name": "irq", "dir": "input", "type": "logic", "domain": None})
    k = blk(r, "k_hit")
    k["reads"].append("irq")
    k["body"] = "s_ready = irq; sync_hit = s_valid && (s_data == SYNC_BYTE);"


def unreachable(r):
    r["types"][0]["members"].append("ERR")
    blk(r, "k_fsm")["transitions"].append({"id": "tr9", "from": "ERR", "to": "IDLE", "cond": "1'b1"})


def dead_end(r):
    blk(r, "k_fsm")["transitions"].pop()  # remove the transition leaving PAYLOAD


def double_input(r):
    r["ports"].append({"name": "x_valid", "dir": "input", "type": "logic", "domain": "sys"})
    r["connections"].append({"id": "c3", "from": "self.x_valid", "to": "u_parser.s_valid"})


def bundle_role(r):
    r["ports"][0]["role"] = "source"


def domain_cross(r):
    r["domains"].append({"name": "fast", "clock": "clk2", "edge": "pos", "reset": {"port": "rst2_n", "active": "low", "async": True}})
    r["instances"][0]["domain_map"] = {"sys": "fast"}


CASES = [
    ("pkt_parser", latch, "[V6] blocks/k_hit: latch risk: sync_hit"),
    ("pkt_parser", loop, "[V6] signals/a: combinational loop: a → b → a"),
    ("pkt_parser", mixed_reset, "[V7] blocks/k_cnt: registers with and without reset are mixed"),
    ("pkt_parser", cross_read, "[V8] blocks/k_cnt: reads a signal of another clock group: f_reg"),
    ("pkt_parser", async_read, "[V8] blocks/k_hit: an asynchronous signal can be read only as src of cdc_sync"),
    ("pkt_parser", unreachable, "[V9] blocks/k_fsm: state unreachable from the reset state: ERR"),
    ("pkt_parser", dead_end, "[V9 warning] blocks/k_fsm: state with no outgoing transition: PAYLOAD"),
    ("pkt_rx_top", double_input, "[V10] instances/u_parser: input s_valid has 2 connections"),
    ("pkt_rx_top", bundle_role, "[V10] connections/c1: bundle roles must be equal"),
    ("pkt_rx_top", domain_cross, "[V10] connections/c1: a connection across domains"),
]


@pytest.mark.parametrize("name,f,expect", CASES, ids=[e[:30] for _, _, e in CASES])
def test_structure_checks(name, f, expect):
    got = issues_for(name, f)
    assert any(g.startswith(expect) for g in got), got


def test_two_domains_alone_is_clean():
    assert issues_for("pkt_parser", two_domains) == []


def test_dead_end_is_warning_not_error():
    raw = copy.deepcopy(LIB["pkt_parser"].raw)
    dead_end(raw)
    issues = validate(Module(raw), LIB)
    assert issues and errors(issues) == []


def test_comb_path_summary():
    # pkt_parser: s_ready is a constant and sync_hit an internal signal, so there is no combinational path to outputs
    assert comb_paths(LIB["pkt_parser"], LIB) == set()
    raw = copy.deepcopy(LIB["pkt_parser"].raw)
    blk(raw, "k_hit")["reads"] = ["s_valid", "s_data"]
    blk(raw, "k_hit")["body"] = "s_ready = s_valid; sync_hit = s_valid && (s_data == SYNC_BYTE);"
    assert comb_paths(Module(raw), LIB) == {("s_valid", "s_ready")}


def test_v11_frozen_detects_l1_change_but_not_body_change():
    base = frozen_scope(LIB)
    lib = dict(LIB)
    raw = copy.deepcopy(LIB["pkt_parser"].raw)
    blk(raw, "k_cnt")["body"] = blk(raw, "k_cnt")["body"].replace("8'd1", "8'd01")
    lib["pkt_parser"] = Module(raw)
    assert v11_frozen(lib, base) == []
    raw["ports"][1]["type"] = "logic [1:0]"
    lib["pkt_parser"] = Module(raw)
    assert [str(i) for i in v11_frozen(lib, base)] == ["[V11] pkt_parser/l1: the frozen range changed"]


def test_feedthrough_rule_and_paths():
    """Read the prohibition of combinational pass-through in SPEC section 9 and find input→output combinational paths (P8 retrospective: as a review item at E1)."""
    from pipeline.ir.model import load
    from pipeline.validator.structure import feedthrough_paths, feedthrough_rule

    sec = "## 9. Implementation constraints\n\n### Prohibited\n- {}\n\n## 10. Open questions\n- registered outputs later\n"
    assert feedthrough_rule(sec.format("latches")) is None   # sentences of section 10 are not looked at
    assert feedthrough_rule(sec.format("a pure combinational pass-through path from s_axis_* ports to m_axis_* ports")) == [("s_axis_", "m_axis_")]
    assert feedthrough_rule(sec.format("input to output combinational pass-through (feedthrough)")) == [("", "")]
    m = load(Path(__file__).parent / "fixtures" / "py" / "py_ops.ir.json")
    paths = feedthrough_paths(m, {}, [("", "")])
    assert ("a", "sum9") in paths and not any(o in ("acc", "par") for _, o in paths)   # registered outputs have no path
    assert feedthrough_paths(m, {}, [("b", "inv")]) == []


def test_combinational_loop_across_instances():
    """If two child modules each pass input to output combinationally and are connected into a loop, V6 combinational loop (caught in parent IR)."""
    dom = [{"name": "sys", "clock": "clk", "edge": "pos", "reset": {"port": "rst", "active": "high", "async": False}}]

    def thru(name):
        return Module({"module": name, "role": "module", "params": [], "domains": dom,
                       "ports": [{"name": "i", "dir": "input", "type": "logic", "domain": "sys"},
                                 {"name": "o", "dir": "output", "type": "logic", "domain": "sys", "kind": "wire"}],
                       "blocks": [{"id": "k", "kind": "comb", "reads": ["i"], "writes": ["o"], "body": "o = ~i;"}]})
    lib = {"ta": thru("ta"), "tb": thru("tb")}
    top = Module({"module": "top", "role": "block_top", "params": [], "domains": dom,
                  "ports": [{"name": "y", "dir": "output", "type": "logic", "domain": "sys"}],
                  "instances": [{"name": "u_a", "module": "ta", "domain_map": {"sys": "sys"}},
                                {"name": "u_b", "module": "tb", "domain_map": {"sys": "sys"}}],
                  "connections": [{"id": "c1", "from": "u_a.o", "to": "u_b.i"}, {"id": "c2", "from": "u_b.o", "to": "u_a.i"},
                                  {"id": "c3", "from": "u_b.o", "to": "self.y"}]})
    issues = [str(i) for i in validate(top, lib)]
    assert any("[V6]" in i and "combinational loop" in i for i in issues), issues


def _cdc_module(blocks, signals, extra_ports=()):
    """Single module with two clock groups (a, b). seq of blocks is domain b."""
    dom = lambda n: {"name": n, "clock": f"clk_{n}", "edge": "pos", "reset": {"port": f"rst_{n}", "active": "high", "async": True}, "freq_mhz": 100.0}
    ports = [{"name": "din", "dir": "input", "type": "logic [3:0]", "domain": "a"},
              {"name": "en", "dir": "input", "type": "logic", "domain": "a"},
              {"name": "y", "dir": "output", "type": "logic [3:0]", "domain": "b", "kind": "reg", "reset": "'0"}, *extra_ports]
    src = [{"id": "src", "kind": "seq", "domain": "a", "reads": ["din", "en"], "writes": ["data_a", "en_a"],
            "body": "data_a <= din;\nen_a <= en;"}]
    regs = [{"name": "data_a", "kind": "reg", "type": "logic [3:0]", "domain": "a", "reset": "'0"},
            {"name": "en_a", "kind": "reg", "type": "logic", "domain": "a", "reset": "1'b0"}]
    return Module({"module": "m", "role": "block_top", "params": [], "domains": [dom("a"), dom("b")], "ports": ports,
                   "signals": regs + signals, "blocks": src + blocks})


def _breg(name, type_="logic"):
    return {"name": name, "kind": "reg", "type": type_, "domain": "b", "reset": "'0"}


def _bseq(bid, reads, writes, body, **kw):
    return {"id": bid, "kind": "seq", "domain": "b", "reads": reads, "writes": writes, "body": body, **kw}


def _v8_errors(m):
    from pipeline.validator.checks import errors, validate
    from pipeline.validator.structure import v8_domain
    assert errors(validate(m, {}, upto=3)) == []
    return [i.message for i in v8_domain(m, {}) if i.severity == "error"]


def test_hand_written_two_flop_and_qualified_data_are_allowed():
    sync = _bseq("sync", ["en_a", "q1"], ["q1", "q2"], "q1 <= en_a;\nq2 <= q1;")
    mark = [{"signal": "data_a", "method": "qualified", "enable": "q2"}]
    out = _bseq("out", ["q2", "data_a"], ["y"], "if (q2) y <= data_a;", crossing=mark)
    assert _v8_errors(_cdc_module([sync, out], [_breg("q1"), _breg("q2")])) == []


def test_gray_crossing_is_allowed_with_warning():
    from pipeline.validator.structure import v8_domain
    mark = [{"signal": "data_a", "method": "gray"}]
    sync = _bseq("sync", ["data_a", "q1"], ["q1", "q2"], "q1 <= data_a;\nq2 <= q1;", crossing=mark)
    out = _bseq("out", ["q2"], ["y"], "y <= q2;")
    m = _cdc_module([sync, out], [_breg("q1", "logic [3:0]"), _breg("q2", "logic [3:0]")])
    assert _v8_errors(m) == []
    assert any("Gray" in i.message for i in v8_domain(m, {}) if i.severity == "warning")


@pytest.mark.parametrize("name,sync_body,out_body,enable", [
    ("one stage", "q1 <= en_a;\nq2 <= 1'b0;", "if (q1) y <= data_a;", "q1"),
    ("logic between stages", "q1 <= en_a;\nq2 <= !q1;", "if (q2) y <= data_a;", "q2"),
    ("stage one used elsewhere", "q1 <= en_a;\nq2 <= q1;", "if (q2 && q1) y <= data_a;", "q2"),
    ("enable not synchronized", "q1 <= 1'b0;\nq2 <= 1'b1;", "if (q2) y <= data_a;", "q2"),
    ("data read in else", "q1 <= en_a;\nq2 <= q1;", "if (q2) y <= '0; else y <= data_a;", "q2"),
    ("data read outside if", "q1 <= en_a;\nq2 <= q1;", "y <= data_a;", "q2"),
    ("second stage overridden", "q1 <= en_a;\nq2 <= q1;\nif (q2) q2 <= 1'b1;", "if (q2) y <= data_a;", "q2"),
])
def test_unsafe_crossings_are_still_rejected(name, sync_body, out_body, enable):
    reads = (["en_a", "q1"] if "en_a" in sync_body else []) + (["q2"] if "if (q2)" in sync_body else [])
    sync = _bseq("sync", reads, ["q1", "q2"], sync_body)
    mark = [{"signal": "data_a", "method": "qualified", "enable": enable}]
    out = _bseq("out", ["q1", "q2", "data_a"], ["y"], out_body, crossing=mark)
    assert _v8_errors(_cdc_module([sync, out], [_breg("q1"), _breg("q2")])), name


def test_unmarked_multibit_and_direct_reads_are_still_rejected():
    sync = _bseq("sync", ["data_a", "q1"], ["q1", "q2"], "q1 <= data_a;\nq2 <= q1;")
    out = _bseq("out", ["q2"], ["y"], "y <= q2;")
    assert _v8_errors(_cdc_module([sync, out], [_breg("q1", "logic [3:0]"), _breg("q2", "logic [3:0]")]))
    assert _v8_errors(_cdc_module([_bseq("out", ["data_a"], ["y"], "y <= data_a;")], []))


def test_enable_from_another_source_and_comb_source_are_rejected():
    # permission signal coming from a clock different from the data (asynchronous input)
    sync = _bseq("sync", ["ext", "q1"], ["q1", "q2"], "q1 <= ext;\nq2 <= q1;")
    mark = [{"signal": "data_a", "method": "qualified", "enable": "q2"}]
    out = _bseq("out", ["q2", "data_a"], ["y"], "if (q2) y <= data_a;", crossing=mark)
    ext = {"name": "ext", "dir": "input", "type": "logic", "domain": None}
    assert _v8_errors(_cdc_module([sync, out], [_breg("q1"), _breg("q2")], [ext]))
    # 2-stage receiving a combinational signal
    comb = {"id": "c", "kind": "comb", "reads": ["en_a"], "writes": ["w"], "body": "w = !en_a;"}
    sync = _bseq("sync", ["w", "q1"], ["q1", "q2"], "q1 <= w;\nq2 <= q1;")
    out = _bseq("out", ["q2"], ["y"], "y <= {4{q2}};")
    wire = {"name": "w", "kind": "wire", "type": "logic"}
    assert _v8_errors(_cdc_module([comb, sync, out], [wire, _breg("q1"), _breg("q2")]))


def test_memory_may_be_read_by_comb_but_not_across_domains():
    """Reading memory with comb (asynchronous read) is allowed, and the read value is a signal of the read port domain."""
    from pipeline.validator.structure import v8_domain

    def build(dst_domain):
        mem = {"id": "u_mem", "kind": "memory", "name": "ram", "word_type": "logic [3:0]", "depth": 4, "impl": "inferred",
               "ports": [{"name": "w", "kind": "write", "domain": "a"}, {"name": "r", "kind": "read", "domain": "b"}]}
        rd = {"id": "rd", "kind": "comb", "reads": ["ram", "ra"], "writes": ["q"], "body": "q = ram[ra];"}
        regs = [_breg("ra", "logic [1:0]"), {"name": "q", "kind": "wire", "type": "logic [3:0]"}]
        use = {"id": "use", "kind": "seq", "domain": dst_domain, "reads": ["q"], "writes": ["z"], "body": "z <= q;"}
        z = {"name": "z", "kind": "reg", "type": "logic [3:0]", "domain": dst_domain, "reset": "'0"}
        hold = _bseq("hold", [], ["ra", "y"], "ra <= '0;\ny <= '0;")
        return _cdc_module([mem, rd, use, hold], regs + [z])

    assert [i.message for i in v8_domain(build("b"), {}) if i.severity == "error"] == []
    assert any("q" in i.message for i in v8_domain(build("a"), {}) if i.severity == "error")


def test_latch_check_keeps_its_parse_tree_while_reading_it(monkeypatch):
    """The statements read by the latch check point into a parse tree. If the tree is freed, later parses reuse the memory and other names are read."""
    import gc

    import pyslang

    from pipeline.validator import structure

    body = "\n".join(f"s{i} = a{i} & b{i};\nif (c) s{i} = d{i};" for i in range(20))
    original, held = structure._block_usage, []

    def churn_then_read(node, tasks=None):
        gc.collect()
        held.extend(pyslang.SyntaxTree.fromText(f"module o{j}; always_comb begin\n{body.replace('s', 'zz')}\nend endmodule") for j in range(3))
        return original(node, tasks)

    monkeypatch.setattr(structure, "_block_usage", churn_then_read)
    assert structure._first_full_writes(body, {}) == {f"s{i}": True for i in range(20)}
