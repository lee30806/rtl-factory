# BENCHMARK_PLAN

Oct 19, 2026 · @Seungjoon Lee

Related documents: [ARCHITECTURE](./ARCHITECTURE.md) · [IMPLEMENTATION](./IMPLEMENTATION.md) · [LLM-based RTL generation pipeline design](./docs/llm_rtl_pipeline_design.md)

The plan and per-step completion criteria for evaluating the current pipeline on five external RTL generation benchmarks (**RTLLM 2.0**, **ChipVerilog**, **RealBench**, **CVDP**, **RTL-BenchLS**).

The plan follows three principles.

- **Do not break the principles of the pipeline core.** The principle that "IR is the only source" and the generation/verification isolation rules are not bypassed for external benchmarks. So the tracks that fill blanks in existing RTL code (Masked-Content) or patch individual lines (Bug Fixing) are excluded, and only **the track that generates and emits the whole module tree from a natural language SPEC and port definitions** is evaluated.
- **Reuse the deterministic tools already built as much as possible.** The structure extractor implemented in P11 (`pipeline/importer/r1.py`), the generator of SPEC sections 2~4 tables (`pipeline/importer/spec_tables.py`), the SPEC check gate (`pipeline/spec/check.py`), and the open source EDA calls (the Yosys calls `evaluate_ppa`, `yosys_lec` of `experiments/bench/common/runner.py`; the same Yosys commands as `department/bin/eda` of the original repository).
- **Add only per-benchmark loaders on top of one common adapter.** No separate pipeline per benchmark; all five benchmarks run on a common three-step runner: ① input conversion (Prompt + header → 10-section `spec.md`), ② unattended scheduler execution (`Run`), ③ external grader call (original TB or Yosys LEC).

---

## 1. The five target benchmarks and scope

| Step | Benchmark | Track / scope | Expected problems | Grading | Purpose |
| --- | --- | --- | --- | --- | --- |
| **B1** | **RTLLM 2.0** | synchronous (Sequential) design problems<br>(FIFO, FSM, serial/parallel conversion, arithmetic and control blocks) | ~35<br>(blocks with a clock out of 50) | original `testbench.v` (`iverilog`) + Yosys synthesis (`evaluate_ppa`) | verify the adapter (SPEC conversion + unattended run) and measure base pass rate and PPA |
| **B2** | **ChipVerilog** | all 64 targets<br>(Standalone / Multi-module / Cross-module, 5 IPs: OR1200, FPU, MIPS-16, I2C, CORDIC) | 64<br>(median 268 lines, up to 1,000+) | original simulation TB + partial equivalence check | demonstrate **Architect module decomposition + lower cell (`cells`) reuse** on mid/large hierarchical IPs |
| **B3** | **RealBench** | module level and system level IP generation<br>(open source IPs such as UART, SPI, AES) | tens of modules and system tops | original Verilator / Yosys simulation and formal verification | evaluate multi-module integration ability on structured specification documents |
| **B4** | **CVDP** | `cid003` (NL Spec-to-RTL)<br>`cid005` (Spec-to-RTL with Module Reuse) | hundreds<br>(synchronous designs filtered) | official CVDP Docker harness (`cocotb` / `iverilog` / `Verilator`) | obtain the standard metric (`pass@1`) of the latest industrial agent benchmark |
| **B5** | **RTL-BenchLS** | `Round-Trip Reasoning`<br>(original RTL → SPEC extraction → RTL regeneration) | sample set (100~300 synchronous modules) | `yosys_lec`<br>(Yosys `equiv` + `miter` BMC) | large scale reproducibility evaluation linked with `pipeline.scheduler.port` (P11), without hand-written TBs |

### 1.1 Evaluation datasets fixed (2026-11-13)

