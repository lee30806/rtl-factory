# Dataset corrections: what was found and changed

Audit of the 325 problems (2026-12-29). Each finding was written by an auditing agent; `high`, `medium` and `low` are its own confidence.
See `README.md` for how corrections are applied and what was checked. Corrected results are not comparable with published numbers.

## Summary

| Benchmark | Problems | With findings | Corrected | Contradiction | Missing fact | Testbench defect | Reference defect |
|---|---|---|---|---|---|---|---|
| RTLLM | 50 | 16 | 6 | 3 | 3 | 9 | 9 |
| ChipVerilog | 59 | 49 | 47 | 64 | 58 | 9 | 0 |
| RealBench | 64 | 49 | 49 | 78 | 92 | 9 | 3 |
| CVDP | 152 | 74 | 74 | 42 | 92 | 6 | 0 |

## Not fixed

| Benchmark | Problem | Kind | Why not | Finding |
|---|---|---|---|---|
| RTLLM | LFSR | reference_defect | Not fixed: reported only | The specification describes a synchronous reset; the reference resets asynchronously. It does not change the testbench verdict. |
| RTLLM | LIFObuffer | reference_defect | Not fixed: reported only | After reset the stack pointer says empty, yet FULL keeps its previous value until the next non-reset edge. It does not change the testbench verdict. |
| RTLLM | accu | reference_defect | Not fixed: reported only | The reference accumulates data_in while valid_in is 0 whenever valid_out is 0. It does not change the testbench verdict. |
| RTLLM | alu | reference_defect | Not fixed: reported only | The reference leaves three specified outputs undriven. The testbench compares only r, so grading is unaffected. |
| RTLLM | asyn_fifo | reference_defect | Not fixed: reported only | The extra register delays rempty, so the reference reads past empty and replays stale data; the graded data files were produced from this behaviour. |
| RTLLM | fixed_point_substractor | reference_defect | Not fixed: reported only | Two equal negative operands give negative zero. Random stimulus practically never reaches this case. |
| RTLLM | freq_divbyeven | tb_defect | Not applied: the runner already patches this testbench | 'checker' is a SystemVerilog reserved word, so the testbench does not compile with -g2012 for any design. The project's experiments/bench/common/runner.py (_prepare_iverilog_tb) already renames it before grading. |
| RTLLM | instr_reg | reference_defect | Not fixed: reported only | The specification describes a synchronous reset; the reference resets asynchronously. It does not change the testbench verdict. |
| RTLLM | radix2_div | tb_defect | Not applied: the runner already patches this testbench | The #10 puts the check and the next operand/opn_valid assignments exactly on clock edges, so results depend on simulator event ordering; the reference fails 3 of 8 vectors. The project's runner.py already rewrites it to #11 before grading. |
| RTLLM | ring_counter | tb_defect | Not applied: the runner already patches this testbench | The testbench reports a pass for any design, so nothing is graded. experiments/bench/common/runner.py's rewrite of this file also passes without looking at mismatches. |
| RTLLM | ring_counter | tb_defect | Not applied: the runner already patches this testbench | An unpacked array is initialised with a concatenation instead of an assignment pattern, so it does not elaborate under -g2012 for any design. runner.py already rewrites it. |
| RTLLM | synchronizer | reference_defect | Not fixed: reported only | The reference resets en_data_reg with the wrong reset. It does not change the testbench verdict. |
| RTLLM | up_down_counter | reference_defect | Not fixed: reported only | The specification describes a synchronous reset; the reference resets asynchronously. It does not change the testbench verdict. |
| ChipVerilog | cvdp_chipverilog_fpu_addsub_pipeline_0006 | contradiction | Not applied: would spell out the pipeline | The guidance demands an asynchronous reset; the reference resets synchronously. |
| ChipVerilog | cvdp_chipverilog_fpu_addsub_pipeline_0006 | contradiction | Not applied: would spell out the pipeline | The normalisation shift count updates every clock even when enable is low, against the statement that all state updates need enable. |
| ChipVerilog | cvdp_chipverilog_fpu_addsub_pipeline_0006 | missing | Not applied: would spell out the pipeline | The latency, the sticky behaviour of ready, when out updates and the infinity result are not stated. |
| ChipVerilog | cvdp_chipverilog_fpu_addsub_pipeline_0006 | missing | Not applied: would spell out the pipeline | Grading is cycle-by-cycle equivalence over a pipeline whose stages are not balanced, but the input only lists register names; what each stage computes, the guard bits and the rounding cannot be derived. |
| ChipVerilog | cvdp_chipverilog_fpu_mul_0009 | contradiction | Not applied: would spell out the pipeline | The guidance demands an asynchronous reset, while the reference resets synchronously and the description never asks for an asynchronous one. |
| ChipVerilog | cvdp_chipverilog_fpu_mul_0009 | missing | Not applied: would spell out the pipeline | The sum chain is not balanced, so with inputs changing every cycle the outputs depend on the exact slice ranges, the order of the sums and the registers each stage reads; none of this is stated, only the operand widths. |
| ChipVerilog | cvdp_chipverilog_fpu_mul_0009 | tb_defect | Not fixed: reported only | Grading by sequential equivalence over the wide multiplier pipeline does not finish even for a copy of the reference, so a correct solution cannot be shown to pass. |
| ChipVerilog | cvdp_chipverilog_i2c_master_top_0015 | tb_defect | Not fixed: reported only | The testbench does not compile (missing parentheses), so the official tool falls back to equivalence with the reference; grading is therefore not blocked and no testbench edit is proposed. |
| ChipVerilog | cvdp_chipverilog_or1200_cpu_0029 | tb_defect | Not fixed: reported only | The provided _support_stubs.v does not compile (memory macros declared with 1-bit ports), so a solution compiled with the provided cells cannot pass; no prompt edit fixes this. |
| ChipVerilog | cvdp_chipverilog_or1200_dc_ram_0032 | tb_defect | Not fixed: reported only | The provided memory cell file (dc_ram_sub, or1200_spram_1024x32_bw) redefines the RAM macro differently from the grader's own stub, so a solver that compiles with the provided cells cannot be graded as passing; no prompt edit can fix this. |
| ChipVerilog | cvdp_chipverilog_or1200_dc_tag_0033 | contradiction | Not fixed: reported only | The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench. |
| ChipVerilog | cvdp_chipverilog_or1200_dc_top_0034 | contradiction | Not fixed: reported only | The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench. |
| ChipVerilog | cvdp_chipverilog_or1200_dmmu_tlb_0035 | contradiction | Not fixed: reported only | The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench. |
| ChipVerilog | cvdp_chipverilog_or1200_dmmu_top_0036 | contradiction | Not fixed: reported only | The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench. |
| ChipVerilog | cvdp_chipverilog_or1200_ic_ram_0043 | tb_defect | Not fixed: reported only | The provided memory cell file (ic_ram_sub, or1200_spram_128x32) redefines the RAM macro differently from the grader's own stub, so a solver that compiles with the provided cells cannot be graded as passing; no prompt edit can fix this. |
| ChipVerilog | cvdp_chipverilog_or1200_ic_tag_0044 | contradiction | Not fixed: reported only | The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench. |
| ChipVerilog | cvdp_chipverilog_or1200_ic_top_0045 | tb_defect | Not fixed: reported only | or1200_ic_tag instantiates ic_tag_sub, so every candidate compiled with the provided cells fails the compile gate; no prompt edit can fix this. |
| ChipVerilog | cvdp_chipverilog_or1200_immu_tlb_0047 | tb_defect | Not fixed: reported only | The provided memory cell file (itlb_*_sub, or1200_spram_64x14/64x22) redefines the RAM macro differently from the grader's own stub, so a solver that compiles with the provided cells cannot be graded as passing; no prompt edit can fix this. |
| ChipVerilog | cvdp_chipverilog_or1200_immu_top_0048 | tb_defect | Not fixed: reported only | The provided memory cell file (itlb_*_sub in _support_stubs.v) redefines the RAM macro differently from the grader's own stub, so a solver that compiles with the provided cells cannot be graded as passing; no prompt edit can fix this. |
| ChipVerilog | cvdp_chipverilog_or1200_rf_0058 | contradiction | Not fixed: reported only | The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench. |
| ChipVerilog | cvdp_chipverilog_or1200_top_0061 | contradiction | Not fixed: reported only | The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench. |
| ChipVerilog | cvdp_chipverilog_or1200_top_0061 | tb_defect | Not fixed: reported only | The equivalence check cannot judge even the reference design, so no solver can pass this problem; this is a grading-harness defect (no testbench to edit). |
| RealBench | cvdp_realbench_e203_extend_csr_0029 | reference_defect | Not fixed: reported only | gold.v compiles to no module under the provided defines; grading itself uses tb/e203_extend_csr_ref.sv, where the guard is commented out. |
| RealBench | cvdp_realbench_e203_exu_alu_dpath_0034 | reference_defect | Not fixed: reported only | The reference's gt/gtu are true for equal operands (greater-or-equal), contrary to 'Greater Than'; the testbench never drives equal operands with gt, so grading does not currently depend on it. |
| RealBench | cvdp_realbench_e203_exu_decode_0041 | reference_defect | Not fixed: reported only | The reference never flags C.LUI with rd=x0 as illegal, contrary to the description. |
| CVDP | cvdp_agentic_heavy_rvx_0004 | missing | Not fixed: reported only | The prompt's port list omits halt, which only docs/hardware.md's table shows, under a port list the prompt contradicts. |

## RTLLM

### LFSR

1. **reference_defect** (medium). The specification describes a synchronous reset; the reference resets asynchronously. It does not change the testbench verdict.
   - Not fixed: reported only.

### LIFObuffer

1. **reference_defect** (low). After reset the stack pointer says empty, yet FULL keeps its previous value until the next non-reset edge. It does not change the testbench verdict.
   - Not fixed: reported only.

### accu

1. **reference_defect** (high). The reference accumulates data_in while valid_in is 0 whenever valid_out is 0. It does not change the testbench verdict.
   - Not fixed: reported only.

### alu

1. **reference_defect** (high). The reference leaves three specified outputs undriven. The testbench compares only r, so grading is unaffected.
   - Not fixed: reported only.

### asyn_fifo

1. **contradiction** (high). Grading requires the FIFO to read one word past empty and then become non-empty again, because of the reference's lagging Gray pointer registers. A FIFO that stays empty once drained, or registers the Gray pointer in step with the binary pointer, fails.
   - Applied to the prompt.
   - Was: The write and read pointers are incremented based on the write and read increment signals (winc and rinc), respectively.
   - Now: The write and read pointers are incremented based on the write and read increment signals (winc and rinc), respectively. A write is performed and waddr_bin advances only when winc is 1 and wfull is 0; a read is performed and raddr_bin advances only when rinc is 1 and rempty is 0.
   - Was: The converted write and read pointers are stored in registers wptr and rptr, respectively.
   - Now: The converted write and read pointers are stored in registers wptr and rptr, respectively. Each of these registers loads, on its own clock, the Gray code of the binary pointer value held before that clock edge, so wptr and rptr trail waddr_bin and raddr_bin by one cycle. As a consequence rempty rises one rclk cycle after the last word is read; a read still requested in that cycle is performed and moves the read pointer past the write pointer, after which the FIFO reports non-empty again.
2. **missing** (medium). The text suggests wptr_buff runs on the write clock (and rptr_buff on the read clock), which conflicts with the two-stage synchronizer description; an added source-domain stage fails.
   - Applied to the prompt.
   - Was: The buffer registers are updated on the positive edge of the respective clocks and reset to 0 on the respective resets (~wrstn and ~rrstn).
   - Now: Each buffer register is the first of the two synchronizer stages and uses the destination clock and reset: wptr_buff samples wptr on rclk (reset by ~rrstn) and feeds wptr_syn; rptr_buff samples rptr on wclk (reset by ~wrstn) and feeds rptr_syn. No further synchronizer stages are used.
3. **reference_defect** (high). The extra register delays rempty, so the reference reads past empty and replays stale data; the graded data files were produced from this behaviour.
   - Not fixed: reported only.

### clkgenerator

1. **tb_defect** (high). The testbench samples clk at exactly the instants it toggles and expects the pre-toggle value, so the result depends on event ordering; a correct blocking-assignment generator, including the reference, fails all 20 checks.
   - Applied to testbench `testbench.v`.

### fixed_point_adder

1. **tb_defect** (high). 1 << 32 is zero in the 32-bit expression, so under Icarus both operands are all-X for every vector and c must be all-X to pass; no real value is ever tested, and a correct design (e.g. always_comb, which yields known bits for X inputs) can fail.
   - Applied to testbench `testbench.v`.
2. **tb_defect** (high). The expected values are plain N-bit arithmetic including the sign bits, which contradicts the sign-magnitude behaviour in the specification and the reference.
   - Applied to testbench `testbench.v`.
3. **contradiction** (high). The text says the result is positive whenever a is larger, which is wrong when a is the negative operand; the reference takes the sign of the larger magnitude.
   - Applied to the prompt.
   - Was: - If `a` is greater than `b`, the result is `a - b` and the MSB of the result is set to 0 (positive). - If `b` is greater than `a`, the result is `b - a`. The MSB of the result is set according to whether the result is zero or negative.
   - Now: - The operands are in sign-magnitude form: bit N-1 is the sign and bits N-2:0 are the magnitude; magnitude results are kept to N-1 bits (carry discarded). - If the magnitude of `a` is greater than that of `b`, the result magnitude is \|a\| - \|b\| and the sign is the sign of `a`. - Otherwise the result magnitude is \|b\| - \|a\| and the sign is the sign of `b`; a zero result has sign 0.

### fixed_point_substractor

1. **tb_defect** (high). 1 << 32 is zero in the 32-bit expression, so under Icarus both operands are all-X for every vector and c must be all-X to pass; a correct design that yields any known bit fails.
   - Applied to testbench `testbench.v`.
2. **tb_defect** (high). The expected values include the sign bits in plain N-bit arithmetic, contradicting the sign-magnitude rules of the specification and the reference.
   - Applied to testbench `testbench.v`.
3. **missing** (high). The number format, the magnitude when \|b\| exceeds \|a\|, and the sign for a negative a with positive b are not stated but are needed once real values are tested.
   - Applied to the prompt.
   - Was: Same Sign Subtraction: When the signs of a and b are the same, their fractional and integer parts are subtracted. The sign of the result will be the same as the inputs.
   - Now: Same Sign Subtraction: When the signs of a and b are the same, their fractional and integer parts are subtracted. The sign of the result will be the same as the inputs. Operands are in sign-magnitude form (bit N-1 is the sign, bits N-2:0 the magnitude). The result magnitude is the magnitude of a minus that of b, modulo 2^(N-1); operands are not swapped and the sign is not flipped when b is larger.
   - Was: If a is negative and b is positive, the same logic applies, with the result's sign depending on the relative sizes of a and b.
   - Now: If a is negative and b is positive, the same logic applies, with the result's sign depending on the relative sizes of a and b. In both different-sign cases the result magnitude is the sum of the magnitudes modulo 2^(N-1). When a is negative and b is positive, the result is negative if the magnitude of a is greater than that of b and positive otherwise.
4. **reference_defect** (high). Two equal negative operands give negative zero. Random stimulus practically never reaches this case.
   - Not fixed: reported only.

### freq_divbyeven

1. **tb_defect** (high). 'checker' is a SystemVerilog reserved word, so the testbench does not compile with -g2012 for any design. The project's experiments/bench/common/runner.py (_prepare_iverilog_tb) already renames it before grading.
   - Not applied: the runner already patches this testbench.

### freq_divbyodd

1. **missing** (medium). The testbench depends on each divider output being registered from the pre-edge counter value. Decoding the current counter value, which also fits the text, shifts the waveform by one cycle and fails.
   - Applied to the prompt.
   - Was: After each counter wraps to 0, its corresponding divider output starts a new high interval on that clock edge sequence.
   - Now: Each divider output is a register updated on its own clock edge from the counter value held before that edge (high when that value is less than NUM_DIV/2), so a new high interval starts on the edge after its counter wraps to 0.

### instr_reg

1. **reference_defect** (medium). The specification describes a synchronous reset; the reference resets asynchronously. It does not change the testbench verdict.
   - Not fixed: reported only.

### pulse_detect

1. **contradiction** (high). The text asks for data_out to be generated in the clocked block, which makes it appear one cycle after the final 0; the testbench requires it in the same cycle (as in the 01010 -> 00101 example).
   - Applied to the prompt.
   - Was: Inside an always block, sensitive to the positive edge of the clk signal and the negative edge of the rst_n signal, implement the logic for pulse detection and output generation.
   - Now: Update the state register in an always block sensitive to the positive edge of the clk signal and the negative edge of the rst_n signal. Generate data_out combinationally from the current state and data_in, so that it is 1 during the same cycle as the final 0 of the pulse, before that 0 is clocked into the state register.

### radix2_div

1. **tb_defect** (high). The #10 puts the check and the next operand/opn_valid assignments exactly on clock edges, so results depend on simulator event ordering; the reference fails 3 of 8 vectors. The project's runner.py already rewrites it to #11 before grading.
   - Not applied: the runner already patches this testbench.

### ring_counter

1. **tb_defect** (high). The testbench reports a pass for any design, so nothing is graded. experiments/bench/common/runner.py's rewrite of this file also passes without looking at mismatches.
   - Not applied: the runner already patches this testbench.
2. **tb_defect** (high). An unpacked array is initialised with a concatenation instead of an assignment pattern, so it does not elaborate under -g2012 for any design. runner.py already rewrites it.
   - Not applied: the runner already patches this testbench.

### synchronizer

1. **reference_defect** (high). The reference resets en_data_reg with the wrong reset. It does not change the testbench verdict.
   - Not fixed: reported only.

### up_down_counter

1. **reference_defect** (medium). The specification describes a synchronous reset; the reference resets asynchronously. It does not change the testbench verdict.
   - Not fixed: reported only.

## ChipVerilog

### cvdp_chipverilog_cordic_0001

1. **contradiction** (high). Following the instruction to include defines.vh makes the design fail to compile in grading.
   - Applied to the prompt.
   - Was: Include the header file at the top of your RTL (``include "defines.vh"`) and reference these macros directly;
   - Now: Do not `include any header file (none is available at compile time); copy the `define lines of the required interface and reference these macros directly;
2. **contradiction** (high). The resolved width table says the data ports are 1 bit and lists init/valid ports, contradicting the header and the description (17-bit data, no init/valid).
   - Applied to the prompt.
   - Was: - `init`: 1-bit `input` (1-bit)
   - Now: 
   - Was: - `x_i`: 1-bit `input` (1-bit) - `y_i`: 1-bit `input` (1-bit) - `theta_i`: 1-bit `input` (1-bit) - `x_o`: 1-bit `output` (1-bit) - `y_o`: 1-bit `output` (1-bit) - `theta_o`: 1-bit `output` (1-bit)
   - Now: - `x_i`: 17-bit signed `input` ([16:0]) - `y_i`: 17-bit signed `input` ([16:0]) - `theta_i`: 17-bit signed `input` ([16:0]) - `x_o`: 17-bit signed `output` ([16:0]) - `y_o`: 17-bit signed `output` ([16:0]) - `theta_o`: 17-bit signed `output` ([16:0])
3. **contradiction** (high). Grading requires exactly 15 registered stages (latency 15), while the input leaves the count open to "review" and gives the iteration range as 0 to N-1.
   - Applied to the prompt.
   - Was: This should be reviewed against the intended iteration count.
   - Now: This behaviour is required: the core has exactly 15 registered rotator stages (i = 0..14), so outputs appear 15 rising clock edges after the inputs are applied.
4. **contradiction** (medium). The printed rotator header omits the iteration and tangle parameters that every stage must set.
   - Applied to the prompt.
   - Added:
     Note: in the provided cell, rotator (PIPELINE mode) has two parameters not shown in the header above, `iteration` (integer shift amount of the stage) and `tangle` (signed [`THETA_BITS:0] arctangent value of the stage); set both on every instance.
5. **contradiction** (low). The guidance demands an asynchronous reset, but the provided rotator resets synchronously on rst.
   - Applied to the prompt.
   - Was: Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)
   - Now: Active-High (1 to reset), Synchronous (`always @(posedge clk)`)

### cvdp_chipverilog_ex_stage_0016

1. **contradiction** (medium). The guidance demands an asynchronous reset, while the description and the reference reset pipeline_reg_out synchronously on the rising clock edge.
   - Applied to the prompt.
   - Was: Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)
   - Now: Active-High (1 to reset), Synchronous (`always @(posedge clk)`)

### cvdp_chipverilog_fpu_add_0005

1. **missing** (medium). Cycle-by-cycle equivalence depends on which quantities are registered; the input never says that the extended significands are registers of their own, nor that sum_leading_one is bit 54 of the registered sum_2 (not of sum).
   - Applied to the prompt.
   - Added:
     Registered stages (each a register updated when enable is high, in this dependency order): the exponent and fraction fields of opa/opb; expa_gt_expb; exponent_large/small and mantissa_large/small; small_is_denorm and large_is_denorm (selected exponent equals 0); large_norm_small_denorm; exponent_diff; the two 56-bit extended significands large_add and small_add (their hidden bit is the inverse of the registered denorm flag); small_shift; small_shift_3; sum; sum_2 together with the intermediate exponent; denorm_to_norm; exponent_2. small_fraction_enable is combinational from the selected small operand and small_shift. sum_leading_one is bit 54 of the registered output sum_2, not of sum.

### cvdp_chipverilog_fpu_addsub_pipeline_0006

1. **contradiction** (high). The guidance demands an asynchronous reset; the reference resets synchronously.
   - Not applied: would spell out the pipeline.
   - Was: Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)
   - Now: Active-High (1 to reset), Synchronous (`always @(posedge clk)`)
2. **contradiction** (medium). The normalisation shift count updates every clock even when enable is low, against the statement that all state updates need enable.
   - Not applied: would spell out the pipeline.
   - Was: Active-high pipeline enable; all state updates occur only when asserted.
   - Now: Active-high pipeline enable; all state updates occur only when asserted, except the normalisation shift count diff_shift, which is registered on every clock.
3. **missing** (high). The latency, the sticky behaviour of ready, when out updates and the infinity result are not stated.
   - Not applied: would spell out the pipeline.
   - Added:
     Latency and handshake: a counter cleared by rst counts enabled clock edges and then stops; ready rises on the 24th enabled edge after reset and stays high until the next reset. out is 0 after reset, and from that same edge on loads the value of outfp on every enabled edge; when the infinity flag (delayed 21 stages) is set, out is instead {outfp sign, 11 ones, 52 zeros}. No NaN is generated.
4. **missing** (medium). Grading is cycle-by-cycle equivalence over a pipeline whose stages are not balanced, but the input only lists register names; what each stage computes, the guard bits and the rounding cannot be derived.
   - Not applied: would spell out the pipeline.
   - Added:
     Pipeline behaviour (cycle accurate; every stage is a register loaded when enable=1, reading the previous-cycle values; a suffix _n is a further one-cycle copy): Inputs: sign_a, exponent_a, mantissa_a from opa (same for b), copied to stage 3. fpu_op_1 = fpu_op, copied to fpu_op_3; fpu_op_final = fpu_op_1 ^ sign_a ^ sign_b, copied as fpuf_2..fpuf_21. rmode is copied rm_1..rm_16. The infinity flag is (exponent_a==2047) or (exponent_b==2047), registered, then registered again as input_is_inf and copied to in_inf21. Compare: expa_gt_expb, expa_et_expb, mana_gtet_manb are registered from the stage-1 exponents and mantissas; a_gtet_b = expa_gt_expb \| (expa_et_expb & mana_gtet_manb). Using a_gtet_b: exponent_large/small and mantissa_large/small are selected from the stage-3 values, and sign = a_gtet_b ? sign_a3 : sign_b3 ^ fpu_op_3; sign is copied to sign_19, exponent_large to expl_11. Alignment: exp_small_et0/exp_large_et0 = (exponent == 0), copied to _2. mantissa_x_2 = copy; mantissa_x_3 = exp_x_et0 ? 0 : mantissa_x_2. exponent_diff = large - small, copied to _3. bits_shifted_out (108 bits) = exp_small_et0 ? 0 : {1, mantissa_small_2, 55 zeros}; bits_shifted_out_2 = bits_shifted_out >> exponent_diff_2; bits_shifted = OR of bits_shifted_out_2[52:0]. large_add = {0, !exp_large_et0_2, mantissa_large_3, 00}, copied to large_add_5; small_add is formed the same way from the small operand. small_shift = small_add >> exponent_diff_3; small_shift_2 = {small_shift[55:1], bits_shifted \| small_shift[0]}; small_shift_3 = copy. small_is_nonzero = !exp_small_et0_2, copied to _3; small_shift_nonzero = \|small_shift[54:0]; small_fraction_enable = small_is_nonzero_3 & !small_shift_nonzero; small_shift_4 = small_fraction_enable ? 1 : small_shift_3. Add path: sum = large_add_5 + small_shift_4; sum_overflow = sum[55]; sum_2 = sum; sum_lsb = sum[0]; sum_3 = sum_overflow ? sum_2>>1 : sum_2; sum_lsb_2 = sum_lsb; sum_4 = {sum_3[55:1], sum_lsb_2 \| sum_3[0]}; copied to sum_8. exponent_add = sum_overflow ? expl_10+1 : expl_10, copied to exp_add_8. sum_9 = round_enable ? sum_8+4 : sum_8; sumround_overflow = sum_9[55]; sum_10 = sum_9; sum_11 = sumround_overflow ? sum_10>>1 : sum_10; exp_add_9 = sumround_overflow ? exp_add_8+1 : exp_add_8. Subtract path: diff = large_add_5 - small_shift_4, copied to diff_3. diff_shift is registered on every clock (no enable, no reset) as the number of leading zeros of diff[54:0] (55 if zero); diff_shift_2 = copy. diffshift_gt_exponent = diff_shift > expl_10; diffshift_et_55 = (diff_shift_2 == 55). diff_4 = diffshift_gt_exponent ? diff_3<<expl_11 : diff_3<<diff_shift_2, copied to diff_8. exponent_sub = diffshift_gt_exponent ? 0 : expl_11 - diff_shift_2; exp_sub_2 = diffshift_et_55 ? 0 : exponent_sub, copied to exp_sub_7. diff_9 = round_enable ? diff_8+4 : diff_8; diffround_overflow = diff_9[55]; diff_10 = diff_9; diff_11 = diffround_overflow ? diff_10>>1 : diff_10; exp_sub_8 = diffround_overflow ? exp_sub_7+1 : exp_sub_7. Rounding (all registered): with s = fpuf_15 ? diff_5 : sum_5: nearest trigger = s[1], exception = !s[0] & !s[2]; +inf trigger = \|s[1:0] & !sign_13; -inf trigger = \|s[1:0] & sign_13. Mode flags are (rm_16==00), (rm_16==10), (rm_16==11); each enable = registered mode flag & registered trigger (& !exception for nearest); round_enable = OR of the three enables, registered. Result: outfp = fpuf_21 ? {sign_19, exp_sub_8, diff_11[53:2]} : {sign_19, exp_add_9, sum_11[53:2]}.

### cvdp_chipverilog_fpu_div_0007

1. **contradiction** (high). The prompt guidance demands an asynchronous reset; the reference reset is synchronous, and the cycle-accurate comparison sees the difference.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), synchronous: sampled only on the rising edge of `clk`).
2. **missing** (high). Outputs are compared cycle by cycle, but the prompt gives neither the enable-pipeline length, the register stages of the operand/exponent path, the quotient bit timing, nor the output selection and alignment.
   - Applied to the prompt.
   - Added:
     ### Cycle-level behaviour (the outputs are compared every clock cycle) All registers update on the rising edge of `clk` from the values held before that edge, and synchronous `rst` clears them all. - Enable timing: `enable` passes through five delay registers. When the fifth one is high, the dividend and divisor registers are loaded (this has priority over an iteration step), and one cycle after that the 6-bit counter is loaded with 53; otherwise it counts down to 0 and stops. A separate run flag is set by `enable` and stays set until reset. - Iteration: a one-cycle-delayed copy of "counter is not zero" gates the compare/subtract/shift step, and the quotient bit written is the one indexed by the current counter value. So the first operation writes bits 52 down to 0 and bit 53 stays 0. The quotient is cleared only by reset. Two output copies of the quotient and remainder registers follow them one cycle later. - Remainder capture: in the single cycle where the delayed not-zero flag is low and its further one-cycle-delayed copy is high, the dividend register is saved as the 54-bit remainder, and a remainder top bit is saved as 1 unless the divisor exceeds the dividend. - Operand path (updates every cycle while the run flag is set): each fraction is registered twice. The leading-zero count of the second copy (0 to 52, 52 for zero) is registered, and the second copy shifted left by that registered count is registered again. A normalized significand is {2'b01, second fraction copy}; a denormal one is {1'b0, shifted copy, 1'b0}. Normal or denormal is decided from the current input exponent. - Exponent path (also only while the run flag is set), each item its own 12-bit (flags 1-bit) register fed by the previous register values: T = expA + 1023; U1 = expB > T; D1 = U1 ? expB - T : 0; F1 = T - expB; F2 = U1 ? 0 : F1; SA = A normal ? 0 : registered leading-zero count of A; SB likewise; U2 = SA > F2; D2 = U2 ? SA - F2 : 0; D3 = D2 + D1; G = D3 > 51; D4 = G ? 52 : D3; F3 = U2 ? 0 : F2 - SA; F4 = F3 + SB; Z = (F4 is 0); N = Z ? 0 : 1; F5 = quotient copy bit 53 ? F4 : F4 - N. Also registered while the run flag is set: a 7-bit alignment amount 52 - D4; the 108-bit value {54-bit quotient copy, remainder top bit, low 53 bits of the remainder copy} shifted left by that amount (using the previously registered amount); and the upper 52 bits of the quotient copy (bits 53:2) shifted right by D4. - `exponent_out` is registered every cycle (run flag or not) as F5, or 0 when the current `opa` magnitude is zero. `sign` is combinational from the current inputs. - `mantissa_7` is combinational: {1'b0, F5 != 0, M, R[55], OR of R[54:0]}. When Z is set, M is the registered right-shifted quotient and R is the top 56 bits of the registered 108-bit shifted value. Otherwise, if F4 equals 1 or quotient copy bit 53 is set, M is quotient copy bits 52:1 and R is {quotient copy bit 0, remainder top bit, remainder copy[52:0], 1'b0}; else M is quotient copy bits 51:0 and R is {remainder top bit, remainder copy[52:0], 2'b00}.

### cvdp_chipverilog_fpu_exceptions_0008

1. **contradiction** (high). The guidance demands an asynchronous reset, while the description and reference use a synchronous reset.
   - Applied to the prompt.
   - Was: Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)
   - Now: Active-High (1 to reset), Synchronous (`always @(posedge clk)`)
2. **contradiction** (high). The generated NaN has fraction bit 51 = 0 and bit 50 = 1, which by the prompt's own definition (bit 51 set = quiet) is not a quiet NaN.
   - Applied to the prompt.
   - Was: the module constructs a quiet NaN using the exponent field set to all ones and a quiet NaN pattern derived from operand A.
   - Now: the module constructs a NaN with the exponent field all ones, fraction bits [51:50] = 2'b01 (bit 51 is 0) and fraction bits [49:0] copied from operand A.
3. **missing** (high). Equivalence is cycle accurate, but the number of register stages between the inputs and each output is never stated.
   - Applied to the prompt.
   - Added:
     Register stages (every name below is a register updated when enable is 1; each uses the previous-cycle value of the registers it reads): (1) operand zero/NaN/infinity flags, operation flags, rounding-mode flags and the in_except-is-zero flag; (2) NaN_input, SNaN_input, the operand-A-is-NaN flag, the divide and 0*infinity case flags, mul_inf (which also reads the registered 0*infinity flag), div_inf, add_inf, sub_inf, addsub_inf_invalid and the multiply/divide underflow flags; (3) addsub_inf (infinity add/sub and not invalid), underflow trigger, invalid trigger. Then: out_inf_trigger from addsub_inf, mul_inf, div_inf, divide-by-zero and exponent_in > 2046; positive/negative infinity flags from out_inf_trigger and in_except[63]; the round-down trigger from those flags, out_inf_trigger and the rounding flags; a registered maximum-finite magnitude; a registered infinity-or-maximum magnitude selected by the round-down trigger; overflow and inexact triggers from out_inf_trigger, underflow trigger, mantissa_in and NaN_input; the exception trigger from the four registered flag triggers; the enable trigger from the exception trigger, out_inf_trigger and NaN_input; the NaN-output trigger from NaN_input and the invalid trigger; a generated-NaN select (invalid trigger and not SNaN_input); two NaN payload registers (first the operand payload chosen from the current opa/opb, then the choice between it and the generated NaN); three result registers in series (underflow selection, then infinity selection, then NaN selection, each taking sign from the current in_except[63]). Finally ex_enable, the five flags and out are registered from the enable trigger, the triggers and the third result register.

