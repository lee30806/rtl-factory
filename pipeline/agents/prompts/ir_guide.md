# IR Authoring Guide (for agents)

One module is one JSON file. The structure is JSON, and behavior is fragments inside slots (body, cond). The fragment language is set by the IR top-level `lang`: `sv` (default, SystemVerilog) or `py` (Python, see the "Python fragments" section below). Use the language the task specifies. The format is in `tools/schema/ir.schema.json`, and examples are in `examples/`.

## Layers

| Layer | Fields | Decided by |
| --- | --- | --- |
| L0 | `instances`, `connections` | Architect |
| L1 | `module`, `role`, `params`, `domains`, `ports` | Frozen by Architect. Must not be changed |
| L2 | `types`, `signals`, output port `kind`/`reset`, `local` parameters | Author |
| L3 | `blocks`, `functions`, `assertions` | Author |

A Block Top without `instances` is a single-module design (the default): the Author writes L2 and L3 in the Block Top itself. A Block Top with `instances` has only instances, connections and synchronizer cells, unless it is marked `"has_logic": true`: then the Author also writes its signals, blocks and wiring.

Only three things may be changed in a frozen L1:
- Adding `kind` (`reg` or `wire`) or `forward` to an output port
- Adding `reset` (reset value) to a `reg` output
- Adding a `"local": true` parameter (a localparam inside the module)

## Names

- Clock and reset ports (the main reset, and additional synchronous resets in `reset.extra`) come from `domains`. Do not list them in `ports`.
- An output that only passes a clock or reset on is declared with `"forward": "<clock or reset port>"` on the output port (a wire, no block writes it). Gating or dividing a clock is not possible.
- Fragments never read the clock. Reset ports may be read only by `comb` blocks (e.g. driving ready to 0 during reset). The Emitter wraps the reset branch of `seq` and `fsm`.
- Signals of a bundle port are read and written by their own names (e.g. `s_axis_tvalid`).
- The state register of an `fsm` block is `<state_name>_q`. Other blocks may read it.

## signals

- `{"name", "kind": "reg", "type", "domain", "reset"}`: a register written by exactly one `seq` block. Omit `reset` if it has no reset.
- `{"name", "kind": "wire", "type"}`: driven by one `comb` block, the `dst` of a `cdc_sync`, the `src.ready`/`dst.valid`/`dst.data` of a `cdc_fifo`, or the `i` of a `tristate`.

## Domains and resets

- A domain without `reset` is a reset-less domain. Its registers have no `reset`, and it cannot have an `fsm` (use `seq`).
  A reset-less submodule domain may connect to a parent domain with reset, but not the other way around.
- A module with empty `domains` is a clockless combinational module. Set port `domain` to `null` and use only `comb` blocks. In the parent, its outputs follow the domain of the connected input nets.
  If the Block Top's `domains` is empty (the SPEC is a combinational block), all submodules are combinational too and `domain_map` is `{}`.
