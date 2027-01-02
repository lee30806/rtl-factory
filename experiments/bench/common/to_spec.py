"""Benchmark input converter (BENCHMARK_PLAN section 4.2): module header SV + natural-language prompt → L1 extraction → tables of sections 2-4 → 10-section spec.md."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pyslang

from experiments.bench.common.schema import BenchItem
from pipeline.spec import ko_input
from pipeline.agents import roles as roles_mod, spec_writer
from pipeline.agents.task import PROVIDED_NOTE, ROOT, Task, TaskResult, provided_files, run_task
from pipeline.importer import r1 as r1_mod, r2 as r2_mod, spec_tables
from pipeline.importer.sources import Design, Inputs

TEMPLATE = ROOT / "docs" / "spec_template.md"
OUT = "out/spec.md"

# a bus clock with one leading letter (pclk, hclk, aclk) also counts as a clock name. Used only for 1-bit input ports
CLK_RE = re.compile(r"(?:^[a-z]?|_|w|r)(clk|clock)(?:$|_|\d|[a-z])", re.I)
# a name ending like this is a control signal even with "clk" in it (clk_gate_en, baud_clk_tick): a clock only with usage evidence
CTRL_SUFFIX_RE = re.compile(r"_(en|enable|tick|strobe|sel|valid|gate|req|ack|done)(_[nio])?$", re.I)
# a bus reset with one leading letter (presetn, hresetn) counts only when it ends in n (to tell it apart from value load signals such as preset)
RST_RE = re.compile(r"(?:^|_|w|r|a|b|n)(a?rst_?n?|a?reset_?n?|clr|clear)(?:$|_|\d)|^[a-z](?:rst|reset)_?n$", re.I)


_SENS_RE = re.compile(r"\balways(?:_ff|_latch)?\s*@\s*\(([^)]*)\)")
_EDGE_RE = re.compile(r"\b(posedge|negedge)\s+([A-Za-z_]\w*)")
_ANNOT_CLK = re.compile(r"//\s*@clock\s+([A-Za-z_]\w*)(?:\s+(posedge|negedge))?", re.I)
_ANNOT_RST = re.compile(r"//\s*@reset\s+([A-Za-z_]\w*)((?:\s+[\w-]+)*)", re.I)


def _strip_md(text: str) -> str:
    """Remove only Markdown emphasis and inline code marks (`*`, `` ` ``) and keep identifier underscores (`_`)."""
    return re.sub(r"[*`]+", "", text)


def clock_reset_evidence(ports: list[str], prompt_text: str, code_texts: list[str] = (), header_raw: str = "") -> dict:
    """Find clocks and resets by how they are used, not by name.
    - With finished RTL code (`code_texts`): extract by regex from the sensitivity lists (`always @(posedge X or negedge Y)`) and the first if condition.
    - Without finished RTL code: extract from header comments (`// @clock`, `// @reset`) and the port description structure of the prompt and documents (`port_line`, `port_doc_blocks`).
    The reference RTL and testbench are not looked at. ports are the 1-bit input ports.
    → {"clocks": {port: "pos"|"neg"}, "resets": {port: {"active": "low"|"high"|None, "async": bool|None}}, "why": {port: evidence}}"""
    clocks: dict[str, str] = {}
    resets: dict[str, dict] = {}
    why: dict[str, str] = {}
    pset = set(ports)
    for m in _ANNOT_CLK.finditer(header_raw):
        if m.group(1) in pset:
            clocks[m.group(1)] = "neg" if (m.group(2) or "").lower() == "negedge" else "pos"
            why[m.group(1)] = "header comment @clock"
    for m in _ANNOT_RST.finditer(header_raw):
        if m.group(1) in pset and m.group(1) not in clocks:
            words = m.group(2).lower()
            resets[m.group(1)] = {"active": "low" if "low" in words else ("high" if "high" in words else None),
                                  "async": True if "async" in words else (False if "sync" in words else None)}
            why[m.group(1)] = "header comment @reset"
    # the sensitivity list regex applies only to finished RTL code (code_texts) (example phrases in a natural-language prompt are not code)
    for text in code_texts:
        text = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))
        for m in _SENS_RE.finditer(text):
            # clock and reset are told apart with the whole sensitivity list, and the result is used only for signals with the same name as a top port
            # (a cell's clock name may differ from the top while only the reset name matches: clk + rst_n of an e203 cell)
            edges = _EDGE_RE.findall(m.group(1))
            if not any(n in pset for _, n in edges):
                continue
            cond = re.match(r"\s*(?:begin\b\s*(?::\s*\w+)?)?\s*if\s*\(\s*(!|~)?\s*([A-Za-z_]\w*)", text[m.end():m.end() + 400])
            if len(edges) > 1 and not (cond and cond.group(2) in {n for _, n in edges}):
                continue
            rst = cond.group(2) if cond and len(edges) > 1 else None
            for e, n in edges:
                if n not in pset:
                    continue
                if n == rst:
                    if n not in resets:
                        resets[n] = {"active": "low" if e == "negedge" else "high", "async": True}
                        why.setdefault(n, "sensitivity list: asynchronous reset")
                elif n not in resets:
                    clocks.setdefault(n, "neg" if e == "negedge" else "pos")
                    why.setdefault(n, "sensitivity list: edge")
            if cond and not rst and len(edges) == 1 and cond.group(2) in pset and cond.group(2) not in clocks \
                    and re.search(r"rst|reset|clr|clear", cond.group(2), re.I) and cond.group(2) not in resets:
                resets[cond.group(2)] = {"active": "low" if cond.group(1) else "high", "async": False}
                why[cond.group(2)] = "clock block first condition: synchronous reset"
    for n in ports:   # "every rising edge of the `X` clock" says X clocks something, whatever its name
        m = re.search(rf"\b(rising|positive|falling|negative)\s+edge\s+of\s+(?:the\s+)?[`*]*{re.escape(n)}\b[`*]*\s+clock\b", prompt_text, re.I)
        if m and n not in clocks and n not in resets:
            clocks[n] = "neg" if m.group(1).lower() in ("falling", "negative") else "pos"
            why[n] = "edge of the clock named in the text"
    for n in ports:
        ln = port_line(prompt_text, n).lower()
        if not ln or n in clocks or n in resets:
            continue
        # only when the first clause of the description says this port is a clock or reset ("System clock.", "Asynchronous active-low reset.").
        # clock or reset appearing somewhere in the sentence (SCL clock line, value after reset) is not evidence
        head = re.split(r"[.,;:(]", ln, maxsplit=1)[0].strip()
        head_words = head.split()
        if len(head_words) <= 6 and head_words and re.fullmatch(r"clock|clk", head_words[-1]) \
                and not re.search(r"enable|gate|gating|count|divid|select|line|pad|output|domain", head):
            clocks[n] = "neg" if re.search(r"falling|negative", ln) else "pos"
            why[n] = "port description line"
        elif len(head_words) <= 6 and head_words and re.fullmatch(r"reset|clear", head_words[-1]):
            a, s = port_reset_traits(prompt_text, n)
            resets[n] = {"active": a, "async": s}
            why[n] = "port description line"
    return {"clocks": clocks, "resets": resets, "why": why}


def port_line(prompt_text: str, port: str) -> str:
    """Port description line of the prompt (`    nReset: Asynchronous active-low reset.`, `- RST (input): ...`, `- `wb_rst_i`: ...`). "" if none."""
    p = re.escape(port)
    m = re.search(
        rf"^[ \t]*(?:[-*+]|\d+\.)?[ \t]*(?:(?:input|output|inout)\s+)?(?:reg\s+|wire\s+)?[*`]*{p}[*`]*"
        rf"(?:\s*\((?:input|output|inout)[^)]*\))?(?:\s*\[[^\]]*\])?\s*:\s*(.+)$",
        prompt_text,
        re.M | re.I,
    )
    return _strip_md(m.group(1)).strip() if m else ""


def port_doc_blocks(prompt_text: str, port: str) -> list[str]:
    """Extract the structured passages of natural-language documents and Markdown that describe a given port (port description lines, Markdown table rows, port heading or bold blocks)."""
    p = re.escape(port)
    out: list[str] = []
    if ln := port_line(prompt_text, port):
        out.append(ln)
    for m in re.finditer(rf"^[ \t]*[-*+][ \t]*[*`]*(?:reset|clock)(?:\s+signal)?[*`]*\s*:\s*[*`]*{p}[*`]*\b([^\n]*)$", prompt_text, re.M | re.I):
        out.append(_strip_md(m.group(1)).strip())
    for m in re.finditer(rf"^\s*\|(?:[^|\n]*\|)*?\s*[*`]*{p}[*`]*\s*\|[^\n]*$", prompt_text, re.M):
        out.append(_strip_md(m.group(0)).strip())
    for m in re.finditer(
        rf"^\s*\*\*[^\n*]*\b{p}\b[^\n*]*\*\*:?[ \t]*\n((?:[ \t]*\n|[ \t]*[-*+][^\n]+\n)+)",
        prompt_text,
        re.M,
    ):
        out.append(_strip_md(m.group(0)).strip())
    for m in re.finditer(rf"^\s*\*\*[^\n*]*\breset\s+condition\b[^\n*]*\b{p}\b[^\n*]*\*\*:?", prompt_text, re.M | re.I):
        out.append(_strip_md(m.group(0)).strip())
    for m in re.finditer(
        rf"^#{{2,4}}[ \t]*(?:reset|clock)\b[^\n]*\n+((?:[ \t]*\n|[ \t]*[-*+][^\n]+\n)+)",
        prompt_text,
        re.M | re.I,
    ):
        blk = _strip_md(m.group(0)).strip()
        if re.search(rf"\b{p}\b", blk):
            out.append(blk)
    return out


def _parse_reset_traits_text(text: str, port: str = "") -> tuple[str | None, bool | None]:
    t = _strip_md(text).lower()
    p = re.escape(port.lower()) if port else r"\w+"
    low = bool(re.search(
        rf"active[- ]low|low[- ]active|active\s+level\s*:\s*low|asserted\s+low|reset\s+condition\s*\([^)]*\b{p}\s+low\b"
        rf"|\bwhen\s+{p}\s+is\s+(?:asserted\s+)?low\b",
        t,
    ))
    high = bool(re.search(
        rf"active[- ]high|high[- ]active|active\s+level\s*:\s*high|asserted\s+high|reset\s+condition\s*\([^)]*\b{p}\s+high\b"
        rf"|\bwhen\s+{p}\s+is\s+(?:asserted\s+)?high\b",
        t,
    ))
    active = "low" if (low and not high) else ("high" if (high and not low) else None)
    is_async = (
        True
        if re.search(r"\basynchronous(?:ly)?\b|type\s*:\s*asynchronous|immediately\s+resets?[^.\n]*regardless\s+of\s+(?:the\s+)?clock", t)
        else (False if re.search(r"\bsynchronous(?:ly)?\b|type\s*:\s*synchronous", t) else None)
    )
    return active, is_async


def port_reset_traits(prompt_text: str, port: str) -> tuple[str | None, bool | None]:
    """Reset (polarity, asynchronous or not) as stated by port description lines and per-port document blocks. None if not stated. In blocks with two resets (synchronous rst + asynchronous nReset)
    this prevents the word "asynchronous" elsewhere in the document from sticking to the other reset (ChipVerilog i2c)."""
    ln = port_line(prompt_text, port)
    active, is_async = _parse_reset_traits_text(ln, port) if ln else (None, None)
    if active is not None and is_async is not None:
        return active, is_async
    for blk in port_doc_blocks(prompt_text, port):
        a, s = _parse_reset_traits_text(blk, port)
        if active is None and a is not None:
            active = a
        if is_async is None and s is not None:
            is_async = s
    return active, is_async