### cvdp_chipverilog_fpu_mul_0009

1. **contradiction** (high). The guidance demands an asynchronous reset, while the reference resets synchronously and the description never asks for an asynchronous one.
   - Not applied: would spell out the pipeline.
   - Was: Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)
   - Now: Active-High (1 to reset), Synchronous (`always @(posedge clk)`)
2. **missing** (high). The sum chain is not balanced, so with inputs changing every cycle the outputs depend on the exact slice ranges, the order of the sums and the registers each stage reads; none of this is stated, only the operand widths.
   - Not applied: would spell out the pipeline.
   - Added:
     Partial-product and sum chain (all registers, enabled by enable, each reading the previous-cycle values): a=mul_a[23:0]*mul_b[16:0], b=mul_a[23:0]*mul_b[33:17], c=mul_a[23:0]*mul_b[50:34], d=mul_a[23:0]*mul_b[52:51], e=mul_a[40:24]*mul_b[16:0], f=mul_a[40:24]*mul_b[33:17], g=mul_a[40:24]*mul_b[52:34], h=mul_a[52:41]*mul_b[16:0], i=mul_a[52:41]*mul_b[33:17], j=mul_a[52:41]*mul_b[52:34] (product_a..product_j). sum_0=a[40:17]+b, sum_1=sum_0[41:7]+e, sum_2=sum_1[35:10]+c, sum_3=sum_2[41:7]+h, sum_4=sum_3+f, sum_5=sum_4[36:10]+d, sum_6=sum_5[27:7]+i, sum_7=sum_6+g, sum_8=sum_7[36:17]+j. product is registered from {sum_8, sum_7[16:0], sum_5[6:0], sum_4[9:0], sum_2[6:0], sum_1[9:0], sum_0[6:0], a[16:0]}. Later registers, same rule: exponent_terms; exponent_gt_expoffset and exponent_under (from exponent_terms); exponent_1 = exponent_terms-1022; exponent_2 = exponent_gt_expoffset ? exponent_1 : 0; product_shift_2 = copy of the combinational product_shift; exponent_gt_prodshift = exponent_2 > product_shift_2; exponent_3 = exponent_2 - product_shift (the unregistered one); exponent_4 = exponent_gt_prodshift ? exponent_3 : 0; exponent_et_zero = (exponent_4 == 0); exponent_5 = in_zero ? 0 : exponent_4; product_1 = product >> exponent_under; product_2 = exponent_gt_expoffset ? product : product_1; product_3 = product_2 << product_shift_2; product_4 = product_2 << exponent_2; product_5 = exponent_gt_prodshift ? product_3 : product_4; product_6 = exponent_et_zero ? product_5 >> 1 : product_5; product_lsb = \|product_6[51:0]. Operand side: mantissa_a/b and exponent_a/b are registered from opa/opb, a_is_norm/b_is_norm from exponent_a/b, mul_a/b from the flag and mantissa, a_is_zero/b_is_zero directly from opa/opb[62:0], in_zero from a_is_zero\|b_is_zero, sign directly from opa[63]^opb[63].
3. **tb_defect** (medium). Grading by sequential equivalence over the wide multiplier pipeline does not finish even for a copy of the reference, so a correct solution cannot be shown to pass.
   - Not fixed: reported only.

### cvdp_chipverilog_fpu_mul_pipeline_0010

1. **missing** (high). The testbench multiplies a denormal by a large normal number and expects signed zero, whereas the exact product is a normal number; the prompt never says denormal inputs are treated as zero.
   - Applied to the prompt.
   - Was: - The mul_a and mul_b are 53-bit values storing the mantissa with implicit leading 1 for normalized inputs.
   - Now: - The mul_a and mul_b are 53-bit values storing the mantissa with implicit leading 1 for normalized inputs. - Denormalized inputs are not supported: any operand with an all-zero exponent field is treated as zero, so the result is a zero carrying the product sign.
2. **missing** (low). Checks sample outfp exactly 21 enabled rising edges after the operands are first sampled, and the latency is only implied by the length of the sign register chain.
   - Applied to the prompt.
   - Was: output ready: Asserted when the fixed-latency pipeline completes and the result is valid.
   - Now: output ready: Asserted when the fixed-latency pipeline completes and the result is valid. The pipeline accepts a new operand pair every enabled cycle, and outfp shows the result of a pair after the 21st enabled rising edge counting the edge that samples it.
3. **contradiction** (low). The prompt guidance demands an asynchronous reset; the reference reset is synchronous, and the cycle-accurate comparison sees the difference.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), synchronous: sampled only on the rising edge of `clk`).

### cvdp_chipverilog_fpu_round_0011

1. **contradiction** (high). The prompt guidance demands an asynchronous reset; the reference reset is synchronous, and the cycle-accurate comparison sees the difference.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), synchronous: sampled only on the rising edge of `clk`).

### cvdp_chipverilog_fpu_sub_0012

1. **missing** (medium). The prompt does not say whether the denormal and non-zero flags (and the alignment operands) are registers or wires; each choice changes the cycle-by-cycle result.
   - Applied to the prompt.
   - Was: After operand selection, the module detects whether the selected small and large operands are denormalized.
   - Now: The flags small_is_denorm, large_is_denorm, large_norm_small_denorm and small_is_nonzero are each registers inside the clocked block, as are exponent_diff, minuend, subtrahend and subtra_shift; every one of them is computed from the previous values of the signals it depends on (so the hidden bits of minuend and subtrahend come from the registered denormal flags). After operand selection, the module detects whether the selected small and large operands are denormalized.

### cvdp_chipverilog_i2c_master_bit_ctrl_0013

1. **contradiction** (medium). The interface block in the prompt lists cmd_ack, busy, al and dout without a direction, so they read as inputs (cmd_ack/busy/al 4 bits wide), unlike the reference and the header.
   - Applied to the prompt.
   - Was: input [ 3:0] cmd, cmd_ack, busy, al, input din, dout, input scl_i, output scl_o, scl_oen, input sda_i, output sda_o, sda_oen
   - Now: input [ 3:0] cmd, output reg cmd_ack, output reg busy, output reg al, input din, output reg dout, input scl_i, output scl_o, output reg scl_oen, input sda_i, output sda_o, output reg sda_oen
2. **contradiction** (high). rst does not do everything nReset does (the clock-stretch flag is untouched and the divider loads clk_cnt instead of 0), and the synchronizer stages reset to 0 although the text says the SCL/SDA signals start high.
   - Applied to the prompt.
   - Was: On synchronous reset `rst = 1`, the same logical reset behavior is applied on the next rising edge of `clk`.
   - Now: On synchronous reset `rst = 1`, the same logical reset behavior is applied on the next rising edge of `clk`, with these exceptions and details: the clock-stretch flag `slave_wait` is cleared only by `nReset`, not by `rst`; the delayed copy of `scl_oen` and `dout` have no reset; under `nReset` the divider counter is 0 and `clk_en` is 1, while under `rst` the counter is loaded from `clk_cnt` with `clk_en` 1; the two-stage capture registers `cSCL` and `cSDA` reset to 0 (the three-sample histories, filtered and delayed signals reset to 1); the START and STOP detect flags reset to 0.
3. **missing** (high). Outputs are compared every cycle, but which of these signals are registered (notably the START/STOP flags, written like wires) and how the STOP exemption for arbitration loss is sampled are not stated.
   - Applied to the prompt.
   - Was: Processing Flow: The processing flow of `i2c_master_bit_ctrl`
   - Now: Register stages (every one updates on the rising edge of `clk`): a one-cycle-delayed copy of `scl_oen`; `slave_wait`, set when `scl_oen` is high, its delayed copy is low and `sSCL` is low, and held while `sSCL` stays low; `sSCL` and `sSDA` (registered majority of the histories) and `dSCL`, `dSDA` (registered copies of them); `sta_condition` and `sto_condition`, which are registers loaded with the expressions given above; `busy`, updated from those registered flags; `dout`; and a flag that records, only on cycles with `clk_en` high, whether `cmd` is STOP. `scl_sync` is combinational: `dSCL` high, `sSCL` low and `scl_oen` high. `al` is a register reloaded every cycle (not sticky): it is (arbitration checking enabled and `sSDA` low and `sda_oen` high) or (FSM not idle and `sto_condition` and the recorded STOP flag low). A set `al` returns the FSM to idle on the following edge, like `rst`. Processing Flow: The processing flow of `i2c_master_bit_ctrl`
4. **missing** (high). The number of timing phases of each command and the scl_oen/sda_oen values in each phase are not given, so the cycle-exact waveform cannot be derived.
   - Applied to the prompt.
   - Was: Processing Flow: The processing flow of `i2c_master_bit_ctrl`
   - Now: Command phases. Each phase takes one `clk_en` tick, and its outputs are registered on that tick; the idle tick only decodes `cmd`, keeps `scl_oen` and `sda_oen`, and disables arbitration checking. Values are (scl_oen, sda_oen), where "keep" means unchanged. START has five phases: (keep, 1), (1, 1), (1, 0), (1, 0), (0, 0). STOP has four: (0, 0), (1, 0), (1, 0), (1, 1). READ has four: (0, 1), (1, 1), (1, 1), (0, 1). WRITE has four: (0, din), (1, din), (1, din), (0, din), with din taken live at each tick and arbitration checking enabled only by the third phase (disabled again by the fourth). The tick of the last phase returns to idle and sets `cmd_ack`; `cmd_ack` is cleared on every other clock cycle. Processing Flow: The processing flow of `i2c_master_bit_ctrl`

### cvdp_chipverilog_i2c_master_byte_ctrl_0014

1. **contradiction** (high). The interface block in the prompt declares a single port `output enable`, which contradicts the port list described in the same prompt and the reference.
   - Applied to the prompt.
   - Was: module i2c_master_byte_ctrl ( output enable );
   - Now: module i2c_master_byte_ctrl ( input clk, input rst, input nReset, input ena, input [15:0] clk_cnt, input start, input stop, input read, input write, input ack_in, input [7:0] din, output reg cmd_ack, output reg ack_out, output [7:0] dout, output i2c_busy, output i2c_al, input scl_i, output scl_o, output scl_oen, input sda_i, output sda_o, output sda_oen );
2. **missing** (high). din is loaded a second time when the START completes, and the control signals are registered pulses; both change dout cycle by cycle and neither is stated.
   - Applied to the prompt.
   - Was: When leaving idle to start a command, ld is asserted to load din and initialize the bit counter.
   - Now: When leaving idle to start a command, ld is asserted to load din and initialize the bit counter. ld is asserted a second time when the START command is acknowledged in ST_START, reloading din into sr and reloading the counter. core_cmd, core_txd, shift, ld, cmd_ack and ack_out are all registers: shift, ld and cmd_ack are one-cycle pulses, so sr and dcnt change one clock after the decision that asserts them. rst and i2c_al also clear ack_out. In the cycle the ACK bit is acknowledged in ST_ACK, core_txd is set to 1 instead of ack_in.

### cvdp_chipverilog_i2c_master_top_0015

1. **contradiction** (high). The interface block in the prompt declares ports made of prose words, contradicting the port list in the same prompt and the reference.
   - Applied to the prompt.
   - Was: module i2c_master_top ( output registration, input SCL, input SDA, output control, output receive, output status, output transmit, output command );
   - Now: module i2c_master_top ( input wb_clk_i, input wb_rst_i, input arst_i, input [2:0] wb_adr_i, input [7:0] wb_dat_i, output reg [7:0] wb_dat_o, input wb_we_i, input wb_stb_i, input wb_cyc_i, output reg wb_ack_o, output reg wb_inta_o, input scl_pad_i, output scl_pad_o, output scl_padoen_o, input sda_pad_i, output sda_pad_o, output sda_padoen_o );
2. **missing** (high). The default of ARST_LVL is not given; it fixes the polarity of the arst_i port in the default build that is graded.
   - Applied to the prompt.
   - Was: In the code, the asynchronous reset is normalized into an internal active-low reset signal by rst_i = arst_i ^ ARST_LVL.
   - Now: In the code, the asynchronous reset is normalized into an internal active-low reset signal by rst_i = arst_i ^ ARST_LVL. ARST_LVL is a module parameter with default 1'b0, so by default arst_i is active low.
3. **contradiction** (high). In the reference cr[2:1] and cr[0] clear on every non-write cycle, not only together with done/i2c_al, and no bit is auto-cleared during any acknowledged write cycle.
   - Applied to the prompt.
   - Was: At the same time, the reserved bits cr[2:1] and the interrupt acknowledge bit cr[0] are also automatically cleared.
   - Now: The reserved bits cr[2:1] and the interrupt acknowledge bit cr[0] are cleared on every clock cycle that is not an acknowledged write (whether or not done or i2c_al is asserted). During an acknowledged write cycle to any address, none of the cr bits are auto-cleared; cr only changes if it is the addressed register and the core is enabled.
4. **tb_defect** (high). The testbench does not compile (missing parentheses), so the official tool falls back to equivalence with the reference; grading is therefore not blocked and no testbench edit is proposed.
   - Not fixed: reported only.

### cvdp_chipverilog_id_stage_0017

1. **missing** (high). The testbench reads internal signals by hierarchical name; alu_src2_mux and decoding_op_is_store are never named, so a correct design fails to compile.
   - Applied to the prompt.
   - Was: The central control logic is implemented using a combinational case statement based on the decoded opcode.
   - Now: The central control logic is implemented using a combinational case statement based on the decoded opcode. It uses these internal signals of exactly these names: write_back_en, write_back_result_mux, ex_alu_cmd[2:0], alu_src2_mux (1 selects the sign-extended immediate as the second ALU operand, 0 selects reg_read_data_2), decoding_op_is_branch and decoding_op_is_store.
2. **missing** (high). Grading requires BZ to select the sign-extended immediate as the second ALU operand, which the input does not list.
   - Applied to the prompt.
   - Was: For immediate-based instructions, load instructions, and store instructions,
   - Now: For immediate-based instructions, load instructions, store instructions and the BZ branch instruction,
3. **contradiction** (high). The input defines ir_src2 as instruction bits [5:3], but for ST grading requires decoding_op_src2 to be bits [11:9].
   - Applied to the prompt.
   - Was: For other instructions, it is assigned from ir_src2.
   - Now: For other instructions, it is assigned from ir_src2; for ST, ir_src2 (and therefore decoding_op_src2 as well as reg_read_addr_2) is the field instruction_reg[11:9].
4. **missing** (high). Grading requires the memory write data field to carry reg_read_data_2 even for non-store instructions (and the destination field to be kept for ST); the input suggests it depends on the instruction type.
   - Applied to the prompt.
   - Was: These values are then used as ALU operands or as memory write data, depending on the instruction type.
   - Now: These values are then used as ALU operands or as memory write data. The mem_write_data field always carries reg_read_data_2 and the destination field always carries ir_dest_with_bubble, for every instruction; only mem_write_en and write_back_en depend on the instruction type.

### cvdp_chipverilog_if_stage_0018

1. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_mem_stage_0019

1. **contradiction** (low). The prompt guidance demands an asynchronous reset; the reference reset is synchronous, and the cycle-accurate comparison sees the difference.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), synchronous: sampled only on the rising edge of `clk`).

### cvdp_chipverilog_or1200_cpu_0029

1. **missing** (high). The equivalence check needs matching instance names, which the input never states.
   - Applied to the prompt.
   - Added:
     Name every submodule instance exactly like its module (for example `or1200_genpc or1200_genpc (...)`, `or1200_rf or1200_rf (...)`).
2. **missing** (high). Several top-level connections that grading checks are not stated and are not implied by the port names (notably the exception unit write data).
   - Applied to the prompt.
   - Added:
     Connections not implied by the port names: or1200_except.datain = operand_b (not spr_dat_cpu), or1200_except.lsu_addr = dcpu_adr_o, or1200_except.sig_range = 1'b0, or1200_genpc.genpc_stop_prefetch = 1'b0, or1200_genpc.lr_restor = operand_b, or1200_genpc.binsn_addr = lr_sav, or1200_genpc.spr_dat_i = spr_dat_cpu, or1200_operandmuxes.ex_forw = rf_dataw, or1200_sprs.addrbase = operand_a, or1200_sprs.dat_i = operand_b, or1200_lsu.addrbase = operand_a, or1200_lsu.lsu_datain = operand_b, the link input of or1200_wbmux (muxin_d) = {lr_sav, 2'b00}.
3. **contradiction** (medium). Almost every vector port in the printed submodule headers is shown as [1:0], which is not the width of the compiled cells.
   - Applied to the prompt.
   - Added:
     Note: the [1:0] ranges in the submodule header listings above are placeholders and wrong; use the real widths from the files in rtl/cells/ and or1200_defines.v (data and address ports are 32 bits, etc.).
4. **tb_defect** (high). The provided _support_stubs.v does not compile (memory macros declared with 1-bit ports), so a solution compiled with the provided cells cannot pass; no prompt edit fixes this.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_ctrl_0030

1. **missing** (high). The NOP word also has bit 22 set; ex_insn and wb_insn are outputs, so the exact value is compared.
   - Applied to the prompt.
   - Was: Reset and flush force the instruction registers to the special OR1200 NOP encoding whose bit 16 is set, allowing `id_void` and `ex_void` to detect void/NOP instructions.
   - Now: Reset and flush force the instruction registers to the special OR1200 NOP encoding whose bit 16 is set, allowing `id_void` and `ex_void` to detect void/NOP instructions. The full word is {`OR1200_OR32_NOP, 26'h041_0000} (bits 22 and 16 set in the low 26 bits).
2. **missing** (high). Both l.j and l.jal encode as BRANCHOP_BAL (not BRANCHOP_J), which the prompt does not state; branch_op is an output and it also selects r9 in rf_addrw.
   - Applied to the prompt.
   - Was: It identifies branch, jump, jump-register, branch-if-flag, branch-if-no-flag, and RFE operations.
   - Now: It identifies branch, jump, jump-register, branch-if-flag, branch-if-no-flag, and RFE operations. l.j and l.jal both give OR1200_BRANCHOP_BAL, l.jr and l.jalr both give OR1200_BRANCHOP_JR, and every non-branch opcode gives OR1200_BRANCHOP_NOP.
3. **missing** (high). The per-opcode alu_op values for jumps and branches cannot be derived from the prompt.
   - Applied to the prompt.
   - Was: `alu_op` selects ALU behavior such as immediate handling, MOVHI, SPR access, arithmetic, logic, shift/rotate, comparison, custom operation, or NOP.
   - Now: `alu_op` selects ALU behavior such as immediate handling, MOVHI, SPR access, arithmetic, logic, shift/rotate, comparison, custom operation, or NOP. l.j and l.jal give OR1200_ALUOP_IMM; l.bf, l.bnf, loads, stores and opcodes without an ALU meaning give OR1200_ALUOP_NOP; register-form ALU instructions give id_insn[3:0].
4. **contradiction** (high). The prompt says frozen stages hold their state, but the reference clears mac_op to NOP on every clock in which ex_freeze is high.
   - Applied to the prompt.
   - Was: When MAC support is enabled, `mac_op` decodes MAC-related instructions such as `l.maci` and `l.mac/l.msb`; otherwise `mac_op` is tied to NOP.
   - Now: When MAC support is enabled, `mac_op` decodes MAC-related instructions such as `l.maci` and `l.mac/l.msb`; otherwise `mac_op` is tied to NOP. Unlike the other EX-stage control registers, mac_op does not hold while ex_freeze is high: it is cleared to OR1200_MACOP_NOP on every such clock.
5. **missing** (high). The clearing list is only given by vague classes and omits the l.sys/l.trap/sync group entirely.
   - Applied to the prompt.
   - Was: `sel_imm` is decoded using an exclusion-style rule: explicitly listed register-type, branch-return, SPR, store, ALU, SFXX, custom, and NOP instructions clear `sel_imm`; all other opcodes default to immediate selection.
   - Now: `sel_imm` is decoded using an exclusion-style rule: explicitly listed register-type, branch-return, SPR, store, ALU, SFXX, custom, and NOP instructions clear `sel_imm`; all other opcodes default to immediate selection. The opcodes that clear it are exactly l.jalr, l.jr, l.rfe, l.mfspr, l.mtspr, the OR1200_OR32_XSYNC group, l.mac/l.msb, l.sw, l.sb, l.sh, register-form ALU, register-form set-flag, l.cust5 (only when OR1200_OR32_CUST5 is defined) and l.nop.
6. **missing** (medium). The encoding that identifies l.macrc is not stated.
   - Applied to the prompt.
   - Was: Similarly, `id_macrc_op` detects the MAC-result-read operation in the ID stage when MAC support is enabled, and `ex_macrc_op` is its EX-stage registered version.
   - Now: Similarly, `id_macrc_op` detects the MAC-result-read operation in the ID stage when MAC support is enabled, and `ex_macrc_op` is its EX-stage registered version. l.macrc is recognised as opcode OR1200_OR32_MOVHI with id_insn[16] set.
7. **missing** (medium). The prompt leaves open what non-SPR instructions load into spr_addrimm, which is an output compared every cycle.
   - Applied to the prompt.
   - Was: For `l.mfspr`, it uses `id_insn[15:0]`; for other SPR-related cases, especially `l.mtspr`, it uses the concatenation `{id_insn[25:21], id_insn[10:0]}`.
   - Now: For `l.mfspr`, it uses `id_insn[15:0]`; for other SPR-related cases, especially `l.mtspr`, it uses the concatenation `{id_insn[25:21], id_insn[10:0]}`. Every opcode other than l.mfspr, including non-SPR instructions, loads this concatenation when EX advances.
8. **missing** (medium). The bit patterns for l.sys and l.trap are not stated.
   - Applied to the prompt.
   - Was: `sig_syscall` is asserted when the instruction encoding matches `l.sys`.
   - Now: `sig_syscall` is asserted when the instruction encoding matches `l.sys`. l.sys is id_insn[31:23] == {OR1200_OR32_XSYNC, 3'b000} and l.trap is id_insn[31:23] == {OR1200_OR32_XSYNC, 3'b010}.
9. **missing** (low). Sign extension of the load/store offset is not stated.
   - Applied to the prompt.
   - Was: while load and default cases use the immediate field involving `ex_insn[15:11]` and `ex_insn[10:0]`.
   - Now: while load and default cases use the immediate field involving `ex_insn[15:11]` and `ex_insn[10:0]`. Both forms are sign-extended to 32 bits from their most significant immediate bit.
10. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_dc_fsm_0031

1. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference uses posedge rst.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)`
2. **missing** (high). saved_addr is an output, and the reference reloads its bits [31:13] from start_addr during the evaluation cycle; the input never says so, nor that the evaluation flag lasts only one cycle in CLOAD/CSTORE.
   - Applied to the prompt.
   - Was: The cache_inhibit flag is cleared on entry;
   - Now: In CLOAD and CSTORE, while hitmiss_eval is 1, saved_addr_r[31:13] is reloaded from start_addr[31:13] at the clock edge (bits [12:0] keep their value, apart from the refill word increment). hitmiss_eval is 1 only for the first cycle in CLOAD or CSTORE and is cleared at that clock edge in every case. The cache_inhibit flag is cleared on entry;

### cvdp_chipverilog_or1200_dc_ram_0032

1. **missing** (high). The equivalence check can only prove designs with memory submodules when the instance names match, and the input never states them.
   - Applied to the prompt.
   - Was: the module instantiates the Virtex-specific `dc_ram_sub` RAM model.
   - Now: the module instantiates the Virtex-specific `dc_ram_sub` RAM model (instance name `dc_ram`).
2. **tb_defect** (high). The provided memory cell file (dc_ram_sub, or1200_spram_1024x32_bw) redefines the RAM macro differently from the grader's own stub, so a solver that compiles with the provided cells cannot be graded as passing; no prompt edit can fix this.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_dc_tag_0033

1. **missing** (high). The Virtex RAM path is the active one, and the port names of dc_tag_sub are not given anywhere in the prompt or in the listed cell headers.
   - Applied to the prompt.
   - Was: When the data cache is enabled and OR1200_RAM_MODELS_VIRTEX is defined, the module instantiates the FPGA-specific dc_tag_sub RAM.
   - Now: When the data cache is enabled and OR1200_RAM_MODELS_VIRTEX is defined, the module instantiates the FPGA-specific dc_tag_sub RAM. The dc_tag_sub ports are: write port clka (clock), ena (enable), wea (write enable), addra (address), dina (write data); read port clkb (clock), addrb (address), doutb (20-bit read data). The instance connects clk to both clocks.
2. **contradiction** (high). The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_dc_top_0034

1. **missing** (high). The RAM enables and the tag write data are never stated, and they determine the RAM contents and read data compared by the equivalence check.
   - Applied to the prompt.
   - Was: The cache invalidation path is controlled by SPR writes.
   - Now: The Tag RAM is enabled when dc_en or dc_inv is high. The DCRAM is enabled by dc_en alone and addressed by dc_addr[12:2]. The Tag RAM write data is {dc_addr[31:13], dctag_v}, also during invalidation. dcsb_cab_o is 0 when the cache is disabled. The cache invalidation path is controlled by SPR writes.
2. **contradiction** (high). The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench.
   - Not fixed: reported only.
3. **contradiction** (medium). The cell interfaces printed in the prompt give placeholder widths (mostly [1:0]) that differ from the provided cell files, so a solver that sizes its wires from them connects the wrong bits.
   - Applied to the prompt.
   - Was: The following pre-verified submodule cells are available in your workspace under `rtl/cells/` and will be compiled together with your top module:
   - Now: The port widths in the interface listings below are placeholders; take the true widths from the cell files. The following pre-verified submodule cells are available in your workspace under `rtl/cells/` and will be compiled together with your top module:

### cvdp_chipverilog_or1200_dmmu_tlb_0035

1. **missing** (high). OR1200_RAM_MODELS_VIRTEX is defined, so these two modules are the storage that grading compares against, but the prompt names neither them nor their ports (its cell list shows only or1200_spram_64x24, which is unused here).
   - Applied to the prompt.
   - Was: When OR1200_RAM_MODELS_VIRTEX is defined, the module instantiates Virtex-specific RAM modules.
   - Now: When OR1200_RAM_MODELS_VIRTEX is defined, the module instantiates Virtex-specific RAM modules. These are dtlb_mr_sub (instance dtlb_ram, 14-bit data) and dtlb_tr_sub (instance dtlb_tr_ram, 24-bit data). Each has ports clka, ena, wea, addra[5:0], dina, clkb, addrb[5:0] and doutb; connect clka and clkb to clk, ena and wea to the array's enable and write enable, addra and addrb to tlb_index, dina to the write entry and doutb to the read entry.
2. **contradiction** (high). The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_dmmu_top_0036

1. **contradiction** (medium). The cell interfaces printed in the prompt give placeholder widths (mostly [1:0]) that differ from the provided cell files, so a solver that sizes its wires from them connects the wrong bits.
   - Applied to the prompt.
   - Was: The following pre-verified submodule cells are available in your workspace under `rtl/cells/` and will be compiled together with your top module:
   - Now: The port widths in the interface listings below are placeholders; take the true widths from the cell files. The following pre-verified submodule cells are available in your workspace under `rtl/cells/` and will be compiled together with your top module:
2. **contradiction** (high). The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench.
   - Not fixed: reported only.
3. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_du_0037

1. **missing** (high). The condition, width of the toggle and reset value of dbg_is_o in the active (status unimplemented) configuration are not stated.
   - Applied to the prompt.
   - Was: When status support is marked unimplemented, dbg_lss_o is fixed to 0 and dbg_is_o is generated by a small temporary activity-toggle mechanism.
   - Now: When status support is marked unimplemented, dbg_lss_o is fixed to 0 and dbg_is_o is generated by a small temporary activity-toggle mechanism. Concretely, dbg_is_o is a 2-bit register reset to 0 that inverts both bits on every clk edge where ex_freeze is 0 and the execute instruction is not a NOP (a NOP means ex_insn[31:26] equals OR1200_OR32_NOP and ex_insn[16] is 1); otherwise it holds.
2. **missing** (high). Which du_except bit maps to which except_stop/DRR bit, and that only the highest set bit is decoded, are not stated.
   - Applied to the prompt.
   - Was: The du_except input is already described in the source as an exception vector masked by DSR. Inside this module, du_except is decoded into the 14-bit except_stop vector.
   - Now: The du_except input is already described in the source as an exception vector masked by DSR. Inside this module, du_except is decoded into the 14-bit except_stop vector. The decoding is a priority encoder (only the highest set bit of du_except counts) setting one bit of except_stop, using the OR1200_DU_DRR_* bit positions: du_except[12] to TTE, [11] IE, [10] IME, [9] IPFE, [8] BUSEE, [7] IIE, [6] AE, [5] DME, [4] DPFE, [3] BUSEE, [2] RE, [1] TE, [0] SCE; du_except of 0 gives 0.
3. **missing** (high). Without OR1200_DU_HWBKPTS (the active configuration) only bits 23:22 of DMR1 are stored, which the input does not say; reading DMR1 back would differ.
   - Applied to the prompt.
   - Was: Implemented registers are written on the rising edge of clk when their select signal is active and spr_write is asserted, and are reset asynchronously on rst.
   - Now: Implemented registers are written on the rising edge of clk when their select signal is active and spr_write is asserted, and are reset asynchronously on rst. DMR1 is 25 bits and DMR2 24 bits (spr_dat_i[23:0]). Without OR1200_DU_HWBKPTS, a DMR1 write stores only spr_dat_i[23:22] (in bits 23:22) and all other DMR1 bits are 0.
4. **missing** (high). The input does not define which instructions count as NOP for single-step (opcode and bit 16).
   - Applied to the prompt.
   - Was: If single-step support is enabled, non-NOP execute-stage instructions can assert it when the corresponding DMR1 bit is set.
   - Now: If single-step support is enabled, non-NOP execute-stage instructions can assert it when the corresponding DMR1 bit is set. Here a NOP is an instruction with ex_insn[31:26] == OR1200_OR32_NOP and ex_insn[16] == 1.
5. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference uses posedge rst.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)`

### cvdp_chipverilog_or1200_except_0038

1. **missing** (high). int_pending depends on delayed_iee[2], but how delayed_iee is updated (and hence the 3-cycle delay) is not stated.
   - Applied to the prompt.
   - Was: The module maintains delayed interrupt-enable state in delayed_iee.
   - Now: The module maintains delayed interrupt-enable state in delayed_iee. It is a 3-bit shift register on clk, reset to 0: while sr[2] is 0 it is cleared, otherwise it shifts in a 1 (delayed_iee <= {delayed_iee[1:0], 1}).
2. **missing** (high). The bubble case (EX advances while ID is frozen) and how ex_dslot and its delayed copies are loaded are not stated; both change EPCR/EEAR and the pending conditions.
   - Applied to the prompt.
   - Was: They are then propagated into the EX stage when ex_freeze is not asserted.
   - Now: They are then propagated into the EX stage when ex_freeze is not asserted. On such an edge ex_pc takes id_pc, delayed1_ex_dslot takes ex_dslot and delayed2_ex_dslot takes delayed1_ex_dslot; if id_freeze is also not asserted, ex_dslot takes branch_taken and ex_exceptflags takes id_exceptflags, but if id_freeze is asserted, ex_dslot and ex_exceptflags are cleared to 0. flushpipe also clears ex_dslot and both delayed copies.
3. **contradiction** (high). The guidance gives a priority order that differs from the order in the description, which is the one the reference implements.
   - Applied to the prompt.
   - Was: **Exception Vectors & Priorities (Highest to Lowest)**
   - Now: **Exception Vector Addresses (listed by address; this list is NOT the priority order, use the priority order given in the description above)**
4. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference uses posedge rst, as the description says.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)`

### cvdp_chipverilog_or1200_freeze_0039

1. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_genpc_0040

1. **missing** (high). branch_op 3'd7 with no SPR write and no exception falls into the SPR-write arm, which the prompt does not say; the equivalence check drives all input values.
   - Applied to the prompt.
   - Was: For RFE, the next PC is taken from epcr.
   - Now: For RFE, the next PC is taken from epcr. The unused branch_op code 3'd7 (with spr_pc_we and except_start low) behaves like an SPR PC write on the combinational outputs: pc is spr_dat_i and taken is 0.
2. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_gmultp2_32x32_0041

1. **contradiction** (medium). The guidance calls RST active-high but shows a negedge sensitivity list; the reference resets on the rising edge of an active-high RST.
   - Applied to the prompt.
   - Was: `always @(posedge CLK or negedge RST)`
   - Now: `always @(posedge CLK or posedge RST)`
2. **contradiction** (high). Resetting p0 as this rule demands changes the value on P in the first cycle after reset compared with the reference.
   - Applied to the prompt.
   - Was: All registers must have deterministic reset states.
   - Now: Only the output pipeline register p1 is reset; p0 has no reset.

### cvdp_chipverilog_or1200_ic_fsm_0042

1. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference uses posedge rst.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)`
2. **missing** (low). After the evaluation phase, a withdrawn request with tagcomp_miss=0 and icqmem_ci_i=0 takes the hit branch and stays in CFETCH; the input does not state this priority explicitly.
   - Applied to the prompt.
   - Was: the FSM also returns to IDLE and clears hitmiss_eval, load, and cache_inhibit.
   - Now: the FSM also returns to IDLE and clears hitmiss_eval, load, and cache_inhibit. This applies after the miss-refill and hit conditions, in that order: outside the initial evaluation phase, a withdrawn request with tagcomp_miss = 0 and icqmem_ci_i = 0 is handled as a hit and the FSM stays in CFETCH.

### cvdp_chipverilog_or1200_ic_ram_0043

1. **missing** (high). The equivalence check can only prove designs with memory submodules when the instance names match, and the input never states them.
   - Applied to the prompt.
   - Was: by instantiating a RAM module named ic_ram_sub.
   - Now: by instantiating a RAM module named ic_ram_sub (instance name ic_ram0).
2. **tb_defect** (high). The provided memory cell file (ic_ram_sub, or1200_spram_128x32) redefines the RAM macro differently from the grader's own stub, so a solver that compiles with the provided cells cannot be graded as passing; no prompt edit can fix this.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_ic_tag_0044

1. **missing** (high). The Virtex RAM path is the active one, and the port names of ic_tag_sub are not given anywhere in the prompt or in the listed cell headers.
   - Applied to the prompt.
   - Was: When OR1200_NO_IC is not defined and OR1200_RAM_MODELS_VIRTEX is defined, the module uses a Virtex/FPGA-specific RAM implementation by instantiating ic_tag_sub.
   - Now: When OR1200_NO_IC is not defined and OR1200_RAM_MODELS_VIRTEX is defined, the module uses a Virtex/FPGA-specific RAM implementation by instantiating ic_tag_sub. The ic_tag_sub ports are: write port clka (clock), ena (enable), wea (write enable), addra (address), dina (write data); read port clkb (clock), addrb (address), doutb (20-bit read data). The instance connects clk to both clocks.
2. **contradiction** (high). The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_ic_top_0045

1. **missing** (high). The equivalence check can only prove designs with memory submodules when the instance names match, and the input never states them.
   - Applied to the prompt.
   - Was: This top-level module instantiates three core submodules.
   - Now: This top-level module instantiates three core submodules (each with an instance name equal to its module name: or1200_ic_fsm, or1200_ic_ram, or1200_ic_tag).
2. **contradiction** (medium). The printed headers give or1200_ic_ram a 2-bit addr/datain/dataout and or1200_ic_tag a 2-bit addr/datain and 3-bit tag, contradicting the 11/32/9/20/19-bit connections the description and the provided cells require.
   - Applied to the prompt.
   - Added:
     Note on the submodule headers listed above: in the provided cells the data RAM has addr [12:2], datain/dataout [31:0]; the tag RAM has addr [8:0] (ic_addr[12:4]), datain [19:0] and tag [18:0]; the mbist ports exist only when OR1200_BIST is defined. Follow the cell sources, not the abbreviated headers.
3. **tb_defect** (high). or1200_ic_tag instantiates ic_tag_sub, so every candidate compiled with the provided cells fails the compile gate; no prompt edit can fix this.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_if_0046

1. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_immu_tlb_0047

1. **missing** (high). The equivalence check can only prove designs with memory submodules when the instance names match, and the input never states them.
   - Applied to the prompt.
   - Was: the module instantiates the Virtex-specific RAM macros itlb_tr_sub and itlb_mr_sub,
   - Now: the module instantiates the Virtex-specific RAM macros itlb_tr_sub (instance name itlb_tr_ram) and itlb_mr_sub (instance name itlb_mr_ram),
2. **missing** (medium). The bit positions of the readback fields, in particular where the index field sits in the MR format, are not stated.
   - Applied to the prompt.
   - Was: and zero-filled unused fields. The spr_dat_o readback selection
   - Now: and zero-filled unused fields. Readback bit positions: MR format has vpn in [31:19], the 6-bit tlb_index (ANDed with v) in [18:13], zeros in [12:1] and v in [0]; TR format has ppn in [31:13], zeros in [12:8], uxe in [7], sxe in [6], zeros in [5:2], ci in [1] and zero in [0]. The spr_dat_o readback selection
3. **tb_defect** (high). The provided memory cell file (itlb_*_sub, or1200_spram_64x14/64x22) redefines the RAM macro differently from the grader's own stub, so a solver that compiles with the provided cells cannot be graded as passing; no prompt edit can fix this.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_immu_top_0048

1. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference uses posedge rst.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)`
2. **missing** (high). The TLB-miss and page-fault tag values are observable outputs and neither their values nor their macro names are given.
   - Applied to the prompt.
   - Was: with the priority order of TLB miss over page fault over downstream tag.
   - Now: with the priority order of TLB miss over page fault over downstream tag (TLB miss tag = OR1200_DTAG_TE = 4'hd, page fault tag = OR1200_DTAG_PE = 4'hc).
