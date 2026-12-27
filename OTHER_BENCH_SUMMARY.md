# Summary of results for benchmarks other than ChipVerilog

2026-11-16 · Collected from the run records in `build/bench/` (`summary.json`, logs). Nothing was newly run.

## 0. State per dataset

| Dataset (BENCHMARK_PLAN) | State | Representative run |
| --- | --- | --- |
| **RTLLM 2.0** (50 problems) | full run completed | `rtllm_full_sonnet55_medium` (2026-10-31 ~ 11-04) |
| **RTL-BenchLS** round trip (B5, separate track) | partial run. 132 of 335 problems | `rtl_benchls_slice01_sonnet55_medium_lecloop` (~11-06) |
| **RealBench** (64) | only adapter and grading ready. **No run results** | – |
| **CVDP v1.1.0** (152) | only adapter and grading ready. **No run results** | – |

## 1. RTLLM 2.0 (50 problems, original `testbench.v` + iverilog)

### 1.1 Overall

| Condition | Model | Final output pass (pass@1) | Any candidate | After external TB correction (final / any candidate) | Calls per problem | Minutes per problem |
| --- | --- | --- | --- | --- | --- | --- |
| **Standalone generation** (original + header, 1 call) | sonnet 5.5 medium | 40/50 (80%) | 40/50 | – | 1 | 0.3 |
| **rtl-factory** (2 candidates SV and Py, internal Verifier) | sonnet 5.5 medium | **43/50 (86%)** | 44/50 (88%) | 45/50 (90%) / 49/50 (98%) | 11.2 | 3.1 |
| rtl-factory, only SPEC sonnet | SPEC sonnet 5.5 + rest haiku 5.5 | 38/50 (76%) | 42/50 (84%) | (before correction was added) | 7.4 | 6.0 |
| rtl-factory, SPEC sonnet (previous version) | all sonnet 5.5 | 38/50 (76%) | 44/50 (88%) | (before correction was added) | 8.3 | 3.5 |

- The key comparison is standalone generation 80% vs rtl-factory 86% with the same model (sonnet 5.5): **+6%p**. By candidate it is 88%, and with external TB correction the final is 90%.
- External TB correction is the result of fixing the SPEC based on RTLLM testbench results and rerunning. It saw the grading TB, so it is not included in pass@1.
- The two rows below (10-28, 10-29) are code from before external TB correction, golden selection and SPEC rule improvements.
- The first `harness` run of the same day (10-31) was judged invalid because 36 problems ended in failure within 1 minute, and was rerun as `harness_r2`. The 8/50 of the first run is not in the table above.
- Per candidate (r2): SV candidate functional pass 85.7% (49 problems), Python candidate 85.7% (49 problems). The simulation model path passed both of its 2 problems.

### 1.2 Failed problems

| Problem | Standalone | rtl-factory (r2) | Note |
| --- | --- | --- | --- |
| asyn_fifo | ✗ | ✗ | both conditions fail. Handled separately in the external TB correction experiment (worst*) |
| fixed_point_adder | ✗ | ✗ | both conditions fail |
| freq_divbyodd | ✗ | ✗ | both conditions fail |
| serial2parallel | ✗ | ✗ | both conditions fail. Final pass after external TB correction (`rtllm_extfix`) |
| multi_pipe_8bit, synchronizer, alu | ✓ | ✗ | only rtl-factory fails |
| fixed_point_substractor, ring_counter, fsm, freq_divbyfrac, pulse_detect, clkgenerator | ✗ | ✓ | only rtl-factory passes |

### 1.3 Earlier run on 35 problems (synchronous subset) (reference, 2026-10-23 ~ 26)

| Condition | Final pass | Any candidate |
| --- | --- | --- |
| standalone generation (`rtllm_standalone`) | 34/35 (97.1%) | 34/35 |
| rtl-factory (`rtllm_harness`) | 20/35 (57.1%) | 30/35 (85.7%) |

These are results with the initial harness. The SPEC rules and selection logic were fixed afterwards to give the results of 1.1. Model settings follow the roles settings of each run.

## 2. RTL-BenchLS round trip (B5, Yosys equivalence)

Extract a SPEC from the original RTL, rebuild the RTL from that SPEC only and check equivalence with the original.

| Run | Model | Problems | SPEC generated | Single round trip equivalent (pass@round1) | After SPEC correction (R6) | Calls / minutes per problem |
| --- | --- | --- | --- | --- | --- | --- |
| slice01 (LEC loop) | sonnet 5.5 medium | 132 / 335 (stopped midway) | 123/132 (93.2%) | **111/132 (84.1%)**, of which 12 confirmed by BMC only | 111/132 (correction had no effect) | 6.6 / 4.8 |
| pilot (harness) | sonnet 5.5 medium | 6 | 6/6 | 4/6 | 4/6 | 11.7 / 12.3 |
| pilot (standalone) | sonnet 5.5 medium | 6 | 6/6 | 4/6 | – | – |

- Equivalence grading uses Yosys (`equiv_*` induction, miter + sat on failure). It differs from the official grading (JasperGold SEC, Conformal LEC).
- slice01 stopped at the 132nd of 335 problems. The other 203 were not run.

## 3. Summary

1. **RTLLM 2.0:** with sonnet 5.5 rtl-factory reaches 86%, 6%p above standalone generation at 80%. It solves 6 problems standalone could not and misses 3 that standalone solved.
2. **RTL-BenchLS:** single round trip equivalence is 84.1% over 132 problems. The SPEC correction loop made no additional problem pass.
3. **RealBench, CVDP:** not yet run. Two of the 4 datasets fixed on 11-13 have no results.
4. **Contrast with ChipVerilog:** on the saturated RTLLM rtl-factory is better than standalone, but on ChipVerilog (haiku) it is lower than standalone generation (`chipverilog_paper_protocol/RTLF_PAPER_FORMAT.md`).
   On large IPs with submodules, harness defects and SPEC loss grow.
