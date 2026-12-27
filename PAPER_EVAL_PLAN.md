# PAPER_EVAL_PLAN

2026-11-16 · Evaluation design of the rtl-factory paper (benchmark composition, compared engines, protocol) and the plan to fix harness defects to be finished before it.
Source material: `build/bench/chipverilog_paper_protocol/{REPORT,RTLF_PAPER_FORMAT}.md`, `build/bench/OTHER_BENCH_SUMMARY.md`,
`build/bench/COMPARE_pymtl_rtl_factory.md`, `BENCHMARK_PLAN.md`.

## 1. Claims the paper will show (hypotheses)

The evaluation tables are designed to confirm or refute the claims below one by one. A single pass rate cannot show H2~H4.

| ID | Claim | Confirming experiment |
| --- | --- | --- |
| H1 | With the same model and input, rtl-factory has a higher functional pass rate than existing engines | main result table (T1 of section 5) |
| H2 | The difference is due to structure (SPEC, IR, verification, Repair), not to more calls | cost matched comparison (T2), component removal (T3) |
| H3 | The gain grows with longer and more ambiguous specifications or more complex sequential behavior. Conversely there is a loss on hierarchical IPs whose original text is detailed to implementation level | analysis by difficulty and type (T4) |
| H4 | Benefits outside pass rate: SPEC and IR traceability remain per result, internal verification verdicts match external verdicts, and synthesizable RTL results | rtl-factory specific metrics (T5) |

In results so far H1 appears only on RTLLM (+6%p) and is the opposite on ChipVerilog (17 tasks for haiku standalone pass@5 vs 12 for the pipeline).
For review it is better to write the "loss" side of H3 as a limitation instead of hiding it.

## 2. Benchmark composition

### 2.1 Main evaluation (compile + simulation verdict)

| Track | Problems | Grading | What this track shows | Note |
| --- | --- | --- | --- | --- |
| **CVDP v1.1.0** `cid003` + `cid005` | 150 (2 defects excluded) | official cocotb harness (without Docker) | industrial specification → RTL, module reuse. **Main discriminating track** | reference RTL not public. Only 8 problems have headers, so HeaderWriter is needed, and all engines get the same header |
| **RealBench** | 64 (60 modules, 4 systems) | original Verilator TB (compared with reference model) | long document specifications + figures, system integration. **The track where the SPEC step effect should show best** | distributed encrypted, so least training contamination |
| **ChipVerilog-TB** | 12 | self-checking TB path of the official `formal_equivalence.py` | simulation verdict on public IP (OpenCores) | mips_16 7, fpu 3, cordic, i2c_master_top. Small and skewed, so kept as **auxiliary track** |
| **RTLLM 2.0** | 50 | original `testbench.v` (iverilog) | basic ability, regression check | saturated (standalone 80%). Not used as evidence for claiming differences |

276 problems in total. Results are reported per track. Since problem counts differ, a pooled mean is dragged by CVDP, so only a single macro average is given.

### 2.2 Auxiliary evaluation (equivalence verdict, appendix)

| Track | Problems | Grading | Use |
| --- | --- | --- | --- |
| ChipVerilog-EQ | 47 (64 − 5 defects − 12 TB) | official tool Yosys equivalence | strict verdict down to cycle accuracy. Hierarchical IP (or1200) results are only here |
| ChipVerilog paper protocol | 64 | official tool | direct comparison with Table 4 of the ChipVerilog paper (already done: standalone haiku and sonnet 5.5) |
| RTL-BenchLS round trip | 335 | Yosys LEC | reverse (RTL→SPEC→RTL) ability. Separate section |

### 2.3 Managing the defect and caution list

- Exclusion and caution marks per problem use only `exclude` and `flagged` of `experiments/bench/datasets.json`. They are printed as is in the paper appendix.
- The list of 12 ChipVerilog-TB problems and the 4 problems with print-only TBs (IF_stage, mips_16_core_top, register_file, or1200_top) are kept as `flagged`.
- Self-grading that puts all references (where present) as candidates is run once per track and recorded. Already done for ChipVerilog.