3. **missing** (high). The local retry term is qualified by immu_en, which the input does not say.
   - Applied to the prompt.
   - Was: from the local wait condition during an ITLB SPR access.
   - Now: from the local wait condition during an ITLB SPR access: icpu_rty_o = qmemimmu_rty_i OR (the gated ITLB SPR access, spr_cs while not disabled by dis_spr_access, AND immu_en).
4. **missing** (medium). It is unstated whether "valid SPR access" means spr_cs or the dis_spr_access-gated request; the reference selects on spr_cs alone.
   - Applied to the prompt.
   - Was: When there is a valid SPR access, spr_dat_o returns
   - Now: When spr_cs is 1 (not gated by dis_spr_access), spr_dat_o returns
5. **contradiction** (medium). The printed or1200_immu_tlb header gives vaddr 2 bits and ppn 32 bits, while the provided cell file and the reference use vaddr[31:0] and ppn[31:13].
   - Applied to the prompt.
   - Added:
     Note on the or1200_immu_tlb header listed above: in the provided cell, vaddr is 32 bits ([31:0]), ppn is [31:13], and the mbist ports exist only when OR1200_BIST is defined. Follow the cell source, not the abbreviated header.
6. **missing** (high). The equivalence check can only prove designs with memory submodules when the instance names match, and the input never states them.
   - Applied to the prompt.
   - Was: In a normal IMMU build, the module instantiates the instruction-side ITLB.
   - Now: In a normal IMMU build, the module instantiates the instruction-side ITLB (module or1200_immu_tlb, instance name or1200_immu_tlb).
7. **tb_defect** (high). The provided memory cell file (itlb_*_sub in _support_stubs.v) redefines the RAM macro differently from the grader's own stub, so a solver that compiles with the provided cells cannot be graded as passing; no prompt edit can fix this.
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_iwb_biu_0049

1. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference resets asynchronously on posedge.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)` (the Wishbone registers use `always @(posedge wb_clk_i or posedge wb_rst_i)`)
2. **contradiction** (high). The reference keeps repeated_access_ack high for every RISC cycle in which the condition holds; a one-cycle pulse as stated is not equivalent.
   - Applied to the prompt.
   - Was: When repeated_access & biu_cyc_i & biu_stb_i is detected in the RISC clock domain, repeated_access_ack is asserted for one RISC clock cycle to complete the internal request quickly.
   - Now: repeated_access_ack is a register on clk (reset 0) that in every cycle takes the value of repeated_access & biu_cyc_i & biu_stb_i, so it stays high as long as the condition holds.
3. **missing** (high). The load and assertion conditions of the registered Wishbone outputs (de-assertion on wb_ack_i, biu_cab_i forcing cyc, cyc not depending on stb, the CAB address update) are not stated.
   - Applied to the prompt.
   - Was: In registered-output mode, the Wishbone address, data, select, write-enable, cycle, strobe, and optional burst-related outputs are updated on wb_clk_i.
   - Now: In registered-output mode, the Wishbone address, data, select, write-enable, cycle, strobe, and optional burst-related outputs are updated on wb_clk_i. The exact conditions are: wb_adr_o loads biu_adr_i when (biu_cyc_i and biu_stb_i and no wb_ack_i and not aborted and wb_stb_o is low), or when biu_cab_i and (previous_complete or biu_ack_o); otherwise it holds. wb_dat_o loads biu_dat_i when biu_cyc_i, biu_stb_i, no wb_ack_i and not aborted; otherwise it holds. wb_sel_o loads biu_sel_i and wb_cab_o loads biu_cab_i every cycle. wb_cyc_o is loaded every cycle with: (biu_cyc_i and no wb_ack_i and no retry and no repeated_access), or biu_cab_i (unless OR1200_NO_BURSTS), or (aborted and no wb_ack_i); the first term does not use biu_stb_i. wb_stb_o is loaded every cycle with: (biu_cyc_i and biu_stb_i and no wb_ack_i and no retry and no repeated_access) or (aborted and no wb_ack_i). wb_we_o is loaded every cycle with: (biu_cyc_i and biu_stb_i and biu_we_i) or (aborted and wb_we_o). All of these reset to zero.
4. **missing** (high). Which counter phase passes the response is not stated.
   - Applied to the prompt.
   - Was: It is used to make the internal BIU observe completion or error responses only on the appropriate RISC cycles when Wishbone runs slower than RISC.
   - Now: It is used to make the internal BIU observe completion or error responses only on the appropriate RISC cycles when Wishbone runs slower than RISC. valid_div resets to 0 and increments by one on every clk; with OR1200_CLKDIV_2_SUPPORTED, biu_ack_o and biu_err_o are additionally ANDed with (valid_div[0] or not clmode[0]), and with OR1200_CLKDIV_4_SUPPORTED also with (valid_div[1] or not clmode[1]).

### cvdp_chipverilog_or1200_mem2reg_0051

1. **missing** (high). Neither the prompt nor the header gives the numeric codes or macro names of the load operations (the listed macros include only RFWBOP_LSU).
   - Applied to the prompt.
   - Added:
     lsu_op load codes (macros in or1200_defines.v): OR1200_LSUOP_LBZ = 4'b0010, OR1200_LSUOP_LBS = 4'b0011, OR1200_LSUOP_LHZ = 4'b0100, OR1200_LSUOP_LHS = 4'b0101, OR1200_LSUOP_LWZ = 4'b0110, OR1200_LSUOP_LWS = 4'b0111.
2. **missing** (high). Equivalence covers all inputs; for word loads, other codes and misaligned offsets the reference outputs memdata shifted left by the byte offset, which the input does not state.
   - Applied to the prompt.
   - Added:
     The output is defined for every input combination: memdata is first shifted left by 8*addr bits with zero fill, a byte load uses bits [31:24] and a halfword load bits [31:16] of that shifted word (also at offsets 1 and 3), and every other lsu_op code, including word loads at any offset, outputs the shifted word unchanged.

### cvdp_chipverilog_or1200_mult_mac_0052

1. **contradiction** (high). The reference requires id_macrc_op for all three MAC terms, including a new mac_op; the input says a new MAC operation alone stalls, so a solver following it fails equivalence.
   - Applied to the prompt.
   - Was: Its logic is equivalent to asserting the stall signal when there is a new MAC operation in the current cycle, that is, when \|mac_op is 1; when a previous MAC operation is still in the mac_op_r1 or mac_op_r2 pipeline stage and the decode stage is requesting a MAC result read through id_macrc_op; or, if division is implemented, when div_cntr is nonzero, indicating that the divider is still iterating.
   - Now: Its logic is: the next mac_stall_r is ((\|mac_op) or (\|mac_op_r1) or (\|mac_op_r2)) and id_macrc_op, so none of the MAC terms stalls unless the decode stage requests a MAC read; if division is implemented, (\|div_cntr) is additionally ORed in without the id_macrc_op qualification.
   - Was: Instead, it requests a stall for three cases: a new MAC operation, a MACRC read that may occur before pending MAC operations have been applied, and an active division operation.
   - Now: Instead, it requests a stall for two cases: a MACRC read (id_macrc_op) while a new or pending MAC operation exists, and an active division operation.
   - Was: The module also generates mac_stall_r to stall the processor pipeline when a new MAC operation is active, when a MACRC read may occur before pending MAC operations have completed, or when the optional divider is still iterating.
   - Now: The module also generates mac_stall_r to stall the processor pipeline when a MACRC read is requested while a new or pending MAC operation exists, or when the optional divider is still iterating.
2. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference uses posedge rst, as the description says.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)`
3. **contradiction** (medium). The module header printed in the input declares the multiplier ports as 2 bits, while the compiled cell has 32-bit operands and a 64-bit product.
   - Applied to the prompt.
   - Added:
     Note: in the provided cell, or1200_gmultp2_32x32 has 32-bit inputs X[31:0] and Y[31:0] and a 64-bit output P[63:0]; the [1:0] widths shown in the header listings above are wrong.

### cvdp_chipverilog_or1200_operandmuxes_0053

1. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference resets on the rising edge of the reset.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)`

### cvdp_chipverilog_or1200_pic_0054

1. **contradiction** (medium). The guidance calls the reset active-high but shows a negedge sensitivity list; the reference resets on the rising edge of the reset.
   - Applied to the prompt.
   - Was: `always @(posedge clk or negedge rst)`
   - Now: `always @(posedge clk or posedge rst)`

### cvdp_chipverilog_or1200_pm_0055

1. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_rf_0058

1. **missing** (high). The prompt does not say the address registers hold their value when the port is not enabled, which decides what the read ports return.
   - Applied to the prompt.
   - Was: In the Virtex RAM model branch, the module also maintains two additional read-address registers, rf_addra_reg and rf_addrb_reg.
   - Now: In the Virtex RAM model branch, the module also maintains two additional read-address registers, rf_addra_reg and rf_addrb_reg. Each loads only on a rising clk edge where its read enable is high (rf_addra_reg takes rf_addra when rf_ena, rf_addrb_reg takes addrb when rf_enb) and otherwise holds; both reset to 0. Each rf_sub instance takes rf_addrw on a, rf_dataw on d, the registered read address on dpra, rf_we on we, and returns read data on dpo.
2. **contradiction** (high). The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench.
   - Not fixed: reported only.
3. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_sprs_0060

1. **missing** (high). The prompt never says that bit 15 (fixed-one) resets to 1 or where the other defaults sit, so the reset value 16'h8001 cannot be derived with certainty.
   - Applied to the prompt.
   - Was: On reset, sr is initialized to the architecture-defined default value, including the initial supervisor-mode setting and the default exception-prefix configuration.
   - Now: On reset, sr[15] is 1, sr[14] takes OR1200_SR_EPH_DEF, sr[0] (supervisor mode) is 1 and every other bit is 0.
2. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_top_0061

1. **missing** (high). The required interface references ppic_ints but neither the prompt nor the header declares it or gives its value.
   - Applied to the prompt.
   - Was: pic_ints_i[ppic_ints-1:0]: External interrupt vector delivered to the programmable interrupt controller.
   - Now: pic_ints_i[ppic_ints-1:0]: External interrupt vector delivered to the programmable interrupt controller. ppic_ints is a parameter of or1200_top equal to `OR1200_PIC_INTS.
2. **contradiction** (medium). The cell interfaces printed in the prompt give placeholder widths (mostly [1:0]) that differ from the provided cell files.
   - Applied to the prompt.
   - Was: The following pre-verified submodule cells are available in your workspace under `rtl/cells/` and will be compiled together with your top module:
   - Now: The port widths in the interface listings below are placeholders; take the true widths from the cell files. The following pre-verified submodule cells are available in your workspace under `rtl/cells/` and will be compiled together with your top module:
3. **contradiction** (high). The provided support-stub file has 1-bit ports and wrong memory depth for the RAM macros, so any candidate graded with it fails, even the reference itself; the fix belongs in the cell file (drop _support_stubs.v), not in the prompt or testbench.
   - Not fixed: reported only.
4. **tb_defect** (high). The equivalence check cannot judge even the reference design, so no solver can pass this problem; this is a grading-harness defect (no testbench to edit).
   - Not fixed: reported only.

### cvdp_chipverilog_or1200_tt_0062

1. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_or1200_wb_biu_0063

1. **missing** (high). This is the active configuration (registered outputs, bursts allowed); 'can also participate' does not say that biu_cab_i alone sets wb_cyc_o regardless of wb_ack_i.
   - Applied to the prompt.
   - Was: In registered-output mode with bursts allowed, biu_cab_i can also participate in holding the cycle.
   - Now: In registered-output mode with bursts allowed, wb_cyc_o is loaded with (biu_cyc_i and not wb_ack_i and not retry) or biu_cab_i or (aborted and not wb_ack_i); biu_cab_i therefore raises the cycle on its own, even without biu_cyc_i and even during wb_ack_i.
2. **missing** (medium). The prompt never says wb_rst_i is asynchronous, and the difference is visible in the cycle-accurate comparison.
   - Applied to the prompt.
   - Was: clk and rst belong to the RISC-side clock and reset domain and are used to drive RISC-clock-domain state such as valid_div.
   - Now: clk and rst belong to the RISC-side clock and reset domain and are used to drive RISC-clock-domain state such as valid_div. wb_rst_i is an active-high asynchronous reset for every Wishbone-domain register (they all clear to 0 as soon as it rises).
3. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).
4. **missing** (high). Which valid_div phase passes the response for which clmode bit is not stated, and the active build uses that gating.
   - Applied to the prompt.
   - Was: biu_ack_o is generated from long_ack_o.
   - Now: With OR1200_CLKDIV_2_SUPPORTED, biu_ack_o and biu_err_o pass long_ack_o and long_err_o only when clmode[0] is 0 or valid_div[0] is 1; with OR1200_CLKDIV_4_SUPPORTED as well, additionally only when clmode[1] is 0 or valid_div[1] is 1. biu_ack_o is generated from long_ack_o.

### cvdp_chipverilog_or1200_wbmux_0064

1. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

### cvdp_chipverilog_register_file_0026

1. **contradiction** (high). The process flow describes a clocked (synchronous) reset, but the reference clears the registers asynchronously; the read ports expose the difference before the next edge.
   - Applied to the prompt.
   - Was: On the rising edge of clk, if rst is asserted, all registers are reset to zero.
   - Now: The registers are cleared to zero asynchronously as soon as rst goes high, without waiting for a clock edge, and stay cleared while rst is high.
