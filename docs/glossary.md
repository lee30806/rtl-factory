# Glossary

Terms used in the documents, code and agent guides of this repository, grouped by area. Parentheses after a definition point to details.

## Inputs and artifacts

| Term | Meaning |
| --- | --- |
| SPEC | Requirements document of a block. Follows the 10-section template; Block Top L1 is made from the tables of sections 2~4 ([SPEC template](./spec_template.md)) |
| SPEC freeze | An approver fixing one version of the SPEC as run input. Runs are made only with a frozen version |
| Requirement ID | Name attached to each SPEC sentence (`FR-DATA-01`, `TR-01`, `EX-03`, `CRC-E01`). Tests, mismatch reports, feedback and approvals are linked by this ID |
| Obligation level | (required), (recommended), (allowed) of a requirement. Behavior not determined is "undefined" |
| Undefined | Behavior the SPEC deliberately does not determine. Verifier does not check it; it becomes a review item of final approval |
| Open question | SPEC section 10. What the author could not answer. Becomes a review item |
| Implementation dependent (not verified) | The SPEC fixes only a range and leaves the exact value to the implementation. Cycle counts varying with the phase of two clocks are the typical case. Verifier does not check exact values |
| Usage condition | Input condition under which the block guarantees behavior. E.g. for a multi-clock block "apply all resets together, for at least N cycles of the slowest clock" |
| IR | Intermediate representation of a design. One JSON file per module; structure is JSON fields and behavior is fragments (`schema/ir.schema.json`) |
| L0, L1, L2, L3 | Layers of IR. L0 instances and connections (Architect), L1 module name, parameters, domains, ports (frozen by Architect), L2 types and internal signals (Author), L3 blocks, functions, SVA (Author) |
| Fragment | Code placed where behavior is written, such as the `body` of an IR block or the `cond` of an FSM transition. SV (default) or Python syntax (`lang: "py"`) |
| Python fragment | Fragment written in Python syntax. Lowered to an SV fragment when read, so checks and emission take the same path |
| Freeze | Fixing L1, instance list and `top`/`block_top` connections so Author and Repair cannot change them (V11) |
| RTL | SystemVerilog the Emitter produced from IR |
| RTL Freeze | An approver confirming RTL for which both DV and PI verdicts are pass |
| Report | Run result document. State, SPEC version, lineage, approvals, verdicts, feedback history |

## Modules and structure

| Term | Meaning |
| --- | --- |
| Block Top | Top module of the block one SPEC determines (role `block_top`) |
| role | Module kind. `top`, `block_top` (only instances, connections, synchronizer cells, `tristate`), `module` (has behavior blocks), `external` (only L1; uses the registered RTL as is) |
| Block | Behavior unit inside a module. `comb`, `seq`, `fsm`, `cdc_sync`, `cdc_fifo`, `memory`, `tristate` |
| `comb` | Combinational block. Blocking assignments, default assignment for each signal written |
| `seq` | Sequential block. The Emitter adds `always_ff` and the reset branch |
| `fsm` | State machine block. Produces the state register `<state_name>_q` |
| `tristate` | Block driving inout pads of `top`/`block_top` (push-pull or open-drain) |
| function | Helper function inside a module (IR `functions`). Reads only arguments and local variables and returns a value |
| task | SV subroutine with output arguments. Not used in synthesis RTL (in-house rule, V4) |
| SVA | SystemVerilog properties (IR `assertions`: assert, assume, cover). Run only in simulation |
| Bundle | Group of ports moving together (valid, ready, data). Has a protocol tag |
| Protocol tag | Convention name of a bundle. Currently only `valid_ready` (including AXI-Stream) is standard |
| Packed word | Port passing several fields concatenated into one word. Forbidden between submodules |
| Contract between modules | Promise the Architect writes for each connection between submodules: meaning and cycle of the carried values (`contracts.json`) |
| Raw block share | In the porting test, share of the parts moved close to the original because IR could not express them |

## Clock, reset, CDC

