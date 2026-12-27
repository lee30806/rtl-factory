# RTL coding rules

Rules that the RTL made by the pipeline follows. They are not rules a person fixes by hand but rules blocked at the IR stage. Agents do not write SV directly; they write IR (JSON structure and behavior fragments) and the Emitter produces the RTL. So each rule is kept in one of three places.

- **Made by the Emitter**: structure (ports, `always_ff`, reset branches, synchronizer cells) is produced by the tool, so the LLM cannot get it wrong.
- **Blocked by the Validator**: rules on fragments (behavior) come back as errors from V1~V11 before emission. The error carries the node name and Author or Repair fixes it.
- **Post-emission checks**: lint (E1), simulation (E2) and the combinational path check catch the rest.

For terms see the [glossary](./glossary.md). The writing guide agents read is `pipeline/agents/prompts/ir_guide.md`; it states the same rules as this document in terms of IR fields. When the in-house coding guide is received, compare it with this document and add missing rules to the Validator.

## 1. Forbidden constructs

| Rule | Enforced by | Basis |
| --- | --- | --- |
| Do not use `task`. Write computations with several outputs out in a `comb` block or split into several functions | V4 | in-house rule (2026-10-22). Synthesis tools treat them differently and they are hard to read |
| Do not use PLI, VPI, DPI or system tasks (`$display`, `$write`, `$finish`, `$stop`, `$random`, `$urandom`, `$time`, `$fopen`, `$readmem*` etc.) | V4 | not synthesizable (in-house rule, 2026-10-22) |
| The only usable system functions are constant functions and type casts: `$clog2`, `$bits`, `$signed`, `$unsigned`, `$countones`, `$onehot`, `$onehot0`, `$size`, `$high`, `$low`, `$left`, `$right` | V4 | synthesizable |
| Do not use delays (`#`), `force`/`release`, procedural `assign`/`deassign` | V4 | not synthesizable |
| Do not use timing control (`@`, `#`, `wait`) or recursion in function bodies | V4 | not synthesizable |
| Do not use `initial`. Give initial values only as reset values | structure (a fragment is statements inside an `always` block, so there is no place to write `initial`) | synthesis RTL does not rely on initial values |
| Do not use `generate`. Use `for` in `comb` for repetition; keep separate IR per configuration for settings that change structure | schema, Emitter | IR expresses one structure only. generate of the original is expanded with fixed parameters when porting |
| Do not use intentional latches, clock gating or generated clocks | V6 (latch), structure (clocks come only from the ports of `domains` and fragments do not read clocks) | outside v1 scope |

