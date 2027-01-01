"""Repair agent: looks at the failure report and produces a patch list that fixes its candidate's IR.

What it can see: SPEC, the IR of its candidate, the failure report (classification, mismatch report), earlier patch history.
With several child modules it also sees the Block Top instances and connections and sibling L1 (`block.json`).
If Repairs passed the cause to each other and the lead designated this module as the place to fix (`lead.json`), sibling modules cannot be named.
What it can write: `out/patches.json`. It does not edit IR directly. It cannot see or edit tests and models.
Exit gate: the patch tool does not reject (write scope, freeze scope, waiver) and the applied result passes the Validator.
"""
from __future__ import annotations

import json
from pathlib import Path

from pipeline.agents.task import ROOT, SPEC_GUIDE, Task
from pipeline.ir.model import Module
from pipeline.patch.apply import apply
from pipeline.validator.cdc import stated_quote_errors
from pipeline.validator.checks import errors, validate

GUIDE = ROOT / "pipeline" / "agents" / "prompts" / "ir_guide.md"
OUT = "out/patches.json"

TASK = """\
# Task: fix the failures of the {module} module

You are the Repair agent of an RTL generation pipeline. You write a list of patches that fix an IR that failed verification.

## Core principles (SPEC-First & no web search)
1. **The SPEC is the Single Source of Truth.**
   - Only `spec.md` decides what the correct behavior is.
   - When a mismatch occurs in the external testbench or internal verification, modify the IR only if the RTL violated a requirement stated in `spec.md`.
   - If the cause of failure is undefined behavior not stated in `spec.md` (e.g. undefined opcodes, corner cases, vector formulas at reset time), or the SPEC requirements and the external TB's expected values conflict, **never write an arbitrary makeshift patch**.
   - In that case, always write `[{{"op": "request_interface_change", "reason": "[SPEC-TB mismatch] ..."}}]` to `{out}` . It is then judged whether the SPEC or the code is wrong; the SPEC is revised only through that route.
2. **Web search and external reverse engineering are absolutely forbidden (NO WebSearch / NO WebFetch / Zero-Leakage Isolation)**:
   - Never call web search or external network tools such as `search_web`, `WebSearch` or `WebFetch`.
   - Exploring or reading the host file system outside the current working directory (`.`) (parent directory `..`, `/Users/...`, `build/datasets/...`, original/reference RTL files, etc.) is strictly forbidden.
   - Do all analysis and repair deductively, based only on the local files provided in the current working directory (`spec.md`, `ir.json`, `failure.json`, `guide.md`, etc.).
3. **Unused input ports (preserve the frozen L1)**:
   - If an unused input port declared in the SPEC but not used by internal logic (e.g. `genpc_stop_prefetch`) causes a Verilator `UNUSEDSIGNAL` lint warning, do not issue a `request_interface_change` to delete the port (that violates the frozen L1).
   - Instead, add a dummy bit operation in an internal block, such as `unused_sink = ^unused_port` or `unused_sink = unused_port[0] ^ unused_port[1]`, to clear the lint warning and keep the L1 interface intact.
4. **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints)**:
   - **When the SPEC requirements conflict with the IR schema or static lint rules, always give the SPEC requirements top priority.**
   - If the SPEC requires a dynamic reset value or compound initialization expression that depends on a runtime input signal (e.g. `except_prefix`), do not arbitrarily reduce it to a constant or issue `request_interface_change` on the pretext of schema or lint constraints.
   - Write the dynamic ternary expression (`(except_prefix ? val1 : val2)`) directly in the signal declaration's `reset` field, or implement the SPEC-stated behavior as-is inside the sequential block, so that the SPEC requirement is fully met.
   - Never issue `request_interface_change` (or `[SPEC-TB mismatch]`) for E1 lint-only warnings/errors (e.g., `CASEX`, `WIDTHTRUNC`, `WIDTH`, `UNUSEDSIGNAL`) when no testbench failed; fix the lint issue directly in the IR.

## Inputs
- `ir.json`: the current IR
- `failure.json`: the failure report. `classified` gives the failure type and target node; `report` gives the first mismatch (expected and actual values),
  the FSM states around it, the fan-in nodes of the mismatched output with their signal values, and the relevant SPEC passages.
  If `arbiter_verdict` is present, it is the **fix rationale** (`reason`, `reqs`, `proposal`) the Arbiter decided based on the SPEC.
  If a `classified` entry has `external_tb`, grading by the external testbench failed. The testbench is not shown: `external_tb.diagnosis` says which part failed,
  and `spec_gaps` lists behaviors the SPEC does not define. Fix the code where it violates the SPEC. If the failing input falls under undefined behavior, or the
  SPEC-defined behavior differs from the expected value, do not patch: write `[{{"op": "request_interface_change", "reason": "[SPEC-TB mismatch] ..."}}]` to `{out}`.
  A failure report may be partial or mislabelled: the input or cycle it names need not be the one that produced the expected value (designs have latency, and testbench messages are hand written). Before concluding that the expected value contradicts the SPEC, derive it from the SPEC for the neighbouring inputs and cycles as well. If `trace` is present, it lists the values at your design's own ports around the failure; use it to find which input the failing value belongs to.
  If `judgment` is present, the SPEC was judged right and the code wrong: fix the code as `judgment.fix` says.
- `history.json`: previously applied patches (do not repeat the same patch)
- `spec_guide.md`: the SPEC reading guide. It states each section's purpose and binding force. Read it before `spec.md`
- `spec.md`: the SPEC. The SPEC decides what the correct behavior is. If the requirement at the failure point is a section 10 [LESSON] estimate (a value the SpecWriter set because the original
  did not state it), do not fix the IR to match the TB; hand it to SPEC correction with `request_interface_change` (reason `[SPEC-TB mismatch] ...`)
- `guide.md`: the IR authoring guide. If the IR's `lang` is `py`, body and cond are Python fragments (the guide's "Python fragments" section).
  If a failure message contains "Python fragment line N", line N of that fragment is the error location in the emitted RTL

## What to do
1. Compare the failure in `failure.json` (and the fix rationale in `arbiter_verdict`) with the SPEC to find the cause node. Look among the fan-in nodes.
   If `arbiter_verdict` is present, the Arbiter has already decided that the RTL side, not the test, must be fixed, so always reflect its fix rationale (`reason`) when modifying the IR.
2. Write the list of fixing patches to `{out}` as a JSON array (an empty array `[]` is not allowed). One patch has one of the forms below.
   - `{{"op": "set", "target": "blocks/<id>", "field": "body", "value": "..."}}`
   - `{{"op": "set", "target": "blocks/<id>/transitions/<id>", "field": "cond", "value": "..."}}`
   - `{{"op": "add", "target": "signals", "value": {{...}}}}`, `{{"op": "remove", "target": "signals/<name>"}}`
   - `{{"op": "set", "target": "functions/<name>", "field": "body", "value": "..."}}`, `{{"op": "set", "target": "assertions/<id>", "field": "expr", "value": "..."}}`
3. Fix until `python3 tools/pl.py patch ir.json {out}` gives `"ok": true`. This tool only tries applying the patches and checks them.

## Rules
- You can fix types, signals, blocks, functions, assertions and connections. You cannot fix L1 (ports, params, domains) or instances.
- If the failure is an IR SVA (`assertions/<id>`), the RTL violated that property. First compare with the SPEC to see whether the property is right; if it is, fix the behavior blocks,
  and if the property differs from the SPEC, fix the property. Do not delete or weaken properties to make tests pass.
  If you judge that L1 must change, write `[{{"op": "request_interface_change", "reason": "..."}}]` to `{out}` instead of patches.
- Do not add lint waivers or comments that disable checks.
- **Fixing timing and latency mismatches:**
  - If the failure report shows the output coming **1 cycle late** compared to the expectation: check whether intermediate shift registers (e.g. `d1`, `d2`) needlessly accumulate 2 or more stages, and reduce the stage count so the output is registered directly at the input sampling edge.
  - If the output comes **1 cycle early** or disappears as a glitch before the clock edge: check whether it is output directly from combinational logic, and switch to sequential logic (`seq`) registered on the clock edge.
- **Fixing PISO slicing, counter wrap and unimplemented-branch errors:**
  - If PISO serial output is shifted by 1 bit: check whether the bit counter slice index was written as `tmp[(W-2) - k]` instead of `tmp[(W-1) - k]` and fix it.
  - If a counter stops after some value or the output is frozen at 0: remove the artificial `overflowed` saturation latch and fix it to wrap naturally (`cnt + 1`).
  - If a mismatch occurs on a disabled opcode: replace the arbitrary pass-through (`result = a`) with the original default branch (e.g. `result = a & b;`).
- Do not create or modify files other than `{out}`.
{block}"""