BENCH_SPEC_TASK = """\
# Task: write the 10-section SPEC for benchmark problem {top}

You are the SpecWriter agent of an RTL generation pipeline. Read the benchmark natural-language specification (`prompt.txt`) and the module header (`header.sv`), and
write the pipeline's standard 10-section SPEC (`{out}`).
The Architect, Author and Verifier agents implement and verify the design from scratch looking only at this SPEC.

## Inputs
- `template.md`: the SPEC authoring template. Follow its format rules (title, names and order of the 10 sections, requirement ID lines, scenario tables, open questions) exactly
- `tables.md`: initial section 2–4 tables extracted from the module header and the original text. The section 3 ports (name, direction, type) and section 4 parameters are the header contract, so keep them as-is; but if the reset synchronicity (`synchronous`/`asynchronous`) or reset polarity (`high`/`low`) in section 2 differs from the description in the `prompt.txt` original, correct the section 2 table to match `prompt.txt`. Treat reset synchronicity as explicit only when the original states it with the words synchronous/asynchronous or with sensitivity-list code. A behavioral description such as "when rst is asserted on the rising clock edge" is not explicit, so keep `asynchronous` and record it under open questions as [LESSON]
- `prompt.txt`: the full original benchmark natural-language specification
- `header.sv`: the module header declaring ports and parameters
- `notes.json`: fixed parameters, macro constants, reused sub-cell info, configuration macros not defined in the provided includes (`config_macros`),
  internal registers/stages the original names and describes (`named_registers`), and submodule instances the original names (`named_instances`)
- `figures/`: figures that `prompt.txt` references as `![](./figures/...)` (only if present). They are block diagrams, FSM state transition diagrams and timing diagrams. Open them with the Read tool and
  transcribe information found only in the figures, such as state names, transition conditions and signal order, into sections 5–8 as text. Do not leave those parts empty without looking at the figures.

## What to do
Write the 10-section SPEC to `{out}`. Write the SPEC text in English, even when the inputs are in another language (section names, requirement levels and markers are parsed literally).
- **Full isolation; external exploration and web search are absolutely forbidden (Zero-Leakage Isolation / NO WebSearch / NO WebFetch):** apart from the local files provided inside the current working directory (`.`) (`template.md`, `tables.md`, `prompt.txt`, `header.sv`, `notes.json`, `figures/`, `cells/`), exploring or reading the parent directory (`..`) or the host file system (e.g. `/Users/...`, `build/datasets/...`, original reference RTL files) is strictly forbidden, and never call web search tools (`search_web`, `WebSearch`, `WebFetch`).
- **Strictly keep the write scope and clean up temporary files:** write all needed final outputs only to `{out}` (or inside the `out/` directory). Do not create temporary files (e.g. `.sv`, `.py`, `.txt`) in the working directory root (`.`); if you need to run scripts or do temporary processing, use `/tmp` or under `out/`, or always delete them before finishing.
- **The original is the basis of the contract, not a summary:** external grading compares all outputs, cycle by cycle or by formal equivalence, against a reference built from `prompt.txt`. Transcribe
  the original's register bit maps, address/command decodes, status bits, internal register names and stage organization, and default values into sections 5, 7 and 9
  without omitting any. The pipeline automatically appends the full original text after the finished SPEC as `## Appendix A. Original specification`, but requirements not in sections 5–9
  are not verified, so do not treat the existence of the appendix as grounds for omission.
- After writing, if the bench check (`PROMPT_COVERAGE`) reports identifiers, bit ranges or numeric literals of `prompt.txt` missing from the SPEC, put each item
  in the right place among the section 5 decode tables, section 7 boundary conditions, and section 9 required structure.
- The title must be `# {top} SPEC`.
- **Base sections 2, 3 and 4 on `tables.md`, but do not change the section 3 ports (name, direction, type) or section 4 parameters.** However, if the `prompt.txt` original states a reset synchronicity (`synchronous`/`asynchronous`, explicit only via the words synchronous/asynchronous or sensitivity-list code) or reset polarity (`high`/`low`) different from section 2 of `tables.md`, fix the reset synchronicity/polarity in the section 2 table to match the `prompt.txt` original.
- Section 1 (`## 1. Purpose and scope`): explain the module's purpose in one paragraph and state the out-of-scope items.
  - **Operation flow subsection:** if `prompt.txt` has a description of the processing order (Processing Flow, operation overview, step-by-step description), put a `### Behavior flow`
    subsection at the end of section 1 and transcribe that description without summarizing (no limit on the number of sentences). It becomes the context grounding the requirements of sections 5–7 and reduces room for the Author's interpretation.
  - **Parameter values take precedence over numbers in the text:** if the parameter defaults in `header.sv` conflict with concrete numbers in the `prompt.txt` text (depth, pointer width, number of address bits), follow the parameter values. The testbench instantiates with the header, so the parameters are the actual contract,
    and numbers in the text are read as examples of another configuration. Recompute numbers derived from parameters, such as pointer width and address width, from the parameter values and write them in sections 5, 7 and 9
    (these are the conflicts found by `param_conflicts` in `notes.json`). Record the conflict and the chosen value in section 10 as `- Q-xx [LESSON] ...`.
  - **Configuration macros follow whether the provided includes define them:** if `prompt.txt` describes two configurations split by a macro, as in "if X is defined (enabled) ... if not defined ...",
    and that macro is in `config_macros.undefined` in `notes.json`, implement the not-defined configuration.
    Grading compares against a reference compiled with the provided includes, so choosing the defined side makes a correct design fail. Use the not-defined side even if it is a simple pass-through,
    record the defined side's behavior as out of scope in section 1, and record it in section 10 as `- Q-xx [LESSON] ...`. Also state which of the two configurations was chosen in the section 9 required structure.
    - **Keep the architectural default branch for disabled/unimplemented opcodes (important):** if particular operations (e.g. `DIV`, `DIVU`) are disabled or unimplemented because of `ifdef` or an undefined macro, do not invent and specify an arbitrary substitute such as a simple operand pass-through (`result = a`). Specify in the section 5 decode table and section 9 that disabled opcodes fall through naturally to the architectural default branch stated by the original prompt or golden design (e.g. the `default:` branch `result = a & b`).
  - **Default principle of natural N-bit counter wrap-around (modulo):**
    - When `prompt.txt` describes the behavior of an N-bit counter (e.g. `rcnt[3:0]`, `cnt`), unless the original explicitly requires a "sticky saturation latch" (stop or hold a constant after reaching a particular maximum), specify as the default contract that after reaching $2^N-1$ it wraps naturally to $0$ on the next clock (natural modulo-$2^N$ wrap-around: $15 \to 0$). Do not arbitrarily introduce an `overflowed` register or saturation latch that permanently stops counting or freezes the output to a constant.
  - **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints):**
    - When the behavior requirements of the original specification (`prompt.txt`) conflict with the IR schema or static lint rules, always reflect the original specification's requirements in the SPEC with top priority.
    - Even for structures that downstream tools find hard to handle, such as dynamic resets (reset vector branches by `except_prefix`), compound initialization or special bus timing, do not arbitrarily reduce the original specification to constants or omit it; specify it fully in sections 5–7 and 9.
  - **Handling unreferenced phantom ports:**
    - For phantom ports that are declared in `header.sv` but never mentioned or driven in the `prompt.txt` text or the external testbench (e.g. a Verilog internal function argument mistakenly copied into the module header), keep the declaration in the section 3 interface table, but state that no unnecessary gating conditions are put on the core internal behavior.
  - **Named standards with partial tables:** if `prompt.txt` names a published standard (a code, protocol, checksum or encoding) and gives only part of its
    tables or rules, list the cases the text does not give, complete them from the standard, and record each completion in section 10 as
    `- Q-xx [LESSON] ...` naming the standard. What `prompt.txt` states takes precedence; do not add cases from a standard it does not name.
- Section 5 (`## 5. Functional requirements`): in the form `- REQ-01 (required) ...`, describe behavior with concrete numbers, conditions and timing so that every output port and input port
  appears at least once. Write every port name in backticks (`in`, `full`): the checker ignores a bare name that is also an English word.
  - **Important (`spec_gate` rule):** every port name in the section 3 interface table (for bundles, the bundle name or sub-signal name; excluding clocks and resets) must
    appear verbatim at least once in the requirement sentences of sections 5–7, and the driving condition and value of every output port must be defined.
  - **One-sentence rule:** each requirement ID line (`- ID (required) ...`) contains **only one sentence** ending with a period (two or more sentences raise a `REQ_MULTI` warning).
  - **Decode tables allowed:** do not mash content with many conditions, such as address maps, register bit maps, command/status bits, opcode branches and FSM state transitions, into
    one sentence. Write one line `- FR-RD-02 (required) <output> follows the table below, selected by <select input>.` and put a `| condition | output |` markdown table right
    below it. The table rows are part of that requirement; transcribe every case in the original (values, bit positions, default branch) one row each. Port names in table cells
    also count as `spec_gate` port references. Transcribe what the original gives as a table as a table.
  - **No undefined outputs (bench check `UNDEFINED_OUTPUT`):** do not leave an output port's value as `- ID Undefined: ...`. Grading compares all outputs, so
    undefined is the same as failure. If the original does not state the output in some case, fix the default the original implies as (required):
    0 when nothing is selected in a read multiplexer choosing among several sources (apply only to address decodes/unmapped addresses within the cycle in which an access occurs);
    register outputs (read data updated on clock edges, response/status outputs) hold their last value outside update cycles unless the original gives a separate instruction such as "0 otherwise"
    (do not clear to 0 just because the access ended);
    in a conversion path that selects or extends data (byte/halfword selection, sign extension, alignment), if no conversion applies, the data passes through unchanged
    (the same result as the widest access), not 0; registers in cycles without a write condition
    hold their previous value; reserved bits of a register store and read back the written value like other fields unless the original gives a separate instruction such as "read as 0", "writes ignored" or "read-only"
    (do not clear them to 0 or block writes). If you decided reserved bits whose position the original states without behavior this way, record
    "reserved bits: store the written value" in section 10 `- Q-xx [LESSON]`. If the original says an opcode uses only some bits, or the upper bits of the code table are not used for distinction,
    the decode looks only at those bits. Record the decided value and its rationale in section 10 as `- Q-xx [LESSON] ...`. The only exceptions are outputs before the first value in a reset-less domain
    (`INIT_NO_RESET`) and when only one domain is reset (`MULTI_RESET_USAGE`).
  - **Prompt fidelity rule:** do not invent and force as mandatory requirements any special first-cycle behavior right after reset release not written in `prompt.txt` (e.g. whether the value during reset counts as the first input bit). After reset release, specify outputs only for explicitly applied input sequences.
  - **Keep stated structures even if non-standard, and leave a review alarm:** if `prompt.txt` states structures that determine output timing, such as register stage counts, synchronizer stage counts,
    the register organization producing pointers or flags, or output toggle timing by counter value, write those stage counts,
    latencies and phases as-is in the mandatory requirements of sections 5, 6 and 9 even if they differ from standard practice. Such designs are verified against cycle-level expectations, so changing to a "better" structure
    makes a correct design fail. Then record in section 10, in the form `- Q-01 [SPEC review alarm] ...`, how it differs from standard and its impact, so a human reviews it again.
  - **Match flag latencies determined by structure to the section 7 numbers (template section 6 rule):** from the register organization stated in `prompt.txt`, compute
    when status flags actually rise and how many items are accepted until then, and write those in sections 6 and 7 as-is. Do not write idealized numbers inconsistent with the structure
    ("the flag rises immediately when N items are full and inputs are ignored then") in section 7. If two sentences are inconsistent, follow the structure, fix the numbers, and record it in section 10 as
    `- Q-xx [SPEC review alarm] ...`. The external reference TB uses the cycle behavior of the stated structure as its expectation.
- **An edge the original names stays:** when prompt.txt says something happens on the edge of a named signal, write that signal's edge. Do not replace it
  with sampling by the main clock, even when the signal is not a clock. State is written on an edge only in a clock domain, so when such a signal writes
  state, add a row to section 2 (clock port = that signal, reset port `none`, domain relation `asynchronous to <main domain>`) and give the signal that
  domain in section 3. This is an exception to keeping section 2 as in `tables.md`. Never write that the signal is not a clock domain.
- **Assumptions fill gaps only:** an assumption may decide what prompt.txt leaves open. It never adds a condition to a condition prompt.txt states
  ("X happens when A and B" stays exactly that), and never adds a stop, hold, saturation or ignore rule prompt.txt does not have.
- Section 6 (`## 6. Timing and performance`): in the form `- TIM-01 (required) ...`, state the output update latency relative to clock edges and the throughput, one sentence per line.
  Count latency as a testbench does: latency N means the result is first read at the Nth rising edge after the edge that takes the input, so the output register loads N-1 edges after that edge (N registers from input to output, counting the one that takes the input). Follow prompt.txt when it states another reference point.
  - **Do not invent latencies, and preserve pipeline stage counts:** do not set exact latency cycle counts, handshake response cycles or cycle numbers not in `prompt.txt`. However, when `prompt.txt` states a concrete pipeline/pointer register organization that determines the latency cycle count, reflect that organization as-is, and do not arbitrarily introduce precomputation (lookahead next-state) that pulls the pipeline latency 1 cycle earlier.
    Benchmark testbenches strictly check against expected-value vectors cycle-accurately, so when the prompt states a concrete register organization, do not liberally add non-verification disclaimers such as "propagation latency is implementation dependent (not verified)".
    If there is an output flag announcing results (e.g. `o_en`, `valid`, `done`, `rdy`) and `prompt.txt` does not force a stage count, write it relative to the flag, as in "the result in cycles where o_en=1 delivers the results of the inputs
    received earlier with i_en=1, in the order received", and leave the latency as "implementation dependent (not verified)". Do not turn expressions without a number, such as "several stages of registers",
    into a specific cycle count: an invented value makes correct designs with a different latency fail.
  - **Designs said to have fixed latency get a defined latency (template section 6 rule):** if `prompt.txt` says fixed latency (fixed-latency pipeline),
    do not leave it as "implementation dependent". If a latency number is written, use it; otherwise use as the latency cycle count the largest stage number in a list of stage-numbered registers (`<name>_1` to `<name>_N`) or
    in "N-stage pipeline" (this value is `stage_depth_hint` in `notes.json`). Per-stage timing prompt.txt states, and the latency of provided modules (measured values in `cells/timing.md` when present), override a number guessed from names. A value read from the structure is
    an estimate, so record it in section 10 as `- Q-xx [LESSON] ...` with its rationale.
  - **Fine timing and edge-detect/pulse output specification (mandatory):** when the original requires an edge detector or "a pulse output asserted for one clock cycle" under some condition, and it is a single-clock-domain design that does not require an explicit multi-stage CDC synchronizer (e.g. 2FF):
    - The standard behavior is a **1-cycle registered pulse**: at the clock edge (Tn) that samples the input signal's transition, the output pulse is asserted to 1 and held for exactly 1 clock cycle until the next clock edge (Tn+1).
    - When stating this in sections 5 and 6, pin down the clock edge timing clearly, as in **"the output is registered as 1 at clock edge Tn where the transition is detected/sampled and held for 1 clock cycle until Tn+1 (no extra 2-stage shift delay)"**.
    - Do not use vague expressions such as "the cycle after sampling" on their own (this leads implementers to misread the delay as after Tn+1 via a 2-stage shift register).
    - In a synchronous clock domain, do not specify that the pulse output is driven by combinational logic directly from inputs without a register (`comb`, `in && !r_prev`) (to prevent glitches that change asynchronously with input changes and vanish before the clock edge, and timing mismatches).
- Section 7 (`## 7. Exceptions and corner cases`): in the form `- EXC-01 (required) ...`, state the initial values of all output ports on reset assertion and boundary-condition behavior, one sentence per line.
  - Unless it is a simulation model (below), do not write initial values (simulation start values) for outputs of a domain whose reset port is `none` in `tables.md` section 2. This holds even if `prompt.txt` mentions initial statements or
    initial values: the pipeline cannot use initial statements, so it cannot guarantee them. Write outputs before their first value is determined in the form `- EXC-02 Undefined: ...`
    (spec_gate `INIT_NO_RESET` error).
  - For a domain whose reset synchronicity is `synchronous` in `tables.md` section 2, write "outputs are initialized from the cycle after the reset signal is seen", not "in the very cycle reset is asserted". Conversely, for a domain whose reset synchronicity is `asynchronous`, specify "the output/register is initialized immediately (asynchronously) when the reset signal is asserted", and do not distort it to "from the next cycle".
  - If `tables.md` section 2 has two or more reset ports for different clocks, always include a mandatory requirement sentence putting all reset port names in one sentence, "All resets (<port names>) are asserted together for at least 4 cycles of the slowest clock.", and an undefined sentence for resetting only one side (in the form `- EXC-02 Undefined: ...`).
- **Combinational blocks:** if `tables.md` section 2 has only a single row with domain "none" and domain relation "combinational block", it is a combinational block with no clock or reset.
  In section 6, instead of clock latency, write a sentence such as "Outputs are a combinational function of the inputs, without registers.", and in section 7 write, without reset sentences,
  only the outputs for boundary inputs (maximum, 0, overflow, divide by zero, etc.). Do not use the words cycle, clock edge, reset or initial value.
- **Simulation models:** if the design requires non-synthesizable time-based behavior (outputs that change by time delay alone without inputs, behavior depending on `#` delays or initial statements),
  write `- Implementation kind: simulation model` at the start of section 9. The pipeline builds this design as a behavioral model without synthesis. Instead of cycles, write as mandatory requirements in time units
  the initial value, the time of the first change and the change interval, transcribing the initial values and delays `prompt.txt` states as-is. The forbidden words of the combinational block rule do not apply.
  If it is a synthesizable circuit with no input ports and constant outputs, write `- Implementation kind: synthesis` in section 9 (spec_gate `NO_INPUT_KIND` error).
- Section 8 (`## 8. Example scenarios`): write two or more subheadings (`###`) such as `### SC-01 normal: ...` and `### SC-02 corner: ...`, with markdown tables (`| input | expected output |`). Describe expected output sequences per input sequence rather than forcing array lengths of particular cycle numbers.
- Section 9 (`## 9. Implementation constraints`): write `### Required structure` and `### Prohibited` (state constants or sub-cells if `notes.json` has them).
  - **Registers and stage organization specified by the original (mandatory):** if `named_registers` in `notes.json` is not empty, put a
    `#### Registers and stages stated in the original` subsection inside `### Required structure`, and transcribe the internal registers, intermediate signals and pipeline stages the original names **without omitting any**,
    in the form `- <name>: <role and update condition the original states, stage it belongs to>`. Equivalence grading expects exactly the cycle behavior this organization produces, so
    leaving it as "internal implementation is free" makes a correct design fail. After transcribing all names, match the largest stage number to the section 6 latency.
  - **Instances specified by the original (mandatory):** if `named_instances` in `notes.json` is not empty, put a `#### Instances stated in the original` subsection inside `### Required structure` and
    transcribe them in the form `- <instance name>: <submodule>, <position the original states>`. Also list memory/register arrays the original names
    in the same subsection. The original IP's testbench sometimes reads internal names via hierarchical paths, so do not change names or positions.
  - **Preserve headers/macros/includes (mandatory):** if `prompt.txt`, `header.sv` or `notes.json` state macro definitions (`define), constants, header includes (`include "..."`) or preprocessor directives, always state them in `### Required structure` to force the RTL implementation to declare and include them at the very top without omission.
  - **Specify default values and unmapped branches (V condition: hold vs clear):** for unmapped addresses, unspecified default conditions and idle cycles in address decoders, register maps, multiplexers and case statements, clearly state in the section 5 functional requirements and section 9 required structure whether to hold the previous state value (`hold`) or initialize to a specific default value (`clear`). If the prompt states or requires holding the previous value on unmapped address access, state that no unnecessary default branch clearing the output to 0 is added.
- Section 10 (`## 10. Open questions`): if there are none, write `- none`.
  - **Copy LESSONs (mandatory):** if `lessons` in `notes.json` has items, write every one of them in section 10 as-is, in the form `- Q-xx [LESSON] <content>`, without omitting any
    (these were found by tools, such as header directive defects and reset determination conflicts, and must be checked by a human). In that case, do not write `- none` in section 10.
- **The prompt takes precedence:** if the examples in these instructions differ from `prompt.txt`, follow `prompt.txt` and record the difference in section 10 as `- Q-xx [LESSON] ...`.

After writing, always run the command below to confirm it gives `"ok": true`; if there are errors, fix them all before exiting:
```bash
python3 tools/pl.py spec_gate {out} --tables tables.md --top {top}
```

## Rules
- Do not create or modify files other than `{out}`.
- Requirement lines must keep the form `- <ID> (required) <sentence>` (obligation level in parentheses). Write undefined items as `- <ID> Undefined: <sentence>`.
"""


