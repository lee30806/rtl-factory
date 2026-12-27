"""Simulation model path: designs whose SPEC section 9 states `Implementation kind: simulation model` are built and verified as behavioral models without IR.

Time-based behavior that cannot be synthesized (outputs changing by delay without input, `#` delays, behavior depending on initial) cannot be expressed in IR
and the Verifier harness cannot run it. In this path the Author writes the behavioral model and the Verifier the self-checking testbench without seeing each other,
and deterministic tools (iverilog, vvp) give the verdict. No synthesis or PPA.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pyslang

from pipeline.agents.task import SPEC_GUIDE, Task
from pipeline.importer.sources import Design, Inputs, SourceError

PASS, FAIL = "TEST PASSED", "TEST FAILED"
SIM_TIMEOUT_S = 60

AUTHOR_TASK = """\
# Task: write the {top} simulation model

You are the Author agent of an RTL generation pipeline. This design is a non-synthesizable simulation model. Following `spec.md`, write a behavioral model to `{out}`.

## Inputs
- `spec_guide.md`: the SPEC reading guide. Read it before `spec.md`
- `spec.md`: the SPEC. Follow the behavior in sections 5–7 and the implementation constraints in section 9
- `l1.json`: module name, parameters, ports. Keep them exactly
{repair}
## Rules
- You may use `initial`, `#` delays, and `always`/`forever`. Synthesizable RTL rules do not apply.
- Change outputs with non-blocking assignments (`<=`). This makes a testbench that reads a value at the very moment an output changes see the value before the change.
- Write `` `timescale 1ns/1ps`` on the first line. The model is compiled before the testbench, so without it the time unit differs from the testbench's.
- Compute times from parameters, and write one `{top}` module per file. Do not include `$finish`, a testbench, or markdown fences.
- Do not create or modify files other than `{out}`.
"""

REPAIR_NOTE = """- `prev.sv`: the model you wrote earlier
- `failures.json`: failure logs per testbench. Starting from `prev.sv`, write the whole model with the cause fixed
"""

VERIFIER_TASK = """\
# Task: write a testbench for the {top} simulation model

You are the Verifier agent of an RTL generation pipeline. Without seeing the design's implementation, write a self-checking testbench to `{out}` from `spec.md` alone.

## Inputs
- `spec_guide.md`: the SPEC reading guide. Read it before `spec.md`
- `spec.md`: the SPEC. Check the mandatory requirements in sections 5–8
- `l1.json`: module name, parameters, ports

## Rules
- The top-level module name is `{top}_tb` and it instantiates `{top}`. Write `` `timescale 1ns/1ps`` on the first line.
- Read values at times that do not coincide with output changes (reading at the same time gives results that depend on simulator ordering).
- Confirm the values and times the requirements define across multiple periods or multiple inputs. If a value must change over time, confirm that it changes.
- If all checks pass, print `$display("{passed}")`; otherwise print `$display("{failed}: <time, expected, actual>")`, and end with `$finish`.
  Put an upper bound on simulation time so it ends even if the model stalls. Do not use `$fatal` or file I/O.
