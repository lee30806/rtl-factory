"""Deterministically emit SystemVerilog from IR (minimal Emitter, v0).

- Clock and reset ports are made from domains. The Emitter wraps the `always_ff` and reset branch of `seq` blocks.
- `fsm` is emitted as the state register `<state_name>_q` and next-state logic.
- `cdc_sync` is emitted as an instance of the project's standard synchronizer cell. Until cell names and ports are settled from in-house material,
  the temporary standard `sync_2ff #(WIDTH) (clk, rst_n, d, q)` is used (`stubs/sync_2ff.sv`). `gray` is the same cell with only the width given.
  Cell reset is active-low, so if the destination domain reset is active-high it is inverted when connected.
  `pulse` is `sync_pulse` and a `cdc_fifo` block is the `cdc_fifo` cell (`stubs/`). All are temporary standard cells to be replaced when in-house cells arrive.
  Cell reset follows the design reset style: a synchronous-reset design passes `ASYNC_RST(1'b0)` (the default is asynchronous).
- A domain's extra synchronous reset (`reset.extra`) is wrapped as `if (main reset) ... else if (extra reset) ... else body`.
- A `reset.synchronize` domain synchronizes the reset with the `rst_sync` cell and connects the synchronized reset to cells and instances of that domain.
- Clocks and resets of instances are connected only through `domain_map`.
- inout ports are declared `inout wire`, and a `tristate` block emits `assign pad = oe ? o : 'z; assign i = pad;`
  (open_drain is `oe ? '0 : 'z`, bit by bit if oe is as wide as pad).
- `functions` are emitted after the signal declarations as `function automatic`/`task automatic` (local variables `vars` declared before the body).
- `assertions` are emitted at the end of the module inside `` `ifndef SYNTHESIS `` as `<id>: assert property (@(<domain edge> <clock>) disable iff (<reset>) (<expr>))`.
  Reset is copied to the `<domain>_sva_rst` wire (using an asynchronous reset port directly in a property causes a Verilator SYNCASYNCNET warning).
  A failure does not stop the simulation but prints `[SVA] FAIL module=<module> id=<id> kind=<kind>` (Verify reads it from the log and reports it as that test's failure).
  `cover` is only emitted (counted as a user item in Verilator coverage builds).
- Each node gets a `// @ir <node>` comment, and a source map (node → line range) is produced.
  Fragments of `lang: py` modules get additional detail items with `py_line` (the Python line inside the fragment) per statement.
  Lines where IR values appear unchanged (fragment bodies, transition conditions, signal types, reset values, parameter and port declarations, pins fixed by connections)
  are recorded separately as detail items with `fragment: true`. The Classifier uses these to tell whether a lint error is inside a fragment or in the skeleton.

`external` modules are not emitted; their registered RTL files (`rtl_files`) go into the file list as is.
`top` and `block_top` also get an SDC skeleton (`sdc.py`).
`memory` blocks are emitted only for `impl: inferred` (array declaration). `macro` will be settled after the macro wrapper convention is received.

    python3 -m pipeline.emitter.sv <ir...> -o <dir>   # <module>.sv, .srcmap.json, .sdc, filelist.f
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pipeline.ir.model import Module, load_library

SYNC_CELL = {"module": "sync_2ff", "clk": "clk", "rst": "rst_n", "d": "d", "q": "q"}
PULSE_CELL = "sync_pulse"   # (src_clk, src_rst_n, dst_clk, dst_rst_n, d, q)
FIFO_CELL = "cdc_fifo"      # #(WIDTH, DEPTH) (src_clk, src_rst_n, src_valid, src_ready, src_data, dst_clk, dst_rst_n, dst_valid, dst_ready, dst_data)
RST_CELL = "rst_sync"       # (clk, rst_n, rst_n_sync)


class EmitError(Exception):
    pass


@dataclass
class Emitted:
    module: str
    text: str
    sourcemap: list[dict] = field(default_factory=list)  # {"node", "start", "end"[, "fragment", "py_line"]} (line numbers counted from 1)


class _Writer:
    def __init__(self):
        self.lines: list[str] = []
        self.map: list[dict] = []

    def line(self, s: str = "", frag: str | None = None, py: list[tuple[int, int, int]] | None = None) -> None:
        """With frag, record these line(s) in the source map as content of the LLM-written node `frag`.
        py is the per-statement line mapping of a Python fragment (line numbers within s)."""
        start = len(self.lines) + 1
        self.lines.extend(s.split("\n"))
        if frag:
            self.map.append({"node": frag, "start": start, "end": len(self.lines), "fragment": True})
            for a, b, pl in py or []:
                self.map.append({"node": frag, "start": start + a - 1, "end": start + b - 1, "fragment": True, "py_line": pl})

    def node(self, node: str):
        w = self

        class _Ctx:
            def __enter__(self):
                w.line(f"  // @ir {node}")
                self.start = len(w.lines) + 1

            def __exit__(self, *exc):
                w.map.append({"node": node, "start": self.start, "end": len(w.lines)})

        return _Ctx()


SIZED_RE = re.compile(r"^\s*(\d+)\s*'([sS]?)([bBoOdDhH])\s*([0-9a-fA-F_]+)\s*$")


def param_default(p: dict) -> str:
    """Sized literals of int parameters (such as `8'd0` in the original header) are written as the same decimal value, both in declaration defaults and instance bindings.
    Written as is, Verilator -Wall raises width warnings (WIDTHEXPAND) and E1 and the translator check fail (RTL-BenchLS rtlpp_07499, RTLLM alu)."""
    m = SIZED_RE.match(str(p["default"]))
    if p["type"] not in ("int", "integer") or not m:
        return p["default"]
    width, signed, base, digits = int(m.group(1)), bool(m.group(2)), m.group(3).lower(), m.group(4).replace("_", "")
    try:
        v = int(digits, {"b": 2, "o": 8, "d": 10, "h": 16}[base]) & ((1 << width) - 1)
    except ValueError:
        return p["default"]
    if signed and v >> (width - 1):
        v -= 1 << width
    return str(v) if -(1 << 31) <= v < (1 << 31) else p["default"]


RETURN_RE = re.compile(r"^(.*?)(?<![\w$])return\s+([^;]+);\s*$")


def _fn_body(f: dict) -> str:
    """Write the last statement `return e;` of a function body as `<name> = e;` (also when at the end of a line, as in `... end return r;`). Yosys (synthesis, equivalence grading) cannot read `return`.
    The line count is unchanged so fragment line mapping does not move. A `return` in the middle is left as is."""
    lines = f["body"].split("\n")
    last = max((i for i, ln in enumerate(lines) if ln.strip()), default=None)
    if f["kind"] == "function" and last is not None and (m := RETURN_RE.match(lines[last])):
        lines[last] = f'{m.group(1)}{f["name"]} = {m.group(2)};'
    return "\n".join(lines)


def _decl(type_: str, name: str) -> str:
    """Make a declaration from a type string such as `logic [7:0]` and a name."""
    return f"{type_} {name};"


def _reset_cond(dom: dict) -> str:
    r = dom["reset"]
    return f'!{r["port"]}' if r["active"] == "low" else r["port"]


def _extra_cond(dom: dict) -> str | None:
    """Extra synchronous reset condition (None if there is none)."""
    xs = dom["reset"].get("extra", [])
    return " || ".join(f'!{x["port"]}' if x["active"] == "low" else x["port"] for x in xs) or None


def _rst_n(m: Module, dom: dict) -> str:
    """Expression using the domain reset as active-low inside this module. A domain synchronized inside the block uses the synchronized net. A domain without reset is 1."""
    if not dom.get("reset"):
        return "1'b1"
    if dom["reset"].get("synchronize"):
        return m.synced_reset(dom["name"])
    r = dom["reset"]
    return r["port"] if r["active"] == "low" else f'!{r["port"]}'


def _cell_params(m: Module, prm: list[str] | None = None) -> str:
    """Parameter list of a standard cell. In a synchronous-reset design cells use synchronous reset too (ASYNC_RST=0)."""
    prm = [*(prm or []), *([".ASYNC_RST(1'b0)"] if m.reset_async() is False else [])]
    return f' #({", ".join(prm)})' if prm else ""


def _sensitivity(dom: dict, has_reset: bool = True) -> str:
    edge = "posedge" if dom["edge"] == "pos" else "negedge"
    s = f'{edge} {dom["clock"]}'
    r = dom.get("reset")
    if has_reset and r and r["async"]:
        s += f' or {"negedge" if r["active"] == "low" else "posedge"} {r["port"]}'
    return s


def _indent(body: str, n: int) -> str:
    pad = " " * n
    return "\n".join(pad + ln.strip() for ln in body.strip().split("\n"))


def _seq(w: _Writer, m: Module, dom: dict, resets: list[tuple[str, str, str]], body: str, body_node: str | None) -> None:
    """resets: (name, reset value, node the reset value came from)."""
    has_rst = bool(resets and dom.get("reset"))
    w.line(f"  always_ff @({_sensitivity(dom, has_reset=has_rst)}) begin")
    if has_rst:   # reset values of domains without reset are blocked by V7
        width = max(len(n) for n, _, _ in resets)
        for kw, cond in (("if", _reset_cond(dom)), ("end else if", _extra_cond(dom))):
            if cond is None:
                continue
            w.line(f"    {kw} ({cond}) begin")
            for name, val, src in resets:
                w.line(f"      {name.ljust(width)} <= {val};", frag=src)
        w.line("    end else begin")
        w.line(_indent(body, 6), frag=body_node, py=m.py_lines.get(body_node))
        w.line("    end")
    else:
        w.line(_indent(body, 4), frag=body_node, py=m.py_lines.get(body_node))
    w.line("  end")


def _fsm(w: _Writer, m: Module, b: dict) -> None:
    dom = m.domains[b["domain"]]
    q, d = f'{b["state_name"]}_q', f'{b["state_name"]}_d'
    _seq(w, m, dom, [(q, b["reset_state"], f'blocks/{b["id"]}/reset_state')], f"{q} <= {d};", None)
    w.line("  always_comb begin")
    w.line(f"    {d} = {q};")
    w.line(f"    case ({q})")
    by_from: dict[str, list[dict]] = {}
    for t in b["transitions"]:
        by_from.setdefault(t["from"], []).append(t)
    for st, trs in by_from.items():
        w.line(f"      {st}: begin")
        for i, t in enumerate(trs):  # array order is priority
            kw = "if" if i == 0 else "else if"
            w.line(f'        {kw} ({t["cond"]}) {d} = {t["to"]};  // @ir {t["id"]}',
                   frag=f'blocks/{b["id"]}/transitions/{t["id"]}')
        w.line("      end")
    w.line("      default: ;")
    w.line("    endcase")
    w.line("  end")


def _parent_type(t: str, child: Module, inst: dict) -> str:
    """Express a child port type in parent terms: replace child parameters with the values the instance gives (child defaults if none).
    The parent module has no child parameter names, so using them as is would break the wire declaration."""
    vals = {p["name"]: str(inst.get("params", {}).get(p["name"], p["default"])) for p in child.params}
    if not vals:
        return t
    return re.sub(r"\b(" + "|".join(map(re.escape, vals)) + r")\b", lambda x: f"({vals[x.group(1)]})", t)


def _instance_nets(m: Module, library: dict[str, Module]) -> tuple[dict[tuple[str, str], tuple[str, str]], list[tuple[str, str, str]]]:
    """(instance, child port) → (parent net name, connection id). Nets between instances are declared as new wires."""
    from pipeline.validator.checks import _endpoint_ports  # uses the same endpoint interpretation

    nets: dict[tuple[str, str], tuple[str, str]] = {}
    wires: list[tuple[str, str, str]] = []
    resolved = []
    for c in m.connections:
        ends = [_endpoint_ports(m, c[k], library) for k in ("from", "to")]
        if not all(ends):
            raise EmitError(f'connections/{c["id"]}: cannot resolve the endpoint (Validator V2 must pass first)')
        resolved.append((c, ends, [c[k].split(".", 1)[0] for k in ("from", "to")]))
    # if an instance output also goes to a parent port, use that port name as the net name. Other instances reading the same output
    # must use that name too (a separate wire would have no driver)
    alias: dict[tuple[str, str], str] = {}
    for c, ends, owners in resolved:
        for (da, na), (db, nb) in zip(*ends):
            if owners[0] == "self" and db == "output":
                alias[(owners[1], nb)] = na
            elif owners[1] == "self" and da == "output":
                alias[(owners[0], na)] = nb
    declared = set()
    for c, ends, owners in resolved:
        for (da, na), (db, nb) in zip(*ends):
            if owners[0] == "self" or owners[1] == "self":
                self_name = na if owners[0] == "self" else nb
                inst, port = (owners[1], nb) if owners[0] == "self" else (owners[0], na)
                nets[(inst, port)] = (self_name, c["id"])
            else:
                # make a wire named after the output-side instance port (the parent port name if it also leaves through a parent port).
                src_i, src_p = (owners[0], na) if da == "output" else (owners[1], nb)
                net = alias.get((src_i, src_p), f"{src_i}_{src_p}")
                if (src_i, src_p) not in alias and net not in declared:
                    declared.add(net)
                    inst = next(i for i in m.instances if i["name"] == src_i)
                    child = library[inst["module"]]
                    wires.append((_parent_type(child.port(src_p).type, child, inst), net, c["id"]))
                nets[(owners[0], na)] = (net, c["id"])
                nets[(owners[1], nb)] = (net, c["id"])
    return nets, wires


def function_head(f: dict) -> str:
    """`function automatic <ret> name(input <type> a, ...);` or `task automatic name(...);`."""
    args = ", ".join(f'{a["dir"]} {a["type"]} {a["name"]}' for a in f["args"])
    kw = f'function automatic {f["ret"]}' if f["kind"] == "function" else "task automatic"
    return f'{kw} {f["name"]}({args});'


def function_tail(f: dict) -> str:
    return "endfunction" if f["kind"] == "function" else "endtask"


SVA_FAIL = "[SVA] FAIL"   # head of a failure report line. pipeline/verify/run.py looks for it in the log


def assertion_lines(m: Module, a: dict) -> list[str]:
    """One property line (and failure report). Clock edge and disable iff come from the domain."""
    from pipeline.validator.checks import sva_reset
    dom = m.domains[a["domain"]]
    edge = "posedge" if dom["edge"] == "pos" else "negedge"
    dis = f" disable iff ({sva_reset(a['domain'])})" if dom.get("reset") and a.get("reset_disable", True) else ""
    head = f'{a["id"]}: {a["kind"]} property (@({edge} {dom["clock"]}){dis} ({a["expr"]}))'
    if a["kind"] == "cover":
        return [f"{head};"]
    return [f"{head}", f'  else begin $display("{SVA_FAIL} module={m.name} id={a["id"]} kind={a["kind"]} at %m"); $fflush(); end']


def storage_or_port_type(m: Module, name: str) -> str:
    st = m.storage().get(name)
    if st is not None:
        return st.type
    p = m.port(name)
    return p.type if p else "logic"


def _stated_two_clock(m: Module, memory: str) -> bool:
    writers = [b for b in m.blocks if b["kind"] == "seq" and memory in b.get("writes", [])]
    return len({b["domain"] for b in writers}) > 1 and any(c.get("method") == "stated" for b in writers for c in b.get("crossing", []))


def emit(m: Module, library: dict[str, Module] | None = None) -> Emitted:
    if m.role == "external":
        raise EmitError(f"{m.name}: external modules are not emitted. rtl_files are referenced as they are")
    library = {**(library or {}), m.name: m}
    w = _Writer()
    w.line(f"// Generated from IR module '{m.name}'. Do not edit; change the IR and re-emit.")
    params = [p for p in m.params if not p.get("local")]
    if params:
        w.line(f"module {m.name} #(")
        for i, p in enumerate(params):
            w.line(f'  parameter {p["type"]} {p["name"]} = {param_default(p)}' + ("," if i < len(params) - 1 else ""),
                   frag=f'params/{p["name"]}')
        w.line(") (")
    else:
        w.line(f"module {m.name} (")
    for i, p in enumerate(m.ports):
        src = f"domains/{p.domain}" if p.derived else f"ports/{p.bundle or p.name}"
        typ = ("wire" + p.type[len("logic"):]) if p.dir == "inout" and p.type.startswith("logic") else p.type
        w.line(f"  {p.dir.ljust(6)} {typ} {p.name}" + ("," if i < len(m.ports) - 1 else ""), frag=src)
    w.line(");")

    for p in m.params:
        if p.get("local"):
            w.line(f'  localparam {p["type"]} {p["name"]} = {param_default(p)};', frag=f'params/{p["name"]}')
    for t in m.types:
        with w.node(f'types/{t["name"]}'):
            if t["kind"] == "enum":
                base = f'{t["base"]} ' if t.get("base") else ""
                w.line(f'  typedef enum {base}{{{", ".join(t["members"])}}} {t["name"]};', frag=f'types/{t["name"]}')
            else:
                fields = " ".join(f'{f["type"]} {f["name"]};' for f in t["fields"])
                w.line(f'  typedef struct packed {{ {fields} }} {t["name"]};', frag=f'types/{t["name"]}')
    for s in m.signals:
        w.line(f"  {_decl(s.type, s.name + s.dims)}", frag=f"signals/{s.name}")
    for b in m.blocks:
        if b["kind"] == "fsm":
            w.line(f'  {b["state_type"]} {b["state_name"]}_q, {b["state_name"]}_d;')
        elif b["kind"] == "memory":
            if b["impl"] != "inferred":
                raise EmitError(f'blocks/{b["id"]}: memory impl {b["impl"]} is emitted after receiving the macro wrapper convention')
            with w.node(f'blocks/{b["id"]}'):
                stated = _stated_two_clock(m, b["name"])
                if stated:   # the original specification asks for writes on two clocks (quoted on the writing block)
                    w.line("  /* verilator lint_off MULTIDRIVEN */")
                w.line(f'  {b["word_type"]} {b["name"]} [{b["depth"]}];', frag=f'blocks/{b["id"]}')
                if stated:
                    w.line("  /* verilator lint_on MULTIDRIVEN */")
                if b.get("init"):
                    w.line(f'  initial for (int rtlf_i = 0; rtlf_i < {b["depth"]}; rtlf_i++) {b["name"]}[rtlf_i] = {b["init"]};',
                           frag=f'blocks/{b["id"]}')

    nets, wires = _instance_nets(m, library) if m.instances else ({}, [])
    for type_, name, cid in wires:
        w.line(f"  {_decl(type_, name)}", frag=f"connections/{cid}")
    w.line()
    for f in m.functions:
        node = f'functions/{f["name"]}'
        with w.node(node):
            w.line(f"  {function_head(f)}", frag=node)
            for v in f.get("vars", []):
                w.line(f'    {_decl(v["type"], v["name"])}', frag=node)
            w.line(_indent(_fn_body(f), 4), frag=f"{node}/body", py=m.py_lines.get(f"{node}/body"))
            w.line(f"  {function_tail(f)}")
        w.line()

    for d in m.domains.values():
        if (d.get("reset") or {}).get("synchronize"):
            with w.node(f'domains/{d["name"]}/reset'):
                r = d["reset"]
                src = r["port"] if r["active"] == "low" else f'!{r["port"]}'
                w.line(f"  logic {m.synced_reset(d['name'])};")
                w.line(f'  {RST_CELL} u_rst_sync_{d["name"]} (.clk({d["clock"]}), .rst_n({src}), .rst_n_sync({m.synced_reset(d["name"])}));')
            w.line()

    for p in m.ports:
        if p.forward:
            w.line(f"  assign {p.name} = {p.forward};", frag=f"ports/{p.bundle or p.name}")
            w.line()

    storage = m.storage()
    for b in m.blocks:
        if b["kind"] == "memory":
            continue  # emitted in the declarations
        node = f'blocks/{b["id"]}'
        with w.node(node):
            if b["kind"] == "comb":
                w.line("  always_comb begin")
                w.line(_indent(b["body"], 4), frag=f"{node}/body", py=m.py_lines.get(f"{node}/body"))
                w.line("  end")
            elif b["kind"] == "seq":
                resets = [(n, storage[n].reset, f'{"ports" if storage[n].origin == "port" else "signals"}/{n}')
                          for n in b["writes"] if storage[n].reset is not None]
                _seq(w, m, m.domains[b["domain"]], resets, b["body"], f"{node}/body")
            elif b["kind"] == "fsm":
                _fsm(w, m, b)
            elif b["kind"] == "cdc_sync" and b["style"] == "pulse":
                s, d = m.domains[b["src_domain"]], m.domains[b["dst_domain"]]
                w.line(f'  {PULSE_CELL}{_cell_params(m)} u_{b["id"]} (.src_clk({s["clock"]}), .src_rst_n({_rst_n(m, s)}), '
                       f'.dst_clk({d["clock"]}), .dst_rst_n({_rst_n(m, d)}), .d({b["src"]}), .q({b["dst"]}));')
            elif b["kind"] == "cdc_sync":
                dom = m.domains[b["dst_domain"]]
                c = SYNC_CELL
                prm = _cell_params(m, [f'.WIDTH($bits({b["dst"]}))'] if b["style"] == "gray" else [])
                w.line(f'  {c["module"]}{prm} u_{b["id"]} (.{c["clk"]}({dom["clock"]}), .{c["rst"]}({_rst_n(m, dom)}), '
                       f'.{c["d"]}({b["src"]}), .{c["q"]}({b["dst"]}));')
            elif b["kind"] == "cdc_fifo":
                s, d, a, z = m.domains[b["src_domain"]], m.domains[b["dst_domain"]], b["src"], b["dst"]
                prm = _cell_params(m, [f'.WIDTH($bits({z["data"]}))', f'.DEPTH({b["depth"]})'])
                w.line(f'  {FIFO_CELL}{prm} u_{b["id"]} (')
                w.line(f'    .src_clk({s["clock"]}), .src_rst_n({_rst_n(m, s)}), .src_valid({a["valid"]}), '
                       f'.src_ready({a["ready"]}), .src_data({a["data"]}),')
                w.line(f'    .dst_clk({d["clock"]}), .dst_rst_n({_rst_n(m, d)}), .dst_valid({z["valid"]}), '
                       f'.dst_ready({z["ready"]}), .dst_data({z["data"]}));')
            elif b["kind"] == "tristate":
                pad, oe = b["pad"], b["oe"]
                drive = b["o"] if b["style"] == "push_pull" else "'0"
                if "".join(storage_or_port_type(m, oe).split()) in ("logic", "bit"):
                    w.line(f"  assign {pad} = {oe} ? {drive} : 'z;")
                else:   # enable per bit
                    w.line(f"  for (genvar k_{b['id']} = 0; k_{b['id']} < $bits({pad}); k_{b['id']}++) begin : g_{b['id']}")
                    bit = f"{b['o']}[k_{b['id']}]" if b["style"] == "push_pull" else "1'b0"
                    w.line(f"    assign {pad}[k_{b['id']}] = {oe}[k_{b['id']}] ? {bit} : 1'bz;")
                    w.line("  end")
                w.line(f"  assign {b['i']} = {pad};")
            else:
                raise EmitError(f"{node}: the v0 Emitter does not emit {b['kind']} blocks")
        w.line()

    for inst in m.instances:
        child = library[inst["module"]]
        conns: list[tuple[str, str | None]] = []  # (pin connection, node that determined that line)
        pins: set[str] = set()   # clock and reset ports shared between child domains only once (V2 checks they are the same net)
        for cd, dom in child.domains.items():
            pd = m.domains[inst["domain_map"][cd]]
            cr, pr = dom.get("reset"), pd.get("reset") or {}
            pins_ = [(dom["clock"], pd["clock"])]
            if cr:   # V2 blocks connecting a child domain with reset to a parent domain without reset
                prst = pr.get("port")
                if pr.get("synchronize"):   # synchronized reset (active-low) converted to the child polarity
                    prst = m.synced_reset(pd["name"]) if cr["active"] == "low" else f'!{m.synced_reset(pd["name"])}'
                # the number and polarity of extra resets are checked by V2
                pins_ += [(cr["port"], prst), *((cx["port"], px["port"]) for cx, px in zip(cr.get("extra", []), pr.get("extra", [])))]
            for cport, net in pins_:
                if cport not in pins:
                    pins.add(cport)
                    conns.append((f".{cport}({net})", None))
        for p in child.ports:
            if not p.derived:
                net, cid = nets.get((inst["name"], p.name), ("", None))
                # an unconnected pin is fixed by adding a connection.
                conns.append((f'.{p.name}({net})', f"connections/{cid}" if cid else "connections"))
        ctype = {cp["name"]: cp["type"] for cp in child.params}
        prm = ", ".join(f".{k}({param_default({'type': ctype.get(k, ''), 'default': v})})" for k, v in inst.get("params", {}).items())
        with w.node(f'instances/{inst["name"]}'):
            head = f'  {child.name} #({prm}) {inst["name"]} (' if prm else f'  {child.name} {inst["name"]} ('
            w.line(head)
            for i, (c, src) in enumerate(conns):
                w.line("    " + c + ("," if i < len(conns) - 1 else ""), frag=src)
            w.line("  );")
        w.line()
    if m.assertions:
        from pipeline.validator.checks import sva_reset
        w.line("`ifndef SYNTHESIS")
        for d in sorted({a["domain"] for a in m.assertions if m.domains[a["domain"]].get("reset")}):
            r = m.domains[d]["reset"]
            act = " || ".join([_reset_cond(m.domains[d]), *([_extra_cond(m.domains[d])] if r.get("extra") else [])])
            w.line(f"  wire {sva_reset(d)} = {act};")
        for a in m.assertions:
            node = f'assertions/{a["id"]}'
            with w.node(node):
                w.line("\n".join("  " + x for x in assertion_lines(m, a)), frag=node)
        w.line("`endif")
        w.line()
    w.line("endmodule")
    return Emitted(m.name, "\n".join(w.lines) + "\n", w.map)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="emit IR → SystemVerilog")
    ap.add_argument("ir", nargs="+", help="IR JSON files (together with modules referenced by instances)")
    ap.add_argument("-o", "--out", required=True, help="output directory")
    ap.add_argument("--cells", nargs="*", default=[], help="standard cell RTL (synchronizer cells, etc.). Put at the front of the file list")
    args = ap.parse_args(argv)
    from pipeline.emitter.sdc import emit_sdc

    lib = load_library(args.ir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cells = [str(Path(c).resolve()) for c in args.cells]
    externals: list[str] = []
    files: list[str] = []
    for m in lib.values():
        if m.role == "external":
            externals += [str((m.path.parent / f).resolve()) for f in m.raw.get("rtl_files", [])]
            continue
        e = emit(m, lib)
        (out / f"{m.name}.sv").write_text(e.text, encoding="utf-8")
        (out / f"{m.name}.srcmap.json").write_text(json.dumps(e.sourcemap, indent=1), encoding="utf-8")
        files.append(str((out / f"{m.name}.sv").resolve()))
        if m.role in ("top", "block_top"):
            (out / f"{m.name}.sdc").write_text(emit_sdc(m, lib), encoding="utf-8")
        print(out / f"{m.name}.sv")
    # standard cells, external RTL, then emitted files. All absolute paths, so -f works from anywhere. Duplicates once.
    (out / "filelist.f").write_text("\n".join(dict.fromkeys(cells + externals + files)) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
