"""Generate the cocotb harness from L1.

- `<module>_harness.py`: harness settings made from L1 (domains, ports, bundles) only. The Verifier imports it in tests.
- `<module>_trace.json`: internal signals (L2) and domains to trace. Used only by the Verify tool, not given to the Verifier.

    python3 -m pipeline.tb.gen <ir.json> -o <harness dir> --trace-out <Verify-only dir>

The trace file must be written somewhere other than the directory given to the Verifier.

The only bundle protocol known now is `valid_ready` (the standard protocol list is settled by P0 material).
Signal names in a bundle ending with `..._valid` and `..._ready` are valid and ready; the rest are data.
"""
from __future__ import annotations

import argparse
import json
import pprint
import sys
from pathlib import Path

from pipeline.emitter.sv import param_default
from pipeline.ir.model import Module, load

DEFAULT_PERIOD_NS = 10.0


class GenError(Exception):
    pass


def _width1(type_: str) -> bool:
    return type_.strip() in ("logic", "bit", "reg", "wire")


def signal_widths(raw: dict) -> dict[str, int]:
    """Bit width of an L1 port signal. Computed with parameter defaults; 8 if it cannot be computed."""
    import re
    params = {p["name"]: int(p["default"]) for p in raw.get("params", []) if str(p["default"]).isdigit()}
    out = {}
    raw = pad_view(raw)   # inout ports become pad model ports
    for p in raw["ports"]:
        for s in p.get("signals", [p]):
            m = re.search(r"\[(.+?):(.+?)\]", s["type"])
            if not m:
                out[s["name"]] = 1
                continue
            try:
                out[s["name"]] = (eval(m.group(1), {"__builtins__": {}}, params)
                                  - eval(m.group(2), {"__builtins__": {}}, params) + 1)
            except Exception:
                out[s["name"]] = 8
    return out


def _bundle(p: dict) -> dict:
    if p["protocol"] != "valid_ready":
        raise GenError(f'ports/{p["bundle"]}: protocol unknown to the harness {p["protocol"]}')
    if p["role"] not in ("source", "sink"):
        raise GenError(f'ports/{p["bundle"]}: the role of valid_ready is source or sink ({p["role"]})')
    names = [s["name"] for s in p["signals"]]
    valid = [n for n in names if n.endswith("valid")]
    ready = [n for n in names if n.endswith("ready")]
    if len(valid) != 1 or len(ready) != 1:
        raise GenError(f'ports/{p["bundle"]}: cannot find one valid and one ready signal ({names})')
    return {"name": p["bundle"], "protocol": p["protocol"], "domain": p["domain"], "dut_drives": p["role"] == "source",
            "valid": valid[0], "ready": ready[0], "data": [n for n in names if n not in (valid[0], ready[0])]}


def harness_config(m: Module) -> dict:
    """Reads L1 only. With inout ports it reads the pad model view (pad_view) (the DUT slot gets the pad_top_sv wrapper).
    A combinational module without domains is read as the virtual clock view (comb_view) (the DUT slot gets the pad_top wrapper).
    pads are the inout port names the pad checker (simultaneous drive conflict) watches."""
    if not m.domains:
        m = Module(comb_view(m.raw))
    pads = [p["name"] for p in inout_ports(m.raw)]
    if pads:
        m = Module(pad_view(m.raw))
    clocks = {d["name"]: (d["clock"], round(1000.0 / d["freq_mhz"], 3) if d.get("freq_mhz") else DEFAULT_PERIOD_NS)
              for d in m.domains.values()}
    # domains without reset are not put in resets
    resets = {d["name"]: (d["reset"]["port"], 0 if d["reset"]["active"] == "low" else 1) for d in m.domains.values() if d.get("reset")}
    # divided domains: the harness aligns rising edges by base clock period (ps) × division ratio
    clock_sync = {d["name"]: (d["sync_to"]["domain"], d["sync_to"]["div"]) for d in m.domains.values() if d.get("sync_to")}
    extra_resets = {d["name"]: [(x["port"], 0 if x["active"] == "low" else 1) for x in d["reset"]["extra"]]
                    for d in m.domains.values() if (d.get("reset") or {}).get("extra")}
    bundles, outputs, inputs = [], [], []
    for p in m.raw["ports"]:
        if "bundle" in p:
            bundles.append(_bundle(p))
        elif p["dir"] == "output":
            outputs.append({"name": p["name"], "domain": p["domain"], "width": 1 if _width1(p["type"]) else 0})
        else:
            inputs.append(p["name"])
    port_domains = {p.name: p.domain for p in m.ports if not p.derived}
    cfg = {"module": m.name, "clocks": clocks, "resets": resets, "bundles": bundles, "outputs": outputs,
           "inputs": inputs, "port_domains": port_domains}
    if clock_sync:   # the harness of a single-clock block stays as before
        cfg["clock_sync"] = clock_sync
    neg = [d["name"] for d in m.domains.values() if d["edge"] == "neg"]
    if neg:   # falling-edge domain: inputs change at the rising edge and the DUT samples at the falling edge
        cfg["neg_edge"] = neg
    if pads:
        cfg["pads"] = pads
    if extra_resets:
        cfg["extra_resets"] = extra_resets
    return cfg