2. **contradiction** (low). The reference reset is asynchronous and active high (posedge rst); the sensitivity list quoted in the guidance says negedge rst, which contradicts that and does not synthesize to the required behaviour.
   - Applied to the prompt.
   - Was: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or negedge rst)`)).
   - Now: - **Reset Signal**: `rst` (Active-High (1 to reset), Asynchronous (`always @(posedge clk or posedge rst)`)).

## RealBench

### cvdp_realbench_aes_cipher_top_0019

1. **tb_defect** (high). The blocking deassertion wins the race against the clocked blocks under Verilator, so neither the reference nor the candidate ever samples ld=1; no encryption is run and done is never checked high.
   - Applied to testbench `aes_cipher_top_stimulus_gen.sv`.
2. **contradiction** (high). The datapath and text_out update on every clock, also when idle, and the TB compares every cycle; a design that holds the result or stops the state registers when idle mismatches.
   - Applied to the prompt.
   - Was: DONE: Indicates that encryption is complete.Sets the done signal.Holds the final encryption result at the text_out output port.
   - Now: DONE: Indicates that encryption is complete. The done signal is high for one cycle, and text_out carries the final encryption result in that same cycle. It is not held afterwards.
   - Was: updates `text_out[127:0]`, then returns to `IDLE`.
   - Now: presents the result on `text_out[127:0]`, then returns to `IDLE`.
   - Was: **6.6 Output Generation**
   - Now: **6.6 Output Generation** The datapath is free-running and has no enable. On every rising clock edge, including idle cycles and while rst is low, each state byte is loaded with text_in_r XOR round key in the cycle after ld, and otherwise with the normal round result (SubBytes, ShiftRows, MixColumns, AddRoundKey); text_out is registered on every edge from the final-round logic (SubBytes, ShiftRows, AddRoundKey) applied to the current state and current round key. The aes_key_expand_128 instance is driven by clk, ld (as kld) and key, and its outputs are used directly as the round key in every cycle.
3. **contradiction** (high). The register table gives reset value 0 for text_out and the state, but rst does not clear them in the reference and the TB compares text_out while rst is low.
   - Applied to the prompt.
   - Was: **4.Registers**
   - Now: **4.Registers** rst clears only the round counter dcnt. The other registers are not affected by rst; the reset value 0 listed for them is their power-up value only.
4. **missing** (high). Reset polarity (active low) and synchrony are never stated. This affects the verdict once the ld race in the TB is fixed.
   - Applied to the prompt.
   - Was: \| rst \| input \| 1 \| Reset signal \|
   - Now: \| rst \| input \| 1 \| Synchronous reset, active low \|
5. **missing** (medium). The FSM description lists FINAL_ROUND and DONE as separate states, so the done latency (11 edges after the edge sampling ld, same edge as the final round) is ambiguous. It affects the verdict once the ld race is fixed.
   - Applied to the prompt.
   - Was: - One round per clock cycle
   - Now: - One round per clock cycle - done is registered: it rises on the same edge that registers the final-round result into text_out, the 11th rising edge after the edge that samples ld, and is high for one cycle

### cvdp_realbench_aes_inv_cipher_top_0020

1. **tb_defect** (high). Each kld/ld pulse is removed with a blocking assignment at the very edge that should sample it, so the design never sees kld or ld: dcnt stays 0, done stays 0 and no key expansion or decryption is ever graded.
   - Applied to testbench `aes_inv_cipher_top_stimulus_gen.sv`.
2. **contradiction** (high). text_out follows the round datapath on every clock, including while idle and in reset; a design that holds it fails.
   - Applied to the prompt.
   - Was: - Holds the output until the next load
   - Now: - `text_out` is not held: it is registered on every clock edge from the final-round result (InvShiftRows, InvSubBytes, AddRoundKey of the current state), with no enable, so it is valid only in the cycle in which `done` is high
3. **contradiction** (high). The table gives reset value 0 for text_out, the state matrix and other data registers, but the graded behaviour never resets them and keeps iterating the round function while idle.
   - Applied to the prompt.
   - Was: \| text_out \| 128 \| Output Buffer \| 0 \| Output register storing the final plaintext result \|
   - Now: \| text_out \| 128 \| Output Buffer \| 0 \| Output register storing the final plaintext result \| `rst` resets only `dcnt`, the run flag, `kcnt` (to 0xA) and the key-buffer load enable. `text_in_r`, the state matrix, `ld_r`, `kb`, the round-key words and `text_out` are never reset (the value 0 in the table is only their power-up value). The state matrix is updated on every clock edge, whether or not a decryption is running: with the loaded data when `ld_r` is high, otherwise with the inverse round result of the current state.
4. **missing** (high). Reset polarity and synchrony are not stated; an active-high reset fails once kld/ld are actually seen.
   - Applied to the prompt.
   - Was: \| rst \| input \| 1 \| Reset signal \|
   - Now: \| rst \| input \| 1 \| Synchronous reset, active low \|
5. **contradiction** (high). The FSM description accepts ld only once the keys are stored, but the graded design accepts ld in any cycle.
   - Applied to the prompt.
   - Was: Waits for `ld == 1`.
   - Now: The `ld` input is never gated by the key-loading progress: it is accepted in every cycle, also while the key schedule is still being stored.
6. **missing** (medium). The round-key read is a registered read, and after the last round the index is outside the 11-entry buffer; text_out in those cycles depends on the value read, which the input does not give.
   - Applied to the prompt.
   - Was: - Updated every clock cycle
   - Now: - Updated every clock cycle: w3..w0 are registers loaded from kb[dcnt] at each clock edge. When dcnt is larger than 10 the value loaded is all zeros
7. **contradiction** (medium). The input describes done as set once and cleared only on reset or a new load, but the graded done is a one-cycle pulse.
   - Applied to the prompt.
   - Was: - Set when count reaches 11 and not in load state
   - Now: - `done` is a register loaded at every clock edge with (count == 11 and `ld` low), so it is a one-cycle pulse; the counter is cleared on the following edge
   - Was: - Cleared on reset or new data load
   - Now: - It falls again on the next clock edge without waiting for a new load
8. **contradiction** (high). The state description names kmem[10] as the last round key while section 7.5 (and the graded design) put it in kb[0]. Matters only once ld is seen (fixed testbench).
   - Applied to the prompt.
   - Was: (`ld == 1`) $\to$ **`INITIAL_ROUND`**: XORs `text_in` with last round key (`kmem[10]`).
   - Now: (`ld == 1`) $\to$ **`INITIAL_ROUND`**: XORs `text_in` with last round key (`kb[0]`).
9. **contradiction** (high). The row-2 mapping in 7.4 contradicts the rotate-by-2 in 6.2 and the graded design. Matters only once ld is seen (fixed testbench).
   - Applied to the prompt.
   - Was: sa22-\>sa20, sa20-\>sa21, sa21-\>sa22, sa23-\>sa21
   - Now: sa22-\>sa20, sa23-\>sa21, sa20-\>sa22, sa21-\>sa23

### cvdp_realbench_aes_key_expand_128_0018

1. **tb_defect** (medium). Under Verilator the first load pulse (raised on a negedge, dropped at the sampling edge) is never seen, so the first 12 compared cycles are a free run from all-zero power-up; a design that waits for the first kld (the prompt's IDLE state) fails.
   - Applied to testbench `aes_key_expand_128_stimulus_gen.sv`, `aes_key_expand_128_testbench.sv`.

### cvdp_realbench_aes_rcon_0016

1. **tb_defect** (medium). The first load pulse is raised on a negedge and dropped by a blocking assignment at the sampling edge, so Verilator never sees it; the following 200 cycles compare a free run from power-up state, which the prompt does not define.
   - Applied to testbench `aes_rcon_stimulus_gen.sv`, `aes_rcon_testbench.sv`.
2. **contradiction** (high). The 4-bit counter wraps and the reference outputs 01, 02, ... again, while the prompt says the output stays 0 past 9.
   - Applied to the prompt.
   - Was: Counter continues to increment but output remains 0
   - Now: Counter continues to increment and output remains 0 while rcnt is 10 to 15; the 4-bit counter then wraps to 0 and the sequence repeats from 0x01000000
3. **contradiction** (high). The header declares an input i that neither the specification nor the testbench has; a design that depends on it reads an unconnected port.
   - Applied to the prompt.
   - Added:
     Note: the behaviour depends only on clk and kld. The port `i` in the module header is not connected and must not be used.

### cvdp_realbench_e203_biu_0021

1. **contradiction** (high). The input lists an IFU write as an error trigger, but the graded design routes IFU writes exactly like reads.
   - Applied to the prompt.
   - Was: - The IFU initiates a write operation request.
   - Now: - (The read/write direction of an IFU request does not affect routing: an IFU write outside the peripheral regions goes to MEM like a read.)
2. **contradiction** (high). A disabled peripheral is simply not decoded, so the access goes to MEM instead of returning an error (also contradicts the 'disabled interface returns rsp_err' statement in 5.4).
   - Applied to the prompt.
   - Was: - The IFU attempts to access a disabled interface.
   - Now: - (A disabled peripheral interface is not an error condition: its region is not decoded.)
3. **contradiction** (high). Same conflict in the access-privilege section.
   - Applied to the prompt.
   - Was: - When accessing a disabled interface, the error state is returned through the rsp_err signal of the corresponding interface.
   - Now: - When a peripheral interface is disabled its address region is not decoded, and an access to that address is routed to MEM like any other address (no error).
4. **missing** (high). MEM as the default target (gated by mem_icb_enable) and the compared address bits are not stated.
   - Applied to the prompt.
   - Was: - For each peripheral area, an independent strobe signal is generated.
   - Now: - For each peripheral area, an independent strobe signal is generated: the interface is enabled and the address bits selected by the `E203_<PPI\|CLINT\|PLIC\|FIO>_BASE_REGION` macro equal the same bits of its region_indic. - MEM is the default target: it is selected, if `mem_icb_enable` is high, for every command that selects neither a peripheral nor the IFU error channel.
5. **contradiction** (high). The graded error channel accepts a command only when the response side is ready; tying it high changes the handshakes seen at the ports.
   - Applied to the prompt.
   - Was: - The cmd_ready signal of the ifuerr channel is always kept high to ensure that error requests can be immediately accepted.
   - Now: - The cmd_ready signal of the ifuerr channel equals its rsp_ready, so an error request is accepted in the cycle its zero-cycle response can be taken.
   - Was: - The ifuerr_icb_cmd_ready is kept high.
   - Now: - The ifuerr_icb_cmd_ready follows ifuerr_icb_rsp_ready.

### cvdp_realbench_e203_cpu_0025

1. **missing** (high). The output mirrors the raw input, not the synchronized dbg_irq_r produced by e203_irq_sync; the input does not say which.
   - Applied to the prompt.
   - Was: \| `inspect_dbg_irq` \| Output \| `1` \| Debug interrupt signal \|
   - Now: \| `inspect_dbg_irq` \| Output \| `1` \| Debug interrupt signal: the unsynchronized input `dbg_irq_a` passed straight through (not `dbg_irq_r`) \|
2. **missing** (high). Which of the generated clocks drives core_csr_clk is not stated.
   - Applied to the prompt.
   - Was: \| `core_csr_clk` \| Output \| `1` \| Clock signal for CSR registers \|
   - Now: \| `core_csr_clk` \| Output \| `1` \| Clock signal for CSR registers: equal to the gated EXU clock `clk_core_exu` from e203_clk_ctrl \|
3. **missing** (high). itcm_region_indic and dtcm_region_indic are inputs of e203_core but not ports of e203_cpu, and the input does not say what drives them.
   - Applied to the prompt.
   - Was: \| itcm_region_indic \| Input \| E203_ADDR_SIZE \| The ITCM address region indication signal \|
   - Now: \| itcm_region_indic \| Input \| E203_ADDR_SIZE \| The ITCM address region indication signal. It is not a port of e203_cpu: e203_cpu ties it to the `E203_ITCM_ADDR_BASE` macro (and dtcm_region_indic to `E203_DTCM_ADDR_BASE`) \|

### cvdp_realbench_e203_cpu_top_0026

1. **missing** (high). The *_icb_enable, *_region_indic and *_icb_rsp_excl_ok signals are not ports of the top module, and the input does not say what the top level drives onto them.
   - Applied to the prompt.
   - Was: - Through dedicated signals (such as `enable` and `region_indic`), specify whether each peripheral is enabled and its address range.
   - Now: - Through dedicated signals (such as `enable` and `region_indic`), specify whether each peripheral is enabled and its address range. - These signals are not ports of e203_cpu_top; they are tied off inside it. Each interface whose `E203_HAS_<PPI\|PLIC\|CLINT\|FIO\|MEM_ITF>` macro is defined has its enable tied to 1 (otherwise 0); each peripheral region_indic is tied to its `E203_<PPI\|PLIC\|CLINT\|FIO>_ADDR_BASE` macro; all *_icb_rsp_excl_ok inputs of the core are tied to 0.

### cvdp_realbench_e203_dtcm_ctrl_0027

1. **missing** (high). dtcm_active must also stay high while the SRAM controller reports sram_ctrl_active, which is not stated; the description mentions only access requests.
   - Applied to the prompt.
   - Was: - The `dtcm_active` signal indicates whether there are valid access requests.
   - Now: - `dtcm_active` is the combinational OR of `lsu2dtcm_icb_cmd_valid`, `ext2dtcm_icb_cmd_valid` (when the external interface exists) and the SRAM controller's `sram_ctrl_active` output.

### cvdp_realbench_e203_extend_csr_0029

1. **contradiction** (medium). The macro is not defined in the provided headers, so a solver that guards the module with it, as the text suggests, leaves the testbench with no e203_extend_csr and compilation fails.
   - Applied to the prompt.
   - Was: The module is controlled by the macro definition `E203_HAS_CSR_NICE` to enable or disable its functionality.
   - Now: The module is always defined and fully functional as described below; it must not be wrapped in an `E203_HAS_CSR_NICE` (or any other) conditional compilation guard, because that macro is not defined in this build.
2. **reference_defect** (high). gold.v compiles to no module under the provided defines; grading itself uses tb/e203_extend_csr_ref.sv, where the guard is commented out.
   - Not fixed: reported only.

### cvdp_realbench_e203_exu_0030

1. **missing** (high). The register file read indices (and dispatch source indices) must come from the IFU ports i_rs1idx/i_rs2idx, not from the decoder's dec_rs1idx/dec_rs2idx; the description names no source.
   - Applied to the prompt.
   - Was: - It supports read and write operations for source and destination registers.
   - Now: - It supports read and write operations for source and destination registers. - The source register indices used for the register file read ports and for the dispatch unit's `disp_i_rs1idx`/`disp_i_rs2idx` are the module inputs `i_rs1idx` and `i_rs2idx`, not the decoder outputs `dec_rs1idx`/`dec_rs2idx`.

### cvdp_realbench_e203_exu_alu_0031

1. **missing** (high). Unit inputs are forced to zero when the unit is not selected, and the unit outputs that reach top-level ports depend on it.
   - Applied to the prompt.
   - Was: ### 5.2 Functional Units
   - Now: - The operand inputs of each unit (rs1, rs2, imm, info, pc, itag, rdwen) are forced to zero when the instruction does not belong to that unit's group (`i_info[E203_DECINFO_GRP]`). ### 5.2 Functional Units
2. **missing** (high). That an instruction with a fetch exception bypasses every functional unit and completes at once as an error is not stated.
   - Applied to the prompt.
   - Was: ## 6. Clock and Reset
   - Now: - When any of `i_ilegl`, `i_buserr`, `i_misalgn` is set, no functional unit is selected (all group selects are false). The instruction goes to an internal exception path: `i_ready` and the output valid follow the output ready and `i_valid`, write-back data is zero and the write-back error is set. ## 6. Clock and Reset
3. **missing** (high). The conditions for write-back and the cross-coupling of the two handshakes are not stated.
   - Applied to the prompt.
   - Was: ### 5.4 Exception Handling
   - Now: - Every instruction needs commit. Write-back is needed only if `i_rdwen` is set, `i_longpipe` is low and there is no write-back error. - The selected unit's output ready is `cmt_o_ready`, and additionally `wbck_o_ready` when write-back is needed. `wbck_o_valid` is raised only when write-back is needed and `cmt_o_ready` is high; `cmt_o_valid` requires `wbck_o_ready` only when write-back is needed. - `wbck_o_rdidx` is `i_rdidx`. ### 5.4 Exception Handling
4. **missing** (high). The regular ALU requests the shared datapath only when the destination is written; this changes wbck_o_wdat and AGU address outputs when rdwen=0.
   - Applied to the prompt.
   - Was: - Shared datapath supports operations such as addition, subtraction, comparison, shifting, and logic operations.
   - Now: - Shared datapath supports operations such as addition, subtraction, comparison, shifting, and logic operations. - Datapath request: the regular ALU requests it only for an ALU-group instruction with `i_rdwen` set; BJP, AGU and MUL/DIV request it for any instruction of their group.
5. **missing** (high). An illegal CSR access also sets cmt_o_ifu_ilegl; nothing says so.
   - Applied to the prompt.
   - Was: - The module ensures proper exception signaling to the commit stage.
   - Now: - The module ensures proper exception signaling to the commit stage. - `cmt_o_ifu_ilegl` is also set when a CSR instruction gets `csr_access_ilgl`.

### cvdp_realbench_e203_exu_alu_bjp_0032

1. **contradiction** (high). The 4/2 choice is made at run time by the E203_DECINFO_RV32 info bit (32-bit vs 16-bit instruction), not by the architecture (RV32/RV64); a design fixed to 4 on this RV32 core fails.
   - Applied to the prompt.
   - Was: - **Operand 2**: If the instruction is a jump, the operand is either 4 (for RV32) or 2 (for RV64), depending on the instruction set architecture; otherwise, `bjp_i_rs2` is used.
   - Now: - **Operand 2**: If the instruction is a jump, the operand is 4 when the `E203_DECINFO_RV32` bit of `bjp_i_info` is high (32-bit instruction) and 2 when it is low (16-bit compressed instruction); otherwise, `bjp_i_rs2` is used.

### cvdp_realbench_e203_exu_alu_dpath_0034

1. **tb_defect** (high). The AGU test leaves the BJP request and every earlier AGU operation asserted, so the expected values are OR/subtract mixtures of several requests that the specification never defines.
   - Applied to testbench `e203_exu_alu_dpath_stimulus_gen.sv`.
2. **missing** (high). All result outputs are ungated views of the shared datapath and are all compared on every sample, including muldiv_req_alu_res during non-muldiv operations; a solver gating each by its requester mismatches.
   - Applied to the prompt.
   - Was: ## Function Description
   - Now: ## Function Description The result outputs are not gated by their requester: `alu_req_alu_res`, `agu_req_alu_res` and `bjp_req_alu_add_res` always carry the same shared datapath result, and `muldiv_req_alu_res` always carries the output of the shared `E203_ALU_ADDER_WIDTH`-bit adder, whichever unit is using it. For ALU/BJP/AGU operations the adder operands are sign-extended (zero-extended for the unsigned operations); the adder is used by add, by sub, and (subtracting) by slt, sltu, the lt/gt comparisons and max/min, and its output is zero when no operation uses it.
3. **missing** (high). The LUI result (operand 2 passed through unchanged) is not stated; shifting it by 12 would also be a natural reading.
   - Applied to the prompt.
   - Was: - Other Operations: slt,sltu,lui
   - Now: - Other Operations: slt,sltu,lui (lui returns op2 unchanged; the immediate is already in position)
4. **missing** (high). How the two clients share the write port is not stated; selection is by muldiv_req_alu alone, not agu_req_alu.
   - Applied to the prompt.
   - Was: - Two shared buffers (`sbf_0` and `sbf_1`) are used to store intermediate results for AGU and MULDIV operations.
   - Now: - Two shared buffers (`sbf_0` and `sbf_1`) are used to store intermediate results for AGU and MULDIV operations. When `muldiv_req_alu` is 1 the muldiv enable/next signals write them, otherwise the AGU ones do (agu_req_alu is not needed; AGU data is zero-extended to 33 bits). The `*_r` outputs always show the buffer contents (AGU: low 32 bits).
5. **reference_defect** (medium). The reference's gt/gtu are true for equal operands (greater-or-equal), contrary to 'Greater Than'; the testbench never drives equal operands with gt, so grading does not currently depend on it.
   - Not fixed: reported only.

### cvdp_realbench_e203_exu_alu_lsuagu_0035

1. **contradiction** (high). Load data is never put on agu_o_wbck_wdat; it is zero except for an aligned AMO, where it is agu_sbf_0_r.
   - Applied to the prompt.
   - Was: \| **Output**\| `agu_o_wbck_wdat` \| `E203_XLEN` \| Write-back data for load or AMO operations. \|
   - Now: \| **Output**\| `agu_o_wbck_wdat` \| `E203_XLEN` \| `agu_sbf_0_r` for an aligned AMO instruction, otherwise 0 (load data is not returned through the AGU). \|
2. **missing** (high). None of the handshake equations is given, and all are compared combinationally under random inputs.
   - Applied to the prompt.
   - Added:
     ## Handshake outputs In the following, 'aligned' is judged as described in the alignment rule, and load/store/AMO are the flags after flush blocking. - `agu_i_ready`: for an aligned AMO it is the cycle in which the state machine leaves WBCK; otherwise `agu_icb_cmd_ready` and `agu_o_ready`. - `agu_o_valid`: high in state WBCK, or when `agu_i_valid` and `agu_icb_cmd_ready` are high and the instruction is an aligned load/store or any misaligned load/store/AMO. It does not depend on `agu_o_ready`. - `agu_icb_cmd_valid`: for an aligned load/store, `agu_i_valid` and `agu_o_ready`; for an aligned AMO, (IDLE and `agu_i_valid` and `agu_o_ready`) or state WAIT2ND (it does not depend on `oitf_empty`); low otherwise. - `agu_i_longpipe` is high for an aligned load or store (not for AMO). - `agu_icb_rsp_ready` is always 1.
3. **missing** (high). The command fields (address source, read, write data and mask alignment, lock, back2agu, excl) are not specified.
   - Applied to the prompt.
   - Added:
     ## ICB command fields - `agu_icb_cmd_addr` and `agu_o_cmt_badaddr` are the low E203_ADDR_SIZE bits of `agu_req_alu_res` in every cycle. - `agu_icb_cmd_read`: high for an aligned load, or for an aligned AMO in IDLE. - `agu_icb_cmd_wdata`: whenever the AMO flag is set, `agu_sbf_1_r`; otherwise `agu_i_rs2` replicated to 32 bits according to size (byte x4, halfword x2, word), and 0 for size 11. - `agu_icb_cmd_wmask`: whenever the AMO flag is set, 4'b0000 if the stored AMO bus-error flag is set and 4'b1111 otherwise; else the byte lanes selected by size and address bits [1:0] (byte: one lane; halfword: the pair selected by bit 1; word: all four; size 11: none). - `agu_icb_cmd_back2agu` is high for an aligned AMO; `agu_icb_cmd_lock` is high for an aligned AMO in IDLE. - `agu_icb_cmd_excl` is the info-bus EXCL bit, not affected by flush blocking; `agu_icb_cmd_size`, `agu_icb_cmd_usign` and `agu_icb_cmd_itag` pass through the info-bus size, unsigned bit and `agu_i_itag`.
4. **missing** (high). Exclusive accesses are reported as store/AMO rather than load, and bus errors are reported only for AMO from the stored flag; neither is stated.
   - Applied to the prompt.
   - Added:
     ## Commit flags - `agu_o_cmt_ld`: load and not exclusive. `agu_o_cmt_stamo`: store, AMO, or exclusive. - `agu_o_cmt_misalgn`: a misaligned load, store or AMO. `agu_o_cmt_buserr`: aligned AMO and the stored AMO bus-error flag (`agu_icb_rsp_err` is not reported directly). `agu_o_wbck_err` is `agu_o_cmt_misalgn` or `agu_o_cmt_buserr`. - Alignment rule: in IDLE, a halfword is misaligned if address bit 0 is 1 and a word if address bits [1:0] are not 00. In every other state the access is treated as aligned (only aligned AMOs leave IDLE).
5. **missing** (high). The shared-ALU operand and operation selects per state, including the zero offset for AMO/exclusive and add being high whenever idle, are not given.
   - Applied to the prompt.
   - Added:
     ## Shared ALU requests - IDLE: `agu_req_alu_add` = 1 (even without `agu_i_valid`), op1 = `agu_i_rs1`, op2 = offset. - AMOALU: op1 = `agu_sbf_0_r`, op2 = `agu_i_rs2`, and the single request output matching the AMO flag (swap, add, and, or, xor, max, min, maxu, minu) is high. - WAIT2ND, 2ND, WBCK with the AMO flag set: add = 1, op1 = `agu_i_rs1`, op2 = offset. - Otherwise op1, op2 and all requests are 0. swap/and/or/xor/max/min/maxu/minu are high only in AMOALU. - The offset is 0 for AMO and for exclusive load/store, otherwise `agu_i_imm`.
6. **missing** (high). The shared-buffer enables and next values (including their values when not enabled) and the internal error flag are not specified; all sbf outputs are compared every cycle.
   - Applied to the prompt.
   - Added:
     ## Shared buffers and AMO error flag Let 'first' mean state 1ST with an aligned AMO flag and 'second' mean state 2ND with an aligned AMO flag. - `agu_sbf_0_ena`: response handshake while first or second. `agu_sbf_0_nxt`: `agu_icb_rsp_rdata` when first, `agu_sbf_0_r` when second, otherwise 0. - A one-bit error flag (reset 0) is loaded when `agu_sbf_0_ena` is high: with `agu_icb_rsp_err` when first, and with `agu_icb_rsp_err` OR its old value when second. - `agu_sbf_1_ena`: high in state AMOALU. `agu_sbf_1_nxt`: always equal to `agu_req_alu_res`.

### cvdp_realbench_e203_exu_alu_muldiv_0036

1. **contradiction** (high). The description implies the flag is high for MUL/DIV operations; the reference ties it to 0.
   - Applied to the prompt.
   - Was: \| output \| `muldiv_i_longpipe` \| 1 \| Indicates that the MUL/DIV operation is a long pipeline operation. \|
   - Now: \| output \| `muldiv_i_longpipe` \| 1 \| Long-pipeline flag; always 0, this unit completes through its own handshake. \|
2. **contradiction** (high). Every division goes to the check state after execution, not only those that need correction; the check state decides.
   - Applied to the prompt.
   - Was: - **Transition to State 2:** For division, if a correction is required. - **Transition to State 0:** For multiplication or division when execution completes without requiring correction or when a flush occurs.
   - Now: - **Transition to State 2:** Every division, after its last execution cycle. - **Transition to State 0:** For multiplication when execution completes and the output handshake occurs, or when a flush occurs.
3. **missing** (high). Datapath formats, correction rule, buffer next values/enables, idle and mid-operation behaviour, result selection, back-to-back and special results are all graded cycle by cycle and not stated.
   - Applied to the prompt.
   - Added:
     --- ## Cycle-Accurate Behaviour Every output is observed on every clock cycle, also when idle and while the shared datapath returns arbitrary values, so the rules below hold exactly as written. `mul` below means any of the MUL, MULH, MULHSU, MULHU info bits is set; `div` means any of DIV, DIVU, REM, REMU is set. S0 and S1 are `muldiv_sbf_0_r` and `muldiv_sbf_1_r`, A is `muldiv_req_alu_res`. **Constant outputs.** `muldiv_i_longpipe` is always 0 and `muldiv_o_wbck_err` is always 0. **Internal registers** (all reset to 0 by rst_n, asynchronously): the state, a 6-bit cycle counter, a `flushed` flag, a 1-bit Booth extension bit X and a 1-bit remainder extension bit Y. The partial product, remainder and quotient are not stored inside the module; they are S0 and S1. **Back-to-back and special cases.** back-to-back = B2B info bit AND NOT flushed AND NOT mdv_nob2b. flushed is set by flush_pulse and cleared on an output handshake without flush_pulse. special = div AND (rs2 == 0, or (DIV or REM) with rs1 = 0x80000000 and rs2 all ones). **State transitions.** - 0TH to EXEC when muldiv_i_valid is high, not back-to-back, not special and no flush. This does not depend on the info operation bits. - EXEC: the counter is 1 in the first EXEC cycle and increments until the last cycle, then holds. The last cycle is counter == 16 if mul, otherwise counter == 32. flush goes to 0TH. In the last cycle, div goes to REMD_CHCK unconditionally (with or without a correction need); otherwise go to 0TH on the output handshake. - REMD_CHCK: flush goes to 0TH; else if a correction is needed go to QUOT_CORR; else go to 0TH on the output handshake. - QUOT_CORR: lasts one cycle; to REMD_CORR (0TH on flush). - REMD_CORR: to 0TH on the output handshake or flush. **Handshake.** done = back-to-back, or special, or (EXEC last cycle and not div), or (REMD_CHCK and no correction needed), or REMD_CORR. muldiv_o_valid = done AND muldiv_i_valid; muldiv_i_ready = done AND muldiv_o_ready. **Signs.** For multiplication, the rs1 sign m1 is rs1[31], but 0 for MULHU; the rs2 sign m2 is rs2[31], but 0 for MULHSU and MULHU. For division, the signs s1 and s2 are rs1[31] and rs2[31], but both 0 for DIVU and REMU. **Multiplier step.** The Booth code is {rs1[1], rs1[0], 0} in 0TH; otherwise {m1, S1[0], X} when the counter equals 16 (whatever the state); otherwise {S1[1], S1[0], X}. The operand op2 is 0, rs2 sign-extended with m2 to 35 bits, or that value shifted left by one, for Booth magnitude 0, 1, 2 (never negated). The subtract request is code bit 2 and the add request is its inverse (so code 111 requests subtract of zero). op1 is 0 in 0TH, otherwise S0 (33 bits) sign-extended from bit 32 to 35 bits. Next partial product high = A[34:2]. Next partial product low = {A[1:0], tail}, where tail is {m1, rs1[31:2]} in 0TH and S1[32:2] otherwise. The next X is rs1[1] in 0TH and S1[1] otherwise. **Divider step.** V = {s2, s2, rs2} (34 bits). q0 = 0 if s1 differs from s2, else 1. In 0TH the 34-bit dividend operand is s1 repeated 34 times and the low word L is {rs1, q0} (33 bits); otherwise the dividend operand is {Y, S0} and L = S1. The previous quotient bit p is q0 in 0TH and S1[0] otherwise; request add when p = 0 and subtract when p = 1. With R = A[33:0]: new quotient bit q = 1 if R[33] equals V[33], else 0. Shifted remainder = {R[31:0], L[32]}, shifted quotient = {L[31:0], q}. The next Y is R[32]. **Correction.** correction needed = div AND ((S0[32] differs from s1 AND S0 != 0) OR A[33:0] == 0 OR S0 == V[32:0]). In REMD_CHCK the datapath adds {S0[32], S0} and V. Let inc = S0[32] XOR V[33]. In QUOT_CORR the operands are {S1[32], S1} and 1, subtracting if inc and adding otherwise. In REMD_CORR the operands are {S0[32], S0} and V, adding if inc and subtracting otherwise. In both correction states the corrected value is A[32:0]. **Shared datapath outputs.** If mul (in any state): the multiplier operands and requests. If div: the divider step operands (zero-extended to 35 bits) in 0TH and EXEC, and the operands above (zero-extended) in REMD_CHCK, QUOT_CORR and REMD_CORR. If neither mul nor div: operands 0, add and subtract 0. **Next buffer values** (driven every cycle). - If mul: sbf_0_nxt = next partial product high, sbf_1_nxt = next partial product low. - Otherwise (div, and also when no operation bit is set): - in QUOT_CORR or REMD_CORR both sbf_0_nxt and sbf_1_nxt are A[32:0]; - else in EXEC with counter == 32: sbf_0_nxt = R[32:0], sbf_1_nxt = {L[31:0], 1}; - else: sbf_0_nxt = shifted remainder, sbf_1_nxt = shifted quotient. **Buffer enables.** Let E = the transition from 0TH into EXEC, I = EXEC and not the last cycle, X_exit = leaving EXEC (flush, or last cycle with div, or last cycle with output handshake), QX = QUOT_CORR, RX = leaving REMD_CORR. - product enable = (mul AND (E or I)) OR X_exit; X loads on this enable. - remainder enable = (div AND (E or I)) OR X_exit OR RX; Y loads on this enable. - quotient enable = (div AND (E or I)) OR X_exit OR QX. - sbf_0_ena = remainder enable OR product enable; sbf_1_ena = quotient enable OR product enable. **Result** (muldiv_o_wbck_wdat, driven every cycle, not gated by valid). - special: division by zero gives quotient all ones and remainder rs1; overflow gives quotient 0x80000000 and remainder 0. DIV/DIVU select the quotient, otherwise the remainder. - else back-to-back: MUL gives {S1[30:0], X}, DIV/DIVU give S1[31:0], REM/REMU give S0[31:0], otherwise 0. - else div: let quotient/remainder be S1/S0 in REMD_CHCK; S1/A[32:0] for the quotient/remainder in QUOT_CORR and REMD_CORR; {L[31:0], 1} and R[32:0] in the other states. DIV/DIVU give quotient[31:0], REM/REMU give remainder[31:0]. - else mul: MUL gives S1[32:1], the MULH variants give A[31:0]. - else 0.

### cvdp_realbench_e203_exu_alu_rglr_0037

1. **contradiction** (high). The table gives the wrong direction: alu_req_alu_res is an input (the header and the reference agree).
   - Applied to the prompt.
   - Was: \| output \| alu_req_alu_res \| E203_XLEN \| Calculation result of shared operation data path \|
   - Now: \| input \| alu_req_alu_res \| E203_XLEN \| Calculation result of shared operation data path \|

### cvdp_realbench_e203_exu_branchslv_0038

1. **missing** (high). The operands are compared on every sample, including non-flush cases and both dret and mret set; their selection there (independent of cmt_i_bjp/valid) is not stated.
   - Applied to the prompt.
   - Was: 2. **Flush Target Calculation**:
   - Now: 2. **Flush Target Calculation** (the operands are driven at all times, independent of cmt_i_valid and of whether a flush is needed; target = op1 + op2): - op1 is csr_dpc_r if cmt_i_dret, else csr_epc_r if cmt_i_mret, else cmt_i_pc; op2 is 0 if cmt_i_dret or cmt_i_mret, else 4 or 2 (by cmt_i_rv32) if cmt_i_fencei or cmt_i_bjp_prdt (cmt_i_bjp is not considered), else cmt_i_imm

### cvdp_realbench_e203_exu_csr_0040

1. **missing** (high). The addresses of mcgstop, itcmnohold and mdvnob2b and the bit layout of all custom registers are not given, yet the testbench writes them and compares the outputs.
   - Applied to the prompt.
   - Was: - **Machine Clock Gating Control (`mcgstop`)**:
   - Now: Addresses and layout (unused bits read 0, reset 0): `mcounterstop` 0xBFF: bit 0 stops mcycle, bit 1 drives tm_stop, bit 2 stops minstret; `mcgstop` 0xBFE: bit 0 core_cgstop, bit 1 tcm_cgstop; `itcmnohold` 0xBFD: bit 0 itcm_nohold; `mdvnob2b` 0xBF0: bit 0 mdv_nob2b. - **Machine Clock Gating Control (`mcgstop`)**:
2. **missing** (high). The value of nice_xs_off is not stated, and with XS always 0 a solver would naturally report NICE closed (1).
   - Applied to the prompt.
   - Was: Indicates that NICE is closed
   - Now: Indicates that NICE is closed; tied to 0 in this design
3. **missing** (high). minstret must run on clk (clk_aon never toggles in the testbench), and the effect of dbg_stopcycle on the counters is not described.
   - Applied to the prompt.
   - Was: (`clk_aon`) used for counters like `mcycle`
   - Now: (`clk_aon`) used only for `mcycle`/`mcycleh`; `minstret`/`minstreth` (which advance when `cmt_instret_ena` is 1) and all other registers use `clk`. When `dbg_stopcycle` and `dbg_mode` are both 1, neither cycle nor instret counters advance (CSR writes still take effect)
4. **missing** (high). The base of 536 is not given and reads naturally as decimal; grading requires 0x536.
   - Applied to the prompt.
   - Was: - mvendorid: 536
   - Now: - mvendorid: 0x536
   - Was: - marchid: E203
   - Now: - marchid: 0xE203
5. **contradiction** (high). The text says mcause takes cmt_badaddr; it is mbadaddr that is updated, and the port is cmt_badaddr_ena.
   - Applied to the prompt.
   - Was: If `cmt_trap_badaddr_ena` is 1, mcause register is updated with the value of `cmt_badaddr`. - else mcause register is updated
   - Now: If `cmt_badaddr_ena` is 1, mbadaddr register is updated with the value of `cmt_badaddr`. - else mbadaddr register is updated
6. **missing** (high). The output wr_csr_nxt is never described.
   - Applied to the prompt.
   - Was: ### RISC-V CSR：
   - Now: - The output `wr_csr_nxt` always equals `wbck_csr_dat`. ### RISC-V CSR：
7. **contradiction** (medium). The reference gates neither read_csr_dat nor the debug write enables with csr_ena; the current stimulus never exercises the difference.
   - Applied to the prompt.
   - Was: When `csr_ena` is 1, `csr_rd_en` is 1 and the access is not illegal, The value of the register corresponding to the index(`csr_idx`) will be read.
   - Now: When `csr_rd_en` is 1, `read_csr_dat` shows the register selected by `csr_idx` (otherwise 0); it does not depend on `csr_ena`. Likewise `wr_dcsr_ena`, `wr_dpc_ena` and `wr_dscratch_ena` depend on `dbg_mode`, `csr_wr_en` and `csr_idx` only.

### cvdp_realbench_e203_exu_decode_0041

1. **tb_defect** (high). The stimulus blocks at its first edge wait, so every one of 100000 samples has all-zero inputs until the TIMEOUT and none of the instruction decoding is graded.
   - Applied to testbench `e203_exu_decode_testbench.sv`.
2. **missing** (high). The content of the NICE info field is instruction bits [31:5], which the description does not say.
   - Applied to the prompt.
   - Was: \| `E203_DECINFO_NICE_INSTR` \| Indicates that the instruction is a custom NICE instruction. \|
   - Now: \| `E203_DECINFO_NICE_INSTR` \| The custom instruction bits `[31:5]`, copied unchanged. \|
3. **missing** (high). How a NICE instruction sets dec_rs1en, dec_rs2en and dec_rdwen is nowhere stated.
   - Applied to the prompt.
   - Was: - `nice_cmt_off_ilgl_o`: 1 if the instruction is a NICE instruction and the NICE coprocessor is disabled, otherwise 0.
   - Now: - `nice_cmt_off_ilgl_o`: 1 if the instruction is a NICE instruction and the NICE coprocessor is disabled, otherwise 0. - NICE instructions are those with the custom-0/1/2/3 opcodes. For them, instruction bit 13 means source operand 1 is read, bit 12 means source operand 2 is read, and bit 14 means `rd` is written (each still 0 when the register is x0).
4. **missing** (high). For 32-bit instructions the three indices are the raw fields even when unused, and dec_jalr_rs1idx is driven for every instruction; gating them is not excluded by the description.
   - Applied to the prompt.
   - Was: - `dec_rs1idx`: The decoded index of source register 1.
   - Now: - For 32-bit instructions `dec_rs1idx`, `dec_rs2idx`, `dec_rdidx` are always bits [19:15], [24:20], [11:7], whether or not the register is used. `dec_jalr_rs1idx` is always driven, for every instruction, with bits [19:15] (32-bit) or bits [11:7] (16-bit). - `dec_rs1idx`: The decoded index of source register 1.
5. **missing** (high). The enables are forced to 0 when the register index is x0, which is not stated.
   - Applied to the prompt.
   - Was: - `dec_rs1en`: 1 if the instruction requires source operand 1 (applies to both 32-bit and 16-bit instructions), otherwise 0.
   - Now: - `dec_rs1en`, `dec_rs2en` and `dec_rdwen` are 0 whenever the corresponding register index is x0. - `dec_rs1en`: 1 if the instruction requires source operand 1 (applies to both 32-bit and 16-bit instructions), otherwise 0.
6. **missing** (medium). dec_info is all zero for illegal or unrecognized encodings (for example dret outside debug mode, illegal compressed shifts), which is not stated.
   - Applied to the prompt.
   - Was: - `dec_info`: The decoded information bus, with specific meanings for each bit defined in the subsequent sections.
   - Now: - `dec_info`: The decoded information bus, with specific meanings for each bit defined in the subsequent sections. When the encoding matches no group because it is illegal (such as `dret` outside debug mode or an illegal shift amount) or unrecognized, `dec_info` is all zeros.
7. **contradiction** (medium). The interface table calls a disabled NICE instruction illegal, but dec_ilegl must stay 0 for it and only nice_cmt_off_ilgl_o reports it.
   - Applied to the prompt.
   - Was: - `nice_cmt_off_ilgl_o`: 1 if the instruction is a NICE instruction and the NICE coprocessor is disabled, otherwise 0.
   - Now: - `nice_cmt_off_ilgl_o`: 1 if the instruction is a NICE instruction and the NICE coprocessor is disabled, otherwise 0. This condition is reported only on this output and does not set `dec_ilegl`.
8. **contradiction** (medium). The general info bus table says the group field is set to the AGU code, while each bus carries its own group code.
   - Applied to the prompt.
   - Was: \| `E203_DECINFO_GRP` \| Instruction group identifier, set to `E203_DECINFO_GRP_AGU`, indicating Address Generation Unit (AGU) instructions. \|
   - Now: \| `E203_DECINFO_GRP` \| Instruction group identifier, set to the code of the group the instruction belongs to (`E203_DECINFO_GRP_ALU/AGU/BJP/CSR/MULDIV/NICE`). \|
9. **reference_defect** (medium). The reference never flags C.LUI with rd=x0 as illegal, contrary to the description.
   - Not fixed: reported only.

### cvdp_realbench_e203_exu_disp_0042

1. **contradiction** (medium). amo_wait only enters wfi_halt_exu_ack and never stalls dispatch; the current stimulus does not expose the difference.
   - Applied to the prompt.
   - Was: Dispatch operations are stalled if a WFI request is pending or if other special conditions (like AMO or Fence) are active.
   - Now: Dispatch operations are stalled if a WFI request is pending or by the other conditions listed under Dispatch Condition (such as Fence). `amo_wait` affects only `wfi_halt_exu_ack`, not dispatch.

### cvdp_realbench_e203_exu_excp_0043

1. **missing** (high). cmt_cause is compared every cycle, but the input does not say what it drives when no exception is being taken, nor the priority among simultaneous interrupts.
   - Applied to the prompt.
   - Added:
     `cmt_cause` is combinational and always driven: when an exception flush (long-pipe or ALU) is being acknowledged it is the exception code; in every other cycle it is the interrupt cause, with bit 31 set, bits [30:4] zero and bits [3:0] equal to 3 if software interrupt is pending and enabled, else 7 for timer, else 11 for external, else 0 (this does not depend on the interrupt mask).
2. **contradiction** (high). The table gives only the long-pipe bus error as the source of causes 5 and 7, but ALU bus errors produce them too; the priority and the fallback code are also not stated.
   - Applied to the prompt.
   - Was: \| load access fault \| 5 \| longp_excp_flush_req_ld_buserr \|
   - Now: \| load access fault \| 5 \| longp_excp_flush_req_ld_buserr or (ALU flush with alu_excp_i_buserr and alu_excp_i_ld) \| ALU bus errors with `alu_excp_i_stamo` likewise give cause 7. When several conditions hold, the first in the table order wins, except that NICE (16) comes after the ecall causes; if none holds the exception code is 31. Exception causes have bits [31:5] zero.
3. **missing** (high). Neither excp_active nor nonalu_excpirq_flush_req_raw has any definition.
   - Applied to the prompt.
   - Added:
     Let the raw debug request be: not in debug mode, and `dbg_irq_r`, `dbg_halt_r` or the registered step request. `nonalu_excpirq_flush_req_raw` = `longp_excp_i_valid` or the raw debug request or the masked interrupt request. `excp_active` = the raw debug request or the interrupt request, where the interrupt request uses the WFI mask instead of the normal interrupt mask while the core is in the WFI state (the stored WFI flag is set).
4. **missing** (high). The interrupt mask and the WFI wake-up mask (named wfi_irq_mask but never defined) are not given.
   - Applied to the prompt.
   - Added:
     An interrupt request is (`ext_irq_r`&`meie_r`) \| (`sft_irq_r`&`msie_r`) \| (`tmr_irq_r`&`mtie_r`). It is masked by `dbg_mode`, `dbg_step_r`, `amo_wait` or `status_mie_r` = 0. The WFI wake-up interrupt request is masked only by `dbg_mode` or `dbg_step_r`.
5. **missing** (high). The five debug request conditions are left blank, the step-request register is not described, and the dcause codes are not given.
   - Applied to the prompt.
   - Added:
     Debug requests (there is no trigger support, so the trigger request is always 0): - step request register (reset 0): set at a clock edge when not in debug mode, `dbg_step_r` and `cmt_ena` are high and no debug entry is being taken; cleared when a debug entry is taken. - ebreak request: `alu_excp_i_valid`, an ebreak that enters debug (see below), and no step request. - debug interrupt request: `dbg_irq_r`, no ebreak request condition and no step request. - halt request: `dbg_halt_r`, not `dbg_irq_r`, no ebreak request condition, no step request and `dbg_step_r` low. The debug entry request is raised only outside debug mode; the interrupt and halt requests are additionally blocked by `amo_wait`, the step request is not. `cmt_dcause` when a debug entry is taken: ebreak 1, debug interrupt 3, step 4, halt 5 (in that priority order), and 0 otherwise. `cmt_dcause_ena` is high when a debug entry is taken or `cmt_dret_ena` is high; `cmt_dpc_ena` when a debug entry is taken; `cmt_dpc` is always `alu_excp_i_pc`.
6. **missing** (high). Both ready outputs are unspecified.
   - Applied to the prompt.
   - Added:
     `longp_excp_i_ready` equals `excpirq_flush_ack` (independent of valid). `alu_excp_i_ready` does not depend on `alu_excp_i_valid`: - for an ebreak that enters debug (ebreak, `dbg_ebreakm_r` high, not in debug mode, no other ALU exception needing flush): `excpirq_flush_ack` and `oitf_empty` and `alu_excp_i_pc_vld` and no long-pipe exception; - otherwise, with no interrupt request, no non-ALU debug entry request (debug interrupt, halt or step as above, without the ebreak conditions) and no long-pipe exception: 1 if the instruction needs no flush, else `excpirq_flush_ack` and `oitf_empty`; if any of those three is present, 0.
7. **missing** (medium). The WFI flag is set only when both requests are also high, a register stage the acknowledge-only wording omits.
   - Applied to the prompt.
   - Added:
     The WFI flag is a register set at a clock edge only when `wfi_halt_ifu_req`, `wfi_halt_ifu_ack`, `wfi_halt_exu_req` and `wfi_halt_exu_ack` are all high; the wake-up condition clears it with priority. `core_wfi` is that flag gated off by the wake-up condition. The halt-request register is set by WFI commit outside debug mode and cleared (with priority) by the wake-up condition; `wfi_halt_exu_req` is the register itself, `wfi_halt_ifu_req` is the register gated off by the wake-up condition.

### cvdp_realbench_e203_exu_longpwbck_0044

1. **contradiction** (high). There is no arbitration: if both carry the OITF tag both are granted and their data ORed, which the random stimulus exercises.
   - Applied to the prompt.
   - Was: The arbitration ensures that if multiple modules (LSU, NICE) request write-back, only one request is granted at a time.
   - Now: There is no priority between LSU and NICE: each is selected on its own (valid, tag equal to `oitf_ret_ptr`, OITF not empty). If both are selected at once both are accepted and the write-back data is the bitwise OR of the two selected data words.
2. **missing** (high). The values of the exception fields and data when nothing is selected, the source ready equations, the flags value and the role of nice_longp_wbck_i_err are not stated, yet all are compared.
   - Applied to the prompt.
   - Was: Note that in the current implementation, when LSU is selected, `longp_excp_o_insterr` is set to 0.
   - Now: Note that in the current implementation, when LSU is selected, `longp_excp_o_insterr` is set to 0. The fields `longp_excp_o_insterr/ld/st/buserr/badaddr` are all 0 when LSU is not selected, and `longp_wbck_o_wdat` is 0 when nothing is selected; `longp_wbck_o_rdidx/rdfpu` and `longp_excp_o_pc` always follow the OITF entry; `longp_wbck_o_flags` is always 0. `lsu_wbck_i_ready` is `wbck_i_ready` gated by (LSU tag matches and OITF not empty), independent of its valid; `nice_longp_wbck_i_ready` likewise. `wbck_i_err` comes only from a selected LSU (`lsu_wbck_i_err`); a NICE error does not suppress the write-back, and when NICE is selected with `nice_longp_wbck_i_err` high no exception need is raised, even if LSU is also selected with an error.

### cvdp_realbench_e203_exu_nice_0045

1. **missing** (high). nice_req_valid is also gated by nice_o_ready, which the input does not state.
   - Applied to the prompt.
   - Added:
     `nice_req_valid` is high only when `nice_i_valid` is high, the commit interface is ready (`nice_o_ready` = 1) and NICE is enabled.
2. **missing** (high). The equation for nice_rsp_multicyc_ready (including the FIFO-not-empty term) is not given.
   - Applied to the prompt.
   - Added:
     `nice_rsp_multicyc_ready` is high only when `nice_o_itag_ready` is high and the tag FIFO is not empty; the tag is popped when `nice_rsp_multicyc_valid` and `nice_rsp_multicyc_ready` are both high.
3. **contradiction** (high). The text says instruction and operands are forwarded only when NICE is enabled, but the graded data outputs are never gated; only nice_req_valid is.
   - Applied to the prompt.
   - Added:
     `nice_req_instr`, `nice_req_rs1` and `nice_req_rs2` are plain wires from the inputs, never gated; disabling NICE only holds `nice_req_valid` low.

### cvdp_realbench_e203_exu_oitf_0046

1. **contradiction** (high). The input says all FIFO entries are reset, but the graded design keeps the stored payload through reset, so ret_* show old values after a reset.
   - Applied to the prompt.
   - Was: The `rst_n` signal is used to reset the internal state of the OITF, including the `dis_ptr`, `ret_ptr`, and all FIFO entries.
   - Now: The `rst_n` signal asynchronously resets `dis_ptr`, `ret_ptr`, their wrap flags and the valid bit of every entry. The stored fields of the entries (`rdidx`, `pc`, `rdwen`, `rdfpu`) are not reset; they change only when an entry is allocated, so `ret_rdidx`, `ret_pc`, `ret_rdwen` and `ret_rdfpu` keep showing the old contents after reset.

### cvdp_realbench_e203_exu_wbck_0048

1. **missing** (high). Which source drives rf_wbck_o_wdat/rdidx when neither request is valid is not stated; choosing the ALU or driving zero fails.
   - Applied to the prompt.
   - Added:
     The ALU source is selected only when `alu_wbck_i_valid` is high and `longp_wbck_i_valid` is low. In every other case, including when neither request is valid, `rf_wbck_o_wdat` and `rf_wbck_o_rdidx` carry the long-pipeline data and index (they are not zeroed).

### cvdp_realbench_e203_ifu_ifetch_0050

1. **contradiction** (high). 'REQ channel is ready' points to ifu_req_ready, but the reference uses the outstanding flag and response valid.
   - Applied to the prompt.
   - Was: - Currently the ifetch REQ channel is ready, means there is no oustanding transactions
   - Now: - There is no outstanding fetch transaction: `out_flag_r` is low, or `ifu_rsp_valid` is high in this cycle (this does not depend on `ifu_req_ready`)
2. **missing** (high). ifu_ir_i_ready is used in ir_pc_vld_set and ifu_rsp2ir_ready but never defined.
   - Applied to the prompt.
   - Was: #### 5.5.2 IR PC Validity Control
   - Now: #### 5.5.2 IR PC Validity Control - ifu_ir_i_ready: the IR stage can accept a new instruction. - Composition: (~ir_valid_r) \| ir_valid_clr.
3. **missing** (high). ifu_pc_nxt is never defined; the natural reading (the next fetch PC pc_nxt) is wrong, the IR PC takes the current pc_r.
   - Applied to the prompt.
   - Was: - Update value: ir_pc_vld_nxt. #### 5.5.3
   - Now: - Update value: ir_pc_vld_nxt. - ifu_pc_r: PC of the instruction in IR. - Update condition: ir_pc_vld_set. - Update value (ifu_pc_nxt): the current value of pc_r (not pc_nxt). #### 5.5.3

### cvdp_realbench_e203_ifu_ift2icb_0051

1. **missing** (high). A new request only raises the command valid when the state-dependent ready condition (without cmd_ready) holds; the text says only 'new request'.
   - Applied to the prompt.
   - Was: - ifu_icb_cmd_valid Set Condition: * New request and not the 0uop case.
   - Now: - ifu_icb_cmd_valid Set Condition: * New request (ifu_req_valid AND the ifu_req_ready condition of 5.8, not including ifu_icb_cmd_ready) and not the 0uop case of this request.
2. **missing** (high). Which offset applies when, and that it is added to last_pc without any alignment, are not stated.
   - Applied to the prompt.
   - Was: * Basic Offset: 2/4/6 selected according to the mode. * Calculate the next aligned address based on ifu_req_last_pc.
   - Now: * Offset: 2 when icb_addr_sel_2ndnxtalgn (which has priority), otherwise 6 if ifu_req_seq_rv32 else 4. * The address is ifu_req_last_pc plus this offset, with no further alignment. Without either selection the address is ifu_req_pc.
3. **contradiction** (medium). 'Same condition as the corresponding bit width of ITCM' can be read as using the ITCM (64-bit) condition for system memory; each target uses its own data width.
   - Applied to the prompt.
   - Was: * In system memory mode: The same condition as the corresponding bit width of ITCM. * The final result is the logical OR of the conditions for each target area. 2. Lane Start Detection:
   - Now: * For system memory: the same rule applied to the system memory's own data width (32-bit: PC[1] == 1; 64-bit: PC[2:1] == 2'b11). * Each condition counts only when the PC targets that area; the result is their logical OR. 2. Lane Start Detection:
   - Was: * In system memory mode: The same condition as the corresponding bit width of ITCM. * The final result is the logical OR of the conditions for each target area. 3. Lane Reuse Detection:
   - Now: * For system memory: the same rule applied to the system memory's own data width (32-bit: PC[1] == 0; 64-bit: PC[2:1] == 2'b00). * Each condition counts only when the PC targets that area; the result is their logical OR. 3. Lane Reuse Detection:

### cvdp_realbench_e203_ifu_litebpu_0052

1. **missing** (high). The value of prdt_pc_add_op1 when no jump flag is set, and the priority when several are set, are not stated; the TB drives the flags independently at random.
   - Applied to the prompt.
   - Was: (`RS1` is the register specified by the instruction).
   - Now: (`RS1` is the register specified by the instruction). 5. These cases are prioritized in this order: `dec_bxx` or `dec_jal` selects PC even if `dec_jalr` is also set; then JALR with x0; then JALR with x1; in every other case, including when none of `dec_jal`, `dec_jalr`, `dec_bxx` is set, `prdt_pc_add_op1` is `rf2bpu_rs1`.
2. **missing** (high). That the dependency conditions are qualified by dec_i_valid, and that bpu_wait also covers the register read-request cycle, are not stated.
   - Applied to the prompt.
   - Was: - If the dependency of the JALR instruction is not resolved, pause the branch prediction unit.
   - Now: - A dependency only exists when `dec_i_valid` and `dec_jalr` are both high. - x1 dependency: OITF not empty, or `jalr_rs1idx_cam_irrdidx` high. - xn dependency: OITF not empty, or IR not empty. - `bpu_wait` = x1 dependency OR xn dependency OR read request (`rs1xn_rdrf_set`).
3. **contradiction** (high). The IR exception applies only when OITF is empty, and only to issuing the read request; bpu_wait stays high on the xn dependency even then.
   - Applied to the prompt.
   - Was: - If the IR is being cleared or the IR stage is not using register `RS1`, the dependency can be ignored.
   - Now: - If OITF is empty, IR is not empty, and either the IR is being cleared (`ir_valid_clr`) or the IR stage does not use rs1 (`ir_rs1en` low), the dependency is ignored for issuing the read request only. `bpu_wait` still includes the xn dependency in that case.

### cvdp_realbench_e203_itcm_ctrl_0055

1. **contradiction** (high). The reference uses stateless fixed priority in which the LSU/external output always beats the IFU; the priority between them and IFU is not stated and the described wait-before-switching behaviour is wrong.
   - Applied to the prompt.
   - Was: - Record the currently processing request source through a state machine. - When a new request intervenes, wait for the completion of the current request before switching.
   - Now: - This level is purely combinational fixed priority: the first-level (LSU/external) request always wins over the IFU, with no state and no waiting. - ifu2itcm_icb_cmd_ready is the SRAM controller's ready AND NOT the first-level output valid; the first-level output's ready is the SRAM controller's ready.
2. **contradiction** (high). All three rsp_err outputs are constant 0 in the reference; the text demands error detection and reporting.
   - Applied to the prompt.
   - Was: 1. Error detection: - Capture cases of non-aligned address access. - Monitor whether the access address exceeds the range. - Check for violations of the handshake protocol. - Record the specific cause of the error. 2. Error response generation: - Set the rsp_err signal according to the error type. - Return the error status through the current response channel. - Automatically reset the relevant control state after an error occurs. - Prepare to receive the next access request.
   - Now: No errors are detected: the response error fed to the IFU port and to the arbiter is constant 0, so all rsp_err outputs are 0.
3. **missing** (high). The definition of itcm_active is not stated.
   - Applied to the prompt.
   - Was: \| itcm_active \| Output \| 1 \| ITCM active status \|
   - Now: \| itcm_active \| Output \| 1 \| OR of the IFU, LSU and external cmd_valid inputs and the SRAM controller's sram_ctrl_active \|
4. **missing** (high). With no request selected the SRAM controller inputs are all zero, which shows on itcm_ram_addr/din/wem; a plain two-way mux differs.
   - Applied to the prompt.
   - Was: 3. Data selection process:
   - Now: 3. Data selection process: - A source is selected only while its valid is high; when neither is selected, the command address, read, wdata, wmask and the IFU flag given to the SRAM controller are all 0.

### cvdp_realbench_e203_lsu_0057

1. **contradiction** (high). The description says the interfaces connect through, but grading requires the NICE lock and excl inputs to be ignored and tied to 0 at e203_lsu_ctrl.
   - Applied to the prompt.
   - Was: The module does not implement functional logic, it is only responsible for instantiating submodules. The interfaces of this module are connected to the corresponding interfaces of the submodules.
   - Now: The module does not implement functional logic, it is only responsible for instantiating submodules. The interfaces of this module are connected to the corresponding interfaces of the submodules. The one exception: the `nice_icb_cmd_lock` and `nice_icb_cmd_excl` inputs of `e203_lsu` are not used; the corresponding submodule inputs are tied to 0.
2. **missing** (medium). Which signal stands for the interrupt case is not said; commit_trap/commit_mret are equally plausible readings but fail.
   - Applied to the prompt.
   - Was: - When interrupts comes, need to update the exclusive monitor so also need to turn on the clock
   - Now: - When an interrupt or exception is active (input `excp_active` is high), need to update the exclusive monitor so also need to turn on the clock: `lsu_active = lsu_ctrl_active \| excp_active`

### cvdp_realbench_e203_lsu_ctrl_0058

1. **contradiction** (high). nice_mem_holdup gates the AGU command ready, not the AGU response ready.
   - Applied to the prompt.
   - Was: - The same suppression processing mechanism is also applied to the response ready signal of the AGU.
   - Now: - The same suppression processing mechanism is also applied to the command ready signal of the AGU (`agu_icb_cmd_ready`). Response-channel signals are not affected by `nice_mem_holdup`.
2. **missing** (high). These outputs are compared every cycle, also without a response (cmt_st is then 1); the description does not say they are not qualified by lsu_o_valid.
   - Applied to the prompt.
   - Was: 3. **Write-back Control Signal Generation**
   - Now: - `lsu_o_wbck_itag`, `lsu_o_wbck_err`, `lsu_o_cmt_buserr`, `lsu_o_cmt_badaddr`, `lsu_o_cmt_ld`, `lsu_o_cmt_st` are not qualified by `lsu_o_valid`: `lsu_o_cmt_ld` is the recorded read flag and `lsu_o_cmt_st` is its inverse at all times. 3. **Write-back Control Signal Generation**
3. **missing** (high). All recorded response information must read as zero while the FIFO holds nothing; the buffer primitives keep old data.
   - Applied to the prompt.
   - Was: - Select the valid response source according to the target information recorded in the FIFO.
   - Now: - Select the valid response source according to the target information recorded in the FIFO. While the FIFO is empty (`o_vld` low), all information read from it (target selection and user fields) is forced to zero.
4. **missing** (high). Whether the AGU response data is raw or aligned/extended is not stated, and section 5.4 reads as if all response data is processed.
   - Applied to the prompt.
   - Was: 1. **Write-back Path Selection**
   - Now: - `agu_icb_rsp_err`, `agu_icb_rsp_excl_ok` and `agu_icb_rsp_rdata` are passed through from the bus response unchanged; alignment, sign/zero extension and the store-conditional result apply only to `lsu_o_wbck_wdat`. 1. **Write-back Path Selection**
5. **missing** (high). NICE requests carry all-zero user information, so their excl flag never sets the monitor or masks a store; nothing says so.
   - Applied to the prompt.
   - Was: - When processing an exclusive load instruction:
   - Now: - Only AGU requests take part in the exclusive monitor: the user information of a NICE request is all zeros (including its exclusive bit), so a NICE `excl` access neither sets the flag nor is treated as a store-conditional. Any NICE or AGU store to the recorded address still clears the flag. - When processing an exclusive load instruction:
6. **missing** (medium). The activity signal uses the raw AGU valid (before the NICE hold-up mask), which is not stated.
   - Applied to the prompt.
   - Was: - Whether there are unfinished operations in the FIFO.
   - Now: - Whether there are unfinished operations in the FIFO. - `lsu_ctrl_active` is high when the raw `agu_icb_cmd_valid` (not masked by `nice_mem_holdup`) or `nice_icb_cmd_valid` is high, or the FIFO output is valid.
7. **missing** (low). The exact result values of a store-conditional are not given.
   - Applied to the prompt.
   - Was: - Return the corresponding success/failure indication value.
   - Now: - Return the corresponding success/failure indication value on `lsu_o_wbck_wdat`: 0 for success, 1 for failure.

### cvdp_realbench_e203_reset_ctrl_0059

1. **contradiction** (medium). The condition is inverted: the graded configuration has no lockstep, yet it needs the E203_ASYNC_FF_LEVELS-deep synchroniser.
   - Applied to the prompt.
   - Was: Synchronous reset cascade depth. Exists only if the `E203_HAS_LOCKSTEP` is defined
   - Now: Synchronous reset cascade depth. Declared when `E203_HAS_LOCKSTEP` is not defined, which is the configuration used here

### cvdp_realbench_e203_srams_0060

1. **contradiction** (high). The provided header guards the ITCM ports with a misspelled, undefined macro, so a module following the header has no ITCM ports and the TB does not compile. The same typo is in ref/gold.v (not in the _ref.sv that grading compiles).
   - Applied to the prompt.
   - Was: Signals exist only if the `E203_HAS_ITCM` is defined
   - Now: Signals exist only if the `E203_HAS_ITCM` is defined The ITCM ports are guarded by `E203_HAS_ITCM`. The macro name `E203_HtAS_ITCM` in the module header is a typo and must be written `E203_HAS_ITCM`.
2. **contradiction** (medium). The DTCM port table gives ITCM widths (13/8/64) while the header and TB use the DTCM widths (14/4/32).
   - Applied to the prompt.
   - Was: \| dtcm_ram_addr \| Input \| E203_ITCM_RAM_AW \| DTCM address \|
   - Now: \| dtcm_ram_addr \| Input \| E203_DTCM_RAM_AW \| DTCM address \|
   - Was: \| dtcm_ram_wem \| Input \| E203_ITCM_RAM_MW \| DTCM write mask \|
   - Now: \| dtcm_ram_wem \| Input \| E203_DTCM_RAM_MW \| DTCM write mask \|
   - Was: \| dtcm_ram_din \| Input \| E203_ITCM_RAM_DW \| DTCM write data \|
   - Now: \| dtcm_ram_din \| Input \| E203_DTCM_RAM_DW \| DTCM write data \|
   - Was: \| dtcm_ram_dout \| Output \| E203_ITCM_RAM_DW \| DTCM read data \|
   - Now: \| dtcm_ram_dout \| Output \| E203_DTCM_RAM_DW \| DTCM read data \|

### cvdp_realbench_sd_bd_0001

1. **missing** (high). dat_out_s keeps its last value through reset; the input does not say so, and clearing it on reset fails.
   - Applied to the prompt.
   - Added:
     Reset does not clear `dat_out_s`: it keeps the last value read, both during and after reset, until the next read. `ack_o_s` is cleared by reset.
2. **missing** (high). In the cycle where free_bd decrements for a completed write, a completion edge is not counted and the a_cmp history is not updated. The input gives no priority; netting the two fails.
   - Applied to the prompt.
   - Added:
     The `free_bd` decrement for a completed BD write has priority over release. In that clock cycle `free_bd` only decrements, and the stored previous value of `a_cmp` is left unchanged, so an `a_cmp` that is still high in the next cycle is detected as a rising edge then.
3. **missing** (medium). The one-cycle delay from the last write to the free_bd decrement is only loosely implied by the wording.
   - Applied to the prompt.
   - Added:
     `new_bw` is a register set by the clock edge that accepts the last write of a BD and high for one cycle; `free_bd` decrements on the following clock edge.

### cvdp_realbench_sd_clock_divider_0002

1. **contradiction** (high). The reference toggles every DIVIDER+1 input cycles, so the output frequency is 1/(2*(DIVIDER+1)), half of what the prompt states.
   - Applied to the prompt.
   - Was: with a frequency that is 1/(DIVIDER + 1) of the input frequency
   - Now: by toggling SD_CLK once every (DIVIDER + 1) rising edges of CLK, so its frequency is 1/(2 * (DIVIDER + 1)) of the input frequency
2. **missing** (medium). When DIVIDER drops below the current count the reference keeps counting and wraps at 255; an equally valid >= compare toggles at once and mismatches.
   - Applied to the prompt.
   - Was: The DIVIDER signal is used to control the division ratio.
   - Now: The DIVIDER signal is used to control the division ratio. An 8-bit counter, cleared by RST and on each toggle, is compared with DIVIDER for equality only; if DIVIDER is changed to a value below the current count, the counter keeps counting, wraps from 255 to 0, and toggles when it next equals DIVIDER.

### cvdp_realbench_sd_cmd_master_0007

1. **contradiction** (high). The figure text says SETUP asserts req_out; the reference keeps it low until EXECUTE.
   - Applied to the prompt.
   - Was: sets up timeout/expect-response flags, and asserts `req_out`.
   - Now: sets up timeout/expect-response flags. `req_out` is not asserted in `SETUP`.
   - Was: Then to initiate a command transfer, the module assert **req_out,** until **ack_in** is received.
   - Now: Then to initiate a command transfer, the module asserts **req_out** in the `EXECUTE` state while the synchronized **ack_in** is high.
2. **missing** (high). Nothing says req_out and ack_out are deasserted by default in EXECUTE; holding them looks equally valid.
   - Applied to the prompt.
   - Was: - Else if `req_in_int` is 1: Incoming New Status
   - Now: - In every `EXECUTE` cycle `req_out` and `ack_out` are 0 unless set by the conditions below. - Else if `req_in_int` is 1: Incoming New Status
3. **missing** (high). The priority of the interrupt reset inputs over same-cycle sets is not stated.
   - Applied to the prompt.
   - Was: - **Simultaneous Interrupt Resets**: Both `ERR_INT_RST` and `NORMAL_INT_RST` can be asserted simultaneously to reset their respective interrupt registers without affecting each other.
   - Now: - **Simultaneous Interrupt Resets**: Both `ERR_INT_RST` and `NORMAL_INT_RST` can be asserted simultaneously to reset their respective interrupt registers without affecting each other. - **Reset priority**: `ERR_INT_RST` / `NORMAL_INT_RST` are applied in any state and override every update of that register in the same cycle (including the card bits and new flags).
4. **contradiction** (high). The fig6 text gives a combinational card_present and an asynchronous clear by card_detect; the body and the reference use a register and a synchronous clear.
   - Applied to the prompt.
   - Was: on `posedge RST_PAD_I` or `posedge card_detect` (`if (RST_PAD_I \| card_detect) debounce <= 4'b0;`).
   - Now: on `posedge RST_PAD_I`; `card_detect == 1` clears it synchronously.
   - Was: Output comparator: `assign card_present = (debounce == 4'b1111);`.
   - Now: Output: `card_present` is a register loaded on each clock with `debounce == 4'b1111`.

