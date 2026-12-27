"""SpecWriter agent (P11 R5, R6): read the original RTL and the ported IR and write a 10-section SPEC.

What it can see: original RTL and header, ported IR bundle, prebuilt SPEC section 2-4 tables (`tables.md`, made deterministically from L1),
notes left by R1~R4 (`notes.json`: define settings, header constants, removed parameters, review items, differences right after reset), SPEC writing template,
original simulation bundle (`ref/`).
What it can write: only `out/spec.md`.
Tools: `pl.py refsim` (apply given stimulus to the original RTL and view output transactions and cycles), `pl.py spec_gate`.
Exit gate: passes the SPEC check gate, the L1 made from SPEC sections 2-4 equals the L1 of the ported IR (excluding role and allowed ranges), module name in the title.
Fix task (make_revise_task, R6): when a design regenerated from the SPEC only behaved differently from the original and the Arbiter judged it a SPEC omission,
it receives the reduced stimulus and the original and regenerated outputs and fixes the SPEC.
"""
from __future__ import annotations

import json
from pathlib import Path

from pipeline.agents.task import ROOT, Task
from pipeline.importer.spec_tables import interface_diff, roundtrip_diff
from pipeline.spec.check import run as spec_check
from pipeline.spec.l1 import SpecTableError, block_top_l1
from pipeline.spec.parse import load

TEMPLATE = ROOT / "docs" / "spec_template.md"
OUT = "out/spec.md"