def trace_names(m: Module, library: dict[str, Module] | None = None) -> dict:
    """Trace settings. names: signal → domain (ports, internal signals, FSM states. Wires without a domain are read in samples of all domains).
    With library, instance ports are added as `<instance>.<port>` too (to narrow the cause module in Block Top).
    outputs: DUT output ports. Used when Verify compares per-seed results (T1).
    qualifiers: data output of a bundle the DUT drives → valid of that bundle. data values in cycles where valid is 0 are not compared.
    domains: clock domains. With two or more, T1 does no cycle comparison (the phase between domains changes with the seed).
    With inout ports or a combinational module a wrapper takes the DUT slot, so only wrapper ports are listed (internal signals are inside the wrapper and invisible)."""
    if inout_ports(m.raw) or not m.domains:
        v = Module(pad_view(comb_view(m.raw)))
        return {"names": {p.name: p.domain for p in v.ports if not p.derived}, "outputs": [p.name for p in v.ports if p.dir == "output"],
                "qualifiers": {}, "domains": sorted(v.domains)}
    names = {p.name: p.domain for p in m.ports if not p.derived}
    for s in m.signals + m.state_regs():
        names[s.name] = s.domain if s.kind == "reg" else None
    for inst in m.instances if library else []:
        child = library.get(inst["module"])
        for p in child.ports if child else []:
            if not p.derived:
                names[f'{inst["name"]}.{p.name}'] = inst.get("domain_map", {}).get(p.domain)
    qual = {}
    for p in m.raw["ports"]:
        if "bundle" in p and p.get("protocol") == "valid_ready" and p.get("role") == "source":
            b = _bundle(p)
            qual.update({d: b["valid"] for d in b["data"]})
    return {"names": names, "outputs": [p.name for p in m.ports if p.dir == "output"], "qualifiers": qual,
            "domains": sorted(m.domains)}


