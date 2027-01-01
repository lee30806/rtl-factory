"""P11 R1: build drafts of L1 (params, domains, ports) and L0 (instances, connections) for every module from the elaborated original.

The module structure is 1:1 with the original (module names, hierarchy, instance names, ports). The behavior (L2, L3) is written by the R3 Porter.

- Domains: found from the sensitivity of `always @(posedge clk [or posedge/negedge rst])` and `always_ff` and the reset branch of the first `if`.
  `negedge clk` is a falling-edge domain (a different domain from the rising-edge domain of the same clock, named `<clock>_neg`).
  An asynchronous reset is a signal in the sensitivity list; a synchronous reset is when the first `if` condition is one input port and that branch assigns only constants.
  All resets of one design are either asynchronous or synchronous. A mix (within or across modules) is rejected as `mixed_reset`.
  Domains of child instances also create parent domains (domain_map).
- Port domain: the domain of the seq block that writes or reads the port (through combinational paths and child instances).
- Bundles: when `<p>_[t]valid` and `<p>_[t]ready` exist in opposite directions, the ports starting with `<p>_` are grouped as a valid_ready bundle candidate (confirmed in R2).
- `generate`: only the branch chosen by elaborating with fixed parameters is looked at. Instances inside `generate for` are unrolled as `<instance>_<index>`.
- Macros and `$unit`/package constants: numeric constants move to `localparam` of the module using them; other macros are expanded.
- If a port connection is not a single name (slice, constant, expression, unconnected input), it is left as a connection the Porter completes (`pending`) and the parent role is module.
- inout: an inout port P of a child module is split into P_o (output, push-pull only), P_oe (output) and P_i (input). In the original `assign P = c ? x : 'z`,
  x equal to 0 means open-drain. Top-level inouts are kept, with a `tristate` block and connecting wire signals (P_o, P_oe, P_i).
  Tristate buses running between child modules are rejected.

What cannot be expressed goes to `rejects`, what a person must check goes to `reviews` (with file and line).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pyslang

from pipeline.importer.sources import Design
from pipeline.validator.checks import SV_KEYWORDS

SK, EK, STK = pyslang.SymbolKind, pyslang.ExpressionKind, pyslang.StatementKind
IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_$]*\b")
PKG_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)::([A-Za-z_][A-Za-z0-9_]*)\b")
RESET_NAME = re.compile(r"rst|reset|clr|clear", re.I)


@dataclass
class Proc:
    kind: str                          # seq | comb
    reads: set[str]
    writes: set[str]
    loc: tuple[str, int]
    clock: str | None = None
    edge: str = "pos"
    reset: tuple[str, str, bool] | None = None   # (port, active, async)
    extra: list[tuple[str, str]] = field(default_factory=list)
    internal_reset: str | None = None


@dataclass
class Mod:
    """Extraction result of one original module."""
    name: str
    ir: dict
    source: dict
    renames: dict[str, str] = field(default_factory=dict)
    pending: list[dict] = field(default_factory=list)
    macro_params: list[str] = field(default_factory=list)
    port_domains: dict[str, str | None] = field(default_factory=dict)
    signature: str = ""
    tri_split: dict[str, dict] = field(default_factory=dict)   # split inout ports → {style, o, oe, i, original expression}
    removed_params: dict[str, str] = field(default_factory=dict)   # parameters removed because the chosen structure does not use them → fixed value


class Extractor:
    def __init__(self, design: Design):
        self.d = design
        self.mods: dict[str, Mod] = {}
        self.rejects: list[dict] = []
        self.reviews: list[dict] = []
        self.order: list[str] = []          # children first
        self.genvars: dict[tuple, frozenset] = {}

    # ------------------------------------------------------------------ entry point
    def run(self) -> dict:
        self._instance(self.d.top, top=True)
        styles = {}   # reset style → modules using it (mixing inside a module is rejected by _module)
        for mn in self.order:
            own = {d["reset"]["async"] for d in self.mods[mn].ir.get("domains", []) if d.get("reset")}
            if len(own) == 1:
                styles.setdefault(own.pop(), mn)
        if len(styles) > 1:
            self._reject(self.d.top.definition.name, None, "mixed_reset",
                         f"modules use different reset styles: {styles[True]} is asynchronous, {styles[False]} is synchronous. "
                         "All resets of one design must use one style, so port after making the original all asynchronous or all synchronous")
        for w in self.d.warnings():
            if w["code"] in ("ImplicitNet", "ImplicitNetPortNoDefault"):
                self._review(None, (w["file"], w["line"]), "implicit_net", "an undeclared name becomes an implicit 1-bit wire (may be a typo)")
        return {"top": self.d.inp.top, "order": self.order, "modules": self.mods, "rejects": self.rejects, "reviews": self.reviews}

    def _reject(self, mod: str | None, loc, kind: str, msg: str) -> None:
        item = {"module": mod, "file": loc[0] if loc else None, "line": loc[1] if loc else None, "kind": kind, "message": msg}
        if item not in self.rejects:
            self.rejects.append(item)

    def _review(self, mod: str | None, loc, kind: str, msg: str) -> None:
        item = {"module": mod, "file": loc[0] if loc else None, "line": loc[1] if loc else None, "kind": kind, "message": msg}
        if item not in self.reviews:
            self.reviews.append(item)

    def _loc(self, node) -> tuple[str, int]:
        try:
            return self.d.where(node.sourceRange.start)
        except AttributeError:
            return self.d.where(node.location)

    # ------------------------------------------------------------------ hierarchy
    def _instance(self, inst, top: bool = False) -> Mod | None:
        body = inst.body
        name = inst.definition.name
        children = list(self._instances(body))
        for _, child in children:
            self._instance(child)
        sig = self._signature(body)
        if name in self.mods:
            if self.mods[name].signature != sig:
                self._reject(name, self._loc(inst), "param_structure",
                             f"module {name} is instantiated with different parameters that change its structure (the IR needs a separate module per setting)")
            return self.mods[name]
        mod = self._module(inst, body, children, top)
        mod.signature = sig
        self.mods[name] = mod
        self.order.append(name)
        return mod

    def _instances(self, scope, prefix: list[str] | None = None, genvars: frozenset = frozenset()):
        """(IR instance name, instance symbol). Looks inside the chosen generate branches. genvar names are kept in self.genvars."""
        for m in scope:
            if m.kind == SK.Instance:
                name = "_".join([m.name, *(prefix or [])]) if prefix else m.name
                self.genvars[(id(scope), m.name, name)] = genvars
                yield name, m
            elif m.kind == SK.InstanceArray:
                self._reject(None, self._loc(m), "instance_array", f"instance array {m.name}[...] must be changed to generate for")
            elif m.kind == SK.GenerateBlock and not m.isUninstantiated:
                yield from self._instances(m, prefix, genvars)
            elif m.kind == SK.GenerateBlockArray:
                for e in m:
                    if e.kind == SK.GenerateBlock and not e.isUninstantiated:
                        gv = genvars | {x.name for x in e if x.kind == SK.Parameter}
                        yield from self._instances(e, [*(prefix or []), str(e.arrayIndex)], frozenset(gv))

    def _signature(self, body) -> str:
        parts = []
        for p in body.portList:
            parts.append(f"{p.name}:{p.type}")
        for n, c in self._instances(body):
            parts.append(f"i:{n}:{c.definition.name}")

        def gens(scope):
            for m in scope:
                if m.kind == SK.GenerateBlock:
                    parts.append(f"g:{m.name}:{m.isUninstantiated}")
                    if not m.isUninstantiated:
                        gens(m)
                elif m.kind == SK.GenerateBlockArray:
                    parts.append(f"ga:{m.name}:{len(list(m))}")
        gens(body)
        return "|".join(parts)

    # ------------------------------------------------------------------ modules
    def _module(self, inst, body, children, top: bool) -> Mod:
        name = inst.definition.name
        src = self.d.module_source(inst.definition)
        mod = Mod(name, {}, src)
        self.cur = mod
        floc = (src["file"], src["line"])
        if name in SV_KEYWORDS:
            self._reject(name, floc, "keyword_module", f"module name is an SV reserved word: {name}")
        self.tri = self._tri_assigns(body, children, name, top)
        procs = self._procs(body, name)
        self._misc(body, name)

        # domain key: (clock, edge, reset_port, active, async)
        input_ports = {p.name for p in body.portList if p.kind == SK.Port and p.direction == pyslang.ArgumentDirection.In}
        rsync, procs = self._reset_syncs(procs, input_ports, top, name, body)
        sync_keys: set[tuple] = set()
        keys: dict[tuple, list] = {}
        clocks: dict[tuple[str, str], None] = {}   # (clock, edge). Rising and falling edges of one clock are different domains
        for p in procs:
            if p.kind != "seq":
                continue
            if p.clock not in input_ports:
                self._reject(name, p.loc, "internal_clock", f"clock {p.clock} is not an input port (a clock made inside the block)")
                continue
            clocks.setdefault((p.clock, p.edge))
            if p.reset:
                if p.reset[0] in input_ports:
                    keys.setdefault((p.clock, p.edge, *p.reset), []).append(p)
                else:
                    p.internal_reset = p.reset[0]
                    p.reset = None
            if p.internal_reset:
                self._review(name, p.loc, "internal_reset",
                             f"reset {p.internal_reset} is an internal signal, not an input port (cannot become an IR domain reset, so moved into behavior)")
        child_maps: dict[str, dict[str, tuple]] = {}
        for iname, c in children:
            cm = self.mods.get(c.definition.name)
            if not cm:
                continue
            child_maps[iname] = {}
            for cd in cm.ir.get("domains", []):
                ck = self._net(c, cd["clock"])
                loc = self._loc(c)
                if ck not in input_ports:
                    self._reject(name, loc, "child_clock", f"something that is not an input port is connected to clock {cd['clock']} of {iname}: {ck or 'expression'}")
                    continue
                if not cd.get("reset"):   # child domain without reset: attach to the parent domain of the same clock (decided below)
                    clocks.setdefault((ck, cd["edge"]))
                    child_maps[iname][cd["name"]] = ("noreset", ck, cd["edge"])
                    continue
                rs = self._net(c, cd["reset"]["port"])
                if rs in rsync:   # output of a reset synchronizer in top → reset.synchronize domain
                    sk = rsync[rs]
                    if sk[0] != ck:
                        self._reject(name, loc, "child_reset", f"the clock ({sk[0]}) synchronizing reset {rs} of {iname} differs from the clock ({ck}) of {iname}")
                        continue
                    key = (ck, cd["edge"], sk[1], sk[2], True)
                    sync_keys.add(key)
                    keys.setdefault(key, [])
                    clocks.setdefault((ck, cd["edge"]))
                    child_maps[iname][cd["name"]] = key
                    continue
                if rs not in input_ports:
                    self._reject(name, loc, "child_reset",
                                 f"something that is not an input port is connected to reset {cd['reset']['port']} of {iname}: {rs or 'expression'} (a reset made inside the block)")
                    continue
                key = (ck, cd["edge"], rs, cd["reset"]["active"], cd["reset"]["async"])
                keys.setdefault(key, [])
                clocks.setdefault((ck, cd["edge"]))
                child_maps[iname][cd["name"]] = key
                for x in cd["reset"].get("extra", []):
                    ex = self._net(c, x["port"])
                    if ex not in input_ports:
                        self._reject(name, loc, "child_reset", f"something that is not an input port is connected to extra reset {x['port']} of {iname}")
        # all resets of one design are asynchronous or all synchronous (ARCHITECTURE domain reset). If mixed, fix the original to one style before porting
        styles = {k[4] for k in keys}
        if len(styles) > 1:
            where = {asy: next((p.loc for k in keys if k[4] == asy for p in keys[k]), floc) for asy in styles}
            self._reject(name, where[True], "mixed_reset",
                         f"asynchronous reset ({where[True][0]}:{where[True][1]}) and synchronous reset ({where[False][0]}:{where[False][1]}) are mixed. "
                         "All resets of one design must use one style, so port after making the original all asynchronous or all synchronous")
        for ck, edge in clocks:
            if not any(k[:2] == (ck, edge) for k in keys):   # domain without reset
                keys[(ck, edge, None, None, None)] = []
                self._review(name, floc, "no_reset", f"registers of clock {ck} have no input port reset, so the domain is left without reset")
        for cmap in child_maps.values():
            for cd, key in cmap.items():
                if key and key[0] == "noreset":
                    cmap[cd] = next(k for k in keys if k[:2] == key[1:3])
        if not clocks:   # combinational module: no domain; port domains are inherited from the nets the parent connects
            self._review(name, floc, "comb_module", "combinational module without clock (moved without domain; port domains follow the connected nets)")
        order = {p.name: i for i, p in enumerate(body.portList)}
        keys = dict(sorted(keys.items(), key=lambda kv: (order.get(kv[0][0], 1e9), order.get(kv[0][2] or "", 1e9))))
        dnames = self._domain_names(list(keys))
        domains = []
        for key, dn in dnames.items():
            ck, edge, rs, act, asy = key
            dom = {"name": dn, "clock": ck, "edge": edge, "reset": {"port": rs, "active": act, "async": asy}}
            if rs is None:
                del dom["reset"]
            elif key in sync_keys:
                dom["reset"]["synchronize"] = True
                if any(keys[key]):
                    self._reject(name, floc, "reset_sync", f"the domain that synchronizes reset {rs} inside the block also has logic of the top itself "
                                                           "(mixed with logic using the unsynchronized reset)")
            extra = []
            for p in keys[key]:
                for x in p.extra:
                    if x not in extra:
                        extra.append(x)
            if extra and "reset" in dom:
                dom["reset"]["extra"] = [{"port": e, "active": a} for e, a in extra]
                self._review(name, keys[key][0].loc, "extra_reset", f"extra synchronous reset candidates of domain {dn}: {', '.join(e for e, _ in extra)}")
            same = next((x for x in domains if x["clock"] == ck), None)
            if same is not None:   # an earlier domain with the same clock port (only reset or edge differ): same clock (R2 keeps them equal too)
                dom["sync_to"] = {"domain": same["name"], "div": 1}
            domains.append(dom)
        # seq blocks without reset attach to the first domain with the same clock and edge
        def dom_of(p: Proc) -> str | None:
            if p.reset:
                return dnames.get((p.clock, p.edge, *p.reset))
            return next((dn for k, dn in dnames.items() if k[:2] == (p.clock, p.edge)), None)
        derived = {d["clock"] for d in domains} | {d["reset"]["port"] for d in domains if d.get("reset")} | \
                  {x["port"] for d in domains if d.get("reset") for x in d["reset"].get("extra", [])}

        # port domains
        pdom = self._port_domains(body, procs, dom_of, children, child_maps, dnames, derived, name)
        mod.port_domains = pdom
        for pad, info in self.tri.items():
            info["domain"] = pdom.get(pad)

        params = self._params(inst, body, top, name)
        mod.removed_params = self._removed_params
        ports = self._ports(body, pdom, derived, name)
        ir = {"module": name, "role": "module", "params": params, "domains": domains, "ports": ports}
        instances, connections, signals, pending = self._connections(body, children, child_maps, dnames, input_ports, name)
        if instances:
            ir["instances"] = instances
        if connections:
            ir["connections"] = connections
        if signals:
            ir["signals"] = signals
        mod.pending = pending
        if top and self.tri:
            blocks = []
            for pad, info in self.tri.items():
                blk = {"id": f"t_{pad}", "kind": "tristate", "pad": pad, "oe": info["oe"], "i": info["i"],
                       "domain": info["domain"] or next(iter(dnames.values()), "sys"), "style": info["style"]}
                if info["style"] == "push_pull":
                    blk["o"] = info["o"]
                blocks.append(blk)
                for k in ("o", "oe", "i"):
                    n = info.get(k)
                    if n and info.get(f"{k}_new") and not any(x["name"] == n for x in ir.get("signals", [])):
                        ir.setdefault("signals", []).append({"name": n, "kind": "wire",
                                                             "type": info["oe_type"] if k == "oe" else self._tri_type(body, pad, mod)})
                for c in info.get("conns", []):
                    ir.setdefault("connections", []).append(c)
            ir["blocks"] = blocks
            signals = ir.get("signals", [])
        logic = any(True for _ in procs)
        if top and children and not logic and not pending and all(s["name"] in self._tri_signal_names() for s in signals):
            ir["role"] = "block_top"
            for p in ir["ports"]:
                for s in (p["signals"] if "signals" in p else [p]):
                    if s["dir"] == "output":
                        s["kind"] = "wire"
        ir["params"] += [mp for mp in self._macro_localparams(name) if mp["name"] not in {p["name"] for p in ir["params"]}]
        mod.ir = ir
        mod.macro_params = [p["name"] for p in ir["params"] if p.get("_macro")]
        for p in ir["params"]:
            p.pop("_macro", None)
        self._apply_renames(mod)
        return mod

    def _domain_names(self, keys: list[tuple]) -> dict[tuple, str]:
        if len(keys) == 1:
            return {keys[0]: "sys"}
        out: dict[tuple, str] = {}
        used: set[str] = set()
        for k in keys:
            base = re.sub(r"(^clk_?|_?clk$|_?clock$|^clock_?)", "", k[0], flags=re.I) or k[0]
            if not re.match(r"^[A-Za-z_]", base):
                base = k[0]
            if k[1] == "neg":   # falling-edge domain of the same clock
                base += "_neg"
            n, i = base, 2
            while n in used or n in SV_KEYWORDS:
                n, i = f"{base}{i}", i + 1
            used.add(n)
            out[k] = n
        return out

    # ------------------------------------------------------------------ block analysis
    def _procs(self, scope, mod: str) -> list[Proc]:
        out: list[Proc] = []
        if not hasattr(self, "tri_skip"):
            self.tri_skip, self.top_mod = set(), False
        for m in scope:
            if m.kind == SK.ProceduralBlock:
                p = self._proc(m, mod)
                if p:
                    out.append(p)
            elif m.kind == SK.ContinuousAssign:
                r, w = rw(m.assignment)
                if self.top_mod and loc_key(m) in self.tri_skip:   # a tristate assign of top becomes a tristate block
                    continue
                out.append(Proc("comb", r, w, self._loc(m)))
            elif m.kind == SK.GenerateBlock and not m.isUninstantiated:
                out += self._procs(m, mod)
            elif m.kind == SK.GenerateBlockArray:
                for e in m:
                    if e.kind == SK.GenerateBlock and not e.isUninstantiated:
                        out += self._procs(e, mod)
            elif m.kind in (SK.Net, SK.Variable) and m.initializer is not None and m.kind == SK.Net:
                r = names(m.initializer)
                out.append(Proc("comb", r, {m.name}, self._loc(m)))
        return out

    def _proc(self, m, mod: str) -> Proc | None:
        kind = m.procedureKind
        loc = self._loc(m)
        PK = pyslang.ProceduralBlockKind
        if kind in (PK.Initial, PK.Final):
            if kind == PK.Initial:
                self._review(mod, loc, "initial", "initial block (initial values other than reset become reset values in the IR; ignore if simulation only)")
            return None
        if kind == PK.AlwaysLatch:
            self._reject(mod, loc, "latch", "latch (always_latch)")
            return None
        if has_delay(m.body):
            self._reject(mod, loc, "delay", "procedural block with delay(#)")
            return None
        body = m.body
        if body.kind == STK.Timed:
            t = body.timing
            events = []
            if t.kind == pyslang.TimingControlKind.SignalEvent:
                events = [t]
            elif t.kind == pyslang.TimingControlKind.EventList:
                events = list(t.events)
            elif t.kind == pyslang.TimingControlKind.ImplicitEvent:
                r, w = rw(body.stmt)
                return Proc("comb", r, w, loc)
            edged = [e for e in events if e.kind == pyslang.TimingControlKind.SignalEvent and e.edge != pyslang.EdgeKind.None_]
            if not edged:
                r, w = rw(body.stmt)
                listed = {sym_name(e.expr) for e in events if e.kind == pyslang.TimingControlKind.SignalEvent}
                missing = sorted(r - listed - w)
                if missing:
                    self._review(mod, loc, "sensitivity", f"signals missing from the sensitivity list of a combinational always: {', '.join(missing)} (simulation may differ from the original)")
                return Proc("comb", r, w, loc)
            return self._seq(body.stmt, edged, loc, mod)
        if kind == PK.AlwaysComb:
            r, w = rw(body)
            return Proc("comb", r, w, loc)
        self._review(mod, loc, "always", "always block without timing control")
        return None

    def _seq(self, stmt, edged, loc, mod: str) -> Proc:
        sigs = [(sym_name(e.expr), "pos" if e.edge == pyslang.EdgeKind.PosEdge else "neg") for e in edged]
        first = first_stmt(stmt)
        reset = None
        rest_stmt = stmt
        if len(sigs) >= 2:
            cond = cond_signal(first) if first is not None else None
            if cond and cond[0] in [s for s, _ in sigs]:
                edge = dict(sigs)[cond[0]]
                active = cond[1]
                if (edge == "pos") != (active == "high"):
                    self._review(mod, loc, "reset_polarity", f"edge ({edge}) and condition polarity ({active}) of asynchronous reset {cond[0]} do not match")
                reset = (cond[0], active, True)
                rest_stmt = first.ifFalse
                clock = [(s, e) for s, e in sigs if s != cond[0]]
            else:
                clock = sigs[:1]
                self._review(mod, loc, "async_events", f"several edge signals in sensitivity but no reset branch found: {', '.join(s for s, _ in sigs)}")
            if len(clock) != 1:
                self._reject(mod, loc, "multi_clock_block", f"several clocks in one procedural block: {', '.join(s for s, _ in clock)}")
                clock = clock[:1] or sigs[:1]
        else:
            clock = sigs
            # synchronous reset: first statement `if (rst) constant else ...` or last statement `if (rst) constant` (Verilog practice of overriding at the end)
            stmts = top_stmts(stmt)
            cands = [(first, True)] + ([(stmts[-1], False)] if len(stmts) > 1 else [])
            for st, is_first in cands:
                cond = cond_signal(st) if st is not None else None
                if cond and st.ifTrue is not None and const_only(st.ifTrue) and (is_first or st.ifFalse is None):
                    reset = (cond[0], cond[1], False)
                    rest_stmt = st.ifFalse if is_first else None
                    if not RESET_NAME.search(cond[0]):
                        self._review(mod, loc, "sync_reset_guess", f"{cond[0]} is taken as a synchronous reset (the if branch assigns only constants). Fix in R2 if it is not a reset")
                    if not is_first:
                        self._review(mod, loc, "reset_at_end", f"reset {cond[0]} overwrites only some registers at the end of the block (mixed with registers without reset; the Porter splits the seq block)")
                    break
        extra = []   # extra synchronous resets exist only in synchronous-reset designs. A soft reset in an asynchronous-reset block stays as behavior
        nxt = first_stmt(rest_stmt) if rest_stmt is not None and reset and not reset[2] else None
        while reset and nxt is not None:
            c2 = cond_signal(nxt)
            if not (c2 and nxt.ifTrue is not None and const_only(nxt.ifTrue)
                    and RESET_NAME.search(c2[0])):
                break
            extra.append(c2)
            nxt = first_stmt(nxt.ifFalse) if nxt.ifFalse is not None else None
        r, w = rw(stmt)
        ck = clock[0]
        r -= {ck[0]}
        return Proc("seq", r, w, loc, clock=ck[0], edge=ck[1], reset=reset, extra=extra)

    # ------------------------------------------------------------------ reset synchronizers
    def _reset_syncs(self, procs: list[Proc], input_ports: set[str], top: bool, mod: str, body) -> tuple[dict, list[Proc]]:
        """Reset synchronizer flop pattern → ({output net: (clock, reset port, polarity)}, remaining blocks).
        A block that is asynchronously reset by an input port reset, whose non-reset branch reads only its own registers and constants (shift chain), and whose registers
        no other logic reads. A wire that copies such a register (assign x = r or r[k]) is also an output net.
        Allowed only in top (IR reset.synchronize). The caller checks whether it is used as a child module reset."""
        cands = [p for p in procs if p.kind == "seq" and p.reset and p.reset[2] and p.reset[0] in input_ports
                 and p.writes and (p.reads - {p.reset[0]}) <= p.writes]
        if not cands:
            return {}, procs
        out, drop = {}, []
        for p in cands:
            others = [q for q in procs if q is not p and q not in cands]
            aliases = [q for q in others if q.kind == "comb" and len(q.writes) == 1 and q.reads and q.reads <= p.writes]
            readers = [q for q in others if q not in aliases and q.reads & (p.writes | {w for a in aliases for w in a.writes})]
            if readers:
                continue
            if not top:
                self._reject(mod, p.loc, "reset_sync", "a reset synchronizer flop is in a module other than top (the IR supports only reset.synchronize of top)")
                continue
            info = (p.clock, p.reset[0], p.reset[1])
            for n in p.writes | {w for a in aliases for w in a.writes}:
                out[n] = info
            drop += [p, *aliases]
            depth = sum(getattr(getattr(body.find(n), "type", None), "bitWidth", 1) for n in p.writes)
            if depth != 2:
                self._review(mod, p.loc, "reset_sync_depth", f"moved the {depth}-stage reset synchronizer to the standard cell rst_sync (2 stages). "
                                                             "The reset release time may differ from the original")
        return out, [p for p in procs if p not in drop]

    # ------------------------------------------------------------------ inout
    def _tri_assigns(self, body, children, mod: str, top: bool) -> dict[str, dict]:
        """inout port → {style, o, oe, i, domain, oe_type, ...}. Decided from the original `assign P = c ? x : 'z` and `assign y = P`
        and the split inout ports of child instances. Child modules keep tri_split (names of the split ports)."""
        self.tri_skip, self.top_mod, self._tri_sigs = set(), top, set()
        pads = [p for p in body.portList if p.kind == SK.Port and p.direction == pyslang.ArgumentDirection.InOut]
        if not pads:
            return {}
        out: dict[str, dict] = {}
        names_ = {p.name for p in pads}
        for m in self._members(body):
            if m.kind != SK.ContinuousAssign:
                continue
            a = m.assignment
            lhs = strip_conv(a.left)
            rhs = a.right
            while rhs.kind == EK.Conversion:
                rhs = rhs.operand
            if lhs.kind == EK.NamedValue and lhs.symbol.name in names_ and rhs.kind == EK.ConditionalOp:
                hiz = self.d.text(strip_conv(rhs.right).syntax)
                if not re.search(r"'[sS]?[bBoOdDhH]?\s*[zZ?_]+$|^'[zZ]$", hiz):
                    continue
                o_txt = self.d.text(strip_conv(rhs.left).syntax)
                oe_txt = self.d.text(strip_conv(rhs.conditions[0].expr).syntax)
                zero = re.fullmatch(r"(\d*'[sS]?[bBoOdDhH]\s*0+|0|'0)", o_txt.replace("_", "")) is not None
                o_sym = strip_conv(rhs.left)
                oe_sym = strip_conv(rhs.conditions[0].expr)
                out[lhs.symbol.name] = {"style": "open_drain" if zero else "push_pull", "o_text": o_txt, "oe_text": oe_txt,
                                        "o": o_sym.symbol.name if o_sym.kind == EK.NamedValue else None,
                                        "oe": oe_sym.symbol.name if oe_sym.kind == EK.NamedValue else None,
                                        "oe_type": "logic" if rhs.conditions[0].expr.type.bitWidth == 1 else
                                        f"logic [{rhs.conditions[0].expr.type.bitWidth - 1}:0]",
                                        "domain": None, "assign": m}
                self.tri_skip.add(loc_key(m))
        for m in self._members(body):
            if m.kind == SK.ContinuousAssign:
                a = m.assignment
                r = strip_conv(a.right)
                if r.kind == EK.NamedValue and r.symbol.name in out and strip_conv(a.left).kind == EK.NamedValue:
                    out[r.symbol.name].setdefault("readers", []).append(strip_conv(a.left).symbol.name)
                    if top:
                        self.tri_skip.add(loc_key(m))
        # inout going down into a child instance (the original tristate assign is inside the child module)
        down: dict[str, list] = {}
        for iname, c in children:
            cm = self.mods.get(c.definition.name)
            for pc in c.portConnections:
                if cm and pc.port.name in cm.tri_split and pc.expression is not None:
                    e = strip_conv(pc.expression)
                    if e.kind == EK.NamedValue:
                        down.setdefault(e.symbol.name, []).append((iname, cm, pc.port.name))
                    else:
                        self._reject(mod, self._loc(c), "tristate_expr", f"something other than a single name is connected to {iname}.{pc.port.name}(inout)")
        for net, users in down.items():
            if len(users) > 1 or net in out:
                self._reject(mod, None, "tristate_bus", f"several places drive tristate net {net} (a tristate bus between submodules): "
                                                        f"{[u[0] for u in users] + (['assign'] if net in out else [])}")
                continue
            if net not in names_:
                self._reject(mod, None, "tristate_bus", f"an inout of a submodule is connected to net {net}, which is not a port (a tristate bus between submodules)")
                continue
            iname, cm, cport = users[0]
            sp = cm.tri_split[cport]
            out[net] = {"style": sp["style"], "o": None, "oe": None, "oe_type": sp["oe_type"], "domain": None,
                        "down": (iname, cm, cport)}
        for p in pads:
            if p.name not in out:
                self._reject(mod, self._loc(p), "inout", f"tristate drive of inout port {p.name} (assign {p.name} = c ? x : 'z) not found")
        for pad, info in out.items():
            if top:
                for k in ("o", "oe", "i"):
                    if k == "i":
                        rd = info.get("readers", [])
                        info["i"], info["i_new"] = (rd[0], False) if len(rd) == 1 and not info.get("down") else (f"{pad}_i", True)
                        if len(rd) > 1:
                            self._review(mod, None, "tristate_readers", f"pad {pad} is read in several places ({rd}). Read through the single {pad}_i")
                    elif k == "o" and info["style"] == "open_drain":
                        continue
                    elif info.get(k) is None or info.get("down"):
                        info[k], info[f"{k}_new"] = f"{pad}_{k}", True
                        if not info.get("down") and info.get(f"{k}_text"):
                            self._reject(mod, None, "tristate_expr", f"{k} of pad {pad} is an expression, not a single name: {info[f'{k}_text']}")
                    self._tri_sigs.add(info[k])
            else:
                self.cur.tri_split[pad] = {"style": info["style"], "o": f"{pad}_o" if info["style"] == "push_pull" else None,
                                           "oe": f"{pad}_oe", "i": f"{pad}_i", "oe_type": info["oe_type"],
                                           "orig_o": info.get("o_text"), "orig_oe": info.get("oe_text"),
                                           "readers": info.get("readers", []), "down": info["down"][0] if info.get("down") else None}
        return out

    def _tri_conns(self, iname: str, sp: dict, pc, mod: str, cid) -> list[dict]:
        """Connect the split inout ports of a child instance to the parent (tristate signals if the parent is top, otherwise the parent's split ports)."""
        net = strip_conv(pc.expression).symbol.name if pc.expression is not None else None
        info = self.tri.get(net)
        if info is None:
            return []
        out = []
        for k, d in (("o", "out"), ("oe", "out"), ("i", "in")):
            child_p = sp.get(k)
            if not child_p:
                continue
            parent = info[k] if self.top_mod else self.cur.tri_split[net][k]
            frm, to = (f"{iname}.{child_p}", f"self.{parent}") if d == "out" else (f"self.{parent}", f"{iname}.{child_p}")
            out.append({"id": cid(f"c_{iname}_{child_p}"), "from": frm, "to": to})
        return out

    def _tri_type(self, body, pad: str, mod: str) -> str:
        p = next(x for x in body.portList if x.name == pad)
        return self._port_type(p, body, mod)

    def _tri_signal_names(self) -> set[str]:
        return set(getattr(self, "_tri_sigs", set()))

    def _members(self, scope):
        for m in scope:
            if m.kind == SK.GenerateBlock and not m.isUninstantiated:
                yield from self._members(m)
            elif m.kind == SK.GenerateBlockArray:
                for e in m:
                    if e.kind == SK.GenerateBlock and not e.isUninstantiated:
                        yield from self._members(e)
            else:
                yield m

    def _misc(self, scope, mod: str) -> None:
        for m in scope:
            if m.kind == SK.Port and m.direction == pyslang.ArgumentDirection.Ref:
                self._reject(mod, self._loc(m), "ref_port", f"ref port {m.name}")
            elif m.kind == SK.InterfacePort:
                self._reject(mod, self._loc(m), "interface", f"SV interface port {m.name}")
            elif m.kind == SK.Port and not m.type.isIntegral:
                self._reject(mod, self._loc(m), "type_port", f"non-integer port {m.name}: {m.type}")
            elif m.kind == SK.Port and (m.type.isStruct if hasattr(m.type, "isStruct") else False):
                self._reject(mod, self._loc(m), "struct_port", f"struct port {m.name}")
            elif m.kind == SK.Port and (m.type.isUnpackedUnion or m.type.isPackedUnion):
                self._reject(mod, self._loc(m), "union_port", f"union port {m.name}")
            elif m.kind == SK.DefParam if hasattr(SK, "DefParam") else False:
                self._review(mod, self._loc(m), "defparam", f"defparam {self.d.text(m.syntax)} (moved to an instance parameter assignment)")
            elif m.kind == SK.Subroutine and m.subroutineKind == pyslang.SubroutineKind.Task and has_delay(m.body):
                self._reject(mod, self._loc(m), "delay_task", f"task with delay {m.name}")
            elif m.kind == SK.GenerateBlock and not m.isUninstantiated:
                self._misc(m, mod)
            elif m.kind == SK.GenerateBlockArray:
                for e in m:
                    if e.kind == SK.GenerateBlock and not e.isUninstantiated:
                        self._misc(e, mod)

    # ------------------------------------------------------------------ port domains
    def _port_domains(self, body, procs, dom_of, children, child_maps, dnames, derived, mod) -> dict[str, str | None]:
        seqw: dict[str, set] = {}
        seqr: dict[str, set] = {}
        comb_deps: dict[str, set] = {}
        comb_fwd: dict[str, set] = {}
        for p in procs:
            if p.kind == "seq":
                d = dom_of(p)
                for w in p.writes:
                    seqw.setdefault(w, set()).add(d)
                for r in p.reads:
                    seqr.setdefault(r, set()).add(d)
            else:
                for w in p.writes:
                    comb_deps.setdefault(w, set()).update(p.reads)
                for r in p.reads:
                    comb_fwd.setdefault(r, set()).update(p.writes)
        child_out: dict[str, set] = {}
        child_in: dict[str, set] = {}
        for iname, c in children:
            cm = self.mods.get(c.definition.name)
            if not cm:
                continue
            if not cm.ir.get("domains"):   # a combinational child is a combinational path from input nets to output nets
                ins, outs = set(), set()
                for pc in c.portConnections:
                    if pc.expression is not None:
                        (outs if pc.port.direction == pyslang.ArgumentDirection.Out else ins).update(names(strip_conv(pc.expression)))
                for w in outs:
                    comb_deps.setdefault(w, set()).update(ins)
                for r in ins:
                    comb_fwd.setdefault(r, set()).update(outs)
                continue
            for pc in c.portConnections:
                if pc.expression is None:
                    continue
                cd = cm.port_domains.get(pc.port.name, "-")
                if cd == "-":
                    continue
                key = child_maps.get(iname, {}).get(cd) if cd else None
                pd = dnames.get(key) if key else None
                nets = names(strip_conv(pc.expression))
                if pc.port.direction == pyslang.ArgumentDirection.Out:
                    for n in nets:
                        child_out.setdefault(n, set()).add(pd)
                else:
                    for n in nets:
                        child_in.setdefault(n, set()).add(pd)

        def producers(n, seen):
            if n in seen:
                return set()
            seen.add(n)
            out = set(seqw.get(n, set())) | child_out.get(n, set())
            for r in comb_deps.get(n, set()):
                out |= producers(r, seen)
            return out

        def consumers(n, seen):
            if n in seen:
                return set()
            seen.add(n)
            out = set(seqr.get(n, set())) | child_in.get(n, set())
            for w in comb_fwd.get(n, set()):
                out |= consumers(w, seen)
            return out

        doms = sorted(set(dnames.values()))
        pdom: dict[str, str | None] = {}
        self._undecided: set[str] = set()
        for p in body.portList:
            if p.kind != SK.Port or p.name in derived:
                continue
            if p.direction == pyslang.ArgumentDirection.InOut:
                ds = (producers(p.name, set()) | consumers(p.name, set())) - {None}
                info = self.tri.get(p.name, {})
                for k in ("o", "oe"):
                    if info.get(k) and not info.get("down"):
                        ds |= producers(info[k], set()) - {None}
                for r in info.get("readers", []):
                    ds |= consumers(r, set()) - {None}
                if info.get("down"):
                    iname, cm, cport = info["down"]
                    key = child_maps.get(iname, {}).get(cm.port_domains.get(cport))
                    if key in dnames:
                        ds.add(dnames[key])
            elif p.direction == pyslang.ArgumentDirection.In:
                ds = consumers(p.name, set()) - {None}
            else:
                ds = producers(p.name, set()) - {None}
                if not ds:
                    ins = {r for r in self._comb_inputs(p.name, comb_deps)}
                    for i in ins:
                        ds |= consumers(i, set()) - {None}
            if len(ds) == 1:
                pdom[p.name] = next(iter(ds))
            elif not ds and len(doms) == 1:
                pdom[p.name] = doms[0]
            elif not ds:
                pdom[p.name] = None
                if doms:   # it is normal for a combinational module to have no domain
                    self._undecided.add(p.name)
            else:
                pdom[p.name] = sorted(ds)[0]
                self._review(mod, self._loc(p), "port_domain",
                             f"port {p.name} is used by several domains: {', '.join(sorted(ds))} (kept in {pdom[p.name]}. Fix in R2 if it is asynchronous)")
        return pdom

    def _comb_inputs(self, n, comb_deps, seen=None) -> set[str]:
        seen = seen or set()
        if n in seen:
            return set()
        seen.add(n)
        out = set()
        for r in comb_deps.get(n, set()):
            out.add(r)
            out |= self._comb_inputs(r, comb_deps, seen)
        return out

    # ------------------------------------------------------------------ parameters and ports
    def _expr(self, node, scope, mod: str) -> str:
        """Original expression. Numeric macros and package/$unit constants keep their names and move to localparam; other macros are expanded."""
        text = self.d.text(node)
        return self._fix_text(text, node, scope, mod)

    def _fix_text(self, text: str, node, scope, mod: str) -> str:
        used = re.findall(r"`([A-Za-z_][A-Za-z0-9_$]*)", text)
        if used:
            if all(u in self.d.macros and self.d.macros[u].numeric for u in used):
                for u in used:
                    self._need_macro(u)
                text = re.sub(r"`([A-Za-z_][A-Za-z0-9_$]*)", r"\1", text)
            else:
                text = str(node).strip()
        for pkg, member in PKG_RE.findall(text):
            self._need_const(f"{pkg}::{member}", member, scope)
        text = PKG_RE.sub(r"\2", text)
        for ident in set(IDENT_RE.findall(text)):
            if ident in self._local_names:
                continue
            try:
                sym = scope.lookupName(ident)
            except Exception:
                sym = None
            if sym is not None and sym.kind == SK.Parameter and outside_module(sym):
                self._need_const(ident, ident, scope, sym)
        return " ".join(text.split())

    def _need_macro(self, name: str) -> None:
        """Macros referenced by a macro are added first, so localparam declarations precede their use (e203 `E203_ITCM_ADDR_WIDTH → `E203_CFG_...)."""
        if name in self._macros_used:
            return
        m = self.d.macros[name]
        for u in re.findall(r"`([A-Za-z_][A-Za-z0-9_$]*)", m.value):
            if u in self.d.macros and u not in self._macros_used:
                self._need_macro(u)
        self._macros_used.setdefault(name, None)

    def _need_const(self, ref: str, member: str, scope, sym=None) -> None:
        if member in self._consts_used:
            return
        if sym is None:
            try:
                sym = scope.lookupName(ref)
            except Exception:
                sym = None
        val = None
        if sym is not None and sym.kind == SK.Parameter:
            val = const_text(sym.value)
        self._consts_used[member] = val

    def _macro_localparams(self, mod: str) -> list[dict]:
        out = []
        for name in self._macros_used:
            m = self.d.macros[name]
            out.append({"name": name, "type": "int", "default": re.sub(r"`([A-Za-z_][A-Za-z0-9_$]*)", r"\1", m.value),
                        "local": True, "_macro": True})
        for name, val in self._consts_used.items():
            if val is None:
                self._reject(mod, None, "const", f"cannot determine the value of package/$unit constant {name}")
                continue
            out.append({"name": name, "type": "int", "default": val, "local": True, "_macro": True})
        return out

    def _params(self, inst, body, top: bool, mod: str) -> list[dict]:
        self._macros_used: dict[str, None] = {}
        self._consts_used: dict[str, str | None] = {}
        self._local_names = {p.name for p in body.parameters} | {m.name for m in body if m.kind == SK.Parameter}
        used = self._used_names(body)
        self._scan_body_consts(inst, body, mod)
        self._removed_params: dict[str, str] = {}
        out = []
        for m in self._param_syms(body):
            ptype = self._param_type(m, body, mod)
            if top and m.name in self.d.inp.params:
                default = str(self.d.inp.params[m.name])
            elif top and not m.isLocalParam and (expr := self._derived_default(m, body, mod)) is not None:
                default = expr   # stays derived, so overriding the parameters it is computed from still works
            elif not m.isLocalParam:
                # value of the fixed configuration (for child modules, the value elaborated at the instance, to match the unrolled generate structure)
                default = const_text(m.value)
            else:
                init = getattr(m.syntax, "initializer", None) if m.syntax is not None else None
                init = init.expr if init is not None else None
                default = self._expr(init, body, mod) if init is not None else const_text(m.value)
            entry = {"name": m.name, "type": ptype, "default": default}
            if m.isLocalParam:
                entry["local"] = True
            if m.name not in used and not m.isLocalParam:
                self._review(mod, self._loc(m), "unused_param",
                             f"parameter {m.name} is not used in the chosen structure (only used in generate conditions or unchosen branches). "
                             f"The branch is chosen with the fixed value {default} and the parameter removed")
                self._removed_params[m.name] = default   # this value is given when building the original (r4.ref_params)
                continue
            if m.name not in used and m.isLocalParam:
                continue
            out.append(entry)
        return out

    def _derived_default(self, m, body, mod: str) -> str | None:
        """The default expression of a parameter computed from other parameters of the module, else None."""
        init = getattr(m.syntax, "initializer", None) if m.syntax is not None else None
        if init is None:
            return None
        text = self.d.text(init.expr)
        if not (set(IDENT_RE.findall(text)) & (self._local_names - {m.name})):
            return None
        return self._expr(init.expr, body, mod)

    def _scan_body_consts(self, inst, body, mod: str) -> None:
        """Numeric macros and package/$unit constants used anywhere in the module source (including behavior) move to localparam too
        (so the Porter can use names such as `DW` or `K` in fragments)."""
        text = self.d.module_source(inst.definition)["text"]
        for u in set(re.findall(r"`([A-Za-z_][A-Za-z0-9_$]*)", text)):
            if u in self.d.macros and self.d.macros[u].numeric:
                self._need_macro(u)
        for pkg, member in set(PKG_RE.findall(text)):
            self._need_const(f"{pkg}::{member}", member, body)
        for ident in set(IDENT_RE.findall(text)) - self._local_names:
            try:
                sym = body.lookupName(ident)
            except Exception:
                sym = None
            if sym is not None and sym.kind == SK.Parameter and outside_module(sym):
                self._need_const(ident, ident, body, sym)

    def _param_syms(self, body):
        seen = set()
        for m in body:
            if m.kind == SK.Parameter and m.name not in seen:
                seen.add(m.name)
                yield m

    def _param_type(self, m, body, mod: str) -> str:
        ts = m.declaredType.typeSyntax
        t = self.d.text(ts) if ts is not None else ""
        t = re.sub(r"\b(parameter|localparam)\b", "", t).strip()
        if not t or t in ("integer", "int"):
            return "int"
        if t.startswith("["):
            return "logic " + self._fix_text(t, ts, body, mod)
        return self._fix_text(t, ts, body, mod)

    def _used_names(self, body) -> set[str]:
        """Names appearing in the source of the chosen structure (ports, declarations, blocks, instances). Parameter initializers only of the parameters used (closure)."""
        texts: list[str] = []
        pinit: dict[str, str] = {}

        def walk(scope):
            for m in scope:
                if m.kind == SK.Parameter:
                    init = m.declaredType.initializerSyntax
                    pinit[m.name] = self.d.text(init) if init is not None else ""
                    continue
                if m.kind == SK.GenerateBlock:
                    if not m.isUninstantiated:
                        walk(m)
                    continue
                if m.kind == SK.GenerateBlockArray:
                    for e in m:
                        if e.kind == SK.GenerateBlock and not e.isUninstantiated:
                            walk(e)
                    continue
                if m.kind == SK.Port:
                    isym = m.internalSymbol
                    if isym is not None and isym.declaredType is not None and isym.declaredType.typeSyntax is not None:
                        texts.append(self.d.text(isym.declaredType.typeSyntax))
                    continue
                if m.kind == SK.Instance:
                    try:
                        texts.append(self.d.text(m.syntax.parent.parameters))
                    except AttributeError:
                        pass
                    texts.append(self.d.text(m.syntax))
                    continue
                syn = getattr(m, "syntax", None)
                if syn is not None:
                    if m.kind in (SK.Net, SK.Variable) and syn.parent is not None:
                        texts.append(self.d.text(syn.parent))
                    else:
                        texts.append(self.d.text(syn))
        walk(body)
        used = set()
        for t in texts:
            used |= set(IDENT_RE.findall(t))
        frontier = [n for n in used if n in pinit]
        while frontier:
            n = frontier.pop()
            for x in IDENT_RE.findall(pinit.get(n, "")):
                if x not in used:
                    used.add(x)
                    if x in pinit:
                        frontier.append(x)
        return used

    def _port_type(self, p, body, mod: str) -> str:
        isym = p.internalSymbol
        ts = isym.declaredType.typeSyntax if isym is not None else None
        t = self.d.text(ts) if ts is not None else ""
        t = re.sub(r"\b(wire|reg|logic|var|tri|input|output|inout|bit)\b", "", t).strip()
        if t.startswith("integer"):
            return "logic signed [31:0]"
        if re.match(r"^(signed|unsigned)?\s*(\[.*)?$", t):
            sign = re.match(r"^(signed|unsigned)?", t).group(1)
            dims = t[len(sign or ""):].strip()
            # if the source is empty (a non-ANSI declaration is on another line) use the width of the elaborated type
            if not dims and p.type.bitWidth > 1 and not t:
                return f"logic [{p.type.bitWidth - 1}:0]"
            dims = self._fix_text(dims, ts, body, mod) if dims else ""
            return " ".join(x for x in ("logic", sign, dims) if x)
        self._reject(mod, self._loc(p), "type_port", f"port {p.name}: its type cannot be moved to the IR: {t}")
        return "logic"

    def _ports(self, body, pdom, derived, mod: str) -> list[dict]:
        plist = [p for p in body.portList if p.kind == SK.Port and p.name not in derived]
        flat = []
        for p in plist:
            d = "input" if p.direction == pyslang.ArgumentDirection.In else "output"
            t = self._port_type(p, body, mod)
            if p.direction == pyslang.ArgumentDirection.InOut:
                info = self.tri.get(p.name)
                if info is None:
                    continue   # rejected by _tri_assigns
                if self.top_mod:
                    flat.append({"name": p.name, "dir": "inout", "type": t, "domain": info["domain"] or pdom.get(p.name)})
                    continue
                sp = self.cur.tri_split[p.name]
                dom = info["domain"] or pdom.get(p.name)
                if sp["style"] == "push_pull":
                    flat.append({"name": sp["o"], "dir": "output", "type": t, "domain": dom})
                flat.append({"name": sp["oe"], "dir": "output", "type": info["oe_type"], "domain": dom})
                flat.append({"name": sp["i"], "dir": "input", "type": t, "domain": dom})
                continue
            flat.append({"name": p.name, "dir": d, "type": t, "domain": pdom.get(p.name)})
        # bundle candidates: <base>_[t]valid / <base>_[t]ready
        names_ = {p["name"]: p for p in flat}
        bundles: dict[str, dict] = {}
        for p in flat:
            mm = re.match(r"^(.+?)_t?valid$", p["name"])
            if not mm:
                continue
            base = mm.group(1)
            ready = next((names_[n] for n in (f"{base}_tready", f"{base}_ready") if n in names_), None)
            if not ready or ready["dir"] == p["dir"] or base in names_:   # do not group if the bundle name collides with a port name
                continue
            members = [q for q in flat if q["name"].startswith(base + "_")]
            if any(sum(q["name"].endswith(k) for q in members) != 1 for k in ("valid", "ready")):
                continue   # with two or more handshake pairs (e203 nice_o and nice_o_itag) they cannot be seen as one bundle
            known = {q["domain"] for q in members if q["name"] not in self._undecided}
            if len(known) == 1:   # signals whose domain could not be determined because unused follow the bundle's domain
                for q in members:
                    if q["name"] in self._undecided:
                        q["domain"] = next(iter(known))
                        self._undecided.discard(q["name"])
            if len({q["domain"] for q in members}) != 1 or any(q["name"] in {s for b in bundles.values() for s in b["names"]} for q in members):
                self._review(mod, None, "bundle", f"signals of bundle candidate {base} have mixed domains, so not bundled")
                continue
            bundles[base] = {"names": [q["name"] for q in members], "role": "source" if p["dir"] == "output" else "sink",
                             "domain": p["domain"]}
        for n in sorted(self._undecided):
            self._review(mod, None, "port_domain", f"port {n} has no determinable domain (unused or only on combinational paths; left as an asynchronous port)")
        out, placed = [], set()
        for p in flat:
            b = next((k for k, v in bundles.items() if p["name"] in v["names"]), None)
            if b is None:
                out.append(p)
            elif b not in placed:
                placed.add(b)
                v = bundles[b]
                out.append({"bundle": b, "protocol": "valid_ready", "role": v["role"], "domain": v["domain"],
                            "signals": [{k: q[k] for k in ("name", "dir", "type")} for q in flat if q["name"] in v["names"]]})
        return out

    # ------------------------------------------------------------------ instances and connections
    def _net(self, inst, port: str) -> str | None:
        """Parent net name connected to a child instance port (only when it is a single name)."""
        try:
            pc = inst.getPortConnection(inst.body.findPort(port))
        except Exception:
            pc = None
        if pc is None or pc.expression is None:
            return None
        e = strip_conv(pc.expression)
        return e.symbol.name if e.kind == EK.NamedValue else None

    def _connections(self, body, children, child_maps, dnames, input_ports, mod: str):
        instances, conns, signals, pending = [], [], [], []
        parent_ports = {p.name: p for p in body.portList if p.kind == SK.Port}
        # internal nets: who drives and who reads
        net_drivers: dict[str, list[str]] = {}
        net_readers: dict[str, list[str]] = {}
        for iname, c in children:
            for pc in c.portConnections:
                if pc.expression is None:
                    continue
                e = strip_conv(pc.expression)
                if e.kind != EK.NamedValue:
                    continue
                n = e.symbol.name
                (net_drivers if pc.port.direction == pyslang.ArgumentDirection.Out else net_readers).setdefault(n, []).append(f"{iname}.{pc.port.name}")
        logic_reads: set[str] = set()
        for p in self._procs(body, mod):
            logic_reads |= p.reads
        for info in self.tri.values():   # o and oe read by the tristate of top (original tristate assign)
            logic_reads |= {info[k] for k in ("o", "oe") if info.get(k)}
        ids = set()

        def cid(base: str) -> str:
            n, i = re.sub(r"[^A-Za-z0-9_]", "_", base), 2
            k = n
            while k in ids:
                k, i = f"{n}_{i}", i + 1
            ids.add(k)
            return k

        for iname, c in children:
            cm = self.mods.get(c.definition.name)
            if not cm:
                continue
            entry = {"name": iname, "module": c.definition.name}
            params = self._inst_params(c, body, mod)
            if params:
                entry["params"] = params
            dm = {cd: dnames[key] for cd, key in child_maps.get(iname, {}).items() if key in dnames}
            entry["domain_map"] = dm
            instances.append(entry)
            cdoms = cm.ir.get("domains", [])
            child_derived = {d["clock"] for d in cdoms} | {d["reset"]["port"] for d in cdoms if d.get("reset")} | \
                            {x["port"] for d in cdoms if d.get("reset") for x in d["reset"].get("extra", [])}
            cren = cm.renames
            for pc in c.portConnections:
                pname = pc.port.name
                if pname in child_derived or cren.get(pname) in child_derived:
                    continue
                pname = cren.get(pname, pname)   # name changed in the child module (SV reserved word)
                if pname in cm.tri_split:
                    conns += self._tri_conns(iname, cm.tri_split[pname], pc, mod, cid)
                    continue
                out_dir = pc.port.direction == pyslang.ArgumentDirection.Out
                e = pc.expression
                if e is None:
                    if not out_dir:
                        pending.append({"instance": iname, "port": pname, "dir": "input", "expr": None,
                                        "note": "unconnected input (z/x in the original)"})
                        self._review(mod, self._loc(c), "unconnected_input", f"input {iname}.{pname} is not connected")
                    continue
                se = strip_conv(e)
                conv = se is not None and se.type.bitWidth != pc.port.type.bitWidth
                if se.kind == EK.NamedValue and not conv:
                    n = se.symbol.name
                    if n in parent_ports:
                        frm, to = (f"{iname}.{pname}", f"self.{n}") if out_dir else (f"self.{n}", f"{iname}.{pname}")
                        conns.append({"id": cid(f"c_{iname}_{pname}"), "from": frm, "to": to})
                        continue
                    drivers, readers = net_drivers.get(n, []), net_readers.get(n, [])
                    if out_dir:
                        if len(drivers) == 1 and n not in logic_reads and readers:
                            for r in readers:
                                conns.append({"id": cid(f"c_{iname}_{pname}_{r.split('.')[0]}"), "from": f"{iname}.{pname}", "to": r})
                            continue
                        if not readers and n not in logic_reads:
                            continue  # output nobody reads
                        self._signal(signals, n, body, mod)
                        conns.append({"id": cid(f"c_{iname}_{pname}"), "from": f"{iname}.{pname}", "to": f"self.{n}"})
                        continue
                    if len(drivers) == 1 and n not in logic_reads:
                        continue  # connected inst→inst on the output side above
                    self._signal(signals, n, body, mod)
                    conns.append({"id": cid(f"c_{iname}_{pname}"), "from": f"self.{n}", "to": f"{iname}.{pname}"})
                    continue
                pe = e.left if e.kind == EK.Assignment else e
                pending.append({"instance": iname, "port": pname, "dir": "output" if out_dir else "input",
                                "expr": self.d.text(pe.syntax) if pe.syntax is not None else str(pe),
                                "note": "connection of different width" if conv else "connection that is not a single name (slice, concatenation, constant, expression)"})
        return instances, conns, signals, pending

    def _signal(self, signals: list[dict], n: str, body, mod: str) -> None:
        if any(s["name"] == n for s in signals):
            return
        sym = body.find(n)
        t = "logic"
        if sym is not None and sym.declaredType is not None and sym.declaredType.typeSyntax is not None:
            raw = self.d.text(sym.declaredType.typeSyntax)
            raw = re.sub(r"\b(wire|reg|logic|var|tri)\b", "", raw).strip()
            t = " ".join(x for x in ("logic", self._fix_text(raw, sym.declaredType.typeSyntax, body, mod)) if x)
        elif sym is not None and sym.type.bitWidth > 1:
            t = f"logic [{sym.type.bitWidth - 1}:0]"
        signals.append({"name": n, "kind": "wire", "type": t})

    def _inst_params(self, c, body, mod: str) -> dict[str, str]:
        out: dict[str, str] = {}
        try:
            pv = c.syntax.parent.parameters
        except AttributeError:
            pv = None
        child_params = [p for p in c.body.parameters if not p.isLocalParam]
        if pv is None:
            return self._defparams(c, out)
        genvars = self._genvars(c)
        for i, pa in enumerate(pv.parameters):
            if pa.kind == pyslang.SyntaxKind.NamedParamAssignment:
                pname = pa.name.valueText
                expr = pa.expr
            else:
                if i >= len(child_params):
                    continue
                pname = child_params[i].name
                expr = pa.expr
            if expr is None:
                continue
            text = self._expr(expr, body, mod)
            if set(IDENT_RE.findall(text)) & genvars:
                sym = next((p for p in c.body.parameters if p.name == pname), None)
                text = const_text(sym.value) if sym is not None else text
            out[pname] = text
        return self._defparams(c, out)

    def _defparams(self, c, out: dict[str, str]) -> dict[str, str]:
        """Parameters changed by defparam (not in the instance syntax): assign the elaborated value."""
        cm = self.mods.get(c.definition.name)
        defaults = {p["name"]: p["default"] for p in (cm.ir.get("params", []) if cm else [])}
        for p in c.body.parameters:
            if not p.isLocalParam and p.name not in out and (p.isOverridden or const_text(p.value) != defaults.get(p.name)):
                out[p.name] = const_text(p.value)
        return out

    def _genvars(self, c) -> set[str]:
        return set(next((v for (sc, n, _), v in self.genvars.items() if n == c.name and v), frozenset()))

    # ------------------------------------------------------------------ names
    def _apply_renames(self, mod: Mod) -> None:
        ir = mod.ir
        ren = {}
        for p in ir["ports"]:
            for s in (p["signals"] if "signals" in p else [p]):
                if s["name"] in SV_KEYWORDS:
                    ren[s["name"]] = s["name"] + "_"
            if "bundle" in p and p["bundle"] in SV_KEYWORDS:
                ren[p["bundle"]] = p["bundle"] + "_"
        for p in ir["params"]:
            if p["name"] in SV_KEYWORDS:
                ren[p["name"]] = p["name"] + "_"
        for i in ir.get("instances", []):
            if i["name"] in SV_KEYWORDS:
                ren[i["name"]] = i["name"] + "_"
        for s in ir.get("signals", []):
            if s["name"] in SV_KEYWORDS:
                ren[s["name"]] = s["name"] + "_"
        for d in ir["domains"]:
            for n in (d["clock"], *([d["reset"]["port"]] if d.get("reset") else [])):
                if n in SV_KEYWORDS:
                    ren[n] = n + "_"
        if not ren:
            return
        mod.renames = ren
        sub = lambda t: IDENT_RE.sub(lambda m: ren.get(m.group(0), m.group(0)), t)
        # keywords of type letters (logic, etc.) are kept; only the expression inside brackets is replaced
        sub_type = lambda t: re.sub(r"\[[^\]]*\]", lambda m: sub(m.group(0)), t)

        def ident(n: str) -> str:
            return ren.get(n, n)
        for p in ir["ports"]:
            if "bundle" in p:
                p["bundle"] = ident(p["bundle"])
            for x in (p["signals"] if "bundle" in p else [p]):
                x["name"] = ident(x["name"])
                x["type"] = sub_type(x["type"])
        for p in ir["params"]:
            p["name"] = ident(p["name"])
            p["default"] = sub(p["default"])
            p["type"] = sub_type(p["type"])
        for d in ir["domains"]:
            d["clock"] = ident(d["clock"])
            if d.get("reset"):
                d["reset"]["port"] = ident(d["reset"]["port"])
                for x in d["reset"].get("extra", []):
                    x["port"] = ident(x["port"])
        for i in ir.get("instances", []):
            i["name"] = ident(i["name"])
            i["params"] = {k: sub(v) for k, v in i.get("params", {}).items()} if "params" in i else i.get("params")
            if i.get("params") is None:
                i.pop("params", None)
        for sg in ir.get("signals", []):
            sg["name"] = ident(sg["name"])
            sg["type"] = sub_type(sg["type"])
        for c in ir.get("connections", []):
            for k in ("from", "to"):
                a, b = c[k].split(".", 1)
                c[k] = f"{a if a == 'self' else ident(a)}.{ident(b) if a == 'self' else b}"
        for b in ir.get("blocks", []):
            for k in ("pad", "o", "oe", "i"):
                if k in b:
                    b[k] = ident(b[k])
        self._review(mod.name, (mod.source["file"], mod.source["line"]), "rename",
                     "renamed names that are SV reserved words: " + ", ".join(f"{a} → {b}" for a, b in ren.items()))


# ---------------------------------------------------------------------- helpers
def scope_name(scope) -> str:
    try:
        return scope.containingInstance.definition.name
    except AttributeError:
        return getattr(scope, "name", "?")


def loc_key(sym) -> tuple[int, int]:
    """Stable key of a symbol (pyslang returns a new Python object on every traversal)."""
    return (sym.location.buffer.id, sym.location.offset)


def outside_module(sym) -> bool:
    """Whether the symbol is declared outside a module ($unit, package)."""
    try:
        return sym.parentScope.containingInstance is None
    except Exception:
        return False


def sym_name(expr) -> str | None:
    e = strip_conv(expr)
    if e.kind == EK.NamedValue:
        return e.symbol.name
    try:
        s = e.getSymbolReference()
        return s.name if s is not None else None
    except Exception:
        return None


def strip_conv(e):
    """Strip conversions. For an output port connection (assignment to a net) the left-hand net."""
    if e is not None and e.kind == EK.Assignment:
        e = e.left
    while e is not None and e.kind == EK.Conversion:
        e = e.operand
    return e


def names(node) -> set[str]:
    out: set[str] = set()

    def cb(n):
        if isinstance(n, pyslang.Expression) and n.kind == EK.NamedValue:
            if n.symbol.kind not in (SK.Parameter, SK.EnumValue, SK.Genvar):
                out.add(n.symbol.name)
        return pyslang.VisitAction.Advance
    node.visit(cb)
    return out


def rw(node) -> tuple[set[str], set[str]]:
    """(names read, names written). The root of an assignment target is a write; names inside the target index and the right side are reads."""
    reads: set[str] = set()
    writes: set[str] = set()

    def cb(n):
        if isinstance(n, pyslang.Expression):
            if n.kind == EK.Assignment:
                root = n.left.getSymbolReference()
                if root is not None:
                    writes.add(root.name)
                reads.update(names(n.right))
                reads.update(names(n.left) - ({root.name} if root is not None else set()))
                return pyslang.VisitAction.Skip
            if n.kind == EK.NamedValue and n.symbol.kind not in (SK.Parameter, SK.EnumValue, SK.Genvar):
                reads.add(n.symbol.name)
        return pyslang.VisitAction.Advance
    node.visit(cb)
    return reads, writes


def has_delay(node) -> bool:
    found = []

    def cb(n):
        if isinstance(n, pyslang.Statement) and n.kind == STK.Timed:
            k = n.timing.kind
            if k in (pyslang.TimingControlKind.Delay, pyslang.TimingControlKind.Delay3, pyslang.TimingControlKind.CycleDelay):
                found.append(n)
                return pyslang.VisitAction.Interrupt
        return pyslang.VisitAction.Advance
    if node is not None:
        node.visit(cb)
    return bool(found)


def top_stmts(stmt) -> list:
    """List of top statements with begin/end stripped."""
    s = stmt
    while s is not None and s.kind == STK.Block:
        s = s.body
    if s is None:
        return []
    if s.kind == STK.List:
        return [x for x in s.list if x.kind != STK.Empty]
    return [s]


def first_stmt(stmt):
    """Strip begin/end and statement lists and return the first statement. With several statements, only if the first is an if (None if there is a rest)."""
    s = stmt
    while s is not None:
        if s.kind == STK.Block:
            s = s.body
        elif s.kind == STK.List:
            items = [x for x in s.list if x.kind != STK.Empty]
            if len(items) != 1:
                return None
            s = items[0]
        else:
            return s if s.kind == STK.Conditional else None
    return None


def cond_signal(stmt) -> tuple[str, str] | None:
    """(name, active polarity) if the if condition is a single signal (`x`, `!x`, `~x`, `x == 0/1`, `x != 0/1`)."""
    if stmt is None or stmt.kind != STK.Conditional or len(stmt.conditions) != 1:
        return None
    e = strip_conv(stmt.conditions[0].expr)
    neg = False
    while e.kind == EK.UnaryOp and e.op in (pyslang.UnaryOperator.LogicalNot, pyslang.UnaryOperator.BitwiseNot):
        neg = not neg
        e = strip_conv(e.operand)
    if e.kind == EK.BinaryOp and e.op in (pyslang.BinaryOperator.Equality, pyslang.BinaryOperator.Inequality,
                                          pyslang.BinaryOperator.CaseEquality, pyslang.BinaryOperator.CaseInequality):
        l, r = strip_conv(e.left), strip_conv(e.right)
        if l.kind != EK.NamedValue:
            l, r = r, l
        if l.kind != EK.NamedValue or r.constant is None:
            return None
        try:
            v = int(str(r.constant).split("'")[-1].lstrip("bdhoBDHO") or "0", 0)
        except ValueError:
            return None
        eq = e.op in (pyslang.BinaryOperator.Equality, pyslang.BinaryOperator.CaseEquality)
        high = (v == 1) == eq
        return (l.symbol.name, "high" if high != neg else "low")
    if e.kind == EK.NamedValue and e.type.bitWidth == 1:
        return (e.symbol.name, "low" if neg else "high")
    return None


def const_only(stmt) -> bool:
    """Whether the right-hand sides of assignments are all constants (parameters, literals)."""
    ok = [True]

    def cb(n):
        if isinstance(n, pyslang.Expression) and n.kind == EK.Assignment:
            if names(n.right):
                ok[0] = False
                return pyslang.VisitAction.Interrupt
            return pyslang.VisitAction.Skip
        if isinstance(n, pyslang.Statement) and n.kind in (STK.Conditional, STK.Case, STK.ForLoop):
            pass
        return pyslang.VisitAction.Advance
    stmt.visit(cb)
    return ok[0]


def const_text(v) -> str:
    """ConstantValue → SV literal text. Integers in decimal."""
    s = str(v)
    m = re.match(r"^(\d+)'s?([bdho])([0-9a-fA-FxXzZ_]+)$", s)
    if m:
        width, base, digits = m.groups()
        if re.search(r"[xXzZ]", digits):
            return s
        n = int(digits.replace("_", ""), {"b": 2, "d": 10, "h": 16, "o": 8}[base])
        return str(n) if int(width) >= 32 else f"{width}'d{n}"
    return s
