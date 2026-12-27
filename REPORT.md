# ChipVerilog standalone generation reproduction — paper protocol, 64 tasks

2026-11-15 · run 2026-11-14 ~ 2026-11-15 (interrupted once by the usage limit and resumed)

## 1. Conditions

| Item | Value |
| --- | --- |
| Target | 64 ChipVerilog tasks × 5 samples = 320 candidates per model |
| Input | `Src/**/description.txt` only. Same system/user prompts as the paper's `run_codex_batch_txt.sh`, same task name mapping (`fpu_double`→`fpu`, `mips_16/*`→`mips_<top>`) |
| Generation | `claude -p`, no tools, no settings, MCP or session, independent request per sample. No feedback, reference or previous output |
| Models | claude-haiku-5-5, claude-sonnet-5-5 (default effort) |
| Grading | official `tools/formal_equivalence.py verify`. Only `status == pass` is a functional pass, `compile_gate_status == pass` is a syntax pass |
| Metric | unbiased pass@k of `METRIC_DEFINITION.md`, mean over 64 tasks. The script reproduces the paper table from the paper cache to the decimal |

## 2. Grading environment difference (checked first)

The paper requires Yosys 0.62 and this machine has Yosys 0.70. In 0.70 the memory cell (`$mem_v2`) has no SAT model, so the
equivalence proof sometimes ends in `equivalence_error` (e.g. mips_register_file passes 4/5 in the paper cache and 0/5 in local regrading).
**Rechecked with Yosys 0.62 (2026-11-16):** 184 haiku and 177 sonnet failed candidates (excluding compile failures) were regraded with Yosys 0.62 built from source. All 361 got the same verdict.
The 4 passing mips_register_file candidates of the paper's Claude give the same `$mem_v2` error on 0.62 too. The difference comes from the **grading tool logic**, not the Yosys version.
The paper cache passed these candidates by `simulation_tb` (simulation with the provided TB, "plain Verilog tb compile fallback"). The published tool treats the same TB as "print-only tb, not a functional verdict"
and moves on to equivalence proof. Comparing the paper cache with local regrading, candidates whose `simulation_tb` pass became `equivalence_error`: 6 Claude, 7 GPT, 2 DeepSeek.
There are also candidates whose `bounded_seq` failure became an `induction` pass: 5 Claude, 3 GPT.
So **the paper's 960 cached candidates were regraded in the same local environment** to make a same-condition comparison baseline (`(local)` rows).
Local regrading lowers the paper figures only slightly (Claude functional pass@1 17.50 → 16.88). Most `equivalence_error`s are candidates that failed originally and only changed label.

## 3. Overall (%, mean over 64 tasks)

| Model | Grading | Syntax pass@1 | Syntax pass@5 | Function pass@1 | Function pass@5 |
| --- | --- | --- | --- | --- | --- |
| Claude Opus 4.5 (paper) | paper cache | 78.75 | 96.88 | 17.50 | 35.94 |
| GPT-5.4 (paper) | paper cache | 83.12 | 93.75 | 23.12 | 37.50 |
| DeepSeek V4 Pro (paper) | paper cache | 45.94 | 78.12 | 13.44 | 23.44 |
| Claude Opus 4.5 (paper candidates) | local regrade | 79.37 | 98.44 | 16.88 | 32.81 |
| GPT-5.4 (paper candidates) | local regrade | 84.38 | 95.31 | 21.25 | 34.38 |
| DeepSeek V4 Pro (paper candidates) | local regrade | 45.94 | 78.12 | 13.12 | 23.44 |
| **haiku 5.5** | local | 80.62 | 90.62 | **23.12** | 26.56 |
| **sonnet 5.5** | local | 83.12 | 93.75 | **27.81** | **39.06** |

- In the same environment sonnet 5.5 is above the paper's best (GPT-5.4: 21.3 / 34.4) in both functional pass@1 (27.8) and pass@5 (39.1).
- haiku 5.5 has higher pass@1 than GPT-5.4 but low pass@5 at 26.6. There is little diversity between samples, so it keeps getting the same tasks right or wrong.
- The 80~98% that first looked like "the paper is far higher" is the **syntax (compile) pass rate**. The paper's functional pass rate is also 17~23% (pass@1).

## 4. By family (passing samples / tasks with at least one pass)

| Family | Tasks | Claude (local) | GPT (local) | DeepSeek (local) | haiku 5.5 | sonnet 5.5 |
| --- | --- | --- | --- | --- | --- | --- |
| or1200 | 38 | 25 / 12 | 35 / 13 | 20 / 8 | 45 / 10 | 48 / 15 |
| mips_16 | 11 | 27 / 7 | 30 / 7 | 21 / 6 | 26 / 6 | 30 / 6 |
| double_fpu | 9 | 2 / 2 | 3 / 2 | 1 / 1 | 0 / 0 | 1 / 1 |
| i2c | 3 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 5 / 2 |
| cordic | 3 | 0 / 0 | 0 / 0 | 0 / 0 | 3 / 1 | 5 / 1 |

- Tasks solved only by sonnet 5.5: cordic, i2c_master_byte_ctrl, i2c_master_top, or1200_dmmu_top, or1200_ic_top, or1200_sprs.
- Tasks one of the paper models solved but sonnet 5.5 did not: fpu_addsub_pipeline, fpu_exceptions, fpu_sub, mips_IF_stage,
  mips_mips_16_core_top, mips_register_file, or1200_if, or1200_reg2mem.
- All models can hardly solve the FPU family. The original text does not fully state the stage structure and rounding structure. The one sonnet pass of fpu_round matches the original OpenCores code down to statement order, so it appears to be recalled from memory.

## 5. Relation to the rtl-factory pipeline

| Run | Condition | Passed tasks |
| --- | --- | --- |
| pipeline haiku 5.5 (2026-11-09) | pymtl converted prompt, official grading fed into the Repair loop as external verdict (reference used) | 12 / 64 (18.8%) |
| standalone haiku 5.5 (this time) | original only, 5 samples, no feedback | 17 / 64 (pass@5 26.6%) |
| standalone sonnet 5.5 (this time) | original only, 5 samples, no feedback | 25 / 64 (pass@5 39.1%) |

With the same haiku, standalone generation (5 samples) solves more tasks than the pipeline (2 candidates + Repair), even though the pipeline receives reference equivalence feedback.
Candidate causes are loss of original information in SPEC conversion (run before the compensation of section 4.2 item 3) and the difference in candidate counts. A pipeline rerun is needed to judge.

## 6. How to reproduce

```bash
D=build/bench/chipverilog_paper_protocol
cd build/datasets/ChipVerilog
$D/run_all.sh claude-sonnet-5-5 sonnet55   # generation + official grading (existing candidates skipped)
python3 -I $D/metrics.py $D                # paper, local regrade and our model pass@k tables and pass counts per task
```

The paths of `gen.py` and `run_all.sh` point to the scratchpad of that run, so change the path constants to reuse them.

## 7. Files

- `Result/{haiku55,sonnet55}/<task>/` candidate `.v`, per-sample `result.json`, logs
- `regrade/Result/{claude,codex,deepseek}/` local regrading of the paper candidates
- `metrics.csv` overall table and passes per task
- `y062/Result/{haiku55,sonnet55}/` Yosys 0.62 regrading of failed candidates (`regrade062.sh`). The Yosys 0.62 binary is `build/tools/yosys-0.62/yosys`
