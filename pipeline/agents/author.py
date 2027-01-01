"""Author agent: receives the frozen L1 and the relevant part of the SPEC and writes L2 and L3 of its module.

What it can see: SPEC, frozen L1, (if there are child modules) child L1, IR guide and general examples. It does not see outputs of other candidates.
What it can write: only `out/<module>.ir.json`.
Exit gate: pass Validator V1~V10, match the frozen L1, use the given fragment language (`lang`). On failure it retries with the errors attached.
The scheduler sets the fragment language per candidate (`sv` or `py`, author.langs in config/roles.json).
"""
from __future__ import annotations

import json
from pathlib import Path

from pipeline.agents.task import ROOT, SPEC_GUIDE, Task
from pipeline.ir.model import Module, frozen_l1
from pipeline.validator.cdc import stated_quote_errors
from pipeline.validator.checks import errors, validate

GUIDE = ROOT / "pipeline" / "agents" / "prompts" / "ir_guide.md"
EXAMPLES = [ROOT / "tests" / "fixtures" / "pkt_parser.ir.json", ROOT / "tests" / "fixtures" / "pkt_rx_top.ir.json"]
PY_EXAMPLES = [ROOT / "tests" / "fixtures" / "py" / "pkt_parser.ir.json", ROOT / "tests" / "fixtures" / "py" / "py_ops.ir.json"]
LANG_NOTE = {
    "sv": "- Fragment language: SystemVerilog. Omit `lang` or set it to `\"sv\"`\n",
    "py": ("- Fragment language: Python. Write `\"lang\": \"py\"` at the IR top level; body and cond follow the \"Python fragments\" section of `guide.md`. "
           "The tool computes `reads` and `writes`, so you need not write them. Examples are in `examples/py/`\n"),
}

TASK = """\
# Task: write the IR of the {module} module

You are the Author agent of an RTL generation pipeline. Given a frozen L1, you write this module's behavior (L2, L3) as IR.

## Core principles (SPEC-First & no web search)
1. **The SPEC is the Single Source of Truth.**
   - Only `spec.md` decides what the correct behavior is.
   - Do not invent behavior not in the SPEC. For undefined behavior, follow the appendix (original specification) or choose the simplest default behavior.
2. **Web search and external reverse engineering are absolutely forbidden (NO WebSearch / NO WebFetch / Zero-Leakage Isolation)**:
   - Never call web search or external network tools such as `search_web`, `WebSearch` or `WebFetch`.
   - Exploring or reading the host file system outside the current working directory (`.`) (parent directory `..`, `/Users/...`, `build/datasets/...`, original/reference RTL files, etc.) is strictly forbidden.
   - Do all design and implementation deductively, based only on the local files provided in the current working directory (`spec.md`, `l1.json`, `guide.md`, etc.).
3. **Unused input ports (preserve the frozen L1)**:
   - Even if an input port defined in the SPEC L1 is functionally unnecessary, do not drop the port.
   - To avoid the Verilator `UNUSEDSIGNAL` lint warning, include `unused_sink = ^unused_port` or a dummy operation in an internal block and keep the L1 interface fully intact.
4. **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints)**:
   - **When the SPEC requirements conflict with the IR schema or static lint rules, always give the SPEC requirements top priority.**
   - If the SPEC requires a dynamic reset value or compound initialization expression that depends on a runtime input signal (e.g. `except_prefix`), do not arbitrarily reduce it to a constant or issue `request_interface_change` on the pretext of schema or lint constraints.
   - Write the dynamic ternary expression (`(except_prefix ? val1 : val2)`) directly in the signal declaration's `reset` field, or implement the SPEC-stated behavior as-is inside the sequential block, so that the SPEC requirement is fully met.

## Inputs
- `l1.json`: the frozen L1 (module, role, params, domains, ports){children}
- `spec_guide.md`: the SPEC reading guide. It states each section's purpose and binding force (contract, constraint, rationale, reference). Read it before `spec.md`
- `spec.md`: the SPEC. Sections 5–7 and 9 are contracts, section 1 and the appendix are context, section 10 is rationale. First check the section 10 [LESSON] (estimated values) and [SPEC review alarm] (intentionally non-standard
  structures) items to learn which parts are estimates and which deliberately differ from standard, then implement sections 5–9. Change neither
- `guide.md`: the IR authoring guide. Read it first
- `examples/`: IR examples of other modules (for format reference)

## What to do
1. Read `spec_guide.md` and `guide.md`.
2. Write the full IR to `{out}` as JSON, containing the L1 unchanged and filling in L2 (types, signals, output port kind/reset) and L3 (blocks, and functions and assertions if needed).
3. Fix until `python3 tools/pl.py validate {out} --l1 l1.json{lib_arg}` gives `"ok": true`.

## Rules
{lang_note}- Do not create or modify files other than `{out}`.
- Do not invent behavior not in the SPEC. For details the SPEC does not define, use what the appendix (original specification) defines; otherwise choose the simpler option.
- Use internal registers, memory arrays and instances named by the SPEC or the appendix (original) with exactly those names.
  The original IP's testbench sometimes reads internal signals via hierarchical paths, so renaming makes even a correct design fail grading.
- The `| condition | output |` table under a section 5 requirement line is part of that requirement. Implement every row.
- Even for a non-standard synchronization latency or extra pipeline/pointer register stage count, if the SPEC (sections 5, 6, 9) requires it, **always keep exactly the register stage count and latency timing the SPEC requires**, even if it differs from standard practice.
- **Follow fine timing and register stage counts:**
  - Strictly follow the latency and timing stated in the SPEC (section 6, TIM-xx).
  - **Edge detection and pulse output pattern:**
    - When the SPEC requires a 1-clock-cycle pulse output:
      - Synchronous registered output: `r_prev <= in; out <= in && !r_prev;` (with non-blocking assignment, `out` is set to 1 at clock edge Tn and held until Tn+1).
      - Do not needlessly delay the input through a 2-stage shift register like `d1 <= in; d2 <= d1; out <= d1 && !d2;`. Adding multi-stage delay to ordinary signals inside a single clock domain (not CDC synchronizer cells `2ff`, `cdc_sync`) misses the testbench's expected 1-cycle timing.
    - If SPEC section 6 (`TIM-xx`) states "synchronized to the clock edge and held for 1 cycle", drive it from a register in a `seq` block, not a `comb` block. Conversely, use `comb` only when it explicitly states "output as a combinational function immediately on input change".
  - **Follow PISO shift register indexing:**
    - When serially outputting $W$-bit parallel data MSB first (`MSB to LSB`), for counter k in [0, W-1] the serial output bit must be sliced as `tmp[(W-1) - k]` (for 8 bits, `tmp[3'd7 - bit_cnt]`). Do not make a 1-bit offset error like `tmp[(W-2) - k]` (`tmp[6 - bit_cnt]`).
  - **Follow natural N-bit counter wrap-around (modulo):**
    - Unless the SPEC or the original explicitly requires a sticky/saturation latch, implement an N-bit counter to wrap naturally to $0$ after $2^N-1$ (`cnt <= cnt + 1`), and do not arbitrarily introduce an `overflowed` register that permanently freezes the output.
  - **Follow default fall-through for unimplemented/disabled branches:**
    - Opcodes turned off by macros etc. must not do an arbitrary pass-through (`result <= a`); write them to take the original architecture's default branch (e.g. `default: result = a & b;`).
{contracts}"""

