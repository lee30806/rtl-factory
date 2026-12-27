"""Verifier agent: looks only at the SPEC and the frozen L1 and writes the reference model, properties and scenarios.

What it can see: SPEC, frozen L1, harness generated from L1, testbench guide. L2, L3 and RTL are not in the input (isolation).
What it can write: only `out/test_<module>.py` (cocotb test module including a `Model` class).
Exit gate: Python syntax, `Model.on_input` runs without exception on random inputs, at least two cocotb tests.

Revise task (`make_revise_task`): fix its own tests according to the human-approved expected value fix proposal (Arbiter test_wrong verdict).
The gate is the same, and the test must actually change.

Augment task (`make_augment_task`): when passing RTL candidates gave different outputs for the same random stimulus (differential simulation between candidates),
add a directed test that decides that situation by the SPEC. If it is behavior the SPEC does not define, leave the tests unchanged and say so.
"""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

from pipeline.agents.task import ROOT, SPEC_GUIDE, Task
from pipeline.ir.model import Module
from pipeline.tb.gen import harness_config, harness_source

GUIDE = ROOT / "pipeline" / "agents" / "prompts" / "tb_guide.md"

TASK = """\
# Task: write the reference model and tests for the {module} module

You are the Verifier agent of an RTL generation pipeline. You cannot see the RTL. Looking only at the SPEC and the interface (L1), you write a reference model and tests
that judge whether the RTL follows the SPEC.

## Core principles (SPEC-First & no web search)
1. **The SPEC is the Single Source of Truth.**
   - Only `spec.md` decides what the correct behavior is. Do not check behavior the SPEC does not define (undefined) or parts stated as "implementation dependent" (implementation-defined).
2. **Web search and external reverse engineering are absolutely forbidden (NO WebSearch / NO WebFetch / Zero-Leakage Isolation)**:
   - Never call web search or external network tools such as `search_web`, `WebSearch` or `WebFetch`.
   - Exploring or reading the host file system outside the current working directory (`.`) (parent directory `..`, `/Users/...`, `build/datasets/...`, original/reference RTL files, etc.) is strictly forbidden.
   - Write the reference model and tests referring only to the local files provided in the current working directory (`spec.md`, `l1.json`, `tb_guide.md`, etc.).
3. **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints)**:
   - **When the SPEC requirements conflict with the IR schema or static lint rules, always give the SPEC requirements top priority.**
   - The reference model and testbench must verify against the rigorous requirements of the SPEC text, not arbitrary schema simplifications.

## Inputs
- `spec_guide.md`: the SPEC reading guide. It states each section's purpose and binding force. Read it before `spec.md`
- `spec.md`: the SPEC. Requirements in sections 5–7, example scenarios in section 8. Section 10 [LESSON] estimates are also contracts fixed as (required) and must be checked.
  Inputs on `Undefined:` lines get no expected values
- `l1.json`: the frozen L1 (ports, bundles, domains, parameters)
- `harness/{module}_harness.py`: the harness generated from L1 (read only)
- `tb_guide.md`: the testbench authoring guide. Read it first

## What to do
1. Read `tb_guide.md`.
2. Write a cocotb test module to `{out}`. Include a `Model` class (reference model) and two or more `@cocotb.test()` test functions.
   Import the harness with `from {module}_harness import make`.
3. Exercise every SPEC requirement ID via at least one of expected outputs, properties or `cover_protocol`. Use the section 8 scenarios as directed tests.
4. Fix until `python3 tools/pl.py model {out} l1.json` gives `"ok": true`.

## Rules
- Do not create or modify files other than `{out}`.
- Do not check behavior the SPEC does not define (undefined).
- Do not check values the SPEC marks "implementation dependent (not verified)". Check values given as a range against that range; do not narrow the bounds or
  replace them with a single value given for reference (e.g. "7 in the reference bundle").
- **Fine timing sampling and verification (Check-then-Update principle):**
  - If a DUT output is a synchronous registered output (`seq`), its value updates on the rising clock edge, so check right after that rising edge (e.g. `await FallingEdge(dut.clk)` or `#1 step`).
  - **State update order of sequential reference models**: in property checks (CycleTracker), first compare the current cycle's registered output with the reference model's current state (`Check`), then call the state update function (`step()`) for the next cycle (`Update`). Do not make the mistake of calling `step()` first and comparing the future state (Q_n+1) with the current cycle's output (Q_n).
  - If an edge-detect pulse occurs for one period at clock edge Tn, check between Tn and Tn+1; do not check before the pulse appears at the clock edge or after it has passed due to timing skew.
"""


