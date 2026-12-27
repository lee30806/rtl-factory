"""SDC skeleton of Block Top and Top. Only constraints derivable from L1 are emitted.

| Emitted item      | Source                                              |
| clock definitions | clock ports and `freq_mhz` of `domains`, division (`sync_to`) |
| asynchronous clock groups | `async_to` of `domains` (SPEC section 2)     |
| CDC path constraints | `cdc_sync` and `cdc_fifo` nodes of the whole hierarchy |
| reset synchronization | `rst_sync` cell of `reset.synchronize` domains  |

A divided domain gets `create_clock` with base period × division ratio. It is the same source, so not put in an asynchronous group (default synchronous analysis).
Domains with the same clock port (same clock differing only in reset) define the clock once and share its name.
Asynchronous groups are formed per clock group (base domain and its divided domains).

I/O delays and exception paths are not emitted. They are checked against hand-written constraints and SDC lint.
CDC paths (synchronizer flip-flop pins of the cells. Names of the temporary standard cells, to be changed when in-house cells arrive):
- if the source and destination domains are in asynchronous groups via `async_to`, the clock group already covers the path, so only a comment is left
  (clock groups take precedence over set_max_delay).
- otherwise put `set_max_delay` of one destination clock period up to the synchronizer cell data pin.
- paths from asynchronous input ports are false paths. A port of a child module cannot be a start point, so `-through` is used.
"""
from __future__ import annotations

from pipeline.emitter.sv import SYNC_CELL, EmitError
from pipeline.ir.model import Module

# cell → (direction, pin of the first synchronizer stage). Direction "fwd" is src → dst, "back" is dst → src
SYNC_PINS = {"2ff": [("fwd", SYNC_CELL["d"])], "gray": [("fwd", SYNC_CELL["d"])], "pulse": [("fwd", "s1/D")],
             "cdc_fifo": [("fwd", "wq1/D"), ("back", "rq1/D")]}


def _period(dom: dict, m: Module | None = None) -> float | None:
    """Clock period (ns). For a divided domain, base period × division ratio (own freq_mhz if the base has none)."""
    if m is not None and dom.get("sync_to") and dom["sync_to"]["domain"] in m.domains:
        root = m.domains[dom["sync_to"]["domain"]]
        if root.get("freq_mhz"):
            return round(1000.0 / root["freq_mhz"] * dom["sync_to"]["div"], 3)
    f = dom.get("freq_mhz")
    return round(1000.0 / f, 3) if f else None


def clock_names(m: Module) -> dict[str, str]:
    """Domain → SDC clock name. Domains with the same clock port share the clock of the first one."""
    first: dict[str, str] = {}
    return {d["name"]: first.setdefault(d["clock"], d["name"]) for d in m.domains.values()}


def _walk(m: Module, library: dict[str, Module], path: str, dmap: dict[str, str]):
    """Yield (instance path, module, this module's domain → top domain) depth first."""
    yield path, m, dmap
    for inst in m.instances:
        child = library.get(inst["module"])
        if child is None:
            raise EmitError(f'instances/{inst["name"]}: module not in the library {inst["module"]}')
        cmap = {cd: dmap[pd] for cd, pd in inst.get("domain_map", {}).items() if pd in dmap}
        yield from _walk(child, library, f'{path}{inst["name"]}/', cmap)


def emit_sdc(m: Module, library: dict[str, Module] | None = None) -> str:
    if m.role not in ("top", "block_top"):
        raise EmitError(f"the SDC skeleton is emitted only for top and block_top ({m.name} is {m.role})")
    library = {**(library or {}), m.name: m}
    out = [f"# SDC skeleton for '{m.name}', generated from IR L1. Do not edit; IO delays and exceptions go in the",
           "# hand-written constraints.", ""]

    out.append("# @ir domains")
    cname = clock_names(m)
    for d in m.domains.values():
        if cname[d["name"]] != d["name"]:
            out.append(f'# domains/{d["name"]}: shares clock port {d["clock"]} with {cname[d["name"]]} (same clock)')
            continue
        per = _period(d, m)
        if per is None:
            out.append(f'# domains/{d["name"]}: no freq_mhz. The clock definition is not emitted')
            continue
        if d.get("sync_to"):
            out.append(f'# domains/{d["name"]}: divided by {d["sync_to"]["div"]} from {d["sync_to"]["domain"]} (same source, rising edge aligned)')
        out.append(f'create_clock -name {d["name"]} -period {per} [get_ports {d["clock"]}]')

    def group(dom: str) -> str:
        """Clock names of a clock group (base domain and its divided domains)."""
        names = sorted({cname[x] for x in m.domains if m.same_clock(x, dom)})
        return " ".join(names)

    pairs = sorted({tuple(sorted((group(d["name"]), group(o)))) for d in m.domains.values() for o in d.get("async_to", [])
                    if o in m.domains})
    async_pairs = {tuple(sorted((a, b))) for a in m.domains for b in m.domains
                   if tuple(sorted((group(a), group(b)))) in pairs}
    if pairs:
        out += ["", "# @ir domains/async_to"]
        for a, b in pairs:
            out.append(f"set_clock_groups -asynchronous -group [get_clocks {{{a}}}] -group [get_clocks {{{b}}}]"
                       if " " in a + b else f"set_clock_groups -asynchronous -group [get_clocks {a}] -group [get_clocks {b}]")

    cdc, rsts = [], []
    for path, mod, dmap in _walk(m, library, "", {d: d for d in m.domains}):
        for b in mod.blocks:
            if b["kind"] in ("cdc_sync", "cdc_fifo"):
                cdc.append((path, mod, dmap, b))
        rsts += [(path, d) for d in mod.domains.values() if (d.get("reset") or {}).get("synchronize")]
    if cdc:
        out += ["", "# CDC paths into standard sync cells"]
    for path, mod, dmap, b in cdc:
        out.append(f'# @ir {mod.name}/blocks/{b["id"]}')
        for way, p in SYNC_PINS[b.get("style", b["kind"])]:
            pin = f'{path}u_{b["id"]}/{p}'
            if b["src_domain"] is None:
                if not path:
                    out.append(f"set_false_path -from [get_ports {b['src']}] -to [get_pins {pin}]")
                else:
                    out.append(f"set_false_path -through [get_pins {path}{b['src']}] -to [get_pins {pin}]")
                continue
            src, dst = dmap.get(b["src_domain"], b["src_domain"]), dmap.get(b["dst_domain"])
            if way == "back":
                src, dst = dst, src
            if tuple(sorted((src, dst))) in async_pairs:
                out.append(f"# {src} -> {dst}: covered by the asynchronous clock group ({pin})")
                continue
            per = _period(m.domains[dst], m) if dst in m.domains else None
            if per is None:
                out.append(f"# the period of the destination domain is unknown: {pin}")
                continue
            out.append(f"set_max_delay {per} -from [get_clocks {cname.get(src, src)}] -to [get_pins {pin}]")
    if rsts:
        out += ["", "# Reset synchronizers: asynchronous assertion into standard rst_sync cells"]
    for path, d in rsts:
        pin = f'{path}u_rst_sync_{d["name"]}/rst_n'
        out.append(f'# @ir domains/{d["name"]}/reset')
        src = f'[get_ports {d["reset"]["port"]}]' if not path else f'[get_pins {path}{d["reset"]["port"]}]'
        out.append(f"set_false_path {'-from' if not path else '-through'} {src} -through [get_pins {pin}]")
    return "\n".join(out) + "\n"