- `edge`: `pos` (rising edge) or `neg` (falling edge). `seq`/`fsm` in a falling-edge domain operate on the clock's falling edge (the Emitter wraps them with `negedge`). To use it together with a rising-edge domain on the same clock, give both the same clock port and tie them with `sync_to: {"domain": <rising-edge domain>, "div": 1}` (one clock group, so they can read each other, forming half-cycle paths). Falling-edge domains are not used in divided-clock relations (`div` > 1), and do not get `cdc_sync`, `cdc_fifo` or `reset.synchronize` (standard cells are rising-edge). A submodule domain connects to a parent domain with the same edge.
- `sync_to: {"domain", "div"}`: a divided clock from the same source (this clock = reference / div, rising edges aligned). The reference domain and its divided domains form one clock group. Within a group, signals are read and connected without synchronizer cells. Do not chain divisions (divided of a divided clock). Domains with the same clock port are tied with `div: 1` (same clock, different reset only).
- All resets in a design are either asynchronous (`async: true`) or synchronous (`async: false`). Domains within a module, and parent/child domains connected via `domain_map`, must match. The Emitter also matches the reset style of standard cells (`cdc_sync`, `cdc_fifo`) to the design.
- `reset.extra: [{"port", "active"}]`: additional synchronous resets (e.g. soft reset). The Emitter applies the same reset values with priority right after the main reset. Use only in synchronous-reset designs. In an asynchronous-reset design, write a soft reset as a condition in the `seq` body.
- `reset.synchronize: true`: the Block Top synchronizes the asynchronous reset inside the block (`rst_sync` cell). Submodules and cells receive the synchronized reset. Only for `top` and `block_top`.
- Within the same clock group, if a register with an asynchronous reset reads a register from a domain with a different reset, the Validator emits a reset-domain-crossing warning.
- Submodule domain relations (`sync_to`) must hold in the parent domains connected via `domain_map` as well. If two submodule domains share a clock or reset port, the parent must supply the same clock/reset to both.
- **Dynamic resets and SPEC priority over the schema**:
  - **When the SPEC requirements conflict with the IR schema or static lint rules, always give the SPEC requirements top priority.**
  - If the SPEC requires a dynamic asynchronous reset value or a compound initialization expression depending on a runtime signal (e.g. `except_prefix`), write the dynamic ternary expression (`(except_prefix ? 30'h3c00_003f : 30'h0000_003f)`) directly in the signal's `reset` field, or implement the SPEC behavior as-is in the sequential block.
  - The V3 static checker evaluates reset expressions in a `wire` context, so dynamic ternary expressions are accepted.
  - Do not arbitrarily reduce a SPEC requirement to a constant, or issue `request_interface_change`, because of schema or lint constraints.

## blocks