REVISE = """\
# Task: fix the expected values of the {module} module tests (human-approved)

You are the Verifier agent of an RTL generation pipeline. Your test `{out}` produced expected values different from the RTL, and the Arbiter judged, based on the SPEC,
that the test side is wrong. A human approved the fix. Fix the test according to the fix. You cannot see the RTL.

## Inputs
- `{out}`: the current test (fix this file)
- `approved.json`: list of approved fixes. Each item has the basis requirements (`reqs`), the reason for the verdict (`reason`), the fix (`proposal`),
  and the mismatch (`first_failure`)
- `spec.md`, `l1.json`, `harness/{module}_harness.py`, `tb_guide.md`: same as when you first wrote the tests

## What to do
1. Fix the reference model, properties and scenarios the fixes in `approved.json` point to so they match the SPEC passages.
   - In particular, if the Arbiter pointed out "expected value computed 1 cycle ahead", "synchronization timing error" or "Check-then-Update violation", do not patch it with if-statement exceptions for specific cycles; fundamentally restructure the reference model's call structure into "Check-then-Update".
2. Do not change expected values unrelated to the fixes. Do not resolve it by deleting or weakening checks.
   SPEC-defined behavior must still be checked.
3. Fix until `python3 tools/pl.py model {out} l1.json` gives `"ok": true`.

## Rules
- Do not create or modify files other than `{out}`.
"""


AUGMENT = """\
# Task: augment the {module} module tests (cross-candidate differential)

You are the Verifier agent of an RTL generation pipeline. Two RTL candidates (A, B) that passed all your tests were given the same random stimulus, and
their outputs differed. This means your tests do not check that situation. You cannot see the RTL.

## Inputs
- `{out}`: the current test (fix this file)
- `diff.json`: the difference report
  - `mode`: `steady` (no reset after the initial reset) or `reset` (resets inserted midway)
  - `difference`: the first difference. Which position (`index`) in the output bundle transaction order differed and how, with A's and B's transactions there and a few before it.
    A transaction is `[domain, cycle, value]`. `count` means one side produced fewer transactions (possibly a stall)
  - `scenario` (if present): the stimulus reduced to the smallest one that keeps the difference. `background` (background traffic) and `events` (events in time order:
    resets, output backpressure, standalone inputs). These events cause the difference. The test reproduces this situation
  - `events` (when there is no scenario): stimulus events before the difference `[domain, cycle, signal, value]`
  - `inputs_accepted`: the number of input transactions each candidate accepted
  - `previous_attempt` (if present): results of running your previously augmented test on the candidates. If all failed, first suspect a defect in the test;
    if all passed, first suspect that it did not reproduce the situation
- `spec.md`, `l1.json`, `harness/{module}_harness.py`, `tb_guide.md`: same as when you first wrote the tests

## What to do
1. From `events` and `difference`, figure out in what situation (e.g. one side reset mid-frame, reset after long backpressure, a combination of pause and reset)
   the difference arose. Decide which candidate is right by the SPEC. Do not decide by majority vote or guesswork.
2. If the SPEC defines the output in that situation: add a directed test that reproduces it to `{out}`. Leave existing tests and expected values as they are.
   Write the situation in general form (do not copy cycle numbers; create a situation like "reset mid-frame").
   Make sure a case where the expected output never arrives (stall) is also caught as a failure (`h.drain()` waits until all expected outputs arrive).
3. If the SPEC does not define the behavior: do not change the test; write
   `{{"spec_defined": false, "reason": "which part of the SPEC leaves this situation undefined"}}` to `out/diff_verdict.json`.
4. If you changed the test, fix until `python3 tools/pl.py model {out} l1.json` gives `"ok": true`.

## Rules
- Do not create or modify files outside `out/`.
"""

DIFF_VERDICT = "out/diff_verdict.json"