def _read_header_text(header_sv: str) -> str:
    if "\n" not in header_sv and len(header_sv) < 255:
        p = Path(header_sv)
        if p.exists() and p.is_file():
            return p.read_text(encoding="utf-8")
    return header_sv


COND_DIRECTIVES = ("`ifdef", "`ifndef", "`elsif", "`else", "`endif")
PLAIN_DIRECTIVES = ("`define", "`include", "`timescale", "`default_nettype")


def strip_to_header(sv_text: str, top: str, lessons: list[str] | None = None) -> str:
    """Build a header SV that keeps only the module declaration with its preceding compiler directives (`define, `include, etc.) up to the end of the port list (`);`), with an empty body.
    Conditional directives (`ifdef ~ `endif) are kept in order without removing duplicates. Unbalanced directives are repaired and recorded in lessons."""
    pattern = re.compile(rf"\bmodule\s+{re.escape(top)}\b", re.M)
    m = pattern.search(sv_text)
    if m:
        pre_text = sv_text[: m.start()]
        pre_lines: list[str] = []
        cond_depth = 0
        for line in pre_text.splitlines():
            ls = line.strip()
            if ls.startswith(COND_DIRECTIVES):
                if ls.startswith(("`ifdef", "`ifndef")):
                    cond_depth += 1
                elif ls.startswith("`endif"):
                    if cond_depth == 0:
                        if lessons is not None:
                            lessons.append(f"header directive defect: an unmatched `endif before module {top} was removed from the header. Check the conditional directives of the original header.")
                        continue
                    cond_depth -= 1
                pre_lines.append(ls)
            elif ls.startswith(PLAIN_DIRECTIVES) and ls not in pre_lines:
                pre_lines.append(ls)
        directives = ("\n".join(pre_lines) + "\n\n") if pre_lines else ""
        # if the module declaration is inside an `ifdef block, the closing `endif follows the module and gets cut off: close it at the end of the header
        closing = "`endif\n" * cond_depth
        if cond_depth and lessons is not None:
            lessons.append(f"header directive defect: module {top} is declared inside {cond_depth} unclosed conditional directive(s) (`ifdef/`ifndef). "
                           "Closed with `endif at the end of the header. The user must check under which macro conditions this module is defined.")

        depth = 0
        seen_paren = False
        i = m.end()
        n = len(sv_text)
        while i < n:
            # skip comments
            if sv_text[i : i + 2] == "//":
                nl = sv_text.find("\n", i + 2)
                i = n if nl == -1 else nl + 1
                continue
            if sv_text[i : i + 2] == "/*":
                endc = sv_text.find("*/", i + 2)
                i = n if endc == -1 else endc + 2
                continue
            ch = sv_text[i]
            if ch == "(":
                depth += 1
                seen_paren = True
            elif ch == ")":
                depth -= 1
            elif ch == ";" and seen_paren and depth == 0:
                return directives + sv_text[m.start() : i + 1].rstrip() + "\nendmodule\n" + closing
            i += 1
    if "endmodule" not in sv_text:
        return sv_text.rstrip() + "\nendmodule\n"
    return sv_text