TASK = """\
# Task: write the SPEC of the original RTL {top}

You are the SpecWriter agent of an RTL generation pipeline. You write what the original RTL does as a 10-section SPEC.
Other agents rebuild the design from scratch looking only at this SPEC. The rebuilt design must produce the same output order as the original for the same inputs.
So write the behavior observable at the block boundary (ports) completely, so that it can be read only one way.

## Core principles (SPEC-First & completeness)
1. **Write a complete SPEC for SPEC-First**:
   - When writing or revising a SPEC from the original specification or external TB counterexamples (ext_fix), explicitly and completely describe **all corner cases, initial vector formulas at reset time, and default handling rules for undefined opcodes/behavior** in sections 5–7 and 10, so that Author and Repair never need to look at external sources or web search.
2. **Web search and external reverse engineering are absolutely forbidden (NO WebSearch / NO WebFetch / Zero-Leakage Isolation)**:
   - Never call web search or external network tools such as `search_web`, `WebSearch` or `WebFetch`.
   - Exploring or reading the host file system outside the current working directory (`.`) (parent directory `..`, `/Users/...`, `build/datasets/...`, original/reference RTL files, etc.) is strictly forbidden.
   - Write the SPEC referring only to the local files provided in the current working directory (`template.md`, `tables.md`, `source/`, `notes.json`, etc.).
3. **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints)**:
   - **When the SPEC requirements conflict with the IR schema or static lint rules, always specify the SPEC requirements with top priority.**
   - Do not arbitrarily simplify or distort the original specification's dynamic control or special interfaces out of concern for the constraints of downstream tools or the IR schema (e.g. expecting constant resets). Specify the truth the original behavior requires as-is.

## Inputs
- `template.md`: the SPEC authoring template. Follow its format rules (title, section names and order, requirement lines, scenario tables, open questions) exactly
- `tables.md`: the section 2–4 tables. Extracted from the original and confirmed by the user. Insert them as-is **without changing a single character**
- `source/`: the original RTL (a file per module, `headers/`)
- `ir/`: an IR ported 1:1 from the original (confirmed cycle-equivalent to the original). Refer to it if it is easier to read than the original
- `notes.json`: define settings, constants from headers, parameters removed by the fixed configuration, review items from extracting the original, places that differ right after reset in the port
- `ref/`: the original simulation bundle (read by the `refsim` tool)

## Checking against the original (`refsim`)
`python3 tools/pl.py refsim ir/{top}.ir.json --ref ref --stim .refsim/stim1.json` feeds the stimulus you define into the original RTL, and reports for each output bundle
the transactions that went out (field values, cycle after reset release), and for each standalone output such as a status output, the cycles where the value changed and the values (`singles`). Put stimulus files under `.refsim/` (e.g. `.refsim/stim1.json`):
`{{"inputs": {{"<input bundle>": [{{"<field>": value, ...}}, ...]}}, "valid": {{"<input bundle>": [0/1 per cycle]}},
"ready": {{"<output bundle>": [0/1 per cycle]}}, "single": {{"<standalone input port>": [value per cycle]}}, "cycles": N}}`.
Everything except `inputs` may be omitted (omitted means valid=1, ready=1, standalone inputs 0). Fields are written as port names (`s_axis_tdata`) or
names without the bundle name (`tdata`). Behavior you inferred by reading the original, especially **outputs for erroneous inputs, boundary values, frame ends and
backpressure**, must be written only after checking the original's output with this tool. Write output field values (including the data value of erroneous outputs) and latency cycle counts exactly as the original produced them.

## What to do
Write the SPEC to `{out}`. Write the SPEC text in English, even when the inputs are in another language (section names, requirement levels and markers are parsed literally).
- The title is `# {top} SPEC`. Sections 2–4 are `tables.md` as-is.
- Section 1: purpose, scope, out of scope. Record the fixed configuration (parameter values, defines) and removed parameters in the scope.
- Section 5 functional requirements: behavior visible at the ports. Data transformation, ordering, framing, meaning of flags and status outputs, protocol (valid/ready) rules.
- Section 6 timing and performance: the original's latency (how many clocks from input to output), throughput, behavior under backpressure. If the original has a fixed latency, write that value.
- Section 7 exceptions and corner cases: outputs during and right after reset, full/empty, invalid inputs. For each invalid input, check the original's output with `refsim`
  and write that output (field values, end markers like tlast, error flags) as-is. If the original's output is determined by the input, do not write it as `Undefined:`.
- Section 8 scenarios: at least one normal and at least one corner (including erroneous inputs). Tables of inputs and expected outputs. Expected outputs are values obtained from the original with `refsim`.
- Section 9 implementation constraints: constants from headers (names and values), and structures that must be kept (e.g. CDC cell kinds), if any.
- Section 10 open questions: things whose intent cannot be determined from the original.
Then fix until `python3 tools/pl.py spec_gate {out} --tables tables.md --top {top}` gives `"ok": true`.

## Rules
- Do not create or modify files other than `{out}`.
- Do not write the original's internal implementation (register names, state encodings) as requirements. Write only behavior visible at the ports.
- Do not "fix" the original behavior or add features not in the original.
- If there are two or more reset domains (different clocks), write reset as a usage condition: "Assert the resets of all domains together, for at least 4 cycles
  of the slowest clock. Resetting only one domain is not supported (undefined)." Then write how items not yet output at reset are handled, outputs during and after reset
  (a range of what is output within how many cycles), and behavior from the first input accepted after release. If the original RTL or prompt defines a concrete register stage count (e.g. a 2-stage synchronizer), write that stage count and latency as-is in mandatory requirements, and do not arbitrarily reduce or increase pipeline stages. Describe as a range only the latency between clocks with undetermined phase. Do not write in the SPEC the outputs the original produces when only one domain is reset. The R6 comparison also asserts resets together and looks only at outputs after the last
  reset release. When checking with `refsim`, also give reset to all domains together with `"reset": {{"<domain>": [0/1 per cycle]}}`.
"""