| kind | Fields | Rules |
| --- | --- | --- |
| `comb` | `reads`, `writes`, `body` | Blocking (`=`) only. For each signal in `writes`, put an unconditional default assignment at the top of the body (no latches) |
| `seq` | `domain`, `reads`, `writes`, `body` | Non-blocking (`<=`) only. Do not write the clock, sensitivity list or reset branch. The Emitter wraps `always_ff` and the reset branch, taking reset values from the signal declarations' `reset`. All `writes` of one block must either all have a reset or all have none |
| `fsm` | `domain`, `state_type` (enum), `state_name`, `reset_state`, `reads`, `transitions` | A transition is `{"id", "from", "to", "cond"}`. Transitions from the same state are prioritized in array order; if none matches, the current state is held. Outputs are made by `comb`/`seq` blocks reading `<state_name>_q` |
| `cdc_sync` | `src`, `src_domain`, `dst`, `dst_domain`, `style` | The way to read a value from another clock group. `style`: `2ff` for 1-bit level signals, `gray` for multi-bit gray-coded values, `pulse` to move a 1-cycle pulse on the sending side to a 1-cycle pulse on the receiving side (pulse spacing at least 3 periods of the slower clock; requires `src_domain`). `dst` is a wire and is 0 during reset |
| `cdc_fifo` | `src_domain`, `dst_domain`, `depth` (power of two, 2 to 256), `src: {valid, ready, data}`, `dst: {valid, ready, data}` | An asynchronous FIFO passing multi-bit values to another clock group via valid/ready. `src.valid`/`src.data` are sending-side signals, `dst.ready` is a receiving-side signal, and `src.ready`/`dst.valid`/`dst.data` are wires driven by the cell. The width comes from the `data` type. Depth 2 serves as a handshake synchronizer |
| `memory` | `name`, `word_type`, `depth`, `impl: "inferred"`, `ports`, optional `init` (value of every word at start, only if the SPEC states one) | Array `name[addr]`. Only a `seq` in the write port's domain writes it, and a `seq` in the read port's domain reads it (registered read), or a `comb` reads it (asynchronous read; the result belongs to the read port's domain) |
| `tristate` | `pad`, `o`, `oe`, `i`, `domain`, `style` | Drives the inout port `pad` of a `top` or `block_top`. `push_pull` is `pad = oe ? o : z`, `open_drain` is `pad = oe ? 0 : z` (no `o`; 1 comes from an external pull-up). `i` is a wire receiving the pad value and is treated as a signal of `domain`. `oe` is 1 bit or the same width as `pad` (per bit). An inout port is handled only by this one block and is never read or written in fragments. Submodules use `<name>_o`, `<name>_oe` (outputs) and `<name>_i` (input) ports instead of inout |

A `wire` signal may be an unpacked array: `{"name", "kind": "wire", "type": "logic [7:0]", "array": 2}` declares `logic [7:0] name [2];`. Use it when the SPEC
states an array that combinational logic drives (a packed `logic [1:0][7:0]` is a different shape to a testbench that indexes it). A `comb` that drives it
assigns every element. State held across cycles is a `memory` block.

## functions (function)

Helper functions used only inside the module. `{"name", "kind": "function", "ret", "args": [{"name", "dir": "input", "type"}], "vars": [{"name", "type"}], "body"}`.

- **Do not use tasks** (synthesizable RTL rule, Validator V4 error). Computations with multiple outputs are written out in a `comb` block or split into several functions.
- The Emitter emits `function automatic <ret> name(input ...);` and declares `vars` before the body.
- The body reads and writes only arguments, `vars`, constants (parameters, enum members), and functions defined earlier in the array. Pass module signals as arguments. Assignments are blocking (`=`) only, and timing controls (`@`, `#`, `wait`) are not allowed. No recursion.
- A function takes only input arguments and returns a value with `return e;`. Call it as an expression from any fragment (`comb`, `seq`, `fsm` transition conditions, `assertions`).
- Do not list function names in `reads`. Argument and local variable names must not collide with other names in the module.

## assertions (SVA)

State properties the design must satisfy and assumptions about its inputs. `{"id", "kind": "assert" | "assume" | "cover", "domain", "reads", "expr", "reset_disable" (optional, default true), "req" (optional, list of requirement IDs)}`.

- `expr` is an SVA property expression (SV regardless of the module's `lang`). Examples: `s_valid && !s_ready |=> s_valid && $stable(s_data)`, `cnt <= MAX`, `$rose(done) |-> !busy`. The Emitter wraps the clock (the domain's edge) and `disable iff` (disabled while the domain reset is asserted).
- List every signal the expression reads in `reads`. Read only signals from the same clock group. Assignments and task calls are not allowed; functions may be called.
- `assert` is a property the RTL must hold. If it fails in simulation, that test fails and Repair receives it (node `assertions/<id>`). `assume` is an assumption about inputs; if it fails, the test input is considered to have violated the assumption. Do not write assumes that block inputs the SPEC allows. `cover` is a situation that must occur.
- They are excluded from synthesis (`` `ifndef SYNTHESIS ``).

## Common mistakes

- List every signal the body reads in `reads`, including signals written earlier in the same block and read again. List exactly the signals actually written in `writes`.
- Each signal is written by exactly one block. The same goes for output ports.
- Match widths. Implicit extension and truncation are errors. Be explicit, as in `4'(X + 1)`, `8'd1`, `x[7:0]`. Cast when comparing with or adding a parameter (int, 32 bits) too.
- Do not use temporary variables inside a `seq` block. Move them to wires in a `comb` block.
- `generate` is not allowed. Unroll with a `for` loop in a `comb` block. Move repeated computations into `functions`.
- Do not use non-synthesizable system functions or system tasks (PLI, DPI, `$display`, `$random`, `$time`, `$finish`, etc.) in fragments or functions (V4 error). Use only the constant functions `$clog2`, `$bits`, `$signed`, `$unsigned`, `$countones`, `$onehot`, `$onehot0`, `$size`, `$high`, `$low`, `$left`, `$right`. Write simulation checks as `assertions` (SVA).
- Asynchronous inputs (port `domain` is null) are read only as the `src` of a `cdc_sync`, or by one of the hand-written crossings below.
- Hand-written crossings allowed in `seq` blocks (use them when the SPEC or the original design is written this way; otherwise prefer the cells):
  - Two-flop synchronizer (1 bit, source is a register or an input port): `q1 <= src;` and `q2 <= q1;`, both unconditional, `q1` read nowhere else. No concatenation form.
  - Gray-coded pointer: the same two statements on a multi-bit gray-coded register, plus `"crossing": [{"signal": "<src>", "method": "gray"}]` on the block that reads `src`.
  - Enable-qualified data: every read of `src` is inside `if (<en> ...) begin ... end` (true branch), `<en>` being the output of a two-flop synchronizer or of a `cdc_sync`, plus `"crossing": [{"signal": "<src>", "method": "qualified", "enable": "<en>"}]` on the block.
  Anything else (direct use, combinational mixing, one stage, logic between stages) is rejected.
  - Stated by the original: only when a sentence of the original specification itself asks for the unsynchronized structure (e.g. flags that compare the two pointers directly with no synchronizer, or an output that selects between clocks), put `"crossing": [{"signal": "<signal or clock port>", "method": "stated", "quote": "<that sentence, copied verbatim>"}]` on every block (comb or seq) that reads or mixes it. It is the only way a comb block may read a clock port. Never use it to silence a check the original does not call for. If the original says data is written to a memory on the edge of a signal other than the clock, declare a domain whose `clock` is that signal and write the memory in a seq block of that domain with this mark; do not replace the edge with sampling by the main clock.
- The `dst` of a `cdc_sync` is 0 while the receiving domain is in reset or has just left it, and the sending-side value appears more than 2 clocks late. So define cross-domain status flags so that 0 is the safe meaning. Example: send "peer is ready" (1 = proceed) instead of "peer is in reset" (1 = stop), so that a not-yet-synchronized 0 reads as "stop" (P8a async_fifo: the initial 0 of an in-reset flag was read as "peer is awake", and the frame was dropped after receiving the first bit).
- **PISO (parallel-in serial-out) shift register slice offset:**
  - When serially outputting a $W$-bit value `tmp[W-1:0]` MSB first (`MSB to LSB`) over a counter $k \in [0, W-1]$:
    - The slice expression must be `tmp[(W-1) - k]` (e.g. for 8 bits, `tmp[3'd7 - bit_cnt]`).
    - An offset mistake such as `tmp[(W-2) - k]` (e.g. `tmp[6 - bit_cnt]`) sends $tmp[6]$ on the first clock and a wrong bit on the 8th clock, a serious offset bug.
    - When outputting LSB first (`LSB to MSB`), use `tmp[k]`.
- **Natural wrap-around of N-bit counters (modulo):**
  - Unless a "sticky/saturation latch" (stop after reaching the maximum) is explicitly required, an N-bit counter (`cnt[N-1:0]`) must wrap naturally to $0$ on the clock after $2^N-1$ (`cnt <= cnt + 1`). Do not arbitrarily add an `overflowed` register that permanently forces the output to 0 or a constant.
- **Default fall-through for unimplemented/disabled branches:**
  - Opcodes disabled by an undefined macro (`ifndef`) etc. must not be handled with an arbitrary operand pass-through (`result = a`); let them fall through to the architectural default branch the original specification defines (e.g. `default: result = a & b;`).

## Fine timing patterns (edge detection, pulses, latency)

- **Synchronous edge detection (1-cycle registered pulse)**:
  - SystemVerilog (`seq` block):
    ```systemverilog
    r_in_prev <= i_signal;
    o_pos_edge <= i_signal && !r_in_prev;
    o_neg_edge <= !i_signal && r_in_prev;
    ```
  - Python fragment (`lang: py`, `seq` block):
    ```python
    r_in_prev = i_signal
    o_pos_edge = i_signal and not r_in_prev
    o_neg_edge = not i_signal and r_in_prev
    ```
  - On the rising clock edge where the input transition is first sampled, `o_pos_edge` is registered as 1 and held for exactly 1 cycle until the next clock edge.
  - Unless the input is asynchronous and requires CDC synchronization (`2ff`), do not add an unnecessary 2-stage shift register (`d1 <= in; d2 <= d1;`) to signals inside a single clock domain, which makes the output 1 cycle late.

## Python fragments (`"lang": "py"`)

Write body and cond in Python syntax. It is not executed Python but a cycle-level description that the tool translates to SV. The structure (signals, block kinds, domains, reset values) is the same as for SV fragments.

- Assignments in a `comb` body become blocking, and in a `seq` body non-blocking. A value assigned inside `seq` is visible from the next clock.
- The tool computes and fills `reads` and `writes`. You need not write them.
- Even if an original parameter or signal name is a Python reserved word (`del`, `is`, `from`, `class`, `lambda`, etc.), use the original name as-is (`logic [del-1:0]`, `del - 1`). The tool handles it, so do not rename.
- Statements: `x = e`, `x[i] = e`, `x[hi:lo] = e`, `x += e` (+ - & | ^ << >>), `if/elif/else`, `for i in range(N)`, `pass`.
- Expressions: `+ - * & | ^ ~ << >>`, a single comparison (`a == b`, no chained comparisons), `and or not`, `a if c else b`, `x[i]`, `x[hi:lo]` (both ends inclusive, as in SV).
- Memory (`name` of a `memory` block): read and write one word at a time with `mem[addr]`. Writes only in `seq` (`if wr_en:` / `    mem[wr_addr] = wr_word`). To use part of a word, take the word into a signal and then select.
- Helper functions: `cat(a, b)` (concatenation), `rep(n, x)` (replication), `u(w, v)` (width-w constant), `any_bits(x)`, `all_bits(x)`, `parity(x)`.
- The module's `functions` are also written in Python: the body uses the same statements (all blocking), and a function ends with `return e`. Call a function in an expression as `f(a, b)`. Arguments are passed positionally only.
- Widths: the tool computes them by SV rules and writes extension and truncation as casts. Results wider than the assignment target are truncated. Integer literals take the width of the other operands of the expression (`cnt == 0`, `cnt + 1`). Constants inside a concatenation give their width, as in `u(4, 9)`.
- Not allowed: `def` (functions go in the IR's `functions`), lists, strings, `while`, division, chained comparisons, signed values, struct types.
- Example: `if state_q == HEADER and s_valid:` / `    byte_cnt = s_data` / `elif state_q == PAYLOAD and s_valid:` / `    byte_cnt = byte_cnt - 1`
- You can run the design model without RTL: `python3 tools/pl.py pysim <ir.json> --cycles 20` (or `--stim stim.json`).
- "Python fragment line N" in a check error refers to line N of that fragment.

## Unused input ports (preserving L1 and avoiding UNUSEDSIGNAL warnings)

If an input port is declared in the SPEC L1 but not used internally (e.g. a legacy interface of the original chip, an unused prefetch control port), Verilator may emit a `%Warning-UNUSEDSIGNAL` lint warning.
- **Do not delete L1 ports**: deleting a port fails the frozen L1 interface check and the external testbench connection. Never delete ports arbitrarily.
- **Use a dummy sink signal**:
  - Declare an internal wire `unused_sink` (logic) in `signals`, and in a `comb` block assign the XOR reduction (`^`) of the unused signal's bits to `unused_sink`.
  - SystemVerilog fragment:
    ```systemverilog
    unused_sink = ^unused_input_port;
    ```
  - Python fragment (`lang: py`):
    ```python
    unused_sink = parity(unused_input_port)   # or, for a single bit: unused_sink = unused_input_port
    ```
  - This fully clears the Verilator lint warning while preserving the L1 interface 100%.

## Checks

Fix until `python3 tools/pl.py validate <ir.json> --l1 l1.json` gives `"ok": true`. This tool checks the schema, references, expressions (pyslang), fragment reads/writes, drivers, latches and loops, resets, domains, FSMs, and the frozen L1. You can view the SystemVerilog to be emitted with `python3 tools/pl.py emit <ir.json>`.
