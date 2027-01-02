"""Validator V6~V11: latches and loops, reset, domains, FSM, hierarchy, freeze.

Assumes it receives only IR that passed V1~V5. Freeze (V11) is per whole design (library), not per module.
"""
from __future__ import annotations

import hashlib
import json
import re

import pyslang

from pipeline.ir.model import Module, frozen_l1
from pipeline.validator.cdc import safe_crossings
from pipeline.validator.checks import Issue, _block_usage, _endpoint_ports, call_args, task_outputs


# ---------------------------------------------------------------- common: combinational paths
def _ids(node) -> set[str]:
    out: set[str] = set()

    def visit(n):
        if str(getattr(n, "kind", "")).endswith(("IdentifierName", "IdentifierSelectName")):
            out.add(n.identifier.valueText)
        return pyslang.VisitAction.Advance

    node.visit(visit)
    return out


def assign_deps(body: str, tasks: dict[str, list[str]] | None = None) -> dict[str, set[str]]:
    """Signals each assignment target of a comb fragment depends on: signals of the right-hand side and of conditions (if, case) in the block.

    Conditions are collected over the whole block and attached to every assignment (conservative). More precise than block-level reads→writes, so
    an assignment such as `s_ready = 1'b1` that does not depend on inputs creates no path.
    A task call (tasks: name → argument directions) makes each output argument depend on the signals of the input arguments.
    """
    t = pyslang.SyntaxTree.fromText(f"module __d; always_comb begin\n{body}\nend endmodule")
    conds: set[str] = set()
    assigns: list[tuple[str, set[str]]] = []

    def visit(n):
        k = str(getattr(n, "kind", ""))
        if k.endswith("ConditionalStatement"):
            conds.update(_ids(n.predicate))
        elif k.endswith("CaseStatement"):
            conds.update(_ids(n.expr))
        elif k.endswith(("SyntaxKind.AssignmentExpression", "NonblockingAssignmentExpression")):
            left = n.left
            lhs = left.identifier.valueText if hasattr(left, "identifier") else next(iter(_ids(left)), None)
            if lhs:
                assigns.append((lhs, _ids(n.right)))
        elif k.endswith("InvocationExpression") and tasks and hasattr(n.left, "identifier") and n.left.identifier.valueText in tasks:
            dirs = tasks[n.left.identifier.valueText]
            outs = task_outputs(n, dirs)
            out_at = {o.sourceRange.start.offset for o in outs}
            ins = set()
            for e in call_args(n):
                if e.sourceRange.start.offset not in out_at:
                    ins |= _ids(e)
            for o in outs:
                lhs = o.identifier.valueText if hasattr(o, "identifier") else next(iter(_ids(o)), None)
                if lhs:
                    assigns.append((lhs, ins))
        return pyslang.VisitAction.Advance

    t.root.visit(visit)
    deps: dict[str, set[str]] = {}
    for lhs, rhs in assigns:
        deps.setdefault(lhs, set()).update(rhs | conds)
    return deps


def _comb_edges(m: Module, library: dict[str, Module]) -> dict[str, set[str]]:
    """Combinational dependency graph: signal read → signal written. Instances are passed through by the child's input→output combinational paths."""
    edges: dict[str, set[str]] = {}
    for b in m.blocks:
        if b["kind"] == "comb":
            for w, deps in assign_deps(b["body"], m.tasks()).items():
                for r in deps & set(b["reads"]):
                    edges.setdefault(r, set()).add(w)
    for inst in m.instances:
        child = library.get(inst["module"])
        if not child:
            continue
        paths = comb_paths(child, library)
        nets = _inst_nets(m, inst["name"], library)
        for i, o in paths:
            if i in nets and o in nets:
                edges.setdefault(nets[i], set()).add(nets[o])
    return edges


