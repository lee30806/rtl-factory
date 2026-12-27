"""Translator check: compare the design model (`pysim`) and the emitted RTL of a `lang: py` module on the same random stimulus.

With several clock groups (base domain and its divided domains), each group gets a coprime half period and the combination is changed three times
to change the phase between domains (`phases`). The cycles are split among the combinations.

What this checks is whether the translation of Python fragments to SV (and the executor) has the same meaning. It does not check whether the SPEC interpretation is right
(that is for Verifier tests and the independent TB of the DV Pod). So mismatches are not sent to Repair but recorded as generator bugs.

    python3 -m pipeline.verify.pyequiv <ir.json...> --top <module> -o <build_dir> [--cells <cell.sv>...]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pipeline.ir.model import Module
from pipeline.ir.pysim import supported
from pipeline.tb.gen import comb_view, pad_top
from pipeline.verify.run import sim

TB_DIR = Path(__file__).resolve().parent
CYCLES = 2000
RESET_CYCLES = 3
RESET_PROB = 0.01
HALF_NS = [5, 7, 11, 13, 17, 19, 23]   # half-period candidates of group base clocks (odd, coprime)
PHASES = 3


def phases(top: Module, n: int = PHASES) -> list[dict[str, int]]:
    """Group base domain → half period (ns) combinations. One combination (10ns period) if there is one group."""
    roots = list(dict.fromkeys(top.clock_root(d)[0] for d in top.domains))
    if len(roots) <= 1:
        return [{r: HALF_NS[0] for r in roots}]
    return [{r: HALF_NS[(i * 2 + j) % len(HALF_NS)] for j, r in enumerate(roots)} for i in range(n)]


def check(top: str, library: dict[str, Module], files: list[Path], build_dir: Path, cycles: int = CYCLES,
          seed: int = 1, build_args: list[str] | None = None) -> dict:
    """{"ok", "skipped"?, "mismatch"?, "error"?}. Configurations the executor does not know are skipped (reason in skipped)."""
    if (why := supported(library[top], library)) is not None:
        return {"ok": True, "skipped": why}
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    out = build_dir / "pyequiv_result.json"
    out.unlink(missing_ok=True)
    cfg = build_dir / "pyequiv.json"
    ph = phases(Module(comb_view(library[top].raw)))   # a combinational top gets one virtual clock
    cfg.write_text(json.dumps({"top": top, "library": {n: m.source_raw for n, m in library.items()},
                               "cycles": max(1, cycles // len(ph)), "phases": ph, "seed": seed, "reset_cycles": RESET_CYCLES, "reset_prob": RESET_PROB, "out": str(out.resolve())},
                              ensure_ascii=False), encoding="utf-8")
    pads, sim_top = pad_top(library[top].raw, build_dir / "pad")   # an inout top uses the same pad wrapper as the harness as top
    r = sim([*map(Path, files), *pads], sim_top, "pyequiv_tb", TB_DIR, build_dir, env={"PYEQUIV_CFG": str(cfg.resolve())},
            build_args=build_args)
    if out.exists():
        return json.loads(out.read_text(encoding="utf-8"))
    return {"ok": False, "error": "; ".join(f.message[:300] for f in r.findings) or "no result file"}


def main(argv: list[str] | None = None) -> int:
    from pipeline.emitter.sv import emit
    from pipeline.ir.model import load_library

    ap = argparse.ArgumentParser(description="translator check (design model against RTL)")
    ap.add_argument("ir", nargs="+")
    ap.add_argument("--top", required=True)
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--cells", nargs="*", default=[])
    ap.add_argument("--cycles", type=int, default=CYCLES)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    lib = load_library(a.ir)
    out = Path(a.out)
    (out / "rtl").mkdir(parents=True, exist_ok=True)
    files = [Path(c) for c in a.cells]
    for n, m in lib.items():
        (out / "rtl" / f"{n}.sv").write_text(emit(m, lib).text, encoding="utf-8")
        files.append(out / "rtl" / f"{n}.sv")
    res = check(a.top, lib, files, out, a.cycles, a.seed)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
