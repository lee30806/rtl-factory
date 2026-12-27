"""Architect 에이전트: SPEC과 Block Top L1을 받아 모듈 트리를 정하고 인터페이스를 동결한다.

볼 수 있는 것: SPEC, SPEC 표에서 만든 Block Top의 L1, IR 안내서.
쓸 수 있는 것: `out/ir/<모듈>.ir.json`(Block Top은 L1 + instances + connections, 하위 모듈은 L1만), `out/assumptions.json`.
재구성(make_revise_task): 형제 모듈의 Repair들이 실패 원인을 서로 넘겨 Design-lead가 근본 원인 수정을 요청하면, 지금 모듈 트리와
충돌 경위(`conflict.json`)를 받아 모듈 경계와 하위 모듈 L1을 다시 정한다. Block Top의 L1은 그대로라서 Verifier 테스트는 그대로 쓴다.
종료 게이트: Block Top의 L1이 바뀌지 않음, Block Top이 V1~V10 통과(하위 모듈 L1을 라이브러리로), 하위 모듈 L1이 V1~V3 통과,
             가정 목록이 있음, 하위 모듈끼리 잇는 포트가 여러 필드를 묶은 워드가 아님(폭이 파라미터 둘 이상의 합),
             하위 모듈끼리 잇는 연결마다 계약(`out/contracts.json`: 실어 나르는 값의 뜻, 레지스터 단 수와 ready 관계)이 있음,
             하위 모듈 수 상한(max_modules, P11 R6 재생성)을 넘지 않음.
계약은 스케줄러가 그 연결의 양쪽 모듈 Author와 Repair에게 준다 (형제 모듈을 따로 쓰는 Author들이 같은 뜻과 시점을 쓰게).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from pipeline.agents.task import ROOT, SPEC_GUIDE, Task
from pipeline.ir.model import Module, frozen_l1
from pipeline.validator.checks import errors, validate

GUIDE = ROOT / "pipeline" / "agents" / "prompts" / "ir_guide.md"
EXAMPLE_TOP = ROOT / "tests" / "fixtures" / "pkt_rx_top.ir.json"
EXAMPLE_MOD = ROOT / "tests" / "fixtures" / "pkt_parser.ir.json"

CELLS_NOTE = """
## Provided cells (cells/)
- The `cells/` directory provides the actual Verilog/SystemVerilog files of external submodules.
- A submodule with the same name as a provided cell must declare that file's port names, directions, bit widths and clock/reset signal names **exactly as-is** in its L1 (`out/ir/<module>.ir.json`), and be instantiated/connected in the Block Top.
- Declaring or connecting imaginary signals not in the provided cell's port list (e.g. connecting a single clk when the real cell has wclk/rclk, or adding nonexistent reset/flag signals) is rejected immediately by the checks.
"""

TASK = """\
# Task: define the module tree and interfaces of the {top} Block Top

You are the Architect agent of an RTL generation pipeline. You decide the module tree and define each module's interface (L1).
You do not write behavior (L2, L3). The Author writes that for each module.

## Core principles (SPEC-First & no web search)
1. **The SPEC is the Single Source of Truth.**
   - Reflect the requirements and constraints of SPEC sections 5–7 and 9 precisely in the module partitioning, and do not arbitrarily add imaginary signals or features not stated in the SPEC.
2. **Web search and external reverse engineering are absolutely forbidden (NO WebSearch / NO WebFetch / Zero-Leakage Isolation)**:
   - Never call web search or external network tools such as `search_web`, `WebSearch` or `WebFetch`.
   - Exploring or reading the host file system outside the current working directory (`.`) (parent directory `..`, `/Users/...`, `build/datasets/...`, original/reference RTL files, etc.) is strictly forbidden.
   - Design the module tree referring only to the local files provided in the current working directory (`spec.md`, `block_top.json`, `guide.md`, etc.).
3. **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints)**:
   - **When the SPEC requirements conflict with the IR schema or static lint rules, always give the SPEC requirements top priority.**
   - Do not arbitrarily change or reduce the SPEC's interface and behavior requirements because of schema or tool constraints.