## 3. Compared engines

| Engine | Description | Role |
| --- | --- | --- |
| E0 standalone generation | original + header → 1 model call (`--mode standalone`) | baseline |
| E0-k cost matched standalone | sample E0 independently as many times as rtl-factory's mean calls per problem and pick a compiling one (the grading TB is not used to select) | H2: isolate the call count effect |
| E1 SPEC guided standalone | SpecWriter → a single Author writes SV (same structure as pymtl `spec_guided`) | H2: effect of the SPEC step alone |
| **E2 rtl-factory** | IR pipeline (Architect → Author c0/c1 → Validator → emit → Verifier → Repair) | proposed framework |
| E3 ACE-RTL, E4 MAGE, E5 VeriGraphi | external engines of the pymtl comparison experiment | comparison with prior work |

- **Same base model:** in principle all engines run with the same model. One main model (sonnet 5.5 medium recommended) runs everything, and an auxiliary model (haiku 5.5) repeats only CVDP and RealBench.
  If an external engine is tied to a specific API, attach a model adapter; if not possible, report that engine separately in an "original authors' settings" column.
- **Same grader:** the `run_sim.sh` of the pymtl comparison experiment has lenient verdicts (PASS on compile only, PASS on lint) and is not used. The output RTL of all engines is regraded with the official per-track grader of this repository.
- **Same input:** give only the original specification, header, include and provided cells. The "additional engineering guidance" added by converted versions is not included, or included identically for all engines.

## 4. Execution protocol

1. **5 independent runs:** each engine runs 5 independent times per problem and syntax/function pass@1·pass@5 are computed from the 5 final outputs (the same unbiased estimator as the ChipVerilog paper).
   For rtl-factory one run is one final output. Internal candidates c0/c1 are aggregated separately and used in T5.
2. **Grading TB not exposed:** main results use no external TB feedback (external TB correction, external_repair, `skip_verifier` loop using official grading as E2 verdict).
   External TB correction results are kept separately in an "oracle feedback" column in the appendix.
3. **Cost records:** record agent calls, input/output tokens and wall time (excluding usage limit waits) per problem. `bench_result.json` now has call count and minutes but no tokens (D9 of section 6).
4. **Fixed grading environment:** record versions of iverilog, Verilator, Yosys, cocotb. For ChipVerilog the published tool's verdict logic differs from the paper cache, so existing engine results are also regraded in the same environment (already confirmed: no verdict difference between Yosys 0.62 and 0.70).
5. **Failure classification:** split into compile failure / functional failure / SPEC failure / no candidate / grading tool error / timeout; grading tool errors are excluded from engine performance and shown separately.

## 5. Paper table layout

| Table | Content |
| --- | --- |
| T1 main results | tracks (4) × engines: syntax pass@1·@5, function pass@1·@5 (main model) |
| T2 cost matched | E0-k vs E2 at the same call and token budget. Mean cost per problem and pass rate |
| T3 component removal | remove one at a time from E2: SPEC step (original directly → IR), Architect split, Verifier, Repair, 2 candidates → 1, Python candidate. On CVDP + RealBench |
| T4 difficulty and type | reference and specification length bins, number of submodules (0/1/2+), sequential/combinational, per track |
| T5 rtl-factory specific | agreement of internal Verifier verdicts with external verdicts (false positives and misses), synthesis success rate and cell count, SPEC review alarms and human confirmation requests, distribution of failure causes |
| Appendix | ChipVerilog paper protocol comparison, ChipVerilog-EQ, RTL-BenchLS, oracle feedback results, data defect list |

**Statistics:** paired McNemar test per problem (E2 vs each engine), bootstrap 95% confidence intervals of pass@1. 2 models × 6 engines × 5 runs is a large execution volume. In step 3 of section 7 only the main model is run first.

