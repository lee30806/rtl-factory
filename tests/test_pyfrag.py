"""Python behavior fragments: translation, reads/writes computation, errors, source map, executor, Author language gate."""
import copy
import json

import pytest

from pipeline.agents import author
from pipeline.classifier.classify import classify_findings
from pipeline.emitter.sv import emit
from pipeline.ir.model import Module, load
from pipeline.ir.pyfrag import FragError, Widths, lower_body
from pipeline.ir.pysim import PySim, SimError
from pipeline.validator.checks import validate
from pipeline.verify.run import Finding
from test_pipeline import ROOT

PY = ROOT / "tests" / "fixtures" / "py"


def _raw(name="pkt_parser"):
    return json.loads((PY / f"{name}.ir.json").read_text())


def _blk(raw, bid):
    return next(b for b in raw["blocks"] if b["id"] == bid)


@pytest.mark.parametrize("name", ["pkt_parser", "py_ops"])
def test_py_fixtures_validate(name):
    m = load(PY / f"{name}.ir.json")
    assert m.lang == "py" and not m.lower_errors
    assert validate(m) == []


def test_reads_writes_computed_and_seq_nonblocking():
    m = load(PY / "pkt_parser.ir.json")
    k = next(b for b in m.blocks if b["id"] == "k_cnt")
    assert set(k["writes"]) == {"pkt_valid", "byte_cnt"}
    assert set(k["reads"]) == {"state_q", "s_valid", "s_data", "byte_cnt"}   # HEADER and PAYLOAD are constants
    assert "<=" in k["body"] and " = " not in k["body"].replace("<=", "")
    fsm = next(b for b in m.blocks if b["kind"] == "fsm")
    assert set(fsm["reads"]) == {"sync_hit", "s_valid", "byte_cnt"}
    assert m.source_raw["blocks"][1]["transitions"][2]["cond"] == "s_valid and byte_cnt == u(8, 1)"   # the source is unchanged


def test_width_casts_make_widths_explicit():
    wd = Widths.of(_raw("py_ops"))
    sv = lower_body("sum9 = a + b\ninv16 = ~a\nneg8 = -a + K\ncmp8 = (a + b) == 0", "comb", wd).sv.splitlines()
    assert sv[0] == "sum9 = (9'(a) + 9'(b));"            # extended to context width: keeps the carry
    assert sv[1] == "inv16 = (~16'(a));"                  # extended then inverted, as in SV
    assert sv[2] == "neg8 = 8'(((-32'(a)) + K));"         # context is 32 bits because of the int parameter, truncated to target width
    assert sv[3] == "cmp8 = ((a + b) == 8'd0);"           # the literal follows the context width


@pytest.mark.parametrize("body,msg", [
    ("sum9 = a / b", "operator"),
    ("sum9 = a < b < 1", "one comparison at a time"),
    ("sum9 = foo(a)", "can be called"),
    ("sum9 = cat(a, 1)", "write integers inside cat as u"),
    ("cmp8 = 2", "does not fit width 1"),
    ("while a:\n    pass", "unsupported statement"),
    ("sum9 = nope", "unknown name"),
    ("K = a", "cannot write to K"),
])
def test_unsupported_python_is_reported_with_line(body, msg):
    with pytest.raises(FragError, match=msg):
        lower_body(body, "comb", Widths.of(_raw("py_ops")))


def test_fragment_error_is_v4_issue_on_the_block():
    raw = _raw()
    _blk(raw, "k_cnt")["body"] = "pkt_valid = False\nbyte_cnt = byte_cnt // 2"
    issues = validate(Module(raw))
    assert [(i.stage, i.node) for i in issues] == [("V4", "blocks/k_cnt")]
    assert "line 2" in issues[0].message


def test_sourcemap_points_to_python_line_and_classifier_reports_it():
    m = load(PY / "pkt_parser.ir.json")
    e = emit(m)
    lines = e.text.splitlines()
    py = [x for x in e.sourcemap if x.get("py_line") == 5 and x["node"] == "blocks/k_cnt/body"]
    assert py and "byte_cnt <= (byte_cnt - 8'd1);" in lines[py[0]["start"] - 1]
    f = Finding("verilator", "WIDTH", "out/pkt_parser.sv", py[0]["start"], "x", severity="warning")
    c = classify_findings([f], {"pkt_parser": e.sourcemap}, {"pkt_parser": "module"})[0]
    assert c.type == "lint_fragment" and c.node == "blocks/k_cnt/body" and "Python fragment line 5" in c.message


def test_pysim_parses_packet():
    sim = PySim(load(PY / "pkt_parser.ir.json"))
    sim.set({"rst_n": 0})
    sim.step()
    sim.set({"rst_n": 1})
    seen = []
    for v, d in [(1, 0xA5), (1, 2), (1, 7), (1, 8), (0, 0), (0, 0)]:   # sync byte, length 2, 2 payload bytes
        sim.set({"s_valid": v, "s_data": d})
        sim.step()
        seen.append(sim.outputs()["pkt_valid"])
    assert seen == [0, 0, 0, 1, 0, 0]


