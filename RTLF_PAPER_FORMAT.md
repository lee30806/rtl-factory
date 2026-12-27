# rtl-factory ChipVerilog results — experiment format of the paper (arXiv 2607.13079)

2026-11-16 · Arranged in the same format as the paper's Table 3 (per task), Table 4 (mean pass@k), Table 5 (by number of submodules) and Figure 2 (by reference length).

## 0. Comparison conditions (read first)

| Item | The paper's 3 models | Standalone generation (our haiku and sonnet 5.5) | rtl-factory + haiku 5.5 |
| --- | --- | --- | --- |
| Run | paper cache | 2026-11-14~15 | 2026-11-07~09 (`chipverilog_haiku55_medium_skipver`) |
| Input | description.txt | description.txt (paper prompt as is) | pymtl CVDP converted version (original + extra guidance) + include + reusable cells |
| Candidates per task | 5 (independent) | 5 (independent) | 2 (c0 SV, c1 Py) + 1 chosen result |
| Feedback | none | none | **official grading results given to Repair as external verdict (reference used)** |
| Grading | paper environment (Yosys 0.62) | official tool, local (Yosys 0.70) | official tool, local (Yosys 0.70) |

- The rtl-factory row has n=2, so there is no pass@5. pass@1 and pass@2 are computed with the same estimator, and the pass rate of the RTL the pipeline finally chose is listed separately.
- Because the feedback condition differs, the rtl-factory row cannot be ranked against the paper rows. The key point is that it is lower than standalone generation even though it received feedback.
- This run is from **before** the SPEC original-text preservation compensation (2026-11-14) and the SPEC reading guide. Of 3 problems rerun afterwards, or1200_sprs passed (not included in this table).
- Local grading is slightly stricter than the paper cache. Regrading the paper candidates lowers Claude's functional pass@1 from 17.50 to 16.88. The cause is not the Yosys version but the TB verdict logic of the published tool (section 2 of `REPORT.md`).

## Table 4 format: mean pass@k (64 tasks)

| Model | Candidates n | Syntax pass@1 | Syntax pass@n | Function pass@1 | Function pass@n | Final output function pass |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Opus 4.5 (paper) | 5 | 78.75 | 96.88 | 17.50 | 35.94 | – |
| GPT-5.4 (paper) | 5 | 83.12 | 93.75 | 23.12 | 37.50 | – |
| DeepSeek V4 Pro (paper) | 5 | 45.94 | 78.12 | 13.44 | 23.44 | – |
| haiku 5.5 standalone (ours) | 5 | 80.62 | 90.62 | 23.12 | 26.56 | – |
| sonnet 5.5 standalone (ours) | 5 | 83.12 | 93.75 | 27.81 | 39.06 | – |
| **rtl-factory + haiku 5.5** | 2 | 69.53 | 71.88 | 17.19 | 18.75 | 18.75 (12/64) |

## Table 5 format: by number of submodules (the paper sums three models)

| Submodules | Tasks | Paper 3 models combined Func pass@1 / @5 | sonnet 5.5 standalone Func pass@1 / @5 | rtl-factory Func pass@1 / @2 / final |
| --- | --- | --- | --- | --- |
| 0 | 37 | 23.24 / 41.44 | 31.35 / 43.24 | 29.73 / 32.43 / 12/37 |
| 1 | 10 | 25.33 / 46.67 | 48.00 / 70.00 | 0.00 / 0.00 / 0/10 |
| 2+ | 17 | 2.35 / 3.92 | 8.24 / 11.76 | 0.00 / 0.00 / 0/17 |

## Figure 2 format: Function pass@1 by reference RTL length

| Model | <100 (14) | 100-300 (31) | 300-500 (14) | 500+ (5) |
| --- | --- | --- | --- | --- |
| Claude Opus 4.5 (paper) | 50.00 | 10.32 | 5.71 | 4.00 |
| GPT-5.4 (paper) | 61.43 | 12.90 | 8.57 | 20.00 |
| DeepSeek V4 Pro (paper) | 40.00 | 9.03 | 1.43 | 0.00 |
| haiku 5.5 standalone (ours) | 48.57 | 21.29 | 10.00 | 0.00 |
| sonnet 5.5 standalone (ours) | 57.14 | 20.00 | 25.71 | 0.00 |
| rtl-factory + haiku 5.5 | 42.86 | 16.13 | 0.00 | 0.00 |

## Table 3 format: per task (Syn = number of compiling candidates, Func = at least one passes)

