# IMPLEMENTATION

> This document was copied from the original repository [chip-design-department](https://github.com/lee30806/chip-design-department). rtl-factory holds only the RTL generation pipeline and the original RTL → IR·SPEC conversion; the department layer (gateway, department, API, EDA wrappers), the P0 experiments and PROGRESS.md are in the original repository.

Oct 8, 2026 · @Seungjoon Lee

The order of implementing [ARCHITECTURE.md](./ARCHITECTURE.md) and the completion criteria per step.

The plan follows two principles.

- **Verify first without an LLM.** The IR schema, Emitter, Validator and Verify are built first without an LLM and verified with existing blocks, because if the deterministic tools are wrong, the results of agents on top of them cannot be judged either.
- **Build from inside out.** The execution layer first, then the department layer and Web UI. Each step must be testable with only the outputs of earlier steps.

No schedule is written because it depends on people and when material is received. Only order and completion criteria are set.

---

## 0. Premises and assumptions

| Item | Assumption | Basis |
| --- | --- | --- |
| pipeline implementation language | Python | pyslang, cocotb and the gateway are all Python. **Not settled in the design documents.** |
| IR schema | JSON Schema (draft 2020-12) | means of stage V1 |
| SV parsing | pyslang | means of stages V3, V4 |
| simulation | Verilator + cocotb | means of stages E1, E2 |
| final lint | call the VC SpyGlass in-house template through a wrapper | means of stage E3 |
| frontend | React + TypeScript | settled |
| repository | Git. Worktree per Seat | settled |
| LLM execution | coding agents (Claude Code (default), Pi, Codex, Antigravity (agy) etc.). Seats are OpenRig long sessions, pipeline agents are headless sessions the scheduler starts. No code calls a model API directly | settled |
| conversation between people and Seats | Web UI → gateway → OpenRig daemon → Seat | settled |

## 1. Repository layout (proposed)

```
chip-design-depart/
├── ARCHITECTURE.md
├── IMPLEMENTATION.md
├── docs/                       # detailed design documents (Chip Design Department, RTL generation pipeline)
├── examples/i3c_basic_controller/ # public example SPEC (I3C Basic v1.2 controller, 10 sections)
├── experiments/p0/             # P0 experiment kit (X1~X6 guides, run scripts)
├── schema/                     # IR JSON Schema (L0~L3), patch schema, feedback form schema
├── pipeline/
│   ├── ir/                     # IR loader, symbol table, reads/writes graph, Python fragment translator, design model executor
│   ├── validator/              # V1~V11
│   ├── emitter/                # SV templates, source map, SDC skeleton
│   ├── verify/                 # E1~E3 wrappers, report parsers, translator check (design model vs RTL)
│   ├── tb/                     # cocotb harness generator, protocol checker library
│   ├── classifier/             # 11 failure types, external report input
│   ├── patch/                  # patch apply tool, write scope enforcement
│   ├── spec/                   # Word/PDF/Excel/diagram conversion, SPEC check
│   ├── agents/                 # coding agent runner (launch command per runtime), TASK templates and tool sets per role
│   ├── scheduler/              # dependency graph, gates, queue, state storage
│   └── api/                    # run submission, state query, feedback (CLI + HTTP)
├── tools/                      # MCP tool server (Validator pre-run, trace query etc.)
├── eda/                        # standard EDA wrapper scripts
├── rig/                        # rig.yaml, Seat base guidelines
├── gateway/                    # Python gateway
├── web/                        # React + TypeScript
└── tests/
    ├── fixtures/               # IR examples of the design document (pkt_parser, pkt_rx_top)
    ├── golden/                 # IR and expected RTL of porting test blocks
    └── ...
```

## 2. Step overview

```mermaid
flowchart LR
  P0[P0 · prior checks<br/>collect material · experiments] --> P1[P1 · porting test<br/>schema · Emitter · V1~V5]
  P1 --> P2[P2 · complete deterministic tools<br/>V6~V11 · Verify · TB · Classifier]
  P1 --> P3[P3 · SPEC conversion and check]
  P2 --> P4[P4 · agents and scheduler]
  P3 --> P4
  P4 --> P5[P5 · pipeline API<br/>feedback input]
  P5 --> P6[P6 · department layer<br/>OpenRig · Seat]
  P5 --> P7[P7 · gateway and first Web UI]
  P6 --> P8[P8 · first Block Top<br/>End-to-End]
  P7 --> P8
  P8 --> P9[P9 · Web UI 2nd and 3rd<br/>operation hardening]
```

P2 and P3 can proceed in parallel, as can P6 and P7. P8a (Python behavior fragments) is a step added after P8 by user decision, and P10 (multiple clocks and resets), P11 (making IR and SPEC from original RTL) and P12 (extending v1 exclusions) are steps added after that.

---

## P0. Prior checks

Confirm that the premises of the design hold in the real environment. The results change the options of later steps.

Procedure, pass criteria and scripts are in [experiments/p0/README.md](https://github.com/lee30806/chip-design-department/blob/main/experiments/p0/README.md).

### Experiments

| # | Experiment | Alternative on failure | Affected steps |
| --- | --- | --- | --- |
| X1 | rate at which coding agents (local models) write schema conforming IR files and use check tools (per runtime and model combination) | replace with another combination or split the output unit smaller | P4 |
| X2 | accuracy of timing diagram → WaveJSON by coding agents using vision models | a person writes WaveJSON and the coding agent only drafts | P3 |
| X3 | whether coding agent runtimes work with local models, both OpenRig Seats (per-Seat `models.json` of the Pi runtime) and headless execution | run another coding agent on the `terminal` runtime | P4, P6 |
| X4 | rig.yaml edge kinds. **Done:** no `handoff`, `can_message`. Mapping set with the five that exist | not applicable (isolation is enforced by permissions anyway) | P6 |
| X5 | closed network installation. npm in-house mirror, daemon external calls (1 plugin auto update confirmed; works even if it fails), coding agent runtime external calls | turn calls off by settings or patches | P6 |
| X6 | gateway → OpenRig daemon API → Seat conversation round trip. Distinguish sender, concurrent sends, read responses per message | convention that Seats leave a response file or queue item in a fixed format | P7, P9 |

### Material to collect

- Word/PDF SPEC form and examples, Excel register map, block diagram sources (Visio/SVG)
- call method and report format of the VC SpyGlass in-house template
- standard synchronizer cells, memory macro wrapper convention, list of standard protocol tags, in-house coding guide
- list of local models (language, vision) and families
- 3 porting test target blocks and their testbenches: FSM centric, datapath centric, multi-clock. One must be a hierarchical module.

### Completion criteria

Met as of 2026-10-11 by replacing in-house material with public material and temporary standards. Details in [experiments/p0/README.md](https://github.com/lee30806/chip-design-department/blob/main/experiments/p0/README.md).

- [x] Results of X1\~X6 are recorded, and alternatives are set for failed items. X1 and X2 passed with agy (cloud model); the local model verdict is done separately by the user
- [x] 3 porting test blocks and the in-house template received. Replaced by 4 public blocks ([tests/golden/](tests/golden/README.md)), and the SpyGlass template is excluded

---

## P1. Block porting test

Confirm the expressive power of the schema and the accuracy of the Emitter without an LLM. Procedure steps 2\~7 of the design document are done in this step. Step 1 (SPEC conversion) is done in P3.

### Tasks

1. **Schema.** Write the JSON Schema of L0\~L3 in `schema/`, including the 4 module roles and 5 block kinds. The v0 draft is in `schema/ir.schema.json`.
2. **IR core.** Build the loader, name based symbol table and reads/writes graph in `pipeline/ir/`.
3. **Validator V1\~V5.** Schema, reference, expression (pyslang), fragment and driver stages. Attach node name or `id` to every error.
4. **Minimal Emitter.** Emission of the 5 block kinds, clock and reset wiring based on `domain_map`, `// @ir <id>` comments, source map.
5. **Hand porting.** Move 3 blocks to IR by hand and put them in `tests/golden/`. Record stuck points per the records table.
6. **Judgment.** See whether emitted RTL passes existing testbenches and the VC SpyGlass in-house template.

### Progress (2026-10-11)

| Task | State | Location |
| --- | --- | --- |
| 1. schema | v0. The porting test added `gray` of `cdc_sync` and `local` of parameters | `schema/ir.schema.json` |
| 2. IR core | done: loader, bundle expansion, deriving clock and reset ports from domains, FSM state registers, read/write namespaces | `pipeline/ir/model.py` |
| 3. Validator V1\~V5 | done. V3 and V4 make one IR into a probe module, compile once with pyslang and map diagnostic lines back to IR nodes. Actual reads/writes and assignment kinds of fragments come from the syntax tree | `pipeline/validator/` |
| 4. minimal Emitter | `comb`, `seq` (with reset branch), `fsm`, `cdc_sync` (`2ff`, `gray`), `memory` (`inferred`), instances (`domain_map` wiring, bundle connections), localparam, `// @ir` comments, source map. Synchronizer cell is the temporary standard `sync_2ff #(WIDTH)` | `pipeline/emitter/sv.py` |
| 5\~6. hand porting and judgment | **done (2026-10-11), replaced by public blocks.** Emitted RTL of 4 blocks (hierarchy, FSM, datapath, multi-clock) passes all 49 original testbenches. 0 E1 violations in skeleton code. SpyGlass judgment excluded. Records and judgment in [tests/golden/README.md](tests/golden/README.md) | `tests/golden/`, `tests/sim/test_golden.py` |

**Verification.**
- The 2 example IRs of the design document pass V1\~V5.
- All 18 deliberately inserted errors are caught at the right stage and node.
- The 2 real IRs made by the model in the X1 rehearsal are also rejected with the cause located.
- The emitted RTL has 0 diagnostics in pyslang elaboration.
- Simulation: with Verilator 5.052 and cocotb 2.1.0, the emitted `pkt_parser` is compared cycle by cycle with a SPEC based Python reference model. Normal packets, noise, gaps, back-to-back packets and 3 kinds of random input pass. A mutant with one bug in a fragment fails all 3 (`tests/sim/`). Simulation runs in the repository's `.venv`.

```bash
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -e ".[dev]"   # dependencies are in pyproject.toml
.venv/bin/python -m pytest tests            # including simulation
```

```bash
python3 -m pipeline.emitter.sv tests/fixtures/*.ir.json -o build/rtl
```

### Completion criteria

Judged with public blocks as substitutes (2026-10-11). VC SpyGlass items excluded.

- [x] Emitted RTL of 3 blocks passes existing testbenches. 4 blocks, all 49 original testbenches pass
- [x] ~~0 SpyGlass violations in skeleton code~~ (excluded). Instead 0 violations on skeleton lines in E1 Verilator `-Wall`
- [x] Records (inexpressible constructs, workarounds, raw block share, Validator false positives) organized and the schema adjustment fixed by the judgment rule. Added `gray` synchronization, inferred memory, localparam; `generate` handled by per configuration IR
- [x] Raw block share baseline (0.46) and initial Repair repetition limit (5 per module) set

> **Branch point.** If the raw block share is the majority, revise ARCHITECTURE.md toward thinning the JSON layer before P2.

---

## P2. Complete the deterministic tools

Complete everything in the pipeline that is not the LLM.

| Area | Work | Completion criteria |
| --- | --- | --- |
| Validator | V6 latches and loops, V7 reset, V8 domains, V9 FSM, V10 hierarchy, V11 freeze hash | unit tests of pass and fail cases per rule, and 3 golden IRs pass without false positives. **Progress (2026-10-10): V6\~V11 implemented.** 10 failure cases per stage and V11 tests; 2 example IRs pass without false positives. **golden IRs (4 public blocks, 7 modules) have 0 V1\~V10 errors and warnings and no V11 change (2026-10-11).** Combinational paths computed per assignment (`pipeline/validator/structure.py`) |
| Emitter | SDC skeleton (clock definitions, asynchronous clock groups, CDC paths), `external` reference, power domain L1 record, `memory` macro wrapper | register SpyGlass pass of representative Emitter outputs as regression test in CI. **Progress (2026-10-11):** SDC skeleton (`pipeline/emitter/sdc.py`: clock definitions, asynchronous clock groups by `async_to`, CDC path constraints for `cdc_sync` of the whole hierarchy); `external` is not emitted and `rtl_files` go into `filelist.f`. Power domains recorded as L1 schema fields and frozen scope (output to be added when the UPF form is decided). `memory` after the macro wrapper convention is received. SpyGlass regression excluded from this implementation |
| Verify | E1 Verilator lint, E2 Verilator sim, E3 SpyGlass wrapper and report parser. License queue | the three stages give results in the same format (tool, rule, file, line, message). **Progress (2026-10-11): E1, E2 implemented** (`pipeline/verify/run.py`). E2 with several seeds randomizes initial values (T1) and reports `T1_INIT` if the failure list or DUT output differs by seed. E1 treats `-Wall` warnings as failures; E2 uses the exception type of the cocotb result file as the rule (`AssertionError` is expected value mismatch). Build failures and missing result files use the same format. E3 and license queue excluded |
| Testbench | generate cocotb harness from L1. Drivers, monitors and scoreboard skeleton per bundle protocol. Protocol checker library | attach the generated harness to golden blocks and run T1\~T5 with a hand written reference model. **Progress (2026-10-11):** the generator (`pipeline/tb/gen.py`) makes harness settings from L1 only; the internal signal list is a separate file used only by Verify (Verifier isolation). Library (`pipeline/tb/lib.py`): `valid_ready` driver, monitor, protocol checker (T2), scoreboard (T3), property registration (T4), trace. FSM transition coverage (part of T5) is `pipeline/tb/report.py`. Generated harness and hand written reference model (`tests/sim/tb_pkt_parser_h.py`) attached to the example block `pkt_parser` pass T1\~T4 and transition coverage. **Applied to golden blocks (2026-10-11):** generated harness and hand written reference models attached to `axis_cobs_decode`, `axis_adapter`, `axis_async_fifo` pass T1\~T5 with 3 seeds. Added Verilator line/toggle/branch coverage and requirement ID coverage to T5 (`tests/golden/run_golden.py --harness`). Remaining: protocols other than `valid_ready` (waiting for the in-house tag list) |
| Classifier | 11 failure types. Distinguish inside fragment and skeleton by source map. External report input path | a reproducing case per type. **Progress (2026-10-11): 7 types judged from tool results implemented** (`pipeline/classifier/classify.py`): schema violation, IR semantic error, lint inside fragment, lint skeleton, sim mismatch, TB execution error, interface change needed (V11, patch trying to change L1, lint on a frozen L1 value). Added `fragment` items to the Emitter source map for lines where IR values are placed as is (fragment body, transition condition, signal type, reset value, port declaration, instance pins set by connections) to split fragment from skeleton; if the role cannot edit that node it is sent as interface change. External reports enter in the same result format. The other 4 (expected value suspected, child module suspected, mismatch between Verifiers, mismatch between candidates) need loop history or agent judgment and are attached in the P4 scheduler |
| patch tool | apply `{op, target, field, value}`. Enforce write and frozen scope and refuse waiver additions | test that out of scope patches are rejected. **Done (2026-10-11)** (`pipeline/patch/apply.py`). `set`, `add`, `remove`. If any is rejected nothing is applied. Besides scope rules the frozen scope hash is compared. Provides IR hash for oscillation detection. Preprocessor directives (`` `ifdef ``, `` `line ``, `` `define ``) are also refused. The CLI without `-o` only runs the Validator (Repair's patch pre-run). `top` and `block_top` have signals and types in the frozen scope so they cannot be patched |
| Mismatch report | bundle of first mismatched transaction, FSM trace, fanin signal values, SPEC passage | when a bug is inserted into a golden block the report includes the cause node. **Progress (2026-10-11):** `pipeline/tb/report.py`. Bundles the first failure (earliest of T2, T3, T4), FSM state trace around it, fanin nodes and signal values, SPEC lines with requirement IDs. Inserting an FSM transition bug and a counter bug into the example block, the report includes the cause node. **Golden blocks confirmed (2026-10-11):** inserting bugs into three blocks (FSM transition, datapath shift, multi-clock output field), the report includes the cause node (`tests/sim/test_golden_harness.py`). Limit: in small blocks the fanin covers almost all blocks, so it narrows poorly |

Rules repeatedly caught by VC SpyGlass are moved into Validator rules.

---

## P3. SPEC conversion and check

Can proceed independently of P1, but the template section mapping is fixed only with the Word form received in P0.

| Work | Content | Completion criteria |
| --- | --- | --- |
| Word conversion | deterministic conversion into the 10-section template | correspondence table of form contents and 10 sections fixed. **Waiting: in-house Word form** |
| PDF conversion | estimate tables and headings from layout, OCR for scans | a flow where a person reviews the whole result. **Done (2026-10-11)** `pipeline/spec/pdf.py`: Markdown and review report (table of contents match rate, uneven tables, pages without text, template mapping, figure list). 98.8% heading match on the I3C PDF. No OCR; only marks target pages |
| Excel register map | direct parsing. Warn by comparing with IP-XACT and tables in documents | column definitions fixed. **Done (2026-10-11)** `pipeline/spec/regmap.py`: columns register, offset, field, bits, access, reset, description (provisionally fixed). Checks format, overlap, alignment, address width; compares SPEC citations and document tables. IP-XACT comparison pending |
| Block diagram | Visio connections, SVG coordinate estimation, PDF vector extraction. Return to author on failure | Block Top marking rule fixed. Cross-check boundary signals with interface table. **Waiting: diagram sources and figure drawing rules** |
| Timing diagram | WaveJSON conversion by a coding agent with a vision model, re-rendering, parsing tags and explanations, source hash cache | reflect X2 results. **Flow done (2026-10-11)** `pipeline/spec/waveform.py`: cropping PDF figures, agy conversion, source hash cache, review page with original and re-drawn side by side, check of per figure tags (normative/example) and requirement or scenario links. Converted 2 figures of the I3C PDF, but they are analog timing figures, so WaveJSON holds little information. X2 must be re-judged with real SPEC figures |
| Block Top L1 generation | make L1 from the tables of SPEC sections 2\~4 (including power domains) | generated L1 passes Validator V1\~V3. **Done (2026-10-11)** `pipeline/spec/l1.py`: L1 of I3C `i3c_ctrl_top` passes V1\~V3. Gives SPEC line numbers per IR node |
| SPEC check | tool checks (required sections, port references etc.), LLM checks (ambiguity, contradictions, missing corner cases) | unresolved questions recorded as review items. **Done (2026-10-11)** `pipeline/spec/check.py` (tool), `pipeline/spec/llm_check.py` (coding agent). I3C: gate passed, 52 review items (3 undefined, 7 open questions, 27 warnings, 15 LLM questions) |

**First inputs.** Convert and freeze the SPECs of the 3 porting test blocks. These 3 become the first inputs with answers in P4.

**Public example SPEC.** The controller of MIPI I3C Basic v1.2 is used as the example. As a public PDF rather than an in-house form it is good for testing the PDF conversion path and SPEC check gate, and results can be handled in a public repository. The SPEC original is kept in `experiments/specs/` and not uploaded. The draft organized into 10 sections is in [examples/i3c_basic_controller](./examples/i3c_basic_controller/). Without existing RTL and testbenches it is not used as a P1 porting test target.

---

## P4. Agents and scheduler

Put LLM agents on top of the deterministic tools.

### Order

1. **coding agent runner.** Per task make an isolated work directory, put the task file (`TASK.md`), input artifacts and tools, and run a headless coding agent. After exit collect output artifacts and compare before and after to reject changes outside the write scope. Adapters absorb only the launch command differences per runtime (Claude Code (default), Pi, Codex, Antigravity (agy) etc.), and runtime and model can be changed per role by settings. The starting point is `experiments/p0/common/agent.py` of the P0 X1 kit.
2. **Tools.** Validator pre-run, patch pre-run, fanin query, trace query, SPEC passage lookup, harness generation, standalone model run. Built as CLIs run in the work directory, also exposed as MCP servers if needed.
3. **Attach agents one by one.** Evaluate each time with golden blocks.

| Order | Agent | Standalone evaluation |
| --- | --- | --- |
| 1 | Author | generate L2, L3 with golden L1 fixed. Judge by existing testbenches |
| 2 | Repair | inject bugs into golden IR and fix with failure reports. 0 scope violations |
| 3 | Verifier | reference model and tests pass on golden RTL (answer). Detects bug injected RTL |
| 4 | Architect | compare with golden module tree. Outputs assumption list |
| 5 | Arbiter | judges, from SPEC basis, tests with deliberately wrong expected values |

4. **Scheduler.** Run the module dependency graph bottom-up, the same level in parallel. Main functions:
   - candidate redundancy (Author 2, Verifier 2) and model family overlap warning
   - the two differential checks and candidate selection rules
   - repetition limit, budget limit, oscillation detection by IR hash
   - propagation of unfreeze (cancel in progress loops) and stop on a second unfreeze
   - waiting for expected value change approval (that module only), failures passed to a person
   - review item recording (5 conditions), per module state storage and resume
   - exit gate: accept only artifacts passing the Validator
5. **Integration.** Run E1\~E3 on `block_top` and `top` and make the final report.

### Completion criteria

- Run the 3 porting test blocks from SPEC to the end without human intervention. The result RTL passes existing testbenches.
- Resume from the same state after a forced interruption.
- Test isolation: Verifier input has no L2, L3 or RTL, and Author candidates cannot see each other's artifacts.

### Progress (2026-10-12)

Detailed records are in [PROGRESS.md](https://github.com/lee30806/chip-design-department/blob/main/PROGRESS.md).

- **Runner and isolation:** `pipeline/agents/runner.py`, `task.py`.
  - Work directories are outside the repository (`~/.cache/chip-design-department/runs`) and macOS `sandbox-exec` blocks the repository and other tasks.
  - On a usage limit (429) stop as `paused_quota` and resume.
- **Tools:** `pipeline/agents/pl.py` (validate, patch, emit, fanin, trace, spec, harness, model).
- **Agents:** Author, Repair, Verifier (writing, approved edits, differential strengthening), Architect, Arbiter. All run with the Claude Code CLI (from about 17:00 on 2026-10-13 all roles Sonnet, effort low, `experiments/p0/local/agents.claude.json`. Before that all roles `claude-sonnet-5-5-low` with agy. Originally Author `gemini-3.8-flash-high` and the rest `gemini-3.1-pro-high`, replaced by user decision because 3.1 Pro was removed from agy and the Gemini limit was full. Same family warning).
- **Scheduler:** `pipeline/scheduler/run.py`.
  - With several submodules, candidates with the same number are bundled and verified.
  - Repair goes to the cause candidate module, and naming a sibling module passes to it. Traces and fanin cross instance boundaries.
  - If Repairs pass causes to each other (conflict), wait for Design-lead's decision (`repair_conflict`). Assign the module to fix, or ask Architect to restructure so the module tree is redefined and run again from Author (2026-10-13, revealed by the P8a comparison experiment).
  - Has Arbiter judgment, repetition limit, oscillation detection, sim timeout, state storage and resume.
- **Human approval (part of P5 advanced):** `pipeline/scheduler/approve.py`. Approve or reject expected value proposals and record in `decisions.json`.
- **Differential simulation between candidates:** `pipeline/tb/diffsim.py`.
  - Compare candidates with the same random stimulus (steady, reset) and reduce to the minimal stimulus keeping the difference.
  - Verifier adds tests of that situation. The strengthened tests are adopted only if they split the candidates.
- **E2E:** the 3 porting test blocks passed from SPEC to original testbenches (9/9, 16/16, 20/20). Each block had one expected value change approval.
- **Not yet done:**
  - propagation of unfreeze (L1 change requests only recorded as review items)
  - module trees of two or more levels
  - some standalone evaluations (3 blocks each of Author, Verifier, Architect, Repair cobs; not run due to usage limit)
  - isolation on Linux servers (bubblewrap etc.)

---

## P5. Pipeline API and feedback input

Expose the three interfaces the department layer calls as CLI and HTTP.

| Interface | Endpoint (example) | Note |
| --- | --- | --- |
| run submission | `POST /runs` → `run_id` | SPEC version, model, candidate count, budget |
| state and result query | `GET /runs/{id}`, `/runs/{id}/modules`, `/runs/{id}/review-items`, `/runs/{id}/report` | approved RTL provided as a read-only branch |
| feedback | `POST /runs/{id}/feedback` | schema validation of 4 forms. Only Design-lead may submit |

- **Check failure report input.** Parsers of Superlint, Xprop, DFT, DCLint, synthesis, LEC reports. Parsers normalize into tool, rule, file, line, message and pass to the Classifier.
- **Rerun only affected modules.** When a SPEC change request arrives, compute affected modules from the changed requirement IDs.
- **Deadlock prevention.** If reruns repeat 3 times on the same Block Top or there is no progress for 24 hours, stop automatically and notify.
- **History.** Record all feedback with run ID and requirement ID.

**Completion criteria.** Feeding external report samples, violations inside fragments are classified to Repair and skeleton violations to generator bug.

### Progress (2026-10-12)

- Implemented: run submission and query API (HTTP, CLI), the four feedback forms (schema validation, only Design-lead submits), human decisions (expected value change, SPEC change approval), rerun of affected modules only (external report Repair, SPEC revision with the same L1), deadlock prevention (3 reruns, 24 hours), history.
- The report parser works with format files (`config/report_formats/`). Only Verilator and iverilog formats exist now. In-house tools (Superlint, Xprop, DFT, DCLint, synthesis, LEC) only need format files added when samples are received.
- Completion criteria confirmed with a Verilator format report (inside fragment → Repair rerun, skeleton → generator bug).
- Remaining:
  - read-only branch of approved RTL (for now the API provides RTL of passed runs)
  - authentication (P7 gateway)

---

## P6. Department layer (OpenRig)

Proceeds on the premise of P0 X3\~X6 results.

| Work | Content |
| --- | --- |
| closed network installation | in-house mirror, block external calls, document the installation procedure |
| rig.yaml | 4 Pods, 15 Seats, edges, continuity policy |
| Seat base guidelines | per role. The common rule is not editing RTL/IR directly and submitting change requests only in the feedback forms |
| permission separation | Git worktree per Seat. IR and RTL write permission only to the pipeline account. DV Seats cannot access Verifier artifact paths |
| scheduler deployment | deploy as an OpenRig service bundle. Separate Seat session reset from run state |
| Seat tools | pipeline API client. Feedback submission exposed only to Design-lead |
| Sanity link | receive E3 results. DCLint takes the SDC skeleton and UPF as input. EPC wrapper |
| recovery | topology recovery procedure from OpenRig snapshots |

**Completion criteria.**
- Permission violation attempts fail. E.g. a DV Seat reading Verifier tests or a Seat writing RTL is refused.
- Resetting a Seat session does not affect runs in progress.

### Progress (2026-10-12)

Details in [department/README.md](https://github.com/lee30806/chip-design-department/blob/main/department/README.md) and [PROGRESS.md](https://github.com/lee30806/chip-design-department/blob/main/PROGRESS.md).

- Implemented:
  - rig.yaml (4 Pods, 15 Seats, infra Pod, edges, continuity policy)
  - Seat base guidelines (common and per role)
  - permission separation (worktree per Seat and macOS sandbox profile per Seat)
  - scheduler deployment (API server of the infra Pod; runs in separate sessions)
  - Seat tools (`deptctl`, feedback only for Design-lead)
  - recovery (snapshot, otherwise rig.yaml)
- Both completion criteria tested on a rig brought up with OpenRig: permission violations fail and Seat reset does not affect runs.
- OpenRig has Docker Compose service bundles, but this Mac has no Docker, so the API server is deployed as a terminal node.
- Remaining:
  - closed network installation
  - Linux isolation (account separation, bubblewrap)
  - Sanity link (E3 excluded)
- The folder trust prompt of agy Seats was solved by the Seat entry point adding its own worktree to the agy trust list (user approved).

---

## P7. Gateway and first Web UI

Proceeds in parallel with P6. The gateway sits in front of the pipeline API and OpenRig daemon.

| Work | Content |
| --- | --- |
| gateway | own account authentication, module separated so it can be replaced by SSO. Permissions of 5 roles (admin, design, verification, implementation, approver). Approval records (who, when, SPEC version, run ID). OpenRig daemon API connection (Seat state query, basis of later conversation relay). No direct model calls |
| SPEC workbench | side by side comparison of original and conversion, original waveform vs WaveJSON rendering, answering check questions |
| approval inbox | approve and reject SPEC freeze, final approval, RTL Freeze, expected value change |
| run detail (read only) | module tree and state, per candidate progress, review items, failure classification, correspondence of RTL and IR nodes (source map), output and transcript per agent task |
| feedback form | form receiving type, target, basis. No path requesting changes by free text |

**Completion criteria.** Only the approver role can approve and all approvals are recorded.

### Progress (2026-10-12)

Details in [gateway/README.md](https://github.com/lee30806/chip-design-department/blob/main/gateway/README.md) and [PROGRESS.md](https://github.com/lee30806/chip-design-department/blob/main/PROGRESS.md).

- Implemented:
  - gateway: own accounts, separated authentication provider, 5 roles, approval records, pipeline API token, OpenRig Seat state query
  - the five approvals and the RTL Freeze judgment
  - first Web UI: SPEC workbench, approval inbox, run detail, feedback form, Seat state
  - department Seats connected with gateway API keys
- Completion criteria confirmed by tests: only approvers approve and all approvals are recorded.
- Remaining:
  - in-house SSO
  - conversation relay (P9)
  - read-only branch of approved RTL
  - 2nd and 3rd screens

---

## P8. First Block Top End-to-End

Go through all of progress steps 1\~6 with one real new Block Top, not a porting test block.

1. Freeze the SPEC on the SPEC workbench.
2. RTL Engineer submits the run. At the same time the DV Pod prepares the verification environment and the Power Intent Seat of the PI Pod prepares UPF.
3. Run Sanity checks.
4. Final approval in the approval inbox.
5. DV does independent verification; PI does synthesis, LEC, STA, SDC checks. If feedback arises return to step 2.
6. Review RTL Freeze.

**Completion criteria.**
- Reach RTL Freeze.
- All feedback classified into the 4 forms and recorded.
- The retrospective proposes adjustments of review item conditions, repetition limits and budget.

---

## P8a. Python behavior fragments (user decision 2026-10-13)

Keep the IR structure as JSON and allow behavior fragments to be written in Python (cycle-level description) as well as SV. Decisions:

- Python fragments are kept in IR slots. The source map corresponds in one step SV line → (IR node, Python line within fragment).
- The design model (Author's Python fragments) and the reference model (Verifier) are written separately. The same model is not used both as RTL source and expected value.
- Comparison of design model and RTL is used only as the translator check. The verdict is RTL simulation.
- Start as a per candidate choice rather than a full switch, and widen after comparing with SV candidates on the same block.

### Tasks

1. Add module `lang` (`sv`, `py`) to the schema.
2. Build the fragment translator (`pipeline/ir/pyfrag.py`): move the Python subset to SV, compute reads/writes and give per statement line mapping. State width conversions by parameter expression casts.
3. Lower `py` fragments when reading a module so Validator, Emitter and harness take the same path. Translation errors are V4.
4. Put `py_line` in the Emitter source map and add the Python line to Classifier messages.
5. Build the design model executor (`pipeline/ir/pysim.py`), supporting hierarchy (instances) and parameter assignment.
6. Build the translator check (`pipeline/verify/pyequiv.py`) and put it in the scheduler's verification. Mismatches are handled as generator bugs (`PY_EQUIV`).
7. Set the fragment language per Author candidate (`roles.author.langs`, settings change `author_langs`). The Author exit gate checks the language.
8. Add a Python fragment section to the agent guides and `pl.py pysim` to the agent tools.
9. Compare SV and Python candidates on real blocks (`axis_crc_append` and golden blocks): agent runs, Repair count, lint, differences between candidates, PI results.

### Completion criteria

- The IR moving golden `axis_adapter` to Python fragments passes the translator check with non-default parameters too and gives the same output as RTL of the hand written SV version.
- In the scheduler the Python candidate passes through the translator check together with the SV candidate (fake agent test).
- Decide the scope of Python fragments (default language or only one candidate) from the comparison of task 9.

**Decision (2026-10-14, user):** only one candidate is Python (`roles.author.langs` = `["sv", "py"]`). In all 4 compared blocks (adapter, cobs_decode, crc_append, async_fifo) candidates of both languages passed, and Python candidates had the same or slightly more Repairs.

---

## P9. Operation hardening

- **Web UI 2nd.** dashboard, feedback management, reports
- **Web UI 3rd.** organization and Seats (Seat state, conversation, giving work to leads. Work input exposed only for leads. The gateway delivers conversation to Seats via the OpenRig daemon API and shows responses by transcript. Follows X6 results), settings (model per role, candidate count, budget, license queue)
- **SSO integration**
- **Extending v1 exclusions.** Add only what proved really needed in the porting test and P8. Candidates are generate, function/task, inout, multi-bit CDC, SVA. (inout added in P11, multi-bit CDC in P10, function/task and SVA in P12)
- **EPC switching activity.** Decide the source and integrate.

---

## P10. Multiple clock and reset extension (user decision 2026-10-16, implemented 2026-10-16)

Multiple asynchronous domains, `cdc_sync` (`2ff`, `gray`) and one reset per domain already work (P8a `axis_async_fifo`). This step fills the four remaining gaps. There is no target block yet, so it is verified with test IR and SPEC.

### Decisions (design proposal)

**1. Related synchronous clocks.** Integer divided clocks from the same source. No clocks are made inside the block (the ban on generated clocks stands). Clocks still come in as ports.

| Location | What changes |
| --- | --- |
| SPEC section 2 | write `<domain> divided by N` (this clock = base / N, rising edge aligned) in the "relation between domains" cell. Two domains with the same clock port are seen as synchronous with `N = 1` |
| IR `domains` | add `sync_to: {"domain", "div"}`. The base domain must not have `sync_to` (no chains). `freq_mhz` must equal base / div |
| Validator V8, V10 | signals within the same clock group (base and its divided domains) can be read and connected without synchronizer cells. Using `cdc_sync` inside a group warns |
| SDC | divided domains are `create_clock` with base period × N, with a comment that they share the source. Not put in asynchronous clock groups (default synchronous analysis) |
| Harness | set the divided domain period to exactly base period (ps) × N to align rising edges |

**2. Reset structure.**

| Item | Design |
| --- | --- |
| Additional synchronous reset per domain | `reset.extra: [{"port", "active"}]` (synchronous only). There is only one asynchronous reset, the main one. The Emitter emits `if (main reset) ... else if (additional reset) ... else body` (the form synthesizers infer as asynchronous reset). In the SPEC list them comma separated in the reset port and polarity cells |
| Same clock, different reset | written as two domains with the same clock port (synchronous with N = 1). Their reset domains differ |
| Reset synchronizer cell | `reset.synchronize: true` (asynchronous assert, synchronous deassert inside the block). Only on `top` and `block_top`; the Emitter inserts the standard cell `rst_sync` and connects the synchronized reset to its blocks and lower instances. SPEC "reset synchronization" cell `asynchronous (synchronized inside the block)`. The existing `asynchronous assert, synchronous deassert` keeps meaning already synchronized outside |
| Reading reset in fragments | `comb` blocks may read the reset ports (main, additional) of their domain (e.g. `tready = 0` during reset). `seq` and `fsm` do not read them. This satisfies requirements of "the very cycle reset is applied" such as AFIFO-E02 |
| Reset domain crossing check | warn if an asynchronous reset in the same clock group is read by a register of another domain (V8, RDC). Whether to make it an error is decided after seeing real blocks |

**3. CDC cells.** All emitted as temporary standard cells (`pipeline/emitter/stubs/`) and replaced when in-house cell names and ports are received (as for `sync_2ff`).

| Cell | IR | Use |
| --- | --- | --- |
| `sync_pulse` | `style: "pulse"` of `cdc_sync`. `src_domain` required | 1-cycle pulse of sender → 1-cycle pulse of receiver (toggle). Pulse spacing must be at least 3 cycles of the slower clock of both sides |
| `cdc_fifo` | new block `cdc_fifo`: `src_domain`, `dst_domain`, `depth` (power of 2 from 2 to 256), `src: {valid, ready, data}`, `dst: {valid, ready, data}`. Width from the type of `data` | asynchronous FIFO passing multi-bit values by valid/ready (gray pointers). Depth 2 is used as handshake synchronization (no separate handshake cell) |
| `rst_sync` | `reset.synchronize` above | reset synchronization |

The Validator knows reads/writes and domains of cells (V3, V5, V8), and SDC emits `set_max_delay` down to the synchronizer pins of cells (a comment if asynchronous group).

**4. Multiple domains in the design model executor.** `PySim` takes a period per domain and processes edges in time order. Domains rising at the same time update together (same as non-blocking in RTL). It executes `cdc_sync` (`2ff`, `gray`, `pulse`), `cdc_fifo`, `rst_sync` and additional reset with the same meaning as the standard cell RTL. The translator check (`pyequiv_tb`) drives clocks directly to match edge times of RTL and executor, changes inputs at the falling edge of the base clock per clock group, and compares all outputs at every event. Each group's base clock half period is a different odd ns (e.g. 5ns, 7ns) so that input change times do not coincide with any group's rising edge, and three combinations are tried to vary phase.

**Not done:** falling edge domains (as now fixed to rising edge when moving from SPEC to L1; added in P12), clock generation and clock gating inside the block, chains of division relations, asynchronous additional reset.

### Tasks

1. Schema and model: `sync_to`, `reset.extra`, `reset.synchronize` of `domains`, `pulse` of `cdc_sync`, new block `cdc_fifo`. Put clock group computation in `Module`.
2. SPEC → L1 and SPEC check: division relations, same clock port, reset lists, in-block synchronization. Check the domain the relation refers to, division ratio and frequency match.
3. Validator: allow reads and connections within a clock group, warn on `cdc_sync` within a group, reset port read (`comb` only), RDC warning, driving and domains of `cdc_fifo`, `synchronize` only on `top`/`block_top`.
4. Emitter and SDC: additional reset branch, `rst_sync` insertion and lower connection, `sync_pulse`, `cdc_fifo`. Write three temporary standard cells with a simulation test per cell.
5. Harness: align divided domain periods, treat additional reset ports as inputs and include them in queue flushing during reset.
6. Executor and translator check: multi-domain time progression, cell semantics, multi-domain input of `pl.py pysim`.
7. Agent guides (`ir_guide.md`, Architect task) and SPEC template, SPEC format of design document.

Decided during implementation:
- Additional resets of a submodule must match, from the front, the additional resets of the connected parent domain with the same polarity (a submodule may receive only part).
- If two domains of a submodule share a clock or reset port, the parent must give them the same net (V2). The Emitter emits that pin once. In-block reset synchronization produces a separate synchronized reset per domain, so submodules have a reset port per domain.
- Fixed V5 wrongly counting connections from internal signals of Block Top to instance inputs (synchronizer cell output → instance input) as driving the signal.
- All `.sv` of standard cells in `pipeline/emitter/stubs/` go into the file list.

### Completion criteria

- The IR of the test Block Top (two asynchronous domains + one divided domain, additional synchronous reset, in-block reset synchronization, `sync_pulse`, `cdc_fifo`) passes the Validator, verilator lint is clean and the emitted SDC passes SDC check.
- The same block written with Python fragments passes the translator check without being skipped (three or more different period combinations).
- All existing tests pass (single domain and `axis_async_fifo` results unchanged).
- L1 made from the test SPEC equals the L1 of the IR.

Result (2026-10-16): the test block is `tests/fixtures/multiclock` (`mc_top`, `mc_src`, SPEC). Validator passes (one reset domain crossing warning where a divided domain reads a sys register with a different reset), verilator lint clean, SPEC check gate passes, L1 of SPEC equals L1 of IR. Translator check passes at half period combinations (5, 7), (11, 13), (17, 19) ns and catches four cases of deliberately wrong cell RTL or divided clocks. The test running RTL with the generated harness (divided clock edge alignment, `in_ready = 0` during soft reset) also passes. SDC was checked only as strings and not yet put into an SDC check tool.

---

## P11. Making IR and SPEC from original RTL (user decision 2026-10-16, implemented 2026-10-16)

Move a block with original RTL into IR (JSON + SV or Python fragments) and also write the SPEC. This step turns the hand porting of P1 into a flow. The result is the same bundle as a golden block (`ir/*.ir.json`, `spec.md`, generated harness, `golden.json`) and can later be put into the ordinary pipeline as is (e.g. change the SPEC and regenerate). The existing differential simulation (`run_diffsim`, `minimize_diff`), L1 based harness generator and ordinary pipeline (SPEC → IR → RTL) are used as is.

**Input.** Ordered list of original RTL files (Verilog `.v` and SystemVerilog `.sv` may be mixed, `-f filelist.f` form allowed), top module name, parameter values to fix, include paths (`-I`), define values (`-D`). Language is determined by extension, or set directly with `--lang verilog|sv`. Optionally the original testbench and reference documents.

### Decisions (design proposal)

**1. Steps.**

| Step | What it does | Method | Pass condition |
| --- | --- | --- | --- |
| R1 structure extraction | elaborate with pyslang at fixed parameters to extract module tree, ports, parameters. Find domain candidates (clock, reset, polarity, asynchronous or not) from the sensitivity and reset branches of `always_ff` and Verilog `always @(...)`, and valid/ready bundle candidates from naming rules. Produce L1 per module and instances/connections draft of Block Top. Verilog, headers and macros, `generate`, inout handled as in 2~5 below | deterministic | draft L1 passes V1~V3. Inexpressible constructs rejected with a list |
| R2 L1 confirmation | ask the user for what tools cannot know (frequency, domain relations and division, protocol tags) and R1 review items. The run stops here; when the user gives answers (`port.py answer`) they are reflected into L1 and it continues. Agents do not guess | human | every asked item answered and the reflected L1 passes V1~V3 |
| R3 behavior porting | move the behavior of each module of the original RTL into L2/L3 (SV or Python fragments). Module structure (module names, hierarchy, instance names, ports) must be 1:1 with the original and Architect is not used. No splitting or merging modules | agent (new Porter task) | passes Validator, module tree and L1 equal R2 results, R4 |
| R4 porting equivalence | from the lowest submodule up, apply the same stimulus with a generated harness to original RTL and emitted RTL and compare all output ports cycle by cycle. Stimuli are determined by seed regardless of DUT response (`diffsim` stimulus plan), so running the two RTLs separately gives the same input. Add per cycle output recording to `diffsim` (now only transaction order). Several seeds, `steady` and `reset` modes. Mismatches reduced with `minimize_diff` and passed to Repair. Run original testbenches if any | deterministic + Repair | outputs of all modules match |
| R5 SPEC writing | make sections 2~4 (clock, interfaces, parameters) deterministically from L1 (reverse of `l1.py`). Sections 1 and 5~10 (purpose, functional requirements, timing, corner cases, scenarios, implementation constraints, open questions) are written by an agent reading original RTL and IR per the template | deterministic + agent (new SpecWriter task) | SPEC check gate passes, L1 from SPEC = L1 of IR |
| R6 SPEC fidelity check | run the ordinary pipeline with only the R5 SPEC as input to make IR again (regenerated IR) and compare with the R3 ported IR. Comparison method is item 6 below | ordinary pipeline + deterministic + SpecWriter | Block Top L1 the same and no transaction difference between regenerated RTL and original RTL |

**2. Verilog.** pyslang also reads Verilog-2001/2005 (6 golden source files are all `.v` and elaborate without error, confirmed 2026-10-16).

| Item | Handling |
| --- | --- |
| SV reserved word clashes (`logic`, `bit`, `int` etc. used as names) | `.v` files are read wrapped in `` `begin_keywords "1364-2005" ``. Names that become SV reserved words in IR are changed and the correspondence with original names kept (V1) |
| `always @(posedge clk or negedge rst_n)`, `always @*`, `always @(a or b)` | treated like `always_ff`/`always_comb`. A combinational `always @(a)` with incomplete list can differ in simulation from the original and is reported as a review item |
| `reg`/`wire`/`integer`, non-ANSI port declarations | types and port lists of the elaboration result are used, so declaration form does not matter |
| `function`/`task` | written out inside fragments (Porter). A `task` with delay (`#`) is rejected |
| `defparam` | reflected in the elaboration result; marked as review item that it was moved to instance parameter assignment |
| implicit nets | pyslang warnings reported as review items (likely typos) |
| R4 original simulation | run original `.v` with Verilator (same as golden `--baseline`). Width warnings of the original are relaxed only for the original with options like `-Wno-WIDTH` |

**3. Headers and macros.** Files are split into two kinds.

| Kind | Criterion | Handling |
| --- | --- | --- |
| Header | extensions `.vh`, `.svh`, `.h`, or a file another file `` `include``s (even if `.v`) | not compiled separately, found only by include path. Without `-I`, search in the folder of the including file |
| Compilation unit | other `.v`, `.sv` (including macro only `.v`) | read in the given list order as one compilation unit (pyslang `--single-unit`; reading file by file cannot find macros of other files). Same as the default behavior of commercial simulators. If a macro is used before definition, tell which file to move and reject |

| Original | IR handling |
| --- | --- |
| numeric constant macros (`` `define DW 8``) | kept as `localparam` (`local: true`) of the same name in each module using it. R1 checks that values of the same name appearing in several modules are all equal |
| macros expanding to expressions or code (including macros with arguments) | moved as expanded. Porter is given both the original and preprocessed code |
| `` `ifdef``/`` `ifndef`` | like `generate if`, choose branches by the given define values and keep separate IR per define combination |
| `parameter`, `localparam` in headers (included inside a module) | moved as parameters of that module. Whether changeable follows the elaboration result (body `parameter` of a module with `#(...)` in SV is localparam) |
| `parameter` at file top (`$unit`), SV `package` constants | copied as `localparam` into each module using them and checked for equal values (IR has no package) |
| `typedef enum` of `package`/`.svh` | moved as `fsm` if it is an FSM state type |
| other `typedef` (struct, union) | rejected if used in ports. For internal signals, expanded into bit vectors of the same width and left as review item |
| `` `timescale``, `` `default_nettype``, `` `celldefine`` etc. | ignored |

SPEC section 4 has only changeable top parameters; constants from headers are written with name and value in section 9 "implementation constraints". The define combination is written in the scope of section 1 (e.g. "with `` `USE_PARITY`` defined"). `golden.json` keeps file list and order, headers, include paths, define values and parameter values, so R4 and later reproduction run the original under the same conditions (Verilator `+incdir+`, `+define+`).

**4. `generate`.** R1 expands it at fixed parameters. The schema does not change.

| Original form | Handling |
| --- | --- |
| `generate if` (structure changes by parameter) | emit only the branch chosen by elaboration as IR. Separate IR per configuration (P1 way). Parameters used only for configuration are removed on expansion |
| instance replication by `generate for` | expanded into N instances (`u_x_0` … `u_x_{N-1}`) and connections |
| logic replication by `generate for` | moved into `for` loops inside fragments (both SV and Python fragments) |

If IR with live parameters becomes necessary, a schema extension adding `"if": "<parameter expression>"` and `"array": {"var", "count"}` to instances is decided separately. Then Validator, pysim and translator check must run over each configuration listed in the parameter range.

**5. inout.** Inside submodules split into three signals; inout allowed only at the Block Top boundary.

| Location | What changes |
| --- | --- |
| R1 | recognize the `assign x = oe ? o : 'z;` form of the original and split submodule ports into `x_o`, `x_oe`, `x_i` |
| Schema | add `inout` to port directions but allow only for role `block_top`. Add `tristate {pad, o, oe, i, style: "push_pull" \| "open_drain"}` to blocks allowed in Block Top |
| Validator | only one `tristate` block drives and reads an inout port (V5, V8). `o` and `oe` are the same domain. `i` is seen as asynchronous input and read through `cdc_sync`. If the original receives it directly with one flop, a synchronous input declaration is allowed (P1 `uart_rx` workaround) |
| Emitter | `assign pad = oe ? o : 'z; assign i = pad;` (open drain drives only 0). External interface equals the original so it can be swapped in |
| pysim | execute `tristate` as `i = oe ? o : external value` (open drain includes pull-up) |
| Harness and R4 | a pad model (external driver, external enable, pull-up) on the harness side and compare resolved pad values. Simultaneous drive conflicts (X) also count as differences. An SV wrapper around the pad model is the top. Check Verilator's tristate handling first; if not possible run only this comparison with iverilog |
| SPEC | allow `inout` as direction in the interface table (`l1.py`, SPEC check) |

No tristate buses between submodules, because the single drive rule (V5) breaks and pysim would have to interpret Z and X.

**6. R6 SPEC fidelity check (comparing regenerated IR and ported IR).** If the SPEC determined the original behavior without omission, a design remade from the SPEC alone must do the same work.

| Comparison | Method | On difference |
| --- | --- | --- |
| Block Top L1 | the L1 (ports, parameters, domains, bundles) of regenerated IR and ported IR must be the same. Already same by the R5 gate, so only confirmed | generator bug |
| Behavior | run `diffsim` (transaction order comparison, `steady` and `reset`, several seeds) on regenerated RTL and original RTL. A design keeping the SPEC gives the same output order even with different latency, so compare per transaction. Reduce differences with `minimize_diff` | judged as below |
| Timing | in the same run measure per transaction latency and throughput on both sides and tabulate | a mismatch with values in SPEC section 6 counts as difference. Unwritten differences are passed to SpecWriter as review items (write into section 6 if the original latency is a requirement) |
| Structure | the module tree of regenerated IR is decided by Architect and may differ from the original. Report only module count, instances, submodule boundaries | not judged |
| Extra | run the tests the Verifier wrote from the SPEC alone in the regeneration run on the original RTL too | failure is judged like a behavior difference |

Behavior differences are judged by Arbiter. Looking at the reduced stimulus, both outputs and the SPEC, decide one of two.
- **SPEC omission or ambiguity:** the SPEC does not determine that behavior or allows two interpretations. Pass the reduced stimulus and original output to SpecWriter as basis to fix the SPEC and rerun from the R5 gate.
- **Regeneration defect:** the SPEC clearly determined it and the regenerated design violated it. Keep the SPEC and report as an ordinary pipeline defect (not included in the P11 verdict).

SPEC fixes run at most 3 times (configurable) and remaining differences are reviewed by a person. Regeneration costs one run of the ordinary pipeline (Architect, Author candidates, Verifier, Repair).

**7. Use of ported IR and regenerated IR.** The authority of the bundle is the ported IR, 1:1 with the original. The regenerated IR is used only for the R6 verdict and kept in the bundle only as a report.

**R1 rejection list.** SV interface and struct/union ports, latches, tristate buses between submodules, constructs remaining after expansion (e.g. structure depending on non-parameter values), `task` with delay, macros used before definition (file order error).

**Where original and IR rules do not fit.** Flops without reset, mixing registers with and without reset in one `always`, and non-standard synchronizer flops may change behavior a little as in P1 (P1 workarounds 2, 7, 8). R4 has a rule allowing differences in cycles right after reset, and the changes are left in the assumption list for human review.

**Not done:** formal equivalence check (yosys has insufficient SV support and multi-clock is hard, so replaced by simulation differences), instance `if`/`array` schema extension, inout of submodules, connection with department and Web UI (CLI only at first).

### Decisions (2026-10-16, user)

1. **Module structure is made 1:1 with the original.** The R3 exit gate compares module names, hierarchy, instance names and ports with the R2 result.
2. **R2 asks the user.** Agents do not guess.
3. **R6 remakes IR from the SPEC SpecWriter wrote and compares with ported IR** (item 6 above).

### Tasks

1. R1 extractor (`pipeline/importer/`): file list (`-f`, `-I`, `-D`, `--lang`), header detection, reading as one compilation unit, Verilog reserved word handling, elaboration, module tree, ports, parameters, domain candidates (`always_ff` and `always @`), bundle candidates, moving macro, `$unit` and package constants to `localparam` with cross-module value check, expanding `` `ifdef`` and `generate`, typedef handling, tristate split, rejection list, review items, original reproduction info in `golden.json`.
2. R2 requests and answers: request item file (`r2_request.json`), giving answers with `port.py answer`, reflecting answers into L1 and rechecking V1~V3.
3. inout in schema and tools: port direction `inout` (`block_top` only), `tristate` block, Validator, Emitter, pysim, harness pad model, SPEC interface table.
4. Porter task (`pipeline/agents/porter.py`): receives the original module and confirmed L1 and writes L2/L3. Exit gate: passes Validator, L1 unchanged, module tree 1:1 with original.
5. R4 porting equivalence: add per cycle output recording to `diffsim`, cycle comparison of original and emitted RTL, bottom-up per module, rule allowing differences right after reset, pass mismatches to Repair.
6. R5 SPEC: L1 → SPEC sections 2~4 generator, SpecWriter task (`pipeline/agents/spec_writer.py`), SPEC check gate and L1 round trip check.
7. R6: run the ordinary pipeline from the SPEC, transaction differences and latency/throughput table of regenerated and original RTL, structure report, run Verifier tests on original, Arbiter judgment (SPEC omission / regeneration defect), SpecWriter fix task and repetition limit.
8. Runner (`pipeline/scheduler/port.py`): step progress, stop at R2 and continue, retries, budget (reusing Repair and budget management of existing `Run`), report, writing the golden bundle.
9. Agent guides, design document, SPEC template.

### Completion criteria

- Remake the 4 golden blocks (`uart`, `axis_cobs_decode`, `axis_adapter`, `axis_async_fifo`) with this flow; the module tree of result IR equals the original, is R4 equivalent with the original and passes all 49 original testbenches.
- The made SPEC passes the SPEC check gate and the L1 from it equals the L1 of the IR. All 4 golden blocks show no transaction difference between regenerated and original RTL in R6 (within the SPEC fix repetition limit).
- Deliberately removing one requirement from the SPEC, R6 finds the difference, Arbiter judges it SPEC omission and SpecWriter restores it.
- Originals with `generate if`/`generate for` (including another configuration of the golden `axis_adapter` original) and test originals with inout at the Block Top boundary (push-pull and open drain each) pass R1 and equal the original in R4.
- A test Verilog/SV mixed original (parameter and localparam in `.vh` header, macro only `.v`, `` `ifdef``, package constants and enum, Verilog using SV reserved words as names, non-ANSI ports, `always @(...)`, `defparam`) passes R1 in two define combinations and equals the original in R4. All 4 golden blocks are Verilog originals, so the first criterion also checks the Verilog path.
- Fake agent tests confirm step transitions, stop at R2 and continue, rejection list, R4 mismatch to Repair, R6 difference to SpecWriter.

### Progress (2026-10-16)

| Task | State | Location |
| --- | --- | --- |
| 1. R1 extractor | done | `pipeline/importer/sources.py` (file list, headers, compilation unit, macros, original text), `extract.py` (L1/L0 draft, rejections, review), `r1.py` (CLI, result files) |
| 2. R2 requests and answers | done | `pipeline/importer/r2.py` |
| 3. inout | done (except pysim) | schema `block_tristate`, `model.py`, Validator V2/V5/V8/V11, Emitter, pad model of `tb/gen.py` |
| 4. Porter task | done | `pipeline/agents/porter.py`, tool `pl.py porteq` |
| 5. R4 | done | `pipeline/importer/r4.py`, `cycle_trace`/`fixed` of `diffsim` |
| 6. R5 | done | `pipeline/importer/spec_tables.py`, `pipeline/agents/spec_writer.py`, tool `pl.py spec_gate` |
| 7. R6 | done | `pipeline/importer/r6.py`, `arbiter.make_r6_task`, `sim_fn` of `minimize_diff` |
| 8. runner | done | `pipeline/scheduler/port.py` (`start`, `answer`, `resume`, `status`) |
| 9. documents | done | `ir_guide.md`, design document (role, block kinds, v1 exclusions), SPEC template, role settings (`porter`, `spec_writer`, `porter_fix`, `spec_revise`) |

```bash
python3 -m pipeline.scheduler.port start <files...> --top <module> [-f files.f] [-D N=V] [-G N=V] --run-dir <dir>
python3 -m pipeline.scheduler.port answer --run-dir <dir> freq.sys=100 proto.<module>.<bundle>=valid_ready review.1=ok ...
python3 -m pipeline.scheduler.port resume --run-dir <dir> [--until r4|r5|r6]
```

Decided during implementation:
- **Verilog keywords.** Verilog files are first read as is (SV grammar) and wrapped with 1364-2005 keywords only on error, because when wrapped Verilator rejects SV system tasks like `$error`. Wrapped files are recorded in `wrapped` of `import.json` and the original simulation of R4/R6 wraps the same way.
- **Finding reset.** Synchronous reset is looked for not only as the first statement `if (rst) constant else ...` of an always block but also the last statement `if (rst) constant` (the Verilog practice of overriding at the end, all of verilog-axis). If the same reset port is used both synchronously and asynchronously, merge to the more used and leave a review item (`axis_async_fifo`: only reset synchronizer flops asynchronous).
- **Submodule parameter defaults.** The values elaborated at the instance (fixed configuration) are the defaults. They match the expanded `generate` structure, and module level R4 can give the same values to the original. Instance assignment uses the original expression (parent parameter); values set by genvar or `defparam` are written as numbers.
- **What R1 additionally rejects.** Clocks made inside the block, internal signals connected to submodule resets (except the reset synchronizer pattern below), falling edge clocks (from P12 moved as falling edge domains), instance arrays. At first combinational modules and domains without reset were also rejected, but the additional work below made them portable.
- **Original text.** pyslang positions are in bytes, so original text is sliced by bytes (differs from string indices with Korean comments).
- **R4 comparison range.** data of bundles driven by the DUT is compared only in cycles with valid=1 (all with `strict`). Differences only within the reset window and 4 cycles after release pass as `reset_only` with a review item. R4 mismatches go to a Porter fix task (`prev.ir.json` and first difference) instead of Repair; Porter sees only the original without a SPEC, so the existing Repair task (based on SPEC and failure report) does not fit.
- **inout pad model.** The harness uses as top a wrapper replacing inout port P with three ports `P_pad_o`, `P_pad_oe` (outside device), `P_pad_val` (pad value). The outside device drives weakly, so if the DUT drives the DUT value wins, and each pad has a pull-up (confirmed with Verilator strength resolution). So simultaneous drive conflicts are not counted separately. Submodules with split ports are wrapped with a wrapper merging the ported IR back to inout and compared per module with the original.
- **`i` of `tristate`** is seen as a signal of `domain` (practice of the original using pad input as synchronous input). pysim does not execute `tristate`. `tristate` exists only in Block Top (SV) so it is unrelated to the translator check of Python fragment modules.
- **In the R5 round trip comparison** role (the top of ported IR may be role module) and parameter allowed ranges (filled by SpecWriter) are excluded.
- **R6 judgment** is a new Arbiter task (`spec_gap` / `regen_defect`); Verifier tests of the regeneration run are also run on the original RTL and failures are passed to the same judgment.
- Wrapper module names are `<module>_ref_top`, `<module>_pad_top` (Verilator rewrites `__`). If original port names are SV reserved words, the wrapper connects them with escaped identifiers.
- **Remaining.** Falling edge clocks, detecting pad simultaneous drive conflicts (needs a 4-state simulator) and pysim execution of `tristate` were held (user decision 2026-10-16). All three were implemented in P12 (conflict detection without a 4-state simulator).

**Additional work: removing restrictions (user decision 2026-10-16, implemented the same day).**

| Item | Method | Location |
| --- | --- | --- |
| combinational modules without clock | allow `domains: []` modules. Their null domain inputs are not asynchronous but the domain the parent sets (V8). In the parent, output nets inherit the domain of the connected input nets (V8 fixed point) and the connection domain check (V10) does not look at these pins. R1 sees combinational submodules as combinational paths when computing parent port domains. Module level R4 compares with a harness view (`comb_view`) with one virtual clock (`tb_comb_clk`, no reset) and a wrapper while changing inputs | `validator/structure.py`, `importer/extract.py`, `tb/gen.py`, `importer/r4.py` |
| domains without reset | the `reset` of a domain may be omitted (schema). Register reset values and `fsm` forbidden, connecting a child domain with reset to a parent domain without reset forbidden (V2, V7), synchronizer cells whose receiver has no reset warned. Emitter emits no reset branch and ties cell reset to 1. Round trip of harness, pysim, translator check, SPEC section 2 ("none") | schema, `model.py` (`reset_of`), Validator, Emitter, SDC, `tb/gen.py`, `tb/lib.py`, `pysim.py`, `pyequiv_tb.py`, `spec/l1.py`, `spec_tables.py` |
| reset synchronizer in top | R1 finds blocks in top that are asynchronously reset by an input port reset and whose non-reset branch reads only own registers and constants (shift chain), and if the output (or a wire passing it) is used only as submodule reset, moves it as a `reset.synchronize` domain. Review item if not 2 stages. Rejected if in a non-top module | `importer/extract.py` |
| `defparam` of instances inside generate arrays | R1 makes a copy for original simulation (`r1/sim_src/`): removes `defparam` and turns the target instance parameter into a conditional expression choosing the elaborated value per array element. R4, R6, `porteq` use the copy. Not used for IR extraction | `importer/simcopy.py` |
| inout Block Top in the ordinary pipeline | harness settings and signal widths read inout converted to pad model ports, and E2 and differential simulation use the pad wrapper (`pad_top`) as top. Traces only wrapper ports. Pad port guidance in Verifier task, `tristate` and submodule port splitting rules in Architect task. Now inout blocks can also run R6 | `tb/gen.py`, `scheduler/run.py`, `agents/verifier.py`, `agents/architect.py` |

Result: test originals `tests/fixtures/port/comb` (combinational module + pipeline without reset) and `rsync` (2-stage reset synchronizer of top) pass R1, Validator and R4 `equal`, and R4 catches wrongly changed combinational logic. `defparam` inside generate arrays was put back into the mixed original and both define combinations are R4 `equal`. The inout Block Top (`od_top`) was run with cocotb tests and `run_diffsim` with the generated harness and pad wrapper.

Result (2026-10-16, without agents):
- **R1:** L1 extracted from the originals of the 4 golden blocks equals the L1 of the golden IR hand ported in P1. Differences are only frequencies and domain relations filled in R2, the removed unused `PAUSE_ENABLE`, and width expressions kept as original (`$clog2(DEPTH)`). The upsize configuration of the `axis_adapter` original (8 → 32 bit, another `generate` branch) also passes R1 and V1~V3.
- **R4:** putting golden IR in place of ported IR, `axis_adapter` and `axis_cobs_decode` are equal cycle by cycle, `uart` differs only in the reset window (initial `txd`). `axis_async_fifo` differs in `m_status_depth` in mid-run reset mode, because of P1 workarounds 7, 8 (changed reset synchronizer flops); transaction order is the same.
- **Test originals:** the Verilog/SV mixed original (`tests/fixtures/port/mixed`) has hand ported IR R4 `equal` in both define combinations. Putting the IR of the other combination is judged different. The inout original (`tests/fixtures/port/inout`) is R4 `equal` for both push-pull (driven from a submodule) and open-drain (driven from top). Deliberately wrong IR is caught in R4.
- **R6:** putting golden IR in place of regenerated IR they are the same; changing it wrongly, the difference is found, stimuli reduced and input for Arbiter made.
- **Runner:** with fake agents confirmed start → wait at R2 → answer → Porter (first try wrong → R4 difference → fix) → SpecWriter → R6 (first difference → spec_gap → SPEC fix → second equal) → bundle.
- Tests: 17 of `tests/test_port.py`, 8 of `tests/sim/test_port_sim.py`.
- **Not yet done:** completion criteria 1~3 remaking the 4 golden blocks with real agents, and R4 check of the upsize configuration. The ordinary pipeline runs once more per block, so cost is large.

### Real agent run (2026-10-17, `axis_cobs_decode`)

Claude Code CLI, all roles `claude-haiku-5-5`, effort medium (`config/roles.port-haiku.json`, `experiments/p0/local/agents.claude-haiku.json`). Decided to proceed block by block and started with `axis_cobs_decode`. R2 answers (frequency 100 MHz, both bundles valid_ready, review items ok), Design-lead decisions during R6 regeneration ("Architect restructure" each time) and budget (60 → 120 → 160 runs) were set by the user.

| Step | Result |
| --- | --- |
| R1, R2 | passed |
| R3, R4 | equal to original cycle by cycle with 2 Porter runs (first try then 1 fix). Ported IR passes original testbench 16/16 |
| R5 | SpecWriter wrote SPEC v0 and passed the gate (1 run) |
| R6 | stopped at round 4 (SPEC v3) regeneration waiting for a Design-lead decision. Did not become equal to the original (continued in "Real agent run after reinforcement" below and became equal at round 5) |

| R6 round | SPEC | Regeneration | Comparison with original | Verdict |
| --- | --- | --- | --- | --- |
| 0 | v0 | module boundary conflict → restructure → failed by Repair oscillation | 2 sets of Verifier tests also fail on the original (timing of `tlast` end item, change of `s_axis_tready` after an empty cycle, end flag after code 255) | spec_gap |
| 1 | v1 | contract conflict → restructure → passed (one submodule) | 644 outputs and timing the same. Only `tdata` of error outputs with no held bytes differs (original 133, regenerated 0) | spec_gap |
| 2 | v2 | Repair failure and oscillation after restructure | Verifier read the `tlast` error of a byte at a code position differently from the original | spec_gap |
| 3 | v3 | waiting for decision due to contract conflict between two submodules (1 cycle late, `s_axis_tready`) | – | (stopped) |

Of 147 agent runs, R3~R5 took 3, R6 judgment and SPEC fixes 6, and the remaining about 138 were ordinary pipeline regeneration.

Judgment:
- **R6 works as intended.** It found where the SPEC differed from the original every round, and SpecWriter took that and fixed the SPEC. From v1 the behavior and timing of the normal path equal the original.
- **Cost came mostly from Architect splitting in regeneration.** Every time Architect split the small block into two submodules, the contract between modules (meaning of the stream, register stage count) went wrong and needed a human decision and restructure (4 of 4 times). Round 1 with one submodule passed.
- **Haiku's SPEC was weak on error paths.** The normal path was right in v1, but details of frames ending in error showed up one at a time per round.

Fixed during the run:
- **Runner resume.** If R6 regeneration stops waiting for a decision (`waiting_approval`), on a limit (`paused_quota`) or over budget, it is not seen as failure but kept as `waiting_regen` and `resume` continues the same regeneration run. If it stopped right before judgment, regeneration is not rerun.
- **Regeneration failure also to judgment.** Even if regeneration fails, if the run's Verifier tests fail on the original it is evidence the SPEC reads differently from the original, so pass to Arbiter judgment.
- Bug of `approve list` stopping on bundled (list of list) requirements; `porteq` length made equal to R4 (1500 cycles).

Reinforcement decided from this result (user decision 2026-10-17, implemented the same day. Round 4 not run):

| Reinforcement | Method | Location |
| --- | --- | --- |
| 1. block splitting in R6 regeneration | the R6 regeneration run receives the number of original modules (excluding top, at least 1) as the submodule count limit (`max_modules`). The limit rule goes into the Architect task and the gate rejects excess. The limit stays in run state and applies to restructure and resume too. If the original is one module, regeneration is also one submodule | `scheduler/port.py` (`_regen`), `scheduler/run.py`, `agents/architect.py` |
| 2. contracts between modules | Architect writes a contract in `out/contracts.json` for each connection between submodules: `carries` (meaning of carried value per field, when end marks and error flags are 1) and `timing` (how many cycles after Block Top input, combinational path of ready, held count). The gate rejects missing or empty contracts. The scheduler gives them to Authors (`contracts.json`) and Repair (`contracts` of `block.json`) of modules on both sides, and the restructure task takes the current contracts and rewrites them. Until now Author never saw sibling contracts and interpreted boundaries separately from the SPEC alone | `agents/architect.py`, `agents/author.py`, `agents/repair.py`, `scheduler/run.py` |
| 3. SpecWriter confirms on the original | put the original bundle (`ref/`) in the SpecWriter work directory and give the tool `pl.py refsim`. Feed chosen input transactions (optionally per cycle valid, ready, standalone inputs) into the original RTL and get output transactions and cycles (from 0 after reset release). The task makes error inputs of section 7 and expected outputs of corner scenarios of section 8 be written with values obtained from the original by `refsim`, and in R6 fixes run more cases similar to the judged one to confirm whether it is a rule. Chosen over the first proposal (R4 random stimulus results as input) because desired error cases can be fed directly | `agents/pl.py` (`refsim`), `agents/spec_writer.py`, `scheduler/port.py` |

Check: feeding the round 1 case (`tlast` at a non-code position) into the original with `refsim` shows the original emitting the previous byte (133) as data of the error output. This case and the R6 runner paths (continuing after regeneration stopped waiting for a decision, regeneration failed but Verifier tests fail on the original so passing to judgment), Architect contracts and limit gate were added as tests. The reinforced flow was not run again with real agents.

### Real agent run after reinforcement (2026-10-17~18, continuing `axis_cobs_decode`)

R6 continued in the same run directory. All roles changed to `claude-haiku-5-5` effort high (`config/roles.port-haiku-high.json`, `experiments/p0/local/agents.claude-haiku-high.json`, budget 220 runs). The SPEC fix limit (3 → 4 → 5) and round progress were set by the user.

| R6 round | SPEC | Regeneration | Comparison with original | Verdict |
| --- | --- | --- | --- | --- |
| 3 (continued) | v3 | put submodule limit 1 into run state and restructured → merged into one submodule → Repair oscillation of both candidates | Verifier tests fail on the original: SPEC says "reset does not change R", the opposite of the original; error output after a code position byte | spec_gap (stopped at limit 3) |
| 4 | v4 (first use of `refsim`) | one submodule, both candidates oscillate after 2 Repairs | reset and R rules right, but tests expect 0 data for the `tdata=0, tlast=1, tuser=1` output of the original (same place as rounds 3 and 4) | spec_gap |
| 5 | v5 (failed test stimuli fed back into the original) | passed without Repair, no difference in candidate differential simulation | both Verifier test sets pass on the original. 644 outputs, first output cycle 69, latency difference 0, equal | – (`done / pass`) |

193 agent runs in total (29 in continued round 3, 11 in round 4, 6 in round 5).

Judgment:
- **It finished once SpecWriter received the stimuli of failed tests as is.** The judge and SpecWriter had received only messages like "differs at cycle 21" and could not know which input produced that output, and even with `refsim` did not feed the same case into the original. v5 ran these stimuli and found the rule that when an error arises with waiting 0 bytes, the 0 bytes become one error output `tdata=0, tlast=1, tuser=1` (EX-14), and also fixed output delivery in the reset cycle (FR-RST-03/04).
- **The submodule limit was effective.** From round 4 there were no module boundary conflicts or human decisions. The remaining failure (Repair oscillation) arose because Verifier and Author read differently when the SPEC differed from the original, and disappeared once the SPEC was right.
- Haiku high takes around 10 minutes per agent run, much slower than medium.

Fixed this time:
- **Continuing with a raised fix limit.** Continuing a run stopped after a spec_gap verdict before fixing the SPEC (limit, SpecWriter failure) first fixes the SPEC with that verdict before remaking. Before it remade with the unfixed SPEC (`scheduler/port.py` `_revise_spec`).
- **Recording test stimuli.** The harness leaves per test the applied stimuli (accepted input transactions, per cycle valid/ready/standalone input, per domain reset) in `refsim` format in the result file (`stimulus`). valid of transfers discarded by reset and not accepted is changed to 0 (`tb/lib.py`).
- **Reset during `refsim`.** Stimuli may include `reset` (per domain cycle values), and recorded valid is emitted in reset cycles too (`agents/pl.py`, `valid_in_reset` of `tb/diffsim.py`). Refeeding the records of 26 round 5 Verifier tests with `refsim` reproduces all outputs the original gave in those tests.
- **Passing stimuli to SPEC fixing.** `verifier_on_ref` leaves a stimulus file for each test failed on the original, and the SpecWriter fix task receives them as `r6_stim/` to run with `refsim` (`importer/r6.py`, `agents/spec_writer.py`).

---

## P12. Extending v1 exclusions (user instruction 2026-10-19, implemented the same day)

By user decision, five of the held or excluded items except VC SpyGlass (E3) were implemented. generate, tristate buses between submodules and intentional latches are outside this scope.

| Item | Method | Location |
| --- | --- | --- |
| Falling edge domains | use `edge: neg` of the schema end to end. V2: division relations (`div` > 1), synchronizer cells and `reset.synchronize` only on rising edge domains, `domain_map` links domains of the same edge. The harness and differential simulation change that domain's inputs and read samples at rising edges (setting `neg_edge`). The design model executor advances that domain at falling edge times (`falling` of `schedule`). R1 moves `negedge clk` as a falling edge domain (`<clock>_neg`) and ties domains of the same clock port with `sync_to` div 1. Optional column "clock edge" in SPEC section 2 | `validator/checks.py`, `tb/gen.py`, `tb/lib.py`, `tb/diffsim.py`, `ir/pysim.py`, `verify/pyequiv_tb.py`, `importer/extract.py`, `spec/l1.py`, `importer/spec_tables.py`, SPEC template |
| Pad simultaneous drive conflict | the harness pad checker fails T2 if in samples where the outside device drives (`P_pad_oe=1`) the pad value differs from the outside value. Outside drive is weak, so on conflict the block value shows, caught without the 4-state simulator that was the reason for holding | `tb/lib.py` (`PadChecker`), `tb/gen.py` (`pads`) |
| `tristate` in the executor | execute the `tristate` of the top module with the same pad model ports as the harness (`P_pad_o`, `P_pad_oe` → `P_pad_val`). Per bit block drive > outside drive > pull-up. The translator check wraps inout top with a pad wrapper and compares with RTL | `ir/pysim.py`, `verify/pyequiv.py` |
| function/task | emit IR `functions` (module role only) as automatic function/task. Body reads and writes only arguments, local variables (`vars`), constants, previously defined functions (module signals as arguments). Only blocking, no timing control or recursion (V4). task called only from `comb`, and signals passed as output arguments are writes of that fragment (V4 reads/writes, V6 latch, combinational path). In Python fragments written as `return e`, `f(a)` in expressions, `comb` statement `t(a, out)`, and the executor runs them with the same meaning. Repair can fix them | schema, `ir/model.py`, `validator/`, `emitter/sv.py`, `ir/pyfrag.py`, `ir/pysim.py`, `patch/apply.py` |
| SVA | Emitter wraps IR `assertions` (assert, assume, cover; module role only) with domain edge and `disable iff` and `` `ifndef SYNTHESIS ``. Reset is moved to a `<domain>_sva_rst` wire (using an asynchronous reset port directly warns SYNCASYNCNET). On failure emits a `[SVA] FAIL` line instead of `$stop`. E2 builds only RTL with SVA with `--assert`, reads failures from the log and reports them as that test's result. assert failures go to Repair (node `assertions/<id>`), assume failures to Verifier. V2/V4/V8 check read lists, assignment ban, same clock group | schema, `emitter/sv.py`, `validator/`, `verify/run.py`, `classifier/classify.py`, `scheduler/run.py` |

Decided during implementation:
- **SVA failure reporting.** The default behavior (`$error` → `$stop`) ended the simulation and made all remaining tests fail (confirmed by experiment). So the failure line is printed with `$display`, `$fflush` keeps order with the cocotb log, and the test is identified by the `running <test>` before the line.
- **`--assert` only on RTL with SVA**, so that checks such as `unique case` of the original RTL are not newly turned on.
- **`cover` is only emitted.** Verilator has no action block for it so results are not read.
- **Input time of the translator check.** Half period 2h ns (h odd) so all edges fall on even ns, and inputs change h ns after the base clock falling edge (odd ns). Even with falling edge domains input changes coincide with no edge.
- **The clock edge column of SPEC tables** is emitted only when there are falling edge domains (tables same as previous SPECs).
- **The pad checker applies only to Verifier tests.** R4/R6 differential simulation only compares pad values as outputs and does not fail on conflicts.

Verification (without agents):
- Falling edge: test original `tests/fixtures/negedge/ne.v` passes R1 and hand ported IR is R4 `equal`. An IR moving the falling edge stage to rising edge is `differ`. The generated harness test passes and fails if falling edge handling is removed from the harness. The Python version translator check passes and catches changing the RTL falling edge stage to rising edge.
- Pad: Python version translator check of `pp_top`, `od_top` passes and catches changed pad drive. On `pp_top` with outside 0 and block 1 a conflict is reported. The existing `od_top` harness test still passes (no false positive).
- function/task and SVA: test module `tests/fixtures/v1ext/fn_mod` (SV, Python versions) passes Validator and lint and the translator check (changing the function body is caught). A test keeping assumptions is clean and only the violating test gets the assume failure. Making the task body wrong, both tests get `assertions/p_z` failures and the Classifier points to module and node and sends to Repair.
- Tests: 24 of `tests/test_v1_ext.py`, 8 of `tests/sim/test_v1_ext_sim.py`.

**Not yet done.** Not confirmed with real agent runs. Whether Author writes `functions`, `assertions` and how a Verifier receiving assume failures judges will be seen in the next real run.

### Single reset style (user instruction 2026-10-21)

In porting `axis_async_fifo`, R6 did not converge after 5 SPEC fixes. The cause was an original with only reset synchronizer flops asynchronous and the rest synchronous. IR moved it as a synchronous domain plus bypass logic, and behavior right after reset differed with the phase of two clocks and could not be fixed by SPEC sentences. So the reset of one design was limited to one style.

| Item | Method | Location |
| --- | --- | --- |
| Rule | domains within a module, and parent and child domains linked by `domain_map`, must have the same `reset.async` (V2). `reset.synchronize` counts as asynchronous | `validator/checks.py`, `ir/model.py` (`reset_async`) |
| Additional reset | `reset.extra` is a synchronous reset, so only in synchronous designs (schema). Soft reset of asynchronous designs is a condition in the `seq` body. R1 also does not raise soft reset of asynchronous reset blocks as additional reset | schema, `importer/extract.py` |
| Standard cells | `ASYNC_RST` parameter (default 1) on `sync_2ff`, `sync_pulse`, `cdc_fifo`. For synchronous reset designs the Emitter gives `ASYNC_RST(1'b0)` and the executor applies cell reset at edges | `emitter/stubs/`, `emitter/sv.py`, `ir/pysim.py` |
| R1 | reject originals with mixed reset styles (within or between modules) as `mixed_reset`. Before they were merged to the more used and reported as review item | `importer/extract.py` |
| Documents and guides | ARCHITECTURE section 5 "reset style", SPEC template section 2, `ir_guide.md`, Architect and Porter guides | |

Decisions:
- **Additional reset only in synchronous designs** (user decision). The soft reset of the test Block Top `mc_top` (asynchronous design) became an input port and behavior, and additional reset tests use the same fixture changed to a synchronous design.
- **The `axis_async_fifo` original was made fully synchronous** (user decision). Removed `posedge rst` of the two reset synchronizer flop blocks. Also the synchronizer stages 2 and 3 without reset (`s_rst_sync2/3`, `m_rst_sync2/3`) got 1 on their domain reset (user decision). The standard cell is always 0 on receiver reset, so synchronizer flops without reset could not be moved equally into IR. Confirmed that adding this stage 2/3 reset makes Porter's IR R4 `reset_only`. Since reset continues for 2 cycles of its own clock after release, behavior right after reset is set by its own domain cycles, not the phase of the other clock.

Verification:
- The fixed original and the hand ported golden IR both pass the original testbench 20/20.
- Reverting cells to asynchronous gave the same R4 first difference. So the cause of the difference was seen as synchronizer flops without reset, not cells.
- Tests: `tests/test_multiclock.py` (single style, additional reset of synchronous design, cell `ASYNC_RST`, cell synchronous reset in executor), `tests/test_port.py` (`mixed_reset` rejection). All tests pass (298 excluding simulation, 103 simulation).
- Porting rerun (`port-axis_async_fifo-20261021b`, Claude Code Haiku 5.5 effort high, 77 agent runs): R3 Porter passed first try, R4 `reset_only` (first difference m cycle 183, within reset window). With the previous original R4 was `differ`. R6 rounds 0\~5 all ended `spec_gap`, again `R6_SPEC_GAP`. Each round's verdict was not that the regenerated design violated the SPEC but that SPEC sentences differed from the original. Remaining requirements are behavior right after reset: reset propagation latency cycles (EX-02, EX-05), standalone `m_rst` (EX-07), appearance condition and value of the end item after s_rst (EX-06, EX-08). The cause seems to be SpecWriter writing these values by estimation instead of measuring with original refsim. Unifying reset style improved R4 but R6 convergence needs more SpecWriter reinforcement.

#### Multi-clock reset as a usage condition (user decision 2026-10-22)

Looking at the failure again, the SPEC of the last two rounds matched the original. Running SC-07, SC-10 with refsim matched the SPEC expectation. The causes of failure were not the SPEC but the three below.
- **Harness:** `start()` released s domain reset first and waited for the m edge, so `send(idle=N)` after `start` went out at cycle N+1 only in the s domain. Tests written in SPEC cycles failed on the original.
- **SPEC range:** it tried to fix exact values for cycles varying with two clock phases (e.g. the 1 ns, 2 ns boundary of TR-06) and for one-sided reset behavior.
- **R6 comparison:** random reset applied separately per domain made the surviving items at reset differ with the delay between clocks.

| Item | Method | Location |
| --- | --- | --- |
| Harness start | defer reset release and sample start until after `start()`. `idle=N` right after `start` is cycle N in all domains | `tb/lib.py`, `tb_guide.md` |
| Property samples | include reset ports of all domains (properties looking at two resets together) | `tb/lib.py` |
| R6 joint reset | with two or more reset domains, reset all domains over the same time window (4\~8 cycles of the slowest clock). Compare only outputs after the last reset. Input order from the start per reset. If the front is the same and the side receiving more emitted more, ignore the end count difference. The reducer deletes the joint reset wholesale | `tb/diffsim.py` (`joint_reset`), `importer/r6.py` (`plan_opts`), `scheduler/run.py` (`minimize_diff`) |
| SpecWriter | for multiple clocks, write reset as a usage condition ("together, at least 4 cycles of the slowest clock, one-sided reset undefined") and cycles depending on two clock phases as ranges and "implementation dependent (not verified)" | `agents/spec_writer.py` |
| Usage limit | treat "disabled Claude subscription access" as a limit and stop (recorded as failure and lost one round) | `agents/task.py` |

Result (`port-axis_async_fifo-20261022`, R1\~R4 continued from `20261021b`, Claude Code Haiku 5.5 effort medium, 62 agent runs):
- Rounds 0, 1: regeneration passed, comparison `differ` due to accepted input count difference. Looking again with the fixed comparison, both rounds were equal in all 4 seeds. The remaining difference was that the original emits `s_status_depth` as 2046, 2047 (negative wrap) right after reset while the SPEC set 0\~1024.
- Round 2: regeneration failed because a Verifier test did not find another domain's reset port in the samples (`KeyError: 's_rst'`). Verdict spec_gap (FR-STAT-01).
- Round 3: agents did not run due to subscription access block, deleted and rerun.
- **Round 3 (SPEC v3): regeneration passed, equal to the original in all 4 seeds, both Verifier tests pass on the original. R6 passed.** First output cycle and output count also equal (1926, latency difference 0).
- 2 human approvals (expected value changes): relaxed TR-01 latency lower bound, fixed sc03_full wait time.
- Tests: `tests/test_port.py` (joint reset plan, event bundles, comparison after last reset, end count difference). 303 excluding simulation and 103 simulation tests pass (after the end count difference and input order restart, the 33 related simulation tests were rerun).

### Checking that failure lessons are applied and running remaining items (user instruction 2026-10-22\~23)

Proceeded with remaining items except DV/PI Seat model selection and checked whether lessons from past failures (Architecture and SPEC writing requirements etc.) are in the harness. Missing ones were added as below.

| Lesson | Applied | Location |
| --- | --- | --- |
| no task or PLI in synthesis RTL (in-house rule, user confirmed) | V4: `task` is an error. System functions/PLI other than synthesizable constant system functions (`SYNTH_SYSFUNCS` such as `$clog2`, `$bits`, `$signed`) are errors in blocks, FSM conditions and function bodies. SVA excluded as it is inside `ifndef SYNTHESIS`. Porter expands tasks into comb or functions and does not move `$display`. The task feature of P12 is replaced by this rule | `validator/checks.py`, `agents/porter.py`, `ir_guide.md`, fixtures `fn_mod`, `fn.v` |
| RTL coding rules and terms in one place | `docs/rtl_coding_rules.md` pairing each rule with where it is enforced (Validator rules, Emitter, guides), `docs/glossary.md` with about 110 terms | `docs/` |
| synchronous reset is "from the next cycle" | SPEC check warning `RESET_SAME_CYCLE` (a synchronous reset sentence with only "while rst=1" and no next cycle or clock). Fixed two places of golden SPECs (ADP-E01, COBS-E01) | `spec/check.py`, SPEC template |
| multi-clock reset is a usage condition | SPEC check warning `MULTI_RESET_USAGE` (two or more reset domains but no usage condition sentence applying them together) | `spec/check.py`, template, ARCHITECTURE R6 |
| ranges and "implementation dependent" | units and ranges of status outputs; phase dependent values as ranges and "implementation dependent (not verified)". Verifier does not check such values and checks ranges as ranges | template, `agents/verifier.py`, `tb_guide.md` |
| test defects a human approved | "common mistakes" of `tb_guide.md`: count checks after fixed cycles, repeated `set_ready`, range value as one value, same cycle output of synchronous reset, frame being sent after reset, cycle numbers of other domains (e.g. waiting clocks), checking same cycle rules with the previous cycle value | `tb_guide.md` |
| measure cycles with refsim and write them | refsim also outputs value changes of standalone outputs (`singles`). Explanation that numbers match stimulus arrays | `agents/pl.py`, `agents/spec_writer.py` |
| original branches removed by fixed parameters | R1 records removed parameters (`removed_params`) and gives their fixed values to the reference build (`PAUSE_ENABLE` below) | `importer/extract.py`, `importer/r1.py`, `importer/r4.py` (`ref_params`) |
| `$clog2` parameter expressions | treat `$clog2` symbolically in constant expressions of Python fragments | `ir/pyfrag.py` |
| DV handshake sampling | sample handshake before the edge, wait for condition, SVA with `--assert` and `$display` (no stop) and negative checks | `department/guidance/dv.tb.md`, `dv.checker.md` |

Defects found and fixed in this process:
- **Wrong reference due to removing `PAUSE_ENABLE`.** R1 chose the branch with fixed parameter `PAUSE_ENABLE=1` and removed the parameter, but the R4/R6 reference build built the original with default 0. So the previously passed `axis_async_fifo` R6 (commit 7e8f5fa) compared with an original with pause off. After fixing with `removed_params`, R4 caught the `m_pause_ack` difference.
- **Pause synchronizer flops without reset in the original.** With the fixed reference R4 was `differ` on `s_pause_ack`. Added synchronous reset 0 to the pause synchronizer flops of the original RTL (`s_pause_req_sync1`, `s_pause_ack_sync2/3` by s_rst; `s_pause_req_sync2/3`, `s_pause_ack_sync1` by m_rst) (user decision). Original testbench 20/20 passes.
- **Harness start order.** Deferred reset release to `_release()` so `idle=N` is cycle N in all domains.
- **diffsim:** outputs in the first reset window (before `INIT_RESET`) not recorded (2 `regen_defect` misjudgments from valid at cycle 0 of regeneration). With multiple reset domains, apply end count allowance to steady mode too (ready latency after the first reset is also undetermined), and also skip items the side receiving more emitted consecutively in one place in the middle (at most the accepted input difference) (broke at positions with different input order in the quiet window before the probe). Transactions being sent at probe switch are held until accepted (valid not dropped before acceptance).
- **SPEC gate:** applying the V2 rule "inout must be handled by one tristate block" to an L1 without blocks (made from SPEC tables) made inout blocks always fail. Removed this rule from the gate (`od_top`).
- **`pl.py model`:** for blocks without input bundles (only standalone ports, only inout pads), exception choosing from an empty list. Fixed to check only Model creation and put the `harness/` imported by tests on the path (`fn_top`, `od_top`).

Real agent runs (Claude Code Haiku 5.5 effort medium):

| Run | Result | Note |
| --- | --- | --- |
| `port-axis_adapter-upsize-20261022` | R4 `equal` (Porter first try) | upsize configuration |
| `port-ne_top-20261022` (falling edge) | R6 passed (round 4, 92 agents) | 2 human approvals |
| `port-od_top-20261022` (open-drain pad) | R6 passed (round 0, 13) | after SPEC gate and `pl.py model` fixes |
| `port-fn_top-20261022` (function) | R6 passed (round 0, 14) | after `pl.py model` fix |
| `port-axis_async_fifo-20261022c` | R6 passed (round 5, 139) | 4 human approvals (2 were of the discarded first round 5). Below |
| `port-axis_adapter-deltest-20261022`, `deltest2` | deletion not caught | below |

- **`axis_async_fifo`:** rounds 2, 3 failed by writing the first cycle `s_axis_tready` becomes 1 after reset as an exact value, and at round 4 (SPEC v4) it became a range (cycles 2\~4, implementation dependent). But the comparison defects (the two diffsim ones above) gave `differ` for round 4, so SpecWriter narrowed it to "cycle 4" again in v5 and round 5 failed and hit the fix limit. After fixing the comparison, reverted to round 4 (round 5 results kept as `.abandoned`) and judged again: regeneration equals the original, and what remained was a real SPEC gap where the original emits `s_status_depth=2046` in the reset window. With the new v5 (status of reset window indices 1\~2 is 0\~2047, implementation dependent) round 5 equals the original and both Verifier tests pass on the original. The imported IR passes the original testbench 20/20.
- **Deletion test:** checked whether R6 catches a removed SPEC requirement. In the first (FR-DATA-03 alone) the SC-02 table determined the same behavior so it remained; in the second FR-DATA-03 (bytes with tkeep=0 keep input values) plus the corresponding values of EX-02 and SC-02 were removed. The regenerated design was still equal to the original, because the simplest shifter implementation does not mask, so the same behavior as the original came out by default. R6 catches only behavior where the design can differ from the original without the removed requirement. To test detection, remove unguessable behavior such as cycle counts, conditional values or priorities.
- **CRC DV gap (P8 pending item):** SVA (bind: hold, state, reset, 16-bit rollover cover) and rollover 0xFFFF→0→1, stall and mid-reset tests in `experiments/p8/crc_dv/`. Passed. SPEC decisions (user, recommended): CRC-E03 does not finish a frame reset midway (does not emit remaining bytes and CRC; the receiver handles it), CRC-E04 the first frame after reset follows CRC-01\~12, CRC-E01 in one sentence "from the cycle after seeing rst=1" (REQ_MULTI, RESET_SAME_CYCLE warnings resolved), Q-01 fixed as upper byte first and put out of scope. It is the behavior of frozen RTL (674c) so RTL is unchanged; added the `first_frame_after_mid_reset` test (reset after 3 bytes of a broken frame, the next "123456789" ends exactly with `29 B1` and `stat_frames=1`), 3/3 pass, 0 SVA failures. The only remaining SPEC warning is the existing REQ_MULTI of CRC-T01.
- **Reset sampling assumption of golden block Verifier checkers:** looked again and found nowhere assuming it.

Tests: 309 excluding simulation (3 skipped), 103 simulation pass.

---

## 3. Cross-cutting concerns

| Item | Policy |
| --- | --- |
| Tests | keep IR → RTL → existing TB pass of the 3 golden blocks as CI regression. Also SpyGlass pass of representative Emitter output in CI. |
| Reproducibility | record SPEC version, model settings, seeds, tool versions per run. Store all agent input and output artifacts. |
| Observation | record per module state transitions, repetition counts, token and time usage, license wait times. Keep headless agent output, transcript and work directory per run ID. |
| Traceability | link from requirement ID through checks, mismatch reports, feedback and approvals. |
| Security and isolation | enforce isolation by file system, repository permissions and scheduler input composition, not guidelines, and confirm by tests. |

## 4. Risks and responses

| Risk | Signal | Response |
| --- | --- | --- |
| insufficient structured output quality of coding agents | low pass rate in X1 | change runtime and model combination, reduce output unit, retry policy |
| insufficient schema expressiveness | high raw block share or many workarounds in P1 | adjust schema by the judgment rule or switch toward SV source |
| convergence toward weaker tests | frequent differences between Author candidates, stalled coverage | check Verifier isolation and strengthen the test reinforcement loop and human review |
| common misreading | functional bugs found by DV | strengthen example scenarios, more human review of reference models |
| Python fragment translation errors | translator check mismatch (`PY_EQUIV`) | stop as generator bug and fix translator and executor. Verdicts are always RTL simulation, so wrong RTL does not pass |
| common misreading of design and reference models | DV functional bugs only in Python candidates | check isolation of the two models being written by different agents, separate Author and Verifier model families |
| OpenRig incompatible with closed network | X3, X5, X6 fail | replace with own Seat runtime. Design principles of the department layer kept |
| EDA license bottleneck | E3 wait time grows | run E3 only after candidate selection (designed so). Adjust queue priority |
| delayed material | P0 material not received | P1 starts with existing block RTL and TBs only; SPEC conversion deferred to P3 |