**Contamination:** ChipVerilog (OpenCores) shows traces of memorized originals (the passing fpu_round code matches the original down to statement order). Original similarity (token n-gram overlap) is measured per passing candidate and put in the appendix.

## 6. Harness defect fix plan

Defects found in the 11-07~09 ChipVerilog 64 task run and confirmed afterwards. State is as of the 2026-11-16 code.

| ID | Defect | Impact (basis run) | State | To do | Completion check |
| --- | --- | --- | --- | --- | --- |
| D1 | a module with the same name as a reusable cell is defined twice in the candidate file and compile fails | 8 ChipVerilog cross_module tasks | **in code** (`dedupe_modules` used by ChipVerilog, RealBench, CVDP grading) | confirm by only regrading the saved candidates of the 8 tasks. Add a regression test | none of the 8 tasks is compile_fail |
| D2 | memory arrays of emitted RTL become Yosys `$mem_v2` and the official equivalence check errors | 12 ChipVerilog tasks (EQ track only) | open | add an emitter option "expand small arrays into registers" and turn it on only in the EQ track. Alternatively apply the same `memory_map` preprocessing to all engine candidates and state it in the appendix. Main evaluation (TB track) unaffected | regrading the 12 task candidates gives 0 equivalence_error |
| D3 | trying to emit an external module aborts verification | 1 task if_stage (held) | **in code** (verify refers to rtl_files for external) | rerun if_stage | reaches grading without emit error |
| D4 | SPEC failure due to header extraction failure | 3 tasks fpu (cell redefinition), i2c_master_bit_ctrl (mixed synchronous and asynchronous reset), or1200_top (identifier) | unconfirmed | run only the SPEC step of the three tasks with current code (`--mode spec`). Remaining failures: fix header extractor or mark `flagged` | SPEC gate passes |
| D5 | no candidate (Author/Repair cannot make IR) | 6 tasks (2 i2c, 2 mips, 2 or1200) | cause not analyzed | classify Validator rejection reasons from task logs and split harness problems (missing input, cell connection) from model failures | write a cause table, fix harness causes |
| D6 | print-only TBs counted as verdict basis | ChipVerilog 16 TB → 12 actually judgeable | open | apply the official tool's `tb_is_self_checking` verdict to `chipverilog_tb_files` and remove from SPEC correction and Repair basis | test: 4 TBs excluded |
| D7 | unfixable failures (grading tool errors, duplicate definitions) are also given to Repair, wasting calls | in the 11-09 run 20 tasks used up to the Repair limit | open | classify external verdict results into "candidate defect / grading environment defect" and do not Repair the latter but leave as review | 0 Repair calls for grading error candidates |
| D8 | ChipVerilog input is the pymtl converted version (original + additional guidance) | not comparable because input differs from standalone generation | open | add an original `description.txt` input mode to the ChipVerilog loader and use only that in the paper experiment | E0 and E2 input text identical on the same task |
| D9 | token usage not recorded | T2 cost comparison impossible | open | collect input/output tokens from agent run results and sum into `bench_result.json` | token column in summary table |
| D10 | external engine results judged by lenient grading (`run_sim.sh`) | inflated, e.g. 27 → 20 on 28 pymtl comparison tasks | confirmed | script to regrade external engine outputs with the official per-track grader | all engines use the same grading function |
| D11 | only results from before the original preservation compensation and SPEC reading guide | ChipVerilog 64 task results predate the 11-14 improvements | in code, not rerun | rerun once after reflecting D1~D8 | – |

### 6.1 Step 1 results (2026-11-16)