REVISE = """\

## Fixing the SPEC (R6)
`spec_prev.md` is the SPEC you wrote earlier. A design rebuilt from this SPEC alone behaved differently from the original, and the judge decided the SPEC
does not define that behavior or can be read two ways. `r6.json` contains the reason for the verdict, the shortest stimulus producing the difference (`stimulus`), and the outputs of the original and the regenerated
design (`ref`, `regen`). Starting from `spec_prev.md`, write to `{out}` the whole SPEC with requirements (or scenarios, timing) added or fixed so that they pin down the original behavior,
and pass `spec_gate` again. Leave sections 2–4 as they are.
Before fixing, run cases similar to the stimulus in `r6.json` (the same error at another position, with preceding/following bytes changed) with `refsim`,
to confirm that the sentence you add matches the original's rule and not just this one case.
"""

REVISE_STIMS = """
`r6_stim/` contains, in `refsim` format as-is, the stimuli of Verifier tests written from the SPEC alone that failed on the original (file names are
`v<Verifier number>_<test name>.json`; failure messages are in `verifier_failures_on_original` of `r6.json`). `reset` is the per-domain reset
per cycle (1 means asserted). Before fixing, run each file with `refsim ... --stim r6_stim/<file>` to see the original's output, and
find which input byte and cycle produced the first output that diverges from the expectation in the failure message. From that input, build a short stimulus
in `.refsim/` to confirm the original's rule, then pin down the SPEC sentence so that the expectation becomes that output.
"""


def make_task(name: str, top: str, tables: str, sources: dict[str, Path], irs: dict[str, dict], notes: dict,
              prev_spec: Path | None = None, r6: dict | None = None, ref_dir: Path | None = None,
              stims: dict[str, Path] | None = None) -> Task:
    """ref_dir: original bundle made by `porter.make_ref_dir` (read by `refsim`). stims: stimuli of Verifier tests that failed on the original."""
    inputs: dict = {"template.md": TEMPLATE, "tables.md": tables, "notes.json": json.dumps(notes, ensure_ascii=False, indent=1)}
    if ref_dir is not None:
        inputs["ref"] = ref_dir
    for rel, p in sources.items():
        inputs[f"source/{rel}"] = p
    for n, ir in irs.items():
        inputs[f"ir/{n}.ir.json"] = json.dumps(ir, ensure_ascii=False, indent=1)
    text = TASK.format(top=top, out=OUT)
    if prev_spec is not None:
        inputs["spec_prev.md"] = prev_spec
        inputs["r6.json"] = json.dumps(r6 or {}, ensure_ascii=False, indent=1)
        text += REVISE.format(out=OUT)
        if stims:
            for n, p in stims.items():
                inputs[f"r6_stim/{n}"] = p
            text += REVISE_STIMS
    return Task("spec_writer", name, text, inputs=inputs, outputs=[OUT], write_scope=["out/", ".refsim/"])


def gate(spec_path: Path, top_l1: dict, allow_domain_refine: bool = False) -> list[str]:
    """SPEC check gate + section 2-4 round trip (or header interface comparison) + title."""
    try:
        spec = load(spec_path)
    except (OSError, UnicodeDecodeError) as e:
        return [f"cannot read the SPEC: {e}"]
    errs = []
    if spec.module != top_l1["module"]:
        errs.append(f"module name in the title is {spec.module!r}, not {top_l1['module']!r}")
    res = spec_check(spec)
    errs += [f"[SPEC check] {i['code']} {i['where']}: {i['message']}" for i in res["issues"] if i["severity"] == "error"]
    try:
        l1, _ = block_top_l1(spec)
    except SpecTableError as e:
        return errs + [f"[sections 2-4] {e}"]
    diff_fn = interface_diff if allow_domain_refine else roundtrip_diff
    errs += [f"[sections 2-4] {d}" for d in diff_fn(top_l1, l1)]
    return errs


def check(top_l1: dict, prev_text: str | None = None, allow_domain_refine: bool = False):
    def _check(work: Path) -> list[str]:
        p = work / OUT
        errs = gate(p, top_l1, allow_domain_refine=allow_domain_refine)
        if prev_text is not None and p.exists() and p.read_text(encoding="utf-8") == prev_text:
            errs.append("the SPEC did not change (add a requirement that settles the R6 difference)")
        return errs
    return _check
