# Block porting test (P1)

Existing blocks are ported to IR by hand without an LLM, and the emitted RTL is judged with the original block's existing testbench. It tests the expressive power of the schema and the accuracy of the Emitter. Steps 2\~5 and 7 of the "block porting test plan" procedure of the design document were performed.

**Public blocks were used instead of in-house blocks (decision of 2026-10-11).** When in-house material is received, judge again with the same runner. The VC SpyGlass judgment (step 6) is excluded from this implementation.

## Targets and results

| Type | Block | Source | Fixed configuration | Original testbench | Result |
| --- | --- | --- | --- | --- | --- |
| Hierarchical module (control) | `uart` = `uart_tx` + `uart_rx` | verilog-uart `1b867e5` | `DATA_WIDTH=8` | `test_uart_rx`, `test_uart_tx` | 2/2, 2/2 pass. Top `uart` has no testbench, so E1 only |
| FSM centric | `axis_cobs_decode` | verilog-axis `48ff7a7` | none | `test_axis_cobs_decode` | 16/16 pass |
| datapath centric | `axis_adapter` | verilog-axis `48ff7a7` | 32 bit → 8 bit (downsize), ID/DEST/USER used | `test_axis_adapter` | 9/9 pass |
| multiple clocks | `axis_async_fifo` | verilog-axis `48ff7a7` | `DATA_WIDTH=8`, `RAM_PIPELINE=1`, `FRAME_FIFO=0`, pause used, clocks 10ns/11ns | `test_axis_async_fifo` | 20/20 pass |

All sources are MIT licensed; see `upstream/COPYING` of each block.

- **Baseline.** Running the same testbenches on the original RTL also passes all (`--baseline`). The testbenches themselves can be trusted in this environment.
- **Testbench change.** Only one. cocotb 1.9 does not build on this Mac, so cocotb 2.1 was used. So the two `depth = dut.DEPTH.value` of `test_axis_async_fifo.py` were wrapped in `int(...)`. What is checked does not change.

```bash
.venv/bin/python tests/golden/run_golden.py              # all (Validator → emit → E1 → original testbench)
.venv/bin/python tests/golden/run_golden.py --baseline   # same testbench on the original RTL
.venv/bin/python -m pytest tests/sim/test_golden.py      # CI regression
```

cocotb 2.1, cocotbext-axi, cocotbext-uart, cocotb-test and Verilator are needed.

## Records

### Raw block share

Ratio of the `body` lines of `comb` and `seq` blocks to the emitted RTL line count without comments and blank lines.

| Block | body lines | emitted RTL lines | share | original RTL lines |
| --- | --- | --- | --- | --- |
| `uart` | 65 | 167 | 0.39 | 196 |
| `axis_cobs_decode` | 119 | 213 | 0.56 | 220 |
| `axis_adapter` | 52 | 107 | 0.49 | 215 |
| `axis_async_fifo` | 131 | 305 | 0.43 | 662 |
| total | 367 | 792 | 0.46 | 1293 |

`axis_cobs_decode` is highest, because Mealy outputs are written again in a `comb` block (workaround 4 below).

### Inexpressible constructs → schema extensions (implemented this time)

| Construct | Where | Action |
| --- | --- | --- |
| multi-bit gray pointer synchronization | `axis_async_fifo` | added `style: "gray"` to `cdc_sync`. src and dst types must be equal. The cell is the same standard cell with only `WIDTH`. `2ff` allows 1 bit only |
| memory array across two domains | `axis_async_fifo` | emit `impl: "inferred"` of the `memory` block (array declaration). Only `seq` of the write port domain writes (V5) and only `seq` of the read port domain reads (V8). `macro` after the wrapper convention is received |
| `localparam` | `axis_adapter`, `axis_async_fifo` | added `local: true` to parameters. Emitted as a `localparam` inside the module; changing it at an instance is a V2 error |

### Inexpressible constructs → handled in v1 by fixing the configuration (not added to the schema)

| Construct | Where | Action |
| --- | --- | --- |
| blocks whose structure changes per parameter with `generate if` | `axis_adapter` (bypass/upsize/downsize), `axis_async_fifo` (frame, output FIFO, pause) | pick one configuration and port only that structure. IR is kept separately per configuration. Parameters used only as configuration values were kept and show up as `UNUSEDPARAM` in E1 (4 and 16 cases) |
| `function` (`bin2gray`, `gray2bin`) | `axis_async_fifo` | written out in a `comb` block (including `for` loops) |

### Workarounds