def test_pysim_hierarchy_and_unsupported():
    child = _raw()
    top = {"module": "top", "role": "block_top", "domains": child["domains"],
           "ports": [{"name": "i_v", "dir": "input", "type": "logic", "domain": "sys"},
                     {"name": "i_d", "dir": "input", "type": "logic [7:0]", "domain": "sys"},
                     {"name": "o_rdy", "dir": "output", "type": "logic", "domain": "sys"},
                     {"name": "o_pkt", "dir": "output", "type": "logic", "domain": "sys"}],
           "instances": [{"name": "u_p", "module": "pkt_parser", "domain_map": {"sys": "sys"}}],
           "connections": [{"id": "c1", "from": "self.i_v", "to": "u_p.s_valid"},
                           {"id": "c2", "from": "self.i_d", "to": "u_p.s_data"},
                           {"id": "c3", "from": "u_p.s_ready", "to": "self.o_rdy"},
                           {"id": "c4", "from": "u_p.pkt_valid", "to": "self.o_pkt"}]}
    lib = {"pkt_parser": Module(child)}
    sim = PySim(Module(top), lib)
    sim.set({"rst_n": 1, "i_v": 1, "i_d": 0xA5})
    sim.settle()
    assert sim.outputs()["o_rdy"] == 1 and sim.val["u_p.sync_hit"] == 1
    sv = json.loads((ROOT / "tests" / "fixtures" / "pkt_parser.ir.json").read_text())
    with pytest.raises(SimError, match="SV fragment"):
        PySim(Module(sv))


def test_author_gate_checks_language(tmp_path):
    raw = _raw()
    l1 = {k: raw[k] for k in ("module", "role", "params", "domains", "ports")}
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "pkt_parser.ir.json").write_text(json.dumps(raw))
    assert author.check(l1, lang="py")(tmp_path) == []
    assert any("[lang]" in e for e in author.check(l1, lang="sv")(tmp_path))
    sv = copy.deepcopy(raw)
    sv.pop("lang")
    (tmp_path / "out" / "pkt_parser.ir.json").write_text(json.dumps(sv))
    assert any("[lang]" in e for e in author.check(l1, lang="py")(tmp_path))
    assert "Python fragments" in author.make_task("a", l1, ROOT / "tests" / "fixtures" / "pkt_parser.spec.md", lang="py").text


def test_roles_language_per_candidate(tmp_path):
    from pipeline.agents import roles

    cfg = json.loads((ROOT / "config" / "roles.json").read_text())
    cfg["agents"] = str((ROOT / cfg["agents"]).resolve())
    cfg["roles"]["author"]["langs"] = ["sv", "py"]
    p = tmp_path / "roles.json"
    p.write_text(json.dumps(cfg))
    r = roles.load(p)
    assert [r.lang_of(c) for c in range(3)] == ["sv", "py", "sv"]
    assert roles.load(ROOT / "config" / "roles.json").lang_of(1) == "py"   # user decision of 2026-10-14: only one candidate is Python


def test_memory_word_access():
    """Memory is accessed one word at a time with mem[address]: translated to SV array access, the memory name goes into reads/writes. The executor has the same meaning."""
    m = load(PY / "py_ram.ir.json")
    assert not m.lower_errors and validate(m) == []
    k = {b["id"]: b for b in m.blocks}
    assert k["k_write"]["body"].splitlines()[1].strip() == "mem[waddr] <= word;" and "mem" in k["k_write"]["writes"]
    assert "mem" in k["k_read"]["reads"]
    sim = PySim(m)
    sim.set({"rst": 1})
    sim.step()
    sim.set({"rst": 0, "we": 1, "waddr": 5, "wdata": 0x10})
    sim.step()
    sim.set({"we": 0, "re": 1, "raddr": 5})
    sim.step()
    assert sim.outputs()["rdata"] == (0x10 ^ 0x5A) + 1 and sim.outputs()["rhi"] == ((0x10 ^ 0x5A) + 1) >> 4
    sim.set({"raddr": 6})   # a never-written word is 0
    sim.step()
    assert sim.outputs()["rdata"] == 1


@pytest.mark.parametrize("body,msg", [
    ("if we:\n    mem[waddr][3] = 1", "part of a memory word"),
    ("if we:\n    mem[3:0] = word", "one word at a time"),
    ("if we:\n    mem = word", "one word at a time"),
])
def test_memory_misuse_is_reported(body, msg):
    raw = _raw("py_ram")
    _blk(raw, "k_write")["body"] = body
    issues = validate(Module(raw))
    assert issues and msg in issues[0].message


def test_memory_write_only_in_seq():
    raw = _raw("py_ram")
    _blk(raw, "k_word")["body"] = "mem[waddr] = word"
    assert any("only in seq blocks" in i.message for i in validate(Module(raw)))


