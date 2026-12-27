"""Cycle-level executor (design model) of `lang: py` IR.

Executes Python fragments with the same meaning as SV. Verdicts always come from simulating the emitted RTL; this executor is used for two things.
- Translator check: compares the outputs of this executor and the RTL cycle by cycle on the same stimulus (`pipeline/verify/pyequiv.py`).
- Fast run before RTL: runs the design model directly without a harness.

Semantics (unsigned values only):
- Expression widths are computed with the same rules as the translator (`pyfrag.Widths`, IEEE 1800 rules with integer literals following the context width).
- `comb` is blocking; `seq` and `fsm` update all at once at the clock edge (non-blocking). A `seq` with reset loads the reset value
  during reset. An asynchronous reset holds the reset value immediately while asserted.
- Combinational logic is recomputed until values stop changing (combinational loops are blocked by Validator V6).
- With several clock domains, `step(set of domains)` advances together the top domains that have an active edge at that time
  (edges at the same time compute from pre-edge values and update together, like non-blocking in RTL). The caller decides edge times
  (`schedule`). `step()` advances all domains together. The active edge of a falling-edge domain (`edge: neg`) is the falling edge of the clock
  (falling of `schedule`). Inside the executor it is treated like a rising-edge domain.
- An extra synchronous reset loads the reset value at the edge after the main reset. A `reset.synchronize` domain uses the reset passed through the `rst_sync` cell.
- Standard cells (`2ff`/`gray`/`pulse` of `cdc_sync`, `cdc_fifo`, `rst_sync`) are executed with the same meaning as the RTL in
  `pipeline/emitter/stubs/`. Cell reset follows the module's reset style (asynchronous or synchronous, `ASYNC_RST`).
  Cell internal registers are kept in the value table as `<instance path>u_<id>.<register>`.

Supported: `comb`/`seq`/`fsm`/`memory` (inferred)/`cdc_sync`/`cdc_fifo`/`tristate` blocks, instances and connections (hierarchy). No struct or signed yet.
Memory words are kept in the value table under `<name>[<address>]` keys (a never-written word is 0).
A module with SV fragments (`lang: sv`) can be executed only when its behavior blocks are only cells, memories and `tristate` (a structure-only Block Top).
- `tristate` (inout port P of the top module): meets the outside through the same ports as the harness pad model. Inputs P_pad_o, P_pad_oe (outside device),
  output P_pad_val (pad value). A pad bit takes the block value if the block drives it, else the outside value if the outside drives it, else 1 from the pull-up
  (same as the weak outside drive and pull-up of the harness wrapper). `i` is the pad value. `tristate` of a non-top module is not executed.
"""
from __future__ import annotations

import ast
import types

from pipeline.ir.model import Module
from pipeline.ir.pyfrag import FragError, Widths, mask, operand_w, parse_body, parse_expr, parse_literal, type_width, w_val


class SimError(Exception):
    pass


class _Ret(Exception):
    """return of a function body."""

    def __init__(self, v: int):
        self.v = v


CELLS = ("cdc_sync", "cdc_fifo")
PAD_SUFFIX = ("_pad_o", "_pad_oe", "_pad_val")   # pad model ports of the harness (same as pipeline/tb/gen.py)


def _bin2gray(v: int) -> int:
    return v ^ (v >> 1)


def _gray2bin(g: int) -> int:
    b = 0
    while g:
        b ^= g
        g >>= 1
    return b