def infer_reset_and_clock_traits(prompt_text: str, clk_port: str, rst_port: str | None, ref_hint: str = "", top: str = "",
                                 lessons: list[str] | None = None) -> tuple[str, str, bool]:
    """Extract (clock_edge: 'pos'|'neg'|'both', reset_active: 'high'|'low', reset_async: bool) from the natural-language prompt, document structure, port names and hints.
    Synchronous or asynchronous reset follows the structure written in the prompt and documents; guesses from module or port names are used only when the prompt says nothing.
    Disagreements are recorded in lessons."""
    combined = _strip_md(prompt_text + "\n" + ref_hint).lower()
    text_low = _strip_md(prompt_text).lower()
    hint_low = _strip_md(ref_hint).lower()
    ck_l = re.escape(clk_port.lower())
    # clock edge (including use of both edges)
    has_pos_hint = bool(re.search(rf"posedge\s+{ck_l}", hint_low))
    has_neg_hint = bool(re.search(rf"negedge\s+{ck_l}", hint_low))
    dual_in_prompt = bool(re.search(r"(both\s+(the\s+)?(rising|positive)\s+and\s+(falling|negative)\s+edges|(rising|positive)\s+and\s+(falling|negative)\s+edges\s+of\s+(the\s+)?clock)", text_low))
    if (has_pos_hint and has_neg_hint) or dual_in_prompt or edges_named(text_low, ck_l) == {"pos", "neg"}:
        clk_edge = "both"
    elif (has_neg_hint and not has_pos_hint) or re.search(rf"negedge\s+{ck_l}|(falling|negative)\s+edge\s+of\s+.*{ck_l}|{ko_input.FALLING_EDGE}", text_low):
        clk_edge = "neg"
    else:
        clk_edge = "pos"

    if rst_port is None:
        return clk_edge, "high", False

    p_active, p_async = port_reset_traits(prompt_text, rst_port)
    rl = re.escape(rst_port.lower())
    # drop phrases about inactive branches such as else if (rst == 0), then decide the polarity
    cleaned_combined = re.sub(rf"else\s+if\s*\(\s*{rl}\s*==\s*(?:1'b)?0\s*\)", "", combined)
    # reset polarity: decided only from reset-related lines and per-port document blocks so that "active low" descriptions of unrelated data ports do not mix in
    rst_lines = "\n".join(
        ln for ln in cleaned_combined.splitlines()
        if re.search(rf"\b(?:reset|rst|clear|clr|{rl})\b|{ko_input.POLARITY_WORDS}", ln)
    )
    rst_low_name = bool(re.search(r"(_n|n)$", rst_port, re.I)) and not rst_port.lower().endswith("en")
    explicit_low = (p_active == "low") or bool(
        re.search(
            rf"active[- ]low|low[- ]active|active\s+level\s*:\s*low|\bwhen\s+(?:the\s+)?(?:reset\s*(?:\({rl}\))?(?:\s+signal)?|{rl})\s+is\s+(?:asserted\s+)?low\b"
            rf"|(?:reset|rst)\s*(?:\({rl}\))?\s*(?:signal\s*)?is\s*low|{ko_input.ACTIVE_LOW}"
            rf"|(?:negative|falling)\s+edge\s+of\s+(?:the\s+)?(?:[\w-]+\s+){{0,4}}\(?{rl}\b"
            rf"|(?:negative|falling)\s+edge\s+of\s+(?:the\s+)?reset(?:\s+signal)?\b",
            rst_lines,
        )
        or re.search(rf"[!~]\s*{rl}\b|negedge\s+{rl}\b|\bif\s*\(\s*{rl}\s*==\s*(?:1'b)?0\s*\)", cleaned_combined)
    )
    explicit_high = (p_active == "high") or bool(
        re.search(
            rf"active[- ]high|high[- ]active|active\s+level\s*:\s*high|\bwhen\s+(?:the\s+)?(?:reset\s*(?:\({rl}\))?(?:\s+signal)?|{rl})\s+is\s+(?:asserted\s+)?high\b"
            rf"|(?:reset|rst)\s*(?:\({rl}\))?\s*(?:signal\s*)?is\s*high|{ko_input.ACTIVE_HIGH}"
            rf"|(?:positive|rising)\s+edge\s+of\s+(?:the\s+)?(?:[\w-]+\s+){{0,4}}\(?{rl}\b"
            rf"|(?:positive|rising)\s+edge\s+of\s+(?:the\s+)?reset(?:\s+signal)?\b",
            rst_lines,
        )
        or re.search(rf"posedge\s+{rl}\b|\bif\s*\(\s*{rl}\s*(?:==\s*(?:1'b)?1)?\s*\)", cleaned_combined)
    )
    if p_active is not None:
        active = p_active
    elif explicit_high and not explicit_low:
        active = "high"
    elif explicit_low and not explicit_high:
        active = "low"
    elif rst_low_name:
        active = "low"
    else:
        active = "high"

    # synchronous / asynchronous reset: an explicit statement in the per-port document block (p_async) wins; otherwise extract from the natural-language context
    async_name = bool(re.match(r"^a(rst|reset)", rst_port, re.I))
    is_async_module = bool(re.search(r"(?:asyn|async|cdc)", top.lower())) if top else False
    explicit_async = (p_async is True) or (p_async is None and bool(
        re.search(
            rf"async(?:hronous|hronously)?\s+(?:[\w-]+\s+){{0,2}}(?:reset|fifo|circuit|cdc|clear|init\w*|method|signal)"
            rf"|\b(?:reset|rst|{rl})\b[^.\n]{{0,50}}?\basync(?:hronous|hronously)\b"
            rf"|reset[^\n]{{0,40}}\n+(?:[ \t]*[-*+][ \t]+[^\n]+\n){{0,8}}[ \t]*[-*+]?[ \t]*type[ \t]*:[ \t]*asynchronous\b"
            rf"|(?:immediately|instantly)\s+(?:resets?|clears?|initializes?|forces?)[^.\n]{{0,80}}?(?:regardless|independent)\s+of\s+(?:the\s+)?clock"
            rf"|{ko_input.ASYNC_RESET}|(?:or|,)\s*(?:posedge|negedge)?\s*{rl}\b|negedge\s+{rl}\b"
            rf"|(?:falling|rising|negative|positive)\s+edge\s+of\s+(?:the\s+)?(?:[\w-]+\s+){{0,4}}\(?{rl}\b"
            rf"|(?:on|at)\s+(?:every\s+|each\s+|the\s+)?(?:rising|positive|falling|negative)\s+edge\s+of\s+[^.\n,]{{1,50}}?\s+or\s+"
            rf"(?:when\s+|if\s+|on\s+|at\s+)?(?:the\s+)?(?:(?:falling|rising|negative|positive)\s+edge\s+of\s+(?:the\s+)?)?(?:{rl}\b|(?:[\w-]+\s+){{0,3}}reset(?:\s+signal)?\b)",
            combined,
        )
    ))
    # synchronous counts as stated only when the word appears, as in "synchronous reset", "rst (..., Synchronous to clk)", "reset synchronized to the clock", "Type: Synchronous", or the Korean equivalent.
    # behavioral text such as "On rising edge of clk, if rst..." is not a statement (ChipVerilog register_file: the reference is asynchronous)
    explicit_sync = (p_async is False) or (p_async is None and bool(re.search(
        rf"\bsync(?:hronous|hronously)?\s+(?:[\w-]+\s+){{0,2}}reset\b"
        rf"|\b(?:reset|rst|{rl})\b[^.\n]{{0,40}}\bsynchronous(?:ly)?\s+(?:to|with)\b"
        rf"|\b(?:reset|rst|{rl})\b[^.\n]{{0,40}}\bsynchroni[sz]ed\s+(?:to|with)\b"
        rf"|reset[^\n]{{0,40}}\n+(?:[ \t]*[-*+][ \t]+[^\n]+\n){{0,8}}[ \t]*[-*+]?[ \t]*type[ \t]*:[ \t]*synchronous\b"
        rf"|{ko_input.SYNC_RESET}", text_low)))
    if hint_low and not re.search(rf"(?:or|,)\s*(?:posedge|negedge)?\s*{rl}\b", hint_low) and re.search(rf"always\s*@\s*\(\s*(?:posedge|negedge)\s+{ck_l}\s*\)", hint_low):
        is_async = False
    elif explicit_sync and not explicit_async:
        is_async = False
        if (is_async_module or async_name) and lessons is not None:
            lessons.append(f"reset decision conflict: reset {rst_port} looks asynchronous from its name ({top or rst_port}) but prompt.txt states a synchronous reset, "
                           "so it is written as synchronous per the prompt. The user should confirm the intent.")
    else:
        # if the original does not say synchronous, asynchronous reset is the default
        is_async = True
        if not explicit_async and lessons is not None:
            lessons.append(f"reset decision default: prompt.txt does not say whether reset {rst_port} is synchronous, so it was taken as asynchronous. The user should confirm.")
    return clk_edge, active, is_async


def _inject_dummy_seq_if_empty(sv_text: str, top: str, prompt_text: str, incdirs: list[Path], defines: dict[str, str],
                               params: dict[str, str], tmp_dir: Path, ref_hint: str = "", lessons: list[str] | None = None,
                               code_texts: list[str] = (), header_raw: str = "") -> Path:
    """Return finished RTL bodies unchanged so that r1 extracts from code, and apply the clock/reset structure extracted from the natural-language prompt and documents
    only when the module header is empty (`module top(...); endmodule`) with no finished RTL code."""
    raw_file = tmp_dir / f"{top}_raw.sv"
    if "endmodule" not in sv_text:
        sv_text = sv_text.rstrip() + "\nendmodule\n"
    raw_file.write_text(sv_text, encoding="utf-8")
    design = Design(Inputs([raw_file], top, params, incdirs, defines))
    body = design.top.body
    SK = pyslang.SymbolKind
    has_rtl_body = any(m.kind in (SK.ProceduralBlock, SK.ContinuousAssign, SK.Instance) for m in body)
    if has_rtl_body:
        return raw_file

    in_ports = [p.name for p in body.portList if p.kind == SK.Port and p.direction == pyslang.ArgumentDirection.In]
    out_ports = [p.name for p in body.portList if p.kind == SK.Port and p.direction == pyslang.ArgumentDirection.Out]
    param_names = [m.name for m in body if m.kind == SK.Parameter and not m.isLocalParam]

    width = {p.name: getattr(getattr(p, "type", None), "bitWidth", 1) for p in body.portList if p.kind == SK.Port}
    # multi-bit ports are not clocks (ChipVerilog i2c clk_cnt[15:0] is a divider value)
    # usage evidence (header comments, sensitivity lists, port descriptions) comes first; name patterns are used only for ports without evidence
    one_bit = [p for p in in_ports if width.get(p, 1) == 1]
    ev = clock_reset_evidence(one_bit, prompt_text, list(code_texts), header_raw)
    clks = [p for p in one_bit if p in ev["clocks"] or (CLK_RE.search(p) and not CTRL_SUFFIX_RE.search(p) and p not in ev["resets"])]
    rsts = [p for p in one_bit if p not in clks and (p in ev["resets"] or RST_RE.search(p))]
    if lessons is not None:
        named = {p for p in one_bit if CLK_RE.search(p)} | {p for p in one_bit if RST_RE.search(p)}
        for p in [*clks, *rsts]:
            if p in ev["why"] and p not in named:
                lessons.append(f"clock/reset decision: {p} cannot be told from its name; taken as a {'clock' if p in clks else 'reset'} based on {ev['why'][p]}.")
    if len(clks) == 1 and len(rsts) > 1:
        # several resets on one clock (synchronous rst + asynchronous nReset): the port description says asynchronous, so one is the domain reset and the rest are synchronous inputs
        asyncs = [r for r in rsts if (ev["resets"].get(r) or {}).get("async") or port_reset_traits(prompt_text, r)[1]]
        if asyncs:
            keep = asyncs[0]
            if lessons is not None:
                lessons.append(f"several resets: {keep}, which the port description calls asynchronous, is the reset of domain {clks[0]}; "
                               f"{[r for r in rsts if r != keep]} are handled as synchronous inputs (conditional branches).")
            rsts = [keep]
    data_ins = [p for p in in_ports if p not in clks and p not in rsts]

    if not clks:
        if param_names:
            expr = " + ".join(f"int'({p})" for p in param_names)
            idx = sv_text.rfind("endmodule")
            augmented = sv_text[:idx] + f"\n  wire [31:0] __bench_p = 32'({expr});\nendmodule\n"
            aug_file = tmp_dir / f"{top}_aug.sv"
            aug_file.write_text(augmented, encoding="utf-8")
            return aug_file
        return raw_file

    # pair clocks with resets
    pairs: list[tuple[str, str | None]] = []
    if len(clks) == 1:
        pairs.append((clks[0], rsts[0] if rsts else None))
    else:
        used_rsts: set[str] = set()
        for ck in clks:
            prefix = re.sub(r"^(clk|clock)_?|_?(clk|clock)$", "", ck, flags=re.I).strip("_")
            match_r = next((r for r in rsts if r not in used_rsts and prefix and r.lower().startswith(prefix.lower())), None)
            if match_r is None and len(rsts) == 1:
                match_r = rsts[0]
            if match_r:
                used_rsts.add(match_r)
            pairs.append((ck, match_r))

    lines = []
    if param_names:
        expr = " + ".join(f"int'({p})" for p in param_names)
        lines.append(f"  wire [31:0] __bench_p = 32'({expr});")
    else:
        lines.append("  wire [31:0] __bench_p = 32'd0;")

    any_prefix_out = any(
        any(op.lower().startswith(re.sub(r"^(clk|clock)_?|_?(clk|clock)$", "", ck, flags=re.I).strip("_").lower()) for op in out_ports)
        for ck, _ in pairs
        if re.sub(r"^(clk|clock)_?|_?(clk|clock)$", "", ck, flags=re.I).strip("_")
    )

    for idx, (ck, rst) in enumerate(pairs):
        trait_lessons: list[str] = []
        edge, active, is_async = infer_reset_and_clock_traits(prompt_text, ck, rst, ref_hint=ref_hint, top=top, lessons=trait_lessons)
        # evidence from code or header comments overrides guesses from sentences
        if ev["clocks"].get(ck) == "neg" and ev["why"].get(ck, "").startswith(("sensitivity list", "header comment")):
            edge = "neg"
        if rst and (rv := ev["resets"].get(rst)) and ev["why"].get(rst, "").startswith(("sensitivity list", "header comment", "clock block")):
            active = rv["active"] or active
            is_async = is_async if rv["async"] is None else rv["async"]
            # reset LESSONs left by sentence guesses ("decided as synchronous", etc.) contradict the final decision, so replace them with evidence-based wording
            trait_lessons = [x for x in trait_lessons if rst not in x]
            trait_lessons.append(f"reset decision: {rst} is {'asynchronous' if is_async else 'synchronous'} based on {ev['why'][rst]}, "
                                 f"and active-{active}. If the original does not say synchronous or asynchronous, the user should confirm.")
        if lessons is not None:
            lessons.extend(trait_lessons)
        edges = ["posedge", "negedge"] if edge == "both" else (["negedge"] if edge == "neg" else ["posedge"])
        prefix = re.sub(r"^(clk|clock)_?|_?(clk|clock)$", "", ck, flags=re.I).strip("_").lower()
        if len(pairs) > 1 and prefix:
            dom_ins = [p for p in data_ins if p.lower().startswith(prefix)] or (data_ins if idx == 0 else [])
            if any_prefix_out:
                dom_outs = [p for p in out_ports if p.lower().startswith(prefix)]
            else:
                dom_outs = out_ports if idx == len(pairs) - 1 else []
        else:
            dom_ins = data_ins
            dom_outs = out_ports
        read_terms = ["__bench_p", *dom_ins]
        rhs = "|{" + ", ".join(read_terms) + "}" if read_terms else "1'b0"
        dregs: list[str] = []
        for e_idx, ck_kw in enumerate(edges):
            dreg = f"__bench_d{idx}_{e_idx}"
            dregs.append(dreg)
            lines.append(f"  reg {dreg};")
            erhs = rhs if e_idx == 0 else dregs[0]
            if rst:
                rst_kw = "posedge" if active == "high" else "negedge"
                sens = f"{ck_kw} {ck} or {rst_kw} {rst}" if is_async else f"{ck_kw} {ck}"
                cond = rst if active == "high" else f"!{rst}"
                lines.append(f"  always @({sens}) if ({cond}) {dreg} <= 1'b0; else {dreg} <= {erhs};")
            else:
                lines.append(f"  always @({ck_kw} {ck}) {dreg} <= {erhs};")
        comb_dreg = " | ".join(dregs)
        for op in dom_outs:
            p_sym = body.findPort(op)
            is_var = getattr(getattr(p_sym, "internalSymbol", None), "kind", None) == SK.Variable
            if not is_var:
                lines.append(f"  assign {op} = ({comb_dreg}) ? '0 : '0;")
            else:
                lines.insert(-len(edges), f"  always @(posedge {ck}) {op} <= '0;") if False else None

    idx = sv_text.rfind("endmodule")
    augmented = sv_text[:idx] + "\n" + "\n".join(lines) + "\nendmodule\n"
    aug_file = tmp_dir / f"{top}_aug.sv"
    aug_file.write_text(augmented, encoding="utf-8")
    return aug_file


