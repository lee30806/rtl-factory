"""cocotb test of the differential simulation between candidates. Apply the same random stimulus to each candidate and record output transactions.

The stimulus is fixed by the seed regardless of DUT response: input transaction order, per-cycle valid intent, output ready, reset, lone inputs (pause, etc.).
So two candidates that follow the SPEC get the same input order and produce the same output order even with different latency.

- steady: no reset after the initial one. The whole output transaction order is compared.
- reset: reset is applied midway, then after a pause following the last reset probe transactions are sent.
  If the `joint_reset` setting is true and there are two or more reset domains, all domains are reset over the same time span (4-8 cycles
  of the slowest clock). Then only outputs after the last reset release are compared (P11 R6: the SPEC does not fix reset propagation cycles between two clocks).
  Also, if the beginnings are equal and the side that received more inputs also produced more outputs, the difference in count at the end is not a difference (the SPEC does not fix ready latency either).
  For the same reason, items (no more than the input difference) that the side with more inputs produced consecutively in one place in the middle are skipped (the input order
  was cut at a different position in the quiet span before the probe). This end-count tolerance also applies to steady mode: the cycle where ready first becomes 1 after the initial reset also depends on the two clock phases
  (2026-10-23 P11 axis_async_fifo round 4: in steady, outputs 2088 vs 2089 with inputs 2088 vs 2089 judged as spec_gap).

Both modes compare the whole output transaction order, because the SPEC may also fix how data in flight at reset is handled.
Whether a difference came from behavior the SPEC does not fix is judged by the Verifier.

If the `cycle_trace` setting is true, the values of all output ports of each domain are recorded per cycle in `cycles` (P11 R4
cycle comparison of the original RTL and the emitted RTL. The stimulus does not depend on DUT response, so both get the same inputs even when run separately).
If `fixed` ({port: value}) is given, those lone inputs keep that value instead of random ones.

Settings come from the environment variable DIFF_CFG (JSON file) and results go to DIFF_OUT (JSON file). `compare` does the comparison.
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from pathlib import Path

try:
    import cocotb
    from cocotb.clock import Clock
    from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge
except ImportError:  # when only compare is used (without cocotb)
    cocotb = None


def _int(h):
    try:
        return int(h.value)
    except ValueError:
        return None


def _bursts(rng, n, values, weights, maxlen):
    out = []
    while len(out) < n:
        out += [rng.choices(values, weights)[0]] * rng.randint(1, maxlen)
    return out[:n]


def load_model(path: str | None, harness_dir: str | None = None):
    """Reference model of the Verifier test (to filter inputs outside the SPEC with legal)."""
    if not path:
        return None
    import importlib.util
    for d in (harness_dir, str(Path(path).parent)):
        if d and d not in sys.path:
            sys.path.insert(0, d)
    spec = importlib.util.spec_from_file_location("diff_model", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.Model()


def make_plan(cfg: dict) -> dict:
    """Stimulus plan. Per domain: per-cycle reset, output ready, lone inputs, input valid intent and input transaction order."""
    h, widths, mode, seed = cfg["harness"], cfg["widths"], cfg["mode"], cfg["seed"]
    cycles, drain = cfg["cycles"], cfg["drain"]
    model = load_model(cfg.get("model"), cfg.get("harness_dir"))
    ins = [b for b in h["bundles"] if not b["dut_drives"]]
    outs = [b for b in h["bundles"] if b["dut_drives"]]
    txn_rng = random.Random(seed * 7919 + 1)

    def next_txn(b):
        for _ in range(100):
            t = {d: txn_rng.getrandbits(widths.get(d, 8)) for d in b["data"]}
            if model is None or not hasattr(model, "legal") or model.legal(b["name"], dict(t)):
                return t
        return t

    probe_at = cycles - 400 if mode == "reset" else None   # everything comes out during the remaining 100 cycles and drain after 300 probe cycles
    plan = {"probe_at": probe_at, "total": cycles + drain, "drain": drain,
            "queues": {b["name"]: [next_txn(b) for _ in range(cycles)] for b in ins},   # input transaction order (same for all candidates)
            "probes": {b["name"]: [next_txn(b) for _ in range(400)] for b in ins},      # the probe span uses this order from the start
            "domains": {}}
    rdoms = [d for d in sorted(h["clocks"]) if d in h["resets"]]
    groups = _joint_resets(h, rdoms, seed, cycles) if mode == "reset" and cfg.get("joint_reset") and len(rdoms) > 1 \
        else None
    if groups is not None:
        plan["reset_groups"], plan["after_reset"] = groups, True
    if cfg.get("joint_reset") and len(rdoms) > 1:
        plan["tail_tolerant"] = True   # end-count tolerance (module description)
    for k, d in enumerate(sorted(h["clocks"])):
        rng = random.Random(seed * 1000 + k)
        reset = [1] * INIT_RESET + [0] * (cycles + drain - INIT_RESET)
        if groups is not None:
            for g in groups:
                for gd, c0, n in g:
                    if gd == d:
                        reset[c0:c0 + n] = [1] * n
        elif mode == "reset" and d in h["resets"]:
            c = INIT_RESET + 50
            while c < cycles - 300:
                if rng.random() < 1 / 250:
                    for j in range(rng.randint(1, 8)):
                        reset[c + j] = 1
                    c += 10
                c += 1
        dp = {"reset": reset,
              "ready": {b["name"]: _bursts(rng, cycles, [1, 0], [0.6, 0.4], 60) + [1] * drain for b in outs if b["domain"] == d},
              "single": {x: _bursts(rng, cycles, [0, 1], [0.75, 0.25], 200) + [0] * drain
                         for x in h["inputs"] if h["port_domains"].get(x) == d},
              "valid": {b["name"]: [int(rng.random() < 0.7) for _ in range(cycles)] + [0] * drain for b in ins if b["domain"] == d}}
        if probe_at is not None:   # probe span: no reset, ready=1, lone inputs 0, inputs only for 300 probe cycles
            for c in range(probe_at - 100, cycles):
                dp["reset"][c] = 0
                for o in dp["ready"].values():
                    o[c] = 1
                for x in dp["single"].values():
                    x[c] = 0
                for i in dp["valid"].values():
                    i[c] = int(probe_at <= c < probe_at + 300)
        plan["domains"][d] = dp
    return plan


INIT_RESET = 10


def _joint_resets(h: dict, rdoms: list[str], seed: int, cycles: int) -> list[list]:
    """Resets applied to all reset domains over the same time spans → [[[domain, start cycle, length], ...], ...].
    The input of cycle c changes at falling edge (c + 0.5) × period. A span is 4-8 cycles of the slowest clock and ends before the probe span."""
    per = {d: h["clocks"][d][1] for d in rdoms}
    slow = max(per.values())
    rng = random.Random(seed * 1000 + 999)
    t, t_end, groups = (INIT_RESET + 50) * slow, min((cycles - 500) * p for p in per.values()) - 20 * slow, []
    while t < t_end:
        if rng.random() < 1 / 250:
            t1 = t + rng.randint(4, 8) * slow
            parts = []
            for d, p in per.items():
                c0 = max(0, math.ceil(t / p - 0.5))
                c1 = math.floor(t1 / p - 0.5)
                parts.append([d, c0, c1 - c0 + 1])
            groups.append(parts)
            t = t1 + 10 * slow
        t += slow
    return groups
_NEUTRAL = {"reset": 0, "ready": 1, "single": 0}
_ACTIVE = {"reset": 1, "ready": 0, "single": 1}


def episodes(plan: dict) -> list[dict]:
    """Stimulus events that can be removed: reset pulses (except the initial one), output ready=0 spans, lone input=1 spans."""
    out = []
    groups = plan.get("reset_groups")
    for parts in groups or []:   # resets applied together are one event (removing only one would make a one-sided reset)
        d, c0, n = parts[0]
        if plan["domains"][d]["reset"][c0] == 1:
            out.append({"domain": d, "kind": "reset", "name": "reset", "start": c0, "len": n, "parts": parts})
    for d, dp in plan["domains"].items():
        series = ([] if groups is not None else [("reset", "reset", dp["reset"])]) + \
                 [("ready", n, v) for n, v in dp["ready"].items()] + \
                 [("single", n, v) for n, v in dp["single"].items()]
        for kind, name, vals in series:
            c = INIT_RESET if kind == "reset" else 0
            while c < len(vals):
                if vals[c] == _ACTIVE[kind]:
                    e = c
                    while e < len(vals) and vals[e] == _ACTIVE[kind]:
                        e += 1
                    out.append({"domain": d, "kind": kind, "name": name, "start": c, "len": e - c})
                    c = e
                else:
                    c += 1
    return out


def without(plan: dict, eps: list[dict]) -> dict:
    """Plan with the events removed (replaced with neutral values)."""
    p = json.loads(json.dumps(plan))
    for e in eps:
        for d, c0, n in e.get("parts") or [[e["domain"], e["start"], e["len"]]]:
            dp = p["domains"][d]
            vals = dp["reset"] if e["kind"] == "reset" else dp[e["kind"]][e["name"]]
            for c in range(c0, c0 + n):
                vals[c] = _NEUTRAL[e["kind"]]
    return p


def truncate(plan: dict, upto: int) -> dict:
    """Remove the stimulus after cycle upto (no reset, ready=1, lone inputs 0, no new inputs) and keep only the drain."""
    p = json.loads(json.dumps(plan))
    total = min(p["total"], upto + p["drain"])
    p["total"] = total
    if p["probe_at"] is not None and p["probe_at"] >= upto:
        p["probe_at"] = None
    for parts in p.get("reset_groups") or []:   # a joint reset crossing the cut point is removed entirely
        if any(c0 + n > upto for _, c0, n in parts):
            for d, c0, n in parts:
                vals = p["domains"][d]["reset"]
                vals[c0:c0 + n] = [0] * len(vals[c0:c0 + n])
    for dp in p["domains"].values():
        for kind in ("reset", "ready", "single", "valid"):
            seq = [dp["reset"]] if kind == "reset" else list(dp[kind].values())
            for vals in seq:
                for c in range(upto, len(vals)):
                    vals[c] = 0 if kind == "valid" else _NEUTRAL[kind]
                del vals[total:]
    return p


def describe(plan: dict, h: dict) -> list[str]:
    """Stimulus summary for people and the Verifier (events in time order)."""
    ready_port = {b["name"]: b["ready"] for b in h["bundles"]}
    lines = []
    for e in sorted(episodes(plan), key=lambda e: (e["start"], e["domain"])):
        if e["kind"] == "reset" and e.get("parts"):
            what = ", ".join(f"{h['resets'][d][0]}={h['resets'][d][1]} ({d} cycle {c0}~{c0 + n - 1})"
                             for d, c0, n in e["parts"]) + " (reset together)"
        elif e["kind"] == "reset":
            port, active = h["resets"][e["domain"]]
            what = f"{port}={active} (reset)"
        elif e["kind"] == "ready":
            what = f"{ready_port[e['name']]}=0 (output backpressure)"
        else:
            what = f"{e['name']}=1"
        lines.append(f"{e['domain']} domain cycle {e['start']}~{e['start'] + e['len'] - 1} ({e['len']} cycles): {what}")
    return lines


if cocotb is not None:
    @cocotb.test()
    async def diff_stimulus(dut):
        cfg = json.loads(Path(os.environ["DIFF_CFG"]).read_text())
        h = cfg["harness"]
        plan = cfg.get("plan") or make_plan(cfg)
        probe_at = plan["probe_at"]
        ins = [b for b in h["bundles"] if not b["dut_drives"]]
        outs = [b for b in h["bundles"] if b["dut_drives"]]
        doms = sorted(h["clocks"])
        rec = {"outputs": {b["name"]: [] for b in outs}, "inputs": {b["name"]: 0 for b in ins}, "events": [],
               "resets": {d: [] for d in doms}, "probe_at": probe_at, "tail_tolerant": bool(plan.get("tail_tolerant"))}
        fixed = cfg.get("fixed", {})
        trace_ports = {}
        if cfg.get("cycle_trace"):
            rec["cycles"] = {d: [] for d in doms}
            for d in doms:
                names = [o["name"] for o in h["outputs"] if o["domain"] == d]
                for b in h["bundles"]:
                    if b["domain"] == d:
                        names += [b["valid"], *b["data"]] if b["dut_drives"] else [b["ready"]]
                trace_ports[d] = names
        started = set()
        for d in doms:
            clk, period = h["clocks"][d]
            ps = max(2, round(period * 1000 / 2) * 2)   # even period in ps, as in the harness
            if clk not in started:   # domains sharing a clock port (same clock, e.g. a falling-edge domain)
                started.add(clk)
                cocotb.start_soon(Clock(getattr(dut, clk), ps, unit="ps").start())
        neg = set(h.get("neg_edge", ()))

        async def run(d):
            p, clk = plan["domains"][d], getattr(dut, h["clocks"][d][0])
            edge = RisingEdge if d in neg else FallingEdge   # edge on which inputs change (as in the harness)
            rport, ractive = h["resets"].get(d, (None, 1))
            dins = [b for b in ins if b["domain"] == d]
            douts = [b for b in outs if b["domain"] == d]
            idx = {b["name"]: 0 for b in dins}
            cur = {b["name"]: None for b in dins}
            q = {b["name"]: plan["queues"][b["name"]] for b in dins}
            prev = {}
            for c in range(plan["total"]):
                await edge(clk)
                drv = {}
                if rport:
                    drv[rport] = ractive if p["reset"][c] else 1 - ractive
                for x, vals in p["single"].items():
                    drv[x] = fixed.get(x, vals[c])
                for b in douts:
                    drv[b["ready"]] = p["ready"][b["name"]][c]
                for b in dins:
                    n = b["name"]
                    if probe_at is not None and c == probe_at:
                        # a transaction being offered is held until accepted and the probe order follows (valid is not dropped before acceptance).
                        # 2026-10-23 P11 axis_async_fifo: only the candidate whose acceptance latency differed within the SPEC lost this item, which looked like a data difference
                        q[n], idx[n] = plan["probes"][n], 0
                    if p["reset"][c] and not (plan.get("valid_in_reset") and c >= INIT_RESET):
                        cur[n] = None   # refsim repeats the test, so recorded valid is driven also in reset cycles after the initial reset
                        if plan.get("after_reset"):   # joint reset: after reset the input order is the same even if counts accepted before differ
                            idx[n] = 0
                    elif cur[n] is None and p["valid"][n][c] and idx[n] < len(q[n]):
                        cur[n] = q[n][idx[n]]
                        idx[n] += 1
                    drv[b["valid"]] = 1 if cur[n] is not None else 0
                    for k2, v in (cur[n] or {}).items():
                        drv[k2] = v
                for k2, v in drv.items():
                    getattr(dut, k2).value = v
                    if prev.get(k2) != v and k2 in (rport, *p["single"], *[b["ready"] for b in douts]):
                        rec["events"].append([d, c, k2, v])
                    prev[k2] = v
                if p["reset"][c] and (c == 0 or not p["reset"][c - 1]):
                    rec["resets"][d].append(c)
                await ReadOnly()
                for b in dins:
                    if cur[b["name"]] is not None and _int(getattr(dut, b["valid"])) == 1 and _int(getattr(dut, b["ready"])) == 1:
                        rec["inputs"][b["name"]] += 1
                        cur[b["name"]] = None
                for b in douts:
                    # outputs in the initial reset span are not recorded: before the first reset edge registers hold (random) initial values the SPEC does not fix
                    # (2026-10-22 P11 deletion test: valid=1 at cycle 0 of a regeneration was misjudged as regen_defect twice)
                    if c >= INIT_RESET and _int(getattr(dut, b["valid"])) == 1 and _int(getattr(dut, b["ready"])) == 1:
                        rec["outputs"][b["name"]].append([d, c, {n: _int(getattr(dut, n)) for n in b["data"]}])
                if d in trace_ports:
                    rec["cycles"][d].append({n: _int(getattr(dut, n)) for n in trace_ports[d]})

        tasks = [cocotb.start_soon(run(d)) for d in doms]
        for t in tasks:
            await t
        if plan.get("after_reset"):   # compare looks only at outputs after the last reset
            rec["reset_end"] = {d: max([c for c, v in enumerate(plan["domains"][d]["reset"]) if v], default=-1)
                                for d in doms}
        Path(os.environ["DIFF_OUT"]).write_text(json.dumps(rec))


def _skip_extra(xl: list, xs: list, i: int, k: int) -> int | None:
    """Smallest j such that skipping j items (1..k) from xl[i:] makes the rest equal to xs[i:] over the shorter length. None if there is none."""
    for j in range(1, k + 1):
        rest_l, rest_s = xl[i + j:], xs[i:]
        n = min(len(rest_l), len(rest_s))
        if n and all(x[2] == y[2] for x, y in zip(rest_l[:n], rest_s[:n])):
            return j
    return None


def compare(a: dict, b: dict) -> dict | None:
    """Compare the records of two candidates and return the first difference. None if equal. If a record has `reset_end` (joint reset), only outputs after the last reset."""
    def after(rec, xs):
        end = rec.get("reset_end")
        return xs if end is None else [t for t in xs if t[1] > end.get(t[0], -1)]
    loose = "reset_end" in a or a.get("tail_tolerant")
    extra = sum(a.get("inputs", {}).values()) - sum(b.get("inputs", {}).values()) if loose else 0   # >0: a received more
    for stream in a["outputs"]:
        xa, xb = after(a, a["outputs"][stream]), after(b, b["outputs"][stream])
        i = 0
        while i < min(len(xa), len(xb)):
            if xa[i][2] != xb[i][2]:
                # multiple reset domains: skip up to k items produced consecutively in one place by the side that received k more inputs (input order
                # cut before the probe; same cause as the end count difference). After skipping they must be equal
                skip = _skip_extra(xa, xb, i, extra) if extra > 0 else None
                if skip is None and extra < 0:
                    skip = _skip_extra(xb, xa, i, -extra)
                    if skip is not None:
                        xb, extra = xb[:i] + xb[i + skip:], extra + skip
                        continue
                elif skip is not None:
                    xa, extra = xa[:i] + xa[i + skip:], extra - skip
                    continue
                ta, tb = xa[i], xb[i]
                return {"stream": stream, "kind": "data", "index": i, "a": ta, "b": tb, "a_prev": xa[max(0, i - 3):i],
                        "b_prev": xb[max(0, i - 3):i]}
            i += 1
        if len(xa) != len(xb) and loose and \
                (len(xb) - len(xa)) * (sum(b["inputs"].values()) - sum(a["inputs"].values())) > 0:
            continue   # multiple reset domains: if beginnings are equal and the side that received more produced more, the end count difference is a ready latency difference
        if len(xa) != len(xb):
            n = min(len(xa), len(xb))
            return {"stream": stream, "kind": "count", "index": n, "a_count": len(xa), "b_count": len(xb),
                    "a": xa[n] if len(xa) > n else None, "b": xb[n] if len(xb) > n else None,
                    "a_prev": xa[max(0, n - 3):n], "b_prev": xb[max(0, n - 3):n]}
    return None
