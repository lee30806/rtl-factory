"""Architect agent: receives the SPEC and the Block Top L1, decides the module tree and freezes the interfaces.

What it can see: SPEC, the Block Top L1 made from the SPEC tables, the IR guide.
What it can write: `out/ir/<module>.ir.json` (Block Top is L1 + instances + connections, child modules L1 only), `out/assumptions.json`.
Restructure (make_revise_task): when the Repairs of sibling modules pass the failure cause to each other and the Design-lead requests a root cause fix, it receives the current
module tree and the conflict history (`conflict.json`) and decides module boundaries and child L1 again. The Block Top L1 is unchanged, so Verifier tests are reused.
Exit gate: Block Top L1 unchanged, Block Top passes V1~V10 (child L1 as library), child L1 pass V1~V3,
             an assumption list exists, no port between child modules is a word bundling several fields (width is a sum of two or more parameters),
             every connection between child modules has a contract (`out/contracts.json`: meaning of the carried value, register stages and ready relation),
             and the number of child modules does not exceed the limit (max_modules, P11 R6 regeneration).
The scheduler gives contracts to the Authors and Repairs of the modules on both sides (so Authors writing sibling modules separately use the same meaning and timing).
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
- `spec.md`: the fixed SPEC. Distribute the section 6 latencies and section 9 required structure into submodule contracts without changing the total. Section 10 [SPEC review alarm] items are intentional non-standard structures
- `block_top.json`: the Block Top's L1 built from the tables in SPEC sections 2–4 (do not change it)
- `guide.md`: IR authoring guide (roles, bundles, domains, connection rules)
- `examples/`: IR examples of a Block Top (`pkt_rx_top`) and a submodule (`pkt_parser`)

## What to do
1. Define the module tree. **The default is a single module: do not create submodules.** Then the Author writes all behavior inside the Block Top itself:
   write the Block Top IR with the L1 of `block_top.json` only (no `instances`, no `connections`, no `blocks`), no submodule files, and `{{"contracts": []}}`.
   Split into submodules only when the SPEC or its appendix (the original prompt) explicitly asks for submodules or a module hierarchy, or names submodules or
   instances to create, or when you must instantiate a provided cell. A design being large or having several functions is not a request.
   The rest of these steps about submodules applies only to that case. Logic that belongs to the Block Top itself (whatever it needs between instances,
   and every register, stage or name the SPEC states in the top module) stays in the Block Top: set `"has_logic": true` in its IR, and the Author writes
   its blocks and wiring after you. Do not move such logic into submodules of your own (glue modules). Without `has_logic` the Block Top has only
   instances, connections and synchronizer cells (`cdc_sync`, `cdc_fifo`). Connections join whole ports only.
   There is only one level: every submodule is instantiated by the Block Top itself. If the SPEC asks for a module inside a submodule, do not declare
   the inner one; its behavior is written inside the enclosing submodule.
2. For each submodule, write an IR containing only L1 (module, role, params, domains, ports) to `out/ir/<module>.ir.json`.
3. Write the Block Top IR to `out/ir/{top}.ir.json`. Keep the L1 of `block_top.json` as-is and add `instances` (parameter bindings, domain_map) and
   `connections`. If bundles have the same protocol, connect them at once by bundle name (e.g. `self.s_axis` → `u_core.s_axis`).
   When you instantiate a submodule (including provided cells), its outputs must be connected to the inputs of the module that uses the result or to Block Top outputs. Instances whose
   results are discarded are rejected by the checks.
   If the SPEC (section 9 `#### Instances stated in the original`, appendix original text) gives a submodule instance name,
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
- Even a non-standard synchronization latency or extra register stage count, if explicitly required by the SPEC, must not be arbitrarily omitted or changed: **keep the SPEC as-is for now**, and raise a SPEC review alarm by adding an item `{{"text": "[SPEC review alarm] ...", "affects": ["timing"]}}` to `out/assumptions.json`.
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
    """Port name lists per module in a cell file (declaration order). Reads both ANSI and non-ANSI."""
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
    """Report if a child module with the same name as a provided cell uses a port or domain signal the cell lacks."""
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
            errs.append(f"[provided cell] {n}: uses port {bad}, which the actual cell file does not have. Actual ports: {cell_ports[n]}")
    return errs


def make_revise_task(name: str, block_top_l1: dict, spec: str | Path, tree: dict, conflicts: list[dict],
                     max_modules: int | None = None, cells: list[Path] | None = None) -> Task:
    """Root cause fix request of the lead: receives the current tree (tree: {"top", "children", "contracts"}) and conflict history and decides the module tree again."""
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
    """max_modules: limit on the number of child modules (set from the original module count in P11 R6 regeneration). None means no limit. cells: list of provided cell files."""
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
    """(Block Top IR, child module L1, assumption list)."""
    irs = {}
    for p in sorted((work / "out" / "ir").glob("*.ir.json")):
        raw = json.loads(p.read_text(encoding="utf-8"))
        irs[raw.get("module", p.stem.removesuffix(".ir"))] = raw
    raw = json.loads((work / "out" / "assumptions.json").read_text(encoding="utf-8")).get("assumptions", [])
    # an assumption written as a string only does not say what it affects, so affects=None (a person reviews it)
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
    """Connections between child modules (neither endpoint is self)."""
    return [(c["from"], c["to"]) for c in top_ir.get("connections", [])
            if not str(c.get("from", "self")).startswith("self") and not str(c.get("to", "self")).startswith("self")]


def contracts_for(contracts: list[dict], top_ir: dict, module: str) -> list[dict]:
    """Contracts where an instance of this module is one end."""
    insts = {i["name"] for i in top_ir.get("instances", []) if i["module"] == module}
    return [c for c in contracts if str(c.get("from", "")).split(".")[0] in insts or str(c.get("to", "")).split(".")[0] in insts]


def contract_errors(top_ir: dict, contracts: list[dict]) -> list[str]:
    have = {(c.get("from"), c.get("to")) for c in contracts}
    errs = [f"[contract] {a} → {b}: out/contracts.json has no contract (carries, timing)" for a, b in sibling_links(top_ir) if (a, b) not in have]
    for c in contracts:
        for k in ("carries", "timing"):
            if not str(c.get(k, "")).strip():
                errs.append(f"[contract] {c.get('from')} → {c.get('to')}: {k} is empty")
    return errs


def needs_review(a: dict) -> bool:
    """Assumptions a person should review: those touching L1, timing or reset, filling a gap in the SPEC, or without a marker (P8 retrospective)."""
    return a.get("affects") is None or bool(set(a["affects"]) & AFFECTS)


def packed_ports(top_ir: dict, children: dict[str, dict]) -> list[str]:
    """Ports between child modules whose width is a sum of two or more child parameters (seen as several fields bundled into one word).
    P8a async_fifo: the packing and unpacking modules decided the bit order separately and were off by one bit."""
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
                    # also look at the case of hiding the sum by binding it to one child parameter (WORD_WIDTH), so substitute the instance binding
                    width = re.sub(r"[A-Za-z_]\w*", lambda x: f"({binds[owner][x.group(0)]})"
                                   if x.group(0) in params and x.group(0) in binds[owner] else x.group(0), m.group(1))
                    used = set(re.findall(r"[A-Za-z_]\w*", width)) & (params | top_params) if "+" in width else set()
                    if len(used) >= 2:
                        out.append(f'[bundled word] {owner}.{sig["name"]} ({sig["type"]}): do not pack several fields into one word between submodules. '
                                   "Give each field its own port, or keep packing and unpacking in the same module (the one that has the memory)")
    return sorted(set(out))


def dangling_instances(top_ir: dict, children: dict[str, dict]) -> list[str]:
    """Instances with no output connected. Nobody receives the result, so wiring is missing
    (a provided cell placed in Block Top whose result is not returned to the control module). Using only some outputs is allowed."""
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
            out.append(f"[wiring] none of the outputs {outs[:6]} of {i['name']}({i['module']}) is connected: connect them to a module input that uses the result or "
                       f"to a Block Top output")
    return out


def spec_latency(spec: str | Path) -> int | None:
    """Fixed latency cycle count set by the (required) sentences of SPEC section 6. Returned only when a single value is determined; None for several values or "implementation dependent"."""
    from pipeline.spec.parse import cycle_counts, parse
    try:
        reqs = parse(Path(spec).read_text(encoding="utf-8")).requirements
    except OSError:
        return None
    vals = set()
    for r in reqs:
        if r.section != 6 or r.level != "required" or "implementation dependent" in r.text.lower() or not re.search(r"latency|delay|after|later", r.text, re.I):
            continue
        vals |= set(cycle_counts(r.text))
    vals.discard(0)
    return vals.pop() if len(vals) == 1 else None


def stage_budget_errors(top_ir: dict, work: Path, latency: int | None) -> list[str]:
    """If child modules are chained in series and the SPEC fixes the latency, the Architect writes the stage count per instance and their sum must equal the SPEC latency.
    Prevents register stages from moving or increasing at module boundaries and breaking cycle equivalence (when one pipeline operator is split in two)."""
    if not latency or not sibling_links(top_ir):
        return []
    p = Path(work) / CONTRACTS
    try:
        raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except json.JSONDecodeError:
        return []                                   # contract_errors reports it separately
    budget = raw.get("stage_budget") if isinstance(raw, dict) else None
    if not isinstance(budget, dict) or not budget:
        return [f"[stage budget] SPEC section 6 latency is {latency} cycles but {CONTRACTS} has no stage_budget (register stages per instance)"]
    insts = {i["name"] for i in top_ir.get("instances", [])}
    errs = [f"[stage budget] {k} in stage_budget is not an instance" for k in budget if k not in insts]
    if not all(isinstance(v, int) and v >= 0 for v in budget.values()):
        return errs + ["[stage budget] stage_budget values are integers of 0 or more"]
    if sum(budget.values()) != latency:
        errs.append(f"[stage budget] stage_budget sum {sum(budget.values())} ≠ SPEC section 6 latency of {latency} cycles: module boundaries must not change the stage count")
    return errs


def check(block_top_l1: dict, max_modules: int | None = None, latency: int | None = None,
          cells: list[Path] | None = None):
    top = block_top_l1["module"]

    def _check(work: Path) -> list[str]:
        try:
            top_ir, children, assumptions = read_tree(work, top)
        except (OSError, json.JSONDecodeError, KeyError) as e:
            return [f"cannot read the result: {e}"]
        errs = []
        if top_ir.get("role") != "block_top":
            errs.append(f"the role of {top} is not block_top")
        mine, frozen = frozen_l1(top_ir), frozen_l1(block_top_l1)
        errs += [f"[frozen] {top}.{k}: differs from the Block Top L1" for k in frozen if mine.get(k) != frozen.get(k)]
        lib = {n: Module(c) for n, c in children.items()}
        for n, c in children.items():
            if c.get("role") not in ("module", "external"):
                errs.append(f"{n}: the role of a submodule is module or external")
            errs += [f"{n}: {i}" for i in errors(validate(Module(c), lib, upto=3))]
        # a single module (no instance) is looked at only up to V3 like child L1, since the Author has not written behavior yet
        # with logic of its own, the Block Top's wiring is finished by the Author
        finished = top_ir.get("instances") and not top_ir.get("has_logic")
        errs += [f"{top}: {i}" for i in errors(validate(Module(top_ir), lib, upto=10 if finished else 3))]
        if top_ir.get("has_logic") and not top_ir.get("instances"):
            errs.append("has_logic is for a Block Top with instances: a single-module design is written by the Author without it")
        used = {i["module"] for i in top_ir.get("instances", [])}
        errs += [f"unused submodule: {n} (submodules are one level only, instantiated directly by the Block Top. A module that would sit inside another submodule is "
                 "not declared; write its behavior in the enclosing submodule)" for n in children if n not in used]
        errs += packed_ports(top_ir, children)
        errs += [] if top_ir.get("has_logic") else dangling_instances(top_ir, children)
        errs += stage_budget_errors(top_ir, work, latency)
        try:
            errs += contract_errors(top_ir, read_contracts(work))
        except json.JSONDecodeError as e:
            errs.append(f"cannot read {CONTRACTS}: {e}")
        n_mod = sum(1 for c in children.values() if c.get("role") == "module")
        if max_modules and n_mod > max_modules:
            errs.append(f"there are {n_mod} submodules (role module): keep at most {max_modules}")
        if not assumptions:
            errs.append("the assumption list is empty (write what was decided because the SPEC does not)")
        for a in assumptions:
            if not str(a.get("text", "")).strip():
                errs.append("an assumption has no text")
            if a.get("affects") is not None and (not isinstance(a["affects"], list) or set(a["affects"]) - AFFECTS):
                errs.append(f'affects of an assumption is a list chosen from {sorted(AFFECTS)}: {a.get("affects")!r}')

        # provided cell port consistency check
        errs += cell_port_errors(children, cells)
        return errs
    return _check
