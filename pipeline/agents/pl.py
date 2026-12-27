"""Tool CLI for agents. Placed as `tools/pl.py` in the work directory and uses the pipeline copy in the same directory.

    python3 tools/pl.py validate <ir.json> [--l1 l1.json] [--lib <IR directory>]  # run the Validator ahead (+ compare with frozen L1)
    python3 tools/pl.py patch <ir.json> <patches.json> [--lib <dir>]             # dry run of patches (check only, do not apply)
    python3 tools/pl.py emit <ir.json> [--lib <dir>]                             # view the SV to be emitted
    python3 tools/pl.py fanin <ir.json> <signal...>                              # fan-in nodes and signals of outputs
    python3 tools/pl.py trace <trace.json> <signal...> [--from N --to M]         # look up simulation trace values
    python3 tools/pl.py spec <spec.md> <requirement ID...>                       # look up SPEC passages
    python3 tools/pl.py harness <l1.json> -o <dir>                               # generate a cocotb harness from L1
    python3 tools/pl.py model <model.py> <l1.json> [--n 200]                     # run the reference model alone (random inputs)
    python3 tools/pl.py pysim <ir.json> [--lib <dir>] [--stim stim.json] [--cycles 20]  # run a lang: py design model (without RTL)
    python3 tools/pl.py porteq <ir.json> [--lib <dir>] --ref <original bundle>   # cycle comparison with the P11 original RTL (R4)
    python3 tools/pl.py spec_gate <spec.md> --tables tables.md --top <module>    # P11 SPEC gate (checks + sections 2-4 round trip)
    python3 tools/pl.py refsim <ir.json> --ref <original bundle> --stim stim.json     # apply given stimulus to the P11 original RTL and view outputs

Results are printed as JSON. Calls are recorded in `.tools.log` (to measure tool use. PL_NO_LOG=1 disables it).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import random
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True  # do not leave __pycache__ in the work directory
HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parents[1]):
    if (p / "pipeline" / "validator").is_dir():
        sys.path.insert(0, str(p))
        break



def _lib(d: str | None):
    from pipeline.ir.model import load_library
    return load_library(sorted(Path(d).glob("*.ir.json"))) if d else {}


def _load_ir(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cmd_validate(a) -> dict:
    from pipeline.ir.model import Module
    from pipeline.validator.checks import errors, validate

    try:
        raw = _load_ir(a.ir)
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "errors": [f"cannot read the IR: {e}"]}
    issues = validate(Module(raw), _lib(a.lib))
    errs = [str(i) for i in errors(issues)]
    if a.l1:
        from pipeline.ir.model import frozen_l1

        mine, frozen = frozen_l1(raw), frozen_l1(_load_ir(a.l1))
        errs += [f"[frozen] {k}: differs from the frozen L1 (only kind and reset of output ports and local parameters can be decided)"
                 for k in frozen if mine.get(k) != frozen.get(k)]
    return {"ok": not errs, "errors": errs[:20], "warnings": [str(i) for i in issues if i.severity != "error"][:10]}


def cmd_patch(a) -> dict:
    from pipeline.ir.model import Module
    from pipeline.patch.apply import apply, ir_hash
    from pipeline.validator.checks import errors, validate

    res = apply(_load_ir(a.ir), json.loads(Path(a.patches).read_text(encoding="utf-8")))
    out = {"ok": res.ok, "rejected": res.rejected, "errors": [], "ir_hash": ir_hash(res.ir)}
    if res.ok:
        out["errors"] = [str(i) for i in errors(validate(Module(res.ir), _lib(a.lib)))][:20]
        out["ok"] = not out["errors"]
    return out


def cmd_emit(a) -> dict:
    from pipeline.emitter.sv import emit
    from pipeline.ir.model import Module

    return {"sv": emit(Module(_load_ir(a.ir)), _lib(a.lib)).text}


def cmd_fanin(a) -> dict:
    from pipeline.ir.model import Module
    from pipeline.tb.report import fanin

    nodes, sigs = fanin(Module(_load_ir(a.ir)), a.signals)
    return {"nodes": nodes, "signals": sigs}


def cmd_trace(a) -> dict:
    t = json.loads(Path(a.trace).read_text(encoding="utf-8"))
    rows = [{"domain": e["domain"], "cycle": e["cycle"], **{s: e["values"].get(s) for s in a.signals}}
            for e in t if a.lo <= e["cycle"] <= a.hi]
    return {"rows": rows[:400]}


def cmd_spec(a) -> dict:
    from pipeline.spec.parse import load

    s = load(a.spec)
    return {"requirements": [{"id": r.id, "level": r.level, "text": r.text, "line": r.line}
                             for i in a.ids if (r := s.requirement(i))],
            "unknown": [i for i in a.ids if not s.requirement(i)]}


def cmd_harness(a) -> dict:
    from pipeline.ir.model import Module
    from pipeline.tb.gen import harness_source

    m = Module(_load_ir(a.l1))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{m.name}_harness.py").write_text(harness_source(m), encoding="utf-8")
    return {"harness": str(out / f"{m.name}_harness.py")}


def cmd_model(a) -> dict:
    """Run the reference model without a simulator: feed random transactions to each input bundle and see that there is no exception.
    Values are fitted to signal width. If the model has legal(stream, txn), inputs outside the SPEC (undefined) are skipped."""
    from pipeline.ir.model import Module
    from pipeline.tb.gen import harness_config, signal_widths

    raw = _load_ir(a.l1)
    cfg = harness_config(Module(raw))
    spec = importlib.util.spec_from_file_location("model_under_test", a.model)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(a.model).parent))
    sys.path.insert(0, str(Path(a.l1).resolve().parent / "harness"))   # the test imports the harness, so make harness/ of the work folder findable
    spec.loader.exec_module(mod)
    model = mod.Model()
    rng = random.Random(a.seed)
    ins = [b for b in cfg["bundles"] if not b["dut_drives"]]
    if not ins:   # blocks without input bundles (lone ports only): nothing to feed as transactions, so only generation is checked
        return {"ok": True, "inputs": 0, "skipped": 0, "expected_outputs": {},
                "note": "there is no input bundle, so only Model creation was checked (cycle values are checked in the test)"}
    widths = signal_widths(raw)

    out_counts: dict[str, int] = {}
    skipped = 0
    try:
        for _ in range(a.n):
            b = rng.choice(ins)
            txn = {d: rng.getrandbits(widths.get(d, 8)) for d in b["data"]}
            if hasattr(model, "legal") and not model.legal(b["name"], txn):
                skipped += 1
                continue
            for o in model.on_input(b["name"], txn) or []:
                out_counts[o[0]] = out_counts.get(o[0], 0) + 1
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": True, "inputs": a.n - skipped, "skipped": skipped, "expected_outputs": out_counts}


def cmd_pysim(a) -> dict:
    """Execute the design model of a lang: py IR cycle by cycle. stim is a list of input value dicts per cycle; missing inputs are 0,
    and if no reset port is given only the main reset is applied in the first 2 cycles (extra resets released). Prints inputs and outputs (pre-edge values) per cycle.
    With several domains one row is one time with an active edge, and the row also has the time (t_ps) and the domains active then (rising)
    (falling-edge domains act at the falling edge of the clock)."""
    import random

    from pipeline.ir.model import Module
    from pipeline.ir.pysim import PySim, SimError

    m = Module(_load_ir(a.ir))
    if m.lower_errors:
        return {"ok": False, "errors": [f"{n}: {e}" for n, e in m.lower_errors]}
    try:
        sim = PySim(m, _lib(a.lib))
    except SimError as e:
        return {"ok": False, "errors": [str(e)]}
    resets = {}   # reset port → active value (only the main reset is applied for the first 2 rows, extra resets released)
    for d in m.domains.values():
        if not d.get("reset"):
            continue
        resets.setdefault(d["reset"]["port"], (0 if d["reset"]["active"] == "low" else 1, True))
        for x in d["reset"].get("extra", []):
            resets.setdefault(x["port"], (0 if x["active"] == "low" else 1, False))
    stim = json.loads(Path(a.stim).read_text(encoding="utf-8")) if a.stim else None
    rng = random.Random(a.seed)
    # with several domains one row is one time with an active edge (period from freq_mhz, else 10ns. Divided domains use base period × division ratio)
    multi = len(m.domains) > 1
    if multi:
        from pipeline.ir.pysim import schedule
        per = {n: round(1e6 / d["freq_mhz"]) if d.get("freq_mhz") else 10000 for n, d in m.domains.items()}
        per.update({n: per[m.clock_root(n)[0]] * m.clock_root(n)[1] for n in m.domains})
        n_rows = len(stim) if stim else a.cycles
        events = schedule(per, max(per.values()) * n_rows, {n for n, d in m.domains.items() if d["edge"] == "neg"})[:n_rows]
    rows = []
    for c in range(len(stim) if stim else a.cycles):
        vals = {n: (stim[c].get(n, 0) if stim else rng.getrandbits(w)) for n, w in sim.inputs().items()}
        for rport, (act, main) in resets.items():
            if not stim or rport not in stim[c]:
                vals[rport] = act if main and c < 2 else 1 - act
        sim.set(vals)
        sim.settle()
        if multi:
            t_ps, rising = events[c]
            rows.append({"cycle": c, "t_ps": t_ps, "rising": sorted(rising), "in": vals, "out": sim.outputs()})
            sim.step(rising)
        else:
            rows.append({"cycle": c, "in": vals, "out": sim.outputs()})
            sim.step()
    return {"ok": True, "cycles": rows}


def _ref_r1(ref_dir: str) -> dict:
    """r1 summary of the original bundle made by `porter.make_ref_dir` (paths made absolute)."""
    ref = Path(ref_dir).resolve()
    r1 = json.loads((ref / "ref.json").read_text(encoding="utf-8"))
    r1["units"] = [str(ref / u) for u in r1["units"]]
    r1["wrapped"] = [str(ref / u) for u in r1["wrapped"]]
    r1["headers"] = [str(ref / h) for h in r1["headers"]]
    return r1


def cmd_porteq(a) -> dict:
    """Run the original RTL and the RTL emitted from IR on the same stimulus and compare outputs cycle by cycle (same verdict as P11 R4, one seed)."""
    from pipeline.importer import r4
    from pipeline.scheduler.run import STUB_CELLS

    try:
        raw = _load_ir(a.ir)
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "errors": [f"cannot read the IR: {e}"]}
    r1 = _ref_r1(a.ref)
    lib = {n: json.loads(p.read_text(encoding="utf-8")) for n, p in
           ((p.name.removesuffix(".ir.json"), p) for p in sorted(Path(a.lib).glob("*.ir.json")))} if a.lib else {}
    lib[raw["module"]] = raw
    res = r4.run_module(raw["module"], lib, r1, Path(".porteq").resolve(), STUB_CELLS, seeds=(a.seed,), cycles=a.cycles)
    out = {"ok": res["status"] in ("equal", "reset_only"), "status": res["status"]}
    for k in ("first", "txn", "error", "mode", "seed"):
        if res.get(k) is not None:
            out[k] = res[k]
    if res["status"] == "differ":
        out["hint"] = ("first: the domain, cycle (by that domain's clock, from 0) and port where the values of the original (ref) and the IR (ir) first differ. "
                       "mode=reset is a stimulus that inserts a reset midway. A difference right after reset has in_window=true")
    return out


def refsim_plan(h: dict, stim: dict) -> dict:
    """Turn refsim stimulus (input transaction list, optionally per-cycle valid/ready/lone inputs/per-domain reset) into a diffsim stimulus plan.
    The first INIT_RESET cycles are reset, then reset only in the cycles given in `reset` (1 applies reset). Cycle numbers start at 0 after reset release."""
    from pipeline.tb.diffsim import INIT_RESET

    ins = [b for b in h["bundles"] if not b["dut_drives"]]
    outs = [b for b in h["bundles"] if b["dut_drives"]]
    n_in = max([len(v) for v in stim.get("inputs", {}).values()] or [0])
    cycles = int(stim.get("cycles") or 2 * n_in + 50)
    total = INIT_RESET + cycles

    def series(given, default):   # per-cycle values after the reset span. If short, filled with the last default
        vals = [int(v) for v in (given or [])][:cycles]
        return [default] * INIT_RESET + vals + [default] * (cycles - len(vals))
    def field(t, b, f):   # port name (s_axis_tdata) or name without the bundle name (tdata)
        return int(t.get(f, t.get(f.removeprefix(b["name"] + "_"), 0)))
    queues = {b["name"]: [{f: field(t, b, f) for f in b["data"]} for t in stim.get("inputs", {}).get(b["name"], [])]
              for b in ins}
    plan = {"probe_at": None, "total": total, "drain": 0, "queues": queues, "probes": {}, "domains": {}, "valid_in_reset": True}
    for d in sorted(h["clocks"]):
        plan["domains"][d] = {
            "reset": [1] * INIT_RESET + series(stim.get("reset", {}).get(d), 0)[INIT_RESET:],
            "ready": {b["name"]: series(stim.get("ready", {}).get(b["name"]), 1) for b in outs if b["domain"] == d},
            "single": {x: series(stim.get("single", {}).get(x), 0) for x in h["inputs"] if h["port_domains"].get(x) == d},
            "valid": {b["name"]: series(stim.get("valid", {}).get(b["name"]), 1) for b in ins if b["domain"] == d}}
    return plan


def cmd_refsim(a) -> dict:
    """Apply given stimulus to the original RTL and view output transactions (cycles after reset release). Used to confirm SPEC corner behavior with the original."""
    from pipeline.importer import r4, r6
    from pipeline.ir.model import Module
    from pipeline.tb.diffsim import INIT_RESET
    from pipeline.tb.gen import harness_config, pad_view

    try:
        top_ir = _load_ir(a.ir)
        stim = json.loads(Path(a.stim).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "errors": [f"cannot read the input: {e}"]}
    h = harness_config(Module(pad_view(top_ir)))
    known = {b["name"] for b in h["bundles"]} | set(h["inputs"])
    unknown = [n for k in ("inputs", "valid", "ready", "single") for n in stim.get(k, {}) if n not in known] \
        + [d for d in stim.get("reset", {}) if d not in h["resets"]]
    if unknown:
        return {"ok": False, "errors": [f"unknown bundle or port: {', '.join(unknown)}"],
                "bundles": {b["name"]: {"in": not b["dut_drives"], "fields": b["data"]} for b in h["bundles"]}}
    work = Path(".refsim").resolve()
    files, top, args = r6._ref(_ref_r1(a.ref), top_ir, work)
    rec, err = r4.run_one(files, top, top_ir, "steady", 1, work / "ref", [*args, "-Wno-fatal"], {}, 0,
                          rebuild=False, plan=refsim_plan(h, stim))
    if rec is None:
        return {"ok": False, "errors": [err[-1500:]]}
    outs = {s: [{"cycle": c - INIT_RESET, **t} for _, c, t in xs] for s, xs in rec["outputs"].items()}
    # lone outputs such as status outputs are printed too: cycles where the value changed and the value. Without them the SpecWriter guesses by reading the RTL
    # (2026-10-21~22 axis_async_fifo: s_status_depth=2046 right after reset was missed by the SPEC in both runs)
    singles = {}
    for o in h["outputs"]:
        prev, ch = None, []
        for c, row in enumerate(rec.get("cycles", {}).get(o["domain"], [])):
            if c >= INIT_RESET and row.get(o["name"]) != prev:
                prev = row.get(o["name"])
                ch.append([c - INIT_RESET, prev])
        singles[o["name"]] = ch
    return {"ok": True, "inputs_accepted": rec["inputs"], "outputs": outs, "singles": singles,
            "note": "cycle counts from 0 after reset is released, cycles where output valid and ready are both 1. "
                    "singles is [cycle, value] per lone output (value at cycle 0 and the cycles where it changed). The order numbers of per-cycle "
                    "stimulus values (valid, ready, single, reset) use the same numbering"}


def cmd_spec_gate(a) -> dict:
    """SPEC check gate, and whether the L1 made from SPEC sections 2-4 equals the L1 of tables.md (or the header interface)."""
    from pipeline.agents.spec_writer import gate
    from pipeline.spec.l1 import block_top_l1
    from pipeline.spec.parse import parse

    tables = Path(a.tables).read_text(encoding="utf-8")
    want, _ = block_top_l1(parse(f"# {a.top} SPEC\n\n" + tables))
    allow_domain_refine = (Path.cwd() / "prompt.txt").exists() and not (Path.cwd() / "source").exists()
    errs = gate(Path(a.spec), want, allow_domain_refine=allow_domain_refine)
    return {"ok": not errs, "errors": errs[:30]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="agent tools")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate"); p.add_argument("ir"); p.add_argument("--l1"); p.add_argument("--lib")
    p = sub.add_parser("patch"); p.add_argument("ir"); p.add_argument("patches"); p.add_argument("--lib")
    p = sub.add_parser("emit"); p.add_argument("ir"); p.add_argument("--lib")
    p = sub.add_parser("fanin"); p.add_argument("ir"); p.add_argument("signals", nargs="+")
    p = sub.add_parser("trace"); p.add_argument("trace"); p.add_argument("signals", nargs="+")
    p.add_argument("--from", dest="lo", type=int, default=0); p.add_argument("--to", dest="hi", type=int, default=10**9)
    p = sub.add_parser("spec"); p.add_argument("spec"); p.add_argument("ids", nargs="+")
    p = sub.add_parser("harness"); p.add_argument("l1"); p.add_argument("-o", "--out", required=True)
    p = sub.add_parser("model"); p.add_argument("model"); p.add_argument("l1")
    p.add_argument("--n", type=int, default=200); p.add_argument("--seed", type=int, default=1)
    p = sub.add_parser("pysim"); p.add_argument("ir"); p.add_argument("--lib"); p.add_argument("--stim")
    p.add_argument("--cycles", type=int, default=20); p.add_argument("--seed", type=int, default=1)
    p = sub.add_parser("porteq"); p.add_argument("ir"); p.add_argument("--lib"); p.add_argument("--ref", required=True)
    p.add_argument("--seed", type=int, default=1); p.add_argument("--cycles", type=int, default=1500)   # same length as R4
    p = sub.add_parser("spec_gate"); p.add_argument("spec"); p.add_argument("--tables", required=True); p.add_argument("--top", required=True)
    p = sub.add_parser("refsim"); p.add_argument("ir"); p.add_argument("--ref", required=True); p.add_argument("--stim", required=True)
    a = ap.parse_args(argv)
    res = globals()[f"cmd_{a.cmd}"](a)
    import os

    try:
        if os.environ.get("PL_NO_LOG"):  # not recorded when the exit gate calls (only agent tool use is counted)
            raise OSError
        with (Path.cwd() / ".tools.log").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "cmd": a.cmd, "ok": res.get("ok", True)}) + "\n")
    except OSError:
        pass
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