SVA (`assertions`) is not subject to this section. The Emitter wraps it in `` `ifndef SYNTHESIS `` and failures are reported with `$display("[SVA] FAIL ...")`.

## 2. Assignments and blocks

| Rule | Enforced by |
| --- | --- |
| `seq` blocks use only non-blocking (`<=`); `comb` blocks and function bodies use only blocking (`=`) | V4 |
| Write exactly the signals a block actually reads in `reads` and writes in `writes` | V4 |
| Each signal has one driver (one block, one instance output, one cell output). Do not write to input ports | V5 |
| A `reg` is written by only one `seq` block of the same domain. A `wire` is not written by `seq` | V5 |
| A `comb` block has an unconditional default assignment at the top of the body for every signal it writes (no latches) | V6 |
| Do not make combinational loops. Paths across instances are computed with the child's input→output combinational paths | V6 |
| Do not put temporary variables in `seq` blocks. Pull them out as a wire of a `comb` block | recommendation (ir_guide). Validator does not block |
| Match widths. Implicit extension and truncation are errors. State them with casts (`4'(x)`), sized constants (`8'd1`) and slices | V3, lint |
| A function reads and writes only arguments, local variables and constants. Pass module signals as arguments. Call only previously defined functions | V4 |
| Do not read clocks in fragments. Do not use sensitivity lists | Emitter, V8 |
| An output may pass a declared clock or reset port on unchanged (`forward`). Gating and division stay outside scope | V5, Emitter | a design that hands its clock to another part |

## 3. Reset

| Rule | Enforced by | Basis |
| --- | --- | --- |
| All resets of one design are asynchronous or all synchronous. Domains within a module, and parent and child linked by `domain_map`, must be the same. In-block reset synchronization (`reset.synchronize`) counts as asynchronous | V2, R1 (`mixed_reset` rejection) | with mixed reset the behavior right after reset depends on the phase of two clocks (2026-10-21) |
| The reset of standard cells (synchronizer cells, asynchronous FIFO) follows the design style | Emitter (`ASYNC_RST`) | |
| Additional reset (`reset.extra`, soft reset) exists only in synchronous reset designs. Soft reset of asynchronous designs is written as a condition in the `seq` body | schema | |
| The reset branch is added by the Emitter. Do not write reset branches in fragments. Only `comb` blocks read the reset port (e.g. ready 0 during reset) | Emitter, V8 | |
| All registers written by one `seq` block either all have reset or none | V7 | |
| A domain without reset has no `fsm` and its registers have no reset value | V7 | |
| Warn when a register changed by asynchronous reset in the same clock group is read by another reset domain | V8 (warning) | reset domain crossing |

## 4. Clock domains and CDC

| Rule | Enforced by | Basis |
| --- | --- | --- |
| A block reads only signals of the same clock group (same clock, divisions, falling edge of the same clock). Values of another clock group are read only as synchronizer cell outputs | V8 | |
| 1-bit level signals use `cdc_sync` `2ff`; multi-bit values are made gray code and then `gray`; 1-cycle pulses use `pulse` (spacing at least 3 cycles of the slow side); multi-bit streams use `cdc_fifo` | V2, V8 | only standard cells are used |
| Asynchronous input ports are read only as `src` of `cdc_sync` | V8 | |
| State flags crossing domains are defined so that 0 is the safe meaning ("peer is ready", 1 means proceed). Synchronizer cell output is 0 right after reset | ir_guide, Architect rules | P8a async_fifo: the initial 0 of a flag during reset was read as "woken up" |
| Falling edge domains are not used in division relations, synchronizer cells or `reset.synchronize`. Tie them with the rising edge domain of the same clock by `sync_to` (`div: 1`) | V2 | standard cells are rising edge |
| Divided clocks divide directly from the base domain (no division of a division) | V2 | |
| If clocks differ on the two sides of a connection, it must pass through a synchronizer cell or the receiving side must be an asynchronous port | V10 | |

## 5. Hierarchy and connections

| Rule | Enforced by | Basis |
| --- | --- | --- |
| `top` and `block_top` have only instances, connections, synchronizer cells and `tristate` (no behavior blocks) | V10 | |
| Connect each instance input exactly once. Bundle-to-bundle connections must match protocol and role | V10 | |
| Clocks and resets are connected only by `domain_map` (no manual wiring) | V2, Emitter | |
| Do not pack several fields into one word between submodules. Have a port per field | Architect gate | P8a async_fifo: the packing and unpacking sides set bit order separately |
| Write a contract (meaning of carried values, how many cycles later, combinational path of ready) for every connection between submodules | Architect gate (`contracts.json`) | P11 cobs: 1 cycle mismatch between modules |
| inout is handled only at the `top`/`block_top` boundary with one `tristate` block. Submodules split into `_o`, `_oe`, `_i` ports | V2 | no tristate bus between submodules |
| Author and Repair do not change the frozen scope (L1, instance list, `top`/`block_top` connections) | V11 | |

## 6. FSM, memory, parameters

| Rule | Enforced by |
| --- | --- |
| FSM states are an enum. All states must be reachable from the reset state. States with no outgoing transition are warned | V9 |
| FSM outputs are made by `comb`/`seq` blocks reading `<state_name>_q` | schema |
| Memory is written only by `seq` blocks of the write port domain and read only by `seq` blocks of the read port domain. `impl: "macro"` is not emitted until the in-house wrapper convention is received | V5, V8, Emitter |
| Values computed from other parameters are `local: true` (localparam) | schema, V2 |
| Names follow SV identifier rules and do not use SV reserved words. Names do not collide inside a module | V1 |

## 7. Post-emission checks

| Check | When caught |
| --- | --- |
| E1 lint (Verilator): warnings inside fragments | Repair of that fragment |
| E1 lint: errors in the skeleton (outside fragments), `UNDRIVEN`, `MULTIDRIVEN` | stops as generator bug (`GENERATOR_BUG`). Not sent to Repair |
| SPEC section 9 requires registered outputs or forbids combinational pass-through but an input→output combinational path exists | review item `COMB_PATH` (IR graph). PI uses `eda comb` on the synthesized netlist |
| Combinational loop in the synthesized netlist | `eda comb` error |
| SVA failure in E2 simulation | assert → Repair, assume → a test input problem of Verifier |

## 8. Implementation constraints written in the SPEC

SPEC section 9 (implementation constraints) states only block-specific structure beyond this document. Examples: drive outputs from flip-flops, implement in a single clock domain, use a certain standard cell. The rules of this document (no task, PLI etc.) are always blocked by the Validator, so they need not be written again in the SPEC. SPEC sentence rules are in the [SPEC template](./spec_template.md).

## Change record

- 2026-10-22: split into a document (before it was a table in `experiments/p0/substitutes.md`). Added ban on task, PLI and non-constant system functions.
- 2026-10-21: one reset style per design; additional reset only in synchronous designs.
- 2026-10-19 (P12): falling edge domains, function, SVA, `tristate`.
- 2026-10-14 (P8a, P8 retrospective): ban on packed words, inter-domain flags safe at 0, combinational loop and path checks, skeleton lint as generator bug.
