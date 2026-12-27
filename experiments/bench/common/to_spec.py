"""벤치마크 입력 변환기 (BENCHMARK_PLAN 4.2절): 모듈 헤더 SV + 자연어 프롬프트 → L1 추출 → 2~4절 표 → 10개 섹션 spec.md."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pyslang

from experiments.bench.common.schema import BenchItem
from pipeline.agents import roles as roles_mod, spec_writer
from pipeline.agents.task import ROOT, Task, TaskResult, run_task
from pipeline.importer import r1 as r1_mod, r2 as r2_mod, spec_tables
from pipeline.importer.sources import Design, Inputs

TEMPLATE = ROOT / "docs" / "SPEC 작성 템플릿.md"
OUT = "out/spec.md"

# 앞 글자 하나 붙은 버스 클럭(pclk, hclk, aclk)도 클럭 이름으로 본다. 1비트 입력 포트에만 쓴다
CLK_RE = re.compile(r"(?:^[a-z]?|_|w|r)(clk|clock)(?:$|_|\d|[a-z])", re.I)
# 앞 글자 하나 붙은 버스 리셋(presetn, hresetn)은 n으로 끝날 때만 (preset 같은 값 적재 신호와 구분)
RST_RE = re.compile(r"(?:^|_|w|r|a|b|n)(a?rst_?n?|a?reset_?n?|clr|clear)(?:$|_|\d)|^[a-z](?:rst|reset)_?n$", re.I)


_SENS_RE = re.compile(r"\balways(?:_ff|_latch)?\s*@\s*\(([^)]*)\)")
_EDGE_RE = re.compile(r"\b(posedge|negedge)\s+([A-Za-z_]\w*)")
_ANNOT_CLK = re.compile(r"//\s*@clock\s+([A-Za-z_]\w*)(?:\s+(posedge|negedge))?", re.I)
_ANNOT_RST = re.compile(r"//\s*@reset\s+([A-Za-z_]\w*)((?:\s+[\w-]+)*)", re.I)


def _strip_md(text: str) -> str:
    """마크다운 강조·인라인 코드 기호(`*`, `` ` ``)만 제거하고 식별자 밑줄(`_`)은 보존한다."""
    return re.sub(r"[*`]+", "", text)


def clock_reset_evidence(ports: list[str], prompt_text: str, code_texts: list[str] = (), header_raw: str = "") -> dict:
    """이름이 아니라 쓰임새로 클럭·리셋을 찾는다.
    - 완성된 RTL 코드(`code_texts`)가 있는 경우: 코드의 감응 목록(`always @(posedge X or negedge Y)`)과 첫 if 조건에서 정규식으로 추출한다.
    - 완성된 RTL 코드가 없는 경우: 헤더 주석(`// @clock`, `// @reset`)과 자연어 프롬프트·문서의 포트 설명 구조(`port_line`, `port_doc_blocks`)에서 추출한다.
    정답 RTL과 테스트벤치는 보지 않는다. ports는 1비트 입력 포트.
    → {"clocks": {포트: "pos"|"neg"}, "resets": {포트: {"active": "low"|"high"|None, "async": bool|None}}, "why": {포트: 근거}}"""
    clocks: dict[str, str] = {}
    resets: dict[str, dict] = {}
    why: dict[str, str] = {}
    pset = set(ports)
    for m in _ANNOT_CLK.finditer(header_raw):
        if m.group(1) in pset:
            clocks[m.group(1)] = "neg" if (m.group(2) or "").lower() == "negedge" else "pos"
            why[m.group(1)] = "헤더 주석 @clock"
    for m in _ANNOT_RST.finditer(header_raw):
        if m.group(1) in pset and m.group(1) not in clocks:
            words = m.group(2).lower()
            resets[m.group(1)] = {"active": "low" if "low" in words else ("high" if "high" in words else None),
                                  "async": True if "async" in words else (False if "sync" in words else None)}
            why[m.group(1)] = "헤더 주석 @reset"
    # 감응 목록 정규식은 완성된 RTL 코드(code_texts)에만 적용한다 (자연어 프롬프트의 예시 문구는 코드가 아님)
    for text in code_texts:
        text = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))
        for m in _SENS_RE.finditer(text):
            # 클럭·리셋 구분은 감응 목록 전체로 하고, 결과는 최상위 포트와 이름이 같은 신호에만 쓴다
            # (셀의 클럭 이름이 최상위와 달라도 리셋 이름만 같을 수 있다: e203 셀의 clk + rst_n)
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
                        why.setdefault(n, "감응 목록의 비동기 리셋")
                elif n not in resets:
                    clocks.setdefault(n, "neg" if e == "negedge" else "pos")
                    why.setdefault(n, "감응 목록의 에지")
            if cond and not rst and len(edges) == 1 and cond.group(2) in pset and cond.group(2) not in clocks \
                    and re.search(r"rst|reset|clr|clear", cond.group(2), re.I) and cond.group(2) not in resets:
                resets[cond.group(2)] = {"active": "low" if cond.group(1) else "high", "async": False}
                why[cond.group(2)] = "클럭 블록 첫 조건의 동기 리셋"
    for n in ports:
        ln = port_line(prompt_text, n).lower()
        if not ln or n in clocks or n in resets:
            continue
        # 설명의 첫 마디가 이 포트를 클럭·리셋이라고 말할 때만 ("System clock.", "Asynchronous active-low reset.").
        # 문장 어딘가에 clock·reset이 나오는 것(SCL clock line, 리셋 뒤 값)은 근거로 보지 않는다
        head = re.split(r"[.,;:(]", ln, maxsplit=1)[0].strip()
        head_words = head.split()
        if len(head_words) <= 6 and head_words and re.fullmatch(r"clock|clk", head_words[-1]) \
                and not re.search(r"enable|gate|gating|count|divid|select|line|pad|output|domain", head):
            clocks[n] = "neg" if re.search(r"falling|negative", ln) else "pos"
            why[n] = "포트 설명 줄"
        elif len(head_words) <= 6 and head_words and re.fullmatch(r"reset|clear", head_words[-1]):
            a, s = port_reset_traits(prompt_text, n)
            resets[n] = {"active": a, "async": s}
            why[n] = "포트 설명 줄"
    return {"clocks": clocks, "resets": resets, "why": why}


def port_line(prompt_text: str, port: str) -> str:
    """프롬프트의 포트 설명 줄 (`    nReset: Asynchronous active-low reset.`, `- RST (input): ...`, `- `wb_rst_i`: ...`). 없으면 ""."""
    p = re.escape(port)
    m = re.search(
        rf"^[ \t]*(?:[-*+]|\d+\.)?[ \t]*(?:(?:input|output|inout)\s+)?(?:reg\s+|wire\s+)?[*`]*{p}[*`]*"
        rf"(?:\s*\((?:input|output|inout)[^)]*\))?(?:\s*\[[^\]]*\])?\s*:\s*(.+)$",
        prompt_text,
        re.M | re.I,
    )
    return _strip_md(m.group(1)).strip() if m else ""


def port_doc_blocks(prompt_text: str, port: str) -> list[str]:
    """자연어 문서·마크다운에서 특정 포트를 설명하는 구조적 단락(포트 설명 줄, 마크다운 표 행, 포트 제목/볼드 블록)을 추출한다."""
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
    """포트 설명 줄 및 포트별 문서 블록이 말하는 리셋 (극성, 비동기 여부). 말하지 않으면 None. 리셋이 둘인 블록(동기 rst + 비동기 nReset)에서
    문서 전체의 "asynchronous" 문구가 다른 리셋에 붙는 것을 막는다 (ChipVerilog i2c)."""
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
- `tables.md`: initial section 2–4 tables extracted from the module header and the original text. The section 3 ports (name, direction, type) and section 4 parameters are the header contract, so keep them as-is; but if the reset synchronicity (`동기`/`비동기`) or reset polarity (`high`/`low`) in section 2 differs from the description in the `prompt.txt` original, correct the section 2 table to match `prompt.txt`. Treat reset synchronicity as explicit only when the original states it with the words synchronous/asynchronous or with sensitivity-list code. A behavioral description such as "when rst is asserted on the rising clock edge" is not explicit, so keep `비동기` and record it under open questions as [LESSON]
- `prompt.txt`: the full original benchmark natural-language specification
- `header.sv`: the module header declaring ports and parameters
- `notes.json`: fixed parameters, macro constants, reused sub-cell info, configuration macros not defined in the provided includes (`config_macros`),
  internal registers/stages the original names and describes (`named_registers`), and submodule instances the original names (`named_instances`)
- `figures/`: figures that `prompt.txt` references as `![](./figures/...)` (only if present). They are block diagrams, FSM state transition diagrams and timing diagrams. Open them with the Read tool and
  transcribe information found only in the figures, such as state names, transition conditions and signal order, into sections 5–8 as text. Do not leave those parts empty without looking at the figures.