SPEC_UPDATE = """\
# Task: update the {module} module tests to the revised SPEC

You are the Verifier agent of an RTL generation pipeline. The SPEC was revised (human-approved). Update your test `{out}` to the new SPEC. You cannot see the RTL.

## Inputs
- `{out}`: the current test (based on the previous SPEC; fix this file)
- `spec.md`: the new SPEC, `spec_old.md`: the previous SPEC
- `spec_diff.json`: what changed. `added`, `removed`, `changed` (requirement IDs), `scenarios_added`, `scenarios_changed`, `scenarios_removed`
- `l1.json`, `harness/{module}_harness.py`, `tb_guide.md`: same as when you first wrote the tests

## What to do
1. Fix the expected values and properties of changed requirements per the new SPEC. Add checks for added requirements and remove checks for removed ones.
2. Write added or changed example scenarios (section 8) as directed tests. Functional bugs found in DV come in through these scenarios.
3. Leave checks of unchanged requirements as they are.
4. If there is nothing to fix (the changes are unrelated to this test), do not change the test; write
   `{{"no_change": true, "reason": "..."}}` to `out/diff_verdict.json`.
5. If you changed the test, fix until `python3 tools/pl.py model {out} l1.json` gives `"ok": true`.

## Rules
- Do not create or modify files outside `out/`.
"""


def out_rel(module: str, tb_lang: str = "cocotb") -> str:
    return f"out/test_{module}.sv" if tb_lang == "sv" else f"out/test_{module}.py"


INOUT_NOTE = """
## Bidirectional pads (inout)
An inout port P in `l1.json` is handled in the harness as three ports: the value the test-driven external device outputs, `P_pad_o`, and whether it drives, `P_pad_oe` (inputs),
and the value seen on the pad, `P_pad_val` (output: the block's value if the block drives, 1 via pull-up if nobody drives). The external device drives weakly, so
if it drives simultaneously with the block, the block's value is seen. Use these names for the reference model's inputs and outputs too.
"""

CELLS_NOTE = """
## Provided external submodules (`cells/`)
The `cells/` directory contains RTL files of external submodules (memories, arithmetic units, etc.) instantiated inside the block.
If an external submodule's initial values or read/write behavior affect the outputs, read that file and reflect it in the reference model or expected values.
"""

SV_TASK = """\
# Task: write a self-checking SystemVerilog testbench for the {module} module

You are the Verifier agent of an RTL generation pipeline. You cannot see the RTL. Looking only at the SPEC and the interface (L1), write a SystemVerilog-2012 testbench
to `{out}` that judges whether the RTL follows the SPEC.

## Inputs
- `spec_guide.md`: the SPEC reading guide. It states each section's purpose and binding force. Read it before `spec.md`
- `spec.md`: the SPEC. Requirements in sections 5–7, example scenarios in section 8. Section 10 [LESSON] estimates are also contracts fixed as (required) and must be checked.
  Inputs on `Undefined:` lines get no expected values
- `l1.json`: the frozen L1 (ports, bundles, domains, parameters)

## Rules
- Write `` `timescale 1ns/1ps `` on the first line, name the top-level testbench module `test_{module}`, and instantiate `{module}`.
- For clocked sequential modules, drive inputs and reset on the inactive edge that does not coincide with the active clock edge (e.g. `@(negedge clk)` for a `posedge` domain),
  and check outputs just before the active edge or after `@(posedge clk); #1;`, so there are no simulator race conditions.
- Include all (required) requirements in sections 5–7, the section 8 example scenarios (directed tests), and random stimulus tests.
- If even one mismatch occurs, print `$display("TEST FAILED: [test=%s] [req=%s] [cycle=%0d] expected=%0h got=%0h", ...);` and end immediately with `$finish;`.
- If all checks pass, print `$display("TEST PASSED");` and end with `$finish;`.
- So that the simulation ends even if the design stalls, put a watchdog `$display("TEST FAILED: SIM_TIMEOUT"); $finish;` after ample time in a separate `initial` block.
- Do not use `$fatal`, DPI, external file I/O, or markdown code fences.
- Do not create or modify files other than `{out}`.
"""