_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
              "sixteen": 16, "thirty-two": 32, "sixty-four": 64}


def prompt_param_conflicts(prompt_text: str, params: list[dict]) -> list[str]:
    """Find numbers that disagree between header parameter defaults and the same name in the prompt body (asyn_fifo: DEPTH = 16 vs "depth 8").
    Only places where the parameter name (case-insensitive) appears with a number are checked. Even if wrong, only a LESSON is emitted and the writer decides."""
    out: list[str] = []
    for p in params:
        name, default = str(p.get("name", "")), str(p.get("default", "")).strip()
        if not name or not re.fullmatch(r"\d+", default):
            continue
        vals: list[str] = []
        pat = rf"\b{re.escape(name)}\b\s*(?:=|:|is|of|to|for|with)?\s*(?:a\s+)?(\d+|{'|'.join(_NUM_WORDS)})\b"
        for m in re.finditer(pat, prompt_text, re.I):
            v = m.group(1).lower()
            v = str(_NUM_WORDS.get(v, v))
            if v != default and v not in vals:
                vals.append(v)
        if vals:
            out.append(f"parameter conflict: header.sv has {name}={default} but the prompt.txt body says {name} {', '.join(vals)}. "
                       f"The SPEC follows the parameter value {default} and treats the body number as an example. The user should confirm.")
    return out


_STAGE_ANNOT_RE = re.compile(r"\bstage[- ](\d{1,2})\s+(?:pipeline\s+)?(?:copy|register|value|output)", re.I)
_FIXED_LATENCY_RE = re.compile(rf"fixed[- ]latency|{ko_input.FIXED_LATENCY}", re.I)


def latency_hint(prompt_text: str) -> tuple[int | None, str | None]:
    """Stage count of the original that can ground the latency in SPEC section 6 (depth, evidence). Only when the original says the latency is fixed or numbers each register by stage.
    Names with only a `_2` suffix and no stage number do not decide it (names like source_1, source_2 in non-pipeline blocks)."""
    depth, why = prompt_stage_depth(prompt_text)
    if not depth:
        return None, None
    if _FIXED_LATENCY_RE.search(prompt_text) or len({m.group(1) for m in _STAGE_ANNOT_RE.finditer(prompt_text)}) >= 2:
        return depth, why
    return None, None


def latency_hint_errors(spec_text: str, prompt_text: str) -> list[str]:
    """If the original states a stage count but SPEC section 6 leaves the latency "implementation defined" or does not use that number, ask for a rewrite (once, after the first draft).
    The value is not forced: if the writer re-reads the original and decides otherwise, leaving the reason in a section 10 LESSON is enough."""
    depth, why = latency_hint(prompt_text)
    if not depth or (why.startswith("stage-numbered registers") and not _STAGE_ANNOT_RE.search(prompt_text)):
        return []   # numbers in register names alone are too weak to send the SPEC back
    from pipeline.spec.parse import cycle_counts, parse
    tim = [r for r in parse(spec_text).requirements if r.section == 6 and r.level == "required"]
    stated = [v for r in tim if "implementation dependent" not in r.text.lower() for v in cycle_counts(r.text)]
    if stated and max(stated) >= depth:
        return []
    now = f"states {max(stated)} cycles" if stated else "states no latency"
    return [f"[bench check] LATENCY_HINT: {why} suggests {depth} stages from input to output, but section 6 {now}. Re-read the stage description of the original, "
            f"count the stages from the input register to the output register and write the latency cycle count in section 6 as (required). "
            f"The per-stage text of the original and the latency of provided modules override this number. "
            f"If you decide otherwise, leave the reason in section 10 as `- Q-xx [LESSON]`"]


def prompt_stage_depth(prompt_text: str) -> tuple[int | None, str | None]:
    """Guess the pipeline depth of a fixed-latency design from a list of stage-numbered registers (sign_1 ~ sign_20) or "N-stage pipeline".
    (None, None) if neither fixed latency nor pipeline is mentioned."""
    if not re.search(rf"fixed[- ]latency|pipelin|{ko_input.FIXED_LATENCY}|{ko_input.PIPELINE}", prompt_text, re.I):
        return None, None
    best, why = 0, None
    for m in re.finditer(rf"\b(\d+)[- ]stage\s+pipeline|\bpipeline\s+(?:of|with)\s+(\d+)\s+stages?|{ko_input.STAGE_PIPELINE}", prompt_text, re.I):
        n = int(next(g for g in m.groups() if g))
        if n > best:
            best, why = n, f'"{m.group(0)}" in prompt.txt'
    stems: dict[str, set[int]] = {}
    for m in re.finditer(r"\b([A-Za-z]\w*?)_(\d{1,3})\b", prompt_text):
        stems.setdefault(m.group(1), set()).add(int(m.group(2)))
    for stem, nums in stems.items():
        if len(nums) >= 3 and max(nums) > best:
            best, why = max(nums), f"stage-numbered registers {stem}_{min(nums)} ~ {stem}_{max(nums)} in prompt.txt"
    stages = {int(m.group(1)) for m in _STAGE_ANNOT_RE.finditer(prompt_text)}
    if len(stages) >= 2:
        n = max(stages) + (1 if min(stages) == 0 else 0)          # Stage-0 ~ Stage-2 is 3 stages
        if n > best:
            best, why = n, f"registers prompt.txt numbers by stage (Stage-{min(stages)} ~ Stage-{max(stages)})"
    return (best, why) if best else (None, None)


_EDGE_DETECT_RE = re.compile(rf"\b(edge[- ]detect\w*|positive\s*edge|negative\s*edge|{ko_input.EDGE_DETECT})\b", re.I)


def edge_detection_hint(prompt_text: str) -> str | None:
    """For modules that require edge detection or a one-cycle pulse output, give a standard synchronous one-cycle registered pulse timing hint."""
    if _EDGE_DETECT_RE.search(prompt_text):
        return ("edge detection timing: prompt.txt requires edge detection or a one-cycle pulse output, so specify in sections 5 and 6 a "
                "standard one-cycle synchronous registered pulse (registered to 1 at the clock edge Tn that samples the transition and held for one cycle until Tn+1), "
                "with no unnecessary two-stage shift delay (starting at Tn+1) and no combinational output wired directly from the input.")
    return None


_UPPER_ID_RE = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b")


def config_macros(prompt_text: str, incdirs: list[Path], defines: dict[str, str], header_text: str) -> dict[str, list[str]]:
    """Split the configuration macros the prompt mentions into defined and undefined according to what the provided includes and header know (`ifdef checks or commented-out `define).
    Grading compiles the reference with the provided includes, so the configuration of an undefined macro is the correct one (30 problems such as ChipVerilog or1200_sb)."""
    texts = [header_text]
    for d in incdirs:
        for f in sorted(Path(d).glob("*")):
            if f.is_file() and f.suffix in (".v", ".vh", ".sv", ".svh"):
                texts.append(f.read_text(encoding="utf-8", errors="replace"))
    blob = "\n".join(texts)
    defined = set(re.findall(r"^\s*`define\s+(\w+)", blob, re.M)) | set(defines)
    # evidence that a name is a configuration macro: a name the include checks with `ifdef or comments out, or one the prompt calls "X is (not) defined/enabled/disabled"
    known = set(re.findall(r"`(?:ifdef|ifndef|elsif)\s+(\w+)", blob)) | set(re.findall(r"^\s*//\s*`define\s+(\w+)", blob, re.M)) | defined
    known |= set(re.findall(r"\b([A-Z][A-Z0-9_]+)\b[^.\n]{0,40}?\b(?:is|are|be|when|if|unless)\b[^.\n]{0,20}?"
                            r"\b(?:defined|undefined|enabled|disabled|commented out|not set|set)\b", prompt_text))
    mentioned = [m for m in dict.fromkeys(_UPPER_ID_RE.findall(prompt_text)) if m in known]
    return {"undefined": [m for m in mentioned if m not in defined], "defined": [m for m in mentioned if m in defined]}



# ---- preserving the original (compensates SPEC compression loss) ----------------------------------------------------
# In 63 ChipVerilog haiku problems the SPEC was a median 27% shorter than the original, over half of the bit-field notations disappeared, and internal registers
# named by the original (3 of 208 left in fpu_addsub_pipeline) and outputs left "undefined" (or1200_sprs to_wbmux) led to equivalence failures.
# Compensation: (1) append the whole original after the SPEC as an appendix so every agent sees it, (2) forbid undefined outputs,
# (3) measure how many original identifiers, bit ranges and values survive in the SPEC and rewrite once after the first draft, and (4) give the list of named registers in notes.
APPENDIX_HEAD = "## Appendix A. Original specification"
APPENDIX_NOTE = """\
This appendix is the benchmark's original specification (`prompt.txt`) copied verbatim. The SPEC in sections 1–10 is the contract; if the two conflict, SPEC sections 5–9 take precedence.
Details the SPEC summarized or omitted (register bits, address/command decodes, internal registers and stage organization, default values, operation flow) are implemented
and verified according to this original. External grading compares all outputs against a reference built from this original. The SPEC checker does not read the appendix as sections or requirements.
"""
_IDENT_RE = re.compile(r"(?<![\w`.])[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b")
_BITS_RE = re.compile(r"\b\w+\[\d+(?::\d+)?\]")
_LIT_RE = re.compile(r"\b\d+'[hbdoHBDO][0-9a-fA-F_xXzZ?]+\b|\b0x[0-9a-fA-F]+\b")
_NAMED_REG_RE = re.compile(r"(?<![\w`.])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*_\d+\b")
_UNDEF_EXEMPT_RE = re.compile(r"reset|initial|simulation start|first value|power", re.I)
COVERAGE_MIN = 0.8
COVERAGE_MIN_TOKENS = 10


def with_prompt_appendix(spec_text: str, prompt_text: str) -> str:
    """Append the original specification after the SPEC as an appendix (replace it if present: idempotent)."""
    body = spec_text.split("\n" + APPENDIX_HEAD, 1)[0].rstrip()
    if body.startswith(APPENDIX_HEAD):
        body = ""
    return f"{body}\n\n{APPENDIX_HEAD}\n\n{APPENDIX_NOTE}\n{prompt_text.rstrip()}\n"


def strip_prompt_appendix(spec_text: str) -> str:
    return spec_text.split("\n" + APPENDIX_HEAD, 1)[0]


def prompt_tokens(prompt_text: str, top: str = "") -> set[str]:
    """Tokens of the original that must remain in the SPEC: underscore identifiers, bit range notations, sized numeric literals (excluding 1-bit) and hex numbers."""
    toks = set(_IDENT_RE.findall(prompt_text)) | set(_BITS_RE.findall(prompt_text)) | set(_LIT_RE.findall(prompt_text))
    toks -= {top}
    return {t for t in toks if len(t) >= 3 and not re.fullmatch(r"[A-Za-z]_[A-Za-z]", t) and not t.endswith((".v", ".sv"))
            and not re.fullmatch(r"1'[bB][01xXzZ?]", t)}


def _token_present(tok: str, body: str) -> bool:
    if tok in body:
        return True
    # `name[N:0]` notates the full port width. Table 3 writes the width separately as `logic [N:0]`, so the name being there counts as kept.
    # partial ranges (`doutb[19:1]`, `TTCR[31:28]`) must remain as they are
    m = re.fullmatch(r"(\w+)\[(\d+):0\]", tok)
    return bool(m) and re.search(rf"(?<![A-Za-z0-9_]){re.escape(m.group(1))}(?![A-Za-z0-9_])", body) is not None