## What to do
Write the 10-section SPEC to `{out}`. Write the SPEC text in Korean, as in `template.md` (section names, requirement levels and markers are parsed literally).
- **Full isolation; external exploration and web search are absolutely forbidden (Zero-Leakage Isolation / NO WebSearch / NO WebFetch):** apart from the local files provided inside the current working directory (`.`) (`template.md`, `tables.md`, `prompt.txt`, `header.sv`, `notes.json`, `figures/`), exploring or reading the parent directory (`..`) or the host file system (e.g. `/Users/...`, `build/datasets/...`, original reference RTL files) is strictly forbidden, and never call web search tools (`search_web`, `WebSearch`, `WebFetch`).
- **Strictly keep the write scope and clean up temporary files:** write all needed final outputs only to `{out}` (or inside the `out/` directory). Do not create temporary files (e.g. `.sv`, `.py`, `.txt`) in the working directory root (`.`); if you need to run scripts or do temporary processing, use `/tmp` or under `out/`, or always delete them before finishing.
- **The original is the basis of the contract, not a summary:** external grading compares all outputs, cycle by cycle or by formal equivalence, against a reference built from `prompt.txt`. Transcribe
  the original's register bit maps, address/command decodes, status bits, internal register names and stage organization, and default values into sections 5, 7 and 9
  without omitting any. The pipeline automatically appends the full original text after the finished SPEC as `## 부록 A. 원문 명세` (Appendix A. Original specification), but requirements not in sections 5–9
  are not verified, so do not treat the existence of the appendix as grounds for omission.
- After writing, if the bench check (`PROMPT_COVERAGE`) reports identifiers, bit ranges or numeric literals of `prompt.txt` missing from the SPEC, put each item
  in the right place among the section 5 decode tables, section 7 boundary conditions, and section 9 required structure.
- The title must be `# {top} SPEC`.
- **Base sections 2, 3 and 4 on `tables.md`, but do not change the section 3 ports (name, direction, type) or section 4 parameters.** However, if the `prompt.txt` original states a reset synchronicity (`동기`/`비동기`, explicit only via the words synchronous/asynchronous or sensitivity-list code) or reset polarity (`high`/`low`) different from section 2 of `tables.md`, fix the reset synchronicity/polarity in the section 2 table to match the `prompt.txt` original.
- Section 1 (`## 1. 목적과 범위`): explain the module's purpose in one paragraph and state the out-of-scope items.
  - **Operation flow subsection:** if `prompt.txt` has a description of the processing order (Processing Flow, operation overview, step-by-step description), put a `### 동작 흐름`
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
- Section 5 (`## 5. 기능 요구사항`): in the form `- REQ-01 (필수) ...`, describe behavior with concrete numbers, conditions and timing so that every output port and input port
  appears at least once.
  - **Important (`spec_gate` rule):** every port name in the section 3 interface table (for bundles, the bundle name or sub-signal name; excluding clocks and resets) must
    appear verbatim at least once in the requirement sentences of sections 5–7, and the driving condition and value of every output port must be defined.
  - **One-sentence rule:** each requirement ID line (`- ID (필수) ...`) contains **only one sentence** ending with a period (two or more sentences raise a `REQ_MULTI` warning).
  - **Decode tables allowed:** do not mash content with many conditions, such as address maps, register bit maps, command/status bits, opcode branches and FSM state transitions, into
    one sentence. Write one line `- FR-RD-02 (필수) <선택 입력>에 따른 <출력>은 아래 표를 따른다.` (<output> by <select input> follows the table below) and put a `| 조건 | 출력 |` markdown table right
    below it. The table rows are part of that requirement; transcribe every case in the original (values, bit positions, default branch) one row each. Port names in table cells
    also count as `spec_gate` port references. Transcribe what the original gives as a table as a table.
  - **No undefined outputs (bench check `UNDEFINED_OUTPUT`):** do not leave an output port's value as `- ID 미정의: ...`. Grading compares all outputs, so
    undefined is the same as failure. If the original does not state the output in some case, fix the default the original implies as (필수):
    0 when nothing is selected in a read multiplexer choosing among several sources (apply only to address decodes/unmapped addresses within the cycle in which an access occurs);
    register outputs (read data updated on clock edges, response/status outputs) hold their last value outside update cycles unless the original gives a separate instruction such as "0 otherwise"
    (do not clear to 0 just because the access ended);
    in a conversion path that selects or extends data (byte/halfword selection, sign extension, alignment), if no conversion applies, the data passes through unchanged
    (the same result as the widest access), not 0; registers in cycles without a write condition
    hold their previous value; reserved bits of a register store and read back the written value like other fields unless the original gives a separate instruction such as "read as 0", "writes ignored" or "read-only"
    (do not clear them to 0 or block writes). If you decided reserved bits whose position the original states without behavior this way, record
    "예약 비트: 쓴 값 저장" (reserved bits: store written value) in section 10 `- Q-xx [LESSON]`. If the original says an opcode uses only some bits, or the upper bits of the code table are not used for distinction,
    the decode looks only at those bits. Record the decided value and its rationale in section 10 as `- Q-xx [LESSON] ...`. The only exceptions are outputs before the first value in a reset-less domain
    (`INIT_NO_RESET`) and when only one domain is reset (`MULTI_RESET_USAGE`).
  - **Prompt fidelity rule:** do not invent and force as mandatory requirements any special first-cycle behavior right after reset release not written in `prompt.txt` (e.g. whether the value during reset counts as the first input bit). After reset release, specify outputs only for explicitly applied input sequences.
  - **Keep stated structures even if non-standard, and leave a review alarm:** if `prompt.txt` states structures that determine output timing, such as register stage counts, synchronizer stage counts,
    the register organization producing pointers or flags, or output toggle timing by counter value, write those stage counts,
    latencies and phases as-is in the mandatory requirements of sections 5, 6 and 9 even if they differ from standard practice. Such designs are verified against cycle-level expectations, so changing to a "better" structure
    makes a correct design fail. Then record in section 10, in the form `- Q-01 [SPEC 재검토 알람] ...`, how it differs from standard and its impact, so a human reviews it again.
  - **Match flag latencies determined by structure to the section 7 numbers (template section 6 rule):** from the register organization stated in `prompt.txt`, compute
    when status flags actually rise and how many items are accepted until then, and write those in sections 6 and 7 as-is. Do not write idealized numbers inconsistent with the structure
    ("the flag rises immediately when N items are full and inputs are ignored then") in section 7. If two sentences are inconsistent, follow the structure, fix the numbers, and record it in section 10 as
    `- Q-xx [SPEC 재검토 알람] ...`. The external reference TB uses the cycle behavior of the stated structure as its expectation.
- Section 6 (`## 6. 타이밍과 성능`): in the form `- TIM-01 (필수) ...`, state the output update latency relative to clock edges and the throughput, one sentence per line.
  - **Do not invent latencies, and preserve pipeline stage counts:** do not set exact latency cycle counts, handshake response cycles or cycle numbers not in `prompt.txt`. However, when `prompt.txt` states a concrete pipeline/pointer register organization that determines the latency cycle count, reflect that organization as-is, and do not arbitrarily introduce precomputation (lookahead next-state) that pulls the pipeline latency 1 cycle earlier.
    Benchmark testbenches strictly check against expected-value vectors cycle-accurately, so when the prompt states a concrete register organization, do not liberally add non-verification disclaimers such as "전달 지연은 구현에 따름(검증하지 않음)" (propagation latency is implementation-defined, not verified).
    If there is an output flag announcing results (e.g. `o_en`, `valid`, `done`, `rdy`) and `prompt.txt` does not force a stage count, write it relative to the flag, as in "the result in cycles where o_en=1 delivers the results of the inputs
    received earlier with i_en=1, in the order received", and leave the latency as "구현에 따름(검증하지 않음)". Do not turn expressions without a number, such as "several stages of registers",
    into a specific cycle count: an invented value makes correct designs with a different latency fail.
  - **Designs said to have fixed latency get a defined latency (template section 6 rule):** if `prompt.txt` says fixed latency (fixed-latency pipeline),
    do not leave it as "구현에 따름". If a latency number is written, use it; otherwise use as the latency cycle count the largest stage number in a list of stage-numbered registers (`<name>_1` to `<name>_N`) or
    in "N-stage pipeline" (this value is `stage_depth_hint` in `notes.json`). A value read from the structure is
    an estimate, so record it in section 10 as `- Q-xx [LESSON] ...` with its rationale.
  - **Fine timing and edge-detect/pulse output specification (mandatory):** when the original requires an edge detector or "a pulse output asserted for one clock cycle" under some condition, and it is a single-clock-domain design that does not require an explicit multi-stage CDC synchronizer (e.g. 2FF):
    - The standard behavior is a **1-cycle registered pulse**: at the clock edge (Tn) that samples the input signal's transition, the output pulse is asserted to 1 and held for exactly 1 clock cycle until the next clock edge (Tn+1).
    - When stating this in sections 5 and 6, pin down the clock edge timing clearly, as in **"the output is registered as 1 at clock edge Tn where the transition is detected/sampled and held for 1 clock cycle until Tn+1 (no extra 2-stage shift delay)"**.
    - Do not use vague expressions such as "the cycle after sampling" on their own (this leads implementers to misread the delay as after Tn+1 via a 2-stage shift register).
    - In a synchronous clock domain, do not specify that the pulse output is driven by combinational logic directly from inputs without a register (`comb`, `in && !r_prev`) (to prevent glitches that change asynchronously with input changes and vanish before the clock edge, and timing mismatches).