## Inputs
- `spec_guide.md`: the SPEC reading guide. It states the purpose and binding force of each section. Read it before `spec.md`
- `spec.md`: the fixed SPEC. Distribute the section 6 latencies and section 9 required structure into submodule contracts without changing the total. Section 10 [SPEC 재검토 알람] (SPEC review alarm) items are intentional non-standard structures
- `block_top.json`: the Block Top's L1 built from the tables in SPEC sections 2–4 (do not change it)
- `guide.md`: IR authoring guide (roles, bundles, domains, connection rules)
- `examples/`: IR examples of a Block Top (`pkt_rx_top`) and a submodule (`pkt_parser`)

## What to do
1. Define the module tree. **The default is a single module: do not create submodules.** Then the Author writes all behavior inside the Block Top itself:
   write the Block Top IR with the L1 of `block_top.json` only (no `instances`, no `connections`, no `blocks`), no submodule files, and `{{"contracts": []}}`.
   Split into submodules only when the SPEC or its appendix (the original prompt) explicitly asks for submodules or a module hierarchy, or names submodules or
   instances to create, or when you must instantiate a provided cell. A design being large or having several functions is not a request.
   The rest of these steps about submodules applies only to that case. A Block Top that has instances cannot have behavior blocks (only the synchronizer cells
   `cdc_sync` and `cdc_fifo`), so then all behavior goes into submodules (role `module`), split neither too large nor too fine.
   There is only one level: every submodule is instantiated by the Block Top itself. If the SPEC asks for a module inside a submodule, do not declare
   the inner one; its behavior is written inside the enclosing submodule.
2. For each submodule, write an IR containing only L1 (module, role, params, domains, ports) to `out/ir/<module>.ir.json`.
3. Write the Block Top IR to `out/ir/{top}.ir.json`. Keep the L1 of `block_top.json` as-is and add `instances` (parameter bindings, domain_map) and
   `connections`. If bundles have the same protocol, connect them at once by bundle name (e.g. `self.s_axis` → `u_core.s_axis`).
   When you instantiate a submodule (including provided cells), its outputs must be connected to the inputs of the module that uses the result or to Block Top outputs. Instances whose
   results are discarded are rejected by the checks.
   If the SPEC (section 9 `#### 원문 명시 인스턴스` (instances specified by the original), appendix original text) gives a submodule instance name,
   instantiate that submodule with exactly that name at the position the original states. The original IP's testbench sometimes reads internal names via hierarchical paths.
4. Write what you decided because the SPEC did not (module boundaries, protocols between submodules, latency allocation, etc.) to `out/assumptions.json`
   as `{{"assumptions": [{{"text": "...", "affects": [...]}}, ...]}}`. `affects` is what the assumption touches:
   `l1` (interpretation of Block Top ports, parameters, protocols), `timing` (latency, throughput, cycle timing), `reset` (reset behavior),
   `spec_gap` (defines behavior the SPEC left unspecified or undefined). Decisions that only allocate within the block (module boundaries, ports between submodules) get `[]`.
   Assumptions with non-empty `affects` are reviewed by a human.
5. For each connection between submodules (neither end is `self`), write a contract to `out/contracts.json`
   as `{{"contracts": [{{"from": "<instance>.<port or bundle>", "to": "<instance>.<port or bundle>", "carries": "...", "timing": "..."}}, ...]}}`.
   The two modules are written by separate Authors, and each Author matches the boundary seeing only this contract and its own L1. So write it so the two cannot read it differently.
   - `carries`: the meaning of the values carried. For each field, what it is (raw input as-is or a processed result), and when end markers or error flags are 1.
   - `timing`: how many cycles after the sending module receives the Block Top input it outputs on this connection (register stage count),
     how many cycles after receiving the receiving module outputs, whether ready depends combinationally on valid or other inputs, and how many items are buffered.
   How the SPEC latency (section 6) was split between the two modules must be visible here. With a single submodule, `{{"contracts": []}}`.
   - If SPEC section 6 defines a fixed latency (N cycles) and there are connections between submodules, write `"stage_budget": {{"<instance>": <register stage count>, ...}}`
     in the same file. List the register stage count inside each instance the data passes through from Block Top input to output; the sum must be N.
     Do not move stages across module boundaries or add registers not in the SPEC to boundary signals (the checks reject a different sum).