def _inst_nets(m: Module, inst: str, library: dict[str, Module]) -> dict[str, str]:
    """Instance port → parent name (only self endpoints; between instances `<inst>_<port>`)."""
    from pipeline.emitter.sv import _instance_nets   # same net names as the emitter (including instance outputs that also leave through parent ports)

    try:
        nets, _ = _instance_nets(m, library)
    except Exception:  # noqa: BLE001  if endpoints cannot be interpreted, V2 reports it
        return {}
    return {port: net for (i, port), (net, _) in nets.items() if i == inst}


_PATH_CACHE: dict[tuple[str, int], set[tuple[str, str]]] = {}


def comb_paths(m: Module, library: dict[str, Module]) -> set[tuple[str, str]]:
    """Summary of (input port, output port) combinational paths of a module."""
    key = (m.name, id(m))
    if key in _PATH_CACHE:
        return _PATH_CACHE[key]
    ins = [p.name for p in m.ports if p.dir == "input" and not p.derived]
    outs = {p.name for p in m.ports if p.dir == "output"}
    if m.role == "external":
        declared = m.raw.get("comb_paths")
        res = {(c["from"], c["to"]) for c in declared} if declared is not None else {(i, o) for i in ins for o in outs}
    else:
        edges = _comb_edges(m, library)
        res = set()
        for i in ins:
            seen, stack = set(), [i]
            while stack:
                n = stack.pop()
                for nxt in edges.get(n, ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
            res |= {(i, o) for o in seen & outs}
    _PATH_CACHE[key] = res
    return res


_FEED_GENERIC = re.compile(r"feed-?through|combinational pass-?through|registered outputs?|output registers?|outputs? (?:are |is |must be |shall be )?registered", re.I)
_FEED_PAIR = re.compile(r"from\s+(?:the\s+)?`?(\w+?)_?\*`?\s*(?:ports?\s+)?to\s+(?:the\s+)?`?(\w+?)_?\*`?", re.I)


def feedthrough_rule(spec_text: str) -> list[tuple[str, str]] | None:
    """Prohibition of input→output combinational paths in SPEC section 9 (implementation constraints). None means no constraint; [("", "")] means all input→output
    (general sentences such as output registers or feedthrough blocking); otherwise a list of (input prefix, output prefix)
    (for example when only "pure combinational pass-through paths from s_axis_* ports to m_axis_* ports" exists)."""
    m = re.search(r"^##\s*9\..*?(?=^##\s*\d+\.|\Z)", spec_text, re.S | re.M)
    sec = m.group(0) if m else ""
    general = "\n".join(ln for ln in sec.splitlines() if not _FEED_PAIR.search(ln))   # leave out sentences that specify prefixes
    if _FEED_GENERIC.search(general):   # all inputs and outputs (the fail of the first P8 run also had m_axis_tready → s_axis_tready)
        return [("", "")]
    pairs = [(a.rstrip("_") + "_", b.rstrip("_") + "_") for a, b in _FEED_PAIR.findall(sec)]
    return pairs or None


def feedthrough_paths(m: Module, library: dict[str, Module], rule: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """(input port, output port) combinational paths caught by the rules (P8: a violation pi.lead found by reading RTL is found at E1)."""
    return sorted((i, o) for i, o in comb_paths(m, library) if any(i.startswith(a) and o.startswith(b) for a, b in rule))


# ---------------------------------------------------------------- V6
def _top_level_items(body: str):
    """(parse tree, top-level statements). The statements point into the tree but do not keep it alive, so hold the tree while reading them."""
    t = pyslang.SyntaxTree.fromText(f"module __v6; always_comb begin\n{body}\nend endmodule")
    found = []

    def visit(n):
        if str(getattr(n, "kind", "")).endswith("AlwaysCombBlock"):
            found.extend(n.statement.items)
            return pyslang.VisitAction.Skip
        return pyslang.VisitAction.Advance

    t.root.visit(visit)
    return t, found


def _first_full_writes(body: str, tasks: dict[str, list[str]], arrays: dict[str, int] | None = None) -> dict[str, bool]:
    """Signal → whether the first top-level statement writing it is an unconditional full assignment. An output argument (a single name) of a task call is a full assignment too
    (whether the task body first assigns the output argument unconditionally is checked on the task side)."""
    arrays = arrays or {}   # unpacked array → size: assigning every element by a constant index is a full assignment too
    first: dict[str, bool] = {}
    elements: dict[str, set[int]] = {}
    tree, items = _top_level_items(body)   # tree stays referenced until the loop ends
    for item in items:
        writes, _, _, _ = _block_usage(item, tasks)
        plain: set[str] = set()
        if str(item.kind).endswith("ExpressionStatement"):
            e = item.expr
            if str(e.kind).endswith("AssignmentExpression") and str(e.left.kind).endswith("IdentifierName"):
                plain = {e.left.identifier.valueText}
            elif str(e.kind).endswith("InvocationExpression") and hasattr(e.left, "identifier") and e.left.identifier.valueText in tasks:
                plain = {o.identifier.valueText for o in task_outputs(e, tasks[e.left.identifier.valueText])
                         if str(o.kind).endswith("IdentifierName")}
        element = None
        if str(item.kind).endswith("ExpressionStatement") and str(item.expr.kind).endswith("AssignmentExpression"):
            m = re.fullmatch(r"\s*(\w+)\s*\[\s*(\d+)\s*\]\s*", str(item.expr.left))
            if m and m.group(1) in arrays:
                element = (m.group(1), int(m.group(2)))
        for w in writes:
            if element and w == element[0] and w not in first:
                elements.setdefault(w, set()).add(element[1])
                if elements[w] >= set(range(arrays[w])):
                    first[w] = True
                continue
            first.setdefault(w, w in plain)
    return first


def v6_latch_loop(m: Module, library: dict[str, Module]) -> list[Issue]:
    out: list[Issue] = []
    tasks = m.tasks()
    for b in m.blocks:
        if b["kind"] != "comb":
            continue
        arrays = {s.name: int(s.array) for s in m.signals if str(s.array or "").isdigit()}
        first = _first_full_writes(b["body"], tasks, arrays)
        for w in b["writes"]:
            if not first.get(w, False):
                out.append(Issue("V6", f'blocks/{b["id"]}', f"latch risk: {w} needs an unconditional assignment at the top level of the body first"))
    for f in m.functions:   # output arguments of tasks follow the same rule (they are called from comb blocks)
        if f["kind"] == "task":
            first = _first_full_writes(f["body"], tasks)
            for a in f["args"]:
                if a["dir"] == "output" and not first.get(a["name"], False):
                    out.append(Issue("V6", f'functions/{f["name"]}', f'latch risk: output argument {a["name"]} needs an unconditional assignment at the top level of the body first'))
    # combinational loops
    edges = _comb_edges(m, library)
    color: dict[str, int] = {}
    stack: list[str] = []

    def dfs(n: str) -> list[str] | None:
        color[n] = 1
        stack.append(n)
        for nxt in sorted(edges.get(n, ())):
            if color.get(nxt) == 1:
                return stack[stack.index(nxt):] + [nxt]
            if color.get(nxt) is None:
                cyc = dfs(nxt)
                if cyc:
                    return cyc
        stack.pop()
        color[n] = 2
        return None

    for n in sorted(edges):
        if color.get(n) is None:
            cyc = dfs(n)
            if cyc:
                out.append(Issue("V6", f"signals/{cyc[0]}", f"combinational loop: {' → '.join(cyc)}"))
                break
    return out


# ---------------------------------------------------------------- V7
def v7_reset(m: Module) -> list[Issue]:
    out: list[Issue] = []
    storage = m.storage()
    for b in m.blocks:
        if b["kind"] == "seq":
            has = {w: storage[w].reset is not None for w in b["writes"] if w in storage}
            if len(set(has.values())) > 1:
                out.append(Issue("V7", f'blocks/{b["id"]}', f"registers with and without reset are mixed: with {sorted(k for k, v in has.items() if v)}, "
                                                            f"without {sorted(k for k, v in has.items() if not v)}"))
        if b["kind"] in ("seq", "fsm") and b.get("domain") in m.domains and not m.reset_of(b["domain"]):
            if b["kind"] == "fsm":
                out.append(Issue("V7", f'blocks/{b["id"]}', f'an fsm cannot be put in domain {b["domain"]} without reset (there is no reset state). Write it as seq'))
            elif any(storage[w].reset is not None for w in b["writes"] if w in storage):
                out.append(Issue("V7", f'blocks/{b["id"]}', f'a register of domain {b["domain"]} without reset has a reset value'))
    for b in m.blocks:   # if the receiving side of a synchronizer cell has no reset the cell reset is tied to 1 (values right after reset are undefined)
        if b["kind"] in ("cdc_sync", "cdc_fifo") and b.get("dst_domain") in m.domains and not m.reset_of(b["dst_domain"]):
            out.append(Issue("V7", f'blocks/{b["id"]}', f'the receiving domain {b["dst_domain"]} of the synchronizer cell has no reset', severity="warning"))
    return out


# ---------------------------------------------------------------- V8
ASYNC = "<async>"



def signal_domains(m: Module, library: dict[str, Module]) -> tuple[dict[str, set[str]], list[Issue]]:
    """Set of domains per signal. Wires are derived from their fan-in."""
    out: list[Issue] = []
    dom: dict[str, set[str]] = {}
    for p in m.ports:
        if p.dir == "input" and not p.derived:
            # inputs of a combinational module without domains are not asynchronous; their domain is decided by the parent (None)
            dom[p.name] = {p.domain or (ASYNC if m.domains else None)}
    for name, s in m.storage().items():
        if s.kind == "reg":
            dom[name] = {s.domain}
    for name in m.memories():   # a value read by comb is a signal of the read port domain
        dom[name] = set(m.memory_domains(name, "read"))
    for b in m.blocks:
        if b["kind"] == "cdc_sync":
            dom[b["dst"]] = {b["dst_domain"]}
        elif b["kind"] == "cdc_fifo":
            dom[b["src"]["ready"]] = {b["src_domain"]}
            dom[b["dst"]["valid"]] = dom[b["dst"]["data"]] = {b["dst_domain"]}
        elif b["kind"] == "tristate":   # a pad input is treated as a signal of the tristate domain (practice of the original)
            dom[b["i"]] = {b["domain"]}
    comb_insts = []   # instances of combinational modules without domains: (input nets, output nets). Outputs inherit the domains of the input nets
    for inst in m.instances:
        child = library.get(inst["module"])
        if not child:
            continue
        nets = _inst_nets(m, inst["name"], library)
        if not child.domains:
            dirs = {pt: getattr(child.port(pt), "dir", None) for pt in nets}
            ins = [n for pt, n in nets.items() if dirs[pt] == "input"]
            outs = [n for pt, n in nets.items() if dirs[pt] == "output"]
            comb_insts.append({"reads": ins, "writes": outs})
            continue
        for port, net in nets.items():
            cp = child.port(port)
            if cp and cp.dir == "output":
                dom[net] = {inst["domain_map"].get(cp.domain, cp.domain) if cp.domain else ASYNC}
    combs = [b for b in m.blocks if b["kind"] == "comb"] + comb_insts
    for _ in range(len(combs) + 1):  # propagate to a fixed point
        changed = False
        for b in combs:
            src: set[str] = set()
            for r in b["reads"]:
                src |= dom.get(r, set())
            for w in b["writes"]:
                if not src <= dom.get(w, set()):
                    dom[w] = dom.get(w, set()) | src
                    changed = True
        if not changed:
            break
    return dom, out


def _one_group(m: Module, ds: set) -> bool:
    """Whether a set of domains is within one clock group (asynchronous signals excluded)."""
    ds = [d for d in ds if d is not None]
    return ASYNC not in ds and all(m.same_clock(ds[0], d) for d in ds[1:])


def v8_domain(m: Module, library: dict[str, Module]) -> list[Issue]:
    """Domain crossing. Within one clock group (a base domain and its divided domains) signals are read without synchronizer cells.
    Reset ports are read only by comb and create no domain (used to decide outputs while reset is asserted)."""
    dom, out = signal_domains(m, library)
    storage = m.storage()
    stated = {b["id"] for b in m.blocks if any(c.get("method") == "stated" for c in b.get("crossing", []))}
    for name, ds in sorted(dom.items()):
        s = storage.get(name)
        if s and s.kind != "reg" and len(ds - {None}) > 1 and not _one_group(m, ds):
            writers = [b["id"] for b in m.blocks if name in b.get("writes", [])]
            if writers and all(w in stated for w in writers):
                out.append(Issue("V8", f"signals/{name}", f"mixes clock groups {sorted(ds)} as the specification states", severity="warning"))
            else:
                out.append(Issue("V8", f"signals/{name}", f"a wire mixes domains of different clock groups: {sorted(ds)}"))
    mems = m.memories()
    resets = m.all_reset_ports()
    wired = {n for i in m.instances if i["module"] in library for n in _inst_nets(m, i["name"], library).values()}
    safe, refused, cdc_warnings = safe_crossings(m, dom, wired)
    out += [Issue("V8", f"blocks/{bid}", msg, severity="warning") for bid, msg in cdc_warnings]
    for b in m.blocks:
        node = f'blocks/{b["id"]}'
        if b["kind"] in ("cdc_sync", "cdc_fifo") and b["src_domain"] and m.same_clock(b["src_domain"], b["dst_domain"]):
            out.append(Issue("V8", node, f'no synchronizer cell is needed within the same clock group ({b["src_domain"]}, {b["dst_domain"]})',
                             severity="warning"))
        if b["kind"] == "tristate":
            for k in ("o", "oe"):
                ds = dom.get(b.get(k), set())
                if k in b and (ASYNC in ds or not all(m.same_clock(b["domain"], d) for d in ds - {None})):
                    out.append(Issue("V8", node, f'{k}({b[k]}, {sorted(ds)}) must be a signal of domain {b["domain"]}'))
        if b["kind"] == "cdc_fifo":
            for side, k in (("src", "valid"), ("src", "data"), ("dst", "ready")):
                want = b[f"{side}_domain"]
                ds = dom.get(b[side][k], set())
                if ASYNC in ds or not all(m.same_clock(want, d) for d in ds - {None}):
                    out.append(Issue("V8", node, f'{side}.{k}({b[side][k]}, {sorted(ds)}) must be a signal of domain {want}'))
        reads = list(b.get("reads", []))
        for r in [r for r in reads if r in resets]:
            if b["kind"] != "comb":
                out.append(Issue("V8", node, f"a reset port is read only in comb blocks (the Emitter adds the reset branch to seq and fsm): {r}"))
        reads = [r for r in reads if r not in resets]
        for r in [r for r in reads if r in mems]:
            if b["kind"] != "comb" and (b["kind"] != "seq" or b["domain"] not in m.memory_domains(r, "read")):
                out.append(Issue("V8", node, f'a memory is read from seq blocks of the read port domain ({sorted(m.memory_domains(r, "read"))}) or from comb blocks: {r}'))
        reads = [r for r in reads if r not in mems]
        if b["kind"] in ("seq", "fsm"):
            for r in reads:
                ds = dom.get(r, set())
                if (b["id"], r) in safe:
                    continue
                if (b["id"], r) in refused:
                    out.append(Issue("V8", node, refused[b["id"], r]))
                elif ASYNC in ds:
                    out.append(Issue("V8", node, f"an asynchronous signal can be read only as src of cdc_sync: {r}"))
                elif ds and not all(m.same_clock(d, b["domain"]) for d in ds - {None}):
                    out.append(Issue("V8", node, f'reads a signal of another clock group: {r} ({sorted(ds)}), block domain {b["domain"]}'))
                else:
                    out += _rdc(m, node, r, ds, b["domain"], storage)
        elif b["kind"] == "comb":
            for r in reads:
                if ASYNC in dom.get(r, set()):
                    out.append(Issue("V8", node, f"an asynchronous signal can be read only as src of cdc_sync: {r}"))
    for a in m.assertions:   # SVA samples with the domain clock, so it reads only signals of the same clock group (reset ports excepted)
        node = f'assertions/{a["id"]}'
        for r in a["reads"]:
            ds = dom.get(r, set())
            if r in resets or r in mems:
                continue
            if ASYNC in ds or (ds and not all(m.same_clock(d, a["domain"]) for d in ds - {None})):
                out.append(Issue("V8", node, f'reads a signal of another clock group or asynchronous: {r} ({sorted(map(str, ds))}), property domain {a["domain"]}'))
    return out


def _rdc(m: Module, node: str, r: str, ds: set, here: str, storage: dict) -> list[Issue]:
    """Reset domain crossing (warning): even within one clock group, if an asynchronous reset reads a register of another domain, the value changes
    at the moment that reset is asserted, independent of this domain's clock. Whether to make it an error is decided after seeing real blocks."""
    out = []
    s = storage.get(r)
    for d in sorted(ds - {None, here}):
        rd, rh = m.domains[d].get("reset"), m.domains[here].get("reset") or {}
        if s is not None and s.kind == "reg" and rd and rd["async"] and rd["port"] != rh.get("port"):
            out.append(Issue("V8", node, f'reset domain crossing: {r} is a register of {d} changed by asynchronous reset {rd["port"]} '
                                         f'(the reset of {here} is {rh.get("port", "none")})', severity="warning"))
    return out


# ---------------------------------------------------------------- V9
def v9_fsm(m: Module) -> list[Issue]:
    out: list[Issue] = []
    for b in m.blocks:
        if b["kind"] != "fsm":
            continue
        node = f'blocks/{b["id"]}'
        members = next(t["members"] for t in m.types if t["name"] == b["state_type"])
        nxt: dict[str, set[str]] = {}
        for t in b["transitions"]:
            nxt.setdefault(t["from"], set()).add(t["to"])
        seen, stack = {b["reset_state"]}, [b["reset_state"]]
        while stack:
            for s in nxt.get(stack.pop(), ()):
                if s not in seen:
                    seen.add(s)
                    stack.append(s)
        for s in members:
            if s not in seen:
                out.append(Issue("V9", node, f"state unreachable from the reset state: {s}"))
            if s in seen and s not in nxt:
                out.append(Issue("V9", node, f"state with no outgoing transition: {s}", severity="warning"))
    return out


# ---------------------------------------------------------------- V10
def v10_hierarchy(m: Module, library: dict[str, Module]) -> list[Issue]:
    out: list[Issue] = []
    dom, _ = signal_domains(m, library)
    driven: dict[tuple[str, str], int] = {}
    for c in m.connections:
        node = f'connections/{c["id"]}'
        ends = [_endpoint_ports(m, c[k], library) for k in ("from", "to")]
        owners = [c[k].split(".", 1)[0] for k in ("from", "to")]
        names = [c[k].split(".", 1)[1] for k in ("from", "to")]
        if not all(ends):
            continue
        # bundle compatibility: same protocol, parent-child have the same role, instance-instance opposite roles
        bundles = []
        for o, n in zip(owners, names):
            mod = m if o == "self" else library[next(i["module"] for i in m.instances if i["name"] == o)]
            bundles.append(mod.bundles.get(n))
        if all(bundles):
            ba, bb = bundles
            if ba["protocol"] != bb["protocol"]:
                out.append(Issue("V10", node, f'bundle protocols differ: {ba["protocol"]} vs {bb["protocol"]}'))
            same_role = "self" in owners
            if (ba["role"] == bb["role"]) != same_role:
                want = "be equal" if same_role else "be opposite"
                out.append(Issue("V10", node, f'bundle roles must {want}: {ba["role"]} vs {bb["role"]}'))
        elif any(bundles):
            out.append(Issue("V10", node, "a bundle is connected to a lone port"))
        # instance inputs are connected exactly once
        for o, e in zip(owners, ends):
            if o != "self":
                for d, n in e:
                    if d == "input":
                        driven[(o, n)] = driven.get((o, n), 0) + 1
        # domain crossing: if the two clocks differ the receiving side must be an asynchronous port
        for (da, na), (db, nb) in zip(*ends):
            def port_dom(owner, d, n):
                if owner == "self":
                    return next(iter(dom.get(n, {None})), None)
                inst = next(i for i in m.instances if i["name"] == owner)
                child = library[inst["module"]]
                cp = child.port(n)
                if not child.domains:   # combinational module: inherits the domains of connected nets, so not checked here
                    return None
                return inst["domain_map"].get(cp.domain) if cp.domain else ASYNC
            pa, pb = port_dom(owners[0], da, na), port_dom(owners[1], db, nb)
            if ASYNC not in (pa, pb) and None not in (pa, pb) and not m.same_clock(pa, pb):
                out.append(Issue("V10", node, f"a connection across domains ({na}: {pa}, {nb}: {pb}) must go through a synchronizer cell or the receiver must be an asynchronous port"))
    for inst in m.instances:
        child = library.get(inst["module"])
        if not child:
            continue
        for p in child.ports:
            if p.dir == "input" and not p.derived:
                n = driven.get((inst["name"], p.name), 0)
                if n != 1:
                    out.append(Issue("V10", f'instances/{inst["name"]}', f"input {p.name} has {n} connections (must be exactly 1)"))
    return out


# ---------------------------------------------------------------- V11
def frozen_scope(library: dict[str, Module]) -> dict[str, str]:
    """Hash of the freeze scope: L1 and instance list of all modules, and connections, synchronizer cells, signals and types of top/block_top.

    Signals of top/block_top are used only in connections and synchronizer cells, so a change of signal type or domain is the same as a change of the
    frozen connections. So signals and types are frozen together.
    """
    out: dict[str, str] = {}
    for name, m in sorted(library.items()):
        parts = {
            "l1": frozen_l1(m.raw),
            "instances": m.raw.get("instances", []),
        }
        # signals and types of a single-module design without instances are L2 filled by the Author, so they are not frozen
        if m.role in ("top", "block_top") and m.raw.get("has_logic"):
            parts["has_logic"] = True   # its nets are written together with its logic, so only L1 and instances are frozen
        elif m.role in ("top", "block_top") and m.raw.get("instances"):
            parts["connections"] = m.raw.get("connections", [])
            parts["signals"] = m.raw.get("signals", [])
            parts["types"] = m.raw.get("types", [])
            # read directly from raw so the same value comes out even for IR that failed to resolve.
            parts["cdc_sync"] = [b for b in m.raw.get("blocks", []) if isinstance(b, dict) and b.get("kind") == "cdc_sync"]
            fifos = [b for b in m.raw.get("blocks", []) if isinstance(b, dict) and b.get("kind") == "cdc_fifo"]
            if fifos:   # do not create the key if empty (so the hash equals freeze baselines of previous runs)
                parts["cdc_fifo"] = fifos
            tris = [b for b in m.raw.get("blocks", []) if isinstance(b, dict) and b.get("kind") == "tristate"]
            if tris:
                parts["tristate"] = tris
        for k, v in parts.items():
            out[f"{name}/{k}"] = hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()
    return out


def v11_frozen(library: dict[str, Module], baseline: dict[str, str]) -> list[Issue]:
    now = frozen_scope(library)
    out = [Issue("V11", k, "the frozen range changed") for k in sorted(set(now) | set(baseline)) if now.get(k) != baseline.get(k)]
    return out
