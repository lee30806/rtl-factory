"""P11 R4: porting equivalence verdict. Apply the same stimulus to the original RTL and the RTL emitted from IR and compare all output ports cycle by cycle.

- The stimulus is the seed-based plan of `pipeline.tb.diffsim` (independent of DUT response, so both RTLs get the same inputs even when run separately).
- Compared bottom-up per module. The original has that module as top with the IR parameter defaults (fixed configuration) given by `-G`.
- A module whose original port names were changed (SV reserved words) uses a wrapper with the changed names as top.
- data of bundles the DUT drives is compared only in cycles with valid=1 (all cycles if `strict`).
- Differences right after reset: if all differences are within the reset span and `reset_window` cycles after release, pass as `reset_only` and keep a review item
  (differences arising when flops without reset in the original are moved by IR rules. R1 rejects originals with mixed reset styles. P1 workaround expressions 2, 7, 8).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from pipeline.importer.sources import KW_CLOSE, KW_OPEN
from pipeline.ir.model import Module

ROOT = Path(__file__).resolve().parents[2]
SEEDS = (1, 2, 3)
MODES = ("steady", "reset")
RESET_WINDOW = 4


def ref_sources(r1: dict, build: Path) -> tuple[list[Path], list[str]]:
    """Original compile unit (list order; Verilog files R1 wrapped use the wrapped copy) and Verilator arguments (include, define)."""
    inp = r1["inputs"]
    out = build / "ref_src"
    out.mkdir(parents=True, exist_ok=True)
    files = []
    incs = list(dict.fromkeys([*inp["incdirs"], *[str(Path(h).parent) for h in r1.get("headers", [])]]))
    sim = r1.get("sim_units", {})
    for k, u in enumerate(r1["units"]):
        u = Path(u)
        src = Path(sim.get(str(u), u))   # the simulation copy if there is one (defparam moved)
        if str(u) in r1.get("wrapped", []):   # a file R1 read wrapped in 1364-2005 keywords
            dst = out / f"{k:02d}_{u.stem}.sv"
            dst.write_text(KW_OPEN + src.read_text(encoding="utf-8", errors="replace") + KW_CLOSE, encoding="utf-8")
            files.append(dst)
        else:
            files.append(src)
        if str(u.parent) not in incs:
            incs.append(str(u.parent))
    args = [f"-I{d}" for d in incs] + [f"-D{k}={v}" for k, v in inp["defines"].items()]
    return files, args


def ref_params(ir: dict, r1: dict) -> dict[str, str]:
    """Parameters to give the original (original name → value): IR parameters (excluding local) and fixed values of parameters R1 removed as unused by the chosen
    structure. Building without the removed ones makes the original choose another structure by default, and R4 then sees it as equal together with a wrong ported IR
    (2026-10-22 axis_async_fifo: PAUSE_ENABLE fixed 1, default 0. pause and overflow of the original testbench failed on the ported IR)."""
    meta = r1["modules"].get(ir["module"], {})
    inv = {v: k for k, v in meta.get("renames", {}).items()}
    out = {inv.get(p["name"], p["name"]): p["default"] for p in ir["params"] if not p.get("local")}
    removed = meta.get("removed_params")
    if removed is None and ir["module"] == r1.get("top"):   # R1 from before this record existed: top takes from the fixed settings
        removed = r1["inputs"]["params"]
    for k, v in (removed or {}).items():
        out.setdefault(k, str(v))
    return out


def ref_wrapper(ir: dict, renames: dict[str, str], build: Path, params: dict[str, str] | None = None) -> tuple[Path | None, str]:
    """Wrapper around the original (file, top name). Made if port names changed (SV reserved words), there is an inout port, or it is a combinational module (virtual clock).
    Otherwise (None, original name). With a wrapper as top, -G does not reach the original, so parameters (fixed settings) are given to the instance inside the wrapper.
    params: parameters to give the original (`ref_params`). The IR parameters if absent."""
    from pipeline.tb.gen import comb_view, inout_ports, pad_wrapper_sv

    name = ir["module"]
    hview = comb_view(ir)
    if not renames and not inout_ports(ir) and hview is ir:
        return None, name
    inv = {v: k for k, v in renames.items()}
    if params is None:
        params = {inv.get(p["name"], p["name"]): p["default"] for p in ir["params"] if not p.get("local")}
    f = build / f"{name}_ref_top.sv"
    f.write_text(pad_wrapper_sv(hview, name, f"{name}_ref_top", params, inv, inner_raw=ir), encoding="utf-8")
    return f, f"{name}_ref_top"


def ir_wrapper(ir: dict, build: Path, inner: str | None = None) -> tuple[Path | None, str]:
    """Wrapper of the emitted RTL (when there is an inout port or it is combinational). inner: module to wrap (default is the module of ir)."""
    from pipeline.tb.gen import comb_view, inout_ports, pad_wrapper_sv

    name = ir["module"]
    hview = comb_view(ir)
    if not inout_ports(ir) and hview is ir and inner is None:
        return None, name
    f = build / f"{name}_pad_top.sv"
    f.write_text(pad_wrapper_sv(hview, inner or name, f"{name}_pad_top", inner_raw=ir), encoding="utf-8")
    return f, f"{name}_pad_top"


def _diff_cfg(top_ir: dict, mode: str, seed: int, fixed: dict, cycles: int) -> dict:
    from pipeline.tb.gen import comb_view, harness_config, pad_view, signal_widths
    top_ir = pad_view(comb_view(top_ir))
    return {"harness": harness_config(Module(top_ir)), "widths": signal_widths(top_ir), "mode": mode, "seed": seed,
            "cycles": cycles, "drain": 200, "model": None, "harness_dir": None, "cycle_trace": True, "fixed": fixed}


def run_one(files: list[Path], toplevel: str, top_ir: dict, mode: str, seed: int, build: Path, build_args: list[str],
            fixed: dict, cycles: int, rebuild: bool, plan: dict | None = None,
            opts: dict | None = None) -> tuple[dict | None, str]:
    """opts is added to the stimulus plan settings (e.g. `joint_reset` of R6)."""
    from pipeline.verify.run import sim
    build.mkdir(parents=True, exist_ok=True)
    cfg = _diff_cfg(top_ir, mode, seed, fixed, cycles) | (opts or {}) | ({"plan": plan} if plan else {})
    (build / "diff_cfg.json").write_text(json.dumps(cfg), encoding="utf-8")
    out = build / "diff_out.json"
    out.unlink(missing_ok=True)
    res = sim(files, toplevel, "diffsim", ROOT / "pipeline" / "tb", build, build_args=build_args,
              env={"DIFF_CFG": str((build / "diff_cfg.json").resolve()), "DIFF_OUT": str(out.resolve())},
              rebuild=rebuild, timeout_s=300)
    if out.exists():
        return json.loads(out.read_text()), ""
    return None, "\n".join(f.message for f in res.findings)[-3000:] or res.log[-3000:]


def compare_cycles(a: dict, b: dict, h: dict, reset: dict[str, list[int]], strict: bool = False,
                   window: int = RESET_WINDOW) -> dict:
    """Compare cycle records → {"status": "equal"|"reset_only"|"differ", "first": first difference, "count": number of differences}.
    reset says whether each cycle per domain is in reset (stimulus plan). Differences in reset cycles and window cycles after release are counted separately."""
    qual = {}
    if not strict:
        for bd in h["bundles"]:
            if bd["dut_drives"]:
                for n in bd["data"]:
                    qual[n] = bd["valid"]
    first, count, outside = None, 0, 0
    for d, rows_a in a["cycles"].items():
        rows_b = b["cycles"].get(d, [])
        win = reset_windows(reset.get(d, []), window)
        for c, (ra, rb) in enumerate(zip(rows_a, rows_b)):
            for n, va in ra.items():
                vb = rb.get(n)
                if n in qual and ra.get(qual[n]) != 1 and rb.get(qual[n]) != 1:
                    continue
                if va != vb:
                    count += 1
                    inw = c in win
                    outside += 0 if inw else 1
                    if first is None or (first["in_window"] and not inw):
                        first = {"domain": d, "cycle": c, "port": n, "ref": va, "ir": vb, "in_window": inw}
        if len(rows_a) != len(rows_b):
            count += 1
            outside += 1
            first = first or {"domain": d, "cycle": min(len(rows_a), len(rows_b)), "port": None, "ref": len(rows_a),
                              "ir": len(rows_b), "in_window": False}
    status = "equal" if count == 0 else ("reset_only" if outside == 0 else "differ")
    return {"status": status, "first": first, "count": count}


def reset_windows(reset: list[int], window: int) -> set[int]:
    """Cycles under reset and window cycles after release."""
    out, last = set(), None
    for c, r in enumerate(reset):
        if r:
            last = c
        if last is not None and c - last <= window:
            out.add(c)
    return out


def run_module(name: str, lib: dict[str, dict], r1: dict, work: Path, cells: list[Path], seeds=SEEDS, modes=MODES,
               fixed: dict | None = None, cycles: int = 1500, strict: bool = False, window: int = RESET_WINDOW) -> dict:
    """R4 of one module. lib is the ported IR bundle (including that module and its children)."""
    from pipeline.scheduler.run import emit_lib

    work = Path(work) / name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    top_ir = lib[name]
    sub = _sub_lib(name, lib)
    ir_files, _ = emit_lib(sub, work / "rtl", cells)
    from pipeline.tb.gen import comb_view, harness_config, merge_view, merge_wrapper_sv, pad_view
    tri = r1["modules"].get(name, {}).get("tri_split") or {}
    view = merge_view(top_ir, tri)    # a child with a split inout is turned back into inout like the original before comparing
    inner = None
    if tri:
        mw = work / f"{name}_merged.sv"
        mw.write_text(merge_wrapper_sv(top_ir, tri, f"{name}_merged"), encoding="utf-8")
        ir_files, inner = [*ir_files, mw], f"{name}_merged"
    iw, ir_top = ir_wrapper(view, work, inner)
    if iw:
        ir_files = [*ir_files, iw]
    ref_files, ref_args = ref_sources(r1, work)
    renames = r1["modules"].get(name, {}).get("renames", {})
    rparams = ref_params(top_ir, r1)
    wrap, ref_top = ref_wrapper(view, renames, work, rparams)
    if wrap:
        ref_files = [*ref_files, wrap]
    gparams = [] if wrap else [f"-G{k}={v}" for k, v in rparams.items()]
    top_ir = view
    h = harness_config(Module(pad_view(comb_view(top_ir))))
    results = []
    status = "equal"
    for mode in modes:
        for k, seed in enumerate(seeds):
            ra, err_a = run_one(ref_files, ref_top, top_ir, mode, seed, work / "ref", [*ref_args, *gparams, "-Wno-fatal"],
                                fixed or {}, cycles, rebuild=(mode == modes[0] and k == 0))
            rb, err_b = run_one(ir_files, ir_top, top_ir, mode, seed, work / "ir", ["-Wno-fatal"], fixed or {}, cycles,
                                rebuild=(mode == modes[0] and k == 0))
            if ra is None or rb is None:
                return {"module": name, "status": "error", "error": err_a if ra is None else err_b, "mode": mode, "seed": seed}
            from pipeline.tb.diffsim import make_plan
            plan = make_plan(_diff_cfg(top_ir, mode, seed, fixed or {}, cycles))
            cmp = compare_cycles(ra, rb, h, {d: dp["reset"] for d, dp in plan["domains"].items()}, strict, window)
            from pipeline.tb.diffsim import compare as txn_compare
            txn = txn_compare(ra, rb)
            results.append({"mode": mode, "seed": seed, **cmp, "txn": txn,
                            "outputs": {s: len(v) for s, v in ra["outputs"].items()}})
            if cmp["status"] == "differ" or (txn and cmp["status"] != "reset_only"):
                return {"module": name, "status": "differ", "mode": mode, "seed": seed, "first": cmp["first"], "txn": txn,
                        "runs": results}
            if cmp["status"] == "reset_only":
                status = "reset_only"
    out = {"module": name, "status": status, "runs": results}
    firsts = [r["first"] for r in results if r["first"]]
    if firsts:
        out["first"] = firsts[0]
    return out


def _sub_lib(name: str, lib: dict[str, dict]) -> dict[str, dict]:
    out, todo = {}, [name]
    while todo:
        n = todo.pop()
        if n in out or n not in lib:
            continue
        out[n] = lib[n]
        todo += [i["module"] for i in lib[n].get("instances", [])]
    return out


def run_all(order: list[str], lib: dict[str, dict], r1: dict, work: Path, cells: list[Path], **kw) -> dict:
    """Children first. If a module differs, the modules above it are skipped (the cause is below)."""
    out = {}
    bad = set()
    for name in order:
        deps = set(_sub_lib(name, lib)) - {name}
        if deps & bad:
            out[name] = {"module": name, "status": "skipped", "reason": f"submodule mismatch: {sorted(deps & bad)}"}
            bad.add(name)
            continue
        res = run_module(name, lib, r1, work, cells, **kw)
        out[name] = res
        if res["status"] in ("differ", "error"):
            bad.add(name)
    return out
