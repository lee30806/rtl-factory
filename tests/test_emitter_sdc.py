import copy
import json
import shutil
import subprocess
import sys

import pytest

from pipeline.emitter.sdc import emit_sdc
from pipeline.emitter.sv import EmitError, emit
from pipeline.ir.model import Module
from pipeline.validator.checks import validate
from test_pipeline import LIB, ROOT, STUB


def _parser_with_sync():
    """pkt_parser plus an asynchronous input irq and a synchronizer cell (CDC lower in the hierarchy)."""
    raw = copy.deepcopy(LIB["pkt_parser"].raw)
    raw["ports"].append({"name": "irq", "dir": "input", "type": "logic", "domain": None})
    raw["ports"].append({"name": "irq_s", "dir": "output", "type": "logic", "domain": "sys", "kind": "wire"})
    raw["blocks"].append({"id": "s_irq", "kind": "cdc_sync", "src": "irq", "src_domain": None,
                          "dst": "irq_s", "dst_domain": "sys", "style": "2ff"})
    return raw


def _two_domain_top():
    top = copy.deepcopy(LIB["pkt_rx_top"].raw)
    top["domains"][0]["async_to"] = ["io"]
    top["domains"].append({"name": "io", "clock": "io_clk", "freq_mhz": 125, "edge": "pos",
                           "reset": {"port": "io_rst_n", "active": "low", "async": True}, "async_to": ["sys"]})
    top["ports"] += [{"name": "flag_io", "dir": "input", "type": "logic", "domain": "io"},
                     {"name": "flag_sys", "dir": "output", "type": "logic", "domain": "sys", "kind": "wire"},
                     {"name": "irq", "dir": "input", "type": "logic", "domain": None},
                     {"name": "irq_s", "dir": "output", "type": "logic", "domain": "sys", "kind": "wire"}]
    top["blocks"] = [{"id": "s_flag", "kind": "cdc_sync", "src": "flag_io", "src_domain": "io",
                      "dst": "flag_sys", "dst_domain": "sys", "style": "2ff"}]
    top["connections"] += [{"id": "c3", "from": "self.irq", "to": "u_parser.irq"},
                           {"id": "c4", "from": "u_parser.irq_s", "to": "self.irq_s"}]
    return top


def test_sdc_skeleton_clocks_groups_and_cdc():
    child = Module(_parser_with_sync())
    lib = {"pkt_parser": child}
    top = Module(_two_domain_top())
    assert validate(child, lib) == [] and validate(top, lib) == []
    sdc = emit_sdc(top, lib)
    assert "create_clock -name sys -period 2.0 [get_ports clk]" in sdc
    assert "create_clock -name io -period 8.0 [get_ports io_clk]" in sdc
    assert sdc.count("set_clock_groups -asynchronous -group [get_clocks io] -group [get_clocks sys]") == 1
    assert "# io -> sys: covered by the asynchronous clock group (u_s_flag/d)" in sdc and "set_max_delay" not in sdc
    assert "set_false_path -through [get_pins u_parser/irq] -to [get_pins u_parser/u_s_irq/d]" in sdc
    assert "set_false_path -from [get_ports irq]" not in sdc
    assert emit_sdc(top, lib) == sdc
    # CDC between domains not grouped as asynchronous is limited to one destination clock period.
    raw = _two_domain_top()
    for d in raw["domains"]:
        d.pop("async_to")
    sdc = emit_sdc(Module(raw), lib)
    assert "set_clock_groups" not in sdc
    assert "set_max_delay 2.0 -from [get_clocks io] -to [get_pins u_s_flag/d]" in sdc


def test_sdc_only_for_tops_and_missing_freq_is_reported():
    with pytest.raises(EmitError):
        emit_sdc(LIB["pkt_parser"], LIB)
    top = copy.deepcopy(LIB["pkt_rx_top"].raw)
    del top["domains"][0]["freq_mhz"]
    sdc = emit_sdc(Module(top), LIB)
    assert "create_clock" not in sdc and "no freq_mhz" in sdc