The datasets used for evaluation are fixed to the four below; sources, graders and the defect exclusion list are in `experiments/bench/datasets.json`
(`run_bench.py` reads it and drops `exclude` problems by default; `--include-defects` includes them). **VeriReason**, proposed during review,
is SFT/GRPO training data that adds GPT-4.1 reasoning steps and testbenches to RTLCoder synthetic problems, so it was dropped from evaluation (this pipeline does not train models).
The B5 RTL-BenchLS round trip evaluation is kept as a separate track.

| Dataset | Role | Problems | Input | Grading | Adapter |
|---|---|---|---|---|---|
| **RTLLM 2.0** | basic ability and regression check (saturated benchmark) | 50 | `design_description.txt` + header | original `testbench.v` (iverilog) | `adapters/rtllm.py` |
| **ChipVerilog** | hierarchy decomposition and lower cell reuse | 64 (5 defects excluded → 59) | pymtl converted prompt + include + cells | official `tools/formal_equivalence.py` | `adapters/chipverilog.py` |
| **RealBench** | industrial IP, multimodal specs, system integration | 64 (60 modules, 4 systems) | body of the original `<module>.md` + 75 figures (`figures/`) + include + submodules | original Verilator TB (`*_testbench.sv`, reference model comparison) | `adapters/realbench.py` |
| **CVDP v1.1.0** | standard metric of agentic industrial benchmark | 152 (122 `cid003`, 30 `cid005`; 2 defects excluded → 150) | prompt + provided documents and RTL. The header is written by the HeaderWriter agent | official cocotb harness (`src/test_runner.py`) run without Docker | `adapters/cvdp.py` |

Facts confirmed while preparing the datasets and how they are handled:
- **ChipVerilog**: self-grading the 64 reference answers with the official tool showed that the rotator and signed_shifter references do not compile with iverilog (reference_fail),
  and equivalence checking does not run for instruction_mem, or1200_cfgr and or1200_lsu because of ROM (`$mem_v2`). No candidate can pass these 5, so they are dropped. The 15 (`stub_graded`)
  whose reference submodules are missing from the dataset and are graded with stubs are marked in the results and kept in evaluation. In 30 problems the `ifdef` configuration macro the prompt mentions is
  commented out in the provided `or1200_defines.v`, so the reference is the "undefined side" configuration: `to_spec.config_macros` tells this as a LESSON and SPEC rules make it choose that configuration.
- **RealBench**: specification figures (block diagrams, FSMs) are attached as `figures/` in the SPEC writing work directory and the agent views them with the Read tool. The defines document attached by `problems.jsonl`
  (up to 700,000 characters) and the extra guidance of the pymtl converted version are not inserted; include files are given instead. The wrong `system_e203_cpu_top` header of the converted version is corrected by building the header from the reference ports.
  JasperGold formal verification is not done.
- **CVDP**: the public release has no reference RTL and only 8 prompts contain a module header, so `to_spec.ensure_header` writes the header with the HeaderWriter agent
  (tests are not shown, as in the official setup). 2 problems without a harness `.env` are dropped. Grading changes the `/code` and `/src` paths of `.env` to the grading directory and runs cocotb + Icarus.
- For problems where only some provided cells have `timescale (CVDP gcd) and includes where macros refer to other macros (e203), the importer gives a default timescale and
  emits macro localparams in reference order.

### Excluded scope (explicit)

- **Editing part of code or filling blanks:** CVDP `cid002` (Code Completion), `cid004` (Code Modification), `cid016` (Bug Fixing) and the RTL-BenchLS `Masked-Content`, `Repository-Issue` tracks
- **Verification deliverable tasks:** CVDP `cid012`~`cid014` (writing Verilog TBs, checkers, SVA for external submission) and simple Q&A tracks
- ~~Purely combinational circuits without a clock excluded at first~~ → **supported (2026-10-23, B1a done):** combinational module support of submodules (`domains: []`) was extended to Block Top. A "none" row in SPEC section 2 is a combinational block, and the virtual clock (`tb_comb_clk`) exists only in the wrapper of the verification harness, so the emitted RTL has no clock (no clock port removal step). `clkgenerator` (simulation-only code making a clock with `initial` and `#` delays) cannot be expressed in synthesizable IR and is excluded.