BLOCK = """
## Sibling modules
This module is verified inside Block Top `{top}` together with sibling modules {siblings}. Mismatches are observed at the Block Top's outputs.
`block.json` contains the Block Top's instances and connections, the sibling modules' L1s, and the inter-module contracts set by the Architect (`contracts`: meaning of the values carried,
register stage counts and ready relations). Sibling modules also follow the contracts, so do not change the contracts when fixing this module. If the failure came from the side that violated
a contract, name that module. The fan-in in the failure report extends up to the instance driving the Block Top output.
If you judge that the cause lies not in this module but in a sibling module, instead of patches write
`[{{"op": "suspect_module", "module": "<sibling module name>", "reason": "..."}}]` to `{out}`.
"""

PARENT = """
## Block Top
This module is instantiated inside Block Top `{top}`, and mismatches are observed at the Block Top's ports. `block.json` contains the Block Top's instances
and connections. If the cause is in that structure (a port of this module or the Block Top wiring), no patch here can fix it: use `request_interface_change`
and say what the structure must change.
"""

LEAD = """
## Lead assignment
The sibling modules' Repairs passed the cause of this failure back and forth, so the Design-lead decided: the cause is fixed in this module (`{module}`).
`lead.json` contains that decision (notes, how it was passed back and forth). You cannot use `suspect_module`. Assume the sibling modules' behavior does not change,
and change this module's behavior so the Block Top outputs satisfy the SPEC. If that is impossible with this module's L1, use `request_interface_change`.
"""