SV_REVISE = """\
# Task: fix the expected values of the {module} module SystemVerilog testbench (human-approved)

You are the Verifier agent of an RTL generation pipeline. Your testbench `{out}` produced expected values different from the RTL, and the Arbiter judged, based on the SPEC,
that the test side is wrong. A human approved the fix. Fix `{out}` according to the fix. You cannot see the RTL.

## Inputs
- `{out}`: the current testbench (fix this file)
- `approved.json`: list of approved fixes (`reqs`, `reason`, `proposal`, `first_failure`)
- `spec.md`, `spec_guide.md`, `l1.json`: same as when you first wrote the tests

## What to do
1. Fix the expected values, clock/reset driving timing and scenarios the fixes in `approved.json` point to so they match the SPEC passages.
2. Keep checks unrelated to the fixes as they are, and follow the rules: `$display("TEST PASSED");` on pass, `$display("TEST FAILED: ...");` and `$finish;` on failure.
3. Do not create or modify files other than `{out}`.
"""

SV_SPEC_UPDATE = """\
# Task: update the {module} module SystemVerilog testbench to the revised SPEC

You are the Verifier agent of an RTL generation pipeline. The SPEC was revised (human-approved). Update your testbench `{out}` to the new SPEC. You cannot see the RTL.

## Inputs
- `{out}`: the current testbench (based on the previous SPEC; fix this file)
- `spec.md`: the new SPEC, `spec_old.md`: the previous SPEC
- `spec_diff.json`: list of changed requirements and scenarios
- `l1.json`: the frozen L1

## What to do
1. Fix the expected values of changed requirements and scenarios per the new SPEC.
2. If there is nothing to fix, do not change `{out}`; write `{{"no_change": true, "reason": "..."}}` to `out/diff_verdict.json`.
3. Do not create or modify files outside `out/`.
"""


STUB_DIR = (ROOT / "pipeline" / "emitter" / "stubs").resolve()


def _design_cells(cells: list[Path] | None) -> list[Path]:
    if not cells:
        return []
    out = []
    for c in cells:
        p = Path(c).resolve()
        if p.is_file() and p.parent != STUB_DIR:
            out.append(p)
    return out


def _inout(l1: dict, tb_lang: str = "cocotb") -> str:
    if tb_lang == "sv":
        return ""
    return INOUT_NOTE if any(p.get("dir") == "inout" for p in l1.get("ports", [])) else ""


