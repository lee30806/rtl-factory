# LLM-based RTL generation pipeline design

Oct 6, 2026 · @Seungjoon Lee

Related documents: [ARCHITECTURE](../ARCHITECTURE.md) · [IMPLEMENTATION](../IMPLEMENTATION.md)

## Overview

This pipeline generates ordinary RTL (SystemVerilog) from a natural language SPEC. The surface the LLM edits is limited to a structured IR, and code emission is done deterministically by tools.

It is assumed that people read the generated RTL and put it into downstream flows such as synthesis, STA and ECO.

- **Structure is JSON, behavior is fragments.** Hierarchy, interfaces and state declarations are JSON, and behavior is fragments inside typed slots. The fragment language is SV or Python (cycle-level description) per module. A pure JSON IR would reinvent the SV AST for ordinary RTL, so it was not adopted. Python fragments are also limited to a small subset, and the translator and design model executor share the meaning of that subset.
- **IR is the only source.** There is no reverse parsing from RTL back to IR. RTL is always re-emitted from IR.
- **Scope of guarantees.** What tools guarantee is structure (ports, reset, drivers, domains). The logic inside fragments is the LLM's job, and in exchange errors are localized to one fragment.
- **LLM used only as coding agents.** All agents are coding agent sessions (Claude Code (default), Pi, Codex, Antigravity (agy) etc.). The scheduler starts them headless per task, and pipeline code does not call model APIs directly.
- **Isolation of generation and verification.** The agent writing RTL and the agent writing tests cannot see or edit each other's artifacts. Models of different families are recommended for the two. The same family is allowed, but the scheduler leaves a warning.
- **Convergence target.** The loop converges not to "satisfies the spec" but to "passes the tests". The gap is reduced by the human approval gates and the Block Top reference model.

## Settled decisions

The 26 items below were settled through discussion, and all later sections assume them.

| Item | Decision |
| --- | --- |
| Generation scope | all ordinary RTL |
| IR style | hierarchical. Structure is JSON, behavior is SV or Python fragments (module `lang`, added 2026-10-13) |
| Emission language | SystemVerilog. `interface` and `modport` are not emitted; flattened ports are used |
| lint and sim inside the loop | Verilator |
| Final lint | VC SpyGlass. Run both in the module loop and integration, using the in-house rule set and run template |
| Idiom nodes | thin. Only `fsm`, `cdc_sync`, `memory` |
| Hierarchy rule | default is a single module: Block Top holds the logic itself. Submodules are made only when the SPEC or original asks (or there are provided cells), and then Block Top has only instances, connections and synchronizer cells. Top always has only instances, connections and synchronizer cells |
| Human intervention | SPEC freeze before the run and final approval after. Gates during the run do not stop; they are recorded as review items |
| Functional oracle | reference model written by Verifier. Human review at final approval |
| Reference model levels | mixed. Required for Block Top; lightweight verification for submodules |
| Test edit authority | TB execution errors fixed automatically. Expected value changes need an Arbiter proposal and human approval |
| SPEC authority and input | authoritative sources are the in-house Word form and PDF documents. Only what is converted to Markdown, reviewed and frozen by a person is pipeline input |
| Block diagrams | define only the boundary and external interfaces of Block Top. Parse Visio or SVG source files |
| Timing diagrams | converted to WaveJSON with a normative or example tag and the author's explanation |
| Example scenarios | required. At least one normal operation and one corner case per Block Top |
| Register map | the Excel file is the reference. Tables inside documents are not used as input |
| LLM execution | coding agents run headless. Default runtime is Claude Code (`claude --bare -p`). Pipeline code does not call model APIs directly |
| Agent autonomy | tool using agents. They check themselves with pre-run tools before submitting |
| Orchestration | mixed. Outer control flow is a deterministic scheduler; inner loops are the coding agent runtime |
| Redundancy | 2 Authors and 2 Verifiers by default. Can be increased on user request |
| Model selection | set by the user. Verifier recommended to be of a different family from Author. Same family allowed with a warning |
| Operating environment | closed network, local models only, including vision models |
| External modules | hand written blocks and existing IP allowed as external modules with only L1 |
| Power domains | added to SPEC section 2 and L1. In v1 used only as input to UPF writing and DCLint |
| SDC skeleton | the Emitter emits clock definitions, asynchronous clock groups and CDC path constraints |
| Department layer link | three interfaces: run submission, state and result query, feedback. Check failure reports added to feedback |

## SPEC format and conversion

The authoritative SPEC sources are in-house Word documents, PDF documents and Excel register maps; the pipeline accepts only Markdown converted from them and reviewed and frozen by a person. The SPEC unit is one document per Block Top.

### Conversion targets and methods

| Source | Method | Result | Human review |
| --- | --- | --- | --- |
| Word body and tables | tool conversion (deterministic) | Markdown mapped to the 10-section template | check section mapping |
| PDF body and tables | tool extraction. Table and heading structure estimated from layout | Markdown mapped to the 10-section template | all. Check table rows and columns, heading hierarchy |
| Block diagrams | parse Visio or SVG sources. Vector figures inside PDF are extracted and handled like SVG | Block Top boundary and list of signals crossing it | only parse failures |
| Timing diagrams | converted to WaveJSON by a coding agent with a vision model | cycle-level text waveform | all. Re-render and compare with the original |
| Register map | direct Excel parsing | register and field tables | none |

- **Source priority.** If the same SPEC exists in both Word and PDF, Word is converted, because more structure information remains.
- **PDF limits.** PDF has no table or heading structure, so extraction relies on estimation and a person reviews the whole result. Scanned PDFs without a text layer go through OCR.
- **Reconversion.** Converted again whenever the source is revised. Diagram conversion results are stored keyed by source hash and re-converted and reviewed only if the figure changed.
- **Register map priority.** Tables in Word and PDF are copies missing some columns, so they are not used as input. If Excel and IP-XACT differ, follow Excel; warn if a document table differs from Excel.