CONTRACTS = """- `contracts.json`: the contracts, set by the Architect, for connections between this module and sibling modules. Keep `carries` (meaning of the values carried) and
  `timing` (register stage count, ready relation, buffered count) exactly. Sibling modules are written by other Authors from the same contracts.
  The contracts decide how the SPEC's whole-block latency is split between the two modules.
"""


def out_rel(module: str) -> str:
    return f"out/{module}.ir.json"


TOP_LOGIC = """
## This module is the Block Top and holds logic of its own
`l1.json` already has `instances` (keep them exactly, and keep `has_logic`) and may have `connections`. Write the behavior the Block Top itself owns:
`signals`, `blocks`, and the `connections` that join instance ports to those signals (`self.<signal>`). Every instance input must be driven. Registers, signals
and names the SPEC states inside this module are declared here, not in a submodule.
"""


def make_task(name: str, l1: dict, spec: str | Path, children: dict[str, dict] | None = None, lang: str = "sv",
              contracts: list[dict] | None = None) -> Task:
    """contracts: contracts of connections between child modules where this module is one end (`architect.contracts_for`)."""
    module = l1["module"]
    inputs: dict = {"l1.json": json.dumps(l1, ensure_ascii=False, indent=1), "spec.md": Path(spec),
                    "spec_guide.md": SPEC_GUIDE, "guide.md": GUIDE}
    for e in EXAMPLES:
        inputs[f"examples/{e.name}"] = e
    for e in PY_EXAMPLES if lang == "py" else []:
        inputs[f"examples/py/{e.name}"] = e
    for cname, cl1 in (children or {}).items():
        inputs[f"lib/{cname}.ir.json"] = json.dumps(cl1, ensure_ascii=False, indent=1)
    text = TASK.format(module=module, out=out_rel(module),
                       children="\n- `lib/`: L1s of child modules used as instances" if children else "",
                       lib_arg=" --lib lib" if children else "", lang_note=LANG_NOTE[lang],
                       contracts=CONTRACTS if contracts else "")
    if contracts:
        inputs["contracts.json"] = json.dumps({"contracts": contracts}, ensure_ascii=False, indent=1)
    if l1.get("has_logic"):
        text += TOP_LOGIC
    return Task("author", name, text, inputs=inputs, outputs=[out_rel(module)], write_scope=["out/"])


def check(l1: dict, children: dict[str, dict] | None = None, lang: str = "sv", spec_text: str = ""):
    """Exit gate: judged by the repository's Validator (not the copy in the work directory) and the original L1."""
    def _check(work: Path) -> list[str]:
        try:
            raw = json.loads((work / out_rel(l1["module"])).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            return [f"cannot read the IR: {e}"]
        lib = {n: Module(c) for n, c in (children or {}).items()}
        errs = [str(i) for i in errors(validate(Module(raw), lib))] + stated_quote_errors(raw, spec_text)
        mine, frozen = frozen_l1(raw), frozen_l1(l1)
        errs += [f"[frozen] {k}: differs from the frozen L1" for k in frozen if mine.get(k) != frozen.get(k)]
        if l1.get("has_logic"):
            errs += [f"[frozen] {k}: differs from the Architect's Block Top" for k in ("instances", "has_logic") if raw.get(k) != l1.get(k)]
        if raw.get("lang", "sv") != lang:
            errs.append(f'[lang] the fragment language of this candidate is "{lang}" (lang of the IR: "{raw.get("lang", "sv")}")')
        return errs
    return _check