| ID | Result |
| --- | --- |
| D1 | confirmed. Regrading 15 candidates of 8 tasks of the 11-09 run with the current grader: compile failures 15 → 1 (the remaining one is a candidate defect, dmmu_top c0). But 9 changed to `equivalence_error`/`equivalence_timeout`, so **D2 is the next bottleneck** |
| D2 | not started. The regrading above confirms the impact has grown (9 of 15 cross_module candidates) |
| D3 | confirmed in code. if_stage header extraction normal. Rerun in the step 2 pilot |
| D4 | fpu: if slang rejects only the provided cell (port redeclaration in fpu_div.v), fixed to extract the header without the cell. i2c_master_bit_ctrl: solved by D12. or1200_top: the original description.txt uses the undeclared parameter `ppic_ints` in a port width, recorded as a dataset defect in `flagged.header_defect` |
| D5 | cause classification: 2 i2c = header conversion defect (D12, fixed), ex_stage = reusable cell connection (current code changes cells to external, needs rerun), data_mem = IR cannot express asynchronous read memory (V8, pipeline limit), or1200_immu_top = Author failure (model), or1200_iwb_biu = multi-clock wire domain verdict (V8, pipeline limit) |
| D6 | done. Same self-check verdict as the official tool. Only 12 of 64 tasks have TB basis |
| D7 | done. If the official verdict is `equivalence_error`, `equivalence_timeout`, `reference_fail` or a tool error, no Repair; stop with a `GRADER_DEFECT` review |
| D8 | done. `run_bench --prompt-source raw` inputs only the original description.txt |
| D9 | done. Turned on JSON output in the claude agent settings and summed tokens and cost into task records, `bench_result.tokens` and `tokens_total` of `summary.json` |
| D12 (new) | pymtl converted headers differ from the original in 3 i2c tasks (missing ports, prose words used as ports). Headers rebuilt from original declarations + port description section. On the same tasks also fixed taking the 16-bit `clk_cnt` as a clock and the synchronous `rst` as a domain reset (multi-bit ports are not clocks, synchronous/asynchronous of the port description line takes priority, with several resets on one clock the asynchronous one is the domain reset). Header extraction results of 50 RTLLM, 64 ChipVerilog, 64 RealBench compared with previous code: no change except the intended 4 tasks |
| D13 (new) | original TBs read internal names by hierarchical path (`uut.dmem.ram`, `uut.reg_array`, `uut.pc`). Changed the SPEC reading guide, Architect and Author guidelines to "use the original names as is", and had "instantiated as X" of the original moved to `notes.named_instances` in SPEC section 9 |
| D14 (new) | header `define put at the end of the Block Top file in the rtl-factory emission step (the grader does not edit candidates). The cordic TB compile failure first seen was due to regrading without cells; with current code the cells define the same macros so it passed originally too. Kept so that emitted RTL is self-complete |

On fairness, the "clock and reset hint extraction from reference RTL" pointed out in pymtl is already absent from this repository (confirmed).

### 6.2 Second fix plan (2026-11-17, reflecting the review of `build/bench/CHIPVERILOG_IMPROVEMENTS.md`)

Basis: pymtl's ChipVerilog run (gemini-3.8-flash-low, `--skip-verifier --include-defects`, 18 of 64 tasks done).
That run is a reference feedback condition using official grading as Repair verdict, and the pymtl code lags this repository.
So each defect is rechecked with the current code of this repository before fixing. The principles are as in section 6: no rules tailored to a specific benchmark or problem,
the grader does not edit candidates, and information from references does not enter the generation loop of main results.

| ID | Defect | Check in this repository | Fix | Not done | Completion check |
| --- | --- | --- | --- | --- | --- |
| E1 | if only external cells have `` `timescale ``, mixing with internal stub cells and emitted RTL fails Verilator `TIMESCALEMOD` under `-Wall` (pymtl fpu c1 translator check) | to reproduce. Lint is `-Wall` with no default timescale option | give `--timescale 1ns/1ps` (default for modules without timescale) to the lint and simulation builds of `pipeline/verify/run.py` and the `pyequiv` build arguments. Timescales set by cells are kept | warning exceptions such as `-Wno-TIMESCALEMOD` (lint principle: no waivers), forced `` `timescale `` insertion by the emitter | lint and pyequiv test passes for the combination of cell with timescale + stub cells + emitted RTL |
| E2 | if a macro used by the header exists only in the `` `include `` of a provided cell, header extraction fails (pymtl if_stage `PC_WIDTH`) | **already passes**: cells compile before the header so the cell's include defines the macro. But on the "re-extract without cells if cell rejected" path of D4 in 6.1 the macro disappears | when the header refers to a macro, `extract_header_l1` supplements in front of the header the `` `include `` lines of cell files not in the header (same way as the timescale supplement). The re-extraction path uses the same header | use of include from the reference directory | extracting if_stage without cells also gives 5 ports. RTLLM, ChipVerilog, RealBench header extraction results unchanged (same comparison as D12 of 6.1) |
| E3 | Architect puts external cells in Block Top and omits wiring to the control module. Cell outputs connect nowhere (pymtl fpu) | needs reproduction (in the 11-09 run of this repository fpu stopped at the header step, solved by D4 of 6.1) | add a static rule to the Architect exit check (`architect.check`): reject and return the reason if all output ports of an `external` instance under Block Top are unconnected, or if a cell output reaches no module input or Block Top output. Put into the task guideline "connect external cell outputs to the module inputs that use the result or to Block Top outputs" | putting cell or task names into the guideline | test rejecting a Block Top IR with missing wiring; normal IR passes |
| E4 | Architect splits a single pipeline arithmetic unit into two modules and register stage positions diverge from the SPEC (pymtl fpu_sub) | needs reproduction | do not block splitting itself; check by contract: the sum of the stage allocation (per module latency) of Architect `contracts` must equal the latency of SPEC section 6, and no register stage absent from the SPEC is placed on boundary signals. If the sum differs, reject at the Architect gate. Put into the guideline "do not change the SPEC's stage count by module boundaries" (turning the principle already in the Architect item of the SPEC reading guide into a check) | limiting to 1 submodule when `standalone` (a rule tied to ChipVerilog classification that conflicts with the hierarchy decomposition claim) | test rejecting a split with stage sum 3 for a SPEC with section 6 latency 2 |
| E5 | for originals that only indirectly state latency, SpecWriter fixes section 6 latency to 1 and fails equivalence grading (pymtl fpu_exceptions, fpu_round) | the same tendency in the 11-09 run (fpu_exceptions reference 1 stage, generated 3) | **reinforce on the side without feedback**: estimate `stage_depth_hint` more widely from stage descriptions of the original (stage numbered registers, "registered on the next cycle", "N-cycle latency", staged processing order), and leave the estimated latency in section 10 [LESSON] with its basis. Add a warning to the SpecWriter check "the original describes register stages but section 6 latency is 'implementation dependent' or smaller than described" | putting into main results a loop that fixes the SPEC from equivalence failures, unproven outputs or Repair's INTERFACE_CHANGE diagnosis (it is information obtained by comparison with reference RTL, hence reference feedback). If included, run only as the "reference feedback" appendix condition | hint test per example of original stage descriptions. Table comparing section 6 latency of ChipVerilog fpu family SPECs with the original |
| E6 | 120 s timeout of the official tool's equivalence check (pymtl fpu_add) | with D7 of 6.1 no longer Repairs; stops as grading defect | count `equivalence_timeout` separately in the grading defect column in result aggregation (common to all engines) | changing the official tool time limit (differs from paper grading conditions) | grading defect count column in summary table |
| E7 | pymtl lacks the fixes of this repository (i2c header, `clk_cnt` clock misjudgment etc.) | confirmed | sync all of commit fee1140 and E1~E6 into pymtl `src/rtl_factory/`. After syncing compare that there is no difference in `pipeline/`, `experiments/bench/` between the two repositories other than the pymtl wrapping layer. Use the default agent timeout of 1500 s | mixing the 900 s timeout of pymtl experiment settings into result interpretation | diff of the two repositories has only the known wrapping layer |