### Template sections

| Section | Form | Consumer |
| --- | --- | --- |
| 1. Purpose and scope | one paragraph. State out-of-scope items | Architect |
| 2. Clock, reset, power | table (domain, frequency, reset port and polarity (including additional synchronous reset), synchronous or not (including in-block synchronization), relations between domains (asynchronous, division), power domain, isolation, retention) | L1 `domains` |
| 3. Interfaces | table (port or bundle, direction, type, protocol tag, domain) | L1 `ports` |
| 4. Parameters | table (name, type, default, allowed range) | L1 `params` |
| 5. Functional requirements | list of sentences with IDs | Architect, Author, Verifier |
| 6. Timing and performance | sentences with IDs (latency cycles, backpressure behavior) | Verifier property checkers |
| 7. Exceptions and corner cases | sentences with IDs. Behavior not determined is stated "undefined" | Verifier, Arbiter |
| 8. Example scenarios | tables of input transactions and expected outputs, example waveforms | Verifier directed tests |
| 9. Implementation constraints | required structure, prohibitions | Architect, Author |
| 10. Open questions | list | approval gate |

The correspondence between the actual table of contents of the Word form and these 10 sections is fixed after receiving the original form.

### Block diagrams

Block diagrams define only the boundary and external interfaces of Block Top; internal decomposition is done by Architect.

- **Block Top L1.** Made directly by a tool from the tables of sections 2, 3, 4. Types, protocols and domains are not in figures, so the tables are the source.
- **Role of figures.** Designate which block is Block Top and cross-check names and directions of boundary signals with the interface table. Mismatches are SPEC check errors.
- **Parsing.** For Visio, connections are read as is if connectors are attached to shapes. SVG has no connection information, so they are estimated from the coordinates of line ends and shape boundaries. Vector figures in PDF are extracted and handled like SVG; raster figures require the source file.
- **Parse failures.** Not replaced by vision extraction; returned to the author as a request to fix the figure.

There are three figure drawing rules, to be fixed after checking the original figures.

- Put a designated mark on the Block Top shape. Visio uses a shape data property; SVG uses an element id rule.
- Label every connector crossing the boundary with the signal or bundle name.
- Draw connectors attached to shapes and show direction with arrows.

### Timing diagrams

Timing diagrams are converted to WaveJSON, and the author attaches a tag and explanation to each figure. A figure shows the waveform of only one case, so only the author can decide how far it is a requirement.

| Item | Written by | Content |
| --- | --- | --- |
| WaveJSON | vision coding agent, checked by a person | cycle-level waveform. Re-rendered and compared side by side with the original |
| Tag | author | normative or example |
| Explanation | author | what the figure means. Which parts are requirements and which are just one example |
| Requirement link | author | for normative ones, requirement IDs of section 6 |

- **Normative.** Write the constraints the figure means as requirement sentences of section 6 and link them by ID.
- **Example.** Include as scenarios of section 8. They have cycle-level expected values, so use them as directed test vectors as is.
- **Where tags and explanations go.** Written in a fixed format below the figure in the Word document. The authority stays a single Word file and survives reconversion. PDF sources that cannot be edited use a per-figure annotation file.

### Requirement sentence rules

- One behavior per sentence, with an ID.
- Describe in externally observable signals and transactions. Internal implementation only in section 9.
- Write in the order condition, behavior, timing, with numbers stated.
- Use only glossary terms and distinguish obligation levels (required, recommended, allowed).

Example scenarios are required: at least one normal operation and one corner case per Block Top.

### SPEC check gate

The converted SPEC is version frozen and passed to Architect after the checks below.

- **Tool checks.** Whether required sections exist, tables parse, every output port has a requirement defining its behavior, every port is referenced at least once by a requirement, and boundary signals of figures match the interface table.
- **LLM checks.** Find ambiguous sentences, contradicting requirements and missing corner cases and return them to the author as a question list.
- **Unresolved questions.** Questions passed without answers are recorded as "points where interpretation diverged" and raise the interface to a review item of final approval.
- **Tracing.** Verifier maps at least one check to every requirement ID, and mismatch reports and Arbiter verdicts cite the ID.

## Overall pipeline

The pipeline takes a frozen SPEC, Architect freezes the interfaces, the module loop runs, and when all modules PASS, integration verification runs on Block Top and Top.

```mermaid
flowchart LR
  SPEC[frozen SPEC] --> CHK[SPEC check]
  CHK --> ARCH[Architect]
  ARCH -- frozen L1 --> AUTH[Author]
  ARCH -- frozen L1 --> VER[Verifier]
  AUTH --> VAL[Validator]
  VAL --> EMIT[Emitter]
  EMIT --> VFY[Verify E1~E3]
  VER -- reference model · tests --> VFY
  VFY -- fail --> CLS[Classifier]
  CLS --> REP[Repair]
  REP -- patch --> VAL
  VFY -- all modules PASS --> INT[integration]
  classDef agent fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  class ARCH,AUTH,VER,REP agent
```

The four colored boxes are LLM agents (coding agent sessions) and the rest are deterministic tools. When Verify fails, the Classifier types the failure and sends it to Repair, and after a patch it runs again from the Validator.

### Components

