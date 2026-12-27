"""cocotb test for the translator check (the part a person verifies). Called by `pyequiv.check`.

Feed the same random input (with occasional reset) to the RTL and the design model executor (`pysim`) and compare all outputs at every event.
This test drives the clocks itself to align the edge times of RTL and executor (at a rising edge the executor advances those domains too).

Per clock group (base domain and its divided domains) the base clock half period is 2h ns (h odd, a value of `phases`). All edges are at
even ns from the start time (even ns), and inputs change h ns (odd) after the falling edge of the group base clock, so they coincide with
no rising or falling edge of any clock (coinciding would race in RTL and could not be compared. Falling-edge domains exist, so falling edges are avoided too).
Divided domains first rise at the same time as the base, with half period base × division ratio. At rising edges the executor advances rising-edge domains, at falling edges
falling-edge domains (`edge: neg`).
`phases` (group base domain → h) is switched in turn to change the phase between domains, and executor and RTL run on continuously.
A top with inout ports is compared through the same pad model ports (P_pad_o, P_pad_oe, P_pad_val) as the harness (the pad wrapper on the RTL side).
A combinational top without domains runs with the same virtual clock view (`comb_view`) as the harness (a wrapper taking the virtual clock port on the RTL side).
The first mismatch is written to the result file and it fails.
"""
import json
import os
import random
from pathlib import Path

import cocotb
from cocotb.triggers import ReadOnly, Timer

from pipeline.ir.model import Module
from pipeline.ir.pysim import PySim
from pipeline.tb.gen import comb_view


def _groups(top: Module) -> dict[str, list[str]]:
    """Clock group base domain → domains of the group."""
    out: dict[str, list[str]] = {}
    for d in top.domains:
        out.setdefault(top.clock_root(d)[0], []).append(d)
    return out


@cocotb.test()
async def pyequiv(dut):
    cfg = json.loads(Path(os.environ["PYEQUIV_CFG"]).read_text(encoding="utf-8"))
    lib = {n: Module(r) for n, r in cfg["library"].items()}
    lib[cfg["top"]] = Module(comb_view(cfg["library"][cfg["top"]]))   # combinational top: one virtual clock (pad_top wrapper on the RTL side)
    top = lib[cfg["top"]]
    sim = PySim(top, lib)
    rng = random.Random(cfg["seed"])
    groups = _groups(top)
    ins, in_dom = sim.inputs(), sim.input_domains()
    first_root = next(iter(groups))
    in_root = {n: (top.clock_root(d)[0] if d else first_root) for n, d in in_dom.items()}   # asynchronous inputs change with the first group
    resets = {}   # reset port → (active value, whether main reset)
    for d, dd in top.domains.items():
        r = dd.get("reset")
        if r is None:
            continue
        resets.setdefault(r["port"], (0 if r["active"] == "low" else 1, True))
        for x in r.get("extra", []):
            resets.setdefault(x["port"], (0 if x["active"] == "low" else 1, False))
    outs = list(sim.outputs())
    ports = {}   # clock port → (group base domain, division ratio, rising-edge domains of the clock, falling-edge domains)
    for d, dd in top.domains.items():
        root, div = top.clock_root(d)
        ports.setdefault(dd["clock"], (root, div, [], []))[3 if dd["edge"] == "neg" else 2].append(d)

    # reset starts inactive. In 2-state RTL, a value active from the start has no edge, so an asynchronous reset does not act
    # (RTLLM traffic_light: a register with reset value 10 was 0 until the first clock and reported as differing from the design model)
    for n, (act, _) in resets.items():
        getattr(dut, n).value = 1 - act
    mismatch = None
    t0, now, cyc = 0, 0, {r: 0 for r in groups}
    # in 2-state RTL an asynchronous reset asserted from the start has no edge, so registers hold the initial value (0) until the first clock. The design model has the reset value
    # immediately, so compare only after every clock port has passed its first rising edge (RTLLM asyn_fifo rempty reset value 1)
    seen_up: set[str] = set()
    for phase in cfg["phases"]:
        half = {p: 2 * phase[root] * div for p, (root, div, _, _) in ports.items()}   # ns
        fast = min(phase[r] for r in groups)
        end = t0 + 4 * fast * cfg["cycles"]
        events: dict[int, tuple[set, set, set]] = {}   # time → (rising ports, falling ports, groups changing inputs)
        for p, (root, div, _, _) in ports.items():
            h0 = 2 * phase[root]
            t = t0 + h0                 # first rise: same time as the base
            while t <= end:
                events.setdefault(t, (set(), set(), set()))[0].add(p)
                if t + half[p] <= end:
                    events.setdefault(t + half[p], (set(), set(), set()))[1].add(p)
                t += 2 * half[p]
        for r in groups:   # h ns after the falling edge (even ns) of the base clock (odd ns)
            for t in range(t0 + phase[r], end + 1, 4 * phase[r]):
                events.setdefault(t, (set(), set(), set()))[2].add(r)
        for p in ports:
            getattr(dut, p).value = 0
        for t in sorted(events):
            up, down, drive = events[t]
            if t > now:
                await Timer(t - now, unit="ns")
                now = t
            for p in down:
                getattr(dut, p).value = 0
            for p in up:
                getattr(dut, p).value = 1
            seen_up |= up
            if drive:
                vals = {}
                for n, w in ins.items():
                    if in_root[n] not in drive:
                        continue
                    if n in resets:
                        act, main = resets[n]
                        hit = (main and cyc[in_root[n]] < cfg["reset_cycles"]) or rng.random() < cfg["reset_prob"]
                        vals[n] = act if hit else 1 - act
                    else:
                        vals[n] = rng.getrandbits(w)
                for r in drive:
                    cyc[r] += 1
                for n, v in vals.items():
                    getattr(dut, n).value = v
                sim.set(vals)
                sim.settle()
            active = {d for p in up for d in ports[p][2]} | {d for p in down for d in ports[p][3]}
            if active:
                sim.step(active)
            await ReadOnly()
            for o in outs if seen_up >= set(ports) else []:
                got = int(getattr(dut, o).value)
                if got != sim.val[o]:
                    mismatch = {"time_ns": t, "phase": phase, "output": o, "rtl": got, "py": sim.val[o],
                                "rising": sorted(active),
                                "inputs": {n: sim.val[n] for n in ins}}
                    break
            if mismatch:
                break
        if mismatch:
            break
        await Timer(1, unit="ns")   # the next phase starts at an even ns (the non-overlap condition above)
        now += 1
        t0 = now + (now % 2)
        for r in groups:
            cyc[r] = 0
    Path(cfg["out"]).write_text(json.dumps({"ok": mismatch is None, "cycles": cfg["cycles"], "phases": cfg["phases"],
                                            "mismatch": mismatch}, ensure_ascii=False, indent=1), encoding="utf-8")
    assert mismatch is None, f"RTL and design model differ: {mismatch}"
