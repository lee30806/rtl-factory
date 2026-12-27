"""Cycle-level mismatch summary of external grading failures: first mismatch cycle per signal and inputs, expected and actual values around it.

Repair and external correction (SpecWriter) cannot narrow the cause from "N wrong, first at time 245" alone (RealBench sd_fifo_tx_filler:
the ackd update timing was guessed wrong from the mismatch count alone). The reference RTL is not given; only the expected values of the outputs the testbench compares are shown.

A row is a sample at one rising clock edge: {"cyc": number, "time": time string | None, "ins": {input: value}, "exp": {output: value}, "act": {output: value}}.
Values are binary strings (0/1/x/z). x/z bits of expected values are not compared.
"""
from __future__ import annotations

WINDOW_BEFORE = 6
WINDOW_AFTER = 1
MAX_INPUTS = 32
MAX_OUTPUTS = 12
MAX_CHARS = 6000


def differs(exp: str, act: str) -> bool:
    """True if some bit with a defined (0/1) expected value differs from the actual value. Different widths are aligned from the low bit."""
    exp, act = exp.lower(), act.lower()
    n = max(len(exp), len(act))
    exp, act = exp.rjust(n, "0"), act.rjust(n, "0")
    return any(e in "01" and e != a for e, a in zip(exp, act))


def show(v: str) -> str:
    """Hexadecimal if only 0/1, binary as is if there is x/z."""
    v = v.lower()
    if len(set(v)) == 1 and v[0] in "xz":
        return v[0]
    if v and set(v) <= {"0", "1"}:
        return "1" if v == "1" else ("0" if v == "0" else f"{int(v, 2):x}")
    return v


def summarize(rows: list[dict], clock: str = "clk", source: str = "") -> str:
    """First mismatch per signal and a window around the earliest mismatch. Empty string if there is no mismatch."""
    if not rows:
        return ""
    outs = list(rows[0]["exp"])
    first: dict[str, int] = {}
    count: dict[str, int] = {}
    for i, r in enumerate(rows):
        for o in outs:
            if differs(r["exp"].get(o, ""), r["act"].get(o, "")):
                first.setdefault(o, i)
                count[o] = count.get(o, 0) + 1
    if not first:
        return ""
    bad = sorted(first, key=lambda o: first[o])[:MAX_OUTPUTS]
    lines = [f"first mismatch per signal ({source + ', ' if source else ''}cycles are sample numbers of the {clock} rising edge):"]
    for o in bad:
        r = rows[first[o]]
        at = f" (time {r['time']})" if r.get("time") else ""
        lines.append(f"- {o}: cycle {r['cyc']}{at}, expected {show(r['exp'][o])} actual {show(r['act'][o])}, {count[o]} mismatching sample(s)")
    i0 = first[bad[0]]
    lo, hi = max(0, i0 - WINDOW_BEFORE), min(len(rows), i0 + WINDOW_AFTER + 1)
    ins = list(rows[0]["ins"])
    changing = [n for n in ins if len({rows[j]["ins"].get(n) for j in range(lo, hi)}) > 1]
    ins = (changing + [n for n in ins if n not in changing])[:MAX_INPUTS]
    lines.append(f"around the earliest mismatch (cycles {rows[lo]['cyc']}~{rows[hi - 1]['cyc']}). input | output expected/actual (* = mismatch):")
    lines.append("cyc | " + " ".join(ins) + " | " + " ".join(bad))
    for j in range(lo, hi):
        r = rows[j]
        o_txt = " ".join(f"{show(r['exp'][o])}/{show(r['act'][o])}{'*' if differs(r['exp'][o], r['act'][o]) else ''}" for o in bad)
        lines.append(f"{r['cyc']} | " + " ".join(show(r["ins"].get(n, "?")) for n in ins) + " | " + o_txt)
    text = "\n".join(lines)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + "\n..."