| Component | Kind | Input | Output |
| --- | --- | --- | --- |
| SPEC conversion | tool, vision coding agent | Word or PDF documents, diagram sources, Excel register map | Markdown SPEC draft, WaveJSON, boundary signal list |
| SPEC check | tool, LLM | Markdown SPEC draft | frozen SPEC, or question list back to the author |
| Architect | LLM | frozen SPEC, Block Top L1 made from SPEC tables | module tree, L1 of submodules, `top`/`block_top` connections, assumption list, connection contracts between submodules |
| Author | LLM | relevant SPEC part, frozen L1, contracts of connections ending at its module | L2, L3, internal connections of its module |
| Validator | tool | IR | pass, or errors with the node designated |
| Emitter | tool | validated IR | SV files, source map, SDC skeleton |
| Verifier | LLM | frozen SPEC, frozen L1 | reference model, scenarios, property checkers |
| Verify | tool | SV, tests | E1\~E3 results |
| Classifier | tool | failure results, source map | failure type, target node or trace |
| Repair | LLM | SPEC, IR, failure report, patch history | patch list |
| Arbiter | LLM | SPEC, mismatch trace, expected values of both sides | test fix proposal. Needs human approval |
| Integration | tool | all SV, L0 | E1\~E3 results of Block Top and Top |

Arbiter belongs to the escalation path of the figure and judges which of RTL and reference model is wrong.

### Execution order

- **Module loop.** Proceeds bottom-up in the tree, running the same level in parallel. A parent is verified including the real children that PASSed, and parent Repair fixes only the parent.
- **File unit.** One file per module, so loops and diffs are separated per module.
- **Unfreeze.** If the module loop finds an error in the interface itself, raise it to Architect and rerun only affected modules.

## Multi-agent configuration

The pipeline runs with a deterministic scheduler in charge of control flow and five kinds of LLM agents working with tools in isolated work directories. All agents are coding agent sessions the scheduler starts headless, not OpenRig Seats. 2 Authors and 2 Verifiers by default, with models of different families recommended.

### Principles

- **Control flow is deterministic.** Order, branching, repetition limits and gates are decided by the scheduler. No LLM picks the next step.
- **Communication only through artifacts.** Agents exchange no direct messages. Only IR files, failure reports and the SPEC with IDs move.
- **Write scope enforced by tools.** A patch out of scope is rejected not by prompts but by the patch apply tool.
- **Tools are not made into agents.** Validator, Emitter, Classifier, Verify remain deterministic tools.

### Boundaries per agent

| Agent | Instances | Can see | Can write | Tools |
| --- | --- | --- | --- | --- |
| Architect | 1 per design | frozen SPEC, Block Top L1 | module tree, lower L1, assumption list, connection contracts | structural Validator pre-run |
| Author | 2 per module (default) | relevant SPEC part, frozen L1, connection contracts | L2, L3 of its candidate | Validator pre-run |
| Verifier | 2 per Block Top (default), 1 per submodule | frozen SPEC, frozen L1 | reference model, tests | harness generation, standalone model run |
| Repair | 1 per candidate | SPEC, its candidate IR, failure report, patch history | patch | patch pre-run, fanin query, trace query |
| Arbiter | 1 per mismatch | SPEC, mismatch trace, expected values of both sides | fix proposal | SPEC passage lookup |

Authors cannot see each other's artifacts, nor can Verifiers.

### Orchestration

- **Outer control flow.** A workflow engine or own scheduler, holding the module dependency graph, gates, resource queue and state storage.
- **Agent execution.** The scheduler starts a coding agent process headless per task. Before running, it makes an isolated work directory with the task file (`TASK.md`), input artifacts and tools. After exit, it collects output artifacts at fixed paths and discards the session.
- **Inner agent loop.** Repetition within a task such as reading and writing files, running tools and retrying is the coding agent runtime's job. Runtimes confirmed compatible with local models of the closed network are used and may differ per model family. Pipeline code does not call model APIs directly.
- **Runtime adapters.** What differs per runtime is only the headless launch command, and adapters absorb it. The scheduler handles all agents through the same task interface: give input artifacts, tool set and write scope and receive output artifacts.
- **Common tools.** Tools are CLIs run in the work directory, also exposed as MCP servers if needed. The same tools are used regardless of runtime.
- **Exit gate.** The scheduler accepts only artifacts that passed the Validator. It compares the work directory before and after and rejects artifacts if there are changes outside the write scope. No dependence on runtime hooks.
- **Why OpenRig is not used.** Pipeline agents are not started as OpenRig Seats, for three reasons.
  - OpenRig's `rig send` can put a message into any session regardless of edges, so message isolation cannot be kept.
  - Interactive sessions do not exit by themselves, so a completion signal would have to be built.
  - Dozens of short sessions starting with fresh context per task do not fit a daemon for long Seats.
- **Observation.** Instead of real time viewing, the scheduler keeps agent output, transcript and work directory per run ID. These are viewed on the run detail screen and can be reproduced with the same work directory.

### Redundancy

| Role | Default count | Scope | Model |
| --- | --- | --- | --- |
| Author | 2 | all logic modules | set by user |
| Verifier | 2 | Block Top. 1 for submodules | set by user. Different family from Author recommended |

- **Count.** Can be increased on user request.
- **Model selection.** The user sets models per role. If Verifier and Author families overlap, the run is not blocked; the scheduler warns before the run and leaves it in the run record and review items of final approval. The same family is weak at reducing common misreading, so a person looks at this warning when reviewing the reference model (decision of 2026-10-11).

### Differential checks

| Check | When | Method | Meaning of mismatch | Handling |
| --- | --- | --- | --- | --- |
| Between Verifiers | before RTL generation | feed the same random inputs to the reference models and compare | ambiguity of SPEC, or error of one model | Arbiter judgment |
| Between Author candidates | after candidates pass tests | feed the same random inputs to passing candidates and compare | hole in the tests | give to Verifier to strengthen tests |

### Candidate selection

- **Pass criterion.** A candidate must pass the tests of every Verifier. If it fails only one Verifier's test, that Verifier may be wrong, so Arbiter judges.
- **Selection.** Among passing candidates choose the one with fewer Repairs and lint warnings.
- **Elimination.** A candidate hitting the repetition limit is discarded. If all are eliminated, the module is stopped and recorded as a review item.
- **Repair.** A separate Repair loop per candidate.
- **VC SpyGlass.** E1 and E2 run on all candidates, E3 only on the chosen one.

### Operation during a run

