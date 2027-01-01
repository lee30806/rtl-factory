"""Validator V1~V5 and the entry point for running everything.

Every error has an IR node path (e.g. `blocks/k_cnt`, `signals/byte_cnt`).
V6~V11 are in `structure.py`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pyslang
from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from pipeline.ir.model import Module
from pipeline.validator import probe

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "schema" / "ir.schema.json").read_text(encoding="utf-8"))
_SCHEMA_V = Draft202012Validator(SCHEMA)

# IEEE 1800-2017 reserved words that are easy to use as identifiers
SV_KEYWORDS = set("""
alias always always_comb always_ff always_latch and assert assign assume automatic before begin bind bins binsof bit
break buf bufif0 bufif1 byte case casex casez cell chandle checker class clocking cmos config const constraint context
continue cover covergroup coverpoint cross deassign default defparam design disable dist do edge else end endcase
endchecker endclass endclocking endconfig endfunction endgenerate endgroup endinterface endmodule endpackage
endprimitive endprogram endproperty endspecify endsequence endtable endtask enum event eventually expect export extends
extern final first_match for force foreach forever fork forkjoin function generate genvar global highz0 highz1 if iff
ifnone ignore_bins illegal_bins implements implies import incdir include initial inout input inside instance int
integer interconnect interface intersect join join_any join_none large let liblist library local localparam logic
longint macromodule matches medium modport module nand negedge nettype new nexttime nmos nor noshowcancelled not
notif0 notif1 null or output package packed parameter pmos posedge primitive priority program property protected
pull0 pull1 pulldown pullup pulsestyle_ondetect pulsestyle_onevent pure rand randc randcase randsequence rcmos real
realtime ref reg reject_on release repeat restrict return rnmos rpmos rtran rtranif0 rtranif1 s_always s_eventually
s_nexttime s_until s_until_with scalared sequence shortint shortreal showcancelled signed small soft solve specify
specparam static string strong strong0 strong1 struct super supply0 supply1 sync_accept_on sync_reject_on table
tagged task this throughout time timeprecision timeunit tran tranif0 tranif1 tri tri0 tri1 triand trior trireg type
typedef union unique unique0 unsigned until until_with untyped use uwire var vectored virtual void wait wait_order
wand weak weak0 weak1 while wildcard wire with within wor xnor xor
""".split())


@dataclass(frozen=True)
class Issue:
    stage: str
    node: str
    message: str
    severity: str = "error"  # error | warning

    def __str__(self) -> str:
        tag = self.stage if self.severity == "error" else f"{self.stage} warning"
        return f"[{tag}] {self.node}: {self.message}"


def _pick_branch_error(e):
    """Among oneOf branches, pick the errors of the branch whose `kind` (or other const identifying field) matches."""
    branches: dict = {}
    for sub in e.context:
        branches.setdefault(sub.relative_schema_path[0], []).append(sub)
    matching = [errs for errs in branches.values()
                if not any(x.validator == "const" and len(x.relative_path) == 1 for x in errs)]
    if len(matching) == 1:
        return best_match(matching[0])
    return best_match(e.context)


# ---------------------------------------------------------------- V1
def v1_schema(m: Module) -> list[Issue]:
    out = []
    for e in sorted(_SCHEMA_V.iter_errors(m.raw), key=lambda e: list(map(str, e.absolute_path))):
        # a oneOf failure prints the whole node in the message, so report the nearest sub-error instead.
        if e.validator in ("oneOf", "anyOf") and e.context:
            e = _pick_branch_error(e)
        node = "/".join(map(str, e.absolute_path)) or "(root)"
        out.append(Issue("V1", node, e.message if len(e.message) < 160 else e.message[:157] + "..."))
    if out:
        return out  # if the format is wrong, name checks are meaningless

    names: dict[str, str] = {}

    def claim(name: str, node: str) -> None:
        if name in SV_KEYWORDS:
            out.append(Issue("V1", node, f"an SV reserved word cannot be used as a name: {name}"))
        if name in names:
            out.append(Issue("V1", node, f"duplicate name: {name} (first used at: {names[name]})"))
        else:
            names[name] = node

    for p in m.params:
        claim(p["name"], f'params/{p["name"]}')
    for d in m.domains.values():
        claim(d["name"], f'domains/{d["name"]}')
    for port in m.ports:
        if not port.derived:
            claim(port.name, f"ports/{port.name}")
    for name in {p.name for p in m.ports if p.derived}:
        if name not in names:
            claim(name, f"domains/{name}")
    for d in m.domains.values():
        if (d.get("reset") or {}).get("synchronize"):
            claim(m.synced_reset(d["name"]), f'domains/{d["name"]}/reset')
    for b in m.bundles:
        claim(b, f"ports/{b}")
    for t in m.types:
        claim(t["name"], f'types/{t["name"]}')
        for mem in t.get("members", []):
            claim(mem, f'types/{t["name"]}/{mem}')
    for s in m.signals:
        claim(s.name, f"signals/{s.name}")
    for s in m.state_regs():
        claim(s.name, f"blocks/{s.name}")
    for i in m.instances:
        claim(i["name"], f'instances/{i["name"]}')
    for f in m.functions:
        claim(f["name"], f'functions/{f["name"]}')
    for d in sorted({a["domain"] for a in m.assertions if a["domain"] in m.domains and m.domains[a["domain"]].get("reset")}):
        claim(sva_reset(d), f"domains/{d}")   # reset wire the Emitter uses in SVA disable iff
    for f in m.functions:   # arguments and local variables: no duplicates within the function and no hiding of module names
        local: set[str] = set()
        for v in [*f["args"], *f.get("vars", [])]:
            node = f'functions/{f["name"]}/{v["name"]}'
            if v["name"] in SV_KEYWORDS:
                out.append(Issue("V1", node, f'an SV reserved word cannot be used as a name: {v["name"]}'))
            elif v["name"] in local:
                out.append(Issue("V1", node, f'duplicate argument/local variable name: {v["name"]}'))
            elif v["name"] in names:
                out.append(Issue("V1", node, f'argument/local variable name clashes with another name in the module: {v["name"]} ({names[v["name"]]})'))
            local.add(v["name"])
    ids: set[str] = set()
    for b in m.blocks:
        for nid in [b["id"]] + [t["id"] for t in b.get("transitions", [])]:
            if nid in ids:
                out.append(Issue("V1", f"blocks/{b['id']}", f"duplicate id: {nid}"))
            ids.add(nid)
    for c in m.connections:
        if c["id"] in ids:
            out.append(Issue("V1", f'connections/{c["id"]}', f'duplicate id: {c["id"]}'))
        ids.add(c["id"])
    for a in m.assertions:
        if a["id"] in ids:
            out.append(Issue("V1", f'assertions/{a["id"]}', f'duplicate id: {a["id"]}'))
        ids.add(a["id"])
    return out


def sva_reset(dom: str) -> str:
    """Reset wire used in SVA `disable iff` (1 when reset is asserted). Using an asynchronous reset port directly in a property makes Verilator
    raise a SYNCASYNCNET warning, so it is copied to a wire."""
    return f"{dom}_sva_rst"


# ---------------------------------------------------------------- V2
def _endpoint_ports(m: Module, ep: str, library: dict[str, Module]) -> list[tuple[str, str]] | None:
    """Expand an endpoint into a list of (port direction, signal name). None if it cannot be interpreted."""
    owner, name = ep.split(".", 1)
    if owner == "self":
        if name in m.bundles:
            return [(s["dir"], s["name"]) for s in m.bundles[name]["signals"]]
        port = m.port(name)
        if port:
            return [(port.dir, port.name)]
        if name in {s.name for s in m.signals}:
            return [("signal", name)]
        return None
    inst = next((i for i in m.instances if i["name"] == owner), None)
    child = library.get(inst["module"]) if inst else None
    if not child:
        return None
    if name in child.bundles:
        return [(s["dir"], s["name"]) for s in child.bundles[name]["signals"]]
    port = child.port(name)
    return [(port.dir, port.name)] if port and not port.derived else None


def v2_refs(m: Module, library: dict[str, Module]) -> list[Issue]:
    out: list[Issue] = []
    doms = set(m.domains)

    def dom(d, node):
        if d is not None and d not in doms:
            out.append(Issue("V2", node, f"undefined domain: {d}"))

    out += _domain_relations(m)
    for b in m.blocks:   # standard cells (stubs/) operate only on the rising edge
        if b["kind"] in ("cdc_sync", "cdc_fifo"):
            negs = [b[k] for k in ("src_domain", "dst_domain") if m.domains.get(b.get(k) or "", {}).get("edge") == "neg"]
            if negs:
                out.append(Issue("V2", f'blocks/{b["id"]}', f"synchronizer cells go only between rising edge domains (falling edge domain: {negs})"))
    tri = {}
    for b in m.blocks:
        if b["kind"] == "tristate":
            tri.setdefault(b["pad"], []).append(b["id"])
    for port in m.ports:
        if port.dir == "inout":
            if m.role not in ("top", "block_top"):
                out.append(Issue("V2", f"ports/{port.bundle or port.name}", f"inout ports are only allowed in top and block_top (split into o, oe, i in submodules): {port.name}"))
            elif port.bundle:
                out.append(Issue("V2", f"ports/{port.bundle}", f"inout ports are not put in bundles: {port.name}"))
            elif len(tri.get(port.name, [])) != 1:
                out.append(Issue("V2", f"ports/{port.name}", f"an inout port must be handled by one tristate block: {port.name} ({tri.get(port.name, [])})"))
    for b in m.blocks:
        if b["kind"] == "tristate" and m.role not in ("top", "block_top"):
            out.append(Issue("V2", f'blocks/{b["id"]}', "tristate blocks are only allowed in top and block_top"))
    for port in m.ports:
        if not port.derived:
            dom(port.domain, f"ports/{port.bundle or port.name}")
    for s in m.signals:
        dom(s.domain, f"signals/{s.name}")
    readable, storage = m.readable(), m.storage()
    for b in m.blocks:
        node = f'blocks/{b["id"]}'
        if b["kind"] in ("seq", "fsm"):
            dom(b.get("domain"), node)
        if b["kind"] == "memory":
            for mp in b["ports"]:
                dom(mp["domain"], f'{node}/ports/{mp["name"]}')
        if b["kind"] == "cdc_sync":
            dom(b["dst_domain"], node)
            dom(b["src_domain"], node)
            for k, pool in (("src", readable), ("dst", storage)):
                if b[k] not in pool:
                    out.append(Issue("V2", node, f"the signal {k} points to does not exist: {b[k]}"))
            types = {k: (storage[b[k]].type if b[k] in storage else next((p.type for p in m.ports if p.name == b[k]), None))
                     for k in ("src", "dst")}
            norm = {k: "".join(v.split()) if v else None for k, v in types.items()}
            if b["style"] in ("2ff", "pulse") and any(v not in (None, "logic", "bit") for v in norm.values()):
                out.append(Issue("V2", node, f'{b["style"]} synchronizes 1 bit only. For several bits, convert to Gray code and use style "gray" '
                                             f"or use cdc_fifo: {types}"))
            if b["style"] == "pulse" and b["src_domain"] is None:
                out.append(Issue("V2", node, "pulse makes a toggle with the sending clock, so src_domain is required"))
            if b["style"] == "gray" and None not in norm.values() and norm["src"] != norm["dst"]:
                out.append(Issue("V2", node, f"src and dst types of a gray synchronizer differ: {types}"))
        if b["kind"] == "tristate":
            dom(b["domain"], node)
            pad = m.port(b["pad"])
            if pad is None or pad.dir != "inout":
                out.append(Issue("V2", node, f'pad must be an inout port: {b["pad"]}'))
            for k in ("o", "oe"):
                if k in b and b[k] not in readable:
                    out.append(Issue("V2", node, f"the signal {k} points to does not exist: {b[k]}"))
            if b["i"] not in storage:
                out.append(Issue("V2", node, f'the signal i points to does not exist (an internal wire signal or an output port): {b["i"]}'))

            def ttyp(n):
                t = storage[n].type if n in storage else next((p.type for p in m.ports if p.name == n), None)
                return "".join(t.split()) if t else None
            want = ttyp(b["pad"])
            for k in ("o", "i"):
                if k in b and None not in (want, ttyp(b[k])) and ttyp(b[k]) != want:
                    out.append(Issue("V2", node, f"type of {k} differs from pad: {ttyp(b[k])} vs {want}"))
            if None not in (want, ttyp(b["oe"])) and ttyp(b["oe"]) not in ("logic", "bit", want):
                out.append(Issue("V2", node, f'oe must be 1 bit or as wide as pad: {ttyp(b["oe"])}'))
        if b["kind"] == "cdc_fifo":
            dom(b["src_domain"], node)
            dom(b["dst_domain"], node)
            for side, k, pool in (("src", "valid", readable), ("src", "data", readable), ("dst", "ready", readable),
                                  ("src", "ready", storage), ("dst", "valid", storage), ("dst", "data", storage)):
                if b[side][k] not in pool:
                    out.append(Issue("V2", node, f'the signal {side}.{k} points to does not exist: {b[side][k]}'))

            def typ(n):
                t = storage[n].type if n in storage else next((p.type for p in m.ports if p.name == n), None)
                return "".join(t.split()) if t else None
            if None not in (typ(b["src"]["data"]), typ(b["dst"]["data"])) and typ(b["src"]["data"]) != typ(b["dst"]["data"]):
                out.append(Issue("V2", node, f'src.data and dst.data types differ: {typ(b["src"]["data"])} vs {typ(b["dst"]["data"])}'))
            for side, k in (("src", "valid"), ("src", "ready"), ("dst", "valid"), ("dst", "ready")):
                if typ(b[side][k]) not in (None, "logic", "bit"):
                    out.append(Issue("V2", node, f"{side}.{k} must be 1 bit: {b[side][k]}"))
        for r in b.get("reads", []):
            if r not in readable:
                out.append(Issue("V2", node, f"signal in reads does not exist: {r}"))
        for w in b.get("writes", []):
            if w not in storage:
                out.append(Issue("V2", node, f"signal in writes does not exist (must be an output port or internal signal): {w}"))
        if b["kind"] == "fsm":
            if b["state_type"] not in m.type_names():
                out.append(Issue("V2", node, f'undefined type: {b["state_type"]}'))
            members = next((set(t["members"]) for t in m.types if t["name"] == b["state_type"] and t["kind"] == "enum"), set())
            for st in [b["reset_state"]] + [x for t in b["transitions"] for x in (t["from"], t["to"])]:
                if members and st not in members:
                    out.append(Issue("V2", node, f"state not in the state type: {st}"))
    for a in m.assertions:
        node = f'assertions/{a["id"]}'
        dom(a["domain"], node)
        for r in a["reads"]:
            if r not in readable:
                out.append(Issue("V2", node, f"signal in reads does not exist: {r}"))
    for inst in m.instances:
        node = f'instances/{inst["name"]}'
        child = library.get(inst["module"])
        if not child:
            out.append(Issue("V2", node, f'module not in the library: {inst["module"]}'))
            continue
        for k in inst.get("params", {}):
            if k not in {p["name"] for p in child.params}:
                out.append(Issue("V2", node, f'parameter not in {inst["module"]}: {k}'))
            elif any(p["name"] == k and p.get("local") for p in child.params):
                out.append(Issue("V2", node, f'{k} of {inst["module"]} is a localparam and cannot be overridden'))
        for cd, pd in inst["domain_map"].items():
            if cd not in child.domains:
                out.append(Issue("V2", node, f'domain not in {inst["module"]}: {cd}'))
            dom(pd, node)
        for cd in child.domains:
            if cd not in inst["domain_map"]:
                out.append(Issue("V2", node, f"child domain missing from domain_map: {cd}"))
        out += _domain_map_relations(m, child, inst, node)
    for c in m.connections:
        node = f'connections/{c["id"]}'
        ends = [_endpoint_ports(m, c[k], library) for k in ("from", "to")]
        for k, e in zip(("from", "to"), ends):
            if e is None:
                out.append(Issue("V2", node, f"cannot resolve the endpoint: {c[k]}"))
        if all(ends) and len(ends[0]) != len(ends[1]):
            out.append(Issue("V2", node, f"the two sides have different signal counts: {len(ends[0])} vs {len(ends[1])}"))
    return out


def _domain_relations(m: Module) -> list[Issue]:
    """Relations between domains: division (sync_to), same clock port, asynchronous (async_to), reset synchronization."""
    out: list[Issue] = []
    for d in m.domains.values():
        node = f'domains/{d["name"]}'
        s = d.get("sync_to")
        if s:
            ref = m.domains.get(s["domain"])
            if ref is None:
                out.append(Issue("V2", node, f'the domain sync_to points to does not exist: {s["domain"]}'))
            elif s["domain"] == d["name"]:
                out.append(Issue("V2", node, "sync_to points to itself"))
            elif ref.get("sync_to"):
                out.append(Issue("V2", node, f'chains of division are not used: {s["domain"]} also has sync_to. Use the division ratio directly from the reference domain'))
            elif d.get("freq_mhz") and ref.get("freq_mhz") and abs(d["freq_mhz"] * s["div"] - ref["freq_mhz"]) > 1e-6 * ref["freq_mhz"]:
                out.append(Issue("V2", node, f'freq_mhz({d["freq_mhz"]}) differs from {s["domain"]}({ref["freq_mhz"]}) / {s["div"]}'))
            if ref is not None and s["div"] > 1 and "neg" in (d["edge"], ref["edge"]):
                out.append(Issue("V2", node, "a division relation is only used between rising edge domains (divided clocks are rising edge aligned). "
                                             "A falling edge domain is grouped only with the same clock (div 1)"))
        for o in d.get("async_to", []):
            if o in m.domains and m.same_clock(d["name"], o):
                out.append(Issue("V2", node, f"a domain of the same clock group is in async_to: {o}"))
        r = d.get("reset")
        if r is None:
            continue   # domain without reset
        if r.get("synchronize"):
            if d["edge"] == "neg":
                out.append(Issue("V2", f"{node}/reset", "reset.synchronize is used only in rising edge domains (the standard cell rst_sync is rising edge)"))
            if m.role not in ("top", "block_top"):
                out.append(Issue("V2", f"{node}/reset", "reset.synchronize is only allowed in top and block_top (submodules receive the synchronized reset)"))
            if not r["async"]:
                out.append(Issue("V2", f"{node}/reset", "reset.synchronize is used only with an asynchronous reset (async: true)"))
        if r["port"] in {x["port"] for x in r.get("extra", [])}:
            out.append(Issue("V2", f"{node}/reset", f'the main reset port is used again as an extra reset: {r["port"]}'))
        if r["async"] != m.reset_async():
            out.append(Issue("V2", f"{node}/reset", "all resets of one design must be asynchronous or all synchronous: "
                                                    f"{'asynchronous' if r['async'] else 'synchronous'} reset domain and "
                                                    f"{'asynchronous' if m.reset_async() else 'synchronous'} reset domain are mixed"))
    # domains with the same clock port must be the same clock (same group, same division ratio)
    by_clock: dict[str, list[str]] = {}
    for d in m.domains.values():
        by_clock.setdefault(d["clock"], []).append(d["name"])
    for clk, names in by_clock.items():
        roots = {m.clock_root(n) for n in names}
        if len(roots) > 1:
            out.append(Issue("V2", f"domains/{names[1]}", f"domains {names} sharing clock port {clk} must be the same clock. "
                                                          "Group with the reference domain by sync_to (div 1)"))
    return out


def _domain_map_relations(m: Module, child: Module, inst: dict, node: str) -> list[Issue]:
    """Whether an instance's domain_map keeps the child's clock relations and reset configuration."""
    out: list[Issue] = []
    dm = inst["domain_map"]
    nets: dict[str, str] = {}   # child clock/reset port → parent net (if domains share a port it must be the same net)
    for cd, d in child.domains.items():
        pd = dm.get(cd)
        if pd not in m.domains:
            continue
        if d["edge"] != m.domains[pd]["edge"]:   # a child receives the clock port with its own edge, so the edge must match the parent domain
            out.append(Issue("V2", node, f'child domain {cd} ({d["edge"]} edge) is connected to domain {pd} with a different edge ({m.domains[pd]["edge"]} edge)'))
        pr, cr = m.domains[pd].get("reset"), d.get("reset")
        if cr and not pr:
            out.append(Issue("V2", node, f"child domain {cd} with reset is connected to domain {pd} without reset"))
            continue
        pr, cr = pr or {}, cr or {}
        if cr and cr["async"] != pr["async"]:
            out.append(Issue("V2", node, f"child domain {cd} ({'asynchronous' if cr['async'] else 'synchronous'} reset) is connected to "
                                         f"{'asynchronous' if pr['async'] else 'synchronous'} reset domain {pd} "
                                         "(one design uses one reset style)"))
        pairs = [(d["clock"], m.domains[pd]["clock"])]
        if cr:
            pairs += [(cr["port"], m.synced_reset(pd) if pr.get("synchronize") else pr["port"]),
                      *zip((x["port"] for x in cr.get("extra", [])), (x["port"] for x in pr.get("extra", [])))]
        for cport, pnet in pairs:
            if nets.setdefault(cport, pnet) != pnet:
                out.append(Issue("V2", node, f"different nets ({nets[cport]}, {pnet}) are connected to the domains sharing child port {cport}. "
                                             "Give each child domain its own port or connect to domains with the same clock and reset"))
        s = d.get("sync_to")
        if s and dm.get(s["domain"]) in m.domains:
            (ra, da), (rb, db) = m.clock_root(pd), m.clock_root(dm[s["domain"]])
            if ra != rb or da != db * s["div"]:
                out.append(Issue("V2", node, f'child domain {cd} is divided by {s["div"]} from {s["domain"]}, but the relation of the connected {pd} and '
                                             f'{dm[s["domain"]]} differs'))
        ce = [x["active"] for x in cr.get("extra", [])]
        pe = [x["active"] for x in pr.get("extra", [])]
        if ce != pe[:len(ce)]:   # a child can take only a leading part of the parent's extra resets (connected in order)
            out.append(Issue("V2", node, f"extra resets ({ce}) of child domain {cd} do not match extra resets ({pe}) of the connected {pd} "
                                         "(they must have the same polarity from the start of the parent's extra resets)"))
    return out


# ---------------------------------------------------------------- V3, V4
_FORBIDDEN = {"DelayControl": "delay(#)", "ProceduralForceStatement": "force", "ProceduralReleaseStatement": "release",
              "ProceduralAssignStatement": "procedural assign", "ProceduralDeassignStatement": "deassign"}
# constructs checked separately only in function/task bodies (the block's always_ff is itself a timing control statement, so not in the common list)
_FN_FORBIDDEN = {"TimingControlStatement": "timing control(@, #)", "WaitStatement": "wait", "WaitForkStatement": "wait fork"}


# system functions allowed in synthesizable RTL fragments (constant calculation and type conversion). Other `$...` (PLI, $display, $random, $time, etc.) are not synthesizable.
# SVA (`assertions`) is not looked at because the Emitter wraps it in `ifndef SYNTHESIS` (2026-10-22 user rule: no task or PLI in synthesis RTL).
SYNTH_SYSFUNCS = {"$clog2", "$bits", "$signed", "$unsigned", "$countones", "$onehot", "$onehot0",
                  "$size", "$high", "$low", "$left", "$right"}


def system_calls(node) -> list[str]:
    """Names of system functions and system tasks in the syntax tree (`$display`, etc.)."""
    found = []

    def visit(n):
        if str(getattr(n, "kind", "")).endswith("SystemName"):
            found.append(n.systemIdentifier.valueText)
        return pyslang.VisitAction.Advance

    node.visit(visit)
    return found


def _unsynth_calls(node) -> list[str]:
    return sorted({c for c in system_calls(node) if c not in SYNTH_SYSFUNCS})


def _kinds_in(node, kinds: dict[str, str]) -> list[str]:
    found = []

    def visit(n):
        k = str(getattr(n, "kind", "")).removeprefix("SyntaxKind.")
        if k in kinds:
            found.append(kinds[k])
        return pyslang.VisitAction.Advance

    node.visit(visit)
    return found


def invocations(node) -> list[tuple[str, object]]:
    """Calls in the syntax tree (name, InvocationExpression). System functions ($...) excluded."""
    out = []

    def visit(n):
        if str(getattr(n, "kind", "")).endswith("InvocationExpression"):
            left = n.left
            if hasattr(left, "identifier"):
                out.append((left.identifier.valueText, n))
        return pyslang.VisitAction.Advance

    node.visit(visit)
    return out


def call_args(inv) -> list:
    """Positional argument expressions of a call (syntax nodes). Arguments are wrapped in property expressions (SimplePropertyExpr, SimpleSequenceExpr), so unwrap them."""
    out = []
    for a in (inv.arguments.parameters if inv.arguments is not None else []):
        if not str(getattr(a, "kind", "")).endswith("OrderedArgument"):
            continue
        e = a.expr
        while str(e.kind).endswith(("SimplePropertyExpr", "SimpleSequenceExpr")):
            e = e.expr
        out.append(e)
    return out


def task_outputs(inv, dirs: list[str]) -> list:
    """Output argument expressions of a task call (syntax nodes)."""
    return [e for e, d in zip(call_args(inv), dirs) if d == "output"]


def _block_usage(node, tasks: dict[str, list[str]] | None = None) -> tuple[set[str], set[str], set[str], list[str]]:
    """(names written, names read, assignment kinds, forbidden constructs) extracted directly from the syntax tree.
    Given tasks (name → argument directions), output arguments of task calls also count as writes."""
    # range of the assignment target. Names inside are writes, but names in indexes (`[...]`) inside the target are reads.
    # if the target is a concatenation (`{a, b} <= ...`) each element is a write.
    lhs: list[tuple[int, int]] = []
    selects: list[tuple[int, int]] = []
    writes, reads, kinds, forbidden = set(), set(), set(), []

    def within(off: int, ranges) -> bool:
        return any(a <= off < b for a, b in ranges)

    def visit(n):
        k = str(getattr(n, "kind", "")).removeprefix("SyntaxKind.")
        if k in ("AssignmentExpression", "NonblockingAssignmentExpression"):
            kinds.add("nonblocking" if k.startswith("Nonblocking") else "blocking")
            r = n.left.sourceRange
            lhs.append((r.start.offset, r.end.offset))
        elif k == "InvocationExpression" and tasks and hasattr(n.left, "identifier") and n.left.identifier.valueText in tasks:
            kinds.add("blocking")   # a task output argument is copied blocking when the task ends
            for e in task_outputs(n, tasks[n.left.identifier.valueText]):
                lhs.append((e.sourceRange.start.offset, e.sourceRange.end.offset))
        elif k == "ElementSelect" and within(n.sourceRange.start.offset, lhs):
            selects.append((n.sourceRange.start.offset, n.sourceRange.end.offset))
        elif k in ("IdentifierName", "IdentifierSelectName"):
            name = n.identifier.valueText
            off = n.sourceRange.start.offset
            (writes if within(off, lhs) and not within(off, selects) else reads).add(name)
        elif k in _FORBIDDEN:
            forbidden.append(_FORBIDDEN[k])
        return pyslang.VisitAction.Advance

    node.visit(visit)
    return writes, reads, kinds, forbidden


def v3_v4(m: Module, library: dict[str, Module]) -> list[Issue]:
    pr = probe.build(m, library)
    tree, diags = probe.compile_probe(pr)
    out = [Issue(d.stage, d.node, d.message) for d in diags]
    blocks = {f'blocks/{b["id"]}': b for b in m.blocks}
    funcs = {f'functions/{f["name"]}': (i, f) for i, f in enumerate(m.functions)}
    order = {f["name"]: i for i, f in enumerate(m.functions)}
    tasks = m.tasks()
    for name in tasks:
        out.append(Issue("V4", f"functions/{name}", f"tasks are not used in synthesizable RTL (house rule): {name}. "
                                                    "Write it out in a comb block or change it to a function returning a value"))
    sm = tree.sourceManager
    signal_names = m.readable()
    module_names = signal_names | set(m.storage())

    def visit(n):
        k = str(getattr(n, "kind", "")).removeprefix("SyntaxKind.")
        if k in ("FunctionDeclaration", "TaskDeclaration"):
            _, node = pr.nodes[sm.getLineNumber(n.sourceRange.start) - 1]
            if node in funcs:
                out.extend(_function_checks(m, node, *funcs[node], n, order, tasks, module_names))
            return pyslang.VisitAction.Skip
        if k not in ("AlwaysCombBlock", "AlwaysFFBlock"):
            return pyslang.VisitAction.Advance
        line = sm.getLineNumber(n.sourceRange.start)
        _, node = pr.nodes[line - 1]
        b = blocks.get(node)
        if b is None:
            return pyslang.VisitAction.Skip
        writes, reads, kinds, forbidden = _block_usage(n.statement, tasks)
        for f in forbidden:
            out.append(Issue("V4", node, f"prohibited construct: {f}"))
        if bad := _unsynth_calls(n.statement):
            out.append(Issue("V4", node, f"unsynthesizable system function/PLI: {bad} (only constant functions {sorted(SYNTH_SYSFUNCS)})"))
        called = {name for name, _ in invocations(n.statement)}
        if b["kind"] != "comb" and called & set(tasks):
            out.append(Issue("V4", node, f"tasks are called only from comb blocks (seq uses functions): {sorted(called & set(tasks))}"))
        elif b["kind"] == "seq" and "blocking" in kinds:
            out.append(Issue("V4", node, "a seq block has a blocking assignment (=). Only non-blocking (<=) is allowed"))
        if b["kind"] == "comb" and "nonblocking" in kinds:
            out.append(Issue("V4", node, "a comb block has a non-blocking assignment (<=). Only blocking (=) is allowed"))
        declared_w, declared_r = set(b["writes"]), set(b["reads"])
        if writes != declared_w:
            extra, missing = sorted(writes - declared_w), sorted(declared_w - writes)
            out.append(Issue("V4", node, f"actual writes differ from writes (undeclared writes: {extra}, declared but not written: {missing})"))
        undeclared = sorted((reads & signal_names) - declared_r)
        if undeclared:
            out.append(Issue("V4", node, f"reads signals not in reads: {undeclared}"))
        return pyslang.VisitAction.Skip

    tree.root.visit(visit)
    # FSM conditions must also read only within reads.
    for b in m.blocks:
        if b["kind"] != "fsm":
            continue
        for tr in b["transitions"]:
            t = pyslang.SyntaxTree.fromText(f"module __c; wire w = ({tr['cond']}); endmodule")
            _, reads, _, _ = _block_usage(t.root)
            if bad := _unsynth_calls(t.root):
                out.append(Issue("V4", f'blocks/{b["id"]}/transitions/{tr["id"]}', f"unsynthesizable system function/PLI: {bad}"))
            undeclared = sorted((reads & signal_names) - set(b["reads"]))
            if undeclared:
                out.append(Issue("V4", f'blocks/{b["id"]}/transitions/{tr["id"]}', f"reads signals not in reads: {undeclared}"))
    # SVA expressions: no assignment, read only within reads
    for a in m.assertions:
        node = f'assertions/{a["id"]}'
        t = pyslang.SyntaxTree.fromText(f"module __a; logic __c; assert property (@(posedge __c) ({a['expr']})); endmodule")
        writes, reads, kinds, forbidden = _block_usage(t.root, tasks)
        if writes or kinds or forbidden:
            out.append(Issue("V4", node, f"the SVA expression has an assignment or prohibited construct ({sorted(writes)} {forbidden})"))
        if {name for name, _ in invocations(t.root)} & set(tasks):
            out.append(Issue("V4", node, "an SVA expression cannot call a task (functions only)"))
        undeclared = sorted((reads & signal_names) - set(a["reads"]))
        if undeclared:
            out.append(Issue("V4", node, f"reads signals not in reads: {undeclared}"))
    return out


def _function_checks(m: Module, node: str, idx: int, f: dict, n, order: dict[str, int], tasks: dict, module_names: set[str]) -> list[Issue]:
    """function/task body: no forbidden constructs, blocking only, no direct read or write of module signals, call only functions defined earlier (no recursion)."""
    out = []
    writes, reads, kinds, forbidden = _block_usage(n, tasks)
    for x in forbidden + _kinds_in(n, _FN_FORBIDDEN):
        out.append(Issue("V4", node, f"prohibited construct: {x}"))
    if bad := _unsynth_calls(n):
        out.append(Issue("V4", node, f"unsynthesizable system function/PLI: {bad} (only constant functions {sorted(SYNTH_SYSFUNCS)})"))
    if "nonblocking" in kinds:
        out.append(Issue("V4", node, f'the body of a {f["kind"]} uses only blocking (=)'))
    local = {v["name"] for v in [*f["args"], *f.get("vars", [])]}
    touched = sorted(((writes | reads) & module_names) - local)
    if touched:
        out.append(Issue("V4", node, f'the body of a {f["kind"]} reads or writes module signals directly (pass them as arguments): {touched}'))
    ins = {a["name"] for a in f["args"] if a["dir"] == "input"}
    if writes & ins:
        out.append(Issue("V4", node, f"writes to an input argument: {sorted(writes & ins)}"))
    for name, _ in invocations(n):
        if name == f["name"] or (name in order and order[name] > idx):
            out.append(Issue("V4", node, f"only previously defined functions are called (no recursion): {name}"))
        elif name in tasks:
            if f["kind"] == "function":
                out.append(Issue("V4", node, f"a function cannot call a task: {name}"))
    return out


# ---------------------------------------------------------------- V5
def v5_drivers(m: Module, library: dict[str, Module]) -> list[Issue]:
    if m.role == "external":
        return []  # behavior is in registered RTL. The pipeline does not verify external modules themselves.
    out: list[Issue] = []
    writers: dict[str, list[tuple[str, dict | None]]] = {}

    def add(name, node, block=None):
        writers.setdefault(name, []).append((node, block))

    for b in m.blocks:
        node = f'blocks/{b["id"]}'
        if b["kind"] in ("comb", "seq"):
            for w in b["writes"]:
                add(w, node, b)
        elif b["kind"] == "fsm":
            add(f'{b["state_name"]}_q', node, b)
        elif b["kind"] == "cdc_sync":
            add(b["dst"], node, b)
        elif b["kind"] == "cdc_fifo":
            for side, k in (("src", "ready"), ("dst", "valid"), ("dst", "data")):
                add(b[side][k], node, b)
        elif b["kind"] == "tristate":
            add(b["i"], node, b)
    for c in m.connections:
        ends = [_endpoint_ports(m, c[k], library) for k in ("from", "to")]
        if not all(ends):
            continue  # V2 reports it
        for (da, na), (db, nb) in zip(*ends, strict=False):
            # of two signals at the same position, the one producing a value drives the other.
            a_self, b_self = c["from"].startswith("self."), c["to"].startswith("self.")
            src_a = (da == "input") if a_self else (da == "output")
            src_b = (db == "input") if b_self else (db == "output")
            if src_a == src_b and "signal" not in (da, db):
                out.append(Issue("V5", f'connections/{c["id"]}', f"directions of {na} and {nb} do not match"))
                continue
            # an internal signal endpoint is decided by the other side: going to an instance input, the signal produces the value (synchronizer cell output → instance input)
            if da == "signal" and db != "signal":
                src_a = not src_b
            elif db == "signal" and da != "signal":
                src_b = not src_a
            sink, sink_self = (nb, b_self) if (src_a or db == "signal" and not src_b) else (na, a_self)
            if sink_self:
                add(sink, f'connections/{c["id"]}')
    storage = m.storage()
    sources = {p.name for p in m.ports if p.derived}
    forwarded = {p.name: p for p in m.ports if p.forward}
    for p in forwarded.values():
        node = f"ports/{p.bundle or p.name}"
        if p.forward not in sources:
            out.append(Issue("V5", node, f"forward of {p.name} must name a clock or reset port of this module ({sorted(sources)}): {p.forward}"))
        if p.kind == "reg":
            out.append(Issue("V5", node, f"a forwarding output is a wire: {p.name}"))
        add(p.name, node)
        for b in m.blocks:
            if p.name in b.get("reads", []) and p.name not in m.stated_clock_reads():
                out.append(Issue("V5", f'blocks/{b["id"]}', f"a forwarded clock or reset is not read in logic: {p.name}"))
    for p in m.ports:
        if p.dir == "input" and p.name in writers:
            out.append(Issue("V5", f"ports/{p.bundle or p.name}", f"write to an input port: {p.name}"))
    for name, s in storage.items():
        ws = writers.get(name, [])
        if s.origin == "memory":
            mnode = next(f'blocks/{b["id"]}' for b in m.blocks if b.get("name") == name and b["kind"] == "memory")
            wdoms = m.memory_domains(name, "write")
            for wnode, blk in ws:
                if blk is None or blk["kind"] != "seq" or blk.get("domain") not in wdoms:
                    out.append(Issue("V5", mnode, f"a memory can be written only by seq blocks of the write port domain ({sorted(wdoms)}): {wnode}"))
            if len(ws) > sum(1 for p in m.memories()[name]["ports"] if p["kind"] in ("write", "rw")):
                out.append(Issue("V5", mnode, f"more blocks write the memory than it has write ports: {[w for w, _ in ws]}"))
            continue
        node = f"ports/{name}" if s.origin == "port" else (f"signals/{name}" if s.origin == "signal" else f"blocks/{name}")
        if len(ws) == 0:
            out.append(Issue("V5", node, f"nothing drives: {name}"))
        elif len(ws) > 1:
            out.append(Issue("V5", node, f"several drivers: {name} ← {[w for w, _ in ws]}"))
        else:
            wnode, blk = ws[0]
            if s.kind == "reg":
                if blk is None or blk["kind"] not in ("seq", "fsm"):
                    out.append(Issue("V5", node, f"a reg can be written by only one seq block: {name} ← {wnode}"))
                elif s.domain != blk.get("domain"):
                    out.append(Issue("V5", node, f'domain of the reg ({s.domain}) differs from the domain of the writing block ({blk.get("domain")})'))
            elif blk is not None and blk["kind"] == "seq":
                out.append(Issue("V5", node, f"a seq block writes a wire: {name} ← {wnode}"))
    return out


def validate(m: Module, library: dict[str, Module] | None = None, upto: int = 10) -> list[Issue]:
    """Run steps V1 to upto (at most 10) on one module.

    For V1~V5, an error in an earlier step skips later ones. V6~V10 are independent and run together.
    V11 (freeze) is per whole design and is called separately as `structure.v11_frozen`.
    """
    from pipeline.validator import structure as st

    library = {**(library or {}), m.name: m}
    if m.lower_errors:   # lang: py fragments that could not be lowered to SV (fragment error, so V4). Before V1 because reads/writes are filled only after lowering
        return [Issue("V4", node, msg) for node, msg in m.lower_errors]
    out = v1_schema(m)
    if out or upto < 2:
        return out
    out = v2_refs(m, library)
    if out or upto < 3:
        return out
    out = v3_v4(m, library)
    if out or upto < 5:
        return out
    out = v5_drivers(m, library)
    if out or upto < 6:
        return out
    stages = [(6, lambda: st.v6_latch_loop(m, library)), (7, lambda: st.v7_reset(m)),
              (8, lambda: st.v8_domain(m, library)), (9, lambda: st.v9_fsm(m)),
              (10, lambda: st.v10_hierarchy(m, library))]
    st._PATH_CACHE.clear()
    for n, f in stages:
        if n <= upto:
            out += f()
    return out


def errors(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "error"]