| Term | Meaning |
| --- | --- |
| Domain | A clock and reset pair. Written in IR `domains` |
| Clock group | Domains that can read each other without synchronizer cells. Same clock, its divisions (`sync_to`), falling edge domain of the same clock |
| Falling edge domain | `edge: neg`. Domain running on the falling edge of the clock |
| Division | `sync_to: {domain, div}`. Clock divided from the same source |
| Asynchronous port | Input not synchronous to any domain (port `domain` is null). Read only through synchronizer cells |
| Reset style | Whether reset is asynchronous or synchronous. One design uses one style |
| Additional reset | `reset.extra`. Synchronous reset of next priority after the main reset (soft reset). Only in synchronous designs |
| Reset synchronization | `reset.synchronize`. Block Top synchronizes an asynchronous reset inside the block (`rst_sync` cell). Counted as asynchronous style |
| Reset domain crossing | A register changed by asynchronous reset being read by a domain with a different reset. V8 warning |
| CDC | Clock domain crossing. Reading a value of another clock group |
| Synchronizer cell | Standard cell for CDC. `cdc_sync` (`2ff`, `gray`, `pulse`) and `cdc_fifo` |
| Standard cell | Verified cells the pipeline uses (`pipeline/emitter/stubs/`). Temporary standard until in-house cells are received |
| Flag safe at 0 | Defining a state flag crossing domains as "1 means proceed". Since synchronizer cell output is 0 right after reset, a value that has not crossed yet reads as "stop" |

## Pipeline steps and checks

| Term | Meaning |
| --- | --- |
| Validator | Tool checking IR before emission. V1~V11 |
| V1~V11 | Validator stages. V1 schema and names, V2 references and domain relations, V3 expressions and widths, V4 fragments (reads/writes, assignment kinds, forbidden constructs), V5 drivers, V6 latches and combinational loops, V7 reset, V8 domains, V9 FSM, V10 hierarchy, V11 freeze |
| Emitter | Tool producing RTL from IR. The tool makes the structure and inserts fragments. Links RTL lines and IR nodes with a source map |
| E1, E2, E3 | Post-emission checks. E1 lint, E2 simulation, E3 SpyGlass (excluded by user decision) |
| Harness | cocotb test frame the tool makes from L1. Clock, reset, bundle drivers and monitors, protocol checkers, scoreboard |
| Reference model | Transaction level expectation model the Verifier writes (`Model.on_input`) |
| Property | Condition the Verifier checks every cycle (`add_property`) |
| T1~T5 | Test check kinds. T1 initial value randomization seed, T2 protocol checker, T3 reference model comparison, T4 property, T5 coverage |
| Candidate | IR of the same module written separately by several Authors. Candidate 0 is SV fragments, candidate 1 Python fragments |
| Candidate bundle | Unit verifying submodule candidates together as one Block Top |
| Differential simulation | Feeding the same random stimulus to two designs and comparing output transaction order (`diffsim`). Used between candidates, ported IR vs original, regeneration vs original |
| Translator check | Check that the design model of a Python fragment module equals the emitted RTL cycle by cycle (`pyequiv`) |
| Design model executor | Tool executing IR cycle by cycle in Python (`pysim`) |
| Combinational path check | Check finding input→output combinational paths SPEC section 9 forbids (`COMB_PATH`; PI uses `eda comb`) |
| Source map | Correspondence between emitted RTL lines and IR nodes (including fragment lines). Traces failures back to nodes |
| Classifier | Tool classifying failures into 11 types and deciding whether to send to Repair, Verifier, a person or generator bug |
| Generator bug | Defect of tools (Emitter, harness, cells), e.g. skeleton lint errors. Not sent to Repair (`GENERATOR_BUG`) |
| Review item | What a person looks at in final approval. Undefined, open questions, assumptions, warnings |
| Usage limit | Limit of the agent runtime. When hit, the run is stopped as `paused_quota` rather than failed and resumed later |
| Budget | Upper bound of agent runs one run may use (`budget_agent_runs`) |
| Lineage | Run history of the same Block Top. A run redone by feedback is linked to the original run |

## Agent roles