def prompt_coverage(prompt_text: str, spec_text: str, top: str = "") -> dict[str, Any]:
    """Ratio of original tokens that remain verbatim in the SPEC (excluding the appendix), and the list of missing ones."""
    body = strip_prompt_appendix(spec_text)
    toks = prompt_tokens(prompt_text, top)
    missing = sorted(t for t in toks if not _token_present(t, body))
    total = len(toks)
    return {"total": total, "found": total - len(missing), "ratio": (total - len(missing)) / total if total else 1.0, "missing": missing}


_NAMED_INST_RE = re.compile(r"\b(?:instantiated|instanced)\s+as\s+`?([A-Za-z_][A-Za-z0-9_]*)`?|\binstance\s+(?:named|called)\s+`?([A-Za-z_][A-Za-z0-9_]*)`?")


def named_instances(prompt_text: str) -> list[str]:
    """Submodule instances the original names ("the data_mem module is instantiated as dmem"). The original TB reads them by hierarchical path."""
    return sorted({a or b for a, b in _NAMED_INST_RE.findall(prompt_text)})


def named_registers(prompt_text: str, top: str = "") -> list[str]:
    """Internal registers and stages the original names and describes (identifiers with numeric suffix: sum_2, exponent_3, sign_20). Port names come from the header."""
    return sorted({t for t in _NAMED_REG_RE.findall(prompt_text) if t != top and len(t) >= 3})


UNDEFINED_TAG = "[bench check] UNDEFINED_OUTPUT"
_UNDEF_QUOTE_RE = re.compile(r'["“]([^"“”]*undefined[^"“”]*)["”]', re.I)


def undefined_output_errors(spec_text: str, top_l1: dict, prompt_text: str = "") -> list[str]:
    """Requirements in sections 5-7 that leave an output port value undefined. Exceptions: outputs before the first value in domains without reset, sentences that mention reset ports (only one side reset, etc.),
    and sentences quoting an "undefined" clause of the original."""
    from pipeline.spec.parse import mentions, parse

    outs: list[str] = []
    for p in top_l1.get("ports", []):
        for sgl in (p["signals"] if "bundle" in p else [p]):
            if sgl.get("dir") == "output":
                outs.append(sgl["name"])
    resets = [d["reset"]["port"] for d in top_l1.get("domains", []) if (d.get("reset") or {}).get("port")]
    prompt_words = " ".join(prompt_text.split()).lower()
    errs = []
    for r in parse(spec_text).requirements:
        if r.section not in (5, 6, 7) or r.level != "undefined" or _UNDEF_EXEMPT_RE.search(r.text):
            continue
        if any(re.search(rf"(?<![A-Za-z0-9_]){re.escape(p)}(?![A-Za-z0-9_])", r.text) for p in resets):
            continue
        if any(" ".join(q.split()).lower() in prompt_words for q in _UNDEF_QUOTE_RE.findall(r.text)):
            continue
        hit = [o for o in outs if mentions(o).search(r.text)]
        if hit:
            errs.append(f"{UNDEFINED_TAG} {r.id}: leaves the value of output {', '.join(hit)} undefined. Grading compares every output, so "
                        "fix the default the original implies (0 for an unselected or unmapped read within the access cycle; register outputs hold the last value outside update cycles; "
                        "data passes through when no conversion applies; registers hold without a write condition; reserved bits store the written value unless stated otherwise) "
                        "as (required) and leave the reason in section 10 [LESSON]")
    return errs


def coverage_errors(prompt_text: str, spec_text: str, top: str, minimum: float = COVERAGE_MIN) -> list[str]:
    cov = prompt_coverage(prompt_text, spec_text, top)
    if cov["total"] < COVERAGE_MIN_TOKENS or cov["ratio"] >= minimum:
        return []
    shown = cov["missing"][:40]
    more = f" and {len(cov['missing']) - len(shown)} more" if len(cov["missing"]) > len(shown) else ""
    return [f"[bench check] PROMPT_COVERAGE: {cov['found']}/{cov['total']} ({cov['ratio']:.0%}) of the identifiers, bit ranges and values of the original remain in the SPEC "
            f"(minimum {minimum:.0%}). Carry the missing items into the section 5 decode tables, section 7 boundary conditions or section 9 required structure: {', '.join(shown)}{more}"]


def undeclared_edge_errors(spec_path: Path) -> list[str]:
    """The SPEC writes `posedge X` / `negedge X` for an input that section 2 does not declare as a clock: nothing downstream can build that edge."""
    from pipeline.spec.l1 import block_top_l1
    from pipeline.spec.parse import load as load_spec
    try:
        l1, _ = block_top_l1(load_spec(spec_path))   # clock and reset ports come from section 2 and are not in `ports`
    except Exception:   # unreadable tables are reported by the gate
        return []
    inputs = {s["name"] for p in l1.get("ports", []) for s in p.get("signals", [p]) if s.get("dir") == "input"}
    inputs -= {d["clock"] for d in l1.get("domains", [])}   # a bundle signal stays listed in `ports` even when it is a clock
    used = {n for _, n in _EDGE_RE.findall(strip_prompt_appendix(spec_path.read_text(encoding="utf-8")))}
    return [f"[bench check] EDGE_DOMAIN: the SPEC uses the edge of `{n}`, but section 2 declares no clock domain with that clock port. Add a domain row "
            f"(clock port `{n}`, reset port `none`) to section 2 and give `{n}` that domain in section 3" for n in sorted(used & inputs)]


def bench_spec_check(top_l1: dict, prompt_text: str, top: str):
    """SpecWriter exit check: the existing spec_gate (header interface comparison + natural-language domain decision allowed in section 2) + no undefined outputs (always) + original coverage (rewrite only once after the first draft)."""
    base = spec_writer.check(top_l1, allow_domain_refine=True)
    calls = [0]

    def _check(work: Path) -> list[str]:
        calls[0] += 1
        errs = base(work)
        p = work / OUT
        if not p.exists():
            return errs
        text = p.read_text(encoding="utf-8")
        errs += undefined_output_errors(text, top_l1, prompt_text)
        errs += clock_table_errors(text)
        if calls[0] == 1:   # asked once: a SPEC that still cannot satisfy them is not thrown away
            errs += undeclared_edge_errors(p)
            errs += coverage_errors(prompt_text, text, top)
            errs += latency_hint_errors(text, prompt_text)
        return errs
    return _check


HEADER_OUT = "out/header.sv"
HEADER_TASK = """\
# Task: write the module header for benchmark problem {top}

You are the HeaderWriter agent of an RTL generation pipeline. Looking only at the benchmark natural-language specification (`prompt.txt`), write the header of module `{top}`
(an empty module with only port and parameter declarations) to `{out}`. This header becomes the interface contract the testbench instantiates.

## Inputs
- `prompt.txt`: the original benchmark natural-language specification (provided documents, if any, are appended after it)
- `cells/`: provided reusable submodule RTL (only if present). Write the top module's ports as the specification states; do not lift submodule ports as-is

## What to do
- Write only `module {top} #(parameters) (ports); endmodule` to `{out}` (ANSI style, no body, no `timescale or `include).
- Port names, directions, widths and order, and parameter names and defaults, follow the specification's interface tables, port lists and signal descriptions exactly.
  Do not rename, drop or add. Do not add ports the specification does not mention (debug, optional).
- If a width is given by a parameter, write it as a parameter expression like `[WIDTH-1:0]`. Write 1-bit signals whose width the specification does not state without a width.
- A parameter the specification defines from other parameters (`NBW_SUM = NBW_A + NBW_B`) has that expression as its default, not the
  number it gives with the default values: the testbench changes the other parameters.
- Use Verilog-2001 syntax such as `input [7:0] a`, `output reg [7:0] b` (the grader is Icarus Verilog). Do not use `logic`.
- Record parts that can be read two ways as comments `// Q: ...` after `endmodule`.
- Mark clock and reset ports after `endmodule`, one line each: `// @clock <port> posedge|negedge`,
  `// @reset <port> active-low|active-high async|sync`. Write them as the specification states; for what it does not state, follow standard convention but record it in `// Q:`.
  If the specification does not state whether the reset is synchronous or asynchronous, write `async`.

## Rules
- Do not create or modify files other than `{out}`.
"""

_TERM = r"(?:\$clog2\s*\(\s*\w+\s*\)|[A-Za-z_]\w*|\d+)"


def flattened_parameters(prompt_text: str, defaults: dict[str, str]) -> list[tuple[str, str]]:
    """(name, expression) of parameters written as a number although the prompt defines them from other parameters (`NAME = A + B`).
    Reported only when the expression gives that number with the header defaults, so a prompt that only shows another configuration is not followed."""
    values = {k: int(v) for k, v in defaults.items() if re.fullmatch(r"\d+", v)}
    out = []
    for name, value in values.items():
        for m in re.finditer(rf"\b{re.escape(name)}\b[`*]*\s*=\s*[`*]*({_TERM}(?:[ \t]*[-+*/][ \t]*{_TERM})*)", prompt_text):
            expr = m.group(1)
            ids = set(re.findall(r"(?<!\$)\b[A-Za-z_]\w*", expr))
            if not ids or not ids <= set(values) - {name}:
                continue
            py = re.sub(r"\b[A-Za-z_]\w*", lambda w: str(values.get(w.group(0), w.group(0))), expr.replace("$clog2", "_c")).replace("/", "//")
            try:
                got = eval(py, {"__builtins__": {}}, {"_c": lambda x: (x - 1).bit_length()})
            except (SyntaxError, NameError, ZeroDivisionError):
                continue
            if got == value:
                out.append((name, expr))
                break
    return out


def edges_named(text: str, clock_re: str) -> set[str]:
    """Edges ("pos", "neg") of one clock that the text names: "positive edge of clk", "negedge clk", "both edges of clk"."""
    t = _strip_md(text).lower()
    out = set()
    for kind, words, kw in (("pos", "rising|positive", "posedge"), ("neg", "falling|negative", "negedge")):
        if re.search(rf"(?:{words})[- ]edges?\s+of\s+(?:the\s+)?(?:input\s+|source\s+)?(?:clock\s+)?{clock_re}\b|\b{kw}\s+{clock_re}\b", t):
            out.add(kind)
    if re.search(rf"(?:both|double)[- ](?:the\s+)?(?:clock\s+)?edges?\s+of\s+(?:the\s+)?(?:clock\s+)?{clock_re}\b", t):
        out |= {"pos", "neg"}
    return out


def clock_table_errors(spec_text: str) -> list[str]:
    """Sections 5-7 use both edges of a clock but the section 2 table declares a domain for only one of them."""
    body = strip_prompt_appendix(spec_text)
    sec = lambda n: (re.search(rf"^## {n}\..*?(?=^## |\Z)", body, re.M | re.S) or [""])[0]
    table: dict[str, set[str]] = {}
    for row in sec(2).splitlines():
        cells = [c.strip(" `") for c in row.strip().strip("|").split("|")]
        if len(cells) > 2 and cells[2].lower() in ("rising", "falling"):
            table.setdefault(cells[1], set()).add("pos" if cells[2].lower() == "rising" else "neg")
    used = sec(5) + sec(6) + sec(7)
    errs = []
    for clock, declared in table.items():
        named = edges_named(used, re.escape(clock.lower()))
        if named == {"pos", "neg"} and declared != named:
            errs.append(f"[bench check] CLOCK_EDGES: sections 5-7 use both edges of {clock}, but section 2 declares only the "
                        f"{'rising' if 'pos' in declared else 'falling'} edge. Add the other domain (`<name>_neg` for the falling edge) "
                        "to section 2, or correct the requirements")
    return errs


def header_check(top: str, prompt_text: str = "", required: list[str] = ()):
    def _check(work: Path) -> list[str]:
        text = (work / HEADER_OUT).read_text(encoding="utf-8", errors="replace")
        errs: list[str] = []
        if re.search(r"^\s*(always|assign|initial)\b", text, re.M):
            errs.append("the header has a body (always/assign/initial): write only the port and parameter declarations")
        tree = pyslang.SyntaxTree.fromText(text)
        comp = pyslang.Compilation()
        comp.addSyntaxTree(tree)
        diags = [d for d in comp.getAllDiagnostics() if d.isError()]
        if diags:
            errs.append("the header does not parse: " + "; ".join(str(d.code) for d in diags[:3]))
        tops = [i for i in comp.getRoot().topInstances if i.name == top]
        if not tops:
            errs.append(f"the module name is not {top!r}")
        elif not [p for p in tops[0].body.portList if p.kind == pyslang.SymbolKind.Port]:
            errs.append("there are no ports")
        if tops:
            errs += [f"port {n} is required by the specification and is missing" for n in required if not _named(n, text)]
            defaults = {m.group(1): m.group(2) for m in re.finditer(r"\bparameter\b[^=,;()]*?\b(\w+)\s*=\s*([^,;)\n]+?)\s*(?=[,;)\n])", text)}
            errs += [f"parameter {n}: the specification defines it from other parameters, so write the default as `{e}`, not as a number"
                     for n, e in flattened_parameters(prompt_text, defaults)]
        return errs
    return _check