- Section 7 (`## 7. 예외와 코너 케이스`): in the form `- EXC-01 (필수) ...`, state the initial values of all output ports on reset assertion and boundary-condition behavior, one sentence per line.
  - Unless it is a simulation model (below), do not write initial values (simulation start values) for outputs of a domain whose reset port is `없음` (none) in `tables.md` section 2. This holds even if `prompt.txt` mentions initial statements or
    initial values: the pipeline cannot use initial statements, so it cannot guarantee them. Write outputs before their first value is determined in the form `- EXC-02 미정의: ...`
    (spec_gate `INIT_NO_RESET` error).
  - For a domain whose reset synchronicity is `동기` (synchronous) in `tables.md` section 2, write "outputs are initialized from the cycle after the reset signal is seen", not "in the very cycle reset is asserted". Conversely, for a domain whose reset synchronicity is `비동기` (asynchronous), specify "the output/register is initialized immediately (asynchronously) when the reset signal is asserted", and do not distort it to "from the next cycle".
  - If `tables.md` section 2 has two or more reset ports for different clocks, always include a mandatory requirement sentence putting all reset port names in one sentence, "모든 리셋(<포트 이름들>)을 함께, 가장 느린 클럭 4사이클 이상 건다." (assert all resets (<port names>) together for at least 4 cycles of the slowest clock), and an undefined sentence for resetting only one side (in the form `- EXC-02 미정의: ...`).
- **Combinational blocks:** if `tables.md` section 2 has only a single row with domain "없음" (none) and inter-domain relation "조합 블록" (combinational block), it is a combinational block with no clock or reset.
  In section 6, instead of clock latency, write a sentence such as "출력은 레지스터를 거치지 않는 입력의 조합 함수다." (outputs are a combinational function of the inputs without registers), and in section 7 write, without reset sentences,
  only the outputs for boundary inputs (maximum, 0, overflow, divide by zero, etc.). Do not use the words cycle, clock edge, reset or initial value.
- **Simulation models:** if the design requires non-synthesizable time-based behavior (outputs that change by time delay alone without inputs, behavior depending on `#` delays or initial statements),
  write `- 구현 종류: 시뮬레이션 모델` (implementation kind: simulation model) at the start of section 9. The pipeline builds this design as a behavioral model without synthesis. Instead of cycles, write as mandatory requirements in time units
  the initial value, the time of the first change and the change interval, transcribing the initial values and delays `prompt.txt` states as-is. The forbidden words of the combinational block rule do not apply.
  If it is a synthesizable circuit with no input ports and constant outputs, write `- 구현 종류: 합성` (implementation kind: synthesis) in section 9 (spec_gate `NO_INPUT_KIND` error).