6. Fix until `python3 tools/pl.py validate out/ir/{top}.ir.json --lib out/ir` gives `"ok": true`.
   Submodules have no behavior yet, so do not check them with `validate`. A single-module Block Top has no behavior yet either, so do not run `validate` on it.

## Rules
- Do not create or modify files outside `out/`.
- Connect clocks and resets only via `domain_map`.
- Do not pack multiple fields (data, last, id, etc.) into one word between submodules. If the packing module and the unpacking module choose bit orders separately,
  they diverge. Give each field its own port. If it must be stored as a word in memory, put both packing and unpacking inside the module that owns the memory.
- Define cross-domain status flags so that 0 is the safe meaning (the `dst` of a `cdc_sync` is 0 right after reset and changes late). Example: "peer is ready" (1 = proceed).
  Record that meaning in the port name and the assumption list.
- Between domains in different clock groups (a reference domain and its divided domains, `sync_to`), pass only through synchronizer cells. For 1-bit level signals use `cdc_sync` `2ff`,
  for pulses `pulse`, for multi-bit values `cdc_fifo` (valid/ready). Within the same clock group, connect without cells.
  Only when the SPEC describes a hand-written synchronizer, gray-coded pointer or enable-qualified data transfer, use the hand-written crossing forms of ir_guide instead.
- Resets use one style across the whole design. As the SPEC's domain table specifies, make all domains either asynchronous-reset or synchronous-reset.
- Give each submodule domain its own clock and reset ports. If the Block Top synchronizes reset inside the block (`reset.synchronize`),
  each domain gets its own synchronized reset, so two domains sharing one reset port cannot be connected.
- If the Block Top has inout ports, put a `tristate` block in the Block Top (the blocks table in `guide.md`), and give submodules
  `<name>_o`, `<name>_oe` (outputs) and `<name>_i` (input) ports instead of inout. The Block Top receives these three as wire signals and connects them to the `tristate`'s o, oe, i.
- Even a non-standard synchronization latency or extra register stage count, if explicitly required by the SPEC, must not be arbitrarily omitted or changed: **keep the SPEC as-is for now**, and raise a SPEC review alarm by adding an item `{{"text": "[SPEC 재검토 알람] ...", "affects": ["timing"]}}` to `out/assumptions.json`.
{limit}"""

LIMIT = """- Use at most {n} submodules (role `module`). This block is not large, and splitting it only adds contracts between modules.
  With one, put all behavior in a single submodule under the Block Top.