| Task | Lines | Sub | Claude | GPT | DeepSeek | haiku standalone | sonnet standalone | rtl-factory (2 candidates) | rtl-factory final |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cordic | 380 | 2+ | 4 ✗ | 5 ✗ | 3 ✗ | 4 ✓ | 5 ✓ | 0 - | ✗ |
| fpu | 268 | 2+ | 0 - | 0 - | 0 - | 4 ✗ | 4 ✗ | 0 - | ✗ |
| fpu_add | 95 | 0 | 4 ✗ | 5 ✓ | 5 ✗ | 4 ✗ | 5 ✗ | 2 ✗ | ✗ |
| fpu_addsub_pipeline | 367 | 0 | 5 ✗ | 5 ✓ | 3 ✗ | 0 - | 5 ✗ | 2 ✗ | ✗ |
| fpu_div | 377 | 0 | 4 ✗ | 5 ✗ | 1 ✗ | 5 ✗ | 5 ✗ | 2 ✗ | ✗ |
| fpu_exceptions | 237 | 0 | 5 ✓ | 5 ✗ | 2 ✗ | 5 ✗ | 5 ✗ | 2 ✗ | ✗ |
| fpu_mul | 240 | 0 | 5 ✗ | 5 ✗ | 1 ✗ | 4 ✗ | 5 ✗ | 2 ✗ | ✗ |
| fpu_mul_pipeline | 270 | 0 | 5 ✗ | 5 ✗ | 0 - | 0 - | 5 ✗ | 2 ✗ | ✗ |
| fpu_round | 57 | 0 | 5 ✓ | 5 ✓ | 4 ✗ | 5 ✗ | 5 ✓ | 2 ✗ | ✗ |
| fpu_sub | 189 | 0 | 4 ✗ | 5 ✓ | 2 ✓ | 5 ✗ | 5 ✗ | 2 ✗ | ✗ |
| i2c_master_bit_ctrl | 576 | 0 | 5 ✗ | 5 ✗ | 3 ✗ | 5 ✗ | 5 ✗ | 0 - | ✗ |
| i2c_master_byte_ctrl | 344 | 1 | 4 ✓ | 5 ✗ | 2 ✗ | 4 ✗ | 5 ✓ | 0 - | ✗ |
| i2c_master_top | 300 | 1 | 3 ✗ | 5 ✗ | 1 ✗ | 4 ✗ | 5 ✓ | 0 - | ✗ |
| mips_EX_stage | 59 | 1 | 4 ✓ | 5 ✓ | 0 - | 5 ✓ | 5 ✓ | 0 - | ✗ |
| mips_ID_stage | 291 | 0 | 3 ✗ | 5 ✗ | 4 ✗ | 5 ✗ | 5 ✗ | 2 ✗ | ✗ |
| mips_IF_stage | 56 | 1 | 1 ✓ | 5 ✓ | 2 ✓ | 4 ✗ | 5 ✗ | 0 - | ✗ |
| mips_MEM_stage | 63 | 1 | 4 ✓ | 5 ✗ | 3 ✓ | 5 ✓ | 5 ✓ | 0 - | ✗ |
| mips_WB_stage | 45 | 0 | 4 ✓ | 5 ✓ | 5 ✓ | 5 ✓ | 5 ✓ | 2 ✓ | ✓ |
| mips_alu | 52 | 0 | 4 ✓ | 4 ✓ | 3 ✗ | 5 ✓ | 5 ✓ | 2 ✓ | ✓ |
| mips_data_mem | 40 | 0 | 5 ✓ | 5 ✓ | 5 ✓ | 5 ✓ | 5 ✓ | 0 - | ✗ |
| mips_hazard_detection_unit | 58 | 0 | 4 ✓ | 5 ✓ | 5 ✓ | 5 ✓ | 5 ✓ | 2 ✓ | ✓ |
| mips_instruction_mem | 81 | 0 | 2 ✗ | 4 ✗ | 5 ✗ | 5 ✗ | 5 ✗ | 1 ✓ | ✓ |
| mips_mips_16_core_top | 126 | 2+ | 2 ✗ | 0 - | 0 - | 0 - | 0 - | 0 - | ✗ |
| mips_register_file | 82 | 0 | 4 ✓ | 5 ✓ | 4 ✓ | 5 ✗ | 5 ✗ | 2 ✗ | ✗ |
| or1200_alu | 356 | 0 | 4 ✓ | 3 ✗ | 1 ✗ | 5 ✗ | 2 ✓ | 2 ✗ | ✗ |
| or1200_cfgr | 161 | 0 | 5 ✗ | 3 ✗ | 0 - | 4 ✗ | 4 ✗ | 2 ✗ | ✗ |
| or1200_cpu | 660 | 2+ | 4 ✗ | 5 ✗ | 0 - | 5 ✗ | 0 - | 0 - | ✗ |
| or1200_ctrl | 931 | 0 | 5 ✗ | 4 ✗ | 0 - | 5 ✗ | 4 ✗ | 2 ✗ | ✗ |
| or1200_dc_fsm | 225 | 0 | 5 ✗ | 5 ✗ | 4 ✗ | 5 ✗ | 4 ✗ | 2 ✗ | ✗ |
| or1200_dc_ram | 109 | 2+ | 5 ✗ | 5 ✗ | 3 ✗ | 4 ✗ | 5 ✗ | 2 ✗ | ✗ |
| or1200_dc_tag | 105 | 2+ | 5 ✗ | 5 ✗ | 3 ✗ | 5 ✗ | 5 ✗ | 2 ✗ | ✗ |
| or1200_dc_top | 250 | 2+ | 3 ✗ | 2 ✗ | 0 - | 0 - | 1 ✗ | 0 - | ✗ |
| or1200_dmmu_tlb | 267 | 2+ | 4 ✗ | 5 ✗ | 2 ✗ | 5 ✗ | 5 ✗ | 2 ✗ | ✗ |
| or1200_dmmu_top | 255 | 1 | 3 ✗ | 3 ✗ | 0 - | 1 ✗ | 1 ✓ | 0 - | ✗ |
| or1200_du | 1683 | 1 | 3 ✗ | 2 ✗ | 1 ✗ | 3 ✗ | 4 ✗ | 2 ✗ | ✗ |
| or1200_except | 443 | 0 | 5 ✗ | 4 ✗ | 4 ✗ | 4 ✗ | 5 ✗ | 2 ✗ | ✗ |
| or1200_freeze | 106 | 0 | 5 ✓ | 5 ✓ | 5 ✓ | 5 ✓ | 5 ✓ | 2 ✓ | ✓ |
| or1200_genpc | 243 | 0 | 2 ✗ | 3 ✗ | 4 ✗ | 5 ✗ | 4 ✗ | 2 ✗ | ✗ |
| or1200_gmultp2_32x32 | 60 | 0 | 5 ✓ | 5 ✓ | 3 ✓ | 5 ✓ | 5 ✓ | 2 ✓ | ✓ |
| or1200_ic_fsm | 164 | 0 | 5 ✓ | 5 ✓ | 3 ✓ | 5 ✗ | 5 ✓ | 2 ✗ | ✗ |
| or1200_ic_ram | 114 | 2+ | 4 ✗ | 3 ✗ | 1 ✗ | 5 ✗ | 5 ✗ | 2 ✗ | ✗ |
| or1200_ic_tag | 116 | 2+ | 5 ✗ | 5 ✗ | 4 ✗ | 3 ✗ | 5 ✗ | 2 ✗ | ✗ |
| or1200_ic_top | 256 | 2+ | 3 ✗ | 5 ✗ | 0 - | 0 - | 5 ✓ | 0 - | ✗ |
| or1200_if | 110 | 0 | 5 ✓ | 5 ✓ | 5 ✗ | 5 ✓ | 5 ✗ | 2 ✓ | ✓ |
| or1200_immu_tlb | 270 | 2+ | 4 ✗ | 5 ✗ | 1 ✗ | 3 ✗ | 5 ✗ | 2 ✗ | ✗ |
| or1200_immu_top | 310 | 1 | 2 ✗ | 3 ✗ | 3 ✗ | 5 ✗ | 4 ✗ | 0 - | ✗ |
| or1200_iwb_biu | 411 | 0 | 3 ✗ | 5 ✗ | 1 ✗ | 5 ✗ | 5 ✗ | 0 - | ✗ |
| or1200_lsu | 118 | 2+ | 5 ✗ | 4 ✗ | 0 - | 4 ✗ | 4 ✗ | 2 ✗ | ✗ |
| or1200_mem2reg | 354 | 0 | 5 ✗ | 3 ✓ | 3 ✗ | 5 ✗ | 5 ✓ | 2 ✗ | ✗ |
| or1200_mult_mac | 267 | 2+ | 4 ✗ | 3 ✗ | 0 - | 5 ✗ | 1 ✗ | 0 - | ✗ |
| or1200_operandmuxes | 114 | 0 | 3 ✓ | 4 ✓ | 3 ✗ | 5 ✓ | 5 ✓ | 2 ✓ | ✓ |
| or1200_pic | 153 | 0 | 4 ✓ | 4 ✓ | 2 ✓ | 3 ✓ | 3 ✓ | 2 ✓ | ✓ |
| or1200_pm | 151 | 0 | 5 ✓ | 5 ✓ | 4 ✓ | 5 ✓ | 5 ✓ | 2 ✓ | ✓ |
| or1200_qmem_top | 408 | 1 | 5 ✓ | 4 ✓ | 1 ✓ | 4 ✓ | 5 ✓ | 2 ✗ | ✗ |
| or1200_reg2mem | 64 | 0 | 5 ✓ | 5 ✓ | 4 ✗ | 5 ✗ | 5 ✗ | 2 ✓ | ✓ |
| or1200_rf | 371 | 2+ | 5 ✗ | 4 ✗ | 0 - | 4 ✗ | 0 - | 2 ✗ | ✗ |
| or1200_sb | 141 | 1 | 5 ✓ | 5 ✓ | 3 ✓ | 5 ✓ | 5 ✓ | 2 ✗ | ✗ |
| or1200_sprs | 371 | 0 | 4 ✗ | 3 ✗ | 3 ✗ | 4 ✗ | 4 ✓ | 2 ✗ | ✗ |
| or1200_top | 926 | 2+ | 5 ✓ | 5 ✓ | 0 - | 0 - | 0 - | 0 - | ✗ |
| or1200_tt | 141 | 0 | 3 ✗ | 4 ✗ | 1 ✗ | 5 ✓ | 2 ✓ | 2 ✗ | ✗ |
| or1200_wb_biu | 376 | 0 | 4 ✗ | 5 ✗ | 4 ✗ | 5 ✗ | 3 ✗ | 2 ✗ | ✗ |
| or1200_wbmux | 98 | 0 | 5 ✗ | 5 ✓ | 3 ✓ | 4 ✓ | 4 ✓ | 2 ✓ | ✓ |
| rotator | 255 | 2+ | 1 ✗ | 0 - | 1 ✗ | 2 ✗ | 3 ✗ | 1 ✗ | ✗ |
| signed_shifter | 182 | 0 | 0 - | 0 - | 4 ✗ | 3 ✗ | 5 ✗ | 1 ✗ | ✗ |