| # | Content | Where | Note |
| --- | --- | --- | --- |
| 1 | Registers with and without reset are mixed in one `always`, so `seq` blocks are split because of V7. Each split block repeats the same conditional | `axis_cobs_decode`, `axis_adapter`, `axis_async_fifo` (5 places) | with the condition in two places it is easy to fix only one side. Repair must look at both blocks together |
| 2 | Added reset to registers that had only an initial value (`reg x = 0`) without reset (to match other registers of the same block) | `data_reg` of `uart_rx`, `uart_tx` | the only behavior difference is that the value is cleared during reset |
| 3 | All implicit width conversions made explicit (`4'(DATA_WIDTH + 2)`, `19'd1`, `{prescale, 3'b000}`, `[M_DATA_WIDTH-1:0]`) | all blocks | the originals run with Verilator `-Wno-WIDTH`. The pipeline treats width warnings as errors |
| 4 | A Mealy FSM making next state and outputs in one `case` is split into `fsm` transitions and `comb` blocks, so the same conditions are on both sides | `axis_cobs_decode` | 9 transitions. The cause of the highest raw block share |
| 5 | A blocking temporary (`wr_ptr_temp`) inside `always` is pulled out as a `comb` signal | `axis_async_fifo` | keeps the V4 rule (only non-blocking in `seq`) |
| 6 | The RAM pipeline array and `for` loop are expanded into per-stage registers | `axis_async_fifo` | `RAM_PIPELINE=1` fixed, so two stages |
| 7 | The reset synchronizer flop set by asynchronous reset (`s_rst_sync1_reg`) moved to a synchronous reset register | `axis_async_fifo` | because a domain has only one reset style. Reset entry is one clock later |
| 8 | Synchronizer flops without reset become standard cells with reset | `axis_async_fifo` | **This difference caused a functional bug, found by the P2 generated harness** (when one domain leaves reset first it accepts input and then loses it). Fixed by synchronizing a "peer domain ready" flag (0 on reset). The original testbench releases both resets together and misses it. The cell convention will be revisited when in-house cells arrive |
| 9 | Declared as a synchronous port to receive the asynchronous input `rxd` with one flop like the original | `uart_rx` | practice of the original. Using `cdc_sync` adds one clock of latency and differs from the original |

### Validator false positives and misses

| Kind | Content | Action |
| --- | --- | --- |
| false positive | when the assignment target is a concatenation (`{data_reg, txd} <= ...`) the elements were counted as reads | fixed. Elements of the target are writes, names inside target indexes are reads |
| miss | the pyslang probe did not report the width difference of `bit_cnt > DATA_WIDTH+1` (4-bit vs 32-bit comparison). Caught by the Verilator build (`WIDTHEXPAND`) | E1 runs before E2 and gives the same result. The Classifier maps it back to the fragment node |

Intermediate signals written first and read again inside a `comb` block must also be listed in `reads`. Not a false positive, but documented as a rule.

### Emitter and Classifier defects (fixed)

- The synchronizer cell reset was connected to the destination domain reset port regardless of polarity. Fixed to invert an active-high reset when connecting.
- Parameter declaration lines were not in the source map, so unused parameter warnings were classified as skeleton (generator bug). Mapped to `params/<name>` nodes.
- A regression test checks that all E1 results map back to IR nodes and do not point at the skeleton.

### Lint violations in skeleton code

E1 (Verilator `-Wall`) has 0 violations on skeleton lines. All 21 are L1 declaration lines.
- 20 unused parameters: 4 in `axis_adapter`, 16 in `axis_async_fifo`. A result of fixing the configuration.
- 1 unused input: `s_axis_tkeep` with `KEEP_ENABLE=0`. Unused in the original too.

The VC SpyGlass judgment was excluded.

## Judgment

| Judgment rule | Result | Decision |
| --- | --- | --- |
| Is the raw block share the majority | 0.39\~0.56, total 0.46 | **Keep the JSON layer.** ARCHITECTURE.md is not revised |
| Are there many workarounds | 9 kinds | Three were solved by schema extensions (gray, inferred memory, localparam). The rest are accepted in v1 and documented as rules. Mealy FSM outputs (4) and `generate` will be decided for extension after judging again with in-house blocks |
| Are there many Validator false positives | 1 | Fixed. No need to lower the rule to a warning |

### Values set

| Item | Value | Basis |
| --- | --- | --- |
| raw block share baseline | **0.46** | total of the 4 porting test blocks |
| warning threshold | module share 0.6 or more | above the maximum of the porting test (0.56). Exceeding it is recorded in the run record and seen as a schema extension candidate |
| threshold regarded as "majority" | 0.7 or more | the judgment rule branch for shrinking the JSON layer. Did not occur in the porting test |
| Repair repetition limit (per module) | **5** | in hand porting it took at most 2 times per block to pass the Validator and E1 again. For the LLM, with margin, a bit more than twice that. If the same IR hash appears again it stops before the limit (oscillation detection) |

Both values are adjusted when judging again with in-house blocks and after the P4 standalone Repair evaluation.
