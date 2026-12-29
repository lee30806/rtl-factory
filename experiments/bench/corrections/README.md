# Dataset corrections

Contradictions between a problem's input and what grades it, and plain testbench defects, found by an audit of the 325 problems of RTLLM, ChipVerilog, RealBench and CVDP
(2026-12-29). One file per problem; the datasets themselves are not modified. `run_bench` applies them unless `--no-corrections` is given.

- The corrections put facts that grading depends on into the input, so **corrected results are not comparable with published benchmark numbers**.
- Testbench edits of RTLLM and RealBench were checked by grading the reference. CVDP has no reference. Prompt edits are checked only to apply, not by building a design from them.
- Not applied: additions for `fpu_mul_0009` and `fpu_addsub_pipeline_0006` (they would spell out the whole pipeline), and testbench edits of problems the runner already patches.
- Not fixable by an edit: provided stand-in cells of ChipVerilog that make the reference fail, and testbenches that check almost nothing.