### cvdp_realbench_sd_cmd_serial_host_0013

1. **contradiction** (high). The port table and the Reset section call RST_IN synchronous (while also saying 'regardless of the clock'); the reference reset is asynchronous.
   - Applied to the prompt.
   - Was: \| `RST_IN` \| 1 \| Synchronous reset signal (active high). \|
   - Now: \| `RST_IN` \| 1 \| Asynchronous reset signal (active high). \|
   - Was: - **Description**: A synchronous reset signal that,
   - Now: - **Description**: An asynchronous reset signal that,
2. **contradiction** (high). The prompt resets DECODER_ACK to 0; the reference resets it to 1, which shows on ACK_OUT.
   - Applied to the prompt.
   - Was: - Resets all internal registers and flags: `Delay_Cycler`, `Response_Size`, `DECODER_ACK`, `Write_Read`, `Write_Only`, `CRC_Check_On`, `In_Buff`, `block_write`, `block_read`, `word_select` are all set to `0`.
   - Now: - Resets all internal registers and flags: `Delay_Cycler`, `Response_Size`, `Write_Read`, `Write_Only`, `CRC_Check_On`, `In_Buff`, `block_write`, `block_read`, `word_select` are all set to `0`; `DECODER_ACK` is set to `1`.
3. **missing** (high). How ACK_OUT is formed from the two internal acknowledge flags is never stated.
   - Applied to the prompt.
   - Was: **Detailed Operations by State**
   - Now: `ACK_OUT` is the combinational AND of `FSM_ACK` and `DECODER_ACK`. **Detailed Operations by State**
4. **missing** (high). Bit_Nr, Vector_Index, the CRC bit order and the st_dat_t values in the write states are used but never defined.
   - Applied to the prompt.
   - Was: **Detailed Operations by State**
   - Now: Definitions for the write states: `Vector_Index = CONTENT_SIZE - 1 - Cmd_Cnt`, `Bit_Nr = SEND_SIZE - Cmd_Cnt`. Command bits are `In_Buff[Vector_Index]`; `CRC_OUT` is loaded one bit ahead (`In_Buff[Vector_Index-1]`) while `Bit_Nr > 9`, and `CRC_Enable` is 0 when `Bit_Nr <= 9`. CRC bits are sent as `CRC_VAL[Bit_Nr-2]` (MSB first). During the CRC bits, `WRITE_WR` sets `st_dat_t` to `2'b11` if `block_read` and `block_write`, else `2'b10` if `block_read`; `WRITE_WO` sets `2'b10` if `block_read`; otherwise it is unchanged. **Detailed Operations by State**
5. **missing** (high). The bit positions of the response and CRC capture are not given.
   - Applied to the prompt.
   - Was: - Response Reception:
   - Now: - Bit positions: for `Cmd_Cnt < 8` store into `Out_Buff[39-Cmd_Cnt]`. For `Cmd_Cnt >= 8` store into `Out_Buff[31-word_select_counter]` and increment `word_select_counter`, only inside the window of `word_select`: 0 -> Cmd_Cnt 8..39, 1 -> 40..71, 2 -> 72..103, 3 -> 104..127. The received CRC is stored MSB first: `CRC_IN[Response_Size+6-Cmd_Cnt]`. - Response Reception:
6. **contradiction** (high). The increment is listed inside the final Else (CRC validation) branch, but the reference increments on every READ_WR cycle.
   - Applied to the prompt.
   - Was: - Increment `Cmd_Cnt` by 1. **DLY_READ State**
   - Now: - In every `READ_WR` cycle, whichever branch above applies, increment `Cmd_Cnt` by 1. **DLY_READ State**

### cvdp_realbench_sd_controller_wb_0005

1. **contradiction** (high). A module with exactly the header's ports fails to compile against the testbench, which connects four more ports listed in the interface table.
   - Applied to the prompt.
   - Added:
     The module header is incomplete: the module must also declare `input [15:0] normal_int_status_reg`, `input [15:0] error_int_status_reg`, `output [15:0] normal_int_signal_enable_reg` and `output [15:0] error_int_signal_enable_reg`, as listed in the IO port table.
2. **contradiction** (high). int_busy is set by writes to the command setting register (as the IO description says), not the argument register, and its clearing by status_reg[0] is never stated.
   - Applied to the prompt.
   - Was: **int_busy** is set whenever the wishbone makes and access to the `cmd_arg` register.
   - Now: **int_busy** is set when the wishbone writes the `cmd_setting_reg` register and stays set until a clock edge at which `status_reg[0]` is 1, which clears it (the clear wins over a simultaneous set).
3. **contradiction** (high). we_m_rx_bd responds only to bd_rx, and the four-cycle sequence (write enable still low in the first cycle, shared step counter) is not what 'first enable we_m and negate int_ack' describes.
   - Applied to the prompt.
   - Was: **we_m_rx_bd** signal defaults to low. It goes high when writing to the `bd_tx` or `bd_rx` registers, and resets to low after the write is complete.
   - Now: **we_m_rx_bd** (writes to `bd_rx`) and **we_m_tx_bd** (writes to `bd_tx`) default to low. A BD write takes four clock cycles with the request held, counted by one 2-bit step counter shared by both registers: (0) int_ack low, we_m still low; (1) int_ack low, we_m high, lower 16 bits of wb_dat_i on dat_in_m_xx_bd; (2) int_ack low, we_m high, upper 16 bits; (3) int_ack high, we_m low, wb_ack_o asserted, counter back to 0. The counter keeps its value if the request is interrupted, while int_ack and we_m return to their defaults; dat_in_m_xx_bd holds its value.
4. **contradiction** (high). The reference also performs the write (and the other actions of an access) on the edge where wb_ack_o is still high, even if stb or cyc has dropped.
   - Applied to the prompt.
   - Was: **and** `wb_we_i` is asserted.
   - Now: **and** `wb_we_i` is asserted. The access logic also runs, with the current `wb_we_i`, `wb_adr_i` and `wb_dat_i`, on a clock edge where `wb_ack_o` is still high even if `wb_stb_i` or `wb_cyc_i` is low (on that edge `wb_ack_o` returns to 0). Writes repeat on every such edge.
5. **missing** (high). The effect of write_req_s (register loads, lower priority than a bus access) and which flags are one-cycle pulses versus held until the next access are not stated, yet all are compared.
   - Applied to the prompt.
   - Was: - **we_ack** is asserted in response to the `write_req_s` signal.
   - Now: - **we_ack** is asserted in response to the `write_req_s` signal. On a clock edge with `write_req_s` high and no bus access being processed (wishbone has priority), `cmd_set_s` is loaded into `cmd_setting_reg` and `cmd_arg_s` into `argument_reg`, and `new_cmd`, `cmd_int_busy` and `we_ack` are 1 for that cycle (int_busy is not set by this path). - `new_cmd`, `cmd_int_busy`, `we_ack` and the BD write enables return to 0 on any edge that does not set them, and `int_ack` returns to 1. `Bd_isr_reset`, `normal_isr_reset` and `error_isr_reset` are set by a write to the matching status register and are cleared only on the next edge that processes a bus access without setting them; they stay high while the bus is idle.
6. **contradiction** (high). wb_dat_o is not reset in the reference, and it holds its value for unmapped addresses.
   - Applied to the prompt.
   - Was: other variables: Except for `int_ack` which will be reset to 1, other variables are reset to 0.
   - Now: other variables: Except for `int_ack` which will be reset to 1, other variables are reset to 0. `wb_dat_o` is the exception: it has no reset (it keeps its value during reset unless a read access updates it at a clock edge), and it holds its value for addresses without a readable register.
7. **contradiction** (high). Reading the Controller Setting register returns 0x0002, not the stated 0000h.
   - Applied to the prompt.
   - Was: \| [15:0] \| Not in use \| \| Reset Value: 0000h **Block Size**
   - Now: \| [15:0] \| Not in use \| \| Read value: 0002h (4-bit SD data bus) **Block Size**

### cvdp_realbench_sd_data_master_0006

1. **missing** (high). Which signals IDLE clears is not stated; CIDAT stays set until rst and we_req is not cleared in IDLE, and clearing them fails.
   - Applied to the prompt.
   - Was: Reset all control signals 2. **GET_TX_BD State**
   - Now: Reset the per-transfer signals: send_done, rec_done, rec_failed, trans_done, trans_failed, tx_cycle, rx_cycle, bd_cnt, resend_try_cnt, sys_adr, cmd_arg, d_read, d_write, start_tx_fifo, start_rx_fifo, ack_transfer, a_cmp_tx, a_cmp_rx. IDLE does not change CIDAT (once set in DATA_TRANSFER it stays set until rst), we_req or Dat_Int_Status. 2. **GET_TX_BD State**
2. **missing** (high). The half-word order and when re_s_tx/re_s_rx are deasserted are not stated; both are compared.
   - Applied to the prompt.
   - Was: - Four reads to populate `sys_adr` and `cmd_arg` (16 bits at a time) - After last read, start TX FIFO
   - Now: - Four reads to populate `sys_adr` and `cmd_arg` (16 bits at a time), one per cycle with ack_i_s_xx high, in the order sys_adr[15:0], sys_adr[31:16], cmd_arg[15:0], cmd_arg[31:16] (same order for Tx and Rx). re_s_xx is deasserted when the third word (cmd_arg[15:0]) is taken and stays low (for 32-bit RAM: when the second word is taken). - After last read, start TX FIFO
3. **missing** (high). When we_req, d_read, d_write, start_rx_fifo and start_tx_fifo are cleared, and that rec_failed stays set, are not stated; all change compared outputs.
   - Applied to the prompt.
   - Was: 4. Wait for we_ack 5. Set send_done to 1 .
   - Now: 4. Wait for we_ack 5. Set send_done to 1 . Further register behaviour of SEND_CMD: rec_done and start_rx_fifo are cleared; we_req stays high once set; rec_failed is not cleared here (it stays set until IDLE or STOP, so after a failed response the FSM can leave RECIVE_CMD again immediately). In RECIVE_CMD: we_req and send_done are cleared; when cmd_busy is low, d_read and d_write are cleared; when the response is rejected (cmd_tsf_err or wrong card state) start_tx_fifo is cleared.
4. **missing** (high). The register details referred to are not in the input; only bit 1 is given.
   - Applied to the prompt.
   - Was: \| `Dat_Int_Status` \| 8 bits \| Se Specification for register details \|
   - Now: \| `Dat_Int_Status` \| 8 bits \| Sticky status bits: [0] a block completed successfully while free_xx_bd of the active direction equals BD_EMPTY-1; [1] resend limit reached; [2] FIFO error (tx_empt during Tx or rx_full during Rx, in DATA_TRANSFER); [4] card_status[0] is 1 but the card state is not 4, 5 or 6; [5] CRC error; others 0. Cleared by rst and Dat_Int_Status_rst (which overrides a set in the same cycle). \|