def schedule(periods: dict[str, int], until: int, falling=()) -> list[tuple[int, set[str]]]:
    """Active edges from time 0 to until with per-domain periods (ps): [(time, domains active at that time)]. All clocks rise together
    at time 0. Domains in falling (falling-edge domains) are active at the falling edge half a period later."""
    times: dict[int, set[str]] = {}
    for d, per in periods.items():
        off = per // 2 if d in falling else 0
        for k in range((until - off) // per + 1 if until >= off else 0):
            times.setdefault(k * per + off, set()).add(d)
    return sorted(times.items())


class _Scope:
    """Namespace of one module instance. Signals are in the simulator-wide table as `prefix + name`."""

    def __init__(self, sim: "PySim", m: Module, prefix: str, params: dict[str, str]):
        self.sim, self.m, self.prefix = sim, m, prefix
        if m.lang != "py" and any(b["kind"] not in ("memory", "tristate", *CELLS) for b in m.blocks):
            raise SimError(f"{m.name}: SV fragment modules cannot be executed (only lang: py)")
        for b in m.blocks:
            if b["kind"] not in ("comb", "seq", "fsm", "memory", "tristate", *CELLS):
                raise SimError(f'{m.name}: block the executor does not know yet {b["kind"]}')
            if b["kind"] == "tristate" and prefix:
                raise SimError(f'{m.name}: tristate is executed only in the top module (inout is the top and block_top boundary)')
        try:
            self.wd = Widths.of(m.source_raw, params)
            self.consts, self.width = self.wd.consts, self.wd.width
            storage = m.storage()
            # blocks to run: reparse the source (Python)
            src = {b["id"]: b for b in m.source_raw.get("blocks", [])}
            self.combs: list[list[ast.stmt]] = []
            self.seqs: list[tuple[str, list[ast.stmt], list[tuple[str, int]]]] = []
            self.fsms: list[tuple[str, str, int, dict[int, list[tuple[ast.expr, int]]]]] = []
            self.cells: list[dict] = []
            self.tris: list[dict] = []
            for b in m.blocks:
                sb = src.get(b["id"], b)
                if b["kind"] == "comb":
                    self.combs.append(parse_body(sb["body"]))
                elif b["kind"] == "memory":
                    continue
                elif b["kind"] == "tristate":
                    self.tris.append(b)
                elif b["kind"] in CELLS:
                    self.cells.append(b)
                elif b["kind"] == "seq":
                    resets = [(n, parse_literal(storage[n].reset, self.width[n], self.consts))
                              for n in b["writes"] if storage[n].reset is not None]
                    self.seqs.append((b["domain"], parse_body(sb["body"]), resets))
                else:
                    trs: dict[int, list[tuple[ast.expr, int]]] = {}
                    for t in sb["transitions"]:
                        trs.setdefault(self.consts[t["from"]], []).append((parse_expr(t["cond"]), self.consts[t["to"]]))
                    self.fsms.append((b["domain"], f'{b["state_name"]}_q', self.consts[b["reset_state"]], trs))
            # function/task: a namespace per body with only arguments and local variables (module signals enter only as arguments. The Validator blocks recursion)
            self.fns: dict[str, tuple[dict, list[ast.stmt], _Scope]] = {}
            srcf = {f["name"]: f for f in m.source_raw.get("functions", [])}
            for f in m.functions:
                fsc = _Scope.__new__(_Scope)
                fsc.sim, fsc.m, fsc.prefix = types.SimpleNamespace(val={}), m, ""
                fsc.wd = self.wd.fn_scope(f["name"])
                fsc.consts, fsc.width, fsc.fns = fsc.wd.consts, fsc.wd.width, self.fns
                self.fns[f["name"]] = (f, parse_body(srcf.get(f["name"], f)["body"]), fsc)
        except FragError as e:
            raise SimError(f"{m.name}: {e}") from None
        for n, w in self.width.items():
            sim.width[prefix + n] = w
            sim.val.setdefault(prefix + n, 0)

    # -- expressions (same width rules as the translator: pyfrag.Widths) --
    def _w(self, n: ast.expr, env: dict[str, int]) -> int:
        return self.wd.self_w(n, env)

    def _ci(self, n: ast.expr, env: dict[str, int]) -> int:
        return self.wd.const(n, env)

    def _bits(self, name: str, hi: int, lo: int) -> tuple[int, int]:
        """Bit select [hi:lo] → (position in the value, width). With declaration `[32:1]`, [16:1] is 16 bits from position 0 (same as SV).
        If the declared range is unknown (function argument, etc.) assume LSB 0."""
        a, b = self.wd.bit_pos(name, hi), self.wd.bit_pos(name, lo)
        return min(a, b), abs(a - b) + 1

    def wid(self, n: str) -> int:
        """Signal width. A memory word (`mem[3]`) has the word width."""
        return self.width[n] if n in self.width else w_val(self.wd.mems[n.split("[")[0]], self.consts)

    def word(self, n: ast.Subscript, env: dict[str, int]) -> str | None:
        """Memory word key (`mem[3]`). None if the address exceeds the depth."""
        name = n.value.id
        i = self.ev(n.slice, env, operand_w(self._w(n.slice, env)))
        return f"{name}[{i}]" if i < self.wd.depth[name] else None

    def _get(self, name: str, env: dict[str, int]) -> int:
        if name in env:
            return env[name]
        if name in self.consts:
            return self.consts[name]
        return self.sim.val[self.prefix + name]

    def ev(self, n: ast.expr, env: dict[str, int], ctx: int) -> int:
        """Value computed at context width ctx (truncated to ctx bits)."""
        m = mask(ctx)
        if isinstance(n, ast.Name):
            return self._get(n.id, env) & m
        if isinstance(n, ast.Constant):
            return int(n.value) & m
        if isinstance(n, ast.BinOp):
            if isinstance(n.op, (ast.LShift, ast.RShift)):
                a = self.ev(n.left, env, ctx)
                b = self.ev(n.right, env, operand_w(self._w(n.right, env)))
                return (a << b if isinstance(n.op, ast.LShift) else a >> b) & m
            a, b = self.ev(n.left, env, ctx), self.ev(n.right, env, ctx)
            r = {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b, ast.BitAnd: a & b, ast.BitOr: a | b,
                 ast.BitXor: a ^ b}[type(n.op)]
            return r & m
        if isinstance(n, ast.UnaryOp):
            if isinstance(n.op, ast.Not):
                return int(not self.truth(n.operand, env)) & m
            v = self.ev(n.operand, env, ctx)
            if isinstance(n.op, ast.Invert):
                return ~v & m
            if isinstance(n.op, ast.USub):
                return -v & m
            return v
        if isinstance(n, ast.BoolOp):
            vals = (self.truth(v, env) for v in n.values)
            return int(all(vals) if isinstance(n.op, ast.And) else any(vals)) & m
        if isinstance(n, ast.Compare):
            w = operand_w(max(self._w(n.left, env), self._w(n.comparators[0], env)))
            a, b = self.ev(n.left, env, w), self.ev(n.comparators[0], env, w)
            r = {ast.Eq: a == b, ast.NotEq: a != b, ast.Lt: a < b, ast.LtE: a <= b, ast.Gt: a > b,
                 ast.GtE: a >= b}[type(n.ops[0])]
            return int(r) & m
        if isinstance(n, ast.IfExp):
            return self.ev(n.body if self.truth(n.test, env) else n.orelse, env, ctx)
        if isinstance(n, ast.Subscript):
            if n.value.id in self.wd.mems:
                k = self.word(n, env)
                return self.sim.val.get(self.prefix + k, 0) & m if k else 0
            base = self._get(n.value.id, env)
            if isinstance(n.slice, ast.Slice):
                sh, w = self._bits(n.value.id, self._ci(n.slice.lower, env), self._ci(n.slice.upper, env))
                return (base >> sh) & mask(w) & m
            i = self.ev(n.slice, env, operand_w(self._w(n.slice, env)))
            return (base >> self.wd.bit_pos(n.value.id, i)) & 1 & m
        if isinstance(n, ast.Call):
            f, a = n.func.id, n.args
            if f in self.fns:
                return self.call(f, a, env) & m
            if f == "u":
                return self._ci(a[1], env) & m
            if f == "cat":
                r = 0
                for x in a:
                    w = self._w(x, env)
                    r = (r << w) | self.ev(x, env, w)
                return r & m
            if f == "rep":
                w = self._w(a[1], env)
                v = self.ev(a[1], env, w)
                r = 0
                for _ in range(self._ci(a[0], env)):
                    r = (r << w) | v
                return r & m
            w = operand_w(self._w(a[0], env))
            v = self.ev(a[0], env, w)
            r = {"any_bits": int(v != 0), "all_bits": int(v == mask(w)), "parity": bin(v).count("1") & 1}[f]
            return r & m
        raise SimError(f"cannot execute the expression: {ast.dump(n)[:80]}")

    def truth(self, n: ast.expr, env: dict[str, int]) -> bool:
        return bool(self.ev(n, env, operand_w(self._w(n, env))))

    def call(self, name: str, args: list[ast.expr], env: dict[str, int]) -> int | dict[str, int]:
        """Run a function/task. Inputs are evaluated at the argument width. A function returns its value, a task the local values at its end."""
        f, body, fsc = self.fns[name]
        loc: dict[str, int] = {v["name"]: 0 for v in f.get("vars", [])}
        for a, x in zip(f["args"], args):
            aw = fsc.width[a["name"]]
            loc[a["name"]] = self.ev(x, env, max(aw, self._w(x, env))) & mask(aw) if a["dir"] == "input" else 0
        fsc.sim.val = loc

        def write(n, fn):
            loc[n] = fn(loc.get(n, 0)) & mask(fsc.width[n])
        try:
            fsc.run(body, {}, write)
        except _Ret as r:
            return r.v
        return 0 if f["kind"] == "function" else loc

    # -- statements --
    def run(self, body: list[ast.stmt], env: dict[str, int], write) -> None:
        """write(name, new value function): comb writes immediately, seq collects and writes at the edge."""
        for s in body:
            if isinstance(s, (ast.Assign, ast.AugAssign)):
                t = s.targets[0] if isinstance(s, ast.Assign) else s.target
                if isinstance(s, ast.AugAssign):
                    val_node = ast.BinOp(left=t, op=s.op, right=s.value)
                    val_node.left = ast.Name(t.id, ast.Load()) if isinstance(t, ast.Name) else \
                        ast.Subscript(t.value, t.slice, ast.Load())
                else:
                    val_node = s.value
                self.assign(t, val_node, env, write)
            elif isinstance(s, ast.If):
                self.run(s.body if self.truth(s.test, env) else s.orelse, env, write)
            elif isinstance(s, ast.For):
                args = [self._ci(a, env) for a in s.iter.args]
                lo, hi = (args[0], args[1]) if len(args) == 2 else (0, args[0])
                for i in range(lo, hi):
                    self.run(s.body, {**env, s.target.id: i}, write)
            elif isinstance(s, ast.Return):
                rw = w_val(self.wd.ret, self.consts)
                raise _Ret(self.ev(s.value, env, max(rw, self._w(s.value, env))) & mask(rw))
            elif isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and getattr(s.value.func, "id", None) in self.fns:
                name = s.value.func.id   # task: write the output argument values to the assignment targets
                loc = self.call(name, s.value.args, env)
                for a, x in zip(self.fns[name][0]["args"], s.value.args):
                    if a["dir"] == "output":
                        self.assign(x, ast.Constant(loc[a["name"]]), env, write)
            # pass and docstrings do nothing

    def assign(self, t: ast.expr, val: ast.expr, env: dict[str, int], write) -> None:
        if isinstance(t, ast.Name):
            w = self.width[t.id]
            v = self.ev(val, env, max(w, self._w(val, env))) & mask(w)
            write(t.id, lambda old: v)
            return
        name = t.value.id
        if name in self.wd.mems:
            k = self.word(t, env)
            w = self.wid(name + "[0]")
            v = self.ev(val, env, max(w, self._w(val, env))) & mask(w)
            if k:   # writes beyond the depth are ignored (same as SV)
                write(k, lambda old: v)
            return
        if isinstance(t.slice, ast.Slice):
            hi, lo = self._ci(t.slice.lower, env), self._ci(t.slice.upper, env)
        else:
            hi = lo = self.ev(t.slice, env, operand_w(self._w(t.slice, env)))
        sh, w = self._bits(name, hi, lo)
        v = self.ev(val, env, max(w, self._w(val, env))) & mask(w)
        write(name, lambda old: (old & ~(mask(w) << sh)) | (v << sh))

    def comb(self) -> None:
        val = self.sim.val

        def write(n, f):
            k = self.prefix + n
            val[k] = f(val.get(k, 0)) & mask(self.wid(n))
        for body in self.combs:
            self.run(body, {}, write)

    def edge(self, pending: dict[str, int], rising: set[str]) -> None:
        val = self.sim.val
        for dom, body, resets in self.seqs:
            if self.sim.dom_of[(self.prefix, dom)] not in rising:
                continue
            if resets and self.sim.reset_branch(self, dom):
                for n, r in resets:
                    pending[self.prefix + n] = r
                continue

            def write(n, f):
                k = self.prefix + n
                pending[k] = f(pending.get(k, val.get(k, 0))) & mask(self.wid(n))
            self.run(body, {}, write)
        for dom, q, reset, trs in self.fsms:
            k = self.prefix + q
            if self.sim.dom_of[(self.prefix, dom)] not in rising:
                continue
            if self.sim.reset_branch(self, dom):
                pending[k] = reset
                continue
            for cond, to in trs.get(val[k], []):
                if self.truth(cond, {}):
                    pending[k] = to
                    break

    def async_reset(self) -> None:
        for dom, _, resets in self.seqs:
            if resets and self.sim.async_reset_active(self, dom):
                for n, r in resets:
                    self.sim.val[self.prefix + n] = r
        for dom, q, reset, _ in self.fsms:
            if self.sim.async_reset_active(self, dom):
                self.sim.val[self.prefix + q] = reset


class PySim:
    """Design model executor. Inputs are applied and outputs read by the port names of `top`. Lower signals are `<instance>.<name>`."""

    def __init__(self, top: Module, library: dict[str, Module] | None = None, max_comb_iter: int = 64):
        self.top = top
        self.library = {**(library or {}), top.name: top}
        self.val: dict[str, int] = {}
        self.width: dict[str, int] = {}
        self.scopes: list[_Scope] = []
        self.links: list[tuple[str, str]] = []   # (receiver, giver): a connection is a combinational copy
        self.dom_of: dict[tuple[str, str], str] = {}     # (prefix, domain) → top domain (same edge)
        self.rst_src: dict[tuple[str, str], tuple] = {}  # (prefix, domain) → ("port", port, active value) | ("sync", rst_sync key)
        self.extra_src: dict[tuple[str, str], list[tuple[str, int]]] = {}   # extra synchronous resets: top (port, active value)
        self.rst_syncs: dict[str, tuple[str, tuple]] = {}   # rst_sync key → (top domain, source of the input reset)
        self.max_comb_iter = max_comb_iter
        dmap = {d: d for d in top.domains}
        self._build(top, "", {}, dmap, None)
        for p in top.ports:
            if p.derived:   # top clocks and resets
                self.width[p.name] = 1
                self.val.setdefault(p.name, 0)
        self.pads: dict[str, dict] = {}   # inout port → tristate block (run through pad model ports)
        for b in self.scopes[0].tris:
            w = self.scopes[0].wid(b["i"])
            self.pads[b["pad"]] = b
            for sfx, pw in zip(PAD_SUFFIX, (w, 1, w)):
                self.width[b["pad"] + sfx] = pw
                self.val.setdefault(b["pad"] + sfx, 0)

    def _build(self, m: Module, prefix: str, params: dict[str, str], dmap: dict[str, str],
               parent: tuple[str, dict[str, str]] | None) -> None:
        """parent: (parent prefix, this module's domain → parent domain). None for the top."""
        from pipeline.emitter.sv import _instance_nets

        for d, dd in m.domains.items():
            self.dom_of[(prefix, d)] = dmap[d]
            r = dd.get("reset")
            if r is None:   # domain without reset
                self.rst_src[(prefix, d)], self.extra_src[(prefix, d)] = ("none",), []
                continue
            if parent is None:
                src = ("port", r["port"], 0 if r["active"] == "low" else 1)
                self.extra_src[(prefix, d)] = [(x["port"], 0 if x["active"] == "low" else 1) for x in r.get("extra", [])]
            else:
                src = self.rst_src[(parent[0], parent[1][d])]
                self.extra_src[(prefix, d)] = self.extra_src[(parent[0], parent[1][d])]
            if r.get("synchronize"):
                key = f"{prefix}u_rst_sync_{d}"
                self.rst_syncs[key] = (dmap[d], src)
                for reg in ("s1", "out"):
                    self.width[f"{key}.{reg}"] = 1
                    self.val.setdefault(f"{key}.{reg}", 0)
                src = ("sync", key)
            self.rst_src[(prefix, d)] = src
        sc = _Scope(self, m, prefix, params)
        self.scopes.append(sc)
        for b in sc.cells:
            for reg, w in self._cell_regs(sc, b).items():
                self.width[reg] = w
                self.val.setdefault(reg, 0)
        if not m.instances:
            return
        nets, wires = _instance_nets(m, self.library)
        for type_, name, _ in wires:
            self.width[prefix + name] = type_width(type_, sc.consts, sc.wd.enums)
            self.val.setdefault(prefix + name, 0)
        for inst in m.instances:
            child = self.library[inst["module"]]
            cp = f'{prefix}{inst["name"]}.'
            # an instance parameter value is a parent constant name or an SV constant
            prm = {k: str(sc.consts[str(v)]) if str(v) in sc.consts else str(v) for k, v in inst.get("params", {}).items()}
            self._build(child, cp, prm, {cd: dmap[inst["domain_map"][cd]] for cd in child.domains},
                        (prefix, dict(inst["domain_map"])))
            for p in child.ports:
                if p.derived:
                    continue
                net = nets.get((inst["name"], p.name))
                if net is None:
                    continue
                parent_net = prefix + net[0]
                self.links.append((cp + p.name, parent_net) if p.dir == "input" else (parent_net, cp + p.name))

    # -- reset --
    def _asserted(self, src: tuple) -> bool:
        if src[0] == "none":
            return False
        if src[0] == "sync":
            return self.val[f"{src[1]}.out"] == 0
        return self.val.get(src[1], 0) == src[2]

    def in_reset(self, sc: _Scope, dom: str) -> bool:
        """Whether the main reset is asserted (for a domain synchronized inside the block, the synchronized reset)."""
        return self._asserted(self.rst_src[(sc.prefix, dom)])

    def reset_branch(self, sc: _Scope, dom: str) -> bool:
        """Whether the reset value is loaded at the edge: main reset or extra synchronous reset."""
        return self.in_reset(sc, dom) or any(self.val.get(p, 0) == a for p, a in self.extra_src[(sc.prefix, dom)])

    def async_reset_active(self, sc: _Scope, dom: str) -> bool:
        r = sc.m.domains[dom].get("reset")
        return bool(r and r["async"]) and self.in_reset(sc, dom)

    def _reset_ports(self) -> None:
        """Reset port value of a child module (read by comb fragments): the value of the connected reset."""
        for sc in self.scopes:
            if not sc.prefix:
                continue
            for d, dd in sc.m.domains.items():
                src, r = self.rst_src[(sc.prefix, d)], dd.get("reset")
                if r is None:
                    continue
                if r.get("synchronize"):   # what this module receives is the reset before synchronization
                    src = self.rst_syncs[f"{sc.prefix}u_rst_sync_{d}"][1]
                if src[0] == "sync":
                    out = self.val[f"{src[1]}.out"]
                    self.val[sc.prefix + r["port"]] = out if r["active"] == "low" else 1 - out
                else:
                    self.val[sc.prefix + r["port"]] = self.val.get(src[1], 0)
                for x, (p, _) in zip(r.get("extra", []), self.extra_src[(sc.prefix, d)]):
                    self.val[sc.prefix + x["port"]] = self.val.get(p, 0)

    # -- standard cells (same meaning as the RTL in stubs/) --
    @staticmethod
    def _fifo_a(b: dict) -> int:
        return b["depth"].bit_length() - 1

    def _cell_regs(self, sc: _Scope, b: dict) -> dict[str, int]:
        k = f'{sc.prefix}u_{b["id"]}.'
        if b["kind"] == "cdc_sync" and b["style"] == "pulse":
            return {k + "tog": 1, k + "s1": 1, k + "s2": 1, k + "s3": 1}
        if b["kind"] == "cdc_sync":
            w = sc.wid(b["dst"])
            return {k + "s1": w, k + "q": w}
        a = self._fifo_a(b) + 1
        return {k + r: a for r in ("wbin", "wgray", "rbin", "rgray", "wq1", "wq2", "rq1", "rq2")}

    def _cell_comb(self, sc: _Scope, b: dict) -> None:
        val, k, p = self.val, f'{sc.prefix}u_{b["id"]}.', sc.prefix
        if b["kind"] == "cdc_sync" and b["style"] == "pulse":
            val[p + b["dst"]] = val[k + "s2"] ^ val[k + "s3"]
        elif b["kind"] == "cdc_sync":
            val[p + b["dst"]] = val[k + "q"]
        else:
            a, depth = self._fifo_a(b), b["depth"]
            full = ((val[k + "wbin"] - _gray2bin(val[k + "rq2"])) & mask(a + 1)) == depth
            val[p + b["src"]["ready"]] = int(not full)
            val[p + b["dst"]["valid"]] = int(val[k + "rgray"] != val[k + "wq2"])
            val[p + b["dst"]["data"]] = val.get(f'{k}mem[{val[k + "rbin"] % depth}]', 0)

    @staticmethod
    def _cell_sides(b: dict) -> dict[str, tuple[str, ...]]:
        """Reset registers of a cell: side (src/dst) → register names."""
        sides = {"src": ("tog",) if b.get("style") == "pulse" else ("wbin", "wgray", "rq1", "rq2"),
                 "dst": ("s1", "s2", "s3") if b.get("style") == "pulse" else
                 ("s1", "q") if b["kind"] == "cdc_sync" else ("rbin", "rgray", "wq1", "wq2")}
        if b["kind"] == "cdc_sync" and b.get("style") != "pulse":
            del sides["src"]
        return sides

    def _cell_async(self, sc: _Scope, b: dict) -> None:
        """Cell reset is active-low on both sides (to 0). In an asynchronous-reset design 0 is held immediately while asserted."""
        if sc.m.reset_async() is False:   # synchronous-reset design: applied at the edge (_cell_edge)
            return
        k = f'{sc.prefix}u_{b["id"]}.'
        for side, regs in self._cell_sides(b).items():
            dom = b[f"{side}_domain"]
            if dom is not None and self.in_reset(sc, dom):
                for r in regs:
                    self.val[k + r] = 0

    def _cell_sync_reset(self, sc: _Scope, b: dict, rising: set[str], pending: dict[str, int]) -> None:
        """Cells of a synchronous-reset design: load 0 at the edge of the side under reset (takes priority over other updates of that side)."""
        if sc.m.reset_async() is not False:
            return
        k, p = f'{sc.prefix}u_{b["id"]}.', sc.prefix
        for side, regs in self._cell_sides(b).items():
            dom = b[f"{side}_domain"]
            if dom is not None and self.dom_of[(p, dom)] in rising and self.in_reset(sc, dom):
                for r in regs:
                    pending[k + r] = 0

    def _cell_edge(self, sc: _Scope, b: dict, rising: set[str], pending: dict[str, int]) -> None:
        val, k, p = self.val, f'{sc.prefix}u_{b["id"]}.', sc.prefix
        src_up = b["src_domain"] is not None and self.dom_of[(p, b["src_domain"])] in rising
        dst_up = self.dom_of[(p, b["dst_domain"])] in rising
        src_rst = b["src_domain"] is not None and self.in_reset(sc, b["src_domain"])
        dst_rst = self.in_reset(sc, b["dst_domain"])
        if b["kind"] == "cdc_sync" and b["style"] == "pulse":
            if src_up and not src_rst:
                pending[k + "tog"] = val[k + "tog"] ^ (val[p + b["src"]] & 1)
            if dst_up and not dst_rst:
                pending[k + "s1"], pending[k + "s2"], pending[k + "s3"] = val[k + "tog"], val[k + "s1"], val[k + "s2"]
        elif b["kind"] == "cdc_sync":
            if dst_up and not dst_rst:
                pending[k + "s1"] = val[p + b["src"]] & mask(self.width[k + "s1"])
                pending[k + "q"] = val[k + "s1"]
        else:
            a, depth = self._fifo_a(b), b["depth"]
            if src_up:
                push = val[p + b["src"]["valid"]] and val[p + b["src"]["ready"]]
                if push:   # memory writes are independent of reset (same as the cell RTL)
                    pending[f'{k}mem[{val[k + "wbin"] % depth}]'] = val[p + b["src"]["data"]]
                if not src_rst:
                    pending[k + "rq1"], pending[k + "rq2"] = val[k + "rgray"], val[k + "rq1"]
                    if push:
                        nxt = (val[k + "wbin"] + 1) & mask(a + 1)
                        pending[k + "wbin"], pending[k + "wgray"] = nxt, _bin2gray(nxt)
            if dst_up and not dst_rst:
                pending[k + "wq1"], pending[k + "wq2"] = val[k + "wgray"], val[k + "wq1"]
                if val[p + b["dst"]["valid"]] and val[p + b["dst"]["ready"]]:
                    nxt = (val[k + "rbin"] + 1) & mask(a + 1)
                    pending[k + "rbin"], pending[k + "rgray"] = nxt, _bin2gray(nxt)
        self._cell_sync_reset(sc, b, rising, pending)

    def _pad_comb(self, b: dict) -> None:
        """Pad value: block drive > outside drive > pull-up (1). Per bit."""
        val, pad = self.val, b["pad"]
        w = self.width[pad + "_pad_val"]
        oe = val[b["oe"]] if self.width.get(b["oe"], 1) == w and w > 1 else (mask(w) if val[b["oe"]] & 1 else 0)
        drive = val[b["o"]] if b["style"] == "push_pull" else 0
        ext = val[pad + "_pad_o"] if val[pad + "_pad_oe"] else mask(w)   # pull-up if the outside releases it
        v = (drive & oe) | (ext & ~oe & mask(w))
        val[pad + "_pad_val"] = val[b["i"]] = v

    # -- execution --
    def set(self, values: dict[str, int]) -> None:
        for k, v in values.items():
            self.val[k] = v & mask(self.width.get(k, 1))

    def settle(self) -> None:
        """Compute asynchronous reset and combinational logic until values stop changing."""
        for _ in range(self.max_comb_iter):
            before = dict(self.val)
            for key, (_, src) in self.rst_syncs.items():
                if self._asserted(src):
                    self.val[f"{key}.s1"] = self.val[f"{key}.out"] = 0
            for sc in self.scopes:
                sc.async_reset()
                for b in sc.cells:
                    self._cell_async(sc, b)
            self._reset_ports()
            for dst, src in self.links:
                self.val[dst] = self.val[src] & mask(self.width[dst])
            for b in self.pads.values():
                self._pad_comb(b)
            for sc in self.scopes:
                for b in sc.cells:
                    self._cell_comb(sc, b)
                sc.comb()
            if self.val == before:
                return
        raise SimError("combinational logic does not converge (combinational loop)")

    def step(self, rising: set[str] | None = None) -> None:
        """One rising edge. rising is the set of top domains with an edge at this time (all if None).
        Next state is computed from pre-edge values and updated all at once."""
        rising = set(self.top.domains) if rising is None else set(rising)
        self.settle()
        pending: dict[str, int] = {}
        for key, (dom, src) in self.rst_syncs.items():
            if dom in rising and not self._asserted(src):
                pending[f"{key}.s1"], pending[f"{key}.out"] = 1, self.val[f"{key}.s1"]
        for sc in self.scopes:
            sc.edge(pending, rising)
            for b in sc.cells:
                self._cell_edge(sc, b, rising, pending)
        self.val.update(pending)
        self.settle()

    def outputs(self) -> dict[str, int]:
        """Top output ports (for inout ports the pad value P_pad_val)."""
        out = {p.name: self.val[p.name] for p in self.top.ports if p.dir == "output"}
        return out | {f"{pad}_pad_val": self.val[f"{pad}_pad_val"] for pad in self.pads}

    def inputs(self) -> dict[str, int]:
        """Top input ports and widths (excluding clocks, including resets). For inout ports the outside device's P_pad_o, P_pad_oe."""
        clocks = {d["clock"] for d in self.top.domains.values()}
        out = {p.name: self.width[p.name] for p in self.top.ports if p.dir == "input" and p.name not in clocks}
        return out | {pad + sfx: self.width[pad + sfx] for pad in self.pads for sfx in PAD_SUFFIX[:2]}

    def input_domains(self) -> dict[str, str | None]:
        """Top input port → domain (None for asynchronous inputs). A reset port is the first domain using that reset."""
        out = {p.name: p.domain for p in self.top.ports if p.dir == "input" and not p.derived}
        out |= {pad + sfx: b["domain"] for pad, b in self.pads.items() for sfx in PAD_SUFFIX[:2]}
        for d in self.top.domains:
            for port in self.top.reset_ports(d):
                out.setdefault(port, d)
        return out


def supported(top: Module, library: dict[str, Module]) -> str | None:
    """The reason if it cannot be run, otherwise None."""
    try:
        PySim(top, library)
    except (SimError, FragError, KeyError) as e:
        return str(e)
    return None