---

## 2. Architecture and data flow

```mermaid
flowchart LR
  subgraph Input["1. Benchmark input adapter"]
    RAW["Benchmark source<br/>(Prompt + module header / reference RTL)"] --> R1["L1 extraction<br/>(importer.r1 + spec_tables)"]
    RAW --> CONV["BenchSpecWriter<br/>(writes sections 1, 5~10)"]
    R1 --> CONV
    CONV --> GATE["SPEC gate<br/>(spec.check + l1 round trip)"]
  end

  subgraph Core["2. Unattended pipeline run"]
    GATE -- "frozen spec.md" --> RUN["Run.execute()<br/>(auto_approve mode)"]
    RUN -- "chosen candidate" --> EMIT["emitted SV bundle<br/>(*.sv + cells)"]
  end

  subgraph Eval["3. External grading harness"]
    EMIT --> TB["run external TB<br/>(iverilog / Verilator / cocotb)"]
    EMIT --> LEC["formal equivalence and PPA<br/>(Yosys synth / lec)"]
  end
```

### Reuse of existing modules

| Needed function | Existing module reused | To add or extend |
| --- | --- | --- |
| extract ports, parameters, clock/reset from module header | `pipeline/importer/r1.py`, `extract.py` | extract L1 from the empty module declaration (`module top(...); endmodule`) in a benchmark prompt and fix clock/reset polarity automatically (unattended R2 answers) |
| L1 → SPEC sections 2~4 tables and round trip check | `pipeline/importer/spec_tables.py` | used as is (`section2`, `section3`, `section4`, `roundtrip_diff`) |
| natural language prompt → 10-section `spec.md` | `pipeline/agents/spec_writer.py`, `pipeline/spec/check.py` | add a `bench_spec_writer` prompt variant that writes the 10-section SPEC from **the benchmark's natural language prompt + `tables.md`** only, without original RTL (B5 RTL-BenchLS uses the existing `spec_writer` as is) |
| pipeline run and candidate selection | `pipeline/scheduler/run.py` (`Run`), `experiments/p8a/pilot.py` | add an unattended loop (`auto_approve`) that makes a decision automatically on `awaiting_approval` and continues |
| submodule (IP/cell) reuse (`cid005`, ChipVerilog) | `Run(..., cells=...)` and L1 `external` modules | pass the lower `.v`/`.sv` files provided by the benchmark as `cells` and link L1 references |
| synthesis, area, timing (PPA) and LEC grading | Yosys calls of `experiments/bench/common/runner.py` (`evaluate_ppa`, `yosys_lec`) | record cell count, combinational loops and LEC pass in the benchmark result JSON. STA (worst path delay): **T.B.D** |

---

## 3. Repository layout (additions)

```
rtl-factory/
├── BENCHMARK_PLAN.md
├── experiments/
│   ├── p8a/
│   └── bench/                      # benchmark evaluation framework
│       ├── README.md               # dataset download paths, run commands, result summary
│       ├── common/
│       │   ├── schema.py           # standard problem format (BenchItem: id, top, prompt, header_sv, cells, tb_info)
│       │   ├── to_spec.py          # header L1 extraction (r1 + spec_tables) + BenchSpecWriter call + spec.check gate
│       │   ├── runner.py           # unattended Run executor (auto_approve policy, quota resume, result aggregation)
│       │   └── metrics.py          # aggregate pass@1, per candidate (SV/Python) pass rate, agent calls, PPA (Yosys cell count)
│       ├── adapters/
│       │   ├── rtllm.py            # B1: RTLLM 2.0 loader and iverilog grading wrapper
│       │   ├── chipverilog.py      # B2: ChipVerilog loader (include/define handling, Standalone/Multi/Cross classification)
│       │   ├── realbench.py        # B3: RealBench loader and Verilator/Yosys grading wrapper
│       │   ├── cvdp.py             # B4: CVDP JSONL loader (cid003, cid005 filter) and Docker harness caller
│       │   └── rtl_benchls.py      # B5: RTL-BenchLS Round-Trip loader (port.py R1~R5 + Run + yosys_lec)
│       └── run_bench.py            # unified CLI entry point
└── tests/
    └── test_bench_adapter.py       # unit tests of adapter, unattended approval and grading flow with fake agents
```