| Term | Meaning |
| --- | --- |
| Agent | Headless coding agent session the scheduler starts per task. Writes only the designated output file in an isolated work directory |
| Architect | From the SPEC, decides module tree, lower L1, connections, contracts, assumptions |
| Author | Writes L2, L3 on the frozen L1 (module IR) |
| Verifier | Writes reference model, properties and tests looking only at SPEC and L1. Does not see RTL |
| Repair | Fixes the IR of a failed module by patches. If the cause is a sibling module, names that module |
| Arbiter | When test and RTL differ, judges from the SPEC who is wrong (`test_wrong`, `rtl_wrong`, `spec_ambiguous`). In R6 `spec_gap`, `regen_defect` |
| Porter | Moves original RTL into ported IR (R3) |
| SpecWriter | Writes the SPEC from original RTL and ported IR and fixes it according to the R6 verdict (R5) |
| Expected value change | A test the Arbiter judged `test_wrong` being fixed by the Verifier after human approval |
| Repair conflict | Repairs of sibling modules passing the cause to each other. Design-lead assigns the module to fix or asks Architect to restructure |
| Assumption | Record of what the Architect decided that is not in the SPEC. Those touching L1, timing, reset or SPEC gaps become review items |
| MODEL_FAMILY | Warning when Author and Verifier are of the same model family |

## Original RTL porting flow (P11)

| Term | Meaning |
| --- | --- |
| Porting flow | Flow making IR and SPEC together from verified original RTL. R1~R6 |
| R1~R6 | R1 structure extraction (deterministic), R2 human answers (frequency, bundles, review items), R3 Porter, R4 cycle comparison with original, R5 SpecWriter, R6 SPEC fidelity |
| Fixed configuration | Parameter values and defines of the original fixed when porting. `generate` of the original is expanded with these |
| Removed parameter | Parameter R1 removed from IR because the chosen structure does not use it. When building the original, the fixed value is given as is |
| Ported IR | IR with module structure 1:1 with the original. Authoritative part of the bundle |
| Regenerated IR | IR remade by running the ordinary pipeline from the SPEC only. Used only for the SPEC fidelity verdict |
| `reset_only` | R4 result. Differs from the original only in the reset window and a few cycles right after |
| `spec_gap` | R6 verdict. The SPEC does not determine the original behavior or can be read two ways. Fix the SPEC |
| `regen_defect` | R6 verdict. The SPEC is clear but the regenerated design violated it. Reported as an ordinary pipeline defect |
| Joint reset | In the R6 comparison with two or more reset domains, applying reset to all domains over the same time window (`joint_reset`). Only outputs after the last reset are compared |
| refsim | SpecWriter tool. Feeds a chosen stimulus to the original RTL and shows output transactions and standalone output values |
| porteq | Porter tool. Compares ported IR with the original in the same way as R4 |
| Original bundle | Original files and R1 summary put in the agent work directory (`ref/`) |
| golden block | Public block with hand ported IR and original testbench (`axis_adapter`, `axis_async_fifo`, `axis_cobs_decode`, `uart`) |

## Department and operation

| Term | Meaning |
| --- | --- |
| Department | Organization where people and long agent sessions (Seats) work. An overall lead and Design, DV, PI Pods |
| Pod | Team of the department. Design, DV (verification), PI (physical implementation) |
| Seat | Long coding agent session managed by OpenRig. One position of the department (15) |
| OpenRig | Local daemon managing Seat sessions, topology and messages |
| Design-lead | Single channel of change requests. Classifies feedback and decides Repair conflicts |
| Feedback | Form in which change requests from other Pods enter the pipeline (four: SPEC change, expected value change etc.) |
| Approval | Decision made only by a person with the approver role. SPEC freeze, final approval, RTL Freeze, expected value change, SPEC change request |
| Gateway | Server handling the human interface (Web UI), permissions and approval records |
| Sanity | Integration with the in-house check tool set (lint, Xprop, DFT, DCLint etc.). Pending item |
| DV | Design Verification. Verifies RTL with independent testbenches and SVA |
| PI | Physical Implementation. Synthesis, STA, LEC, SDC, power |
| LEC | Logic equivalence check: whether RTL and synthesized netlist are the same |
| SDC | Timing constraint file |
| UPF | Power intent format. Power domain output is a pending item |

## Things not to do and confusing words

| Word | In this repository |
| --- | --- |
| "during reset" | With synchronous reset, outputs change from the clock after reset is seen. Writing only "while rst=1" is read as requiring the very cycle reset is applied (SPEC check `RESET_SAME_CYCLE`) |
| "cycle N" | The first cycle after reset release is 0, counted by each domain's own clock |
| "pass" | Run state `pass`. In the porting flow, finished through R6. Different from passing the original testbench |
| "IR" vs "RTL" | Agents write and fix IR. RTL is always produced by the Emitter |
