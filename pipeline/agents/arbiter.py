"""Arbiter agent: when the RTL and the reference model (test) differ, judge which one agrees with the SPEC.

What it can see: SPEC, mismatch report (expected and actual values of the first mismatch, trace, related SPEC passages), test files (model and scenarios).
It does not see RTL or IR (the SPEC is the criterion).
What it can write: `out/verdict.json`.
Verdicts: rtl_wrong (RTL goes to Repair), test_wrong (proposed expected value fix, needs human approval), spec_ambiguous (review item, question to the author).
Failures where Repair requested an L1 change are judged too (`repair_claim`). If rtl_wrong then, the L1 change request goes to a person as is.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from pipeline.agents.task import SPEC_GUIDE, Task
from pipeline.spec.parse import load

VERDICTS = {"rtl_wrong", "test_wrong", "spec_ambiguous"}
OUT = "out/verdict.json"

TASK = """\
# Task: judge a mismatch

You are the Arbiter agent of an RTL generation pipeline. In simulation, the RTL's output differed from the reference model's expected value.
Decide which side is right, based on the SPEC. You cannot see the RTL code. The SPEC is the only basis for judgment.

## Core principles (SPEC-First & no web search)
1. **The SPEC is the Single Source of Truth.**
   - The only basis for judgment is `spec.md`.
   - The external testbench is the official grading reference (Ground Truth) and has top priority (Priority 1), but:
     - **External TB passed (`external_tb.ok == true`)**: even if the internal Verifier failed, the RTL already fully satisfies the official external golden standard. So the internal Verifier's test code has an implementation defect, and you **must judge `test_wrong`**.
     - **External TB failed (`external_tb.ok == false`)**:
       - If the cause of failure is the RTL violating a requirement stated in SPEC sections 5–7 or 9, you **must judge `rtl_wrong`**.
       - However, if the cause is **undefined behavior not stated in the SPEC (e.g. undefined opcodes, corner cases, undefined reset vectors) or a mismatch between the SPEC and the external TB**, do not induce an arbitrary patch; judge **`spec_ambiguous`**, or state `SPEC correction (ext_fix) needed due to [SPEC-TB mismatch]` in the proposal, so that the SPEC is revised first.
2. **Web search and external reverse engineering are absolutely forbidden (NO WebSearch / NO WebFetch / Zero-Leakage Isolation)**:
   - Never call web search or external network tools such as `search_web`, `WebSearch` or `WebFetch`.
   - Exploring or reading the host file system outside the current working directory (`.`) (parent directory `..`, `/Users/...`, `build/datasets/...`, original/reference RTL files, etc.) is strictly forbidden.
   - Judge logically, looking only at the local files in the current working directory (`spec.md`, `mismatch.json`, `test.py`, etc.).
3. **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints)**:
   - **When the SPEC requirements conflict with the IR schema or static lint rules, always give the SPEC requirements top priority.**
   - If the RTL or the testbench distorted or omitted a SPEC requirement (e.g. dynamic asynchronous reset, special interfaces) because of schema constraints, strictly judge it as a defect of the side that violated the SPEC.

## Inputs
- `spec_guide.md`: the SPEC reading guide. It states each section's purpose and binding force. Read it before `spec.md`
- `spec.md`: the SPEC. If the sentence you cite as the basis is a section 10 [LESSON] estimate, note in the verdict that it is an "estimate"
- `mismatch.json`: the mismatch report. In `first_failure`, expected is the reference model's expected value and got is the RTL's actual value.
  `fsm_trace` and `fanin.values` are internal values around that point; `spec.clauses` are the related requirements
- `test.py` (or `test.sv`): the reference model and test scenarios (how the expected value was produced)
- If `mismatch.json` has `external_tb`: **the external testbench is the official grading reference (Ground Truth) and has top priority (Priority 1)**.
  - **External TB passed (`external_tb.ok == true`)**: even if the internal Verifier failed, the RTL already fully satisfies the official external golden standard. So the internal Verifier's test code has an implementation defect (e.g. over-constraint, sampling-edge timing errors from not waiting for the falling clock edge, asynchronous reset model synchronization mismatch), and you **must judge `test_wrong`**. Do not try to fix a correct RTL; propose fixing or relaxing the internal testbench, or accepting the external TB pass.
  - **External TB failed (`external_tb.ok == false`)**: regardless of whether the internal Verifier passed or failed, the official grading reference was not met, so in principle **judge `rtl_wrong`**, taking the external TB diagnosis as the primary basis. However, if the cause is undefined behavior not in the SPEC or a SPEC-TB conflict, state `spec_ambiguous` or that SPEC correction is needed.