---

## 4. Common module detailed design (`experiments/bench/common/`)

### 4.1 Standard problem record (`BenchItem`)

Every benchmark adapter normalizes the problems of its dataset into the common structure below.

```json
{
  "benchmark": "rtllm | chipverilog | realbench | cvdp | rtl_benchls",
  "id": "asyn_fifo",
  "category": "sequential | standalone | multi_module | cross_module | cid003 | cid005 | round_trip",
  "top": "asyn_fifo",
  "prompt_text": "full original natural language specification",
  "header_sv": "empty module declaring only ports and parameters, or header file path",
  "incdirs": [],
  "defines": {},
  "cells": ["paths of submodule .v/.sv files to reuse"],
  "reference_rtl": ["reference RTL paths (for RTL-BenchLS round trip input and grading. Not used as a header extraction hint either; isolated from generation agents)"],
  "eval": {
    "kind": "iverilog | verilator | cvdp_docker | yosys_lec",
    "tb_files": ["testbench.v"],
    "pass_pattern": "Your Design Passed|PASS"
  }
}
```

> [!IMPORTANT]
> **Reference RTL isolation principle:** even when a benchmark dataset includes reference RTL (`reference_rtl`), in B1~B4 it is never exposed to the work directory of `BenchSpecWriter` or any pipeline agent (Architect, Author, Verifier, Repair, Arbiter). Reference RTL is used only in B5 (initial SPEC extraction and final LEC grading of the RTL-BenchLS Round-Trip).

### 4.2 Input converter (`to_spec.py`: Prompt + Header → `spec.md`)