## Notes on the table and figure formats

- **Table 5:** the number of submodules follows `multi(n)` of the paper's Table 2. The 1-submodule group equals the paper figures (25.33 / 46.67). The 0 and 2+ groups differ slightly.
  The paper records the 2+ group as 0.00, but in the published cache GPT-5.4 passes or1200_top (multi 13) 5/5 and Claude 1/5. The whole difference comes from or1200_top.
- **Figure 2:** bins are by physical line count of the reference file. The paper's binning (how lines are counted) could not be reproduced. The overall <100 mean in the paper figure is 58.0, while this table gives 50.5 from the same cache. Use only for relative comparison between models.
- **Table 3:** a cell is "number of compiling candidates + function pass mark" (✓ = at least one passes, ✗ = compiling candidates exist but fail functionally, - = no compiling candidate). The rtl-factory cells are based on 2 candidates.

## Summary

1. The final output of rtl-factory + haiku 5.5 passed 12/64 (18.75%). This is lower than standalone generation pass@5 of the same haiku (26.56%) and sonnet standalone (39.06%), and lower than the paper's DeepSeek (23.44%).
2. The loss is concentrated in the 27 tasks with submodules (0/27). On the 37 tasks without submodules it is 12/37 (pass@2 32.43), similar to sonnet standalone pass@1 (31.35).
   The main failures of submodule tasks are harness defects: 8 cases where a module with the same name as a reusable cell is defined twice and 12 cases where memory array equivalence cannot be checked.
3. The syntax pass rate (pass@1 69.5) is lower than standalone generation (80~83), because there are 10 tasks with no candidate at all: 3 SPEC failures, 6 with no candidate, 1 on hold.
4. The only task solved by rtl-factory alone is mips_instruction_mem, which all five standalone generation models failed.
5. Needed for the next comparison: fix the harness defects (duplicate definitions, memory), apply the compensation rule and SPEC reading guide, and rerun the 64 tasks. Also run without feedback (Verifier only) to make a row under the same conditions as the paper.