"""


REVISE = """
## Restructuring request (Design-lead)
Running Author and Repair with the current module tree, the Repairs of sibling modules passed the cause of the same failure back and forth.
This signals that the decisions needed to satisfy one requirement (e.g. output timing and the ready at that time) are split across a module boundary, so fixing any single module
cannot resolve it. The Design-lead has requested fixing the root cause in the module tree.
- `current/`: the current module tree (Block Top IR and submodule L1s)
- `conflict.json`: for each conflict, the failed requirement and first mismatch, how the Repairs passed it to each other (modules and reasons), and the lead's notes
Redo the steps above, but change module boundaries or the interfaces between submodules so that the state and decisions needed to satisfy the conflicting requirement live inside one module
(merge modules, move boundaries, or add needed signals to the interface). Leave parts unrelated to the conflict as they are.
Write what you changed and why at the very start of the assumption list in `out/assumptions.json`. Do not change the Block Top's L1 this time either.
Also rewrite the contracts (`out/contracts.json`) of connections whose boundaries remain. If the conflict arose because the two modules read a contract's meaning or timing differently,
write that part more clearly (`current/contracts.json` is the current contract).
"""


def cell_port_names(cell: Path) -> dict[str, list[str]]:
    """셀 파일 안의 모듈별 포트 이름 목록 (선언 순서). ANSI와 non-ANSI를 모두 읽는다."""
    text = Path(cell).read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"//.*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"/\*[\s\S]*?\*/", "", text)
    out: dict[str, list[str]] = {}
    mod_re = re.compile(r"\bmodule\s+([A-Za-z_]\w*)([\s\S]*?)\bendmodule\b")
    decl_re = re.compile(
        r"\b(?P<dir>input|output|inout)\b"
        r"(?:\s+(?:wire|reg|logic|signed|unsigned|\w+_t)\b(?=\s*[\[A-Za-z_]))*"
        r"(?:\s*\[[^\]]+\])*"
        r"(?P<rest>[\s\S]*?)(?=(?:\b(?:input|output|inout)\b|;|\)\s*;|\Z))"
    )
    for m in mod_re.finditer(text):
        mname = m.group(1)
        body = m.group(2)
        ports: list[str] = []
        for dmatch in decl_re.finditer(body):
            rest = dmatch.group("rest")
            rest = re.sub(r"=[^,]+", "", rest)
            rest = re.sub(r"\[[^\]]+\]", "", rest)
            for tok in rest.split(","):
                tok = tok.strip()
                m_ident = re.search(r"\b([A-Za-z_]\w*)\b", tok)
                if m_ident:
                    name = m_ident.group(1)
                    if name not in ("input", "output", "inout", "wire", "reg", "logic", "signed", "unsigned"):
                        if name not in ports:
                            ports.append(name)
        out[mname] = ports
    return out


def cell_port_errors(children: dict[str, dict], cells: list[Path] | None) -> list[str]:
    """제공 셀과 같은 이름의 하위 모듈이 셀에 없는 포트/도메인 신호를 쓰면 알린다."""
    if not cells:
        return []
    cell_ports: dict[str, list[str]] = {}
    for c in cells:
        if Path(c).is_file():
            cell_ports.update(cell_port_names(Path(c)))
    errs = []
    for n, c in children.items():
        if n not in cell_ports:
            continue
        valid = set(cell_ports[n])
        used = set()
        for d in c.get("domains", []):
            if d.get("clock"):
                used.add(d["clock"])
            rst = d.get("reset")
            if isinstance(rst, str):
                used.add(rst)
            elif isinstance(rst, dict) and rst.get("port"):
                used.add(rst["port"])
        for b in c.get("ports", []):
            for sig in b.get("signals", [b]):
                if sig.get("name"):
                    used.add(sig["name"])
        bad = sorted(used - valid)
        if bad:
            errs.append(f"[제공 셀] {n}: 실제 셀 파일에 없는 포트 {bad}를 씀. 실제 포트: {cell_ports[n]}")
    return errs


def make_revise_task(name: str, block_top_l1: dict, spec: str | Path, tree: dict, conflicts: list[dict],
                     max_modules: int | None = None, cells: list[Path] | None = None) -> Task:
    """lead의 근본 원인 수정 요청: 지금 트리(tree: {"top", "children", "contracts"})와 충돌 경위를 받아 모듈 트리를 다시 정한다."""
    t = make_task(name, block_top_l1, spec, max_modules, cells=cells)
    t.inputs["current/contracts.json"] = json.dumps({"contracts": tree.get("contracts", [])}, ensure_ascii=False, indent=1)
    t.inputs[f"current/{tree['top']['module']}.ir.json"] = json.dumps(tree["top"], ensure_ascii=False, indent=1)
    for n, ir in tree["children"].items():
        t.inputs[f"current/{n}.ir.json"] = json.dumps(ir, ensure_ascii=False, indent=1)
    t.inputs["conflict.json"] = json.dumps(conflicts, ensure_ascii=False, indent=1)
    t.text += REVISE
    return t


def make_task(name: str, block_top_l1: dict, spec: str | Path, max_modules: int | None = None,
              cells: list[Path] | None = None) -> Task:
    """max_modules: 하위 모듈 수 상한 (P11 R6 재생성에서 원본 모듈 수로 정함). None이면 제한 없음. cells: 제공 셀 파일 목록."""
    inputs = {"spec.md": Path(spec), "spec_guide.md": SPEC_GUIDE, "block_top.json": json.dumps(block_top_l1, ensure_ascii=False, indent=1),
              "guide.md": GUIDE, "examples/pkt_rx_top.ir.json": EXAMPLE_TOP, "examples/pkt_parser.ir.json": EXAMPLE_MOD}
    if cells:
        for c in cells:
            p = Path(c)
            if p.is_file():
                inputs[f"cells/{p.name}"] = p.resolve()
    top = block_top_l1["module"]
    cells_note = CELLS_NOTE if cells else ""
    text = TASK.format(top=top, limit=LIMIT.format(n=max_modules) if max_modules else "") + cells_note
    return Task("architect", name, text, inputs=inputs,
                outputs=[f"out/ir/{top}.ir.json", "out/assumptions.json"], write_scope=["out/"])


def read_tree(work: Path, top: str) -> tuple[dict, dict[str, dict], list[str]]:
    """(Block Top IR, 하위 모듈 L1, 가정 목록)."""
    irs = {}
    for p in sorted((work / "out" / "ir").glob("*.ir.json")):
        raw = json.loads(p.read_text(encoding="utf-8"))
        irs[raw.get("module", p.stem.removesuffix(".ir"))] = raw
    raw = json.loads((work / "out" / "assumptions.json").read_text(encoding="utf-8")).get("assumptions", [])
    # 문자열만 쓴 가정은 무엇을 건드리는지 모르므로 affects=None (사람이 검토)
    assumptions = [a if isinstance(a, dict) else {"text": str(a), "affects": None} for a in raw]
    top_ir = irs.pop(top)
    return top_ir, irs, assumptions


AFFECTS = {"l1", "timing", "reset", "spec_gap"}
CONTRACTS = "out/contracts.json"


def read_contracts(work: Path) -> list[dict]:
    p = Path(work) / CONTRACTS
    raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return [c for c in raw.get("contracts", []) if isinstance(c, dict)] if isinstance(raw, dict) else []


def sibling_links(top_ir: dict) -> list[tuple[str, str]]:
    """하위 모듈끼리 잇는 연결 (양쪽 끝점이 모두 self가 아님)."""
    return [(c["from"], c["to"]) for c in top_ir.get("connections", [])
            if not str(c.get("from", "self")).startswith("self") and not str(c.get("to", "self")).startswith("self")]


def contracts_for(contracts: list[dict], top_ir: dict, module: str) -> list[dict]:
    """이 모듈의 인스턴스가 한쪽 끝인 계약."""
    insts = {i["name"] for i in top_ir.get("instances", []) if i["module"] == module}
    return [c for c in contracts if str(c.get("from", "")).split(".")[0] in insts or str(c.get("to", "")).split(".")[0] in insts]


def contract_errors(top_ir: dict, contracts: list[dict]) -> list[str]:
    have = {(c.get("from"), c.get("to")) for c in contracts}
    errs = [f"[계약] {a} → {b}: out/contracts.json에 계약이 없음 (carries, timing)" for a, b in sibling_links(top_ir) if (a, b) not in have]
    for c in contracts:
        for k in ("carries", "timing"):
            if not str(c.get(k, "")).strip():
                errs.append(f"[계약] {c.get('from')} → {c.get('to')}: {k}가 비어 있음")
    return errs


def needs_review(a: dict) -> bool:
    """사람이 검토할 가정: L1, 타이밍, 리셋을 건드리거나 SPEC의 빈 곳을 정한 것, 또는 표시가 없는 것 (P8 회고)."""
    return a.get("affects") is None or bool(set(a["affects"]) & AFFECTS)


def packed_ports(top_ir: dict, children: dict[str, dict]) -> list[str]:
    """하위 모듈끼리 잇는 포트 중 폭이 자식 파라미터 둘 이상의 합인 것 (여러 필드를 한 워드로 묶은 것으로 봄).
    P8a async_fifo: 묶는 모듈과 푸는 모듈이 비트 순서를 따로 정해 한 비트씩 어긋났다."""
    insts = {i["name"]: i["module"] for i in top_ir.get("instances", [])}
    binds = {i["name"]: i.get("params", {}) for i in top_ir.get("instances", [])}
    top_params = {p["name"] for p in top_ir.get("params", [])}
    out = []
    for c in top_ir.get("connections", []):
        ends = [c.get(k, "").split(".", 1) for k in ("from", "to")]
        if any(len(e) != 2 or e[0] == "self" or e[0] not in insts for e in ends):
            continue
        for owner, port in ends:
            child = children.get(insts[owner]) or {}
            params = {p["name"] for p in child.get("params", [])}
            for b in child.get("ports", []):
                for sig in b.get("signals", [b]):
                    if port not in (b.get("bundle"), sig.get("name")):
                        continue
                    m = re.search(r"\[(.+):", sig.get("type", ""))
                    if not m:
                        continue
                    # 자식 파라미터 하나(WORD_WIDTH)에 합을 바인딩해 숨긴 경우도 보도록 인스턴스 바인딩으로 바꿔 본다
                    width = re.sub(r"[A-Za-z_]\w*", lambda x: f"({binds[owner][x.group(0)]})"
                                   if x.group(0) in params and x.group(0) in binds[owner] else x.group(0), m.group(1))
                    used = set(re.findall(r"[A-Za-z_]\w*", width)) & (params | top_params) if "+" in width else set()
                    if len(used) >= 2:
                        out.append(f'[묶음 워드] {owner}.{sig["name"]} ({sig["type"]}): 하위 모듈 사이에서 여러 필드를 한 워드로 '
                                   "묶어 넘기지 않는다. 필드마다 포트를 두거나, 묶기와 풀기를 같은 모듈(메모리를 가진 모듈) 안에 둔다")
    return sorted(set(out))


def dangling_instances(top_ir: dict, children: dict[str, dict]) -> list[str]:
    """출력이 하나도 이어지지 않은 인스턴스. 결과를 아무도 받지 않으므로 배선이 빠진 것이다
    (제공 셀을 Block Top에 두고 결과를 제어 모듈로 돌려보내지 않은 경우). 출력 일부만 쓰는 것은 허용한다."""
    used = set()
    for c in top_ir.get("connections", []):
        for k in ("from", "to"):
            inst, _, port = str(c.get(k, "")).partition(".")
            if port:
                used.add((inst, port))
    out = []
    for i in top_ir.get("instances", []):
        child = children.get(i["module"]) or {}
        outs, groups = [], []
        for b in child.get("ports", []):
            sigs = [x for x in b.get("signals", [b]) if x.get("dir") == "output"]
            outs += [x["name"] for x in sigs]
            if sigs and "bundle" in b:
                groups.append(b["bundle"])
        if outs and not any((i["name"], n) in used for n in [*outs, *groups]):
            out.append(f"[배선] {i['name']}({i['module']})의 출력 {outs[:6]}이 하나도 이어지지 않음: 결과를 쓰는 모듈 입력이나 "
                       f"Block Top 출력으로 잇는다")
    return out


def spec_latency(spec: str | Path) -> int | None:
    """SPEC 6절 (필수) 문장이 정한 고정 지연 사이클 수. 값이 하나로 정해질 때만 돌려주고, 여러 값이거나 "구현에 따름"이면 None."""
    from pipeline.spec.parse import parse
    try:
        reqs = parse(Path(spec).read_text(encoding="utf-8")).requirements
    except OSError:
        return None
    vals = set()
    for r in reqs:
        if r.section != 6 or r.level != "필수" or "구현에 따름" in r.text or not re.search(r"지연|latency|뒤|후", r.text, re.I):
            continue
        vals |= {int(v) for v in re.findall(r"(\d+)\s*(?:사이클|클럭|cycles?)", r.text, re.I)}
    vals.discard(0)
    return vals.pop() if len(vals) == 1 else None


def stage_budget_errors(top_ir: dict, work: Path, latency: int | None) -> list[str]:
    """하위 모듈이 직렬로 이어지는데 SPEC이 고정 지연을 정하면, Architect가 인스턴스별 단 수를 적고 그 합이 SPEC 지연과 같아야 한다.
    모듈 경계에서 레지스터 단이 옮겨지거나 늘어 사이클 등가가 깨지는 것을 막는다 (단일 파이프라인 연산기를 둘로 나눈 경우)."""
    if not latency or not sibling_links(top_ir):
        return []
    p = Path(work) / CONTRACTS
    try:
        raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except json.JSONDecodeError:
        return []                                   # contract_errors가 따로 알린다
    budget = raw.get("stage_budget") if isinstance(raw, dict) else None
    if not isinstance(budget, dict) or not budget:
        return [f"[단 배분] SPEC 6절 지연이 {latency}사이클인데 {CONTRACTS}에 stage_budget(인스턴스별 레지스터 단 수)이 없음"]
    insts = {i["name"] for i in top_ir.get("instances", [])}
    errs = [f"[단 배분] stage_budget의 {k}는 인스턴스가 아님" for k in budget if k not in insts]
    if not all(isinstance(v, int) and v >= 0 for v in budget.values()):
        return errs + ["[단 배분] stage_budget 값은 0 이상의 정수"]
    if sum(budget.values()) != latency:
        errs.append(f"[단 배분] stage_budget 합 {sum(budget.values())} ≠ SPEC 6절 지연 {latency}사이클: 모듈 경계로 단 수를 바꾸지 않는다")
    return errs


def check(block_top_l1: dict, max_modules: int | None = None, latency: int | None = None,
          cells: list[Path] | None = None):
    top = block_top_l1["module"]

    def _check(work: Path) -> list[str]:
        try:
            top_ir, children, assumptions = read_tree(work, top)
        except (OSError, json.JSONDecodeError, KeyError) as e:
            return [f"결과를 읽을 수 없음: {e}"]
        errs = []
        if top_ir.get("role") != "block_top":
            errs.append(f"{top}의 role이 block_top이 아님")
        mine, frozen = frozen_l1(top_ir), frozen_l1(block_top_l1)
        errs += [f"[동결] {top}.{k}: Block Top L1과 다름" for k in frozen if mine.get(k) != frozen.get(k)]
        lib = {n: Module(c) for n, c in children.items()}
        for n, c in children.items():
            if c.get("role") not in ("module", "external"):
                errs.append(f"{n}: 하위 모듈의 role은 module 또는 external")
            errs += [f"{n}: {i}" for i in errors(validate(Module(c), lib, upto=3))]
        # 단일 모듈(인스턴스 없음)은 Author가 동작을 쓰기 전이므로 하위 모듈 L1처럼 V3까지만 본다
        errs += [f"{top}: {i}" for i in errors(validate(Module(top_ir), lib, upto=10 if top_ir.get("instances") else 3))]
        used = {i["module"] for i in top_ir.get("instances", [])}
        errs += [f"쓰이지 않는 하위 모듈: {n} (하위 모듈은 Block Top이 직접 인스턴스하는 한 단계만 둔다. 다른 하위 모듈 안에 두는 모듈은 "
                 "선언하지 말고 그 동작을 감싸는 하위 모듈에 쓴다)" for n in children if n not in used]
        errs += packed_ports(top_ir, children)
        errs += dangling_instances(top_ir, children)
        errs += stage_budget_errors(top_ir, work, latency)
        try:
            errs += contract_errors(top_ir, read_contracts(work))
        except json.JSONDecodeError as e:
            errs.append(f"{CONTRACTS}를 읽을 수 없음: {e}")
        n_mod = sum(1 for c in children.values() if c.get("role") == "module")
        if max_modules and n_mod > max_modules:
            errs.append(f"하위 모듈(role module)이 {n_mod}개: {max_modules}개 이하로 둔다")
        if not assumptions:
            errs.append("가정 목록이 비어 있음 (SPEC이 정하지 않아 정한 것을 적음)")
        for a in assumptions:
            if not str(a.get("text", "")).strip():
                errs.append("가정에 text가 없음")
            if a.get("affects") is not None and (not isinstance(a["affects"], list) or set(a["affects"]) - AFFECTS):
                errs.append(f'가정의 affects는 {sorted(AFFECTS)} 중에서 고른 목록: {a.get("affects")!r}')

        # 제공 셀 포트 정합성 검사
        errs += cell_port_errors(children, cells)
        return errs
    return _check