def make_task(name: str, l1: dict, spec: str | Path, tb_lang: str = "cocotb", cells: list[Path] | None = None) -> Task:
    module = l1["module"]
    out = out_rel(module, tb_lang)
    dcells = _design_cells(cells)
    cell_map = {f"cells/{p.name}": p for p in dcells}
    cnote = CELLS_NOTE if dcells else ""
    if tb_lang == "sv":
        inputs = {"spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "l1.json": json.dumps(l1, ensure_ascii=False, indent=1), **cell_map}
        return Task("verifier", name, SV_TASK.format(module=module, out=out) + cnote, inputs=inputs, tools=False,
                    outputs=[out], write_scope=["out/"])
    inputs = {"spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "l1.json": json.dumps(l1, ensure_ascii=False, indent=1), "tb_guide.md": GUIDE,
              f"harness/{module}_harness.py": harness_source(Module(l1)), **cell_map}
    return Task("verifier", name, TASK.format(module=module, out=out) + _inout(l1, tb_lang) + cnote, inputs=inputs,
                outputs=[out], write_scope=["out/"])


def make_revise_task(name: str, l1: dict, spec: str | Path, test_file: Path, approved: list[dict],
                     tb_lang: str = "cocotb", cells: list[Path] | None = None) -> Task:
    module = l1["module"]
    out = out_rel(module, tb_lang)
    t = make_task(name, l1, spec, tb_lang=tb_lang, cells=cells)
    t.inputs[out] = Path(test_file)
    t.inputs["approved.json"] = json.dumps(approved, ensure_ascii=False, indent=1)
    cnote = CELLS_NOTE if _design_cells(cells) else ""
    tmpl = SV_REVISE if tb_lang == "sv" else REVISE
    t.text = tmpl.format(module=module, out=out) + _inout(l1, tb_lang) + cnote
    return t


def make_augment_task(name: str, l1: dict, spec: str | Path, test_file: Path, diff: dict,
                      tb_lang: str = "cocotb", cells: list[Path] | None = None) -> Task:
    module = l1["module"]
    out = out_rel(module, tb_lang)
    t = make_task(name, l1, spec, tb_lang=tb_lang, cells=cells)
    t.inputs[out] = Path(test_file)
    t.inputs["diff.json"] = json.dumps(diff, ensure_ascii=False, indent=1)
    cnote = CELLS_NOTE if _design_cells(cells) else ""
    t.text = AUGMENT.format(module=module, out=out) + _inout(l1, tb_lang) + cnote
    return t


def make_spec_update_task(name: str, l1: dict, spec: str | Path, old_spec: str | Path, test_file: Path, spec_diff: dict,
                          tb_lang: str = "cocotb", cells: list[Path] | None = None) -> Task:
    module = l1["module"]
    out = out_rel(module, tb_lang)
    t = make_task(name, l1, spec, tb_lang=tb_lang, cells=cells)
    t.inputs[out] = Path(test_file)
    t.inputs["spec_old.md"] = Path(old_spec)
    t.inputs["spec_diff.json"] = json.dumps(spec_diff, ensure_ascii=False, indent=1)
    cnote = CELLS_NOTE if _design_cells(cells) else ""
    tmpl = SV_SPEC_UPDATE if tb_lang == "sv" else SPEC_UPDATE
    t.text = tmpl.format(module=module, out=out) + _inout(l1, tb_lang) + cnote
    return t


def no_change(work: Path) -> str | None:
    """The reason if the Verifier answered that there is nothing for it to fix in a SPEC revision task."""
    try:
        v = json.loads((Path(work) / DIFF_VERDICT).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return str(v.get("reason", "")) if v.get("no_change") is True else None


def check_spec_update(l1: dict, before: str, tb_lang: str = "cocotb", cells: list[Path] | None = None):
    inner = check(l1, before, tb_lang=tb_lang, cells=cells)

    def _check(work: Path) -> list[str]:
        if (reason := no_change(work)) is not None:
            return [] if reason.strip() else ["no reason for no_change=true"]
        return inner(work)
    return _check


def spec_undefined(work: Path) -> str | None:
    """The reason if the Verifier answered in an augment task that it is behavior the SPEC does not define."""
    p = Path(work) / DIFF_VERDICT
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return str(v.get("reason", "")) if v.get("spec_defined") is False else None


def check_augment(l1: dict, before: str, tb_lang: str = "cocotb", cells: list[Path] | None = None):
    """Pass if the tests were augmented (general gate + changed) or it answered with a reason that the SPEC does not define it."""
    inner = check(l1, before, tb_lang=tb_lang, cells=cells)

    def _check(work: Path) -> list[str]:
        if (reason := spec_undefined(work)) is not None:
            return [] if reason.strip() else ["no reason for spec_defined=false"]
        return inner(work)
    return _check


def api_misuse(tree: ast.AST, l1: dict) -> list[str]:
    """Calls passing names not in L1 to the harness API (caught before simulation; running would raise KeyError and become a TB execution error).
    send takes input bundles, set_ready and allow_overwrite output bundles, drive and flag_input lone inputs,
    flag_output lone outputs, and the second argument of add_property is a domain."""
    cfg = harness_config(Module(l1))
    in_b = {b["name"] for b in cfg["bundles"] if not b["dut_drives"]}
    out_b = {b["name"] for b in cfg["bundles"] if b["dut_drives"]}
    ins, outs = set(cfg["inputs"]), {o["name"] for o in cfg["outputs"]}
    single = "handle lone ports with h.drive (input sequence), h.flag_input/h.flag_output (valid flag stream), dut.<port>.value"

    def names(want: set[str], what: str, extra: str = "") -> str:
        return f"{what}: {', '.join(sorted(want)) or 'none'}{extra}"
    rules = {   # method → (argument position, allowed names, description)
        "send": (0, in_b, names(in_b, "input bundles", f". {single}")),
        "set_ready": (0, out_b, names(out_b, "output bundles", f". {single}")),
        "allow_overwrite": (0, out_b, names(out_b, "output bundles")),
        "drive": (0, ins, names(ins, "lone inputs", ". Input bundles use h.send")),
        "flag_input": (1, ins, names(ins, "lone inputs")),
        "flag_output": (1, outs, names(outs, "lone outputs")),
        "add_property": (1, set(cfg["clocks"]), names(set(cfg["clocks"]), "domains")),
    }
    errs = []
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in rules):
            continue
        k, allowed, desc = rules[n.func.attr]
        args = [*n.args[k:k + 1]]
        if n.func.attr in ("flag_input", "flag_output") and len(n.args) > 2 and isinstance(n.args[2], (ast.List, ast.Tuple)):
            args += n.args[2].elts   # data port list
        for a in args:
            if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value not in allowed:
                errs.append(f"line {n.lineno} h.{n.func.attr}({a.value!r}): a name this block does not have ({desc})")
    return errs[:20]


def _sv_stub(l1: dict) -> str:
    """Fake DUT module that drives no output (for the SV testbench compile and verdict gate)."""
    import re
    params = ", ".join(f"parameter {p['name']} = {p['default']}" for p in l1.get("params", []))
    ports = []
    for p in l1.get("ports", []):
        for s in (p["signals"] if "bundle" in p else [p]):
            t = re.sub(r"\b(logic|reg)\b", "wire", s["type"]) if s["dir"] == "inout" else s["type"]
            ports.append(f"{s['dir']} {t} {s['name']}")
    return f"`timescale 1ns/1ps\nmodule {l1['module']} {f'#({params}) ' if params else ''}({', '.join(ports)});\nendmodule\n"


def check(l1: dict, before: str | None = None, tb_lang: str = "cocotb", cells: list[Path] | None = None):
    """before: for a revise task, the test content before fixing (rejected if unchanged)."""
    module = l1["module"]

    if tb_lang == "sv":
        from pipeline.agents import sim_model
        import tempfile

        def _check_sv(work: Path) -> list[str]:
            tb = work / out_rel(module, "sv")
            src = tb.read_text(encoding="utf-8")
            if before is not None and src == before:
                return ["the test did not change (the approved proposals must be reflected)"]
            errs = [f"missing from the testbench: {w}" for w in (sim_model.PASS, sim_model.FAIL, "$finish", "`timescale") if w not in src]
            with tempfile.TemporaryDirectory() as tmp:
                fake = Path(tmp) / "stub.sv"
                fake.write_text(_sv_stub(l1), encoding="utf-8")
                vvp = Path(tmp) / "sim.vvp"
                tb_top = f"test_{module}"
                if err := sim_model._compile([fake, tb], tb_top, vvp):
                    return errs + [f"compile with the fake DUT failed (module name `{tb_top}` or port mismatch): {err}"]
                try:
                    p = subprocess.run(["vvp", str(vvp)], cwd=tmp, capture_output=True, text=True, timeout=sim_model.SIM_TIMEOUT_S)
                    log = p.stdout + p.stderr
                    if p.returncode == 0 and sim_model.PASS in log and sim_model.FAIL not in log:
                        errs.append("a fake DUT that drives no output passes. The output values and changes of the requirements must actually be checked")
                except subprocess.TimeoutExpired:
                    errs.append(f"the fake DUT run did not finish within {sim_model.SIM_TIMEOUT_S} seconds (a watchdog timeout and $finish are needed)")
            return errs
        return _check_sv

    def _check(work: Path) -> list[str]:
        src = (work / out_rel(module)).read_text(encoding="utf-8")
        if before is not None and src == before:
            return ["the test did not change (the approved proposals must be reflected)"]
        try:
            tree = ast.parse(src)
        except SyntaxError as e:
            return [f"syntax error: {e}"]
        tests = [f.name for f in ast.walk(tree) if isinstance(f, ast.AsyncFunctionDef)
                 and any("cocotb.test" in ast.unparse(d) for d in f.decorator_list)]
        errs = [] if len(tests) >= 2 else [f"there must be at least two cocotb tests (now {len(tests)})"]
        errs += api_misuse(tree, l1)
        if not any(isinstance(n, ast.ClassDef) and n.name == "Model" for n in ast.walk(tree)):
            errs.append("there is no Model class")
            return errs
        # the harness import is not needed to run the model alone, so put the harness directory in the path and run
        p = subprocess.run([sys.executable, str(ROOT / "pipeline" / "agents" / "pl.py"), "model", str(work / out_rel(module)),
                            str(work / "l1.json")], capture_output=True, text=True, cwd=work / "harness",
                           env={"PYTHONPATH": str(work / "harness"), "PATH": "/usr/bin:/bin", "PL_NO_LOG": "1"}, timeout=120)
        try:
            res = json.loads(p.stdout)
        except json.JSONDecodeError:
            return errs + [f"running the model alone failed: {(p.stderr or p.stdout)[-500:]}"]
        if not res.get("ok"):
            errs.append(f"exception running the model alone: {res.get('error')}")
        return errs
    return _check