- If `mismatch.json` has `other_verifiers_passed`: it means **the same RTL candidate passed all testbenches of other independent Verifiers (`other_verifiers_passed`)**.
  In this case the RTL is correct, so first trace the number of clock edges elapsed and the signal driving order in the test to check whether the failed test code has an implementation defect (e.g. a `FallingEdge`/`RisingEdge` inside an input-driving helper
  overlapping with the caller's clock wait so that it compares against a 1-cycle expectation after 2 or more clock edges have passed, reset release timing errors, inputs changing to 0 during `h.drain()` breaking the last-cycle property, arbitrarily assuming 0 for external submodules or undefined initial values).
  If the mismatch arose because the test sent extra edges or built the stimulus/expected values incorrectly, it is `test_wrong`
- If `mismatch.json` has `repair_claim`: Repair claimed this expected value cannot be met without changing the module interface (L1)
  (`reason`). Judge whether the SPEC really requires that expected value. If the test read the SPEC sentence more strictly than written
  (e.g. reading "during reset" as the very cycle reset was asserted), it is test_wrong; if the SPEC clearly requires it, rtl_wrong
- If `mismatch.json` has `repeated_failure`: Repair fixed the RTL several times but the same test still failed for the same reason.
  Look especially at whether the test requires something not in the SPEC or reads it more strictly than the SPEC. If the SPEC requires that expected value, it is rtl_wrong

## What to do
Judge based on SPEC passages and write the JSON below to `{out}`.

{{"verdict": "rtl_wrong | test_wrong | spec_ambiguous", "reqs": ["basis requirement ID"], "reason": "reason for the verdict quoting SPEC sentences (fix rationale)",
  "proposal": "for test_wrong, how to fix the reference model or expected values; for spec_ambiguous, the question for the author and a fix that relaxes the test to accept both interpretations"}}

- rtl_wrong: per the SPEC, the expected value is right and the RTL is wrong
- test_wrong: per the SPEC, the RTL is right and the expected value (reference model or scenario) is wrong. The fix is applied after a human approves it
- spec_ambiguous: the SPEC does not define this case, or both interpretations are possible. Mutually inconsistent requirements within the SPEC also go here.
  Example: requiring an initial value for a register in a reset-less domain (section 2 reset port "none"). Initial statements cannot be used
  and the simulator randomizes initial values, so no RTL can satisfy it (not rtl_wrong)

## Rules
- Do not create or modify files other than `{out}`.
"""


def unknown_citations(cited: list, known: set, spec_text: str) -> list[str]:
    """Cited bases that point nowhere in the SPEC. A section number, a heading of the SPEC or its appendix, and a list of known IDs in one string all point somewhere."""
    headings = {h.strip(" #*`").lower() for h in re.findall(r"^#{2,}\s+(.+)$", spec_text, re.M)} | {"clarifications", "appendix"}

    def found(r: str) -> bool:
        if r in known or re.search(r"(?i)\bsection\s*\d", r):
            return True
        ids = re.findall(r"\b(?:[A-Z]{1,4}(?:-[A-Z]{2,5})?-\d+)\b", r)
        if ids:
            return all(i in known for i in ids)
        low = r.lower()
        return any(len(h) >= 6 and h in low for h in headings)

    return [f"requirement not in the SPEC: {r}" for r in cited if not found(str(r))]


def make_task(name: str, spec: str | Path, mismatch: dict, test_file: Path) -> Task:
    inputs = {"spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "mismatch.json": json.dumps(mismatch, ensure_ascii=False, indent=1), "test.py": test_file}
    if Path(test_file).suffix == ".sv":
        inputs["test.sv"] = test_file
    return Task("arbiter", name, TASK.format(out=OUT), inputs=inputs, tools=False, outputs=[OUT])


def check(spec: str | Path):
    sp = load(spec)
    text = Path(spec).read_text(encoding="utf-8")
    known = {r.id for r in sp.requirements} | {s["id"] for s in sp.scenarios}

    def _check(work: Path) -> list[str]:
        try:
            v = json.loads((work / OUT).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            return [f"cannot read the verdict: {e}"]
        errs = []
        if v.get("verdict") not in VERDICTS:
            errs.append(f"verdict must be one of {sorted(VERDICTS)}")
        reqs = v.get("reqs") or []
        if not reqs:
            errs.append("there are no basis requirements (reqs)")
        errs += unknown_citations(reqs, known, text)
        if not str(v.get("reason", "")).strip():
            errs.append("there is no reason for the verdict")
        if v.get("verdict") in ("test_wrong", "spec_ambiguous") and not str(v.get("proposal", "")).strip():
            errs.append("test_wrong and spec_ambiguous need a proposal (fix or question)")
        return errs
    return _check


# ---------------------------------------------------------------- SPEC or code, under the external TB
JUDGE_VERDICTS = {"spec_wrong", "code_wrong", "structure_wrong", "undetermined"}
JUDGE_OUT = "out/judgment.json"

JUDGE_TASK = """\
# Task: judge whether the SPEC or the code is wrong

You are the Arbiter agent of an RTL generation pipeline. The design failed grading by an external testbench, and Repair asks for a SPEC change instead of fixing the code.
The testbench is final and is not shown; `failure.json` says which part failed. Do not judge the testbench. Decide which side must change.

## Inputs
- `spec_guide.md`: the SPEC reading guide
- `spec.md`: the SPEC. Its appendix is the original prompt
- `ir.json`: the current code
- `failure.json`: the failure report
- `claim.txt`: Repair's reason for asking for a SPEC change{block}

## Verdicts
- `spec_wrong`: a SPEC sentence contradicts the prompt, or leaves open something the prompt settles. Quote the prompt sentence and name the requirements.
- `code_wrong`: the SPEC and the prompt already give the expected behavior and the code does not do it. Name the requirements and say what to change.
- `structure_wrong`: the SPEC is right, but the module split, a port list of a child module or the wiring between modules prevents the behavior,
  so no change inside `ir.json` can fix it. Say what the structure must change.
- `undetermined`: the prompt does not settle it. List the SPEC assumptions not supported by the prompt, the most likely wrong first
  (timing such as latency and register stage counts included).

Check Repair's claim against the prompt rather than accepting it.
A failure report may be partial or mislabelled: the input or cycle it names need not be the one that produced the expected value (designs have latency, and testbench messages are hand written). Before concluding that the expected value contradicts the SPEC, derive it from the SPEC for the neighbouring inputs and cycles as well. `external_tb.trace` in `failure.json`, if present, lists the values at the design's own ports around the failure.

Write `{out}`:
{{"verdict": "spec_wrong | code_wrong | structure_wrong | undetermined", "reqs": ["requirement ID or section N"], "reason": "why, citing the failing value or cycle",
  "prompt_quote": "for spec_wrong", "fix": "for code_wrong and structure_wrong", "assumptions": ["for undetermined"]}}
"""


JUDGE_BLOCK = """
- `block.json`: `ir.json` is one module inside Block Top `{top}`. This holds the Block Top's instances and connections, the other modules' L1s and the contracts
  between modules. The failure is observed at the Block Top's ports, so judge the whole structure, not only this module"""


def make_judge_task(name: str, spec: str | Path, ir: dict, failure: dict, claim: str, block: dict | None = None) -> Task:
    inputs = {"spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "ir.json": json.dumps(ir, ensure_ascii=False, indent=1),
              "failure.json": json.dumps(failure, ensure_ascii=False, indent=1), "claim.txt": claim}
    if block:
        inputs["block.json"] = json.dumps(block, ensure_ascii=False, indent=1)
    text = JUDGE_TASK.format(out=JUDGE_OUT, block=JUDGE_BLOCK.format(top=block["top"]) if block else "")
    return Task("arbiter", name, text, inputs=inputs, tools=False, outputs=[JUDGE_OUT])


def check_judge(spec: str | Path):
    sp = load(spec)
    text = Path(spec).read_text(encoding="utf-8")
    known = {r.id for r in sp.requirements} | {x["id"] for x in sp.scenarios + sp.questions}

    def _check(work: Path) -> list[str]:
        try:
            v = json.loads((work / JUDGE_OUT).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            return [f"cannot read the judgment: {e}"]
        verdict = v.get("verdict") if isinstance(v, dict) else None
        if verdict not in JUDGE_VERDICTS:
            return [f"verdict must be one of {sorted(JUDGE_VERDICTS)}"]
        need = {"spec_wrong": ("reqs", "reason", "prompt_quote"), "code_wrong": ("reqs", "reason", "fix"),
                "structure_wrong": ("reason", "fix"), "undetermined": ("reason", "assumptions")}
        errs = [f"{verdict} needs {k}" for k in need[verdict] if not v.get(k)]
        errs += unknown_citations(v.get("reqs") or [], known, text)
        return errs
    return _check


# ---------------------------------------------------------------- P11 R6
R6_VERDICTS = {"spec_gap", "regen_defect"}

R6_TASK = """\
# Task: judge SPEC fidelity (P11 R6)

You are the Arbiter agent of an RTL generation pipeline. A SPEC was written from the original RTL, and the design was rebuilt from that SPEC alone.
Under the same stimulus, the output order of the original and the rebuilt design (regeneration) differed. Decide, based on the SPEC, which side is at fault.
The original is the reference (the original behavior is the intended behavior).

## Inputs
- `spec_guide.md`: the SPEC reading guide. It states each section's purpose and binding force. Read it before `spec.md`
- `spec.md`: the SPEC. If the sentence you cite as the basis is a section 10 [LESSON] estimate, note in the verdict that it is an "estimate"
- `r6.json`: `stimulus` (the shortest stimulus producing the difference, in event time order), `difference` (the first difference: stream, index, transactions of the original (a) and
  the regeneration (b)), `ref`/`regen` (the leading transactions of each output stream), `inputs_accepted` (number of inputs accepted)

## What to do
Write the JSON below to `{out}`.

{{"verdict": "spec_gap | regen_defect", "reqs": ["basis requirement ID"], "reason": "reason for the verdict quoting SPEC sentences",
  "proposal": "for spec_gap, the sentence to add to or change in the SPEC (so it pins down the original behavior)"}}

- spec_gap: the SPEC does not define this behavior or can be read two ways. The regenerated design did not violate the SPEC
- regen_defect: the SPEC clearly defines the original behavior but the regenerated design violated it (that requirement in `reqs`)

## Rules
- Do not create or modify files other than `{out}`.
"""


def make_r6_task(name: str, spec: str | Path, r6: dict) -> Task:
    inputs = {"spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "r6.json": json.dumps(r6, ensure_ascii=False, indent=1)}
    return Task("arbiter", name, R6_TASK.format(out=OUT), inputs=inputs, tools=False, outputs=[OUT])


def check_r6(spec: str | Path):
    known = {r.id for r in load(spec).requirements}
    text = Path(spec).read_text(encoding="utf-8")

    def _check(work: Path) -> list[str]:
        try:
            v = json.loads((work / OUT).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            return [f"cannot read the verdict: {e}"]
        errs = []
        if v.get("verdict") not in R6_VERDICTS:
            errs.append(f"verdict must be one of {sorted(R6_VERDICTS)}")
        reqs = v.get("reqs") or []
        if v.get("verdict") == "regen_defect" and not reqs:
            errs.append("regen_defect needs basis requirements (reqs)")
        errs += unknown_citations(reqs, known, text)
        if not str(v.get("reason", "")).strip():
            errs.append("there is no reason for the verdict")
        if v.get("verdict") == "spec_gap" and not str(v.get("proposal", "")).strip():
            errs.append("spec_gap needs a SPEC fix proposal")
        return errs
    return _check
