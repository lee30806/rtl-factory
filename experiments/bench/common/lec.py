"""Yosys formal equivalence grading (BENCHMARK_PLAN B5).

1. `equiv_make` + `equiv_simple` + `equiv_induct`: prove by induction the parts whose state names match. If all are proven, equivalence at unbounded depth.
2. Otherwise build a miter and search for a counterexample with `sat`. Without flops a one-cycle proof is a complete proof;
   with flops it is bounded BMC up to `depth` cycles after reset in the first cycle (`bounded`). X of originals without reset is not compared.
   The depth grows 2 (reset cycle then one cycle), 5, 10, 20, `depth`; if one step does not finish within `timeout` the result stays undecidable (`inconclusive`).

Unlike commercial SEC (JasperGold) it cannot find state correspondence to prove unbounded depth, so passing BMC means no counterexample within the depth.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

FF_RE = re.compile(r"\$_?(a?dff|sdff|dffe|adffe|sdffe|sdffce|aldff|aldffe|dffsr|dffsre|dlatch|ff)\w*")


def _load(files: list[Path], top: str, name: str) -> str:
    srcs = " ".join(str(Path(p).resolve()) for p in files)
    return (f"read_verilog -sv {srcs}; prep -flatten -top {top}; memory_map; opt_clean; rename {top} {name}; "
            f"design -stash {name}; ")


def _both(gold: list[Path], gate: list[Path], top: str) -> str:
    return (_load(gold, top, "gold") + _load(gate, top, "gate")
            + "design -copy-from gold -as gold gold; design -copy-from gate -as gate gate; ")


def _yosys(script: str, log: Path, timeout: int) -> tuple[str, bool]:
    try:
        subprocess.run(["yosys", "-q", "-l", str(log), "-p", script], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return (log.read_text(errors="replace") if log.exists() else ""), True
    return (log.read_text(errors="replace") if log.exists() else ""), False


def yosys_lec(gold: list[Path], gate: list[Path], top: str, out: Path, resets: list[dict] | None = None,
              depth: int = 30, timeout: int = 300) -> dict:
    """resets: [{"port": name, "active": "high"|"low"}]. Returns ok, method(equiv|comb_sat|bmc), bounded, depth."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if not shutil.which("yosys"):
        return {"ok": False, "kind": "yosys_lec", "error": "yosys is not installed"}
    log, timed_out = _yosys(_both(gold, gate, top) + "equiv_make gold gate equiv; hierarchy -top equiv; async2sync; "
                            "equiv_simple -seq 5; equiv_induct -seq 5; equiv_status", out / "lec.log", timeout)
    m = re.search(r"Of those cells (\d+) are proven and (\d+) are unproven", log)
    if m and int(m.group(2)) == 0:
        return {"ok": True, "kind": "yosys_lec", "method": "equiv", "bounded": False, "proven_cells": int(m.group(1))}

    sets = " ".join(f"-set-at 1 in_{r['port']} {1 if r['active'] == 'high' else 0}" for r in resets or [])
    miter = (_both(gold, gate, top) + "miter -equiv -flatten -make_outputs -ignore_gold_x gold gate miter; hierarchy -top miter; "
             f"async2sync; dffunmap; tee -o {out / 'miter_stat.txt'} stat; ")
    # increase the depth step by step: with large memories, even if the target depth is not reached, how far there was no counterexample remains
    reached, res = 0, {}
    for d in [x for x in (2, 5, 10, 20) if x < depth] + [depth]:
        blog, timed_out = _yosys(miter + f"sat -verify -seq {d} {sets} {'-prove-skip 1' if sets else ''} "
                                 "-set-init-undef -set-def-inputs -prove trigger 0 miter", out / "lec_bmc.log", timeout)
        stat = (out / "miter_stat.txt").read_text(errors="replace") if (out / "miter_stat.txt").exists() else ""
        seq = bool(FF_RE.search(stat))
        res = {"kind": "yosys_lec", "method": "bmc" if seq else "comb_sat", "bounded": seq, "resets": resets or []}
        if timed_out:
            return {**res, "ok": False, "inconclusive": True, "depth": reached, "error": f"depth {d} did not finish within {timeout} seconds"}
        if "SAT proof finished - no model found: SUCCESS" not in blog:
            err = re.findall(r"ERROR:.*", log + blog)
            cex = "proof did fail" in blog
            return {**res, "ok": False, "counterexample": cex, "depth": d,
                    "log_tail": (blog[-800:] if cex or not err else err[0])[:800]}
        reached = d
        if not seq:
            return {**res, "ok": True, "depth": 0}
    return {**res, "ok": True, "depth": reached}