1. **Deterministic generation of L1 and section 2~4 tables:**
   - Feed the module declaration given by the problem (`header_sv`) to the extractor (`Extractor`) of `pipeline.importer.r1` to get ports (`ports`), parameters (`params`) and clock/reset candidates.
   - Parse the clock edge (`posedge`/`negedge`), reset polarity (`active-low`/`active-high`) and synchronous/asynchronous reset from the prompt body to fill R2 items automatically, and make the section 2~4 markdown tables (`tables.md`) with `pipeline.importer.spec_tables`.
   - If, as in ChipVerilog, macro constants of an external `` `include `` header are used in port widths, resolve them with the `-I` / `-D` features of `r1.py` and reflect them in L1.
2. **Writing the 10-section SPEC (`BenchSpecWriter`):**
   - A coding agent receives `template.md`, the frozen `tables.md`, the benchmark's `prompt_text` (and, for `cid005`/Cross-module, the port definitions of submodules) and writes `out/spec.md`.
   - Exit gate: `tools/pl.py spec_gate out/spec.md --tables tables.md --top <top>` passes (0 `pipeline.spec.check` errors + `roundtrip_diff` match).
3. **Original text preservation compensation (2026-11-14):** in 63 haiku 5.5 ChipVerilog cases, the SPEC was a median 27% shorter than the original, and
   modules where more than half of the bit field notation disappeared (or1200_cpu, sprs, du, qmem_top, wb_biu) and where almost all internal registers named by the original were dropped (fpu_addsub_pipeline, 3 of 208)
   all failed equivalence grading. Only `spec.md` reaches Architect and Author, so there was no way to recover the missing content, and the "undefined" allowance of the template
   was a sure failure in grading that compares every output (or1200_sprs `to_wbmux`). Compensations in priority order:
   - Original appendix: the full `prompt.txt` is appended automatically after the finished SPEC as `## Appendix A. Original specification` (`with_prompt_appendix`, kept after ext_fix too).
     The SPEC checker does not read below `## Appendix`. On conflict, SPEC sections 5~9 take priority.
   - No undefined outputs: leaving an output port value as `Undefined:` in sections 5~7 is a bench check `UNDEFINED_OUTPUT` error. The first value of a domain without reset and one-sided reset are exceptions.
     Defaults implied by the original (0 for unmapped or unselected, hold unless the write condition, 0 for reserved bits) are fixed as (required) and a [LESSON] is left.
   - Decode tables allowed: a `| condition | output |` table below a requirement line is seen as part of that requirement, and port names in table cells count as port references.
   - Registers and stage structure stated by the original: the `named_registers` of `notes.json` (numbered suffix identifiers) are all moved into the required structure of section 9.
   - Original coverage: if the share of the original's underscore identifiers, part bit ranges and numeric literals remaining in the SPEC (appendix excluded) is below 80%, after the first writing it is rewritten once
     with the missing list (`PROMPT_COVERAGE`; not checked under 10 tokens). Against the existing 63 cases, 17 were rewrite targets, catching items with large actual loss such as fpu_mul 4%
     and fpu_exceptions 23%.
   - Behavior flow subsection: the Processing Flow description of the original is moved to `### Behavior flow` of section 1 without summarizing.
   - SPEC reading guide (`docs/spec_reading_guide.md`): Author used to receive only one line "follow sections 5~7 and keep section 9" and guess the purpose of sections.
     It was replaced with a document stating purpose, motivation and binding force (contract, constraint, basis, reference) per section and the meaning of section 10 [LESSON] (estimated values, do not change), [SPEC review alarm] (intended non-standard structure,
     do not correct) and the appendix (original text, SPEC first on conflict), given as `spec_guide.md` to Author, Architect, Verifier, Repair, Arbiter and simulation model
     tasks. If a failure point is a LESSON estimate, Repair does not fix the IR but passes it to SPEC correction.
   - Rerun check (haiku 5.5, 3 cases): or1200_sprs fail→pass (to_wbmux undefined was fixed to default 0). or1200_mem2reg moved the decode table but
     chose default 0 for non-load lsu_op and failed (the reference passes memdata through, decoding only lsu_op[2:0]) → the default rule was split into "read multiplexing is 0, data transform
     paths pass through". fpu_round: the original gives only register names, not update expressions or stage positions, while the reference has a skewed structure of sign 0 stages, exponent 2 stages and fraction 3 stages,
     so it cannot be matched from the specification alone (classified as a dataset limit, not excluded).

### 4.3 Unattended execution policy (`runner.py`: `--auto-approve`)

So that bulk benchmark runs do not stop at human approval (`waiting_approval`), `runner.py` wraps `Run.execute()` and records auto-resolves by the rules below (the decider is recorded as `"bench_auto"` to keep the audit trail).

| Pending kind (`pending.kind`) | Condition | Automatic decision | Basis and safeguard |
| --- | --- | --- | --- |
| `expectation`<br>(expected value change approval) | Arbiter judges `test_wrong` and proposes a `patch` | **auto approve (`approve`)** | the Repair count rollback per approval is allowed only up to `max_auto_approves` (default 3) per candidate to prevent infinite loops |
| `repair_conflict`<br>(Repair conflict between submodules) | first conflict | **Architect restructure (`architect`)** | in the P8a experiment (`axis_async_fifo`), contract mismatch between modules was fundamentally solved by Architect restructuring |
| `repair_conflict`<br>(Repair conflict between submodules) | conflict again after restructuring | **assign the module to fix (`repair`)** to the one with the most remaining Repair count (`remaining > 0`) | after the restructure limit (default 1), try to converge within the remaining Repair budget |