def attachment_inputs(attachments: list[str]) -> dict[str, Path]:
    """Map the figures referenced by the specification (attachments) to figures/<name> and to their original relative paths (figures/<subfolder>/<name>, readme_files/..., docs/images/..., etc.)."""
    out: dict[str, Path] = {}
    for f in attachments:
        p = Path(f)
        if not p.exists():
            continue
        out[f"figures/{p.name}"] = p
        parts = p.parts
        for anchor in ("figures", "readme_files", "docs", "Doc", "Docs", "images"):
            if anchor in parts:
                idx = len(parts) - 1 - parts[::-1].index(anchor)
                rel = "/".join(parts[idx:])
                out[rel] = p
                if anchor != "figures":
                    out[f"figures/{'/'.join(parts[idx + 1:])}"] = p
                break
    return out


def ensure_header(item: BenchItem, work_dir: Path, roles: roles_mod.Roles, isolate: bool = True,
                  missing: list[dict] = ()) -> TaskResult | None:
    """For problems without a header (CVDP), the HeaderWriter agent writes one from the prompt alone. A written header is kept in work_dir and not rewritten.
    The testbench (grading criterion) is not used for header writing, following the official setup."""
    out = Path(work_dir).resolve() / "header_writer" / "header.sv"
    if item.header_sv.strip() and not (item.header_from_rtl and (out.exists() or missing)):
        return None
    if out.exists():
        item.header_sv = str(out)
        return None
    inputs: dict[str, str | Path] = {"prompt.txt": item.prompt_text}
    for c in item.cells:
        if Path(c).exists():
            inputs[f"cells/{Path(c).name}"] = Path(c)
    inputs.update(attachment_inputs(item.attachments))
    text = HEADER_TASK.format(top=item.top, out=HEADER_OUT)
    if missing:
        inputs["missing_ports.json"] = json.dumps(list(missing), ensure_ascii=False, indent=1)
        if (old := out.with_name("header.first.sv")).exists():
            inputs["header.first.sv"] = old
        text += ("\n## Revision\nAn earlier header (`header.first.sv`, when present) lacked the ports listed in `missing_ports.json`. Keep its ports and parameters and "
                 "declare the missing ones too, with the direction and width the specification gives.\n")
    task = Task("spec_writer", f"bench_header/{item.id}", text, inputs=inputs,
                outputs=[HEADER_OUT], write_scope=["out/"], tools=False)
    task.isolate = isolate
    cfg = roles.agents.get("spec_writer") or roles.agents.get("verifier")
    if isolate:
        from pipeline.agents.task import RUNS
        import hashlib
        key = hashlib.sha256(str(out).encode()).hexdigest()[:8]
        agent_work, run_root = RUNS / f"bench-header-{item.id}-{key}", RUNS
    else:
        agent_work, run_root = out.parent / "agent_work", None
    res = run_task(cfg, task, agent_work, check=header_check(item.top, item.prompt_text, [f["port"] for f in missing]), retries=roles.limits.get("agent_retries", 2), run_root=run_root)
    if not res.ok:
        raise RuntimeError(f"header writing failed: {res.errors[:3]}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(Path(res.outputs[HEADER_OUT]).read_text(encoding="utf-8"), encoding="utf-8")
    item.header_sv = str(out)
    return res


def add_table_ports(header: str, raw_header: str, prompt_text: str, top: str, lessons: list[str]) -> str:
    """Add to the ANSI header the ports that are in the original IO table but missing from the header (RealBench sd_controller_wb: the grading TB connects them).

    Only for the Block Top's table: at least 80% of the table ports must be in the header and at least half of the header ports must be in the table (submodule tables are filtered out).
    Only rows with direction input/output and a numeric width are added. Names already in the original header (dropped by ifdef) are not added."""
    m = re.search(rf"\bmodule\s+{re.escape(top)}\b.*?\n\s*\)\s*;", header, re.S)
    if not m:
        return header
    have = set(re.findall(r"^\s*(?:input|output|inout)\b[^\n]*?\b([A-Za-z_]\w*)\s*,?\s*(?://.*)?$", m.group(0), re.M))
    if not have:
        return header
    new: dict[str, str] = {}
    for block in re.findall(r"(?:^[ \t]*\|.*\n?)+", prompt_text, re.M):
        rows = [[c.strip().strip("`*") for c in line.strip().strip("|").split("|")] for line in block.strip().splitlines()]
        head = [c.lower() for c in rows[0]]
        cols = {k: next((i for i, h in enumerate(head) if re.search(pat, h)), None)
                for k, pat in (("dir", rf"direction|port type|i/o|{ko_input.COLUMN_DIRECTION}"), ("width", rf"width|size|bit|{ko_input.COLUMN_WIDTH}"), ("name", rf"name|signal|{ko_input.COLUMN_NAME}"))}
        if None in cols.values():
            continue
        ports = [(r[cols["dir"]].lower(), r[cols["name"]], r[cols["width"]]) for r in rows[2:] if len(r) == len(head)]
        ports = [p for p in ports if p[0] in ("input", "output") and re.fullmatch(r"[A-Za-z_]\w*", p[1])]
        matched = sum(name in have for _, name, _ in ports)
        if not ports or matched < 0.8 * len(ports) or matched < 0.5 * len(have):
            continue
        for d, name, width in ports:
            if name not in have and width.isdigit() and int(width) > 0 and not re.search(rf"\b{re.escape(name)}\b", raw_header):
                rng = f" [{int(width) - 1}:0]" if int(width) > 1 else ""
                new.setdefault(name, f"    {d}{rng} {name}")
    if not new:
        return header
    lessons.append(f"[header supplement] added ports found in the I/O table of the original but missing from header.sv: {', '.join(new)} (direction and width from the table; user check needed).")
    body = header[m.start():m.end()]
    cut = body.rfind(")")
    body = body[:cut].rstrip() + ",\n" + ",\n".join(new.values()) + "\n" + body[cut:]
    return header[:m.start()] + body + header[m.end():]


def extract_header_l1(item: BenchItem, work_dir: Path) -> tuple[dict, str, dict]:
    """Deterministically extract the Block Top L1, the Markdown tables of sections 2-4 (`tables.md`) and `notes.json` from the module header SV and the prompt."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_text = _read_header_text(item.header_sv)
    lessons: list[str] = list(item.eval.extra.get("header_lessons", []))   # record of header fixes made by the adapter (ChipVerilog i2c)
    clean_hdr = strip_to_header(raw_text, item.top, lessons)
    incdirs = [Path(p).resolve() for p in item.incdirs]
    cells = [Path(p).resolve() for p in item.cells if Path(p).exists()]
    # if a provided cell has `timescale and the header does not, slang rejects it with MissingTimeScale (CVDP gcd): put the cell's directive before the header
    if "`timescale" not in clean_hdr:
        for c in cells:
            if m := re.search(r"^\s*`timescale\b.*$", c.read_text(encoding="utf-8", errors="replace"), re.M):
                clean_hdr = m.group(0).strip() + "\n" + clean_hdr
                break
    # if the header uses a macro whose definition is only in a cell's `include (ChipVerilog IF_stage `PC_WIDTH, mips_16_defs.v), the definition disappears in the extraction path
    # without cells (used only when slang rejects the cells). Put the cells' `include lines that the header lacks before the header
    if re.search(r"`(?!timescale|include|define|ifdef|ifndef|else|elsif|endif|undef)[A-Za-z_]\w*", clean_hdr):
        incs: list[str] = []
        for c in cells:
            for m in re.finditer(r'^\s*`include\s+"([^"]+)"', c.read_text(encoding="utf-8", errors="replace"), re.M):
                ln = m.group(0).strip()
                # only files that can be found (include path or next to the cell). Adding an include that is not found breaks a working extraction
                found = any((d / m.group(1)).is_file() for d in [*incdirs, c.parent])
                if found and ln not in clean_hdr and ln not in incs:
                    incs.append(ln)
        if incs:
            clean_hdr = "\n".join(incs) + "\n" + clean_hdr
    clean_hdr = add_table_ports(clean_hdr, raw_text, item.prompt_text, item.top, lessons)
    (work_dir / "header.sv").write_text(clean_hdr, encoding="utf-8")

    # clock edge and reset polarity/synchrony are decided only from the prompt and header. No hints are taken from the reference RTL (fair comparison between engines)
    # code whose sensitivity lists are read: provided cells and CVDP context RTL (the reference RTL is not included)
    code_files = [*cells, *[Path(c) for c in item.eval.extra.get("context_rtl", [])]]
    code_texts = [f.read_text(encoding="utf-8", errors="replace") for f in code_files if Path(f).is_file()]
    aug_file = _inject_dummy_seq_if_empty(clean_hdr, item.top, item.prompt_text, incdirs, item.defines, item.params, work_dir, lessons=lessons,
                                          code_texts=code_texts, header_raw=raw_text)

    inp = Inputs([*cells, aug_file], item.top, dict(item.params), incdirs, dict(item.defines))
    r1_res = r1_mod.run(inp, work_dir)
    cell_names = {c.name for c in cells}
    if cells and (rej := r1_res.get("rejects")) and all(r.get("file") in cell_names for r in rej):
        # only the provided cell is rejected by slang (ChipVerilog fpu: fpu_div.v re-declares an ANSI port as `reg` in the body; iverilog and official grading accept it).
        # the header extracts without cells, so extract again without them and still use the cells for generation and grading
        lessons.append(f"[header extraction] slang rejects provided cell(s) {sorted({r['file'] for r in rej})}, so the header was extracted without cells: "
                       f"{rej[0].get('message', '')[:120]}")
        r1_res = r1_mod.run(Inputs([aug_file], item.top, dict(item.params), incdirs, dict(item.defines)), work_dir)
    if r1_res.get("rejects") or not r1_res.get("ok"):
        raise RuntimeError(f"R1 header extraction failed: {r1_res.get('rejects') or r1_res.get('validate')}")

    irs = {p.name.removesuffix(".ir.json"): json.loads(p.read_text(encoding="utf-8"))
           for p in sorted((work_dir / "r1" / "ir").glob("*.ir.json"))}
    req = r2_mod.make_request(r1_res, irs)

    # R2 unattended automatic answers
    answers: dict[str, str] = {}
    top_doms = irs[item.top].get("domains", [])
    default_dom = top_doms[0]["name"] if top_doms else "async"
    for q in req["items"]:
        qid, kind = q["id"], q["kind"]
        if kind == "freq":
            answers[qid] = "100"
        elif kind == "relation":
            answers[qid] = "async"
        elif kind == "protocol":
            sigs = q.get("signals", [])
            answers[qid] = "valid_ready" if len(sigs) >= 3 else "none"
        elif kind == "review":
            if q.get("port"):
                answers[qid] = default_dom
            else:
                answers[qid] = "ok"

    errs = r2_mod.set_answers(req, answers)
    if errs:
        raise RuntimeError(f"R2 answer setup error: {errs}")
    applied_irs, apply_errs = r2_mod.apply(req, r1_res, irs)
    if apply_errs:
        raise RuntimeError(f"R2 apply error: {apply_errs}")

    top_ir = applied_irs[item.top]
    # header `define macros become local parameters in R1. SPEC tables (section 4) do not hold local parameters, so
    # replace macro names in port types with their values (ChipVerilog cordic `XY_BITS, or1200 `OR1200_OPERAND_WIDTH)
    local_vals = {p["name"]: str(p["default"]) for p in top_ir.get("params", []) if p.get("local")}

    def _fold_widths(t: str) -> str:
        # fold constant widths where expanded macros pile up long nested parentheses into numbers (agents break them when copying)
        def fold(m: re.Match) -> str:
            expr = m.group(1)
            if "(" not in expr or "**" in expr:
                return m.group(0)
            try:
                return f"[{eval(expr.replace('/', '//'), {'__builtins__': {}})}:0]"
            except (SyntaxError, ZeroDivisionError, TypeError):
                return m.group(0)
        return re.sub(r"\[([0-9+\-*/() ]+):0\]", fold, t)

    def _resolve(t: str) -> str:
        # local parameters referenced come first. Substitute from the back so macro names inside values are substituted too
        for name, val in reversed(list(local_vals.items())):
            if re.search(rf"\b{re.escape(name)}\b", t):
                t = re.sub(rf"\b{re.escape(name)}\b", val if re.fullmatch(r"\d+", val) else f"({val})", t)
                lessons.append(f"header macro width: {name} in port types was written into the SPEC as value {val} (changing the macro requires changing the SPEC).")
        return _fold_widths(t)

    def _port(p: dict) -> dict:
        q = {k: v for k, v in p.items() if k not in ("kind", "reset")}
        if "type" in q:
            q["type"] = _resolve(q["type"])
        return q

    top_l1 = {
        "module": top_ir["module"],
        "role": "block_top",
        "params": [p for p in top_ir.get("params", []) if not p.get("local")],
        "domains": top_ir.get("domains", []),
        "ports": [
            _port(p) if "bundle" not in p else {**p, "signals": [_port(s) for s in p["signals"]]}
            for p in top_ir.get("ports", [])
        ],
    }
    tables = spec_tables.tables_md(top_l1)
    # conflicts between the prompt body and header parameters and stage hints for fixed-latency designs are found deterministically and left as LESSONs so the writer cannot miss them
    conflicts = prompt_param_conflicts(item.prompt_text, top_l1["params"])
    lessons.extend(conflicts)
    depth, depth_why = latency_hint(item.prompt_text)
    if depth:
        lessons.append(f"latency estimate: {depth_why} suggests {depth} stages. This is a guess: a latency or per-stage timing prompt.txt states, and the "
                       f"latency of provided modules, override it. The user should confirm it.")
    edge_hint = edge_detection_hint(item.prompt_text)
    if edge_hint:
        lessons.append(edge_hint)
    cfg_macros = config_macros(item.prompt_text, incdirs, item.defines, raw_text)
    if cfg_macros["undefined"]:
        lessons.append(f"configuration macros: {', '.join(cfg_macros['undefined'])}, mentioned by prompt.txt, is not defined in the provided includes "
                       "(commented out). The reference is compiled without the macro, so implement the not-defined configuration and "
                       "leave the behavior of the defined side out of scope.")
    notes = {
        "benchmark": item.benchmark,
        "id": item.id,
        "category": item.category,
        "params": item.params,
        "defines": item.defines,
        "macros": r1_res.get("macros", {}),
        "cells": [Path(c).name for c in item.cells],
        "param_conflicts": conflicts,
        "stage_depth_hint": depth,
        "config_macros": cfg_macros,
        "figures": [Path(f).name for f in item.attachments],
        "named_registers": named_registers(item.prompt_text, item.top),
        "named_instances": named_instances(item.prompt_text),
        "lessons": list(dict.fromkeys(lessons)),
    }
    (work_dir / "top.l1.json").write_text(json.dumps(top_l1, ensure_ascii=False, indent=2), encoding="utf-8")
    (work_dir / "tables.md").write_text(tables, encoding="utf-8")
    (work_dir / "notes.json").write_text(json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8")
    return top_l1, tables, notes


def make_bench_spec_task(item: BenchItem, tables: str, header_text: str, notes: dict) -> Task:
    """BenchSpecWriter Task that never exposes the reference RTL and gives only the prompt, header and tables of sections 2-4."""
    inputs: dict[str, str | Path] = {
        "template.md": TEMPLATE,
        "tables.md": tables,
        "prompt.txt": item.prompt_text,
        "header.sv": header_text,
        "notes.json": json.dumps(notes, ensure_ascii=False, indent=2),
    }
    inputs.update(attachment_inputs(item.attachments))
    inputs.update(provided := provided_files(item.cells, item.incdirs))
    text = BENCH_SPEC_TASK.format(top=item.top, out=OUT) + (PROVIDED_NOTE if provided else "")
    return Task("spec_writer", f"bench_spec/{item.id}", text, inputs=inputs, outputs=[OUT], write_scope=["out/"])


REVIEW_OUT = "out/findings.json"
REVIEW_TASK = """\
# Task: compare a SPEC with the original specification, statement by statement

`prompt.txt` is the original specification of a hardware block. `spec.md` is a SPEC written from it; an RTL designer implements sections 1-9 of the SPEC.
`header.sv` is the fixed module header; its ports cannot be added by the designer.
`cells/timing.md`, when present, holds measured timing of modules the design is built with.
Go through `prompt.txt` one statement at a time (sentences, list items, table rows, code comments, waveform notes) and check that the SPEC says the same.

Report only:
- `missing`: behaviour, a condition, a timing or clock edge, a value, a name or a case that the original states and sections 1-9 do not carry.
- `contradiction`: sections 1-9 say something different from the original (replacing the edge of a signal the original names with sampling by the clock is one),
  or two places of the SPEC disagree about something the original states
  (for example the requirements use both clock edges and the section 2 table lists one).
- `added_condition`: the SPEC adds a condition to one the original states, or adds a stop, hold, saturation or ignore rule the original does not have
  (for example the original says a read happens when A and B, and the SPEC says when A and B and not C). `original` is the original's condition.
  A choice the SPEC makes where the original says nothing at all is not a finding.
- `timing`: a latency or a signal duration in the SPEC that disagrees with `cells/timing.md` (`original`: the sentence of prompt.txt about that operation).
- `port`: a port of the top module that `prompt.txt` requires (also by asking to add an output to an existing design) and `header.sv` does not declare.
  Add `"port": "<port name exactly as prompt.txt writes it>"` to such a finding.

Do not report style or wording, and apart from `added_condition` and `timing`, nothing about things the original does not state. Do not read anything outside the current directory and do not use web search.

Write `{out}`: {{"findings": [{{"kind": "missing|contradiction|added_condition|timing|port", "original": "<text copied verbatim from prompt.txt>", "problem": "<what the SPEC says instead or omits>"}}]}}
Write {{"findings": []}} when there is nothing to report. Write at most 15 findings, most important first.
"""


def _named(name: str, text: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_]\w*", name) and re.search(rf"\b{name}\b", text))


def missing_ports(findings: list[dict], header_text: str) -> list[dict]:
    """Port findings whose port the header really lacks."""
    return [f for f in findings if f["kind"] == "port" and not _named(f["port"], header_text)]


REVIEW_KINDS = ("missing", "contradiction", "added_condition", "timing", "port")


def review_check(prompt_text: str):
    squash = lambda s: " ".join(_strip_md(s).split()).lower()
    original = squash(prompt_text)

    def _check(work: Path) -> list[str]:
        try:
            items = json.loads((work / REVIEW_OUT).read_text(encoding="utf-8"))["findings"]
            bad = [n for n, it in enumerate(items) if it["kind"] not in REVIEW_KINDS or not str(it["problem"]).strip()
                   or it["kind"] == "port" and not _named(str(it.get("port", "")), prompt_text)
                   or not str(it["original"]).strip() or squash(str(it["original"])) not in original]
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
            return [f"cannot read the findings: {e}"]
        return [f"finding {n}: kind is {'|'.join(REVIEW_KINDS)} (a port finding names a `port` that prompt.txt writes), and original must be copied verbatim from prompt.txt"
                for n in bad]
    return _check


def review_spec(item: BenchItem, draft: str, header_text: str, cfg, agent_work: Path, run_root: Path | None, isolate: bool) -> list[dict]:
    """Statements of the original that the draft omits or contradicts. An unusable review is treated as no findings."""
    task = Task("spec_writer", f"bench_spec_review/{item.id}", REVIEW_TASK.format(out=REVIEW_OUT),
                inputs={"prompt.txt": item.prompt_text, "spec.md": strip_prompt_appendix(draft), "header.sv": header_text,
                        **{k: v for k, v in provided_files(item.cells, item.incdirs).items() if k == "cells/timing.md"}}, outputs=[REVIEW_OUT], write_scope=["out/"], tools=False)
    task.isolate = isolate
    res = run_task(cfg, task, agent_work, check=review_check(item.prompt_text), retries=1, run_root=run_root)
    if not res.ok:
        return []
    return json.loads(Path(res.outputs[REVIEW_OUT]).read_text(encoding="utf-8"))["findings"]


def generate_spec(item: BenchItem, work_dir: Path, roles: roles_mod.Roles, isolate: bool = True) -> tuple[Path | None, list[str], TaskResult]:
    """From a BenchItem: L1 extraction → BenchSpecWriter run → spec_gate verification, producing a frozen spec.md."""
    work_dir = Path(work_dir).resolve()
    header_res = ensure_header(item, work_dir, roles, isolate=isolate)
    top_l1, tables, notes = extract_header_l1(item, work_dir / "l1_extract")
    header_text = (work_dir / "l1_extract" / "header.sv").read_text(encoding="utf-8")

    task = make_bench_spec_task(item, tables, header_text, notes)
    task.isolate = isolate
    cfg = roles.agents.get("spec_writer") or roles.agents.get("verifier")
    if isolate:
        from pipeline.agents.task import RUNS
        import hashlib
        key = hashlib.sha256(str(work_dir).encode()).hexdigest()[:8]
        agent_work = RUNS / f"bench-spec-{item.id}-{key}"
        run_root = RUNS
    else:
        agent_work = work_dir / "spec_writer_work"
        run_root = None

    res = run_task(cfg, task, agent_work, check=bench_spec_check(top_l1, item.prompt_text, item.top),
                   retries=roles.limits.get("spec_retries", roles.limits.get("agent_retries", 2)), run_root=run_root)
    if header_res is not None:
        res.attempts += header_res.attempts
    # if only undefined outputs remain after all retries, proceed with a warning (better than finishing without trying the design)
    if not res.ok and not (res.errors and all(e.startswith(UNDEFINED_TAG) for e in res.errors)):
        return None, res.errors, res

    draft = Path(res.outputs[OUT]).read_text(encoding="utf-8")
    rounds: list[list[dict]] = []
    # review, revise, and review the revision once more: a finding can survive the first revision
    for n in range(roles.limits.get("spec_review", 2) if res.ok else 0):
        findings = review_spec(item, draft, header_text, cfg, agent_work.with_name(f"{agent_work.name}-review{n}"), run_root, isolate)
        rounds.append(findings)
        (work_dir / "spec_review.json").write_text(json.dumps({"findings": rounds[0], "after_revision": rounds[1:]}, ensure_ascii=False, indent=1),
                                                   encoding="utf-8")
        if not findings:
            break
        ports = missing_ports(findings, header_text)
        written = work_dir / "header_writer" / "header.sv"   # a header fixed by the benchmark or the specification is the interface and stays
        first = written.with_name("header.first.sv")
        if ports and (written.exists() or item.header_from_rtl) and not first.exists():
            first.parent.mkdir(parents=True, exist_ok=True)
            if written.exists():
                written.rename(first)
            else:
                first.write_text(_read_header_text(item.header_sv), encoding="utf-8")
            if not item.header_from_rtl:
                item.header_sv = ""
            extra = ensure_header(item, work_dir, roles, isolate=isolate, missing=ports)
            spec_out, errs, again = generate_spec(item, work_dir, roles, isolate=isolate)
            again.attempts += res.attempts + (extra.attempts if extra else 0)
            return spec_out, errs, again
        fix = make_bench_spec_task(item, tables, header_text, notes)
        fix.isolate = isolate
        fix.inputs["previous_spec.md"] = draft
        fix.inputs["review.json"] = json.dumps({"findings": findings}, ensure_ascii=False, indent=1)
        fix.text += ("\n## Revision\n`previous_spec.md` is your earlier draft and `review.json` lists statements of `prompt.txt` that it omits, "
                     "contradicts or narrows, and timing that disagrees with `cells/timing.md`. Start from the draft, fix each finding that `prompt.txt` really supports, and keep the rest unchanged.\n")
        fixed = run_task(cfg, fix, agent_work.with_name(f"{agent_work.name}-revise{n}"), check=bench_spec_check(top_l1, item.prompt_text, item.top),
                         retries=1, run_root=run_root)
        if not fixed.ok:   # a revision that does not pass the checks is dropped and the checked draft is used
            break
        draft, res = Path(fixed.outputs[OUT]).read_text(encoding="utf-8"), fixed

    spec_out = work_dir / "spec.md"
    # append the full original text as an appendix so Architect, Author, Verifier and Repair can find in the original the details missing from the SPEC
    spec_out.write_text(with_prompt_appendix(draft, item.prompt_text), encoding="utf-8")
    gate_errs = spec_writer.gate(spec_out, top_l1, allow_domain_refine=True)
    warns = undefined_output_errors(spec_out.read_text(encoding="utf-8"), top_l1, item.prompt_text)
    if warns:
        (work_dir / "spec_warnings.txt").write_text("\n".join(warns) + "\n", encoding="utf-8")
        print(f"[{item.id}] warning: proceeding with {len(warns)} undefined outputs left", flush=True)
    if not gate_errs:
        from pipeline.spec.l1 import block_top_l1
        from pipeline.spec.parse import load as load_spec
        final_l1, _ = block_top_l1(load_spec(spec_out))
        (work_dir / "l1_extract" / "top.l1.json").write_text(json.dumps(final_l1, ensure_ascii=False, indent=2), encoding="utf-8")
        (work_dir / "l1_extract" / "tables.md").write_text(spec_tables.tables_md(final_l1), encoding="utf-8")
    return (spec_out if not gate_errs else None), gate_errs, res