5. **missing** (high). The two-cycle delay of transm_complete and the busy_n gating of CRC evaluation are not stated.
   - Applied to the prompt.
   - Was: 4. Check so crc_ok == 1 5. Free the BD
   - Now: 4. Check so crc_ok == 1 5. Free the BD Completion is acted on when internal_transm_complete is high, which is transm_complete delayed by two clock cycles (through transm_complete_q). ack_transfer is then set; the CRC is judged only while busy_n is high (crc_ok: trans_done and a_cmp_xx; not crc_ok: CRC error and trans_failed). While busy_n is low neither happens.
6. **contradiction** (high). The figure description says RECIVE_CMD goes to STOP on rec_failed; the state table and the graded design go to SEND_CMD.
   - Applied to the prompt.
   - Was: on `rec_failed == 1` transitions to `STOP`.
   - Now: on `rec_failed == 1` transitions back to `SEND_CMD`.
7. **contradiction** (high). The figure description adds a STOP_RECIVE_CMD retry path; the state table and the graded design return to IDLE.
   - Applied to the prompt.
   - Was: (`send_done == 1`) $\to$ **`STOP_RECIVE_CMD`**:
   - Now: (`send_done == 1`) $\to$ **`IDLE`**. (The `STOP_RECIVE_CMD` state exists but is never entered; the retry conditions below are unused.)
8. **tb_defect** (high). a_cmp_tx of both instances is wired onto the a_cmp_rx net, so a_cmp_tx is never compared and a_cmp_rx gets two drivers.
   - Applied to testbench `sd_data_master_testbench.sv`.

### cvdp_realbench_sd_data_serial_host_0012

1. **contradiction** (high). The port table's read/write labels are the opposite of what this module does with 01 and 10 (the figure says 01 = WRITE_DAT, 10 = READ_WAIT).
   - Applied to the prompt.
   - Was: “01” Start Read block, “10” Start Write block
   - Now: “01” enter WRITE_DAT (drive a data block onto DAT), “10” enter READ_WAIT (receive a data block from DAT)
2. **contradiction** (high). 'start_dat asserted' would also take 10 and 11 to WRITE_DAT.
   - Applied to the prompt.
   - Was: \| `IDLE` \| `start_dat` asserted \| `WRITE_DAT` \| Start writing data to the SD bus. \|
   - Now: \| `IDLE` \| `start_dat == 2'b01` \| `WRITE_DAT` \| Start writing data to the SD bus. \|
3. **contradiction** (high). There is no cmd_mode signal; reads start on start_dat == 10.
   - Applied to the prompt.
   - Was: \| `IDLE` \| `cmd_mode` asserted \| `READ_WAIT` \| Enter read wait state to receive data from the SD bus. \|
   - Now: \| `IDLE` \| `start_dat == 2'b10` \| `READ_WAIT` \| Enter read wait state to receive data from the SD bus. \|
4. **contradiction** (high). The table's end condition is wrong and the stop request in WRITE_DAT is not stated.
   - Applied to the prompt.
   - Was: \| `WRITE_DAT` \| `transf_cnt == SD_BUS_W` \| `WRITE_CRC` \| All data transferred, transition to CRC generation. \|
   - Now: \| `WRITE_DAT` \| `transf_cnt >= BIT_BLOCK` (else `start_dat == 2'b11`: to `IDLE`) \| `WRITE_CRC` \| All data transferred, transition to CRC response; `start_dat == 2'b11` aborts to `IDLE`. \|
5. **contradiction** (high). The table states the opposite busy polarity and omits the acknowledge (the figure agrees with the reference).
   - Applied to the prompt.
   - Was: \| `WRITE_BUSY` \| `busy_int == 0` \| `IDLE` \| Data transmission complete, return to idle. \|
   - Now: \| `WRITE_BUSY` \| `busy_int == 1` and `ack_transfer_int == 1` \| `IDLE` \| Data transmission complete and acknowledged, return to idle. \|
6. **contradiction** (high). The graded FSM leaves READ_DAT only on acknowledge or stop, not on the transfer count.
   - Applied to the prompt.
   - Was: \| `READ_DAT` \| `transf_cnt == SD_BUS_W` \| `IDLE` \| All data read, return to idle. \|
   - Now: \| `READ_DAT` \| `ack_transfer_int == 1` or `start_dat == 2'b11` \| `IDLE` \| Acknowledged or stopped, return to idle. \|
7. **contradiction** (high). The table's return to IDLE does not exist and contradicts its own 'wait' row.
   - Applied to the prompt.
   - Was: \| `READ_WAIT` \| `DAT_dat_i[0] == 1` (No start bit detected) \| `IDLE` \| No start bit detected within timeout, return to idle. \|
   - Now: \| `READ_WAIT` \| (no timeout) \| `READ_WAIT` \| READ_WAIT is left only when `q_start_bit == 0` (or by reset); `start_dat` and `DAT_dat_i[0] == 1` do not return it to `IDLE`. \|
8. **contradiction** (high). The start bit is detected on DAT_dat_i[0] only.
   - Applied to the prompt.
   - Was: Waits for start bit (`DAT_dat_i == 4'b0000`, `q_start_bit == 0`).
   - Now: Waits for start bit (`DAT_dat_i[0] == 0`, giving `q_start_bit == 0`).
9. **missing** (high). FSM_OUT is clocked on the falling edge, unlike the state registers; the testbench compares on both edges.
   - Applied to the prompt.
   - Was: - This block contains the logic that generates output signals (`DAT_oe_o`, `DAT_dat_o`, `rd`, `we`, etc.) and controls data transfer to and from the SD bus.
   - Now: - This block contains the logic that generates output signals (`DAT_oe_o`, `DAT_dat_o`, `rd`, `we`, etc.) and controls data transfer to and from the SD bus. All FSM_OUT registers are updated on the falling edge of `sd_clk` (with asynchronous reset); FSM_SEQ, ACK_SYNC and START_SYNC use the rising edge.
10. **missing** (high). The idle output values and which outputs hold are not stated.
   - Applied to the prompt.
   - Was: Reset the CRC and pause it. Reset counters that been used previously.
   - Now: Reset the CRC and pause it. Reset counters that been used previously. In IDLE: DAT_oe_o=0, DAT_dat_o=4'b1111, rd=0, we=0, busy_n=1, transf_cnt=0, crc_c=16, crc_status=7, crc_s=0 and the buffer pointers are 0; transm_complete, crc_ok and data_out keep their values.
11. **missing** (high). The cycle positions of start bit, data, CRC and stop bit (in terms of transf_cnt and CRC_OFF) and the flag values during WRITE_DAT are not stated.
   - Applied to the prompt.
   - Was: 9. End with stop bit
   - Now: 9. End with stop bit Timing by the value of transf_cnt at the clock edge (transf_cnt increments every WRITE_DAT cycle): when it is 0, or whenever in_buff_ptr differs from out_buff_ptr, rd is pulsed, data_in is stored into write_buf_<in_buff_ptr> and in_buff_ptr toggles; at 1 the start bit is driven and the first nibble is loaded into last_din/crc_in; from 2 to BIT_BLOCK-CRC_OFF inclusive DAT_dat_o outputs last_din (crc_en is dropped at the last of these); the next 16 cycles output the CRC bits, MSB first; at BIT_BLOCK-2 DAT_dat_o=4'b1111 (stop bit) with DAT_oe_o=1; afterwards DAT_oe_o=0. busy_n=0, transm_complete=0 and crc_ok=0 throughout WRITE_DAT.
12. **missing** (high). busy_n going low while waiting is not stated.
   - Applied to the prompt.
   - Was: Prepare for data reception, enable crc units, disable output enable, and set up internal control register.
   - Now: Prepare for data reception, enable crc units, disable output enable, and set up internal control register: crc_rst=0, crc_en=1, crc_in=0, crc_c=15, busy_n=0, transm_complete=0.
13. **missing** (high). we stays high for one cycle beyond the last data nibble, and crc_ok is set to 1 while data is received; both are compared.
   - Applied to the prompt.
   - Was: 3. Repeat 1-2 until 512 bytes been received
   - Now: 3. Repeat 1-2 until 512 bytes been received (while transf_cnt < BIT_BLOCK_REC: we=1 and crc_ok=1). we is not cleared in the cycle where transf_cnt == BIT_BLOCK_REC; it is cleared from the following cycle, so it is high one cycle longer than the data.
14. **missing** (medium). The macro that selects simulation mode is not named, and grading is built with it.
   - Applied to the prompt.
   - Was: (note: in simulation mode, CRC checking is bypassed)
   - Now: (note: in simulation mode, selected by the `SIM` macro of sd_defines.v which is defined for this design, CRC checking is bypassed: crc_ok stays 1 during the CRC bits)

### cvdp_realbench_sd_fifo_rx_filler_0010

1. **contradiction** (high). empty != 0 means the FIFO is empty; the reference starts a transfer when empty is 0.
   - Applied to the prompt.
   - Was: FIFO is not empty (empty != 0)
   - Now: FIFO is not empty (empty == 0)
2. **contradiction** (medium). The figure text puts data latch and the Wishbone request in a later READ state, but the reference issues them on the same clock edge as rd; cyc/stb/we/dat are compared every half cycle.
   - Applied to the prompt.
   - Was: asserts FIFO read (`rd = 1`) and transitions to `READ`.
   - Now: asserts FIFO read (`rd = 1` for one cycle) and, on that same clock edge, latches `m_wb_dat_o = dat_o`, sets `m_wb_cyc_o`, `m_wb_stb_o`, `m_wb_we_o` to 1 and clears `wb_free`; transitions to `READ`.
   - Was: When `rd & m_wb_we_o & m_wb_cyc_o & m_wb_stb_o`, latches `m_wb_dat_o = dat_o` and transitions to `WRITE`.
   - Now: The data was already latched on entry; it simply waits for the acknowledge as in `WRITE`.
3. **missing** (high). Nothing gives the values of cti/bte, and the burst wording invites burst codes; grading requires both to stay 0.
   - Applied to the prompt.
   - Was: **9. Constraints**
   - Now: `m_wb_cti_o` is always 3'b000 and `m_wb_bte_o` is always 2'b00. **9. Constraints**

### cvdp_realbench_sd_fifo_tx_filler_0011

1. **contradiction** (high). The reference never waits for ack to fall: while ack stays high (the stimulus holds it for several cycles) delay toggles, so the FIFO write and offset step repeat every second cycle.
   - Applied to the prompt.
   - Was: when `!m_wb_ack_i`, transitions to `DELAY`.
   - Now: the sequence does not wait for `m_wb_ack_i` to fall (see section 8.2).
   - Was: 3. On the next clock cycle (delay = 1):
   - Now: These step-2 actions happen on every clock edge at which m_wb_ack_i is 1, whatever the state, and each such edge toggles delay. If delay is already 1 at an edge, step 3 also applies and overrides: delay becomes 0 and wr_tx becomes 0 even if m_wb_ack_i is still 1. When m_wb_ack_i is 0, wr_tx becomes 0. 3. On the next clock cycle (delay = 1):
2. **missing** (high). Whether disable also re-arms ackd or clears delay/wr_tx is not stated (the figure says return to IDLE); the reference holds them, and ackd's reset value of 1 is not given.
   - Applied to the prompt.
   - Was: - Reset address offset to 0
   - Now: - Reset address offset to 0 - Hold ackd, delay, wr_tx and din unchanged (they are set only by rst and by enabled operation; rst sets ackd = 1 and clears delay, wr_tx and din)
3. **missing** (medium). The values driven on cti/bte are never stated.
   - Applied to the prompt.
   - Was: **9. Constraints and Limitations**
   - Now: `m_wb_cti_o` is always 3'b000 and `m_wb_bte_o` is always 2'b00. **9. Constraints and Limitations**

### cvdp_realbench_sd_rx_fifo_0008

1. **contradiction** (high). The reference outputs the low two bits of the number of stored words, not the free space.
   - Applied to the prompt.
   - Was: \| mem_empt \| Output \| 2 \| Memory empty space (in words) \|
   - Now: \| mem_empt \| Output \| 2 \| Low 2 bits of the number of words stored (adr_i - adr_o) \|
2. **contradiction** (high). Writes are not blocked by full, and the TB compares all outputs while it overfills, although the prompt says writes need !full and calls writing when full undefined.
   - Applied to the prompt.
   - Was: when `wr && !full`
   - Now: when `wr`
   - Was: - Writing after FIFO is full is undefined.
   - Now: - full does not block writes: the nibble enable, the RAM write and adr_i advance exactly as when the FIFO is not full (old words are overwritten).
3. **contradiction** (high). The reference uses binary pointers compared directly across clock domains; a Gray-coded, synchronized design delays full/empty and the TB compares them at every edge of both clocks.
   - Applied to the prompt.
   - Was: then advances Gray-coded write pointer. > * Reads 32-bit words `q[31:0]` on `rclk` when `rd && !empty` and advances Gray-coded read pointer.
   - Now: then advances the binary write pointer. > * Reads 32-bit words `q[31:0]` on `rclk` when `rd && !empty` and advances the binary read pointer. > * `full`, `empty` and `mem_empt` are combinational functions of the two pointers, with no synchronizers between the clock domains.
4. **contradiction** (high). The word is not written when the eighth nibble arrives but on the next write (the first nibble of the following word), which shifts empty, mem_empt and q.
   - Applied to the prompt.
   - Was: 3. When a full 32-bit word is accumulated, it is written to the RAM.
   - Now: 3. A completed 32-bit word is written to the RAM, not on the cycle of its eighth nibble, but on the next rising wclk edge with wr high (the cycle that accepts the first nibble of the next word). ft is set by the first eighth nibble and stays set until reset.
5. **missing** (high). The nibble order within the 32-bit word is not stated; the first nibble goes to bits 31:28.
   - Applied to the prompt.
   - Was: 2. Data is accumulated in the tmp register.
   - Now: 2. Data is accumulated in the tmp register, most significant nibble first: the first nibble of a word goes to bits [31:28], the eighth to bits [3:0].
6. **missing** (high). q is a combinational first-word-fall-through output; a registered read output, a reasonable reading of 'read when rd is high', fails.
   - Applied to the prompt.
   - Was: 2. Data is presented on the q output.
   - Now: 2. q is combinational: it always shows the RAM word at the current read address, before and independently of rd.

### cvdp_realbench_sd_tx_fifo_0009

1. **contradiction** (high). The input announces Gray-code synchronizers, but grading needs full/empty/mem_empt to follow the pointers immediately with no synchronizer delay.
   - Applied to the prompt.
   - Was: with Gray-code pointer synchronization between `wclk` (Wishbone master side) and `rclk` (SD card clock side).
   - Now: with binary read and write pointers that are compared directly, without Gray coding or synchronizer registers.
2. **contradiction** (high). The graded value is the 6-bit difference of the zero-extended 4-bit pointers (e.g. 57, not 9, after the write pointer wraps), which is not the occupancy the text describes.
   - Applied to the prompt.
   - Was: The FIFO occupancy(mem_empt) is determined by the relative positions of the write and read pointers(adr_i - adr_o).
   - Now: The `mem_empt` output is the 6-bit result of `adr_i - adr_o`, with both 4-bit pointers zero-extended to 6 bits before subtracting: it equals the occupancy when `adr_i >= adr_o`, and is 64 + adr_i - adr_o (not reduced modulo 16) when `adr_i < adr_o`.
3. **missing** (medium). q must be a combinational show-ahead output; the read-operation text also admits a registered read, which fails.
   - Applied to the prompt.
   - Added:
     `q` is a combinational (show-ahead) output: it always equals the RAM word at the current read address, independent of `rd`; an accepted read only advances `adr_o`.

### cvdp_realbench_sdc_controller_0014

1. **missing** (high). Whether the top-level status registers of the Register Update table are clocked or plain connections is not stated, and int_a timing depends on it.
   - Applied to the prompt.
   - Was: \| - \| Bd_isr_reg \| Dat_Int_Status \|
   - Now: \| - \| Bd_isr_reg \| Dat_Int_Status \| The signals of this table (Bd_status_reg, status_reg, normal_int_status_reg, error_int_status_reg, Bd_isr_reg, and the latched command response cmd_resp_1) are registers in the top module, loaded from their sources on every rising edge of wb_clk_i.

### cvdp_realbench_system_aes_cipher_top_0062

1. **tb_defect** (high). ld is raised at a negedge and dropped by a blocking assignment at the sampling edge, so under Verilator it is never sampled high: no encryption is ever run, and only the idle free-running values are compared.
   - Applied to testbench `aes_cipher_top_testbench.sv`.
2. **missing** (high). Polarity, synchrony and scope of rst are not given; it is active low, synchronous and clears only dcnt, although the register table lists reset values of 0 for all registers.
   - Applied to the prompt.
   - Was: \| rst \| input \| 1 \| Reset signal \|
   - Now: \| rst \| input \| 1 \| Synchronous reset, active low. It clears only dcnt (and takes priority over ld); no other register is affected by rst, and the reset values listed for the other registers are their power-up values \|
3. **contradiction** (high). The reference never holds the result: text_out and the state matrix update on every clock, and text_out is compared on every clock edge.
   - Applied to the prompt.
   - Was: DONE: Indicates that encryption is complete.Sets the done signal.Holds the final encryption result at the text_out output port.
   - Now: DONE: Indicates that encryption is complete and sets the done signal for one cycle. The result is not held: on every clock edge, idle or not, text_out is registered from the final-round path (SubBytes, ShiftRows, XOR with the current round key), and the state matrix is loaded with text_in_r XOR round key when ld_r is 1 and with the normal-round result (including MixColumns) otherwise. text_out therefore equals the ciphertext only while done is high. The key expansion instance also runs continuously, with kld = ld.
4. **contradiction** (high). The header declares inputs s0-s3 and b that are not part of the design and are left unconnected.
   - Applied to the prompt.
   - Added:
     Note: the inputs `s0`, `s1`, `s2`, `s3` and `b` in the module header are not connected and must not be used.

### cvdp_realbench_system_aes_inv_cipher_top_0063

1. **tb_defect** (high). kld and ld are raised at a negedge and dropped by a blocking assignment at the sampling edge, so under Verilator they are never sampled high: no key load or decryption is ever run.
   - Applied to testbench `aes_inv_cipher_top_testbench.sv`.
2. **missing** (high). Polarity and synchrony of rst are not given; it is active low and synchronous and clears only the control counters and flags.
   - Applied to the prompt.
   - Was: \| rst \| input \| 1 \| Reset signal \|
   - Now: \| rst \| input \| 1 \| Synchronous reset, active low. It affects only dcnt, the run flag, kcnt (to 0xA) and the key storage flag kb_ld; the data registers are not reset \|
3. **contradiction** (high). The reference rewrites text_out and the state matrix on every clock, and text_out is compared on every edge, so a design that holds the result mismatches.
   - Applied to the prompt.
   - Was: Holds the output until the next load
   - Now: Is not held: text_out is registered from sa_ark on every clock edge, idle or not, and the state matrix likewise updates on every edge (initial key addition when ld_r is 1, otherwise the standard round), so text_out is the plaintext only while done is high. The round key register w3..w0 is loaded with kb[dcnt] on every edge; dcnt reaches 12 during the done cycle and is then cleared to 0. kb is indexed by dcnt without clamping or wrapping, and the reads at dcnt 11 and 12 yield all zeros
4. **contradiction** (high). The last round key is in kb[0]; kb[10] holds the initial key, as section 7.5 also says.
   - Applied to the prompt.
   - Was: XORs `text_in` with last round key (`kmem[10]`).
   - Now: XORs `text_in` with last round key (`kmem[0]`).
5. **contradiction** (high). The listed row-2 mapping writes sa21 twice and never sa23, and disagrees with the right-shift-by-2 rule.
   - Applied to the prompt.
   - Was: sa22-\>sa20, sa20-\>sa21, sa21-\>sa22, sa23-\>sa21
   - Now: sa22-\>sa20, sa23-\>sa21, sa20-\>sa22, sa21-\>sa23
6. **contradiction** (high). The header declares inputs s0-s3 and b that are not part of the design and are left unconnected.
   - Applied to the prompt.
   - Added:
     Note: the inputs `s0`, `s1`, `s2`, `s3` and `b` in the module header are not connected and must not be used.

### cvdp_realbench_system_e203_cpu_top_0064

1. **missing** (high). The top level must tie the region indicators and enables of e203_cpu to constants that the prompt never gives.
   - Applied to the prompt.
   - Was: - Through dedicated signals (such as `enable` and `region_indic`), specify whether each peripheral is enabled and its address range.
   - Now: - Through dedicated signals (such as `enable` and `region_indic`), specify whether each peripheral is enabled and its address range. - Inside `e203_cpu_top` these are not ports but constants: `ppi/plic/clint/fio_region_indic` are tied to `E203_PPI_ADDR_BASE`, `E203_PLIC_ADDR_BASE`, `E203_CLINT_ADDR_BASE`, `E203_FIO_ADDR_BASE`; each of `ppi/plic/clint/fio/mem_icb_enable` is 1 when the corresponding `E203_HAS_*` macro (PPI, PLIC, CLINT, FIO, MEM_ITF) is defined and 0 otherwise.

### cvdp_realbench_system_sdc_controller_0061

1. **contradiction** (high). The prompt says the software reset resets all sub-modules; the register block, which holds that bit, is reset by wb_rst_i only.
   - Applied to the prompt.
   - Was: Both of these signals control the reset of all sub-modules simultaneously.
   - Now: Both of these signals control the reset of all sub-modules simultaneously, except `sd_controller_wb`, which is reset by `wb_rst_i` only.
2. **contradiction** (high). With both macros defined, the text gives sd_clk_o two drivers; only the divider may drive it.
   - Applied to the prompt.
   - Was: clock used in the system. Connected to `sd_clk_i` when `SDC_CLK_BUS_CLK` is defined. Connect to the output SD_CLK of `sd_clock_divider` when `SDC_CLK_DYNAMIC` is defined.
   - Now: clock used in the system. It is the output SD_CLK of `sd_clock_divider` when `SDC_CLK_DYNAMIC` is defined, and equals `sd_clk_i` only when `SDC_CLK_STATIC` is defined.

## CVDP

### cvdp_agentic_8b10b_codec_0001

1. **missing** (high). The 3b/4b data table has no entry for fghj = 1000 or 0111, yet data symbols ending in these patterns are driven and must decode to HGF=111.
   - Applied to the prompt.
   - Was: \| 1110, 0001 \| 111 \|
   - Now: \| 1110, 0001 \| 111 \| \| 1000, 0111 (alternate form) \| 111 \|
2. **missing** (high). The output for control_in=1 with a word not in the control table is never stated; the test requires decoder_out=0 and control_out=0.
   - Applied to the prompt.
   - Was: and should decode them as follows.
   - Now: and should decode them as follows. When `control_in` is high and `decoder_in` matches none of the listed words, `decoder_out` is 8'h00 and `control_out` is 0.

### cvdp_agentic_Min_Hamming_Distance_Finder_0001

1. **contradiction** (high). The document example labels the leftmost (most significant) element of the concatenation ref[0], but grading takes index 0 from the least significant BIT_WIDTH bits (as the shipped example testbench also does).
   - Applied to the prompt.
   - Was: references = {8'b10101011, 8'b11110000, 8'b00001111, 8'b10101001}
   - Now: references = {8'b10101001, 8'b00001111, 8'b11110000, 8'b10101011}, where ref[i] is references[i*BIT_WIDTH +: BIT_WIDTH], so ref[0] is the least significant element

### cvdp_agentic_Min_Hamming_Distance_Finder_0003