def make_task(name: str, ir: dict, spec: str | Path, failure: dict, history: list[dict], block: dict | None = None,
              lead: dict | None = None) -> Task:
    """block: for several child modules {"top": name, "instances", "connections", "siblings": {name: L1}, "contracts": [...]}.
    lead: the lead's decision designating this module as the place to fix {"id", "note", "chain", "claims"}."""
    inputs = {"ir.json": json.dumps(ir, ensure_ascii=False, indent=1), "spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "guide.md": GUIDE,
              "failure.json": json.dumps(failure, ensure_ascii=False, indent=1),
              "history.json": json.dumps(history, ensure_ascii=False, indent=1)}
    extra = ""
    if block and not block["siblings"]:
        inputs["block.json"] = json.dumps(block, ensure_ascii=False, indent=1)
        extra = PARENT.format(top=block["top"])
    elif block:
        inputs["block.json"] = json.dumps(block, ensure_ascii=False, indent=1)
        extra = BLOCK.format(top=block["top"], siblings=", ".join(f"`{n}`" for n in block["siblings"]), out=OUT)
    if ir.get("has_logic"):
        extra += "\n`ir.json` is the Block Top itself, which holds logic of its own: its signals, blocks and connections can be fixed, its instances cannot. `lib/` has the instantiated modules.\n"
    if lead:
        inputs["lead.json"] = json.dumps(lead, ensure_ascii=False, indent=1)
        extra += LEAD.format(module=ir["module"])
    return Task("repair", name, TASK.format(module=ir["module"], out=OUT, block=extra), inputs=inputs, outputs=[OUT])


def interface_change(patches: object) -> str | None:
    """The reason if Repair requested an L1 change. The scheduler escalates to the Architect."""
    if isinstance(patches, list) and patches and all(isinstance(p, dict) for p in patches):
        req = [p for p in patches if p.get("op") == "request_interface_change"]
        if req:
            return str(req[0].get("reason", ""))
    return None


def suspect(patches: object) -> tuple[str, str] | None:
    """(module, reason) if Repair named a sibling module as the cause. The scheduler passes it to that module's Repair."""
    if isinstance(patches, list) and patches and all(isinstance(p, dict) for p in patches):
        req = [p for p in patches if p.get("op") == "suspect_module"]
        if req:
            return str(req[0].get("module", "")), str(req[0].get("reason", ""))
    return None


def check(ir: dict, library: dict[str, Module] | None = None, siblings: set[str] | None = None, pinned: bool = False,
          spec_text: str = ""):
    """pinned: the lead designated this module as the place to fix. Naming sibling modules is not accepted."""
    def _check(work: Path) -> list[str]:
        try:
            patches = json.loads((work / OUT).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            return [f"cannot read the patch list: {e}"]
        if isinstance(patches, list) and len(patches) == 0:
            return ["the patch list is empty: reflect the fix reason of failure.json and arbiter_verdict and write at least one patch, or use suspect_module / request_interface_change"]
        if interface_change(patches) is not None:
            return []
        if (sus := suspect(patches)) is not None:
            if pinned:
                return [f"the lead named this module as the place to fix: suspect_module({sus[0]}) cannot be used (patch or request_interface_change)"]
            return [] if siblings and sus[0] in siblings else [f"not a sibling module: {sus[0]} (siblings: {sorted(siblings or [])})"]
        res = apply(ir, patches)
        if not res.ok:
            return [f"patch rejected: {r['reason']}" for r in res.rejected]
        return [str(i) for i in errors(validate(Module(res.ir), library or {}))] + stated_quote_errors(res.ir, spec_text)
    return _check