- Section 8 (`## 8. 예시 시나리오`): write two or more subheadings (`###`) such as `### SC-01 정상: ...` (normal) and `### SC-02 코너: ...` (corner), with markdown tables (`| 입력 | 기대 출력 |`). Describe expected output sequences per input sequence rather than forcing array lengths of particular cycle numbers.
- Section 9 (`## 9. 구현 제약`): write `### 필수 구조` (required structure) and `### 금지 사항` (prohibitions) (state constants or sub-cells if `notes.json` has them).
  - **Registers and stage organization specified by the original (mandatory):** if `named_registers` in `notes.json` is not empty, put a
    `#### 원문 명시 레지스터와 단 구성` subsection inside `### 필수 구조`, and transcribe the internal registers, intermediate signals and pipeline stages the original names **without omitting any**,
    in the form `- <name>: <role and update condition the original states, stage it belongs to>`. Equivalence grading expects exactly the cycle behavior this organization produces, so
    leaving it as "internal implementation is free" makes a correct design fail. After transcribing all names, match the largest stage number to the section 6 latency.
  - **Instances specified by the original (mandatory):** if `named_instances` in `notes.json` is not empty, put a `#### 원문 명시 인스턴스` subsection inside `### 필수 구조` and
    transcribe them in the form `- <instance name>: <submodule>, <position the original states>`. Also list memory/register arrays the original names
    in the same subsection. The original IP's testbench sometimes reads internal names via hierarchical paths, so do not change names or positions.
  - **Preserve headers/macros/includes (mandatory):** if `prompt.txt`, `header.sv` or `notes.json` state macro definitions (`define), constants, header includes (`include "..."`) or preprocessor directives, always state them in `### 필수 구조` to force the RTL implementation to declare and include them at the very top without omission.
  - **Specify default values and unmapped branches (V condition: hold vs clear):** for unmapped addresses, unspecified default conditions and idle cycles in address decoders, register maps, multiplexers and case statements, clearly state in the section 5 functional requirements and section 9 required structure whether to hold the previous state value (`hold`) or initialize to a specific default value (`clear`). If the prompt states or requires holding the previous value on unmapped address access, state that no unnecessary default branch clearing the output to 0 is added.
- Section 10 (`## 10. 열린 질문`): if there are none, write `- 없음` (none).
  - **Copy LESSONs (mandatory):** if `lessons` in `notes.json` has items, write every one of them in section 10 as-is, in the form `- Q-xx [LESSON] <content>`, without omitting any
    (these were found by tools, such as header directive defects and reset determination conflicts, and must be checked by a human). In that case, do not write `- 없음` in section 10.
- **The prompt takes precedence:** if the examples in these instructions differ from `prompt.txt`, follow `prompt.txt` and record the difference in section 10 as `- Q-xx [LESSON] ...`.

After writing, always run the command below to confirm it gives `"ok": true`; if there are errors, fix them all before exiting:
```bash
python3 tools/pl.py spec_gate {out} --tables tables.md --top {top}
```

## Rules
- Do not create or modify files other than `{out}`.
- Requirement lines must keep the form `- <ID> (필수) <sentence>` (mandatory level in parentheses). Write undefined items as `- <ID> 미정의: <sentence>`.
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
    """모듈 선언 및 선행 컴파일러 지시문(`define, `include 등)부터 포트 목록 끝(`);`)까지만 남기고 본문은 비운 헤더 SV를 만든다.
    조건부 지시문(`ifdef ~ `endif)은 중복을 지우지 않고 순서대로 둔다. 짝이 맞지 않는 지시문은 고쳐 넣고 그 사실을 lessons에 남긴다."""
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
                            lessons.append(f"헤더 지시문 결함: 모듈 {top} 앞에 짝이 없는 `endif가 있어 헤더에서 뺐다. 원본 헤더의 조건부 지시문을 확인해야 한다.")
                        continue
                    cond_depth -= 1
                pre_lines.append(ls)
            elif ls.startswith(PLAIN_DIRECTIVES) and ls not in pre_lines:
                pre_lines.append(ls)
        directives = ("\n".join(pre_lines) + "\n\n") if pre_lines else ""
        # 모듈 선언이 `ifdef 블록 안에 있으면 닫는 `endif가 모듈 뒤에 있어 잘린다: 헤더 끝에 닫아 준다
        closing = "`endif\n" * cond_depth
        if cond_depth and lessons is not None:
            lessons.append(f"헤더 지시문 결함: 모듈 {top} 선언이 닫히지 않은 조건부 지시문(`ifdef/`ifndef) {cond_depth}개 안에 있다. "
                           "헤더 끝에 `endif를 붙여 닫았다. 어떤 매크로 조건에서 이 모듈이 정의되는지 사용자가 확인해야 한다.")

        depth = 0
        seen_paren = False
        i = m.end()
        n = len(sv_text)
        while i < n:
            # 주석 건너뛰기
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
    """자연어 프롬프트·문서 구조·포트 이름·힌트에서 (clock_edge: 'pos'|'neg'|'both', reset_active: 'high'|'low', reset_async: bool)을 추출한다.
    리셋 동기/비동기는 프롬프트·문서에 적힌 구조를 따르고, 모듈·포트 이름으로 한 추정은 프롬프트가 말하지 않을 때만 쓴다.
    둘이 어긋나면 lessons에 남긴다."""
    combined = _strip_md(prompt_text + "\n" + ref_hint).lower()
    text_low = _strip_md(prompt_text).lower()
    hint_low = _strip_md(ref_hint).lower()
    ck_l = re.escape(clk_port.lower())
    # 클럭 에지 (양쪽 에지 사용 여부 포함)
    has_pos_hint = bool(re.search(rf"posedge\s+{ck_l}", hint_low))
    has_neg_hint = bool(re.search(rf"negedge\s+{ck_l}", hint_low))
    dual_in_prompt = bool(re.search(r"(both\s+(the\s+)?(rising|positive)\s+and\s+(falling|negative)\s+edges|(rising|positive)\s+and\s+(falling|negative)\s+edges\s+of\s+(the\s+)?clock)", text_low))
    if (has_pos_hint and has_neg_hint) or dual_in_prompt:
        clk_edge = "both"
    elif (has_neg_hint and not has_pos_hint) or re.search(rf"negedge\s+{ck_l}|(falling|negative)\s+edge\s+of\s+.*{ck_l}|하강\s*에지", text_low):
        clk_edge = "neg"
    else:
        clk_edge = "pos"

    if rst_port is None:
        return clk_edge, "high", False

    p_active, p_async = port_reset_traits(prompt_text, rst_port)
    rl = re.escape(rst_port.lower())
    # else if (rst == 0) 같은 비활성 분기 문구는 제거한 뒤 극성 판별
    cleaned_combined = re.sub(rf"else\s+if\s*\(\s*{rl}\s*==\s*(?:1'b)?0\s*\)", "", combined)
    # 리셋 극성: 무관한 데이터 포트의 "active low" 설명이 섞이지 않도록 리셋 관련 줄과 포트별 문서 블록에서만 극성을 판정한다
    rst_lines = "\n".join(
        ln for ln in cleaned_combined.splitlines()
        if re.search(rf"\b(?:reset|rst|clear|clr|{rl})\b|극성|저활성|고활성", ln)
    )
    rst_low_name = bool(re.search(r"(_n|n)$", rst_port, re.I)) and not rst_port.lower().endswith("en")
    explicit_low = (p_active == "low") or bool(
        re.search(
            rf"active[- ]low|low[- ]active|active\s+level\s*:\s*low|\bwhen\s+(?:the\s+)?(?:reset\s*(?:\({rl}\))?(?:\s+signal)?|{rl})\s+is\s+(?:asserted\s+)?low\b"
            rf"|(?:reset|rst)\s*(?:\({rl}\))?\s*(?:signal\s*)?is\s*low|극성\s*\|\s*low|저활성"
            rf"|(?:negative|falling)\s+edge\s+of\s+(?:the\s+)?(?:[\w-]+\s+){{0,4}}\(?{rl}\b"
            rf"|(?:negative|falling)\s+edge\s+of\s+(?:the\s+)?reset(?:\s+signal)?\b",
            rst_lines,
        )
        or re.search(rf"[!~]\s*{rl}\b|negedge\s+{rl}\b|\bif\s*\(\s*{rl}\s*==\s*(?:1'b)?0\s*\)", cleaned_combined)
    )
    explicit_high = (p_active == "high") or bool(
        re.search(
            rf"active[- ]high|high[- ]active|active\s+level\s*:\s*high|\bwhen\s+(?:the\s+)?(?:reset\s*(?:\({rl}\))?(?:\s+signal)?|{rl})\s+is\s+(?:asserted\s+)?high\b"
            rf"|(?:reset|rst)\s*(?:\({rl}\))?\s*(?:signal\s*)?is\s*high|극성\s*\|\s*high|고활성"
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

    # 동기 / 비동기 리셋: 포트별 문서 블록(p_async)이 명시하면 그것을 우선하고, 없으면 자연어 문서 문맥에서 추출한다
    async_name = bool(re.match(r"^a(rst|reset)", rst_port, re.I))
    is_async_module = bool(re.search(r"(?:asyn|async|cdc)", top.lower())) if top else False
    explicit_async = (p_async is True) or (p_async is None and bool(
        re.search(
            rf"async(?:hronous|hronously)?\s+(?:[\w-]+\s+){{0,2}}(?:reset|fifo|circuit|cdc|clear|init\w*|method|signal)"
            rf"|\b(?:reset|rst|{rl})\b[^.\n]{{0,50}}?\basync(?:hronous|hronously)\b"
            rf"|reset[^\n]{{0,40}}\n+(?:[ \t]*[-*+][ \t]+[^\n]+\n){{0,8}}[ \t]*[-*+]?[ \t]*type[ \t]*:[ \t]*asynchronous\b"
            rf"|(?:immediately|instantly)\s+(?:resets?|clears?|initializes?|forces?)[^.\n]{{0,80}}?(?:regardless|independent)\s+of\s+(?:the\s+)?clock"
            rf"|비동기\s*(?:fifo|리셋)|(?:or|,)\s*(?:posedge|negedge)?\s*{rl}\b|negedge\s+{rl}\b"
            rf"|(?:falling|rising|negative|positive)\s+edge\s+of\s+(?:the\s+)?(?:[\w-]+\s+){{0,4}}\(?{rl}\b"
            rf"|(?:on|at)\s+(?:every\s+|each\s+|the\s+)?(?:rising|positive|falling|negative)\s+edge\s+of\s+[^.\n,]{{1,50}}?\s+or\s+"
            rf"(?:when\s+|if\s+|on\s+|at\s+)?(?:the\s+)?(?:(?:falling|rising|negative|positive)\s+edge\s+of\s+(?:the\s+)?)?(?:{rl}\b|(?:[\w-]+\s+){{0,3}}reset(?:\s+signal)?\b)",
            combined,
        )
    ))
    # 동기 명시는 "synchronous reset", "rst (..., Synchronous to clk)", "reset synchronized to the clock", "Type: Synchronous", "동기 리셋"처럼
    # 동기라는 말이 있을 때만이다. "On rising edge of clk, if rst..." 같은 동작 서술은 명시로 보지 않는다 (ChipVerilog register_file: 정답은 비동기)
    explicit_sync = (p_async is False) or (p_async is None and bool(re.search(
        rf"\bsync(?:hronous|hronously)?\s+(?:[\w-]+\s+){{0,2}}reset\b"
        rf"|\b(?:reset|rst|{rl})\b[^.\n]{{0,40}}\bsynchronous(?:ly)?\s+(?:to|with)\b"
        rf"|\b(?:reset|rst|{rl})\b[^.\n]{{0,40}}\bsynchroni[sz]ed\s+(?:to|with)\b"
        rf"|reset[^\n]{{0,40}}\n+(?:[ \t]*[-*+][ \t]+[^\n]+\n){{0,8}}[ \t]*[-*+]?[ \t]*type[ \t]*:[ \t]*synchronous\b"
        rf"|동기\s*리셋|리셋\s*동기\s*\|\s*동기", text_low)))
    if hint_low and not re.search(rf"(?:or|,)\s*(?:posedge|negedge)?\s*{rl}\b", hint_low) and re.search(rf"always\s*@\s*\(\s*(?:posedge|negedge)\s+{ck_l}\s*\)", hint_low):
        is_async = False
    elif explicit_sync and not explicit_async:
        is_async = False
        if (is_async_module or async_name) and lessons is not None:
            lessons.append(f"리셋 판정 충돌: 리셋 {rst_port}는 이름({top or rst_port})으로는 비동기로 보이지만 prompt.txt가 동기 리셋을 명시해 "
                           "프롬프트대로 동기로 썼다. 의도가 맞는지 사용자가 확인해야 한다.")
    else:
        # 원문이 동기를 명시하지 않으면 비동기 리셋을 기본값으로 쓴다
        is_async = True
        if not explicit_async and lessons is not None:
            lessons.append(f"리셋 판정 기본값: prompt.txt에 리셋 {rst_port}의 동기/비동기가 없어 비동기로 정했다. 사용자가 확인해야 한다.")
    return clk_edge, active, is_async


def _inject_dummy_seq_if_empty(sv_text: str, top: str, prompt_text: str, incdirs: list[Path], defines: dict[str, str],
                               params: dict[str, str], tmp_dir: Path, ref_hint: str = "", lessons: list[str] | None = None,
                               code_texts: list[str] = (), header_raw: str = "") -> Path:
    """완성된 RTL 본문이 있으면 그대로 반환하여 r1이 코드 기반으로 추출하게 하고,
    완성된 RTL 코드가 없는 빈 모듈 헤더(`module top(...); endmodule`)일 때만 자연어 프롬프트·문서에서 추출한 클럭/리셋 구조를 반영한다."""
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
    # 여러 비트 포트는 클럭이 아니다 (ChipVerilog i2c clk_cnt[15:0]은 분주 값)
    # 쓰임새 근거(헤더 주석, 감응 목록, 포트 설명)가 먼저고 이름 패턴은 근거가 없는 포트에만 쓴다
    one_bit = [p for p in in_ports if width.get(p, 1) == 1]
    ev = clock_reset_evidence(one_bit, prompt_text, list(code_texts), header_raw)
    clks = [p for p in one_bit if p in ev["clocks"] or (CLK_RE.search(p) and p not in ev["resets"])]
    rsts = [p for p in one_bit if p not in clks and (p in ev["resets"] or RST_RE.search(p))]
    if lessons is not None:
        named = {p for p in one_bit if CLK_RE.search(p)} | {p for p in one_bit if RST_RE.search(p)}
        for p in [*clks, *rsts]:
            if p in ev["why"] and p not in named:
                lessons.append(f"클럭·리셋 판정: {p}는 이름으로는 알 수 없지만 {ev['why'][p]}에 따라 {'클럭' if p in clks else '리셋'}으로 보았다.")
    if len(clks) == 1 and len(rsts) > 1:
        # 클럭 하나에 리셋이 여럿 (동기 rst + 비동기 nReset): 포트 설명이 비동기라 한 리셋을 도메인 리셋으로, 나머지는 동기 입력으로
        asyncs = [r for r in rsts if (ev["resets"].get(r) or {}).get("async") or port_reset_traits(prompt_text, r)[1]]
        if asyncs:
            keep = asyncs[0]
            if lessons is not None:
                lessons.append(f"리셋이 여럿: 포트 설명이 비동기라 한 {keep}를 {clks[0]} 도메인 리셋으로, "
                               f"{[r for r in rsts if r != keep]}는 동기 입력(조건 분기)으로 다룬다.")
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

    # 클럭-리셋 짝짓기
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
        # 코드·헤더 주석 근거가 있으면 그것이 문장 추정보다 우선
        if ev["clocks"].get(ck) == "neg" and ev["why"].get(ck, "").startswith(("감응", "헤더")):
            edge = "neg"
        if rst and (rv := ev["resets"].get(rst)) and ev["why"].get(rst, "").startswith(("감응", "헤더", "클럭 블록")):
            active = rv["active"] or active
            is_async = is_async if rv["async"] is None else rv["async"]
            # 문장 추정이 남긴 리셋 LESSON("동기로 정했다" 등)은 최종 판정과 어긋나므로 근거 기반 문구로 바꾼다
            trait_lessons = [x for x in trait_lessons if rst not in x]
            trait_lessons.append(f"리셋 판정: {rst}는 {ev['why'][rst]}에 따라 {'비동기' if is_async else '동기'}, "
                                 f"active-{active}로 보았다. 원문이 동기/비동기를 말하지 않으면 사용자가 확인해야 한다.")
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
    """헤더 파라미터 기본값과 프롬프트 본문의 같은 이름 수치가 어긋나는 것을 찾는다 (asyn_fifo: DEPTH = 16 대 "depth 8").
    파라미터 이름(대소문자 무시)이 숫자와 함께 나오는 자리만 본다. 틀려도 LESSON만 내고 결정은 작성자가 한다."""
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
            out.append(f"파라미터 충돌: header.sv의 {name}={default}인데 prompt.txt 본문은 {name} {', '.join(vals)}을(를) 말한다. "
                       f"SPEC은 파라미터 값 {default}을(를) 따르고 본문 수치는 예시로 본다. 사용자가 확인해야 한다.")
    return out


_STAGE_ANNOT_RE = re.compile(r"\bstage[- ](\d{1,2})\s+(?:pipeline\s+)?(?:copy|register|value|output)", re.I)
_FIXED_LATENCY_RE = re.compile(r"fixed[- ]latency|고정\s*지연", re.I)


def latency_hint(prompt_text: str) -> tuple[int | None, str | None]:
    """SPEC 6절 지연의 근거가 될 원문 단 수 (깊이, 근거). 원문이 고정 지연이라고 말하거나, 레지스터마다 단 번호를 붙여 서술할 때만.
    단 번호 없는 `_2` 접미 이름만으로는 정하지 않는다 (파이프라인이 아닌 블록의 source_1, source_2 같은 이름)."""
    depth, why = prompt_stage_depth(prompt_text)
    if not depth:
        return None, None
    if _FIXED_LATENCY_RE.search(prompt_text) or len({m.group(1) for m in _STAGE_ANNOT_RE.finditer(prompt_text)}) >= 2:
        return depth, why
    return None, None


def latency_hint_errors(spec_text: str, prompt_text: str) -> list[str]:
    """원문이 단 수를 서술했는데 SPEC 6절이 지연을 '구현에 따름'으로 두거나 그 수를 쓰지 않으면 다시 쓰게 한다 (첫 작성 뒤 한 번).
    값을 강제하지 않는다: 원문을 다시 대조해 다르게 정했으면 근거를 10절 LESSON에 남기면 된다."""
    depth, why = latency_hint(prompt_text)
    if not depth:
        return []
    from pipeline.spec.parse import parse
    tim = [r for r in parse(spec_text).requirements if r.section == 6 and r.level == "필수"]
    stated = [int(v) for r in tim if "구현에 따름" not in r.text for v in re.findall(r"(\d+)\s*(?:사이클|클럭|cycles?)", r.text)]
    if stated and max(stated) >= depth:
        return []
    now = f"{max(stated)}사이클로 정함" if stated else "지연을 정하지 않음"
    return [f"[벤치 검사] LATENCY_HINT {why}로 보면 입력에서 출력까지 최소 {depth}단인데 6절이 {now}. 원문의 단 서술을 다시 대조해 "
            f"입력 레지스터부터 출력 레지스터까지 단을 세어 6절에 지연 사이클 수를 (필수)로 쓴다 (이 값은 하한이다). "
            f"다르게 정하면 근거를 10절 `- Q-xx [LESSON]`에 남긴다"]


def prompt_stage_depth(prompt_text: str) -> tuple[int | None, str | None]:
    """고정 지연 설계에서 단 번호 레지스터 나열(sign_1 ~ sign_20)이나 "N-stage pipeline"으로 파이프라인 깊이를 추정한다.
    고정 지연(fixed latency)이나 파이프라인이라는 말이 없으면 (None, None)."""
    if not re.search(r"fixed[- ]latency|pipelin|고정\s*지연|파이프라인", prompt_text, re.I):
        return None, None
    best, why = 0, None
    for m in re.finditer(r"\b(\d+)[- ]stage\s+pipeline|\bpipeline\s+(?:of|with)\s+(\d+)\s+stages?|(\d+)\s*단\s*파이프라인", prompt_text, re.I):
        n = int(next(g for g in m.groups() if g))
        if n > best:
            best, why = n, f'prompt.txt의 "{m.group(0)}"'
    stems: dict[str, set[int]] = {}
    for m in re.finditer(r"\b([A-Za-z]\w*?)_(\d{1,3})\b", prompt_text):
        stems.setdefault(m.group(1), set()).add(int(m.group(2)))
    for stem, nums in stems.items():
        if len(nums) >= 3 and max(nums) > best:
            best, why = max(nums), f"prompt.txt의 단 번호 레지스터 {stem}_{min(nums)} ~ {stem}_{max(nums)}"
    stages = {int(m.group(1)) for m in _STAGE_ANNOT_RE.finditer(prompt_text)}
    if len(stages) >= 2:
        n = max(stages) + (1 if min(stages) == 0 else 0)          # Stage-0 ~ Stage-2는 3단
        if n > best:
            best, why = n, f"prompt.txt가 단 번호를 붙인 레지스터 (Stage-{min(stages)} ~ Stage-{max(stages)})"
    return (best, why) if best else (None, None)


_EDGE_DETECT_RE = re.compile(r"\b(edge[- ]detect\w*|positive\s*edge|negative\s*edge|천이\s*감지|에지\s*검출)\b", re.I)


def edge_detection_hint(prompt_text: str) -> str | None:
    """에지 검출 또는 1사이클 펄스 출력을 요구하는 모듈인 경우 표준 동기 1사이클 등록 펄스 타이밍 힌트를 제공한다."""
    if _EDGE_DETECT_RE.search(prompt_text):
        return ("에지 검출 타이밍: prompt.txt가 에지 검출 또는 1사이클 펄스 출력을 요구하므로, "
                "표준 1사이클 동기 등록 펄스(천이를 샘플링한 클럭 에지 Tn에서 출력이 1로 등록되어 Tn+1까지 1사이클 유지)로 "
                "5·6절을 명세하고 불필요한 2단 쉬프트 지연(Tn+1 시작)이나 입력 직결 조합 출력을 두지 않는다.")
    return None


_UPPER_ID_RE = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b")


def config_macros(prompt_text: str, incdirs: list[Path], defines: dict[str, str], header_text: str) -> dict[str, list[str]]:
    """프롬프트가 말하는 구성 매크로 가운데 제공 include·헤더가 아는 것(`ifdef 검사나 주석 처리된 `define)을 정의 여부로 나눈다.
    채점은 제공 include로 정답을 컴파일하므로 정의되지 않은 매크로의 구성이 정답이다 (ChipVerilog or1200_sb 등 30문제)."""
    texts = [header_text]
    for d in incdirs:
        for f in sorted(Path(d).glob("*")):
            if f.is_file() and f.suffix in (".v", ".vh", ".sv", ".svh"):
                texts.append(f.read_text(encoding="utf-8", errors="replace"))
    blob = "\n".join(texts)
    defined = set(re.findall(r"^\s*`define\s+(\w+)", blob, re.M)) | set(defines)
    # 구성 매크로로 볼 근거: include가 `ifdef로 검사하거나 주석 처리한 이름, 또는 프롬프트가 "X is (not) defined/enabled/disabled"라고 말한 이름
    known = set(re.findall(r"`(?:ifdef|ifndef|elsif)\s+(\w+)", blob)) | set(re.findall(r"^\s*//\s*`define\s+(\w+)", blob, re.M)) | defined
    known |= set(re.findall(r"\b([A-Z][A-Z0-9_]+)\b[^.\n]{0,40}?\b(?:is|are|be|when|if|unless)\b[^.\n]{0,20}?"
                            r"\b(?:defined|undefined|enabled|disabled|commented out|not set|set)\b", prompt_text))
    mentioned = [m for m in dict.fromkeys(_UPPER_ID_RE.findall(prompt_text)) if m in known]
    return {"undefined": [m for m in mentioned if m not in defined], "defined": [m for m in mentioned if m in defined]}



# ---- 원문 보존 (SPEC 압축 손실 보상) --------------------------------------------------------------------------------
# ChipVerilog haiku 63건에서 SPEC은 원문보다 중간값 27% 짧고 비트 필드 표기의 절반 이상이 사라졌으며, 원문이 이름 붙인
# 내부 레지스터(fpu_addsub_pipeline 208개 중 3개 남음)와 "미정의"로 둔 출력(or1200_sprs to_wbmux)이 등가 채점 실패로 이어졌다.
# 보상: (1) 원문 전문을 SPEC 뒤에 부록으로 붙여 모든 에이전트가 보게 하고, (2) 출력의 미정의를 금지하고,
# (3) 원문 식별자·비트·수치의 SPEC 잔존율을 재서 첫 작성 뒤 한 번 다시 쓰게 하며, (4) 이름 붙은 레지스터 목록을 notes에 준다.
APPENDIX_HEAD = "## 부록 A. 원문 명세"
APPENDIX_NOTE = """\
This appendix is the benchmark's original specification (`prompt.txt`) copied verbatim. The SPEC in sections 1–10 is the contract; if the two conflict, SPEC sections 5–9 take precedence.
Details the SPEC summarized or omitted (register bits, address/command decodes, internal registers and stage organization, default values, operation flow) are implemented
and verified according to this original. External grading compares all outputs against a reference built from this original. The SPEC checker does not read the appendix as sections or requirements.
"""
_IDENT_RE = re.compile(r"(?<![\w`.])[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b")
_BITS_RE = re.compile(r"\b\w+\[\d+(?::\d+)?\]")
_LIT_RE = re.compile(r"\b\d+'[hbdoHBDO][0-9a-fA-F_xXzZ?]+\b|\b0x[0-9a-fA-F]+\b")
_NAMED_REG_RE = re.compile(r"(?<![\w`.])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*_\d+\b")
_UNDEF_EXEMPT_RE = re.compile(r"리셋|초기|시뮬레이션\s*시작|첫\s*값|전원|reset|initial", re.I)
COVERAGE_MIN = 0.8
COVERAGE_MIN_TOKENS = 10


def with_prompt_appendix(spec_text: str, prompt_text: str) -> str:
    """SPEC 뒤에 원문 명세를 부록으로 붙인다 (이미 있으면 바꿔 넣는다: 멱등)."""
    body = spec_text.split("\n" + APPENDIX_HEAD, 1)[0].rstrip()
    if body.startswith(APPENDIX_HEAD):
        body = ""
    return f"{body}\n\n{APPENDIX_HEAD}\n\n{APPENDIX_NOTE}\n{prompt_text.rstrip()}\n"


def strip_prompt_appendix(spec_text: str) -> str:
    return spec_text.split("\n" + APPENDIX_HEAD, 1)[0]


def prompt_tokens(prompt_text: str, top: str = "") -> set[str]:
    """원문에서 SPEC에 남아야 할 토큰: 밑줄 식별자, 비트 범위 표기, 크기 있는 수치 리터럴(1비트 제외)·16진수."""
    toks = set(_IDENT_RE.findall(prompt_text)) | set(_BITS_RE.findall(prompt_text)) | set(_LIT_RE.findall(prompt_text))
    toks -= {top}
    return {t for t in toks if len(t) >= 3 and not re.fullmatch(r"[A-Za-z]_[A-Za-z]", t) and not t.endswith((".v", ".sv"))
            and not re.fullmatch(r"1'[bB][01xXzZ?]", t)}


def _token_present(tok: str, body: str) -> bool:
    if tok in body:
        return True
    # `name[N:0]`는 포트 전체 폭 표기다. 3절 표가 폭을 `logic [N:0]`으로 따로 적으므로 이름이 있으면 남은 것으로 본다.
    # 부분 범위(`doutb[19:1]`, `TTCR[31:28]`)는 그대로 있어야 한다
    m = re.fullmatch(r"(\w+)\[(\d+):0\]", tok)
    return bool(m) and re.search(rf"(?<![A-Za-z0-9_]){re.escape(m.group(1))}(?![A-Za-z0-9_])", body) is not None


def prompt_coverage(prompt_text: str, spec_text: str, top: str = "") -> dict[str, Any]:
    """원문 토큰 가운데 SPEC(부록 제외)에 그대로 남은 비율과 빠진 목록."""
    body = strip_prompt_appendix(spec_text)
    toks = prompt_tokens(prompt_text, top)
    missing = sorted(t for t in toks if not _token_present(t, body))
    total = len(toks)
    return {"total": total, "found": total - len(missing), "ratio": (total - len(missing)) / total if total else 1.0, "missing": missing}


_NAMED_INST_RE = re.compile(r"\b(?:instantiated|instanced)\s+as\s+`?([A-Za-z_][A-Za-z0-9_]*)`?|\binstance\s+(?:named|called)\s+`?([A-Za-z_][A-Za-z0-9_]*)`?")


def named_instances(prompt_text: str) -> list[str]:
    """원문이 이름을 말한 하위 모듈 인스턴스 ("the data_mem module is instantiated as dmem"). 원본 TB가 계층 경로로 읽는다."""
    return sorted({a or b for a, b in _NAMED_INST_RE.findall(prompt_text)})


def named_registers(prompt_text: str, top: str = "") -> list[str]:
    """원문이 이름 붙여 설명한 내부 레지스터·단 (숫자 접미 식별자: sum_2, exponent_3, sign_20). 포트 이름은 헤더가 따로 준다."""
    return sorted({t for t in _NAMED_REG_RE.findall(prompt_text) if t != top and len(t) >= 3})


UNDEFINED_TAG = "[벤치 검사] UNDEFINED_OUTPUT"
_UNDEF_QUOTE_RE = re.compile(r'["“]([^"“”]*undefined[^"“”]*)["”]', re.I)


def undefined_output_errors(spec_text: str, top_l1: dict, prompt_text: str = "") -> list[str]:
    """5~7절에서 출력 포트 값을 미정의로 둔 요구사항. 리셋 없는 도메인의 첫 값 전 출력, 리셋 포트를 말하는 문장(한쪽만 리셋 등),
    원문의 "undefined" 구절을 그대로 인용한 문장은 예외다."""
    from pipeline.spec.parse import parse

    outs: list[str] = []
    for p in top_l1.get("ports", []):
        for sgl in (p["signals"] if "bundle" in p else [p]):
            if sgl.get("dir") == "output":
                outs.append(sgl["name"])
    resets = [d["reset"]["port"] for d in top_l1.get("domains", []) if (d.get("reset") or {}).get("port")]
    prompt_words = " ".join(prompt_text.split()).lower()
    errs = []
    for r in parse(spec_text).requirements:
        if r.section not in (5, 6, 7) or r.level != "미정의" or _UNDEF_EXEMPT_RE.search(r.text):
            continue
        if any(re.search(rf"(?<![A-Za-z0-9_]){re.escape(p)}(?![A-Za-z0-9_])", r.text) for p in resets):
            continue
        if any(" ".join(q.split()).lower() in prompt_words for q in _UNDEF_QUOTE_RE.findall(r.text)):
            continue
        hit = [o for o in outs if re.search(rf"(?<![A-Za-z0-9_]){re.escape(o)}(?![A-Za-z0-9_])", r.text)]
        if hit:
            errs.append(f"{UNDEFINED_TAG} {r.id}: 출력 {', '.join(hit)}의 값을 미정의로 둠. 채점은 모든 출력을 비교하므로 "
                        "원문이 암시하는 기본값(접근 사이클의 읽기 다중화 선택 없음·미매핑은 0, 레지스터 출력은 갱신 사이클 밖에서 마지막 값 유지, 데이터 변환 경로의 해당 없음은 그대로 통과, 쓰기 조건 아니면 "
                        "이전 값 유지, 별도 지침 없는 예약 비트는 쓴 값 저장)을 (필수)로 정하고 근거를 10절 [LESSON]에 남긴다")
    return errs


def coverage_errors(prompt_text: str, spec_text: str, top: str, minimum: float = COVERAGE_MIN) -> list[str]:
    cov = prompt_coverage(prompt_text, spec_text, top)
    if cov["total"] < COVERAGE_MIN_TOKENS or cov["ratio"] >= minimum:
        return []
    shown = cov["missing"][:40]
    more = f" 외 {len(cov['missing']) - len(shown)}개" if len(cov["missing"]) > len(shown) else ""
    return [f"[벤치 검사] PROMPT_COVERAGE 원문 식별자·비트 범위·수치 {cov['found']}/{cov['total']} ({cov['ratio']:.0%})가 SPEC에 남음 "
            f"(기준 {minimum:.0%}). 빠진 항목을 5절 디코드 표, 7절 경계 조건, 9절 필수 구조에 그대로 옮긴다: {', '.join(shown)}{more}"]


def bench_spec_check(top_l1: dict, prompt_text: str, top: str):
    """SpecWriter 종료 검사: 기존 spec_gate(헤더 인터페이스 대조 + 2절 도메인 자연어 확정 허용) + 출력 미정의 금지(항상) + 원문 커버리지(첫 작성 뒤 한 번만 다시 쓰게 한다)."""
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
        if calls[0] == 1:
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
- Use Verilog-2001 syntax such as `input [7:0] a`, `output reg [7:0] b` (the grader is Icarus Verilog). Do not use `logic`.
- Record parts that can be read two ways as comments `// Q: ...` after `endmodule`.
- Mark clock and reset ports after `endmodule`, one line each: `// @clock <port> posedge|negedge`,
  `// @reset <port> active-low|active-high async|sync`. Write them as the specification states; for what it does not state, follow standard convention but record it in `// Q:`.
  If the specification does not state whether the reset is synchronous or asynchronous, write `async`.

## Rules
- Do not create or modify files other than `{out}`.
"""

def header_check(top: str):
    def _check(work: Path) -> list[str]:
        text = (work / HEADER_OUT).read_text(encoding="utf-8", errors="replace")
        errs: list[str] = []
        if re.search(r"^\s*(always|assign|initial)\b", text, re.M):
            errs.append("헤더에 본문(always/assign/initial)이 있음: 포트와 파라미터 선언만 쓴다")
        tree = pyslang.SyntaxTree.fromText(text)
        comp = pyslang.Compilation()
        comp.addSyntaxTree(tree)
        diags = [d for d in comp.getAllDiagnostics() if d.isError()]
        if diags:
            errs.append("헤더가 파싱되지 않음: " + "; ".join(str(d.code) for d in diags[:3]))
        tops = [i for i in comp.getRoot().topInstances if i.name == top]
        if not tops:
            errs.append(f"모듈 이름이 {top!r}가 아님")
        elif not [p for p in tops[0].body.portList if p.kind == pyslang.SymbolKind.Port]:
            errs.append("포트가 하나도 없음")
        return errs
    return _check


def attachment_inputs(attachments: list[str]) -> dict[str, Path]:
    """명세가 참조하는 그림(attachments)을 figures/<이름> 및 원문 상대 경로(figures/<하위폴더>/<이름>, readme_files/..., docs/images/... 등)로 매핑한다."""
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


def ensure_header(item: BenchItem, work_dir: Path, roles: roles_mod.Roles, isolate: bool = True) -> TaskResult | None:
    """헤더가 없는 문제(CVDP)는 HeaderWriter 에이전트가 프롬프트만 보고 헤더를 쓴다. 한 번 쓴 헤더는 work_dir에 남겨 다시 쓰지 않는다.
    테스트벤치(채점 기준)는 공식 설정대로 헤더 작성에 쓰지 않는다."""
    if item.header_sv.strip():
        return None
    out = Path(work_dir).resolve() / "header_writer" / "header.sv"
    if out.exists():
        item.header_sv = str(out)
        return None
    inputs: dict[str, str | Path] = {"prompt.txt": item.prompt_text}
    for c in item.cells:
        if Path(c).exists():
            inputs[f"cells/{Path(c).name}"] = Path(c)
    inputs.update(attachment_inputs(item.attachments))
    task = Task("spec_writer", f"bench_header/{item.id}", HEADER_TASK.format(top=item.top, out=HEADER_OUT), inputs=inputs,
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
    res = run_task(cfg, task, agent_work, check=header_check(item.top), retries=roles.limits.get("agent_retries", 2), run_root=run_root)
    if not res.ok:
        raise RuntimeError(f"헤더 작성 실패: {res.errors[:3]}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(Path(res.outputs[HEADER_OUT]).read_text(encoding="utf-8"), encoding="utf-8")
    item.header_sv = str(out)
    return res


def add_table_ports(header: str, raw_header: str, prompt_text: str, top: str, lessons: list[str]) -> str:
    """원문 입출력 표에는 있는데 헤더에 빠진 포트를 ANSI 헤더에 더한다 (RealBench sd_controller_wb: 채점 TB가 연결함).

    Block Top의 표일 때만: 표의 포트 80% 이상이 헤더에 있고, 헤더 포트의 절반 이상이 표에 있어야 한다 (하위 모듈 표는 거른다).
    방향이 input/output이고 폭이 숫자인 행만 더한다. 원래 헤더에 이름이 있으면 (ifdef로 빠진 것) 더하지 않는다."""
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
                for k, pat in (("dir", r"direction|port type|i/o|방향"), ("width", r"width|size|bit|폭"), ("name", r"name|signal|이름|신호"))}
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
    lessons.append(f"[헤더 보충] 원문 입출력 표에 있으나 header.sv에 없던 포트를 더함: {', '.join(new)} (표의 방향·폭 기준, 사용자 확인 필요).")
    body = header[m.start():m.end()]
    cut = body.rfind(")")
    body = body[:cut].rstrip() + ",\n" + ",\n".join(new.values()) + "\n" + body[cut:]
    return header[:m.start()] + body + header[m.end():]


def extract_header_l1(item: BenchItem, work_dir: Path) -> tuple[dict, str, dict]:
    """모듈 헤더 SV와 프롬프트에서 Block Top L1과 2~4절 마크다운 표(`tables.md`), `notes.json`을 결정론적으로 추출한다."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_text = _read_header_text(item.header_sv)
    lessons: list[str] = list(item.eval.extra.get("header_lessons", []))   # 어댑터가 헤더를 고친 기록 (ChipVerilog i2c)
    clean_hdr = strip_to_header(raw_text, item.top, lessons)
    incdirs = [Path(p).resolve() for p in item.incdirs]
    cells = [Path(p).resolve() for p in item.cells if Path(p).exists()]
    # 제공 셀에 `timescale이 있는데 헤더에 없으면 slang이 MissingTimeScale로 거부한다 (CVDP gcd): 셀의 지시문을 헤더 앞에 둔다
    if "`timescale" not in clean_hdr:
        for c in cells:
            if m := re.search(r"^\s*`timescale\b.*$", c.read_text(encoding="utf-8", errors="replace"), re.M):
                clean_hdr = m.group(0).strip() + "\n" + clean_hdr
                break
    # 헤더가 매크로를 쓰는데 그 정의가 셀의 `include에만 있으면 (ChipVerilog IF_stage의 `PC_WIDTH, mips_16_defs.v) 셀이 빠진
    # 추출 경로(셀만 slang이 거부할 때)에서 정의가 사라진다. 셀의 `include 줄 중 헤더에 없는 것을 헤더 앞에 둔다
    if re.search(r"`(?!timescale|include|define|ifdef|ifndef|else|elsif|endif|undef)[A-Za-z_]\w*", clean_hdr):
        incs: list[str] = []
        for c in cells:
            for m in re.finditer(r'^\s*`include\s+"([^"]+)"', c.read_text(encoding="utf-8", errors="replace"), re.M):
                ln = m.group(0).strip()
                # 찾을 수 있는 파일만 (include 경로나 셀 옆). 못 찾는 include를 넣으면 멀쩡한 추출이 깨진다
                found = any((d / m.group(1)).is_file() for d in [*incdirs, c.parent])
                if found and ln not in clean_hdr and ln not in incs:
                    incs.append(ln)
        if incs:
            clean_hdr = "\n".join(incs) + "\n" + clean_hdr
    clean_hdr = add_table_ports(clean_hdr, raw_text, item.prompt_text, item.top, lessons)
    (work_dir / "header.sv").write_text(clean_hdr, encoding="utf-8")

    # 클럭 에지·리셋 극성/동기는 프롬프트와 헤더로만 정한다. 정답 RTL(reference_rtl)에서 힌트를 뽑지 않는다 (엔진 간 공정 비교)
    # 감응 목록을 읽을 코드: 제공 셀과 CVDP 컨텍스트 RTL (정답 RTL은 넣지 않는다)
    code_files = [*cells, *[Path(c) for c in item.eval.extra.get("context_rtl", [])]]
    code_texts = [f.read_text(encoding="utf-8", errors="replace") for f in code_files if Path(f).is_file()]
    aug_file = _inject_dummy_seq_if_empty(clean_hdr, item.top, item.prompt_text, incdirs, item.defines, item.params, work_dir, lessons=lessons,
                                          code_texts=code_texts, header_raw=raw_text)

    inp = Inputs([*cells, aug_file], item.top, dict(item.params), incdirs, dict(item.defines))
    r1_res = r1_mod.run(inp, work_dir)
    cell_names = {c.name for c in cells}
    if cells and (rej := r1_res.get("rejects")) and all(r.get("file") in cell_names for r in rej):
        # 제공 셀만 slang에서 거부됨 (ChipVerilog fpu: fpu_div.v의 ANSI 포트를 본문에서 다시 `reg`로 선언. iverilog·공식 채점은 받아들임).
        # 헤더는 셀 없이도 추출되므로 셀을 빼고 다시 추출하고, 셀은 그대로 생성·채점에 쓴다
        lessons.append(f"[헤더 추출] 제공 셀 {sorted({r['file'] for r in rej})}을(를) slang이 거부해 셀 없이 헤더를 추출함: "
                       f"{rej[0].get('message', '')[:120]}")
        r1_res = r1_mod.run(Inputs([aug_file], item.top, dict(item.params), incdirs, dict(item.defines)), work_dir)
    if r1_res.get("rejects") or not r1_res.get("ok"):
        raise RuntimeError(f"R1 헤더 추출 실패: {r1_res.get('rejects') or r1_res.get('validate')}")

    irs = {p.name.removesuffix(".ir.json"): json.loads(p.read_text(encoding="utf-8"))
           for p in sorted((work_dir / "r1" / "ir").glob("*.ir.json"))}
    req = r2_mod.make_request(r1_res, irs)

    # R2 무인 자동 응답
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
        raise RuntimeError(f"R2 응답 설정 오류: {errs}")
    applied_irs, apply_errs = r2_mod.apply(req, r1_res, irs)
    if apply_errs:
        raise RuntimeError(f"R2 적용 오류: {apply_errs}")

    top_ir = applied_irs[item.top]
    # 헤더 `define 매크로는 R1에서 local 파라미터가 된다. SPEC 표(4절)는 local 파라미터를 담지 않으므로
    # 포트 타입의 매크로 이름을 값으로 바꾼다 (ChipVerilog cordic `XY_BITS, or1200 `OR1200_OPERAND_WIDTH)
    local_vals = {p["name"]: str(p["default"]) for p in top_ir.get("params", []) if p.get("local")}

    def _fold_widths(t: str) -> str:
        # 매크로를 펼쳐 겹괄호가 길게 쌓인 상수 폭은 숫자로 접는다 (에이전트가 옮겨 쓰다 깨뜨림)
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
        # local 파라미터는 참조되는 것이 앞에 온다. 뒤에서부터 바꿔야 값 안의 매크로 이름도 다시 바뀐다
        for name, val in reversed(list(local_vals.items())):
            if re.search(rf"\b{re.escape(name)}\b", t):
                t = re.sub(rf"\b{re.escape(name)}\b", val if re.fullmatch(r"\d+", val) else f"({val})", t)
                lessons.append(f"헤더 매크로 폭: 포트 타입의 {name}를 값 {val}로 바꿔 SPEC에 썼다 (매크로를 바꾸면 SPEC도 바꿔야 한다).")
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
    # 프롬프트 본문과 헤더 파라미터의 충돌, 고정 지연 설계의 단 수 힌트는 결정론적으로 찾아 작성자가 놓치지 못하게 LESSON으로 둔다
    conflicts = prompt_param_conflicts(item.prompt_text, top_l1["params"])
    lessons.extend(conflicts)
    depth, depth_why = latency_hint(item.prompt_text)
    if depth:
        lessons.append(f"지연 추정: prompt.txt에 지연 수가 없어 {depth_why}로 파이프라인 깊이를 최소 {depth}단으로 보았다. "
                       f"6절 지연은 이 값을 기준으로 쓰되 사용자가 확인해야 한다.")
    edge_hint = edge_detection_hint(item.prompt_text)
    if edge_hint:
        lessons.append(edge_hint)
    cfg_macros = config_macros(item.prompt_text, incdirs, item.defines, raw_text)
    if cfg_macros["undefined"]:
        lessons.append(f"구성 매크로: prompt.txt가 말하는 {', '.join(cfg_macros['undefined'])}은(는) 제공 include에 정의되어 있지 않다"
                       "(주석 처리됨). 채점 정답은 이 매크로 없이 컴파일되므로 정의되지 않은 쪽 구성을 구현 대상으로 삼고 "
                       "정의된 쪽 동작은 범위 밖에 둔다.")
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
    """정답 RTL(reference_rtl)을 절대 노출하지 않고 프롬프트와 헤더, 2~4절 표만 주는 BenchSpecWriter Task."""
    inputs: dict[str, str | Path] = {
        "template.md": TEMPLATE,
        "tables.md": tables,
        "prompt.txt": item.prompt_text,
        "header.sv": header_text,
        "notes.json": json.dumps(notes, ensure_ascii=False, indent=2),
    }
    inputs.update(attachment_inputs(item.attachments))
    text = BENCH_SPEC_TASK.format(top=item.top, out=OUT)
    return Task("spec_writer", f"bench_spec/{item.id}", text, inputs=inputs, outputs=[OUT], write_scope=["out/"])


def generate_spec(item: BenchItem, work_dir: Path, roles: roles_mod.Roles, isolate: bool = True) -> tuple[Path | None, list[str], TaskResult]:
    """BenchItem에서 L1 추출 → BenchSpecWriter 실행 → spec_gate 검증을 거쳐 고정된 spec.md를 생성한다."""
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
    # 재시도를 다 쓰고 남은 것이 출력 미정의뿐이면 경고만 남기고 진행한다 (설계를 시험해 보지 못하고 끝나는 것보다 낫다)
    if not res.ok and not (res.errors and all(e.startswith(UNDEFINED_TAG) for e in res.errors)):
        return None, res.errors, res

    spec_out = work_dir / "spec.md"
    # 원문 전문을 부록으로 붙여 Architect·Author·Verifier·Repair가 SPEC에서 빠진 세부를 원문에서 찾을 수 있게 한다
    spec_out.write_text(with_prompt_appendix(Path(res.outputs[OUT]).read_text(encoding="utf-8"), item.prompt_text), encoding="utf-8")
    gate_errs = spec_writer.gate(spec_out, top_l1, allow_domain_refine=True)
    warns = undefined_output_errors(spec_out.read_text(encoding="utf-8"), top_l1, item.prompt_text)
    if warns:
        (work_dir / "spec_warnings.txt").write_text("\n".join(warns) + "\n", encoding="utf-8")
        print(f"[{item.id}] 경고: 출력 미정의 {len(warns)}건을 남긴 채 진행", flush=True)
    if not gate_errs:
        from pipeline.spec.l1 import block_top_l1
        from pipeline.spec.parse import load as load_spec
        final_l1, _ = block_top_l1(load_spec(spec_out))
        (work_dir / "l1_extract" / "top.l1.json").write_text(json.dumps(final_l1, ensure_ascii=False, indent=2), encoding="utf-8")
        (work_dir / "l1_extract" / "tables.md").write_text(spec_tables.tables_md(final_l1), encoding="utf-8")
    return (spec_out if not gate_errs else None), gate_errs, res