Order: E1·E2 (small and independent) → E3·E4 (Architect gate, tests first) → E5 (SpecWriter hint) → E6 (aggregation) → E7 (sync) → rerun ChipVerilog in pymtl with
`--prompt-source raw` and internal Verifier condition (no reference feedback) to confirm the effect of E3~E5. Only the last step costs agent calls.

#### 6.2 Results (2026-11-17, this repository)

| ID | Result |
| --- | --- |
| E1 | reproduced then fixed. If only some files have `` `timescale ``, its value is given as the `--timescale` default of lint, simulation and translator check builds (`verify.run.mixed_timescale`). If all or none have it, as before. No warning exceptions |
| E2 | if the header uses a macro, the findable `` `include `` lines of cells are placed before the header. if_stage gives the same ports without cells. Header extraction results of the three benches: only the error line number of or1200_top (already marked defective) changed |
| E3 | Architect check `dangling_instances`: rejects an instance with no output connected. Wiring rule added to the task guideline |
| E4 | Architect check `stage_budget_errors`: if SPEC section 6 sets a fixed latency N and there are connections between submodules, the `stage_budget` sum of `contracts.json` must be N. The existing 114 ChipVerilog and RTLLM SPECs do not fix a single latency in section 6, so the check is not turned on (no false rejection) |
| E5 | `latency_hint`: estimates the minimum stage count from fixed latency phrases or Stage-N notation of registers (fpu_exceptions 3, fpu_mul 9, fpu_addsub_pipeline 22, fpu_mul_pipeline 21, or1200_mult_mac 3). Checking the references the lower bound is right (fpu_exceptions reference is out_0~out_2 + out = 4 stages). The SpecWriter first writing check `LATENCY_HINT` asks for a rewrite only if section 6 does not fix the latency or it is below the lower bound (no value forced) |
| E6 | added `counts.grader_defect_items` of `summary.json` and a summary table line |
| E7 | synced `pipeline/`, `experiments/bench/` (→ `bench/`), `docs/`, `config/` into pymtl `src/rtl_factory/` (18 files). Since the last sync (d53a5e5) the only pymtl specific edit is the path setting of `bench/run_bench.py`, kept as is. After syncing only that file differs. Confirmed in pymtl ChipVerilog original input, 12 self-checking TBs, i2c header restoration and reset verdict behavior. Not committed to pymtl |