def test_sv_only_width_expression_is_a_fragment_error_not_a_crash():
    """An SV expression that cannot be read as Python in the types of a Python fragment module is reported as a fragment error without killing the executor (2026-10-20 axis_async_fifo R6)."""
    raw = {"module": "m", "role": "module", "lang": "py", "params": [{"name": "DEPTH", "type": "int", "default": "16"}],
           "domains": [], "ports": [], "signals": [{"name": "p", "kind": "wire", "type": "logic [DEPTH'(3):0]"}], "blocks": []}
    errs = Module(raw).lower_errors
    assert errs and "local parameter" in errs[0][1]


def test_clog2_in_types_is_read_symbolically():
    """Read `$clog2(DEPTH)` of a frozen L1 port type (2026-10-22 axis_async_fifo R6: Python candidates failed every time because of this).
    The width is counted with the parameter value and `$clog2(DEPTH)` stays in the emitted cast."""
    from pipeline.ir.pyfrag import Lin, _const_expr, clog2, const_int
    assert [clog2(v) for v in (0, 1, 2, 3, 4, 1024, 1025)] == [0, 0, 1, 2, 2, 10, 11]
    assert const_int(_const_expr("$clog2(DEPTH)+1"), {"DEPTH": 1024}) == 11
    w = Lin.of(_const_expr("$clog2(DEPTH)"), {"DEPTH"}, {"DEPTH": 1024}) + Lin(const=1)
    assert w.sv() == "$clog2(DEPTH)+1" and w.value({"DEPTH": 1024}) == 11 and w.value({"DEPTH": 16}) == 5
    raw = {"module": "m", "role": "module", "lang": "py", "params": [{"name": "DEPTH", "type": "int", "default": "16"}],
           "domains": [], "ports": [], "signals": [{"name": "p", "kind": "wire", "type": "logic [$clog2(DEPTH):0]"}], "blocks": []}
    assert Module(raw).lower_errors == []


def _mod(ports, body, signals=()):
    return {"module": "t", "role": "module", "lang": "py", "params": [], "domains": [], "types": [], "signals": list(signals),
            "ports": ports, "blocks": [{"id": "c", "kind": "comb", "lang": "py", "reads": [], "writes": [], "body": body}],
            "functions": [], "assertions": []}


def test_pysim_respects_declared_lsb():
    """With declaration `[32:1]`, a[16:1] is the lower 16 bits as in SV. If the executor takes LSB as 0, a correct fragment fails the translator check
    (RTLLM adder_32bit cla16, op_split)."""
    raw = _mod([{"name": "a", "dir": "input", "type": "logic [32:1]"}, {"name": "lo", "dir": "output", "type": "logic [16:1]"},
                {"name": "b1", "dir": "output", "type": "logic"}, {"name": "asc", "dir": "input", "type": "logic [0:7]"},
                {"name": "msb", "dir": "output", "type": "logic"}], "lo = a[16:1]\nb1 = a[1]\nmsb = asc[0]")
    m = Module(raw)
    assert "lo = a[16:1]" in emit(m, {"t": m}).text   # emission unchanged
    sim = PySim(m)
    sim.set({"a": 0xABCD1234, "asc": 0x80})
    sim.settle()
    assert sim.val["lo"] == 0x1234 and sim.val["b1"] == 0 and sim.val["msb"] == 1


def test_pysim_slice_write_respects_declared_lsb():
    raw = _mod([{"name": "a", "dir": "input", "type": "logic [8:1]"}, {"name": "y", "dir": "output", "type": "logic [16:1]"}],
               "y = u(16, 0)\ny[8:1] = a\ny[16] = u(1, 1)")
    sim = PySim(Module(raw))
    sim.set({"a": 0x5A})
    sim.settle()
    assert sim.val["y"] == 0x805A


def test_out_of_range_constant_select_is_frag_error():
    """[63:48] on a 32-bit signal: emitted as is, the model (0) and RTL differ and it is misclassified as a generator bug (RTLLM adder_pipe_64bit)."""
    raw = _mod([{"name": "a", "dir": "input", "type": "logic [31:0]"}, {"name": "y", "dir": "output", "type": "logic [15:0]"}],
               "y = a[63:48]")
    wd = Widths.of(raw)
    with pytest.raises(FragError, match="declared range"):
        lower_body("y = a[63:48]", "comb", wd)
    with pytest.raises(FragError, match=r"a\[32\]"):
        lower_body("y = a[15:0]\ny[0] = a[32]", "comb", wd)
    assert "declared range" in " ".join(i.message for i in validate(Module(raw)))   # goes to the Author as a V4 item


def test_python_keyword_names_are_allowed_as_original_names():
    """Even if an original parameter is a Python reserved word such as `del`, it is read as is in width expressions and body (2026-12 dram_controller V4 error)."""
    from pipeline.ir.pyfrag import const_int, parse_body, parse_expr, type_width, _const_expr
    assert const_int(_const_expr("del-1"), {"del": 14}) == 13
    assert type_width("logic [del-1:0]", {"del": 14}, {}) == 14
    e = parse_expr("del - 1")
    assert e.left.id == "del"
    b = parse_body("from_ = 0\nif is_ok:\n    x = del + 1\n")
    assert b[1].body[0].value.left.id == "del"
    assert parse_expr("'del is a word'").value == "del is a word"
