"""Read IR modules and resolve names.

One IR file is one module. Structure (L0~L2) is JSON and behavior (L3) is fragments inside slots.
The fragment language is chosen by the module's `lang`: `sv` (default, SystemVerilog) or `py` (Python, `pyfrag`).
`py` modules are lowered to SV fragments when read. Checks, emission and harness see the lowered IR (`raw`), and the source remains in `source_raw`.
This module handles only the name resolution shared by checking and emission.
- Bundle ports are expanded into individual ports.
- Clock and reset ports (main reset, extra synchronous resets) are derived from `domains`. They are not listed in the IR `ports`.
  A domain without `reset` is a domain without reset (`reset_of` is None).
- Reset ports can be read only in `comb` fragments (e.g. ready to 0 during reset). Clock ports are not read.
- Clock group: a base domain and its divided domains (`sync_to`) are synchronous clocks of one source, so within a group they are read and connected without synchronizer cells.
- An `fsm` block exposes the register `<state_name>_q`.
- A `memory` block exposes the array `name`. seq blocks of the write port domain write it and blocks of the read port domain read it.
- inout ports (top and block_top only) are driven and read only by `tristate` blocks. Fragments cannot read or write them.
- `functions` (function, task) are names called from fragments. They are not signals and are not listed in reads. A signal passed as a task output argument is a write.
- `assertions` (SVA) only read signals. They do not affect driving or behavior.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Port:
    name: str
    dir: str                 # input | output | inout
    type: str
    domain: str | None       # None means asynchronous input
    kind: str | None = None  # outputs only: reg | wire
    reset: str | None = None
    bundle: str | None = None
    derived: bool = False    # clock/reset port derived from domains
    forward: str | None = None  # outputs only: clock or reset port passed on unchanged


@dataclass(frozen=True)
class Signal:
    name: str
    kind: str                # reg | wire
    type: str
    domain: str | None = None
    reset: str | None = None
    origin: str = "signal"   # signal | port | fsm | memory
    array: str | int | None = None   # unpacked size

    @property
    def dims(self) -> str:
        return f" [{self.array}]" if self.array else ""


class Module:
    def __init__(self, raw: dict, path: Path | None = None):
        self.source_raw, self.path = raw, path
        self.lang: str = raw.get("lang", "sv") if isinstance(raw, dict) else "sv"
        self.lower_errors: list[tuple[str, str]] = []           # (node, error): the Validator reports as V4
        self.py_lines: dict[str, list[tuple[int, int, int]]] = {}  # fragment node → (SV start, end, Python line), line numbers within the fragment
        if self.lang == "py":
            from pipeline.ir.pyfrag import lower_module
            raw, self.lower_errors, self.py_lines = lower_module(raw)
        self.raw = raw
        # leave unresolved parts empty so that V1 can report even a malformed IR.
        self.name: str = raw.get("module", "") if isinstance(raw, dict) else ""
        self.role: str = raw.get("role", "") if isinstance(raw, dict) else ""
        try:
            self._init(raw)
        except (KeyError, TypeError, AttributeError):
            self.params, self.domains, self.types, self.blocks = [], {}, [], []
            self.functions, self.assertions = [], []
            self.instances, self.connections, self.bundles, self.ports, self.signals = [], [], {}, [], []

    def _init(self, raw: dict) -> None:
        self.params: list[dict] = raw.get("params", [])
        self.domains: dict[str, dict] = {d["name"]: d for d in raw.get("domains", [])}
        self.types: list[dict] = raw.get("types", [])
        self.blocks: list[dict] = raw.get("blocks", [])
        self.functions: list[dict] = raw.get("functions", [])
        self.assertions: list[dict] = raw.get("assertions", [])
        self.instances: list[dict] = raw.get("instances", [])
        self.connections: list[dict] = raw.get("connections", [])
        self.bundles: dict[str, dict] = {}
        self.ports: list[Port] = self._ports()
        self.signals: list[Signal] = [Signal(s["name"], s["kind"], s["type"], s.get("domain"), s.get("reset"), array=s.get("array"))
                                      for s in raw.get("signals", [])]

    # -- ports --
    def _ports(self) -> list[Port]:
        out: list[Port] = []
        seen: set[str] = set()
        for d in self.raw.get("domains", []):
            r = d.get("reset") or {}
            for name in (d["clock"], *([r["port"]] if r else []), *(x["port"] for x in r.get("extra", []))):
                if name not in seen:
                    out.append(Port(name, "input", "logic", d["name"], derived=True))
                    seen.add(name)
        for p in self.raw.get("ports", []):
            if "bundle" in p:
                self.bundles[p["bundle"]] = p
                for s in p["signals"]:
                    out.append(Port(s["name"], s["dir"], s["type"], p["domain"], s.get("kind"), s.get("reset"), p["bundle"],
                                    forward=s.get("forward")))
            else:
                out.append(Port(p["name"], p["dir"], p["type"], p.get("domain"), p.get("kind"), p.get("reset"),
                                forward=p.get("forward")))
        return out

    def port(self, name: str) -> Port | None:
        return next((p for p in self.ports if p.name == name), None)

    # -- clock groups and resets --
    def clock_root(self, dom: str) -> tuple[str, int]:
        """(base domain, division ratio). A base domain is (itself, 1). Chains (division of a division) are blocked by V2, so follow only once."""
        s = self.domains[dom].get("sync_to")
        return (s["domain"], s["div"]) if s and s["domain"] in self.domains else (dom, 1)

    def same_clock(self, a: str | None, b: str | None) -> bool:
        """Whether in the same clock group (including the same domain)."""
        if a == b:
            return True
        if a not in self.domains or b not in self.domains:
            return False
        return self.clock_root(a)[0] == self.clock_root(b)[0]

    def reset_ports(self, dom: str) -> list[str]:
        """Reset ports of a domain: main reset, then extra synchronous resets."""
        r = self.domains[dom].get("reset")
        return [r["port"], *(x["port"] for x in r.get("extra", []))] if r else []

    def reset_of(self, dom: str) -> dict | None:
        """Reset settings of a domain. None for a domain without reset."""
        return self.domains[dom].get("reset")

    def all_reset_ports(self) -> set[str]:
        return {p for d in self.domains for p in self.reset_ports(d)}

    def reset_async(self) -> bool | None:
        """Reset style of the module: True if asynchronous, False if synchronous, None if no domain has reset.
        All resets of one design are one style (V2). If mixed, the style of the first domain."""
        styles = [d["reset"]["async"] for d in self.domains.values() if d.get("reset")]
        return styles[0] if styles else None

    @staticmethod
    def synced_reset(dom: str) -> str:
        """Name of the synchronized (active-low) reset net the rst_sync cell produces in a `reset.synchronize` domain."""
        return f"{dom}_rst_sync_n"

    # -- namespace --
    def state_regs(self) -> list[Signal]:
        return [Signal(f'{b["state_name"]}_q', "reg", b["state_type"], b["domain"], b["reset_state"], origin="fsm")
                for b in self.blocks if b["kind"] == "fsm"]

    def memories(self) -> dict[str, dict]:
        """Array name → memory block."""
        return {b["name"]: b for b in self.blocks if b["kind"] == "memory"}

    def tristates(self) -> dict[str, dict]:
        """inout port name → tristate block."""
        return {b["pad"]: b for b in self.blocks if b["kind"] == "tristate"}

    def memory_domains(self, name: str, kind: str) -> set[str]:
        """Domains of ports that can do kind (read|write) among memory ports."""
        b = self.memories()[name]
        return {p["domain"] for p in b["ports"] if p["kind"] in (kind, "rw")}

    def storage(self) -> dict[str, Signal]:
        """All writable names: output ports, internal signals, FSM state registers, memory arrays."""
        out = {p.name: Signal(p.name, p.kind or "wire", p.type, p.domain, p.reset, origin="port")
               for p in self.ports if p.dir == "output"}
        out.update({s.name: s for s in self.signals})
        out.update({s.name: s for s in self.state_regs()})
        out.update({n: Signal(n, "mem", b["word_type"], None, None, origin="memory") for n, b in self.memories().items()})
        return out

    def readable(self) -> set[str]:
        """Signal names readable in fragments (excluding constants). Only comb reads reset ports (V8)."""
        return {p.name for p in self.ports if not p.derived and p.dir != "inout"} | set(self.storage()) | self.all_reset_ports() | self.stated_clock_reads()

    def stated_clock_reads(self) -> set[str]:
        """Clock ports that a comb block reads as data because the specification says so (crossing mark `stated`)."""
        clocks = {d["clock"] for d in self.domains.values()}
        return {c.get("signal") for b in self.blocks if b["kind"] == "comb" for c in b.get("crossing", [])
                if c.get("method") == "stated" and c.get("signal") in clocks}

    def constants(self) -> set[str]:
        """Parameters and enum members. Fragments need not list them in reads."""
        out = {p["name"] for p in self.params}
        for t in self.types:
            if t["kind"] == "enum":
                out |= set(t["members"])
        return out

    def type_names(self) -> set[str]:
        return {t["name"] for t in self.types}

    def tasks(self) -> dict[str, list[str]]:
        """task name → argument direction list (input | output). A signal passed as an output argument is a write of that fragment."""
        return {f["name"]: [a["dir"] for a in f["args"]] for f in self.functions if f["kind"] == "task"}


IMPL_PORT_FIELDS = ("kind", "reset", "forward")


def frozen_l1(raw: dict) -> dict:
    """L1 of the freeze scope. kind (reg/wire) and reset value of output ports and local parameters are decided by the implementation, so they are excluded.

    The SPEC tables do not have these values and the Author sets them with L2 (decision of 2026-10-11).
    """
    def port(p: dict) -> dict:
        if "signals" in p:
            return {**p, "signals": [{k: v for k, v in s.items() if k not in IMPL_PORT_FIELDS} for s in p["signals"]]}
        return {k: v for k, v in p.items() if k not in IMPL_PORT_FIELDS}

    out = {k: raw[k] for k in ("module", "role", "domains", "power_domains") if k in raw}  # absent keys are not added
    out["params"] = [p for p in raw.get("params", []) if not p.get("local")]
    out["ports"] = [port(p) for p in raw.get("ports", [])] if isinstance(raw.get("ports"), list) else raw.get("ports")
    return out


def load(path: str | Path) -> Module:
    path = Path(path)
    return Module(json.loads(path.read_text(encoding="utf-8")), path)


def load_library(paths) -> dict[str, Module]:
    mods = [load(p) for p in paths]
    return {m.name: m for m in mods}