def _external_parser(tmp_path):
    """Register pkt_parser as existing hand-written (external) block. Its RTL is substituted by the emitted result."""
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "pkt_parser.sv").write_text(emit(LIB["pkt_parser"], LIB).text)
    raw = {k: copy.deepcopy(v) for k, v in LIB["pkt_parser"].raw.items() if k in ("module", "params", "domains", "ports")}
    raw.update(role="external", rtl_files=["rtl/pkt_parser.sv"])
    return raw


def test_external_is_referenced_not_emitted(tmp_path):
    ext = Module(_external_parser(tmp_path))
    assert validate(ext, {}) == [] and validate(LIB["pkt_rx_top"], {"pkt_parser": ext}) == []
    with pytest.raises(EmitError):
        emit(ext)
    (tmp_path / "ir").mkdir()
    (tmp_path / "pkt_parser.ir.json").write_text(json.dumps(ext.raw))
    (tmp_path / "ir" / "pkt_rx_top.ir.json").write_text(json.dumps(LIB["pkt_rx_top"].raw))
    out = tmp_path / "out"
    p = subprocess.run([sys.executable, "-m", "pipeline.emitter.sv", str(tmp_path / "pkt_parser.ir.json"),
                        str(tmp_path / "ir" / "pkt_rx_top.ir.json"), "-o", str(out)], cwd=ROOT, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert sorted(x.name for x in out.iterdir()) == ["filelist.f", "pkt_rx_top.sdc", "pkt_rx_top.srcmap.json", "pkt_rx_top.sv"]
    assert (out / "filelist.f").read_text().split() == [str((tmp_path / "rtl" / "pkt_parser.sv").resolve()),
                                                         str((out / "pkt_rx_top.sv").resolve())]
    if shutil.which("verilator"):  # absolute paths, so -f works from another directory
        r = subprocess.run(["verilator", "--lint-only", "-Wall", "-f", str(out / "filelist.f"), "--top-module", "pkt_rx_top"],
                           cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_emitted_two_domain_design_lints_clean(tmp_path):
    if not shutil.which("verilator"):
        pytest.skip("no verilator")
    lib = {"pkt_parser": Module(_parser_with_sync())}
    top = Module(_two_domain_top())
    for m in (lib["pkt_parser"], top):
        (tmp_path / f"{m.name}.sv").write_text(emit(m, {**lib, top.name: top}).text)
    (tmp_path / "sync_2ff.sv").write_text(STUB)
    # domain io is used only as the source of the synchronizer cell, so io_clk/io_rst_n appear unused. A limit of the test design, so turned off.
    r = subprocess.run(["verilator", "--lint-only", "-Wall", "-Wno-UNUSEDSIGNAL", "--top-module", "pkt_rx_top", "sync_2ff.sv",
                        "pkt_parser.sv", "pkt_rx_top.sv"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_sized_int_param_default_emitted_as_decimal(tmp_path):
    """Even when `parameter S = 8'd0` of the original header moves to int, write it in decimal so Verilator -Wall raises no width warning."""
    from pipeline.emitter.sv import param_default
    from pipeline.tb.gen import _param_header

    assert param_default({"type": "int", "default": "8'd0"}) == "0"
    assert param_default({"type": "int", "default": "6'h24"}) == "36"
    assert param_default({"type": "int", "default": "8'sh80"}) == "-128"
    assert param_default({"type": "logic [7:0]", "default": "8'd3"}) == "8'd3"
    assert param_default({"type": "int", "default": "4'bxx01"}) == "4'bxx01"
    assert _param_header({"params": [{"name": "S", "type": "int", "default": "8'd2"}]}) == "#(parameter int S = 2) "   # the harness wrapper too
    if not shutil.which("verilator"):
        pytest.skip("no verilator")
    raw = copy.deepcopy(LIB["pkt_parser"].raw)
    raw["params"] = [*raw.get("params", []), {"name": "S_IDLE", "type": "int", "default": "8'd0"},
                     {"name": "S_RUN", "type": "int", "default": "8'd1", "local": True}]
    m = Module(raw)
    (tmp_path / "pkt_parser.sv").write_text(emit(m, {m.name: m}).text)
    r = subprocess.run(["verilator", "--lint-only", "-Wall", "-Wno-UNUSEDPARAM", "--top-module", "pkt_parser", "pkt_parser.sv"],
                       cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_function_final_return_emitted_as_name_assignment(tmp_path):
    """Yosys cannot read `return` of a function (RTL-BenchLS origen_159737 c1). The last `return e;` is written as `<name> = e;`."""
    from pipeline.emitter.sv import _fn_body

    f = {"kind": "function", "name": "f", "body": "r = x;\nfor (int k = 0; k < 3; k++) begin\n  r = r + 8'd1;\nend\nreturn r;\n"}
    assert _fn_body(f).split("\n")[4] == "f = r;" and _fn_body(f).count("\n") == f["body"].count("\n")
    assert _fn_body({**f, "kind": "task"}) == f["body"]
    early = {"kind": "function", "name": "g", "body": "if (x) begin\n  return 1'b1;\nend\nreturn 1'b0;"}
    assert _fn_body(early) == "if (x) begin\n  return 1'b1;\nend\ng = 1'b0;"
    if not shutil.which("yosys"):
        pytest.skip("no yosys")
    src = ("module t(input logic [7:0] a, output logic [7:0] y);\n  function automatic logic [7:0] f(input logic [7:0] x);\n"
           "    logic [7:0] r;\n" + "\n".join("    " + ln for ln in _fn_body(f).splitlines()) + "\n  endfunction\n"
           "  assign y = f(a);\nendmodule\n")
    (tmp_path / "t.sv").write_text(src)
    r = subprocess.run(["yosys", "-q", "-p", "read_verilog -sv t.sv; prep -top t"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_instance_binding_of_int_param_emitted_as_decimal():
    """Binding `8'd0` to an int parameter of a child module is also written in decimal (RTL-BenchLS rtlpp_07499: the binding side remained and warned about width)."""
    child = {"module": "leaf", "role": "module", "params": [{"name": "S", "type": "int", "default": "0"}],
             "domains": [], "ports": [{"name": "a", "dir": "input", "type": "logic", "domain": None},
                                      {"name": "y", "dir": "output", "type": "logic", "domain": None, "kind": "wire"}],
             "blocks": [{"id": "k", "kind": "comb", "body": "y = a;", "reads": ["a"], "writes": ["y"]}]}
    top = {"module": "tp", "role": "module", "domains": [],
           "ports": [{"name": "a", "dir": "input", "type": "logic", "domain": None},
                     {"name": "y", "dir": "output", "type": "logic", "domain": None, "kind": "wire"}],
           "instances": [{"name": "u", "module": "leaf", "params": {"S": "8'd2"}}],
           "connections": [{"id": "c1", "from": "self.a", "to": "u.a"}, {"id": "c2", "from": "u.y", "to": "self.y"}]}
    lib = {"leaf": Module(child), "tp": Module(top)}
    assert "leaf #(.S(2)) u (" in emit(lib["tp"], lib).text


def test_fn_body_return_at_line_end():
    """Replace the `return` Yosys cannot read with assignment to the function name: also a last return at the end of a line (ChipVerilog fpu_div lzc53)."""
    from pipeline.emitter.sv import _fn_body
    f = {"kind": "function", "name": "lzc", "body": "r = 0; for (i = 0; i < 4; i = i + 1) begin if (x[i]) r = i; end return r;"}
    assert _fn_body(f).endswith("end lzc = r;")
    assert _fn_body({"kind": "function", "name": "g", "body": "if (a) return 1;\nr = 2;"}) == "if (a) return 1;\nr = 2;"