- **Propagation of unfreeze.** If an interface changes, cancel in-progress loops of affected modules and restart.
- **Resource queue.** VC SpyGlass runs go through a queue sized to license count.
- **Cost limits.** Per candidate repetition limit and a budget limit for the whole design.
- **State storage.** Store per module state and resume, for approval waits and failures.

## Link with the department layer

The pipeline works as the execution layer of the Chip Design Department and meets the department layer through only three interfaces. Seat composition and order of progress are in the [Chip Design Department design](https://github.com/lee30806/chip-design-department/blob/main/docs/Chip%20Design%20Department%20%EC%84%A4%EA%B3%84.md).

| Interface | Content |
| --- | --- |
| Run submission | receives a frozen SPEC version and settings (model, candidate count, budget) and returns a run ID |
| State and result query | provides per module state, review items, final report, approved RTL |
| Feedback | receives check failure reports, SPEC change requests, generator bug reports, settings changes |

### Check failure reports

The Classifier takes violations from tools outside the pipeline and handles them along the same path as internal lint failures: reports of Superlint, Xprop, DFT, DCLint, synthesis, LEC.

- **Input.** Tool name, rule, file, line number, message.
- **Classification.** Map to nodes with the source map. Inside a fragment → Repair; skeleton code → generator bug.
- **Reverification.** After a patch pass Validator through E3 again and ask the department layer to rerun the external check.

### External modules

Hand written blocks and existing IP are registered as modules of role `external`, with only L1 in IR.

- **Emission.** The Emitter does not emit external modules; it refers to the registered RTL file as is.
- **Verification.** The pipeline does not verify external modules themselves. When verifying a parent, simulation includes the real RTL.
- **Combinational paths.** Declare input to output combinational paths in L1. Without a declaration, assume paths from all inputs to all outputs and apply V6.
- **Domains.** V8 and V10 apply to port clock domain declarations as usual.

### SDC skeleton

The Emitter emits per Block Top only constraints derivable from L1 as SDC; a person writes the rest.

| Emitted item | Source |
| --- | --- |
| Clock definitions | clocks and frequencies of L1 `domains`. Divided domains (`sync_to`) are base period × division ratio |
| Asynchronous clock groups | relations between domains of SPEC section 2. Grouped per clock group (base domain and its divided domains) |
| CDC path constraints | `cdc_sync`, `cdc_fifo` nodes |
| Reset synchronization | `rst_sync` cells of `reset.synchronize` domains |

I/O delays and exception paths are not emitted. The emitted skeleton becomes input of DCLint and is compared with human written constraints in SDC Lint.

### Power domains

Power domain, isolation and retention information of SPEC section 2 is recorded as is in L1. In v1 it is used only as input to UPF writing and DCLint, with no Validator rules on signals between power domains.

## IR schema

IR consists of one JSON file per module, each file holding hierarchy connection (L0), interface (L1), state declaration (L2) and behavior (L3).

### Common principles

- Named things (parameters, ports, signals, types, instances) are keyed by name. A separate `id` is used only for blocks, transitions and connections without names.
- Types, reset values and parameter values are SV strings. Conditions and bodies follow the module's fragment language (`lang`). pyslang parses and validates them in module context (Python fragments after lowering to SV).
- Clock and reset ports are derived from `domains`. The LLM writes no sensitivity list or reset branch.
- patches, source maps and error reports point to nodes by name and `id`, not array index.

### Module roles

| role | May have | Forbidden |
| --- | --- | --- |
| `top` | ports (including inout), instances, connections, synchronizer cells (cdc\_sync, cdc\_fifo), tristate drive (tristate) | blocks other than synchronizer cells and tristate, internal signals not used by those cells |
| `block_top` | ports (including inout), instances, connections, synchronizer cells (cdc\_sync, cdc\_fifo), tristate drive (tristate) | blocks other than synchronizer cells and tristate, internal signals not used by those cells |
| `module` | ports, signals, blocks, instances, connections | none |
| `external` | ports. L1 only | signals, blocks, instances, connections |

Connections of a `module` may use internal signals as endpoints. Instance outputs count as writers of those signals.

### Content per layer

| Layer | Fields | Content |
| --- | --- | --- |
| L0 | `instances`, `connections` | instances (parameter bindings, `domain_map`) and connections. Bundles with the same protocol and opposite roles connect with one line |
| L1 | `params`, `domains`, `ports` | parameters (values computed from other parameters are `local`), clock domains (clock, frequency, edge, division relation `sync_to`, reset polarity and synchronous or not, additional synchronous reset `reset.extra`, in-block synchronization `reset.synchronize`), power domains, ports. A port is standalone or a bundle with a protocol tag |
| L2 | `types`, `signals` | enum and struct types, internal signals. A signal is `reg` (domain, reset value) or `wire` |
| L3 | `blocks` | seven kinds of behavior blocks |

A port with `domain` `null` is an asynchronous input, readable only as `src` of `cdc_sync`. Top and Block Top may also have `cdc_sync` and `cdc_fifo`. Connections between blocks of different clock groups pass through a synchronizer cell of that level or are received by an asynchronous port of the receiving module. A clock group is a base domain and its divided domains (`sync_to`, integer division of the same source, rising edge aligned); within a group, read and connect without synchronizer cells.

A domain without `reset` is a domain without reset (registers have no reset value and no `fsm`). A module with empty `domains` is a combinational module without clock; its port domains are `null` and follow the domain of the input nets connected from the parent (P11).

Reset ports are readable only by `comb` blocks (to set outputs while reset is applied). The reset branch of `seq` and `fsm` is added by the Emitter as `if (main reset) ... else if (additional synchronous reset) ... else body`. For `reset.synchronize` domains the Emitter inserts the standard cell `rst_sync` and connects the synchronized reset to cells and instances of that domain.

### Block kinds

| kind | Written content | Emission |
| --- | --- | --- |
| `comb` | `reads`, `writes`, `body` | `always_comb` |
| `seq` | `domain`, `reads`, `writes`, `body` | Emitter adds `always_ff` and the reset branch. Reset values come from signal declarations |
| `fsm` | state type, reset state, transition list | state register and next-state logic. Exposes `state_q` |
| `cdc_sync` | `src`, `src_domain`, `dst`, `dst_domain`, `style` | instance of the project standard synchronizer cell. `style` is single bit `2ff`, `gray` for multi-bit values made gray code (FIFO pointers etc.), `pulse` (toggle) for moving 1-cycle pulses |
| `cdc_fifo` | `src_domain`, `dst_domain`, `depth`, `valid`, `ready`, `data` of `src` and `dst` | instance of the project standard asynchronous FIFO cell (gray pointers). Passes multi-bit values by valid/ready; depth 2 is used as handshake synchronization |
| `memory` | `name`, `word_type`, `depth`, `impl`, `ports` | inferred array (`inferred`) or per-process macro wrapper instance (`macro`). Written only by `seq` of the write port domain and read only by `seq` of the read port domain |
| `tristate` | `pad`, `o`, `oe`, `i`, `domain`, `style` | drives inout ports of `top`/`block_top` (P11). `push_pull` is `assign pad = oe ? o : 'z`, `open_drain` is `oe ? '0 : 'z`. `i` is the wire receiving the pad value. Submodules use `_o`, `_oe`, `_i` ports instead of inout |

In `fsm`, if conditions of the same state overlap, array order is the priority, and if no transition matches, the current state is kept. FSM outputs are made by ordinary `comb` and `seq` blocks reading `state_q`.

### Fragment language

The top-level `lang` of a module determines the language of fragments (`body` of `comb`/`seq`, `cond` of `fsm` transitions).

| `lang` | Fragment | `reads`/`writes` | Emission |
| --- | --- | --- | --- |
| `sv` (default) | SystemVerilog statements and expressions | written by Author | fragment inserted as is |
| `py` | cycle-level description in Python syntax | computed by tool from AST | fragment translator moves it to SV and inserts it |

Rules for Python fragments are in `pipeline/ir/pyfrag.py`.

- **Location.** Python fragments are also kept in IR slots. IR is not extracted from a single Python file. So the source map is a single step SV line → (IR node, Python line within fragment), and errors are localized to one fragment.
- **Subset.** Only assignment (including bit and range select), `x op= e`, `if/elif/else`, `for i in range(N)`, arithmetic and bit operations, a single comparison, logic operations, conditional expression, helper functions (`cat`, `rep`, `u`, `any_bits`, `all_bits`, `parity`). No function definitions, division, chained comparison, signed values or struct.
- **Meaning.** Assignments of `comb` are blocking, of `seq` non-blocking. Widths follow IEEE 1800 rules (context and self-determined width), but integer literals follow the context width.
- **Explicit widths.** The translator writes all extensions and truncations as casts. If widths depend on parameters, casts are also parameter expressions (`(S_KEEP_WIDTH)'(0)`), so instantiation with any parameter value is right. Emitted SV has no implicit width conversion.
- **Translation unit.** One Python statement moves to exactly one SV statement (blocks include begin/end). No optimization or reordering between statements.
- **Design model.** `lang: py` modules can be executed cycle by cycle with the same meaning by a tool (`pipeline/ir/pysim.py`), even with submodules (instances). Author and Repair can run it without RTL with `pl.py pysim`. Verdicts are always by RTL simulation.
- **Separation of the two models.** The design model (Author's `py` fragments) and the reference model (Verifier's transaction-level Python) are written separately by different agents. If the same model were used as both RTL source and expected value, SPEC misreading would enter both sides alike and verification would be circular.
- **Language per candidate.** The fragment language of Author candidate c is `roles.author.langs[c % length]` of `config/roles.json` (default `["sv"]`). Can also be changed by settings change feedback (`author_langs`).

### Example: logic module

```json
{
  "module": "pkt_parser",
  "role": "module",

  "params":  [{ "name": "SYNC_BYTE", "type": "logic [7:0]", "default": "8'hA5" }],
  "domains": [{ "name": "sys", "clock": "clk", "edge": "pos",
                "reset": { "port": "rst_n", "active": "low", "async": true } }],
  "ports": [
    { "bundle": "s", "protocol": "valid_ready", "role": "sink", "domain": "sys",
      "signals": [
        { "name": "s_valid", "dir": "input",  "type": "logic" },
        { "name": "s_ready", "dir": "output", "type": "logic", "kind": "wire" },
        { "name": "s_data",  "dir": "input",  "type": "logic [7:0]" }
      ] },
    { "name": "pkt_valid", "dir": "output", "type": "logic",
      "domain": "sys", "kind": "reg", "reset": "1'b0" }
  ],

  "types":   [{ "name": "state_e", "kind": "enum",
                "members": ["IDLE", "HEADER", "PAYLOAD"] }],
  "signals": [
    { "name": "byte_cnt", "kind": "reg",  "type": "logic [7:0]", "domain": "sys", "reset": "'0" },
    { "name": "sync_hit", "kind": "wire", "type": "logic" }
  ],

  "blocks": [
    { "id": "k_hit", "kind": "comb",
      "reads": ["s_valid", "s_data"], "writes": ["sync_hit", "s_ready"],
      "body": "s_ready = 1'b1; sync_hit = s_valid && (s_data == SYNC_BYTE);" },

    { "id": "k_fsm", "kind": "fsm", "domain": "sys",
      "state_type": "state_e", "state_name": "state", "reset_state": "IDLE",
      "reads": ["sync_hit", "s_valid", "byte_cnt"],
      "transitions": [
        { "id": "tr1", "from": "IDLE",    "to": "HEADER",  "cond": "sync_hit" },
        { "id": "tr2", "from": "HEADER",  "to": "PAYLOAD", "cond": "s_valid" },
        { "id": "tr3", "from": "PAYLOAD", "to": "IDLE",    "cond": "s_valid && byte_cnt == 8'd1" }
      ] },

    { "id": "k_cnt", "kind": "seq", "domain": "sys",
      "reads": ["state_q", "s_valid", "s_data", "byte_cnt"],
      "writes": ["byte_cnt", "pkt_valid"],
      "body": "pkt_valid <= 1'b0; if (state_q == HEADER && s_valid) byte_cnt <= s_data; else if (state_q == PAYLOAD && s_valid) begin byte_cnt <= byte_cnt - 8'd1; pkt_valid <= (byte_cnt == 8'd1); end" }
  ]
}
```

Block `k_cnt` is emitted as below. The `always_ff` declaration and reset branch are made by the Emitter; only the inside of `else` is the fragment the LLM wrote.

```systemverilog
// @ir k_cnt
always_ff @(posedge clk or negedge rst_n) begin
  if (!rst_n) begin
    byte_cnt  <= '0;
    pkt_valid <= 1'b0;
  end else begin
    pkt_valid <= 1'b0;
    if (state_q == HEADER && s_valid) byte_cnt <= s_data;
    else if (state_q == PAYLOAD && s_valid) begin
      byte_cnt  <= byte_cnt - 8'd1;
      pkt_valid <= (byte_cnt == 8'd1);
    end
  end
end
```

### Example: Block Top

```json
{
  "module": "pkt_rx_top",
  "role": "block_top",
  "params": [], "domains": [ ... ], "ports": [ ... ],
  "instances": [
    { "name": "u_parser", "module": "pkt_parser",
      "params": { "SYNC_BYTE": "8'hA5" },
      "domain_map": { "sys": "sys" } }
  ],
  "connections": [
    { "id": "c1", "from": "self.s",             "to": "u_parser.s" },
    { "id": "c2", "from": "u_parser.pkt_valid", "to": "u_fifo.wr_en" }
  ]
}
```

Clocks and resets are connected only by `domain_map`; there is no manual wiring.

## Validator rules

The Validator checks IR in 11 stages before emission and returns all errors with the node name or `id`.

| Stage | Check | Means |
| --- | --- | --- |
| V1 schema | format, duplicate names, SV identifier validity, reserved words | JSON Schema, tables |
| V2 references | all domain, type, signal, module, parameter references exist | symbol table |
| V3 expressions | types, reset values, conditions, parameter values parse and widths match | pyslang |
| V4 fragments | `body` parses. Actual reads ⊆ `reads`, actual writes = `writes`. Only non-blocking in `seq`, only blocking in `comb`. No delay, `initial`, `force`. `py` fragments are moved to SV first, and if not possible (outside the subset, constant not fitting the width), a V4 error with the fragment line number | pyslang AST, Python AST |
| V5 drivers | exactly one writer (block or instance output) for wires and outputs. reg by only one `seq` block of the same domain. No writes to inputs | reads/writes graph |
| V6 latches and loops | each `writes` signal of a `comb` block has an unconditional assignment first at the top level of the body. No cycle in the combinational dependency graph. Paths through instances are computed with a summary of the child's input→output combinational paths | AST, graph |
| V7 reset | all `writes` of one `seq` block have the same reset presence | declaration comparison |
| V8 domains | `seq` blocks read only signals of the same clock group or synchronizer cell outputs. Wire domains derived from fanin; error if two domains of different clock groups mix. Asynchronous ports used only as `src` of `cdc_sync`. Reset ports read only by `comb`. Reset domain crossing warning if an asynchronous reset in the same clock group is read by a register of another domain | graph propagation |
| V9 FSM | states are enum members. All states reachable from the reset state. States without outgoing transitions warned | graph |
| V10 hierarchy | no blocks other than synchronizer cells in `top` and `block_top`. Instance inputs connected exactly once. Bundle protocols and roles compatible. Types match after parameter assignment. If clocks differ on the two ends, pass a synchronizer cell or the receiver is an asynchronous port | hierarchy resolution |
| V11 freeze | Author and Repair patches after freeze do not change the frozen scope | hash comparison |

The frozen scope is the L1 of all modules, instance lists of all modules, and connections, synchronizer cells, signals and types of `top` and `block_top`. Signals of `top` and `block_top` are used only for connections and synchronizer cells, so changing a signal's type or domain is the same as changing a frozen connection.

Rules repeatedly caught by VC SpyGlass are moved into Validator rules to catch them early in the loop.

## Failure classification and Repair

The Classifier splits failures into 11 types and sends only what the LLM can fix to Repair.

| Failure type | How determined | Handling |
| --- | --- | --- |
| schema violation | JSON Schema | retry the same agent |
| IR semantic error | Validator | Repair. Target node determined |
| lint error inside fragment | source map points to a fragment node (down to the line within a Python fragment) | Repair. Only that `body` |
| lint error in skeleton | source map points outside fragments. Translator check mismatch of `py` modules is also seen as the same generator bug | generator bug, to a person |
| sim mismatch | scoreboard, property, protocol checker | Repair with trace (assert failures without harness results give only test name and message). If the same test fails after 2 Repairs, to Arbiter |
| TB execution error | Python exception, harness error | Verifier fixes automatically |
| expected value suspected wrong | Arbiter judgment | Arbiter proposes a fix with SPEC basis; a person approves |
| child module suspected cause | parent loop fails N times and cause narrows to child port behavior | to a person. It means child tests are insufficient |
| sibling Repair conflict | Repairs of sibling modules pass the cause to each other on the same failure | Design-lead decides: assign the module to fix (only that module's Repair, naming siblings forbidden) or ask Architect to fix the root cause (redefine module tree, restart from Author). If failed tests increase after the assigned module's Repair, undo that Repair and ask for a decision again |
| interface change needed | Repair asks to modify L1 | first Arbiter judges per failed Verifier. If the test is stricter than the SPEC, fix expected value (human approval); if ambiguous, review item. If the SPEC requires it, raise to Architect, unfreeze and rerun affected modules (for now left as review item and the candidate stopped) |
| mismatch between Verifiers | differential check of reference models | Arbiter judgment. If SPEC ambiguity, recorded as review item |
| mismatch between candidates | differential check of Author candidates that passed tests | give to Verifier to strengthen tests |

### Repair rules

- **Input.** Relevant SPEC part, current IR, failure report, previous patch history.
- **Output.** A patch list of the form `{op, target, field, value}`, applied by a tool; the whole IR is not rewritten.
- **Scope.** Only L2, L3 and connections of its module. Frozen scope and tests cannot be changed.
- **waiver.** No lint waivers may be added. Fix or hand to a person.
- **Cause module.** With several submodules, start from the Repair of the module driving the mismatched output. If Repair names a sibling module as cause, pass to that module's Repair.
- **Conflict.** If an already visited module is named again (passing to each other), stop that candidate bundle and wait for Design-lead's decision. The decision item holds the failed requirement, first mismatch and why each Repair named the other.
  - **Assign module to fix.** Only that module's Repair runs and it cannot name siblings. The lead's note is passed to Repair.
  - **Architect restructure.** It means the decisions needed for one requirement are split across a module boundary. Architect receives the current tree and conflict history and redefines module boundaries or submodule interfaces. Block Top L1 is unchanged so Verifier tests are used as is, and all candidates rerun from Author with the new tree (previous candidates kept).

### Loop control

- **Repetition limit.** Limit on Repair count per module. The value is fixed after the porting test.
- **Oscillation detection.** Keep IR hash history; if the same hash appears again, hand to a person.
- **Reentry point.** After a patch always run again from the Validator.

## Verification stages

Verification runs per module in the order E1 Verilator lint, E2 Verilator sim, E3 VC SpyGlass lint, and E3 runs only after E1 and E2 pass.

`lang: py` modules get a translator check after E1. The same random stimulus (sometimes including reset) is fed to the design model and emitted RTL and outputs compared cycle by cycle (`pipeline/verify/pyequiv.py`). This check only sees whether translation has the same meaning, not SPEC interpretation. A mismatch is a generator bug, so it is not sent to Repair; the candidate is stopped and left as review item (`PY_EQUIV`).

### Execution units

- **Module loop.** Verify each `module` bottom-up. The same level in parallel; parents include real PASSed children.
- **Integration.** Run E1\~E3 again on `block_top` and `top`.
- **VC SpyGlass.** Use the in-house rule set and run template as is, called through a wrapper taking a file list and top name.
- **Template pre-verification.** Passing representative Emitter outputs through VC SpyGlass is a regression test of the Emitter, because the LLM cannot fix skeleton violations.

### Testbench composition

The testbench is divided by the same principle as RTL. The tool makes the structure from L1 and the LLM writes behavior in slots.

| Part | Made by | Content |
| --- | --- | --- |
| Harness | tool (derived from L1) | cocotb clock and reset drive, drivers and monitors per bundle protocol, scoreboard skeleton |
| Protocol checker | human verified library | attached automatically by protocol tag |
| Reference model, scenarios, properties | Verifier (LLM) | Python transaction-level model from the SPEC, directed sequences, property checkers. SPEC example scenarios and waveforms used directly as directed tests |

Verifier sees only the SPEC and frozen L1, not L2, L3 or RTL. Without this isolation the loop can converge in the direction of weakening tests.

### Check items

| Item | Content | Nature |
| --- | --- | --- |
| T1 initialization | run several initial value randomization seeds to see whether results differ. Verilator is 2-state, so this is used instead of X detection | consistency |
| T2 protocol | tag based checkers. E.g. in valid\_ready keep valid and data until ready | consistency |
| T3 function | compare output bundle transactions with the reference model in order | consistency |
| T4 property | individual property checks from the SPEC | consistency |
| T5 coverage | requirement IDs, FSM transitions of IR, Verilator line and toggle coverage. Shortfalls go to Verifier to strengthen stimulus | test sufficiency |

### Oracle per level

| Level | Verdict basis | Verification level |
| --- | --- | --- |
| Block Top | original SPEC | reference model required (T1\~T5) |
| Submodules | derived spec decomposed by Architect | protocol checkers, properties, directed tests (T1, T2, T4, T5) |

Only Block Top and above can be judged directly against the original SPEC. Submodule verification serves to narrow error location.

### Mismatch report

A simulation mismatch is passed to Repair as these four together.

- first mismatched transaction
- FSM state trace around that time
- values of signals in the fanin of the mismatched output, selected by reads/writes graph
- the relevant SPEC passage

### Test edit authority

| Target | Who edits | Approval |
| --- | --- | --- |
| TB execution errors (Python exception, harness problem) | Verifier | automatic |
| edits changing expected values | Arbiter proposes with SPEC basis | human |
| tests and models as a whole | Repair cannot edit | not applicable |

### Known limits

- **Common misreading.** The reference model is also made by an LLM reading the same SPEC. Differences in expression and context only reduce it, not remove it. Python models are easier to review than RTL, so this is where human review is most efficient.
- **Timing.** Transaction-level models know no timing. Standalone outputs that are not bundles need latency stated in the SPEC or property checkers. SPEC example waveforms give cycle-level expected values and complement this.

## Human approval gates

People intervene only before and after a run. Gates during the run do not stop; they are recorded as review items and reviewed at once in final approval.

| When | Gate | Under review | Behavior |
| --- | --- | --- | --- |
| before run | SPEC freeze | section mapping of converted Markdown, table and heading structure extracted from PDF, WaveJSON vs original waveforms, answers to check questions | always human review. The run starts only after passing |
| during run | interface freeze | module tree, port and protocol tables, assumption list | does not stop. Recorded as review item if the conditions below are violated |
| during run | reference model | Block Top reference model, differential results between Verifiers | does not stop. Recorded as review item if the conditions below are violated |
| during run | unfreeze | changed L1 and affected modules | the first is recorded and proceeds. If a second is needed for the same design, stop the run |
| during run | expected value change | Arbiter's proposal and SPEC basis | only that module waits for approval. Others continue |
| after run | final approval | verification results, all review items, chosen candidate, differential results | always human approval |

### Conditions recorded as review items

If any of the five conditions below is violated, record interfaces and reference models as review items.

- the list of unresolved SPEC check questions and "points where spec interpretation diverged" reported by Architect are all empty
- 3 or fewer logic modules
- 1 clock domain
- no `macro` implementation of `memory`
- all bundles have standard protocol tags

Architect must output an assumption list along with L0 and L1. With two or more submodules it also outputs a contract (meaning of carried values, register stage count and ready relation) for every connection between submodules, because Authors writing sibling modules separately from the SPEC alone each interpret the boundary and meaning or timing go wrong (confirmed in P11 real runs).

### When a run stops

- **Expected value change.** Applying without approval could end verification with weakened tests, so only this case is an exception that stops.
- **Failures passed to a person.** Generator bug, suspected child module cause, oscillation, elimination of all candidates stop that module and are recorded as review items. Other modules continue.

### Rejection at final approval

If a person rejects an interface, the work of modules below it is run again. That is the cost paid for not stopping during the run.

## v1 exclusions and inputs needed for implementation

The v1 schema could not express the six below; they were added as needed forms were confirmed.

- generate (instance repetition, conditional generation). P11 original porting expands with fixed parameters
- function. Added in P12 as `functions` of a module (automatic, body reads and writes only arguments and local variables). task is not used in synthesis RTL by the in-house rule of 2026-10-22 (V4 error). PLI and system functions other than constant functions are also V4 errors
- inout and tristate. Added in P11 as `tristate` blocks at the Block Top boundary (tristate buses between submodules still excluded). P12 added the simultaneous drive conflict check of the harness and `tristate` execution of the design model executor
- intentional latches
- multi-bit CDC (async FIFO, handshake). Added in P10 as `cdc_fifo`
- SVA. Added in P12 as `assertions` (assert, assume, cover) of a module

Falling edge clocks were also made usable end to end in P12 with domain `edge: neg` (one clock group with the rising edge domain of the same clock; no division or synchronizer cells).

To start implementation the inputs below are needed.

| Input | Used for |
| --- | --- |
| call method and report format of the VC SpyGlass in-house template | E3 wrapper and report parser |
| names and ports of project standard synchronizer cells | `cdc_sync` emission |
| memory macro wrapper convention | `macro` emission of `memory` |
| list of standard protocol tags | bundle driver, monitor, checker library |
| in-house coding guide (naming rules, forbidden constructs) | Emitter templates and V4 forbidden list |
| original Word SPEC form and example PDF SPEC | fix template section mapping, converter |
| original Excel register map | column definitions of the register map parser |
| example block diagram sources (Visio or SVG) | diagram parser, fix Block Top marking rule |
| per role coding agent runtime and model settings (with family) | runtime adapters, family overlap check |
| list of local models (language, vision) and families | model assignment per role, family overlap check |
| RTL file locations and interface information of external modules | writing L1 of `external` modules, parent module verification |

## Block porting test plan

Before attaching the LLM, 3 already verified existing blocks are moved to IR by hand to confirm the expressive power of the schema and the accuracy of the Emitter.

Existing blocks already have trustworthy testbenches, so whether the emitted RTL passes them is the most independent verdict obtainable without an LLM.

### Target blocks

| Type | What to confirm |
| --- | --- |
| control centric (FSM) | whether `fsm` nodes and the transition priority rule hold real FSMs |
| datapath centric (arithmetic, pipeline) | share of raw `comb` and `seq` blocks, handling of parameterized widths |
| multi-clock (with CDC) | whether domain rule V8, `cdc_sync` and the asynchronous port model suffice |

One of the three must be a hierarchical module with sub-instances so that L0 and V10 are checked too.

### Procedure

1. Convert the existing Word or PDF SPECs and Excel register maps of the 3 target blocks and pass the SPEC check gate.
2. Write the format definition of L0\~L3 in JSON Schema.
3. Implement a minimal Emitter and Validator V1\~V5.
4. Move the 3 blocks to IR by hand and record where it got stuck.
5. Verify the emitted RTL with the existing testbenches of the original blocks.
6. Check the emitted RTL with the VC SpyGlass in-house template.
7. Based on the records, revise the SPEC format, schema and Validator rules.

The 3 SPECs frozen in step 1 become the first inputs with answers when the LLM is attached later.

### Records

| Item | Meaning |
| --- | --- |
| inexpressible constructs | what must be added to the schema. Which v1 exclusions are actually needed shows up |
| workarounds | parts that could be moved only by changing to a structure different from the original |
| raw block share | `body` lines of `comb` and `seq` over total RTL lines |
| Validator false positives | normal code caught by a rule. A sign the rule is too strict |
| SpyGlass violations in skeleton code | to fix in Emitter templates |
| SPEC conversion failures and check questions | to fix in the form, figure drawing rules, requirement sentence rules |

### Judgment

- **If the raw block share is the majority.** Make the JSON layer thinner and adjust closer to keeping SV as the only source.
- **If there are many workarounds.** Generated RTL differs from in-house practice, so extend block kinds or the schema.
- **If there are many Validator false positives.** Lower the rule from error to warning or narrow the condition.

### Open questions

- [x] Which 3 target blocks. Until in-house blocks arrive, replaced by 4 public blocks ([tests/golden/](../tests/golden/README.md))
- [x] What percentage to set for the raw block share baseline. 0.46 (warning 0.6, "majority" 0.7)