def harness_source(m: Module) -> str:
    cfg = pprint.pformat(harness_config(m), width=110, sort_dicts=False)
    return (f'"""Generated from IR L1 of \'{m.name}\'. Do not edit; change the IR and regenerate."""\n'
            "from pipeline.tb.lib import Harness\n\n"
            f"CFG = {cfg}\n\n\n"
            "def make(dut, model=None, *, name):\n"
            "    \"\"\"name is the test name. It becomes the result file name.\"\"\"\n"
            "    return Harness(dut, CFG, model, name=name)\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="L1 → cocotb harness")
    ap.add_argument("ir")
    ap.add_argument("-o", "--out", required=True, help="harness directory (given to the Verifier)")
    ap.add_argument("--trace-out", required=True, help="trace configuration directory (used only by Verify)")
    args = ap.parse_args(argv)
    m = load(args.ir)
    out, tout = Path(args.out), Path(args.trace_out)
    if out.resolve() == tout.resolve():
        ap.error("--trace-out must be a different directory from -o (so that L2 names are not visible to the Verifier)")
    out.mkdir(parents=True, exist_ok=True)
    tout.mkdir(parents=True, exist_ok=True)
    (out / f"{m.name}_harness.py").write_text(harness_source(m), encoding="utf-8")
    (tout / f"{m.name}_trace.json").write_text(json.dumps(trace_names(m), indent=1), encoding="utf-8")
    print(out / f"{m.name}_harness.py")
    return 0


# ---------------------------------------------------------------- inout pad model (P11)
PAD_SUFFIX = ("_pad_o", "_pad_oe", "_pad_val")


def inout_ports(raw: dict) -> list[dict]:
    return [p for p in raw.get("ports", []) if "bundle" not in p and p.get("dir") == "inout"]


def _param_header(raw: dict) -> str:
    """Parameter header of the wrapper (port types use IR parameters). All IR defaults (fixed settings)."""
    ps = raw.get("params", [])
    if not ps:
        return ""
    return "#(" + ", ".join(f'parameter {p["type"]} {_esc(p["name"])} = {param_default(p)}' for p in ps) + ") "


def _esc(name: str) -> str:
    """Original names that are SV reserved words become escaped identifiers (port `logic` of a Verilog original, etc.)."""
    from pipeline.validator.checks import SV_KEYWORDS
    return f"\\{name} " if name in SV_KEYWORDS else name


def pad_view(raw: dict) -> dict:
    """L1 with inout port P replaced by the outside device drive value P_pad_o (input), drive enable P_pad_oe (input) and pad value P_pad_val (output).
    The harness and differential simulation drive the pad wrapper (pad_wrapper_sv) with this L1."""
    pads = inout_ports(raw)
    if not pads:
        return raw
    names = {s["name"] for p in raw["ports"] for s in (p["signals"] if "bundle" in p else [p])}
    ports = []
    for p in raw["ports"]:
        if p in pads:
            new = [f"{p['name']}{s}" for s in PAD_SUFFIX]
            if names & set(new):
                raise GenError(f"ports/{p['name']}: pad model port names clash ({sorted(names & set(new))})")
            ports += [{"name": new[0], "dir": "input", "type": p["type"], "domain": p["domain"]},
                      {"name": new[1], "dir": "input", "type": "logic", "domain": p["domain"]},
                      {"name": new[2], "dir": "output", "type": p["type"], "domain": p["domain"], "kind": "wire"}]
        else:
            ports.append(p)
    return {**raw, "ports": ports}


def pad_wrapper_sv(raw: dict, inner: str, wrapper: str, params: dict[str, str] | None = None,
                   pin: dict[str, str] | None = None, inner_raw: dict | None = None) -> str:
    """Pad wrapper (and renamed port connections). The outside device drives weakly so the DUT value wins when the DUT drives. Each pad has a pull-up.
    pin: IR port name → port name of the inner module (when the original RTL name differs). params: parameters given to inner.
    inner_raw: L1 of the inner module (when raw is the harness view and ports differ, e.g. virtual clock of a combinational module)."""
    pin = pin or {}
    view = Module(pad_view(raw))
    pads = {p["name"]: p for p in inout_ports(raw)}
    decl = []
    for p in view.ports:
        rng = p.type[len("logic"):].strip() if p.type.startswith("logic") else p.type
        decl.append(f"  {p.dir} logic {rng} {p.name}".replace("  ", " ").rstrip())
    lines = [f"module {wrapper} {_param_header(raw)}(", ",\n".join(decl), ");"]
    for n, p in pads.items():
        rng = p["type"][len("logic"):].strip()
        lines += [f"  wire {rng} {n};".replace("  ", " "),
                  f"  assign (weak0, weak1) {n} = {n}_pad_oe ? {n}_pad_o : 'z;",
                  f"  for (genvar k = 0; k < $bits({n}); k++) begin : g_pu_{n}",
                  f"    pullup ({n}[k]);" if rng else f"    pullup ({n});",
                  "  end",
                  f"  assign {n}_pad_val = {n};"]
    m = Module(inner_raw or raw)
    conns = ", ".join(f".{_esc(pin.get(p.name, p.name))}({p.name})" for p in m.ports)
    pa = ", ".join(f".{_esc(k)}({v})" for k, v in (params or {}).items())
    lines.append(f"  {inner} {'#(' + pa + ') ' if pa else ''}u_dut ({conns});")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def merge_view(raw: dict, tri_split: dict[str, dict]) -> dict:
    """Turn the L1 of a child module with inout split into o/oe/i back into one inout port like the original (for module-wise comparison with the original)."""
    if not tri_split:
        return raw
    split = {v[k]: pad for pad, v in tri_split.items() for k in ("o", "oe", "i") if v.get(k)}
    ports, done = [], set()
    for p in raw["ports"]:
        pad = split.get(p.get("name"))
        if pad is None:
            ports.append(p)
        elif pad not in done:
            done.add(pad)
            i = next(q for q in raw["ports"] if q.get("name") == tri_split[pad]["i"])
            ports.append({"name": pad, "dir": "inout", "type": i["type"], "domain": i["domain"]})
    return {**raw, "ports": ports}


def merge_wrapper_sv(raw: dict, tri_split: dict[str, dict], wrapper: str) -> str:
    """Module wrapping a module with split ports back into an inout port (same drive as the original tristate assign)."""
    view = Module(merge_view(raw, tri_split))
    decl = []
    for p in view.ports:
        rng = p.type[len("logic"):].strip() if p.type.startswith("logic") else p.type
        kw = "inout wire" if p.dir == "inout" else f"{p.dir} logic"
        decl.append(f"  {kw} {rng} {p.name}".replace("  ", " ").rstrip())
    lines = [f"module {wrapper} {_param_header(raw)}(", ",\n".join(decl), ");"]
    pins = {}
    for pad, v in tri_split.items():
        t = next(q for q in raw["ports"] if q.get("name") == v["i"])["type"]
        oe_t = next(q for q in raw["ports"] if q.get("name") == v["oe"])["type"]
        lines.append(f"  {oe_t} {pad}_m_oe;")
        drive = "'0"
        if v.get("o"):
            lines.append(f"  {t} {pad}_m_o;")
            pins[v["o"]] = f"{pad}_m_o"
            drive = f"{pad}_m_o"
        pins[v["oe"]] = f"{pad}_m_oe"
        pins[v["i"]] = pad
        lines.append(f"  assign {pad} = {pad}_m_oe ? {drive} : 'z;")
    m = Module(raw)
    conns = ", ".join(f".{p.name}({pins.get(p.name, p.name)})" for p in m.ports)
    lines.append(f"  {raw['module']} u_split ({conns});")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


COMB_CLK = "tb_comb_clk"


def comb_view(raw: dict) -> dict:
    """L1 for running a combinational module without domains in the harness: all ports in the domain of one virtual clock (without reset).
    The wrapper (inner_raw of pad_wrapper_sv) does not connect this clock to the DUT. Returned as is if there are domains."""
    if raw.get("domains"):
        return raw
    if any(p.get("name") == COMB_CLK for p in raw.get("ports", [])):
        raise GenError(f"port name {COMB_CLK} clashes with the virtual clock of the harness")
    ports = [{**p, "domain": "comb"} for p in raw.get("ports", [])]
    return {**raw, "domains": [{"name": "comb", "clock": COMB_CLK, "edge": "pos"}], "ports": ports}


def pad_top(raw: dict, out_dir: Path) -> tuple[list[Path], str]:
    """Simulation top: the wrapper file and its name if there are inout ports or it is combinational (needing the harness virtual clock port),
    otherwise ([], module name)."""
    view = comb_view(raw)
    if not inout_ports(raw) and view is raw:
        return [], raw["module"]
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f'{raw["module"]}_pad_top'
    f = out_dir / f"{name}.sv"
    f.write_text(pad_wrapper_sv(view, raw["module"], name, inner_raw=raw), encoding="utf-8")
    return [f], name


if __name__ == "__main__":
    sys.exit(main())