1. **contradiction** (high). With the provided finder and grading, match_index 0 is the least significant reference (11001110) and its label is the least significant field (4'b0100). The example's 4'b0001 holds only if labels are indexed in reverse order to the references, which fails grading.
   - Applied to the prompt.
   - Was: - `predicted_label` = `4'b0001`
   - Now: - `predicted_label` = `4'b0100` (index i refers to reference_data[i*BIT_WIDTH +: BIT_WIDTH] and reference_labels[i*LABEL_WIDTH +: LABEL_WIDTH], so index 0 is the least significant field of each)

### cvdp_agentic_binary_search_tree_algorithms_0014

1. **tb_defect** (high). data_in is left undriven (Z), so a design that compares each element with the all-ones invalid key never sees an invalid element. All-ones on every element is driven so that the expected 2-cycle response still matches a sequential design that rejects the first element.
   - Applied to testbench `test_bst_operations.py`.
2. **missing** (medium). Neither how fast an invalid element is reported nor the value of the tree outputs at that moment is stated, and both are checked exactly.
   - Applied to the prompt.
   - Added:
     Invalid input data: the construction stage examines the elements in order and reports an invalid element when it reaches it. When the first element is invalid, `operation_invalid` goes high on the second rising clock edge after the edge that samples `start`. At that time every entry of `out_keys` is the invalid key and every entry of `out_left_child` and `out_right_child` is the invalid pointer.
3. **missing** (medium). The overall latency is checked to the cycle, but the cycle count of the two new submodules (whether idle/initialisation states add an edge) is not stated.
   - Applied to the prompt.
   - Added:
     Stage timing, counted in clock edges from the edge that samples a stage's start to the edge that raises its done, both included: `bst_tree_construct` takes as many edges as the original module spends from IDLE through the COMPLETE state of its build phase; `binary_search_tree_sort` takes as many as the original spends in its sort phase, with the start-sampling edge serving as S_INIT (4*ARRAY_SIZE+3 for a tree that is a single chain). The search and delete stages take the latency of the provided modules. The total latency from `start` to `complete_operation` is the sum of the stage latencies plus the 3 cycles of overhead.

### cvdp_agentic_cache_controller_0001

1. **missing** (medium). The response deadline after a one-cycle request and the holding of read_data after `read` is deasserted are not stated.
   - Applied to the prompt.
   - Added:
     Request timing: `read` and `write` are single-cycle requests sampled on the rising clock edge. With `mem_ready` already high, `read_data` carries the requested word no later than the second rising edge after the sampling edge (hit or miss) and keeps that value until a later request changes it.
2. **missing** (high). hit is checked two cycles after the write request has ended; a combinational hit gated by read/write or a one-cycle hit pulse is not excluded by the input.
   - Applied to the prompt.
   - Added:
     `hit` and `miss` are registered: they are set from the tag comparison when a request is sampled and hold their value until the next request is sampled.

### cvdp_agentic_cic_decimator_0001

1. **missing** (high). A port sized $clog2(RMAX) is 1 bit for RMAX=2, which satisfies the stated 'derived from RMAX', but cocotb rejects writing 2 to it and the test errors. The input does not say the port must be able to hold the value RMAX.
   - Applied to the prompt.
   - Was: - **rate:** A control signal (bit-width derived from `RMAX`)
   - Now: - **rate:** A control signal (width `$clog2(RMAX+1)` bits, so that it can hold the value `RMAX` itself)

### cvdp_agentic_csr_using_apb_interface_0001

1. **missing** (high). The clock, reset and address port names (and the reset polarity) appear nowhere in the input and no header is provided.
   - Applied to the prompt.
   - Added:
     The clock port is `pclk`, the reset port is `presetn` (active low), and the address input is `paddr` (32 bits).
2. **missing** (high). prdata and pslverr are sampled two clocks after the master has deasserted pselx and penable, so they must be held, which standard APB does not require. The master also drops pselx/penable after two edges, before a third-cycle READ_STATE/WRITE_STATE completes.
   - Applied to the prompt.
   - Added:
     `prdata` and `pslverr` are registered and keep their values after a transfer ends, until a later transfer updates them. The master may deassert `pselx` and `penable` after the access-phase clock edge, so an access already accepted must still complete in `READ_STATE`/`WRITE_STATE`.
3. **missing** (high). DATA_REG, CONTROL_REG and INTERRUPT_REG must read back all 32 bits including reserved ones; reserved bits are commonly read-as-zero and the input does not say otherwise.
   - Applied to the prompt.
   - Added:
     `DATA_REG`, `CONTROL_REG` and `INTERRUPT_REG` store all 32 bits, including the reserved bits, and read back exactly the value written.

### cvdp_agentic_digital_stopwatch_0001

1. **missing** (high). The referenced specification is not provided, so no parameter or port name is known.
   - Applied to the prompt.
   - Added:
     Interface of `dig_stopwatch_top` (and `dig_stopwatch`): parameter `CLK_FREQ` (default 50000000, clock cycles per second); inputs `clk`, `reset`, `start_stop` (1 = run, 0 = pause); outputs `seconds` [5:0], `minutes` [5:0], `hour` (1 bit), `second_pulse`, `minute_pulse`, `hour_pulse`, `beep`. Files: `rtl/dig_stopwatch.sv` and `rtl/dig_stopwatch_top.sv`.
2. **missing** (high). Reset polarity and asynchrony are not stated; the value is read before that edge takes effect, so a synchronous reset fails.
   - Applied to the prompt.
   - Added:
     `reset` is active high and asynchronous; it clears all counters, pulses and `beep`.
3. **missing** (high). That the stopwatch freezes at 1:00:00 is not stated.
   - Applied to the prompt.
   - Added:
     On reaching 1 hour (hour=1, minutes=0, seconds=0) the stopwatch saturates and stops counting until reset.
4. **missing** (medium). The cycle on which seconds advance and the retention of the partial second across a pause are checked exactly but not stated.
   - Applied to the prompt.
   - Added:
     `seconds` advances on every CLK_FREQ-th rising edge that samples `start_stop` high, counted from reset release. While `start_stop` is low the clock divider holds its count, so the partial second is kept.
5. **missing** (high). A one-cycle pulse registered on the same edge as the counter update is missed at the sampling phase; it must appear one cycle later, and beep must not yet be high in that cycle.
   - Applied to the prompt.
   - Added:
     `second_pulse`, `minute_pulse` and `hour_pulse` are one-cycle pulses high in the clock cycle after the cycle in which the corresponding counter first shows its new value. `beep` is registered from these pulses: it goes high the cycle after `hour_pulse` and goes low the cycle after the next `second_pulse`.

### cvdp_agentic_door_lock_0001

1. **missing** (medium). Unlocking with the new password requires the first-entered digit to be the most significant nibble of new_password. The input never states the nibble order; only the '1234' example and the right-aligned default hint at it.
   - Applied to the prompt.
   - Was: - **new_password**: New password input in admin mode.
   - Now: - **new_password**: New password input in admin mode. It holds `PASSWORD_LENGTH` 4-bit digits, with the first digit entered by the user in the most significant nibble and the last digit entered in the least significant nibble.

### cvdp_agentic_dram_controller_0001

1. **missing** (high). No default for addr_bits_from_up is given, but 24-bit addresses are written with default parameters; a narrower port makes cocotb raise an out-of-range error.
   - Applied to the prompt.
   - Was: - **addr_bits_from_up:** Width of the upstream address input.
   - Now: - **addr_bits_from_up:** Width of the upstream address input (default 24).

### cvdp_agentic_dynamic_equalizer_0001

1. **missing** (high). The test requires data_out to show a sample exactly 4 register stages after it enters (center tap 3 plus one register), but the input states no latency; registering both the input and the output fails.
   - Applied to the prompt.
   - Was: to be used in the next cycle.
   - Now: to be used in the next cycle. On each rising clock edge the input sample is registered into tap 0 of the delay line; `data_out_real` and `data_out_imag` are combinational functions of the delay line and the current coefficients, with no additional output register.
2. **missing** (medium). The error is often non-zero (+/-2.0), and the exact-equality check holds only if the coefficients never move, which depends on how the MU shift rounds; an arithmetic (floor) shift or shifting the full product gives 1-LSB updates and fails.
   - Applied to the prompt.
   - Was: effectively dividing it by two for each shift.
   - Now: effectively dividing it by two for each shift. The shift by `MU` is applied to the error value before it is multiplied by the data, and it rounds toward zero (a negative error gives the negated result of the positive one), so an error whose magnitude is below 2^MU LSBs leaves the coefficients unchanged.

### cvdp_agentic_dynamic_equalizer_0008

1. **missing** (high). The 16 noise values of the awgn LUT are not given anywhere in the input, yet signal_out is checked bit-exactly against them.
   - Applied to the prompt.
   - Was: The noise values are stored in a lookup table (LUT), then the selected AWGN value is multiplied by a scale factor, truncated, and added to the original input signal.
   - Now: The noise values are stored in a lookup table (LUT), then the selected AWGN value is multiplied by a scale factor, truncated, and added to the original input signal. The LUT entries, as signed Q2.13 integers for `noise_index` 0 through 15, are: 2048, -1024, 128, -3072, 1024, -2048, 3072, -128, 0, 512, -512, 256, -256, 768, -768, 0.
2. **missing** (high). The test reads the two awgn instances by hierarchical name, and the input never states the instance names.
   - Applied to the prompt.
   - Was: connects the resulting noisy signals to the `dynamic_equalizer` module.
   - Now: connects the resulting noisy signals to the `dynamic_equalizer` module. The two `awgn` instances are named `uu_awgn_real` (real part) and `uu_awgn_imag` (imaginary part).

### cvdp_agentic_ethernet_mii_0006

1. **contradiction** (high). The test programs a transmit length of up to 1530 bytes and requires every byte to be sent, which a design enforcing a 1518-byte maximum including MAC addresses cannot do.
   - Applied to the prompt.
   - Was: The module enforces a minimum frame size of 64 bytes and a maximum frame size of 1518 bytes (including MAC addresses).
   - Now: The module enforces a minimum frame size of 64 bytes. The maximum frame is 1518 data bytes plus the 12 MAC address bytes: a programmed transmit length of up to 1530 is sent in full, without truncation.
2. **missing** (medium). With tready high, any beat presented during the first two clock cycles after the BUSY write edge is never sampled, so a design that starts that quickly loses the first word; no start latency is stated.
   - Applied to the prompt.
   - Was: ## 6. Timing, Constraints, and Assumptions
   - Now: ## 6. Timing, Constraints, and Assumptions - **Start Latency:** `axis_tvalid_out` first rises no earlier than the second rising clock edge after the edge that writes the BUSY bit.
3. **missing** (high). The test needs a new rising edge of interrupt_out for every completion, but the input does not say the interrupt is a pulse or when it is cleared; a level held until the enable is cleared hangs the test.
   - Applied to the prompt.
   - Was: Asserted when an AXI transmit operation has ended and the interrupt enable is active.
   - Now: Asserted when an AXI transmit operation has ended and the interrupt enable is active. It is a one-clock-cycle pulse, issued after the cycle that transfers the last word (or, in MAC program mode, after the control write).

### cvdp_agentic_event_storing_0001

1. **missing** (high). The test requires column 0 of i_data to sit in the most significant NBW_STR bits, but the input gives no column order for i_data (it gives orders only for i_event, i_en_overflow and the output concatenation).
   - Applied to the prompt.
   - Was: Parallel input data for the **first row only**, one value per column.
   - Now: Parallel input data for the **first row only**, one value per column. Column 0 occupies the most significant `NBW_STR` bits of `i_data` and column `NS_COLS - 1` the least significant bits.

### cvdp_agentic_hdbn_codec_0001

1. **contradiction** (high). Grading needs five registers from p_in/n_in to data_out (and six from data_in to p_out/n_out); a six-register decoder as stated fails.
   - Applied to the prompt.
   - Was: - **Decoder**: 6 clock cycles (input sync + 5-stage processing)
   - Now: - **Decoder**: 5 clock cycles. There are exactly five registers in series from `p_in`/`n_in` to `data_out` (the input sync register included), and `code_error_out` has the same latency. The encoder's 6 cycles likewise means exactly six registers in series from `data_in` to `p_out`/`n_out`, the input sync and output registers included.
2. **missing** (high). The running pulse sum must stay within -1..+1. With the pulse count starting at zero the first substitution pushes it to +/-2 (the stimulus starts with 14 ones); the required initial parity is nowhere stated.
   - Applied to the prompt.
   - Added:
     After reset the encoder's pulse count since the last violation starts as odd, as if one pulse had already been sent: the first substitution uses 000V if an even number of data pulses preceded it and B00V if odd. As a result, the running sum (+1 per `p_out` pulse, -1 per `n_out` pulse, counted from reset) always stays within -1..+1.
3. **missing** (medium). The test expects the idle zeros received right after reset (before the looped-back pulses arrive) to be reported, pipelined with the data and not masked until the first pulse.
   - Applied to the prompt.
   - Added:
     Zero-count errors are evaluated from the first sample after reset, including the idle line before any pulse has arrived: every sample that completes or extends a run of more than `encoder_type` zeros is flagged, and the flag travels through the decoder pipeline with that sample (it is not sticky).
4. **missing** (medium). The first positive pulse after reset must decode as data 1; a polarity flag that resets to 'last pulse positive' would treat it as a violation.
   - Applied to the prompt.
   - Added:
     After reset the decoder has seen no previous pulse, so the first pulse received is a data 1, whatever its polarity.

### cvdp_agentic_heavy_NoobsCpu-8bit_0002

1. **contradiction** (high). The testbench and every provided sub-block use reset_ as active-low. A top level that treats it as active-high (inverting it for the cells) is held in reset for the whole run and never halts.
   - Applied to the prompt.
   - Was: * `reset_` is active-high and synchronous.
   - Now: * `reset_` is active-low (the design is in reset while `reset_` is 0) and synchronous.
2. **contradiction** (high). asserts.v is compiled as a source and has no include guard, so including it from noobs_cpu.v redeclares its modules. A relative include of either file is also not found without an include path.
   - Applied to the prompt.
   - Was: `include "noobs_cpu_defines.vh" // op-codes / widths / debug flags `include "asserts.v"
   - Now: // no `include of noobs_cpu_defines.vh or asserts.v: both are compiled as separate source files ahead of this one
   - Was: \| `/code/vmodel/asserts.v` \| *header only* \| optional lightweight assertions – just `include` it \|
   - Now: \| `/code/vmodel/asserts.v` \| assertion modules \| compiled as its own source file; do not `include` it \|

### cvdp_agentic_heavy_axi4_lite_0002

1. **contradiction** (high). The test issues 0x3FFF and 0x7FFE and requires ram_rd_cmd_addr to carry them unchanged; a design that enforces word alignment clears the low bits and fails.
   - Applied to the prompt.
   - Was: * Enforces **word-aligned** accesses and validates address/data width configuration at runtime.
   - Now: * Expects word-aligned accesses but does not modify the address: the first `ram_rd_cmd_addr` of a burst equals `s_axi_araddr` exactly, including its low bits. Address/data width configuration is validated at runtime.
2. **missing** (high). The response is supplied while the RAM command is still unaccepted and expects rlast from ram_rd_resp_last even mid-burst; a design that waits for command acceptance, or generates rlast from its own beat count, hangs or fails.
   - Applied to the prompt.
   - Was: * Response data is returned to the AXI interface with the same `ID`, `ruser`, and `rlast` flags managed accordingly.
   - Now: * The response path is independent of the command path: any response presented on `ram_rd_resp_*` is forwarded to the R channel, even if no command has been accepted yet, and `s_axi_rid`, `s_axi_rdata`, `s_axi_ruser` and `s_axi_rlast` are taken from `ram_rd_resp_id`, `ram_rd_resp_data`, `ram_rd_resp_user` and `ram_rd_resp_last`. * Commands are issued without waiting for responses. `ram_rd_cmd_en` is registered: it is asserted from the cycle after the AR handshake and held until `ram_rd_cmd_ready` accepts it.
3. **tb_defect** (medium). The burst length is left undriven (z) in the first tests, so the beat counter is unknown and whether a correct design returns to idle depends on how it happens to treat X.
   - Applied to testbench `test_axi_ram_rd_if.py`.

### cvdp_agentic_heavy_cv32e40p_1_0001

1. **missing** (high). Grading reads the five counters on the load/store unit itself; neither the text nor the given header says the LSU exposes them.
   - Applied to the prompt.
   - Added:
     The monitor's five counters must be exposed by `cv32e40p_load_store_unit` as new 16-bit output ports with the same names: `store_count`, `load_count`, `misaligned_count`, `atomic_count` and `stall_count`, in addition to its existing ports.
2. **missing** (high). The existing file's concurrent assertions (`property` / `assert property`) do not compile with Icarus, so keeping them as part of a modification fails the build; the input names no simulator.
   - Applied to the prompt.
   - Added:
     The design is simulated with Icarus Verilog, which does not support the concurrent assertions (`property` / `assert property`) at the end of the existing module; leave them out of the modified file.

### cvdp_agentic_heavy_dual_core_0035

1. **missing** (high). The top module `usb` has no port list in the input; only five line signals are named. The test accesses nine further ports by name (data_in 8 bits, handshake values 0..3), so a correct solver cannot know them.
   - Applied to the prompt.
   - Was: * Interfaces with USB data lines (`rx_j`, `rx_se0`, `tx_en`, `tx_j`, `tx_se0`) and host CPU through control/status bus.
   - Now: * Interfaces with USB data lines (`rx_j`, `rx_se0`, `tx_en`, `tx_j`, `tx_se0`) and host CPU through control/status bus. * Top-level ports of `usb` (names and widths are fixed): * Inputs: `clk_48` (48 MHz clock), `rst_n` (active-low reset), `rx_j`, `rx_se0`, `data_in[7:0]` (transmit data byte), `data_in_valid` (transmit data valid), `handshake[1:0]` (handshake response selection, encoded as in the endpoint modules). * Outputs: `tx_en`, `tx_j`, `tx_se0`, `usb_rst` (USB bus reset detected), `transaction_active` (a transaction is in progress), `data_strobe` (transmit byte accepted), `success` (transaction completed successfully).

### cvdp_agentic_heavy_opene902_0044

1. **contradiction** (high). The prompt says ties go to the lowest index, but the tests require the highest index (which is also what the MSB-first ff1 helper gives).
   - Applied to the prompt.
   - Was: run `cr_clic_ff1_onehot` again to pick the lowest-index active interrupt.
   - Now: run `cr_clic_ff1_onehot` again to pick the highest-index active interrupt.
2. **missing** (medium). The coverage step looks up the module under test by the instance name `dut`, which the input never states.
   - Applied to the prompt.
   - Was: * `tb_cr_clic_arb_kernel.v` under `code/smart_run/logical/verif`
   - Now: * `tb_cr_clic_arb_kernel.v` under `code/smart_run/logical/verif`, instantiating the module under test with the instance name `dut`

### cvdp_agentic_heavy_rvx_0004

1. **contradiction** (high). The prompt names the ports clk and rst; the test (and docs/hardware.md and every cell) uses clock and reset.
   - Applied to the prompt.
   - Was: * `clk`: Input. System clock for all synchronous logic. * `rst`: Input. Active-high synchronous system reset.
   - Now: * `clock`: Input. System clock for all synchronous logic. * `reset`: Input. Active-high synchronous system reset. * `halt`: Input. Active-high halt signal, connected to the core.
   - Was: * Ensure system-wide synchronous behavior using `clk` and `rst`.
   - Now: * Ensure system-wide synchronous behavior using `clock` and `reset`.
   - Was: system clock (`clk`) and reset (`rst`) inputs
   - Now: system clock (`clock`) and reset (`reset`) inputs
2. **contradiction** (high). The prompt asks for a 16-bit inout gpio_io; the test needs separate gpio_input and gpio_output ports, as docs/hardware.md and rvx_gpio have. The SPI names in the list also disagree with hardware.md and are replaced with them.
   - Applied to the prompt.
   - Was: * `spi_sck`: Output. Serial clock for SPI communication. * `spi_mosi`: Output. SPI data output to slave devices. * `spi_miso`: Input. SPI data input from slave devices. * `spi_cs`: Output \[4-bit]. Chip-select lines for up to 4 SPI slaves. * `gpio_io`: Inout \[16-bit]. Bidirectional general-purpose I/O lines.
   - Now: * `sclk`: Output. Serial clock for SPI communication. * `pico`: Output. SPI data output to slave devices. * `poci`: Input. SPI data input from slave devices. * `cs`: Output \[`SPI_NUM_CHIP_SELECT`]. SPI chip-select lines. * `gpio_input`: Input \[`GPIO_WIDTH`]. General-purpose input signals. * `gpio_oe`: Output \[`GPIO_WIDTH`]. General-purpose output enables. * `gpio_output`: Output \[`GPIO_WIDTH`]. General-purpose output signals.
3. **missing** (high). The prompt's port list omits halt, which only docs/hardware.md's table shows, under a port list the prompt contradicts.
   - Not fixed: reported only.
4. **missing** (high). The test accesses internal nets of rvx by name; the input never says the top must name its core-to-bus nets this way.
   - Applied to the prompt.
   - Was: * Map the **external I/O ports** to their respective submodule connections (UART, SPI, GPIO, interrupt).
   - Now: * Map the **external I/O ports** to their respective submodule connections (UART, SPI, GPIO, interrupt). * Name the nets in `rvx` that carry the core's bus requests to `rvx_bus` after the bus manager ports: `manager_rw_address`, `manager_read_data`, `manager_read_request`, `manager_read_response`, `manager_write_data`, `manager_write_strobe`, `manager_write_request`, `manager_write_response`.

### cvdp_agentic_heavy_usb_cdc_0002

1. **contradiction** (low). The provided README names the pull-up port dp_up_o while grading (and the interface specification in the prompt) uses dp_pu_o.
   - Applied to the prompt.
   - Was: * `dp_up_o`: 1.5k&Omega; D+ pullup enable
   - Now: * `dp_pu_o`: 1.5k&Omega; D+ pullup enable

### cvdp_agentic_heavy_verilog_pcie_0004

1. **contradiction** (high). Grading requires pulse_out to be a register holding (count_out > 0) of the previous cycle; a pulse_out that is active while count_out > 0 fails at the first pulse.
   - Applied to the prompt.
   - Added:
     Output timing: the pulses on `pulse_in` sampled on a rising edge are added to `count_out` on that edge, and on the same edge one pending pulse is consumed if `count_out` was non-zero. `pulse_out` is registered: each rising edge loads it with whether `count_out` was non-zero before that edge, so it lags `count_out` by one cycle.
2. **missing** (high). Behaviour on counter overflow (wrap or saturate) is not stated and is exercised.
   - Applied to the prompt.
   - Added:
     On overflow `count_out` wraps modulo 2^COUNT_WIDTH; it does not saturate.

### cvdp_agentic_jpeg_runlength_enc_0001

1. **tb_defect** (high). Outputs lag by the pipeline latency, so the comparison pairs a sample's expectation with an older output; a design with the stated 5-cycle latency fails (e.g. the DC output is compared with the 6th sample). A matched output also inserts an extra edge that feeds the same sample twice.
   - Applied to testbench `test_jpeg_runlength_enc.py`.
2. **contradiction** (high). Grading expects amp_out equal to the raw signed coefficient; the JPEG offset the input asks for (value-1 for negatives) gives a different number.
   - Applied to the prompt.
   - Was: The coefficient is also amplitude-adjusted to match JPEG encoding conventions, preserving the sign and offsetting the value as required.
   - Now: `amp_out` carries the coefficient unchanged as a 12-bit two's-complement value (no offset is applied to negative values), for DC and AC terms alike.
3. **contradiction** (high). Grading emits the (15,0) code on the 16th consecutive zero, and the run-lengths that follow depend on it.
   - Applied to the prompt.
   - Was: If 15 consecutive zeros are encountered, the module emits a special run-length code and resets the count.
   - Now: If 16 consecutive zeros are encountered, the module emits the special code (run-length 15, size 0) and resets the count.

### cvdp_agentic_low_power_channel_0001

1. **contradiction** (high). The shipped example testbench says the FIFO depth is 6 and data may be lost, but the graded test requires all 8 bytes back in order, so the depth must be at least 8.
   - Applied to the prompt.
   - Was: // FIFO has DEPTH=6 in the DUT. Let's write more than 6 without reads.
   - Now: // The FIFO in the DUT is 8 entries deep. Write 8 items without reads.
   - Was: and handle **read/write transactions** efficiently.
   - Now: and handle **read/write transactions** efficiently. The FIFO is 8 entries deep and 8 bits wide, so 8 writes with no intervening reads are all stored and read back in order.

### cvdp_agentic_phase_rotation_0010

1. **missing** (high). The test reads seven internal signals of the top module by name, and none of these names appears in the input.
   - Applied to the prompt.
   - Was: ## Design Details The `phase_rotation_viterbi` module integrates the following submodules in sequence:
   - Now: ## Design Details The top module declares these internal signed signals under exactly these names: `data_i4_ff`, `data_q4_ff` (registered `power4` outputs, at least `4*NBW_IN` bits); `data_i4_ff_sat`, `data_q4_ff_sat` (6-bit saturated values); `phase` (9-bit `phase_lut` output); `phase_div4` (9-bit divided phase); `phase_div4_sat` (7-bit saturated phase). The `phase_rotation_viterbi` module integrates the following submodules in sequence:

### cvdp_agentic_phase_rotation_0028

1. **contradiction** (high). The parameter table names NBW_DATA_SYMB, NBI_DATA_SYMB, NBW_TH_FAW, NS_FAW and NS_FAW_OVERLAP; the test overrides and reads different names.
   - Applied to the prompt.
   - Was: \| `NBW_DATA_SYMB` \| Bit width of each I/Q data sample \| 8 \| Minimum 3 \|
   - Now: \| `NBW_DATA_IN` \| Bit width of each I/Q data sample \| 8 \| Minimum 3 \|
   - Was: \| `NBI_DATA_SYMB` \| Number of integer bits within each sample \| 2 \| Must be `NBW_DATA_SYMB - 2` \|
   - Now: \| `NBI_DATA_IN` \| Number of integer bits within each sample \| 2 \| Must be `NBW_DATA_IN - 2` \|
   - Was: \| `NBW_TH_FAW` \| Bit width of static threshold \| 10 \| Must be equal to `NBW_DATA_SYMB + 2` \|
   - Now: \| `NBW_TH_PROC` \| Bit width of static threshold \| 10 \| Must be equal to `NBW_DATA_IN + 2` \|
   - Was: \| `NBW_ENERGY` \| Bit width of energy output from correlation \| 10 \| Must be equal to `NBW_TH_FAW` \|
   - Now: \| `NBW_ENERGY` \| Bit width of energy output from correlation \| 10 \| Must be equal to `NBW_TH_PROC` \|
   - Was: \| `NS_FAW` \| Number of samples used in FAW correlation \| 23 \| Fixed value \|
   - Now: \| `NS_PROC` \| Number of samples used in FAW correlation \| 23 \| Fixed value \|
   - Was: \| `NS_FAW_OVERLAP` \| Overlap used in FAW correlation \| 22 \| Must be equal to `NS_FAW - 1` \|
   - Now: \| `NS_PROC_OVERLAP` \| Overlap used in FAW correlation \| 22 \| Must be equal to `NS_PROC - 1` \|
   - Was: \| `i_static_threshold` \| `NBW_TH_FAW` \| Threshold to compare with the computed energy \|
   - Now: \| `i_static_threshold` \| `NBW_TH_PROC` \| Threshold to compare with the computed energy \|
   - Was: \| `i_data_i` \| `NBW_DATA_SYMB * (NS + NS_FAW_OVERLAP)` \| Flattened I input samples for full window \|
   - Now: \| `i_data_i` \| `NBW_DATA_IN * (NS + NS_PROC_OVERLAP)` \| Flattened I input samples for full window \|
   - Was: \| `i_data_q` \| `NBW_DATA_SYMB * (NS + NS_FAW_OVERLAP)` \| Flattened Q input samples for full window \|
   - Now: \| `i_data_q` \| `NBW_DATA_IN * (NS + NS_PROC_OVERLAP)` \| Flattened Q input samples for full window \|
2. **contradiction** (high). cross_correlation has one register (REGS=0), but the expected o_proc_detected is qualified by the third enable stage, so a pipeline sized to the latency of 1 gives wrong results.
   - Applied to the prompt.
   - Was: The number of stages in the pipeline must match the internal latency of the `cross_correlation` module.
   - Now: The pipeline has 3 stages.
3. **contradiction** (high). None of the four sequences required by the test can be obtained from the tables in the input, in either bit order or with inversion (at least 6 of 23 bits differ).
   - Applied to the prompt.
   - Was: ### `conj_proc_h` — Horizontal Conjugate Sequence \| Index \| Real Part \| Imag Part \| \|-------\|------------------------------\|------------------------------\| \| 0 \| +1 \| -1 \| \| 1 \| -1 \| -1 \| \| 2 \| +1 \| +1 \| \| 3 \| -1 \| -1 \| \| 4 \| +1 \| +1 \| \| 5 \| +1 \| -1 \| \| 6 \| -1 \| -1 \| \| 7 \| -1 \| +1 \| \| 8 \| +1 \| -1 \| \| 9 \| +1 \| +1 \| \| 10 \| +1 \| -1 \| \| 11 \| -1 \| -1 \| \| 12 \| +1 \| -1 \| \| 13 \| -1 \| +1 \| \| 14 \| +1 \| -1 \| \| 15 \| +1 \| +1 \| \| 16 \| -1 \| -1 \| \| 17 \| +1 \| +1 \| \| 18 \| +1 \| -1 \| \| 19 \| -1 \| +1 \| \| 20 \| -1 \| +1 \| \| 21 \| +1 \| +1 \| \| 22 \| +1 \| +1 \|
   - Now: ### `conj_proc_h` — Horizontal Conjugate Sequence \| Index \| Real Part \| Imag Part \| \|-------\|------------------------------\|------------------------------\| \| 0 \| +1 \| +1 \| \| 1 \| +1 \| -1 \| \| 2 \| +1 \| -1 \| \| 3 \| +1 \| -1 \| \| 4 \| +1 \| +1 \| \| 5 \| +1 \| +1 \| \| 6 \| -1 \| +1 \| \| 7 \| +1 \| -1 \| \| 8 \| -1 \| +1 \| \| 9 \| -1 \| -1 \| \| 10 \| -1 \| -1 \| \| 11 \| +1 \| +1 \| \| 12 \| -1 \| +1 \| \| 13 \| -1 \| +1 \| \| 14 \| -1 \| -1 \| \| 15 \| +1 \| -1 \| \| 16 \| -1 \| +1 \| \| 17 \| +1 \| +1 \| \| 18 \| -1 \| -1 \| \| 19 \| +1 \| -1 \| \| 20 \| -1 \| +1 \| \| 21 \| +1 \| -1 \| \| 22 \| -1 \| -1 \|
   - Was: ### `conj_proc_v` — Vertical Conjugate Sequence \| Index \| Real Part \| Imag Part \| \|-------\|------------------------------\|------------------------------\| \| 0 \| -1 \| +1 \| \| 1 \| -1 \| -1 \| \| 2 \| +1 \| +1 \| \| 3 \| -1 \| +1 \| \| 4 \| +1 \| -1 \| \| 5 \| -1 \| -1 \| \| 6 \| -1 \| +1 \| \| 7 \| +1 \| -1 \| \| 8 \| -1 \| -1 \| \| 9 \| +1 \| +1 \| \| 10 \| +1 \| -1 \| \| 11 \| -1 \| +1 \| \| 12 \| +1 \| +1 \| \| 13 \| -1 \| -1 \| \| 14 \| +1 \| -1 \| \| 15 \| +1 \| +1 \| \| 16 \| +1 \| -1 \| \| 17 \| +1 \| +1 \| \| 18 \| -1 \| -1 \| \| 19 \| -1 \| +1 \| \| 20 \| +1 \| -1 \| \| 21 \| +1 \| +1 \| \| 22 \| -1 \| +1 \|
   - Now: ### `conj_proc_v` — Vertical Conjugate Sequence \| Index \| Real Part \| Imag Part \| \|-------\|------------------------------\|------------------------------\| \| 0 \| +1 \| -1 \| \| 1 \| -1 \| -1 \| \| 2 \| -1 \| +1 \| \| 3 \| -1 \| -1 \| \| 4 \| +1 \| +1 \| \| 5 \| +1 \| -1 \| \| 6 \| +1 \| +1 \| \| 7 \| +1 \| +1 \| \| 8 \| -1 \| +1 \| \| 9 \| +1 \| +1 \| \| 10 \| +1 \| -1 \| \| 11 \| -1 \| -1 \| \| 12 \| -1 \| -1 \| \| 13 \| +1 \| -1 \| \| 14 \| -1 \| +1 \| \| 15 \| +1 \| -1 \| \| 16 \| -1 \| +1 \| \| 17 \| -1 \| -1 \| \| 18 \| +1 \| +1 \| \| 19 \| -1 \| +1 \| \| 20 \| +1 \| +1 \| \| 21 \| -1 \| +1 \| \| 22 \| -1 \| -1 \|
   - Was: Each row below corresponds to one of the 23 complex samples in the sequence.
   - Now: Each row below corresponds to one of the 23 complex samples in the sequence; sample `Index` is stored in bit `Index` of the vector.
4. **missing** (high). Which value of i_proc_pol selects which sequence is not stated.
   - Applied to the prompt.
   - Was: Sequence polarity selector (horizontal/vertical)
   - Now: Sequence polarity selector: 0 = horizontal, 1 = vertical
5. **missing** (high). The input does not say that i_proc_pol is captured only when the global enable is active; registering it every cycle fails the check.
   - Applied to the prompt.
   - Was: The conjugate sequence to be used must be selected based on the **registered value** of `i_proc_pol`.
   - Now: The conjugate sequence to be used must be selected based on the **registered value** of `i_proc_pol`. `i_proc_pol` is registered on the same condition as the input window: only when the global enable before the pipeline is active.
6. **missing** (high). The test accesses the instance and internal signals by name, and needs the two window buffers and the sequence pair as unpacked arrays; none of these names is in the input.
   - Applied to the prompt.
   - Added:
     ## Required internal names in `detect_sequence` - The `cross_correlation` instance is named `uu_cross_correlation`. - `proc_buffer_i_dff` and `proc_buffer_q_dff`: the registered input windows, unpacked arrays of `NS_PROC` elements (indices 0 to `NS_PROC-1`), each `NBW_DATA_IN` bits. - `proc_pol_dff`: the registered `i_proc_pol`. - `conj_proc_seq`: the selected conjugate sequence, an unpacked array of two `NS_PROC`-bit vectors; index 0 is the real part and index 1 the imaginary part. - `proc_calc_energy`: the `NBW_ENERGY`-bit signal connected to the energy output of `cross_correlation`.

### cvdp_agentic_phase_rotation_0038

1. **contradiction** (high). The model holds o_start_calc high for all 16 cycles of CALC_START; a one-cycle pulse fails the comparison.
   - Applied to the prompt.
   - Was: Asserted **for exactly one clock cycle** when entering the `PROC_CALC_START_ST` state.
   - Now: Asserted during every cycle the FSM is in the `PROC_CALC_START_ST` state (16 consecutive cycles).
   - Was: - Triggers `o_start_calc` for one cycle to initiate processing.
   - Now: - Holds `o_start_calc` high for the whole time in this state to initiate processing.
   - Was: Signal asserted for one cycle to trigger the start of the calculation step.
   - Now: Signal held high while in `PROC_CALC_START_ST` to trigger the calculation step.
2. **contradiction** (high). Grading treats success as i_calc_valid asserted (as the interface table also says), and gives failure priority when both are high, which the input does not state.
   - Applied to the prompt.
   - Was: Waits for either a processing success (`i_calc_valid` deasserted) or a failure (`i_calc_fail` asserted).
   - Now: Waits for either a processing success (`i_calc_valid` asserted) or a failure (`i_calc_fail` asserted). If both are asserted, the failure takes precedence.
3. **contradiction** (high). The model counts 128 valid cycles with subsampling, not 256; a 256-cycle design fails o_start_calc comparisons or does not reach all states within 256 cycles.
   - Applied to the prompt.
   - Was: This counter must be configured to count 256 valid cycles without overflow when subsampling is enabled, or 8 otherwise.
   - Now: This counter must be configured to count 128 valid cycles when subsampling is enabled, or 8 otherwise.
   - Was: the value must be large enough to count 256 cycles.
   - Now: the preload value is 128, so that 128 valid cycles are counted.
4. **missing** (high). The input does not say the capture happens only while i_enable is asserted; capturing every cycle in the first state fails.
   - Applied to the prompt.
   - Was: - Captures initial control signals (`i_wait`, `i_subsampling`).
   - Now: - Captures initial control signals (`i_wait`, `i_subsampling`) into registers only on a clock edge where the FSM is in this state and `i_enable` is asserted; otherwise the registers hold.
5. **missing** (high). The tests read internal signals by name and require state values 0 to 4; neither names nor encoding are in the input.
   - Applied to the prompt.
   - Added:
     ## Required internal signals - `state_ff`: the state register, binary encoded in the order the states are listed: `PROC_CONTROL_CAPTURE_ST` = 0, `PROC_DATA_CAPTURE_ST` = 1, `PROC_CALC_START_ST` = 2, `PROC_CALC_ST` = 3, `PROC_WAIT_ST` = 4. - `cnt_ff`: the general-purpose counter register. - `cnt_rstctrl`: the control signal that loads the counter preload while in `PROC_CONTROL_CAPTURE_ST`.

### cvdp_agentic_prbs_0001

1. **contradiction** (low). The port table says the count increments when valid_in=1, which grading needs; counting bits 'sent out' (at valid_out) lags by one more cycle in the 2-cycle checker mode and gives 9 words instead of 10.
   - Applied to the prompt.
   - Was: Add output bit_count. This will be used to check the throughput of the module and should be equal to the total valid data bits sent out from this module.
   - Now: Add output bit_count. This will be used to check the throughput of the module: it is a register that increases by WIDTH at the same clock edge that samples an input word with valid_in=1 (not when that word later appears on data_out).

### cvdp_agentic_queue_0001

1. **missing** (high). The test relies on the default DEPTH being 4 and DBITS holding 32 bits, neither of which is stated.
   - Applied to the prompt.
   - Was: - **DBITS:** Configurable number of data bits per entry.
   - Now: - **DBITS:** Configurable number of data bits per entry. - **Default values:** `DEPTH` defaults to 4 and `DBITS` defaults to 32.
2. **missing** (high). The spec says simultaneous read/write leaves the pointer unchanged, so only 3 entries exist when full_o is checked; a full flag at DEPTH entries fails, and the internal threshold (DEPTH-1) is never given.
   - Applied to the prompt.
   - Was: - `full_o` is asserted when the queue reaches its full capacity as defined by the internal threshold.
   - Now: - `full_o` is asserted when the queue reaches its full capacity as defined by the internal threshold: it is asserted once `queue_wadr` is `DEPTH-1` or more. Whatever the threshold parameters are, `almost_full_o` is asserted whenever `full_o` is, and `almost_empty_o` whenever `empty_o` is.

### cvdp_agentic_rc5_0001

1. **missing** (high). Which four states of the CA sequence become S[0]..S[3] is not stated; the graded values are the four states following the seed, not starting with the seed 8'hFF.
   - Applied to the prompt.
   - Added:
     S-box selection: S[0], S[1], S[2] and S[3] are, in that order, the first four states the CA produces after the seed (the seed itself is not used as a key). The rule list R90-R90-...-R90 is read from the most significant cell to the least significant cell, with zero boundary neighbours.

### cvdp_agentic_sigma_delta_audio_0001

1. **missing** (medium). There is no reset port and the modulation algorithm, signedness and power-up values are not specified, yet both outputs must read a known 0 over the first ~20 enabled cycles; uninitialized registers give X, and an unsigned or centred 1-bit modulator outputs ones.
   - Applied to the prompt.
   - Was: ## **Functional Description**
   - Now: ## **Functional Description** There is no reset port: every register, including `left_sig` and `right_sig`, has an initial value of 0. Samples are signed two's complement values. A channel output becomes 1 only after its accumulated signed value, including dither, reaches positive full scale (+2^14); until then it stays 0, so small or negative samples keep the output at 0 over short runs.

### cvdp_agentic_sorter_0016

1. **contradiction** (medium). The required latency is 21 cycles (as the Latency Requirement says), so a latency_error that flags any latency other than 20, as the port comment says, would be asserted and fail. The same comment is in the module header.
   - Applied to the prompt.
   - Was: // asserted if latency ≠ 20 cycles
   - Now: // asserted if latency ≠ 21 cycles (stays low in normal operation)

### cvdp_agentic_spi_complex_mult_0002

1. **missing** (high). Every byte is its own chip-select frame with spi_sck running between frames, so the word position must survive spi_cs_n going high and the result must be ready after one idle clock cycle. The input states neither; a slave that restarts on chip-select deassertion fails.
   - Applied to the prompt.
   - Added:
     ## Transfer framing - The master transfers one byte per chip-select frame: `spi_cs_n` returns high for one `spi_sck` cycle between consecutive bytes while `spi_sck` keeps running. Deasserting `spi_cs_n` does not restart the sequence; the slave keeps its byte and bit position until `rst_async_n` is asserted. - The result must be ready for the frame that directly follows the last operand byte, and `spi_miso` must already carry the first bit of a frame before the first rising edge of `spi_sck` in that frame.
2. **missing** (medium). Bit order, byte order and the order and signedness of the results are not stated.
   - Applied to the prompt.
   - Was: 3. **Master sends data via `spi_mosi`**, and the slave **sends data back via `spi_miso`** (if needed).
   - Now: 3. **Master sends data via `spi_mosi`**, and the slave **sends data back via `spi_miso`** (if needed). Operands are 16-bit two's complement values sent in the order Ar, Ai, Br, Bi, most significant byte first and most significant bit first. The results are returned in the order Cr = Ar·Br − Ai·Bi, then Ci = Ar·Bi + Ai·Br, each as a 32-bit two's complement value, most significant byte and bit first.

### cvdp_agentic_swizzler_0005

1. **missing** (medium). The checksum function (XOR, sum, ...) is not stated, and grading derives the expected top_error from an XOR of the output lanes.
   - Applied to the prompt.
   - Was: which includes computing a checksum across all lanes.
   - Now: which includes computing a checksum across all lanes (the bitwise XOR of all output lanes).
2. **tb_defect** (medium). The random test ignores parity errors, so when the random checksum happens to equal 0xA5 while a lane has odd parity, a correct design (top_error=1) is failed.
   - Applied to testbench `test_swizzler_supervisor.py`.

### cvdp_agentic_ttc_lite_0001

1. **missing** (medium). The test reads internal registers by name; the input uses these words for registers and fields but never requires signals with these names.
   - Applied to the prompt.
   - Was: ## Internal Architecture
   - Now: ## Internal Architecture The register state is held in internal signals named `count`, `match_value`, `reload_value`, `enable`, `interval_mode` and `interrupt_enable`.
2. **missing** (high). The test requires the counter to hold the match value for a whole prescaler period and reload on the next pulse (reloading on the next clock reads 10), with count updating on the same edge the prescaler period ends.
   - Applied to the prompt.
   - Was: - In **interval mode**, counter reloads and continues counting after match.
   - Now: - In **interval mode**, counter reloads and continues counting after match. The reload takes the place of the increment at the next prescaler pulse, so `count` holds `match_value` for one prescaler period. - `count` updates on the same clock edge that completes each group of `prescaler + 1` enabled clock cycles (the prescaler pulse is not registered).
3. **missing** (high). Clearing is done by writing 0, so write-1-to-clear fails; the flag must also stay set after the counter has moved past the match value.
   - Applied to the prompt.
   - Was: Interrupt status; write to clear \|
   - Now: Interrupt status (bit 0); stays set until any write to this address, whatever the data, clears it and `interrupt` \|

### cvdp_agentic_universal_shift_reg_0001

1. **contradiction** (low). The port description says serial_in enters the register during Rotate, while grading (and the Rotate section: 'No external input is used') requires a pure circular rotation.
   - Applied to the prompt.
   - Was: - `serial_in` : Single-bit input used during Shift and Rotate operations as the bit entering the register.
   - Now: - `serial_in` : Single-bit input used during Shift operations as the bit entering the register. Rotate operations ignore it.

### cvdp_copilot_16qam_mapper_0006

1. **missing** (high). The test reads a parameter named exactly ERROR_THRESHOLD from the module, but the input offers that name only as an example and omits it from the parameter table.
   - Applied to the prompt.
   - Was: The error flag is set to `1` if the absolute difference exceeds a predefined threshold (e.g., `ERROR_THRESHOLD`).
   - Now: The error flag is set to `1` if the absolute difference exceeds a predefined threshold. The threshold must be a module parameter named exactly `ERROR_THRESHOLD`.

### cvdp_copilot_apb_dsp_unit_0001

1. **missing** (medium). The direction of sram_valid is not stated (it sits in a separate 'SRAM Interface' list without input/output); grading drives it as an input.
   - Applied to the prompt.
   - Was: - `sram_valid`: At positive edge of this signal,
   - Now: - `sram_valid` (input, 1 bit, driven from outside): At positive edge of this signal,

### cvdp_copilot_apb_gpio_0001

1. **contradiction** (high). The prompt calls the register read-only, but the test clears latched edge interrupts by writing ones to it, and requires edge interrupts to stay latched until then.
   - Applied to the prompt.
   - Was: - `0x18`: **GPIO Interrupt State** (Read-only). Reflects the current interrupt status.
   - Now: - `0x18`: **GPIO Interrupt State**. Reflects the current interrupt status. An edge-sensitive interrupt stays set from the detected edge until it is cleared by writing 1 to its bit (write-1-to-clear); a level-sensitive bit simply follows its input condition.
2. **missing** (high). The tests depend on which bit value selects edge versus level and active-low versus active-high, and the input does not say.
   - Applied to the prompt.
   - Was: - `0x10`: **GPIO Interrupt Type**. Configures edge or level sensitivity for interrupts.
   - Now: - `0x10`: **GPIO Interrupt Type**. Configures edge or level sensitivity for interrupts. Per bit: 1 = edge-sensitive, 0 = level-sensitive.
   - Was: - `0x14`: **GPIO Interrupt Polarity**. Determines **active-high or active-low** interrupt behavior.
   - Now: - `0x14`: **GPIO Interrupt Polarity**. Determines **active-high or active-low** interrupt behavior. Per bit: 0 = active-high (high level or rising edge), 1 = active-low (low level or falling edge).
3. **missing** (high). INT_STATE must show only enabled interrupts; a raw (unmasked) status register, a common design, fails.
   - Applied to the prompt.
   - Was: - `0x0C`: **GPIO Interrupt Enable**. Enables/disables interrupts for individual GPIOs.
   - Now: - `0x0C`: **GPIO Interrupt Enable**. Enables/disables interrupts for individual GPIOs. A disabled interrupt is masked everywhere: its bit reads 0 in the Interrupt State register and its `gpio_int` output is 0.

### cvdp_copilot_apb_history_shift_register_0001

1. **missing** (high). pslverr and error_flag must stay set through idle cycles after the faulty transfer; a flag that is only valid during the access phase (or cleared in IDLE) fails.
   - Applied to the prompt.
   - Was: If `paddr` does not correspond to a valid register, assert `pslverr` (`1'b1`).
   - Now: If `paddr` does not correspond to a valid register, assert `pslverr` (`1'b1`) and `error_flag`. Both are registered and hold their value through idle cycles until the next APB transfer, which clears them if its address is valid.

### cvdp_copilot_axi_register_0001

1. **missing** (high). That a done_i pulse is latched in a sticky status bit is not stated; returning the live done_i fails.
   - Applied to the prompt.
   - Was: Returns the status of **`done_i`** (e.g., `1` if the hardware task is done, `0` otherwise).
   - Now: Returns the done status bit: it is set when `done_i` is sampled high on a clock edge and stays set after `done_i` returns low, until a write of 1 to the Done register clears it (`1` if the hardware task is done, `0` otherwise).
2. **missing** (medium). Address and data must both be taken within two rising edges; a slower handshake (for example registering ready before accepting) loses the write.
   - Applied to the prompt.
   - Added:
     Write timing: when the module is idle and `awvalid_i` and `wvalid_i` are asserted together, the address is accepted on the first rising edge and the data is accepted and the register updated no later than the second rising edge; the master may drop both valids after that second edge.

### cvdp_copilot_axi_stream_upscale_0001

1. **missing** (high). The test needs s_axis_ready to follow m_axis_ready, yet the output register to load even while it is low. The usual single-stage rule (ready when empty or m_axis_ready) gives s_axis_ready=1 after reset, and loading only on s_axis_valid && s_axis_ready never loads; the input states neither behaviour.
   - Applied to the prompt.
   - Was: - **`s_axis_ready`** (1-bit): Indicates that the slave can accept a transfer in the current cycle.
   - Now: - **`s_axis_ready`** (1-bit): Indicates that the slave can accept a transfer in the current cycle. It is combinationally equal to `m_axis_ready`. The single output register stage loads `s_axis_valid` and the formatted `s_axis_data` on every rising clock edge out of reset, whether or not `s_axis_ready` is high.

### cvdp_copilot_axil_precision_counter_0001

1. **contradiction** (high). The test proceeds only when awready and wready are high in the same cycle; a slave accepting address first and data afterwards, as the text describes, hangs.
   - Applied to the prompt.
   - Was: After the write address handshake, the master asserts `axi_wvalid` with valid data, and the slave responds with `axi_wready` when ready to accept the data.
   - Now: The master presents `axi_awvalid` and `axi_wvalid` together, and the slave asserts `axi_awready` and `axi_wready` in the same clock cycle to accept address and data at once.
2. **tb_defect** (high). rready is high while rvalid is not watched, so a compliant slave that returns data one cycle after the address handshake completes the transfer unseen and the test hangs unless the slave accepts the still-asserted address a second time.
   - Applied to testbench `test_precision_counter_axi.py`.
3. **contradiction** (high). The register map fixes the registers at 32 bits, but at data widths 48 and 64 the test requires all DATA_WIDTH bits to be stored and read back.
   - Applied to the prompt.
   - Was: ### Functional Description
   - Now: ### Functional Description All registers are `C_S_AXI_DATA_WIDTH` bits wide (the 32 in the register map applies to the default width).
4. **contradiction** (high). After reset slv_reg_v is 0, so incrementing whenever slv_reg_v == 0 gives a non-zero elapsed time by the time it is read; the test requires 0 while the counter is stopped.
   - Applied to the prompt.
   - Was: Increments by `1` every clock cycle when the counter is finished (`slv_reg_v == 0`).
   - Now: Increments by `1` every clock cycle while the counter is started (`slv_reg_ctl[0] == 1`) and finished (`slv_reg_v == 0`); it holds while the counter is stopped.

### cvdp_copilot_axis_joiner_0001

1. **missing** (medium). Data driven half a cycle earlier must already be on m_axis at the next rising edge, which requires a combinational path; the input does not say the outputs are unregistered.
   - Applied to the prompt.
   - Was: - A multiplexer (`MUX`) selects the appropriate input data (`tdata`, `tvalid`, `tlast`, `tuser`) based on the current FSM state.
   - Now: - A multiplexer (`MUX`) selects the appropriate input data (`tdata`, `tvalid`, `tlast`, `tuser`) based on the current FSM state. While `m_axis_tready` is high the path from the selected input to the `m_axis` outputs is combinational (no output register), and in `STATE_IDLE` the `m_axis` outputs are 0.

### cvdp_copilot_complex_multiplier_0001

1. **missing** (high). The input never names the module, so the harness cannot be expected to find it.
   - Applied to the prompt.
   - Was: Write System Verilog RTL for complex number multiplier.
   - Now: Write System Verilog RTL for complex number multiplier, in a module named `complex_multiplier`.
2. **missing** (high). Grading requires signed two's-complement operands and results; the input gives only widths, and an unsigned multiplier follows it.
   - Applied to the prompt.
   - Added:
     All four inputs and both outputs are signed two's-complement numbers.

### cvdp_copilot_concatenate_0001

1. **missing** (high). The first edge moves IDLE to PROCESS, yet after the second edge the status must still read PROCESS: o_fsm_status must be a registered copy lagging the state by one cycle, while a direct view of a one-cycle PROCESS state reads READY. This delay is not stated.
   - Applied to the prompt.
   - Was: - All the outputs are synchronous to `i_clk`.
   - Now: - All the outputs are synchronous to `i_clk`. - `PROCESS` lasts one clock cycle. All outputs, including `o_fsm_status`, `o_ready` and `o_error`, are registers loaded according to the current FSM state, so they show a state one clock cycle after the FSM enters it.

### cvdp_copilot_configurable_digital_low_pass_filter_0004

1. **contradiction** (high). Grading takes samples 0, DEC_FACTOR, ... counted from the least significant end, so the worked example's input gives {40, 80} with peak 80, not {10, 50} with peak 50.
   - Applied to the prompt.
   - Was: - `data_out = {16'd10, 16'd50}` - `peak_value = 16'd50`
   - Now: - `data_out = {16'd40, 16'd80}` - `peak_value = 16'd80` Sample k occupies bits `[k*DATA_WIDTH +: DATA_WIDTH]` (sample 0 is in the least significant bits). Output sample i is input sample `i*DEC_FACTOR`, placed at output position i.

### cvdp_copilot_convolutional_encoder_0001

1. **missing** (high). The test reads the internal shift register by the name shift_reg, which the input does not give.
   - Applied to the prompt.
   - Was: (held in a 2-bit shift register) to generate the encoded outputs.
   - Now: (held in a 2-bit shift register, an internal signal named `shift_reg`) to generate the encoded outputs. The two encoded bits are registered: at each rising clock edge they are computed from `data_in` and the previous contents of `shift_reg`.

### cvdp_copilot_data_bus_controller_0001

1. **contradiction** (high). The given module definition (also the header) names the ready ports m0_read, m1_read and s_read, while the signal tables and grading use m0_ready, m1_ready and s_ready.
   - Applied to the prompt.
   - Was: output m0_read ,
   - Now: output m0_ready ,
   - Was: output m1_read ,
   - Now: output m1_ready ,
   - Was: input s_read ,
   - Now: input s_ready ,

### cvdp_copilot_digital_dice_roller_0001

1. **contradiction** (high). The testbench drives a port named reset, not reset_n.
   - Applied to the prompt.
   - Was: - `reset_n`: Asynchronous active LOW reset. Keeps the `dice_value` at 000 when LOW.
   - Now: - `reset`: Asynchronous active LOW reset. Keeps the `dice_value` at 001 (decimal 1) when LOW.
   - Was: { "name": "reset_n", "wave": "0..1........." },
   - Now: { "name": "reset", "wave": "0..1........." },
2. **contradiction** (high). The input says dice_value is 0 in reset (and limits valid values to 1..6); the test requires 1. The value is fixed by the first edit of the reset_n finding.
   - Applied to the prompt.
   - Was: { "name": "dice_value", "wave": "0........5..","data":[5] }
   - Now: { "name": "dice_value", "wave": "=........=..","data":[1,5] }
3. **missing** (high). The test reads a module parameter DICE_MAX that the input never mentions.
   - Applied to the prompt.
   - Was: ### Project Specifications
   - Now: ### Project Specifications **Parameters:** - `DICE_MAX` (default 6): highest die value; the counter cycles from 1 to `DICE_MAX`.

### cvdp_copilot_digital_stopwatch_0001

1. **missing** (high). The testbench waits on an internal signal whose name is not given, and requires the counters to still hold the old value at the instant the pulse rises and the new value by the next clock edge.
   - Applied to the prompt.
   - Was: with updates occurring on the rising edge of this pulse.
   - Now: with updates occurring on the rising edge of this pulse. The pulse is a signal named `one_sec_pulse` declared directly inside `dig_stopwatch` (registered, one input-clock period long), and the seconds, minutes and hour registers are clocked by its rising edge (with the asynchronous reset), so they change just after it rises, not one input-clock cycle later.
2. **missing** (high). The pulse must keep occurring after saturation; a design that stops the divider at 1:00:00 hangs the test.
   - Applied to the prompt.
   - Was: the stopwatch will hold its value at 1 hour, 0 minutes, and 0 seconds until the design is reset.
   - Now: the stopwatch will hold its value at 1 hour, 0 minutes, and 0 seconds until the design is reset. The clock divider keeps producing its once-per-second pulse while running; only the counters are held.

### cvdp_copilot_edge_detector_0001

1. **missing** (high). The pulse must be present in the clock cycle right after the first edge that samples the new level; neither the latency nor a registered output is stated (an added synchronizer stage or a purely combinational detector fails).
   - Applied to the prompt.
   - Was: Each detection signal should be asserted for **one clock cycle** when an edge is detected.
   - Now: Each detection signal should be asserted for **one clock cycle** when an edge is detected: it goes high right after the first rising clock edge that samples the new level of `i_detection_signal` (registered output, no extra synchronizer stages) and goes low after the next rising edge.

### cvdp_copilot_ethernet_packet_parser_0001

1. **missing** (high). The input never names the module; the harness elaborates `field_extract`.
   - Applied to the prompt.
   - Was: **Design a Verilog module to extract specific bytes from a data stream in digital logic.
   - Now: **Design a Verilog module named `field_extract` to extract specific bytes from a data stream in digital logic.
2. **missing** (medium). Reset is pulsed with no clock edge, so only an asynchronous reset initializes the state; with a synchronous reset and no default branch the state and `field` stay X and int() raises.
   - Applied to the prompt.
   - Was: A high-level signal that resets the module, returning it to an idle state and clearing internal state variables.
   - Now: An active-high asynchronous reset that returns the module to the idle state and clears its internal state variables and outputs.

### cvdp_copilot_fibonacci_series_0001

1. **missing** (high). The reset pulse is 2 ns and can contain no clock edge, so only an asynchronous reset is seen; the input does not say the reset is asynchronous.
   - Applied to the prompt.
   - Was: - `rst`: An active-high reset signal. When asserted,
   - Now: - `rst`: An active-high asynchronous reset signal (it acts immediately, without a clock edge). When asserted,

### cvdp_copilot_fifo_async_0001

1. **missing** (high). The default DATA_WIDTH must be at least 32 to hold the written value, but the input gives no default.
   - Applied to the prompt.
   - Was: - `DATA_WIDTH`: the width of the data bus
   - Now: - `DATA_WIDTH`: the width of the data bus (default 32)
2. **missing** (high). The test requires first-word fall-through (the oldest word on r_data before r_inc), and a registered read, equally consistent with the input, fails.
   - Applied to the prompt.
   - Was: - `r_data`: output containing the data read from the FIFO
   - Now: - `r_data`: output containing the data read from the FIFO. The FIFO is first-word fall-through: whenever it is not empty, `r_data` already shows the oldest unread word before `r_inc` is asserted, and `r_inc` at a read clock edge advances to the next word.

### cvdp_copilot_gcd_0001

1. **missing** (medium). Only gcd_top.sv is compiled, so the submodules must be in that file; the input does not say so.
   - Applied to the prompt.
   - Was: Create an RTL design with SystemVerilog, consisting of modules **gcd_top**, **gcd_controlpath** and **gcd_datapath**
   - Now: Create an RTL design with SystemVerilog, all in the single file `rtl/gcd_top.sv`, consisting of modules **gcd_top**, **gcd_controlpath** and **gcd_datapath**

### cvdp_copilot_hebbian_rule_0017

1. **contradiction** (high). The testbench elaborates a top module hebb_gates from a single file of that name, not hebbian_rule.
   - Applied to the prompt.
   - Was: Design a SystemVerilog RTL module `hebbian_rule` that implements
   - Now: Design a SystemVerilog RTL module `hebb_gates` (file `rtl/hebb_gates.sv`, which also contains its `gate_target` submodule) that implements
2. **missing** (high). Each input pattern is held for six 10 ns cycles and results are checked on a 26-cycle run; the cycles per iteration, number of iterations and when weights are cleared are not defined.
   - Applied to the prompt.
   - Was: ## Functional Requirements:
   - Now: ## FSM Sequence: - State_0: when `start` is high, clear `w1`, `w2`, `bias` and the iteration counter on leaving this state and go to State_1. Until then the results of the previous run are held. - Each iteration takes six clock cycles: State_1 (capture `a`, `b`), State_2 (decode `gate_select`), one of State_3/4/5/6 (target for AND/OR/NAND/NOR, +1 or -1), State_7, State_8, State_9. - State_9 returns to State_1 until four iterations (one input pattern each) are done, then goes to State_10, which goes to State_0. ## Functional Requirements:

### cvdp_copilot_hill_cipher_0001

1. **tb_defect** (high). The model truncates the row sum modulo 64 before the modulo 26, so for sums of 64..75 (reachable with the random vectors) it expects a value that is not the Hill cipher result; the comment on mod64 even says 'Modulo 32'.
   - Applied to testbench `test_hill_cipher.py`.

### cvdp_copilot_load_store_unit_0001

1. **missing** (high). Grading needs ex_if_wdata_i forwarded unchanged; with byte enables on a byte-addressable memory a solver may well shift or replicate the data into the enabled byte lanes, which the input neither requires nor forbids.
   - Applied to the prompt.
   - Added:
     `dmem_req_wdata_o` carries `ex_if_wdata_i` exactly as received, for every access size and address: the LSU does not shift, replicate or mask the write data into byte lanes (`dmem_req_be_o` alone marks the lanes).

### cvdp_copilot_microcode_sequencer_0001

1. **missing** (high). The pushed PC value 8 is reached only if Fetch PC, Fetch R, Fetch D and Fetch R+D all let the PC increment; the input never says which opcodes assert inc.
   - Applied to the prompt.
   - Was: enables the increment operation of `pc_incrementer` submodule of `program_counter` module by 1.
   - Now: enables the increment operation of `pc_incrementer` submodule of `program_counter` module by 1. `inc` is asserted for Fetch PC, Fetch R, Fetch D and Fetch R + D (and for PRST), so on each rising edge during these instructions the PC advances by `c_inc_in`; Push PC and Pop PC do not advance it.
2. **missing** (high). 7 = d_in + aux register + carry requires cen for Fetch R + D; the input does not say which opcodes assert cen.
   - Applied to the prompt.
   - Was: to have effect on addition operation. - `rst`
   - Now: to have effect on addition operation. `cen` is asserted for Fetch R + D, whose result is `d_in` + auxiliary register + `c_n_in`. - `rst`
3. **missing** (high). The input does not say what d_out shows during Push PC.
   - Applied to the prompt.
   - Was: This operation also causes increment of the `stack_pointer` submodule
   - Now: This operation also causes increment of the `stack_pointer` submodule. While Push PC is applied, `d_out` shows the PC value being pushed.
4. **contradiction** (high). The popped value must be on d_out after the first rising edge that samples Pop, so a 3-cycle (or 2-edge) pop latency fails.
   - Applied to the prompt.
   - Was: - The output latency for PUSH and POP instructions will be 2 and 3 clock cycles, respectively.
   - Now: - For PUSH, `d_out` shows the pushed value as soon as the instruction is applied. For POP, the stack RAM has a single registered read: the popped value is on `d_out` after the first rising clock edge that samples the instruction, with no further pipeline registers.
5. **missing** (high). The pops are issued with the stack pointer freshly reset (empty); they pass only if Pop reads the RAM location addressed by the pointer value itself (location 0, still holding the old PC), which is not stated.
   - Applied to the prompt.
   - Was: module and provide it at the D output (`d_out`) of `microcode_sequencer` module. - `cc_in`
   - Now: module and provide it at the D output (`d_out`) of `microcode_sequencer` module. The RAM read address is the current `stack_pointer` value itself; a Pop on an empty stack leaves the pointer at 0 and returns the content of location 0, which PRST does not erase. - `cc_in`

### cvdp_copilot_moving_average_0001

1. **missing** (high). The test requires one cycle of latency (data_out includes a sample right after the edge that captured it), which the input does not state; a registered output computed from the old sum is one cycle late and fails.
   - Applied to the prompt.
   - Was: outputs the average of the most recent 8 samples, updated on every clock cycle.
   - Now: outputs the average of the most recent 8 samples, updated on every clock cycle. The latency is one clock cycle: immediately after the rising edge that captures a sample, `data_out` is the average of the 8 most recent samples including that sample.

### cvdp_copilot_packet_controller_0001

1. **missing** (medium). The byte order of the 16-bit operands and of the result on the 8-bit interface is not stated.
   - Applied to the prompt.
   - Was: - **Payload**: Two 16-bit integers (`num1`, `num2`), an 8-bit opcode, and an 8-bit checksum.
   - Now: - **Payload**: Two 16-bit integers (`num1`, `num2`), an 8-bit opcode, and an 8-bit checksum. All 16-bit fields, in both received and transmitted packets, are sent most significant byte first.

### cvdp_copilot_perf_counters_0001

1. **missing** (high). When a read and a trigger coincide, grading needs the counter to restart at 1; 'resets to zero in the next cycle' leads to dropping the event and reading 0.
   - Applied to the prompt.
   - Was: - Once the software reads the value, the counter resets to zero in the next cycle.
   - Now: - Once the software reads the value, the counter resets in the next cycle: it restarts from the value of `cpu_trig_i` in the read cycle (1 if a trigger arrives in that cycle, otherwise 0), so no event is lost.
2. **missing** (high). The count must appear on p_count_o in the request cycle itself (combinational gating); the input does not say whether the output is registered, and a registered output fails both checks.
   - Applied to the prompt.
   - Was: - The counter's value should only be readable via a software request (`sw_req_i`). If there is no read request, the output should remain zero.
   - Now: - The counter's value should only be readable via a software request (`sw_req_i`). `p_count_o` is combinational: it equals the current counter value in the same cycle that `sw_req_i` is high and is zero whenever `sw_req_i` is low.
3. **missing** (medium). The test counts through the whole range of the default width, so a wide default such as 32 cannot finish; the default is not stated.
   - Applied to the prompt.
   - Was: - The counter width should be parameterizable.
   - Now: - The counter width is set by the parameter `CNT_W`, with a default of 8.

### cvdp_copilot_piso_0001

1. **contradiction** (low). The port description says reset clears the internal register to zero, while grading (and the design considerations) require it to be 0000_0001.
   - Applied to the prompt.
   - Was: This input is a control signal that resets the internal register value to zero and the shift register operation.
   - Now: This input is a control signal that resets the internal register `tmp` to 0000_0001 and restarts the shift register operation.

### cvdp_copilot_prbs_gen_0003

1. **missing** (medium). The input does not say from which end register positions are numbered; with a right shift into the MSB, the common reading reg[POLY_TAP-1]^reg[POLY_LENGTH-1] (LSB = position 1) gives a different sequence.
   - Applied to the prompt.
   - Was: The XORed bit is set as the most significant bit (msb) of the PRBS for the next stage calculation.
   - Now: The XORed bit is set as the most significant bit (msb) of the PRBS for the next stage calculation. Register positions are numbered from the input end: position 1 is the MSB (the most recently inserted bit) and position `POLY_LENGTH` is the LSB (the oldest bit), so each new bit is the XOR of the bits generated `POLY_TAP` and `POLY_LENGTH` steps earlier.

### cvdp_copilot_secure_read_write_register_bank_0001

1. **contradiction** (high). "The register bank will reset" says the bank is reset on relock, but the test requires stored register contents to survive locking.
   - Applied to the prompt.
   - Was: If, at any positive edge of i_capture_pulse, values are written to address 0 or 1 does not equal to given parameterized unlock code, the register bank will reset, resulting in lock of register bank.
   - Now: If, at any positive edge of i_capture_pulse, a value written to address 0 or 1 does not equal the given parameterized unlock code, the unlock state machine resets, locking the register bank; the stored register contents are retained.

### cvdp_copilot_sequencial_binary_to_one_hot_decoder_0001

1. **contradiction** (high). The harness elaborates a module spelled '...sequential', while the prompt names it '...sequencial'.
   - Applied to the prompt.
   - Was: `binary_to_one_hot_decoder_sequencial`
   - Now: `binary_to_one_hot_decoder_sequential`

### cvdp_copilot_sorter_0001

1. **contradiction** (low). N*(N-1) passes of N-1 comparisons each cannot fit the graded (and stated) latency of N*(N-1)+2 cycles; N*(N-1) is the number of comparisons.
   - Applied to the prompt.
   - Was: For this implementation perform (N)*(N-1) passes to sort the array of N elements.
   - Now: For this implementation perform (N)*(N-1) adjacent comparisons in total (N passes of N-1 comparisons each, with no early termination) to sort the array of N elements.

### cvdp_copilot_static_branch_predict_0001

1. **missing** (high). The test drives a 32-bit input that the interface list omits (it appears only as a waveform label), so a module following the interface fails with a missing-signal error.
   - Applied to the prompt.
   - Was: - `fetch_valid_i` (1-bit): Active HIGH Indicates the validity of the fetched instruction.
   - Now: - `fetch_valid_i` (1-bit): Active HIGH Indicates the validity of the fetched instruction. - `register_addr_i` ([31:0], 32-bit): Register operand input. It does not affect either output.
2. **missing** (high). Grading requires predict_branch_pc_o to equal fetch_pc_i for non-branch or invalid fetches; the input does not say what it is then (0 or pc+4 would also follow it).
   - Applied to the prompt.
   - Was: - `predict_branch_pc_o` ([31:0], 32-bit): Predicted target address for a taken branch or jump instruction
   - Now: - `predict_branch_pc_o` ([31:0], 32-bit): Predicted target address for a taken branch or jump instruction. When the instruction is not a branch or jump, or `fetch_valid_i` is low, `predict_branch_pc_o` equals `fetch_pc_i`

### cvdp_copilot_sync_serial_communication_0001

1. **contradiction** (high). The prompt names the top module sync_serial_communication_top, but the harness elaborates sync_serial_communication_tx_rx.
   - Applied to the prompt.
   - Was: modules `sync_serial_communication_top`, `tx_block` and `rx_block`
   - Now: modules `sync_serial_communication_tx_rx` (the top module, in file `sync_serial_communication_top.sv`), `tx_block` and `rx_block`
   - Was: The design `sync_serial_communication_top` consists of 2 modules:
   - Now: The top design `sync_serial_communication_tx_rx` consists of 2 modules:

### cvdp_copilot_ttc_lite_0001

1. **missing** (high). The value read must equal the counter one cycle after the read edge, with axi_read_en already low. A registered read (usual for this interface) is one count behind; only a combinational read path, not gated by axi_read_en, meets it, and the input does not say so.
   - Applied to the prompt.
   - Was: 1. **`axi_rdata`** (32 bits): Data bus for AXI-Lite read operations.
   - Now: 1. **`axi_rdata`** (32 bits): Data bus for AXI-Lite read operations. It is combinational: it always shows the current value of the register selected by `axi_addr`, without a clock of delay and independent of `axi_read_en`.

### cvdp_copilot_vending_machine_0001

1. **missing** (high). The test depends on the price of each item, which the input never gives.
   - Applied to the prompt.
   - Was: valid values corresponding to the four available items (valid values: `3'b001` to `3'b100`).
   - Now: valid values corresponding to the four available items (valid values: `3'b001` to `3'b100`). Item prices are: item 1 = 5 units, item 2 = 10, item 3 = 15, item 4 = 20.
2. **contradiction** (high). Grading needs an idle cycle between the dispense_item pulse and the return_change pulse (return_change in the very next cycle fails), and needs dispense_item one cycle after the final coin is captured.
   - Applied to the prompt.
   - Was: - If excess coins were inserted, the machine calculates the change and, in the following clock cycle, sets `return_change` high for one cycle, with the change amount on `change_amount`.
   - Now: - Outputs are registered. The rising edge that captures the final coin only updates the accumulated amount and state; `dispense_item` goes high on the next rising edge, for one cycle. - If excess coins were inserted, the machine calculates the change. After the `dispense_item` pulse there is exactly one cycle with both `dispense_item` and `return_change` low, and then `return_change` is high for one cycle with the change amount on `change_amount`. `change_amount` is 0 in all other cycles.
3. **missing** (high). The ID is checked one cycle after the dispense_item pulse, so it must be held; the input does not say so and clearing it with the pulse is equally valid.
   - Applied to the prompt.
   - Was: 3-bit output indicating the ID of the item being dispensed.
   - Now: 3-bit output indicating the ID of the item being dispensed. It is set together with `dispense_item` and holds its value after the pulse, until a new transaction starts or reset.
4. **contradiction** (high). An error pulse raised immediately on the selection edge is gone by the time it is checked; grading needs it one cycle later, with 000 treated as nothing selected yet.
   - Applied to the prompt.
   - Was: If the user selects an invalid item ID (an item without a defined price), the machine immediately triggers the `error` signal for one cycle and moves to the `RETURN_MONEY` state.
   - Now: An `item_selected` value of `3'b000` means nothing has been selected yet: the machine stays in `ITEM_SELECTION`, and a coin inserted while it waits raises `error` on the edge that captures the coin, then returns it. If the user selects an invalid item ID (`3'b101` to `3'b111`), the machine triggers the `error` signal for one cycle starting at the rising edge after the one that samples the ID (not at the sampling edge itself), then moves to the `RETURN_MONEY` state; a coin presented in that cycle counts as inserted and is returned.

### cvdp_copilot_wb2ahb_0001

1. **contradiction** (high). Grading requires word data to pass through unchanged in both directions; any byte swap fails.
   - Applied to the prompt.
   - Was: - Perform endian conversion for read and write data between Wishbone and AHB.
   - Now: - Data keeps its byte lanes between Wishbone and AHB: no byte swapping. A word transfer (`sel_i = 4'b1111`) passes `data_i` to `hwdata` and `hrdata` to `data_o` unchanged.
   - Was: - **Endian Conversion**: - Convert between Wishbone's little-endian format and AHB's data handling. - Use
   - Now: - **Byte Lanes**: - Both sides use the same little-endian byte lanes. - Use
2. **missing** (high). hwdata must already be driven one edge after the request is first sampled, together with the address (not in a later AHB data phase), and data_o must follow hrdata that early; neither is stated.
   - Applied to the prompt.
   - Was: - Handle data and address phases for AHB transactions with proper synchronization using `hready`.
   - Now: - Handle data and address phases for AHB transactions with proper synchronization using `hready`. `haddr`, `hwrite` and `hwdata` are all valid no later than one `hclk` cycle after the Wishbone request is first sampled (`hwdata` is driven together with the address, without waiting for the data phase) and are held during wait states. `data_o` follows `hrdata` combinationally.


## Later additions (2027-01-01), each passed with a hand-written reference design

- `cvdp_copilot_wb2ahb_0001`: the earlier timing sentence ("no later than one `hclk` cycle") was looser than the testbench; a registered reference fails, a combinational one passes. Now states the address phase is combinational.
- `cvdp_copilot_apb_dsp_unit_0001`: "outside the defined registers drives PSLVERR" did not say that the testbench reads SRAM bytes over APB.
- `serial2parallel`: names the edge meant by "on the following clock cycle".
