# ARCHITECTURE

> This document was copied from the original repository [chip-design-department](https://github.com/lee30806/chip-design-department). rtl-factory holds only the RTL generation pipeline and the original RTL → IR·SPEC conversion; the department layer (gateway, department, API, EDA wrappers), the P0 experiments and PROGRESS.md are in the original repository.

Oct 8, 2026 · @Seungjoon Lee

Architecture overview of the Chip Design Department. The system goes from SPEC to RTL Freeze.

This document is a map gathering two design documents in one place. Detailed decisions and their basis follow the originals.

- [Chip Design Department design](https://github.com/lee30806/chip-design-department/blob/main/docs/Chip%20Design%20Department%20%EC%84%A4%EA%B3%84.md): department layer, Seats, feedback, approval, infrastructure, Web UI
- [LLM-based RTL generation pipeline design](./docs/llm_rtl_pipeline_design.md): SPEC format, pipeline, IR schema, Validator, verification, porting test
- [RTL coding rules](./docs/rtl_coding_rules.md): rules generated RTL follows and which check enforces each
- [Glossary](./docs/glossary.md): terms used in documents and code

---

## 1. Core principles

| Principle | Content |
| --- | --- |
| Two layers | The department layer (persistent Seats) does planning, operation, conversation with people and independent verification. The execution layer (pipeline) generates and verifies RTL with a deterministic scheduler and short-lived agents. |
| IR is the only source | RTL is always emitted from IR. There is no reverse parsing of RTL back into IR. Hand-edited RTL disappears at the next emission, so every change goes into the pipeline input. |
| Structure by tools, behavior by LLM | Hierarchy, interfaces and state declarations are JSON. Behavior is fragments inside typed slots, and the fragment language is SV or Python (cycle level) per module. Python fragments are also kept in IR slots, so the source map is a single step SV line → (IR node, fragment line). Tools guarantee structure (ports, reset, drivers, domains) and errors are localized to one fragment. |
| Deterministic control flow | Order, branching, repetition limits and gates are decided by the scheduler. Agents do not exchange messages; they communicate only through artifacts. |
| Isolation of generation and verification | Author and Verifier cannot see or edit each other's artifacts, and models of different families are recommended. The same family is allowed, but the scheduler warns and leaves it in the review items. The DV Pod verifies separately without seeing the pipeline tests. |
| Based on coding agents | All LLM use is coding agent sessions. Seats are long sessions managed by OpenRig; pipeline agents are short headless sessions the scheduler starts per task. There is no code calling a model API directly. The default runtime is Claude Code. |
| Conversation through OpenRig | A person's conversation goes Web UI → gateway → OpenRig to each Seat. |
| Single change channel | Change requests from other Pods go through Design-lead in only one of four feedback forms. |
| Three human approvals | SPEC freeze, final approval, RTL Freeze. Gates during a run do not stop it; they are recorded as review items. |
| Closed network | Everything including the pipeline runs only on a closed network with local models (including vision models). |

## 2. System composition

```mermaid
flowchart TB
  Human([Person · Web UI])
  GW[Gateway<br/>Python · multi-user · approval records]

  subgraph DEPT[Department layer · OpenRig · long coding agent sessions]
    direction TB
    CL[Chip-lead]
    subgraph DP[Design Pod]
      DL[Design-lead]
      AE[Architecture Engineer]
      RE[RTL Engineer]
      SE[Sanity Engineer]
    end
    subgraph DVP[DV Pod]
      DVL[DV-lead · vPlan · TB · Checker/Assertion]
    end
    subgraph PIP[PI Pod]
      PIL[PI-lead · Synthesis · LEC · Power Intent · STA · SDC Lint]
    end
  end

  subgraph EXEC[Execution layer · RTL generation pipeline]
    SCH[Deterministic scheduler]
    AG[Architect · Author · Verifier · Repair · Arbiter<br/>porting: Porter · SpecWriter<br/>headless coding agent]
    TL[Validator · Emitter · Verify · Classifier]
  end

  INFRA[(Model serving · EDA execution environment · Git repository)]

  Human --> GW
  GW -- conversation · OpenRig messages --> DEPT
  GW -- approval · query --> SCH
  RE -- run submission --> SCH
  SCH -- state and results --> DEPT
  DL -- feedback --> SCH
  SCH --> AG & TL
  DVP -- change request --> DL
  PIP -- change request --> DL
  SCH -- approved RTL --> DVP & PIP
  EXEC --- INFRA
  DEPT --- INFRA
```

| Layer | Work | Agent lifetime | Control |
| --- | --- | --- | --- |
| Human interface (Web UI) | view state, talk with Seats, give work to leads, approve | — | per-role permissions of the gateway. Conversation is delivered to Seats via OpenRig |
| Department layer | planning, pipeline operation, independent verification, implementation verification | persistent Seats. Session reset per milestone | lead coordination and messages |
| Execution layer | generate and verify RTL from SPEC | short-lived agents per module | deterministic scheduler |
| Infrastructure | sessions, models, EDA tools, repository | — | closed network |

## 3. Department layer

One overall lead and three Pods (Design, DV, PI), 15 Seats in total.

| Pod | Seat | Core responsibility |
| --- | --- | --- |
| Overall | Chip-lead | milestone plan, run order per Block Top, collection of final approval material |
| Design | Design-lead | single channel of change requests. Feedback classification. Repair conflict decisions (assign the module to fix or restructure with Architect) |
| | Architecture Engineer | organize SPEC conversion results, draft answers to check questions. A person confirms the authoritative version |
| | RTL Engineer | submit and watch pipeline runs, first classification of stopped modules. Does not edit IR or RTL directly |
| | Sanity Engineer | Lint (receives E3 results), Superlint, Xprop, DFT, DCLint, IP-XACT, EPC |
| DV | DV-lead, vPlan, TB, Checker/Assertion | verification independent of the pipeline Verifier. Takes only the frozen SPEC and L1 as input |
| PI | PI-lead, Synthesis, LEC, Power Intent, STA, SDC Lint | judge implementability of approved RTL. Write UPF |

Two similarly named roles are distinguished.

- **Architecture Engineer (Seat).** Handles the SPEC before the run.
- **Architect (pipeline agent).** Decomposes the inside of Block Top into modules during the run.

## 4. Execution layer: RTL generation pipeline

### 4.1 Data flow

```mermaid
flowchart LR
  SRC[Word/PDF SPEC<br/>Excel register map<br/>Visio/SVG diagrams] --> CONV[SPEC conversion<br/>tool + vision coding agent]
  CONV --> CHK{SPEC check<br/>tool + LLM}
  CHK -- question --> SRC
  CHK -- human freeze --> ARCH[[Architect]]
  ARCH -- L0/L1 frozen --> AUTH[[Author ×2<br/>SV or Python fragments]]
  ARCH --> VER[[Verifier ×2]]
  AUTH -- py fragments --> LOW[fragment translator<br/>Python → SV]
  LOW --> VAL
  AUTH --> VAL[Validator V1~V11]
  VAL --> EMIT[Emitter<br/>SV · source map · SDC skeleton]
  EMIT --> VFY[Verify E1~E3<br/>py: translator check]
  VER -- reference model · tests --> VFY
  VFY -- fail --> CLS[Classifier]
  CLS --> REP[[Repair]]
  REP -- patch --> VAL
  REP -. siblings pass the cause .-> DLD{Design-lead}
  DLD -. assign module to fix .-> REP
  DLD -. fix root cause .-> ARCH
  CLS -. expected value suspected .-> ARB[[Arbiter]]
  ARB -. human approval .-> VER
  VFY -- all modules PASS --> INT[integration E1~E3<br/>Block Top · Top]
  INT --> OUT[RTL for approval<br/>source map · verification results · review items]
```

Double bracket boxes are LLM agents; the rest are deterministic tools. All LLM agents are coding agent sessions the scheduler starts headless per task. They run with the task file, input artifacts and tools in the work directory, and after they exit, artifacts at fixed paths are collected.

### 4.2 Components

| Component | Kind | Input | Output |
| --- | --- | --- | --- |
| SPEC conversion | tool, vision coding agent | Word/PDF, diagram sources, Excel | 10-section Markdown, WaveJSON, boundary signal list |
| SPEC check | tool, LLM | Markdown draft | frozen SPEC, or list of questions back to the author |
| Architect | LLM | frozen SPEC, Block Top L1 | module tree, lower L1, `top`/`block_top` connections, assumption list, connection contracts between submodules |
| Author | LLM | relevant part of SPEC, frozen L1, connection contracts, fragment language of the candidate | L2, L3 of its module (SV or Python fragments) |
| Fragment translator | tool | `lang: py` IR | SV fragment IR, computed reads/writes, per-statement line mapping. Width extension and truncation made explicit by parameter expression casts |
| Validator | tool | IR | pass, or errors with the node designated |
| Emitter | tool | validated IR | SV files, source map, SDC skeleton |
| Verifier | LLM | frozen SPEC, frozen L1 | Python reference model, scenarios, property checkers |
| Design model executor | tool | `lang: py` IR | cycle-level execution (run without RTL, baseline of the translator check) |
| Verify | tool | SV, tests | E1 Verilator lint, translator check (`py` modules: design model vs RTL), E2 Verilator sim, E3 VC SpyGlass |
| Classifier | tool | failure results, source map | failure type (11 kinds), target node |
| Repair | LLM | SPEC, IR, failure report, patch history | list of `{op, target, field, value}` patches |
| Arbiter | LLM | SPEC, mismatch trace, expected values of both sides | test fix proposal. Needs human approval |

### 4.3 Execution rules

- **Module loop.** Proceeds bottom-up in the tree, running the same level in parallel. A parent is verified including the real children that PASSed.
- **Redundancy and selection.** An Author candidate must pass the tests of every Verifier. Among those, the candidate with fewer Repairs and lint warnings is chosen.
- **Differential checks.** Differences between Verifiers find ambiguity in the SPEC and go to Arbiter. Differences between Author candidates find holes in the tests and go to Verifier.
- **Loop control.** Repetition and budget limits. Oscillation detected by IR hash. After a patch it always runs again from the Validator.
- **Unfreeze.** Interface errors are raised to Architect and only affected modules rerun. If a second unfreeze is needed for the same design, the run stops.
- **Stops during a run.** When an expected value change arises or a failure must be passed to a person, only that module stops. Failures passed to a person are generator bugs, suspected child module causes, oscillation and elimination of all candidates. Other modules continue.
- **Repair conflict.** When Repairs of sibling modules pass the cause of the same failure to each other, that candidate bundle stops and Design-lead decides. If the module to fix is assigned, only that module's Repair runs. If Architect is asked to fix the root cause, the module tree is redefined (Block Top L1 and Verifier tests unchanged) and all candidates rerun from Author.

### 4.4 Agent boundaries

| Agent | Instances | Can see | Can write |
| --- | --- | --- | --- |
| Architect | 1 per design | frozen SPEC, Block Top L1 | module tree, lower L1, assumption list, connection contracts |
| Author | 2 per module | relevant part of SPEC, frozen L1, connection contracts | L2, L3 of its candidate |
| Verifier | 2 per Block Top, 1 per submodule | frozen SPEC, frozen L1 | reference model, tests |
| Repair | 1 per candidate | SPEC, its candidate IR, failure report, patch history | patches (L2, L3, connections only. Frozen scope, tests and waivers not allowed) |
| Arbiter | 1 per mismatch | SPEC, trace, expected values of both sides | fix proposal |

Write scope is enforced not by prompts but by the patch apply tool, Validator V11 (freeze hash comparison) and work directory comparison before and after the run.

### 4.5 Making IR and SPEC from original RTL (porting flow)

For a block with verified original RTL, this flow makes IR and SPEC together. The result is the same bundle as a golden block (`ir/*.ir.json`, `spec.md`, generated harness, `golden.json`). This bundle can be put into the ordinary pipeline as is. The authoritative part of the bundle is the ported IR whose module structure is 1:1 with the original. The IR regenerated from the SPEC alone is used only for the SPEC fidelity judgment and kept in the bundle only as a report. Details follow [IMPLEMENTATION.md P11](./IMPLEMENTATION.md).

```mermaid
flowchart LR
  SRC[original RTL<br/>.v · .sv · headers · define] --> R1[R1 structure extraction<br/>pyslang elaborate]
  R1 --> R2{R2 L1 confirmation<br/>user answers}
  R2 --> R3[[R3 Porter<br/>1:1 port per module]]
  R3 --> R4[R4 cycle equivalence<br/>original vs emitted RTL]
  R4 -- differ --> R3
  R4 -- all modules same --> R5[[R5 SpecWriter<br/>sections 2~4 from L1]]
  R5 --> R6[R6 regenerate from SPEC only<br/>ordinary pipeline]
  R6 --> CMP[transaction comparison with original<br/>Verifier tests on original]
  CMP -- differ --> JUD[[Arbiter judgment]]
  JUD -- spec_gap --> REV[[SpecWriter fixes<br/>refsim · failed test stimuli]]
  REV --> R6
  CMP -- same --> PKG[bundle<br/>ported IR · SPEC · harness]
  JUD -- regen_defect --> PKG
```

| Step | What it does | Method | Pass condition |
| --- | --- | --- | --- |
| R1 structure extraction | elaborate with fixed parameters and defines to extract module tree, ports, parameters, domain and bundle candidates, and produce L1 and L0 drafts per module. Accepts mixed Verilog and SV; handles headers, macros, `generate` and inout (`tristate`) at the Block Top boundary | deterministic | draft L1 passes V1~V3. Inexpressible constructs go to a rejection list |
| R2 L1 confirmation | ask the user about what tools cannot know (frequency, domain relations, protocol tags) and R1 review items, then stop. Agents do not guess | human | every item answered, L1 reflecting them passes V1~V3 |
| R3 behavior porting | Porter moves the behavior of the original module into L2/L3. Module names, hierarchy, instances and ports are 1:1 with the original and do not go through Architect | agent | passes Validator, L1 and tree equal to R2 result |
| R4 porting equivalence | from the lowest module up, apply the same stimulus to original and emitted RTL and compare all outputs cycle by cycle. Differences return to a Porter fix task | deterministic + agent | every module `equal` (`reset_only` if only right after reset differs, review item) |
| R5 SPEC writing | sections 2~4 are made from L1; SpecWriter writes the rest reading the original RTL and ported IR. Behavior guessed from reading the original is written with values confirmed on the original by `refsim` | deterministic + agent | SPEC check gate, L1 from SPEC = L1 of IR |
| R6 SPEC fidelity | run the ordinary pipeline with the SPEC only as input to regenerate, and compare regenerated and original RTL per transaction. The Verifier tests of the regeneration run are also run on the original | ordinary pipeline + deterministic + agent | no transaction difference, Verifier tests pass on the original |

**R6 rules.**
- **Regeneration split limit.** The Architect of the regeneration run cannot split into more than the number of original modules (excluding top, at least 1). The limit stays in the run state and applies the same to restructure and resume, because every time a small block was split in two, the contract between modules went wrong.
- **Multi-clock reset.** When there are two or more reset domains with different clocks, the SPEC writes reset as a usage condition (all resets together, at least N cycles of the slowest clock; one-sided reset is undefined). Cycle counts that vary with the phase of the two clocks are written as ranges and "implementation dependent (not verified)". Comparison follows: reset is applied to all domains over the same time window (`joint_reset`) and only outputs after the last reset is released are viewed. Input order is rewritten from the start for each reset, and an end count difference where the front is the same and the side that received more input also produced more output is seen as a ready latency difference. SPECs that tried to fix one-sided reset and phase exactly did not finish within 5 fix rounds (2026-10-21~22 `axis_async_fifo`).
- **Judgment.** If the comparison differs, or regeneration failed but its Verifier tests fail on the original, Arbiter judges. The verdict is one of two.
  - `spec_gap`: the SPEC does not determine that behavior or can be read two ways. Fix the SPEC.
  - `regen_defect`: the SPEC clearly determined it and the regenerated design violated it. Reported as an ordinary pipeline defect and done.
- **Fixing the SPEC.** SpecWriter receives the previous SPEC, the verdict and the stimuli of the tests that failed on the original. The stimuli are what the harness recorded per test, in `refsim` format (accepted inputs, per cycle valid/ready/reset). SpecWriter feeds them back into the original to find which input the first output deviating from the test expectation came from, then fixes the sentences. The limit is `spec_revise`; a person reviews the remaining differences.
- **Stop and resume.** If the regeneration run stops for a human decision (expected value change, Repair conflict) or a limit, it is not seen as failure. It is left as `waiting_regen` and `resume` continues the same run. A run stopped before fixing the SPEC after a verdict starts with the SPEC fix when resumed with a raised limit.

**Agent boundaries of the porting flow.**

| Agent | Can see | Can write | Tools |
| --- | --- | --- | --- |
| Porter | confirmed L1 draft, original module and headers, ported child IR, R4 differences (when fixing) | L2, L3 of its module IR | `porteq` (cycle comparison with original) |
| SpecWriter | original RTL, ported IR, sections 2~4 made from L1, extraction memo, original simulation bundle. When fixing: previous SPEC, verdict, stimuli of failed tests | SPEC | `refsim` (feed a chosen stimulus to the original and view output transactions and cycles), `spec_gate` |
| Arbiter (R6 judgment) | SPEC, comparison results or Verifier tests that failed on the original | verdict and supporting requirement IDs | none |

SpecWriter does not see the regenerated IR. It only receives the reduced stimulus used as the basis of the verdict and both outputs at that time. The regeneration run sees only the SPEC and cannot see the original RTL.

`axis_cobs_decode` was run to the end with real agents (Claude Code, Haiku). After fixing the SPEC five times the regenerated RTL became equal to the original (644 outputs, latency difference 0, 193 agent runs). What was decisive was having SpecWriter feed the stimuli of failed tests back into the original.

## 5. IR

IR is one JSON file per module. It is the only source of RTL and consists of the four layers below.

| Layer | Fields | Content |
| --- | --- | --- |
| L0 | `instances`, `connections` | instances (parameter bindings, `domain_map`) and connections |
| L1 | `params`, `domains`, `ports` | parameters, clock/reset/power domains, ports or protocol bundles |
| L2 | `types`, `signals` | enum/struct types, `reg`/`wire` signals |
| L3 | `blocks`, `functions`, `assertions` | `comb`, `seq`, `fsm`, `cdc_sync`, `cdc_fifo`, `memory`, `tristate`. Helper functions (function) and SVA properties (assert, assume, cover) |

- **Module role.** Four kinds: `top`, `block_top`, `module`, `external`. `top` and `block_top` have only instances, connections, synchronizer cells and tristate drive (`tristate`). `external` has only L1 and refers to the registered RTL file as is.
- **Frozen scope.** The L1 and instance lists of all modules, and the connections, synchronizer cells, signals and types of `top` and `block_top`.
- **Validator.** Checks in 11 stages from V1 schema to V11 freeze, using JSON Schema, symbol table, pyslang AST and reads/writes graph.
- **Fragment language.** If a module's `lang` is `sv` (default), fragments are SystemVerilog; if `py`, a cycle-level description in Python syntax. `py` modules are lowered to SV fragments when read, so Validator, Emitter and harness take the same path. The design model (`py` fragments) and the reference model (Verifier) are written separately by different agents. The same model is not used both as the source of the RTL and as the expected value (verification would be circular). Design model vs RTL comparison is used only as a translator check, and verdicts are always by RTL simulation.
- **Reset style.** All resets of one design are asynchronous or all synchronous. Domains within a module, and parent and child domains linked by `domain_map`, must be the same (V2). In-block reset synchronization (`reset.synchronize`, asynchronous assert and synchronous deassert) counts as asynchronous. Additional reset (`reset.extra`, soft reset) is a synchronous reset, so it exists only in synchronous designs; soft reset of asynchronous designs is written as behavior. The reset of standard cells (`sync_2ff`, `sync_pulse`, `cdc_fifo`) also follows the design style (`ASYNC_RST`). When porting original RTL with mixed reset styles, R1 rejects it (`mixed_reset`), and it is moved after the original is fixed to one style.
- **Domain edge.** A domain is rising edge (`pos`) or falling edge (`neg`). A falling edge domain is grouped with the rising edge domain of the same clock into one clock group (half cycle path) so they can read each other. Division relations, synchronizer cells and reset synchronization are only on rising edge domains. The harness and differential simulation change the inputs of falling edge domains at rising edges, and the design model executor advances that domain at falling edge times.
- **function and SVA.** `functions` are automatic functions inside the module. The body reads and writes only arguments and local variables (module signals as arguments), so the read/write analysis of fragments stays correct. `assertions` are SVA properties; the Emitter wraps them with the domain clock and `disable iff` and emits them so they are excluded from synthesis. When one fails in simulation it does not stop but prints a report line, and Verify reads it as a failure of that test, sending assert to Repair and assume to Verifier. **Synthesis RTL uses no task or PLI** (in-house rule, 2026-10-22): `task` and system functions/tasks other than constant functions (`$clog2`, `$bits`, `$signed` etc.) (`$display`, `$random`, DPI etc.) are a Validator V4 error. SVA is wrapped by the Emitter in `` `ifndef SYNTHESIS ``, so it is outside this rule. Porter expands tasks of the original RTL into `comb` blocks or functions.
- **inout pads.** The harness and design model executor handle an inout port P as the outside device's `P_pad_o`, `P_pad_oe` and the pad value `P_pad_val` (block drive > outside drive > pull-up). If the outside device drives but the pad value differs, the block drove the same pad with a different value, so the harness fails it as a simultaneous drive conflict (also caught in 2-state simulators).
- **Excluded in v1.** generate, tristate buses between submodules and intentional latches cannot be expressed yet. inout is expressed by `tristate` blocks only at the `top`/`block_top` boundary; submodules split into `_o`, `_oe`, `_i` ports. generate of original RTL is moved by expanding with the parameters fixed at porting (4.5).

## 6. Inter-layer interfaces and feedback

The department layer and the pipeline meet only through the three interfaces below. There is no path that edits RTL or IR directly.

| Interface | Direction | Content | Caller |
| --- | --- | --- | --- |
| Run submission | department → pipeline | pass SPEC version and settings (model, candidate count, budget) and receive a run ID | RTL Engineer |
| State and result query | pipeline → department | per module state, review items, final report, approved RTL | RTL Engineer, Chip-lead, each lead |
| Feedback | department → pipeline | change requests in the four forms below | Design-lead |

| Feedback form | Source | Pipeline handling |
| --- | --- | --- |
| Check failure report | Sanity, synthesis, LEC | map to nodes with the source map. Inside a fragment → Repair; in the skeleton → generator bug. |
| SPEC change request | DV functional bug, STA structural change | revise the SPEC after human approval and rerun affected modules. DV bugs are added as example scenarios. |
| Generator bug report | violation in Emitter skeleton code | fix the Emitter template. Not sent to the LLM. |
| Settings change | model, candidate count, budget | applied to the next run. |

## 7. Order of progress and human approvals

```mermaid
flowchart LR
  S1[1 · SPEC freeze] --> S2[2 · pipeline run<br/>parallel: vPlan · TB · Checker · UPF]
  S2 --> S3[3 · Sanity static checks]
  S3 --> S4[4 · final approval]
  S4 --> S5[5 · DV independent verification<br/>PI synthesis · LEC · STA · SDC]
  S5 --> S6[6 · RTL Freeze]
  S5 -. feedback .-> S2
```

| Approval point | Under review | Material prepared by |
| --- | --- | --- |
| SPEC freeze | comparison of converted Markdown and WaveJSON with the original, answers to check questions | Architecture Engineer |
| Final approval | verification results, all review items, chosen candidate, differential check results, Sanity results | Chip-lead, RTL Engineer |
| RTL Freeze | DV verification complete verdict, PI implementability verdict | Chip-lead, DV-lead, PI-lead |

If reruns due to feedback repeat 3 times on the same Block Top or there is no progress for 24 hours or more, it stops automatically and notifies a person.

## 8. Isolation

OpenRig coordination is based on messages and norms, so it cannot block access. So isolation is enforced not by OpenRig edges but by work directory permissions, repository permissions and pipeline tools.

| Rule | Enforcement |
| --- | --- |
| only Design-lead submits change requests | the feedback interface accepts only Design-lead submissions |
| DV Seats cannot see the pipeline Verifier's reference model and tests | separate work directory and repository permissions |
| no Seat writes IR or emitted RTL | repository write permission given only to the pipeline |
| a person's RTL edit instruction becomes a SPEC change request | Seat base guidelines and lack of write permission |
| pipeline agents exchange no messages with Seats | headless execution not registered in OpenRig. The scheduler limits input and output to artifacts |
| Author ↔ Verifier and candidates cannot see each other's artifacts | the scheduler's input composition and runtime adapter |

## 9. Infrastructure and deployment

| Component | Role | Note |
| --- | --- | --- |
| OpenRig | manages Seat sessions, topology (rig.yaml), messages and queues | single user local daemon on tmux. Recovers from snapshots |
| Pipeline scheduler | module dependency graph, gates, resource queue, state storage | deployed as an OpenRig service bundle and operated by RTL Engineer. State separate from Seat sessions |
| coding agent runner | runs a headless coding agent in an isolated work directory per task and collects artifacts | adapters absorb only the launch command differences per runtime (Claude Code (default), Pi, Codex, Antigravity (agy) etc.). Tools are built as CLIs and also exposed as MCP if needed |
| Model serving | language and vision models called by coding agent runtimes | on-premise serving and compatible API proxy. No code outside the runtime calls directly |
| EDA execution environment | Verilator, VC SpyGlass, DC, PowerPro/PowerArtist etc. | only standard wrapper scripts are called. Queue sized to license count |
| Repository | SPEC, IR, RTL, tests, reports | Git worktree per Seat. Exchange by branches and merges |
| Gateway + Web UI | multi user, per role permissions, approval records, enforced feedback forms, conversation relay (delivered to Seats via the OpenRig daemon API) | Python gateway, React/TypeScript frontend. Authentication to be changed from own accounts to in-house SSO |

The Web UI builds screens used at the three approval points first.

- **First.** SPEC workbench, approval inbox, run detail (read only)
- **Second.** dashboard, feedback management, reports
- **Third.** organization and Seats, settings

## 10. Traceability

- Every functional requirement has an ID. Verifier maps at least one check per ID, and mismatch reports and Arbiter verdicts cite this ID.
- Emitted SV has `// @ir <id>` comments and a source map. External tool file and line numbers map to IR nodes with these, and for Python fragments down to the line within the fragment (`py_line`).
- All feedback and approvals are recorded with run ID, requirement ID and SPEC version.

## 11. Open items

**To be confirmed by experiment**

- [ ] whether coding agent runtimes work with local models, both OpenRig Seats and headless execution. The Seat path uses per-Seat `models.json` of the Pi runtime
- [x] rig.yaml edge kinds. There is no `handoff` or `can_message`; there are `delegates_to`, `escalates_to`, `collaborates_with`, `can_observe`, `spawned_by`
- [ ] closed network installation procedure. Handling the npm in-house mirror and the daemon's external calls (plugin auto update; works even if it fails)
- [ ] rate at which coding agents (local models) write schema conforming IR files and use check tools
- [ ] timing diagram conversion accuracy of coding agents using vision models
- [ ] gateway → OpenRig → Seat conversation round trip (including sender distinction and concurrent sends)

**Remaining questions**

- [ ] whether to take EPC switching activity from pipeline simulation waveforms
- [ ] 3 blocks for the porting test and the raw block share baseline
- [ ] Repair repetition limit (decided after the porting test)

**Material needed**

- [ ] Word/PDF SPEC form, Excel register map, block diagram sources
- [ ] VC SpyGlass in-house template, standard synchronizer cells, memory macro wrapper convention, standard protocol tags, in-house coding guide
- [ ] list and families of local models, coding agent runtimes to bring into the closed network, RTL location of external modules

**The first step is the block porting test.** Before attaching the LLM, 3 verified existing blocks are moved to IR by hand. The targets are FSM centric, datapath centric and multi-clock blocks, through which the expressive power of the schema and the accuracy of the Emitter are confirmed.