- Do not create or modify files other than `{out}`.
"""


def model_rel(top: str) -> str:
    return f"out/{top}.sv"


def tb_rel(top: str) -> str:
    return f"out/{top}_tb.sv"


def author_task(name: str, top: str, spec: Path, l1_json: str, prev: Path | None = None, failures: str | None = None) -> Task:
    inputs: dict = {"spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "l1.json": l1_json}
    if prev is not None:
        inputs |= {"prev.sv": Path(prev), "failures.json": failures or "{}"}
    text = AUTHOR_TASK.format(top=top, out=model_rel(top), repair=REPAIR_NOTE if prev is not None else "")
    return Task("author", name, text, inputs=inputs, tools=False, outputs=[model_rel(top)], write_scope=["out/"])


def verifier_task(name: str, top: str, spec: Path, l1_json: str) -> Task:
    text = VERIFIER_TASK.format(top=top, out=tb_rel(top), passed=PASS, failed=FAIL)
    return Task("verifier", name, text, inputs={"spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "l1.json": l1_json}, tools=False,
                outputs=[tb_rel(top)], write_scope=["out/"])


def _compile(files: list[Path], top: str, out: Path) -> str | None:
    """iverilog compile. Error text or None."""
    if not shutil.which("iverilog") or not shutil.which("vvp"):
        return "iverilog/vvp is not installed"
    p = subprocess.run(["iverilog", "-g2012", "-s", top, "-o", str(out), *map(str, files)], capture_output=True, text=True, timeout=60)
    return None if p.returncode == 0 else (p.stdout + p.stderr)[-1500:]


def _interface(l1: dict) -> tuple[set, set]:
    ports = {(s["name"], s["dir"]) for p in l1["ports"] for s in (p["signals"] if "bundle" in p else [p])}
    return ports, {p["name"] for p in l1.get("params", [])}


def check_model(l1: dict):
    """Exit gate: compiles, ports and parameters equal L1, and no construct violating the instructions."""
    def _check(work: Path) -> list[str]:
        top, f = l1["module"], work / model_rel(l1["module"])
        if err := _compile([f], top, work / "out" / "model.check"):
            return [f"compile failed: {err}"]
        (work / "out" / "model.check").unlink(missing_ok=True)
        try:
            body = Design(Inputs([f], top)).top.body
        except SourceError as e:
            return [f"cannot read the module: {e}"]
        SK = pyslang.SymbolKind
        got = {(p.name, "input" if p.direction == pyslang.ArgumentDirection.In else "output")
               for p in body.portList if p.kind == SK.Port}
        params = {m.name for m in body if m.kind == SK.Parameter and not m.isLocalParam}
        want_ports, want_params = _interface(l1)
        errs = [] if got == want_ports else [f"ports differ from L1: {sorted(got ^ want_ports)}"]
        if params != want_params:
            errs.append(f"parameters differ from L1: {sorted(params ^ want_params)}")
        text = f.read_text(encoding="utf-8")
        if "`timescale" not in text:
            errs.append("the first line has no `timescale")
        if "$finish" in text:
            errs.append("the model has $finish")
        return errs
    return _check


def stub(l1: dict) -> str:
    """Fake model that drives no output."""
    params = ", ".join(f"parameter {p['name']} = {p['default']}" for p in l1.get("params", []))
    ports = ", ".join(f"{s['dir']} {s['type']} {s['name']}" for p in l1["ports"] for s in (p["signals"] if "bundle" in p else [p]))
    return f"module {l1['module']} {f'#({params}) ' if params else ''}({ports});\nendmodule\n"


def check_tb(l1: dict):
    """Exit gate: run with the fake model and see that it compiles, ends in time and is judged a failure. If the fake model passes, behavior is not being checked."""
    def _check(work: Path) -> list[str]:
        top, tb = l1["module"], work / tb_rel(l1["module"])
        text = tb.read_text(encoding="utf-8")
        errs = [f"missing from the testbench: {w}" for w in (FAIL, "$finish", "`timescale") if w not in text]
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "stub.sv"
            fake.write_text(stub(l1), encoding="utf-8")
            r = run_tb(fake, tb, top, Path(tmp) / "b")
        if r["stage"] != "sim":
            errs.append(f"cannot run against a fake model that drives no output ({r['stage']}): {r['log']}")
        elif r["ok"]:
            errs.append("a fake model that drives no output passes. Check the values and changes the requirements state")
        return errs
    return _check


def run_tb(model: Path, tb: Path, top: str, build: Path) -> dict:
    """Run a model with one testbench. It passes only with a PASS phrase, no FAIL phrase, and finishing in time."""
    build.mkdir(parents=True, exist_ok=True)
    vvp = build / "sim.vvp"
    if err := _compile([model, tb], f"{top}_tb", vvp):
        return {"ok": False, "stage": "compile", "log": err}
    try:
        p = subprocess.run(["vvp", str(vvp)], cwd=build, capture_output=True, text=True, timeout=SIM_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"ok": False, "stage": "timeout", "log": f"did not finish within {SIM_TIMEOUT_S} seconds"}
    log = p.stdout + p.stderr
    (build / "sim.log").write_text(log, encoding="utf-8")
    return {"ok": p.returncode == 0 and PASS in log and FAIL not in log, "stage": "sim", "log": log[-1500:]}