### 4.4 Emitted RTL packaging and external grading (`eval_harness`)

1. When the pipeline ends with `pass`, the IR of all modules of the chosen candidate (`chosen`, e.g. `c0` or `c1`) is emitted as SV.
2. Even when the pipeline ends with `failed`, if there is a bundle among candidates where all final IRs exist, then as in [pilot.py](./experiments/p8a/pilot.py#L58-L75), **the emitted RTL of each candidate (`c0` SV, `c1` Python) is put into the external grader and pass is recorded for each** (`pass_pipeline_and_bench` vs `pass_bench_only`).
3. The emitted SV files and `cells` are gathered and the grader of each benchmark (`iverilog`, `verilator`, CVDP Docker, `yosys_lec`) is run; for passing designs the synthesized cell count is also collected with `evaluate_ppa` (Yosys synthesis and combinational loop check) (STA: **T.B.D**).

---

## 5. Step-by-step plan and completion criteria

```mermaid
flowchart LR
  B0["B0 · build common adapter<br/>to_spec · unattended runner · tests"] --> B1["B1 · RTLLM 2.0<br/>synchronous blocks (~35)"]
  B1 --> B2["B2 · ChipVerilog<br/>hierarchical practical IP (64)"]
  B1 --> B4["B4 · CVDP<br/>cid003 · cid005"]
  B2 --> B3["B3 · RealBench<br/>module · system IP"]
  B0 --> B5["B5 · RTL-BenchLS<br/>Round-Trip + Yosys LEC"]
```

---

### B0. Build the common benchmark adapter and unattended runner

Before loading benchmark datasets, build the common converter (`to_spec.py`), unattended approval loop (`runner.py`) and aggregator (`metrics.py`) and verify them with fake agents and one existing golden block.

#### Tasks
1. `experiments/bench/common/schema.py`: define the `BenchItem`, `BenchResult` data structures
2. `experiments/bench/common/to_spec.py`: module header SV + prompt text → `r1` extraction → `spec_tables` sections 2~4 → `BenchSpecWriter` agent call → `spec_gate` check
3. `experiments/bench/common/runner.py`:
   - run `Run` and on `waiting_approval` decide automatically by the rules of section 4.3 (`approve.py` API)
   - preserve state on `paused_quota` and support resume (`--resume`)
   - extract emitted RTL per candidate (`c0` SV, `c1` Python) and run `evaluate_ppa` (Yosys synthesis, combinational loops)
4. `experiments/bench/run_bench.py`: write the unified CLI with `--bench`, `--filter`, `--limit`, `--roles`, `--auto-approve`, `--resume`
5. `tests/test_bench_adapter.py`: write unit tests with fake agents covering header extraction → SPEC generation → unattended approval (1 expectation approval, 1 conflict restructure) → external TB grading

#### Completion criteria
- [ ] `pytest tests/test_bench_adapter.py` passes (whole flow verified with fake agents without LLM calls)
- [ ] given only the original header and description of the existing `axis_adapter`, `to_spec.py` makes a valid 10-section `spec.md` that passes `spec.check`

---

### B1. Apply RTLLM 2.0 (Sequential subset)

The synchronous design problems of **RTLLM 2.0**, which has the fewest external dependencies and can be graded immediately with `iverilog` only, are run as the first target to check adapter stability, base pass rate and PPA.

#### Tasks
1. implement `experiments/bench/adapters/rtllm.py`:
   - read `design_description.txt`, module header and `testbench.v` per problem from the RTLLM 2.0 directory and convert to `BenchItem`
   - classify automatically into synchronous (Sequential) designs with a clock port and purely combinational designs (`--subset sequential` by default)
   - compile and run the emitted `*.sv` and original `testbench.v` with `iverilog -g2012` and grade by the `"Pass"` / `"Passed"` string and exit code
2. run 5 pilot blocks (`asyn_fifo`, `pulse_detect`, `serial2parallel`, `fsm`, `traffic_light`) first and refine the `BenchSpecWriter` prompt
3. run all synchronous RTLLM 2.0 (~35) and generate the report (`build/bench/rtllm/summary.json`)
4. *(B1a, implemented)* 15 purely combinational problems (`--subset combinational`). `clkgenerator` is excluded (excluded scope of section 1)

#### Completion criteria
- [ ] 5/5 pilot blocks pass the SPEC conversion gate and external `testbench.v` grading works
- [ ] tables of syntax pass rate, functional pass rate (`pass@1`, SV candidate vs Python candidate), synthesis success rate and PPA (Yosys cell count) for all synchronous RTLLM 2.0 problems are recorded in `build/bench/rtllm/summary.json`

---

### B2. Apply ChipVerilog (64 hierarchical and mid/large IP targets)

The core strengths of this pipeline, **Architect hierarchy decomposition** and **submodule reuse**, are verified on **ChipVerilog** (64 targets of OR1200, FPU, MIPS-16, I2C, CORDIC).

#### Tasks
1. implement `experiments/bench/adapters/chipverilog.py`:
   - load the 64 targets by complexity class (`standalone`, `multi_module`, `cross_module`) and 5 IP families
   - connect the OpenCores style `` `include "timescale.v" `` and `` `define `` constant headers to `-I`, `-D` of `r1.py`, passing them as L1 parameters and `notes.json` (constant table of section 9 implementation constraints)
   - register the submodule files called by `cross_module` targets in `BenchItem.cells` and guide `BenchSpecWriter` to reflect submodule interface summaries in the SPEC
2. for targets with tristate pads such as `inout` ports (`sda`, `scl`) of the I2C family, check the `pad_top` wrapper of `pipeline/tb/gen.py` and the original TB connection
3. run representative targets per family, then expand to all 64

#### Completion criteria
- [ ] in each of `standalone`, `multi_module`, `cross_module`, at least 1 target passes end to end SPEC conversion → pipeline generation → original verification
- [ ] comparison of the number of Architect submodule decompositions, Repair convergence counts and final pass rates per complexity class (single vs multiple modules) is recorded in `build/bench/chipverilog/summary.json`

---

### B3. Apply RealBench (practical open source IP module and system levels)

Connect **RealBench**, whose specification document structure is closest to real in-house SPECs, and evaluate module level and system (Top) level generation.

#### Tasks
1. implement `experiments/bench/adapters/realbench.py`:
   - connect RealBench's per-IP specification (documents, port and register tables) and Verilator/Yosys grading harness to `BenchItem`
   - for IPs with register map tables, extract to CSV and link with `pipeline/spec/regmap.py` (`--regmap`)
2. run module level and system (multi-module) level tasks separately and grade with the original Verilator testbenches and formal verification scripts

#### Completion criteria
- [ ] the RealBench adapter converts specification and register tables into a 10-section `spec.md` that passes `spec.check`
- [ ] the pipeline generated RTL passes the RealBench grading harness on representative module and system level IPs and results are recorded in `build/bench/realbench/summary.json`

---

### B4. Apply CVDP (`cid003` Spec-to-RTL and `cid005` Module Reuse)

Extract the RTL generation categories matching this project (`cid003`, `cid005`) from NVIDIA's **CVDP** dataset and evaluate with the official Docker container harness.

#### Tasks
1. implement `experiments/bench/adapters/cvdp.py`:
   - filter only `cid003` and `cid005` problems from the CVDP JSONL (`nonagentic_code_generation_no_commercial.jsonl`, `agentic_code_generation_no_commercial.jsonl`)
   - separate the target Top module header and the existing modules to reuse (`cells`) from the problem context (`/code/docs`, `/code/rtl`)
   - place the `*.sv` files emitted by the pipeline according to the `/code/rtl/` structure of the CVDP evaluation workspace, then call CVDP's Docker based `cocotb` / `iverilog` grading script and collect pass
2. run 10 `cid003` pilots and 5 `cid005` pilots first to check container integration, then expand to the full set

#### Completion criteria
- [ ] the `cid003` (standalone generation) and `cid005` (existing module reuse) pilot sets run unattended from SPEC conversion to CVDP Docker grading
- [ ] pass rates and failure cause classification (SPEC conversion failure, internal verification failure, external CVDP TB failure after passing internal verification) per category (`cid003`, `cid005`) are recorded in `build/bench/cvdp/summary.json`

---

### B5. Apply RTL-BenchLS (`Round-Trip Reasoning` + Yosys LEC)

The `Round-Trip` track of **RTL-BenchLS**, evaluated by formal equivalence (LEC) without hand-written testbenches, connects directly to the already implemented **P11 (`pipeline/scheduler/port.py`)** and **`yosys_lec`** grading.

#### Tasks
1. implement `experiments/bench/adapters/rtl_benchls.py`:
   - take RTL-BenchLS's verified original Verilog designs (`gold.v`) as input, extract L1 with `pipeline.importer.r1` and answer `r2` automatically
   - without running the whole Porter (R3~R4), give the original RTL, `tables.md` and the `refsim` tool to `SpecWriter` (`pipeline/agents/spec_writer.py`) to generate a 10-section `spec.md` (R5 light path)
   - run `Run` unattended with only the generated `spec.md` (without original RTL) and emit the regenerated RTL (`gate`)
   - judge formal equivalence of original RTL (`gold`) and regenerated RTL (`gate`) with `yosys_lec` (Yosys `equiv_make` + `miter` sequential BMC)
2. if needed, turn on the P11 R6 loop (on mismatch extract counterexample stimuli and have Arbiter judge `spec_gap` or `regen_defect`) and measure both single round trip (`pass@round1`) and round trip after SPEC correction (`pass@r6`)

#### Completion criteria
- [ ] the whole process `SPEC extraction → unattended regeneration → Yosys LEC equivalence proof` runs automatically from one original RTL without external testbench files
- [ ] the single round trip equivalence proof rate and the rate after P11 R6 (SPEC correction) on the sample set are recorded in `build/bench/rtl_benchls/summary.json`

---

## 6. Metrics collected and report format

All benchmark run results are left as `build/bench/<benchmark>/summary.json` and a markdown report (`summary.md`), recording the metrics below in common.

1. **Pass rate per stage:**
   - `spec_gate_pass`: success rate of benchmark problem → 10-section `spec.md` conversion
   - `pipeline_pass`: convergence rate of pipeline internal verification (E1 lint + E2 Verifier reference model)
   - `bench_pass_chosen`: share of the final chosen candidate (`chosen`) passing the original benchmark grading (TB or LEC) (**official `pass@1`**)
   - `bench_pass_any`: share where at least one of the candidate bundle (`c0` SV, `c1` Python) passes the original benchmark grading
2. **Language and agent cost comparison (P8a extension):**
   - external benchmark pass rate, mean Repair count and translator check (`pyequiv`) pass rate of the SV fragment candidate (`c0`) vs Python fragment candidate (`c1`)
   - mean agent calls per problem (`agent_runs`), time taken (minutes), number of unattended approvals (`expectation` approval, `architect` restructure)
3. **Error source classification (when external TB fails after internal pass):**
   - `spec_omission`: the external TB requires implicit behavior not written in the original benchmark prompt
   - `converter_gap`: it was in the prompt but `BenchSpecWriter` dropped it while moving it into `spec.md`
   - `verifier_miss`: a corner case that was in `spec.md` but missed by both Verifiers of the pipeline
4. **Synthesis and physical metrics (PPA):**
   - Yosys synthesis pass rate, gate cell count (`cells`), 0 combinational loops confirmed (`evaluate_ppa`). Worst path delay (STA): **T.B.D**