## 7. Schedule (order and completion criteria)

| Step | Work | Completion criteria | Expected cost |
| --- | --- | --- | --- |
| 1 | confirm defect fixes D1·D3, implement D6·D7·D8·D9, regression tests | tests pass, D1·D3 regrading confirmed | almost no agent calls |
| 2 | self-grading (CVDP omitted as it has no references) + pilot: 5 problems per track × E0·E2 once | grading path runs to the end for all engines | small |
| 3 | T1 with the main model (E0, E1, E2 × 276 problems × 5 runs) | T1 table complete | the largest. E2 alone about 10 calls per problem × 5 runs |
| 4 | run external engines E3~E5 and regrade with official graders | external engine columns added to T1 | pymtl environment |
| 5 | T2 cost matched (E0-k), T3 removal experiment (CVDP + RealBench, from 1 run each) | T2·T3 tables | medium |
| 6 | T4·T5 analysis, statistical tests, appendix (EQ track, after D2) | all paper tables | mostly analysis |

To reduce step 3 usage, do E2's 5 repetitions first on CVDP + RealBench, start RTLLM and ChipVerilog-TB at 3 and increase only where the difference is unclear.

## 8. Decisions needed

1. Main model (sonnet 5.5 medium recommended) and auxiliary model.
2. Whether external engines (ACE-RTL, MAGE, VeriGraphi) can run with the same model. Checking adapters in the pymtl environment is needed.
3. Whether to put ChipVerilog-EQ in the body or the appendix. Depends on whether D2 is solved.
