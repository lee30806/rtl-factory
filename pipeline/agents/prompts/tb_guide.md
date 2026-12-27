# Testbench Authoring Guide (for Verifier)

The tool builds the harness (clock, reset, bundle drivers and monitors, protocol checkers, scoreboard) from L1. You write the reference model, properties and scenarios. You cannot see the RTL or internal signals; use only the L1 ports.

## Harness

```python
import cocotb
from <module>_harness import make        # file made by tools/pl.py harness. The tool provides it at run time

class Model:
    streams = {"m_axis"}                  # outputs to compare (bundle names or standalone output names). Leave out ones you do not predict, like status outputs, and check them with properties
    def on_input(self, stream, txn):      # called for each transfer on an input bundle. txn is a dict of that bundle's data signal values (excluding valid/ready)
        return [("m_axis", {...}, "REQ-ID")]   # list of expected outputs. (stream, txn[, requirement ID or list of IDs])

@cocotb.test()
async def basic(dut):
    h = make(dut, Model(), name="basic")  # name must differ per test
    h.add_property("name", "<domain>", lambda s, cycle: None if cond else "failure reason", "REQ-ID")   # s: dict of L1 port values (ports of all domains, clocks excluded). fn is a plain function (no async)
    h.cover_protocol("m_axis", "REQ-ID")   # counts that requirement as exercised when the valid/ready rule checker checks this bundle
    h.set_ready("m_axis", [1, 0, 1])       # ready pattern for an output bundle (backpressure). The pattern repeats from the start when it ends
    h.set_ready("m_axis", [0] * 100, then=1)   # block only the first 100 cycles, then keep accepting (holds the then value)
    h.allow_overwrite("m_axis")            # only for bundles where the SPEC says unaccepted values are overwritten: data changes before ready are not T2 violations
    await h.start()                       # start clocks, reset, start sampling
    h.send("s_axis", {"s_axis_tdata": 1, "s_axis_tlast": 0}, idle=0)   # one transfer on an input bundle (specify all data signals)
    await h.drain()                       # wait until all inputs are sent and all expected outputs have arrived
    h.finish()                            # AssertionError if there are mismatches, protocol violations or property violations
```

- `send` takes only input valid_ready bundle names; `set_ready` and `allow_overwrite` take only output valid_ready bundle names. Do not use them
  in blocks without bundles (for standalone ports use the helpers below or `dut.<port>.value`). Passing a nonexistent name makes the tool check return the test.
- Cycle numbers count the first cycle after reset release as 0 (each domain by its own clock). The first transfer queued right after `await h.start()` goes out with valid=1 at cycle N if `idle=N` (cycle 0 if idle=0). For later transfers, idle counts from the cycle after the previous transfer was accepted: if accepted at cycle c, the next transfer goes out at cycle c+1+N.
- Expected and actual outputs are compared in order. Outputs may arrive before they are expected (models that only know the expectation at the end of a frame).
- A 1-bit standalone output becomes one transaction for each cycle it is 1; a multi-bit standalone output becomes one transaction each time its value changes.
- Inputs like reset or pause can be changed directly with `dut.<port>.value = 1`. For clock edges: `from cocotb.triggers import ClockCycles`, `await ClockCycles(dut.<clock>, n)`.
- If reset is asserted during a test, the harness drops the remaining transfers of that domain's input bundles (queued with `h.send` but not yet accepted). Re-queue anything to send after reset with `h.send` after reset is released.
- Property samples are read after the falling edge. With a synchronous reset, the output in the cycle whose sample shows reset=1 is still the pre-reset value; reset values appear from the next cycle's sample.
- Falling-edge domains (L1 domain `edge` is `neg`) are the opposite: the harness changes that domain's inputs and reads samples on the rising edge, and the DUT captures on the falling edge. When changing that domain's inputs directly, do it after `await RisingEdge(dut.<clock>)`.
- An inout port P is handled in the harness via `P_pad_o`, `P_pad_oe` (the value an external device drives and whether it drives) and `P_pad_val` (the pad value). While the external device drives (`P_pad_oe=1`), if the pad value differs from the external device's value, the DUT drove the same pad with a different value, so the harness fails with a contention conflict (T2). On an open-drain bus, when the external device outputs 1, set `P_pad_oe=0` and leave it to the pull-up.
- A clockless combinational block (L1 `domains` empty) is run by the harness in a single domain `comb` with a virtual clock `tb_comb_clk`. All ports are in the `comb`
  domain and there is no reset. There are no input bundles, so `on_input` is never called: set the model's `streams = set()`, and compare outputs
  against inputs in the same sample with `h.add_property(name, "comb", fn, REQ)`. Change inputs with `dut.<port>.value` after `await FallingEdge(dut.tb_comb_clk)`;
  in the same cycle's sample the outputs must already be a function of those inputs. Backpressure and idle rules do not apply.
- Blocks without bundles (standalone ports only) use the harness helpers.
  - If the result has a valid flag (e.g. input `i_en` with data → output `o_en` with result), call `h.flag_input("op", "i_en", ["a", "b"])`
    and `h.flag_output("res", "o_en", ["result"])` before `start()`, and have the model's `on_input("op", txn)` return `("res", {...})`.
    The scoreboard compares in order, so do not fix the cycle if the SPEC does not define the latency. Do not put result ports in `streams`.
  - Feed bit sequences or value sequences of standalone inputs with `h.drive("data_in", [1, 0, 0, 1])`. Called right after `start()`, the first value is
    the cycle-0 value, and the harness applies one per input edge. After all are applied the last value is held, and `h.drain()` waits until the queue is empty.
  - `s["__reset__"]` in a property sample is 1 if that domain's reset is asserted now or was asserted at least once since the previous sample (including an
    asynchronous reset asserted mid-cycle). Properties that remember the previous value to check rules like "previous value + 1" skip the comparison and just re-establish the baseline when this is 1.
- If a failure message contains `[SVA] assertions/<id> ... assume failed`, the test input violated the design's input assumption. Check whether the SPEC allows that input, and if not, fix the input.
- Tests must exercise every SPEC requirement ID at least once, via expected outputs, properties or `cover_protocol`.

## Common mistakes

These are test defects for which a human approved fixing the expected values in past runs. The RTL was correct but the test failed.
- **Checking a count after waiting a fixed number of cycles.** If you send 1100 items and check "received 1026" after `ClockCycles(clk, 300)`, a design that
  accepts one per cycle has about 300 at that point. To wait until a count or state is reached, use `await h.drain()` or a loop until the condition holds (with a
  generous bound) (P11 axis_async_fifo sc03_full).
- **`set_ready` patterns repeat.** `[0] * 40 + [1]` accepts only once every 41 cycles. For "block, then keep accepting" use `then=1` (P8a fill_up).
- **Checking a value defined as "implementation-defined" or as a range against a single value.** Check "about 5 to 9 cycles" as `5 <= lat <= 9`; do not use
  the reference value 7 as the expected value. If it says "implementation-defined (not verified)", do not check it (P11 TR-01).
- **Output in the cycle a synchronous reset is asserted.** The output in the first cycle whose sample shows reset=1 is still the pre-reset value (P8 CRC-E01, P8a COBS-E01).
- **The rest of a frame that was being sent before reset.** Reset drops the remaining transfers of that domain. Outputs after reset come from what was `h.send`-ed after reset
  (P8a async_fifo sc02).
- **Cycle numbers of another domain.** Cycle numbers are counted per domain by its own clock. In a property of one domain, do not treat another domain's cycle number
  as the same time. Example: changing `set_ready` after `ClockCycles(dut.s_clk, 1400)` takes effect on the m side (slower clock) at a cycle
  earlier than 1400. If an m-side property assumes "until m cycle 1400", wait with `ClockCycles(dut.m_clk, ...)` (P11 axis_async_fifo sc03).
- **Comparing with the previous value after a mid-cycle asynchronous reset.** If a test asserts and releases reset mid-cycle, the sample shows reset=0 but the value is the reset value.
  Properties checking "previous value + 1" skip cycles where `s["__reset__"]` is 1.
- **Awaiting ReadOnly twice.** After `await ReadOnly()` you cannot `await ReadOnly()` again before time advances (cocotb runtime
  error). If you read inside a loop, advance time with `await FallingEdge(...)` or `RisingEdge` before reading in the next iteration.
- **Overwriting the first input.** If you set a value, immediately `await FallingEdge`, then set the next value, the first value is overwritten at the edge where the harness
  releases reset and the DUT never receives it. Feed standalone input sequences with `h.drive`.
- **Checking values the SPEC leaves undefined.** Do not create expected values for values the SPEC leaves "undefined", such as the initial value of a register without reset
  or bits not yet filled by input. Check only after the value is defined (e.g. after feeding inputs for the full width), or compare only the defined bits.
- **Fixing a latency the SPEC does not define.** If the latency is not defined, as in "the result is valid when o_en=1", compare only the order with `flag_output`.
  Check in cycles only latencies the SPEC defines.
- **Checking a same-cycle rule with the previous cycle's value.** "valid=0 while paused (ack=1)" is checked with ack and valid from the same sample. Storing the previous sample's ack
  and comparing it with this valid reads the first released cycle as a violation (P11 axis_async_fifo FR-PAUSE-01).
- **When to check edge-detect pulses and registered outputs.** A pulse registered on the rising clock edge and held for 1 cycle is checked right after the rising edge (e.g. at the next falling edge `await FallingEdge(dut.clk)` or just before the next rising edge). Do not check before the pulse occurs at the clock edge or after it has passed.
- **When to call the state transition of a sequential reference model (Check-then-Update violation).** A flip-flop's registered output is held during this cycle right after the clock edge, so do not call `step()` before the sample comparison and compare against the future state (Q_n+1). Always write it in the order "verify the current cycle's output (Check) → update the state for the next cycle (Update)".

### Sequential reference models and property checks (Check-then-Update pattern)

The register (flip-flop) outputs of synchronous sequential logic are updated on the rising clock edge and held for that cycle. Therefore, when comparing the reference model against DUT outputs in property checks (CycleTracker), you must follow the **"Check-then-Update"** order:

```python
# ❌ Forbidden pattern (Update-then-Check): compares against the future state 1 cycle ahead, causing mismatches!
div = s.get("DIVIDER", 0)
exp = self.model.step(div)   # updates state first
if s.get("SD_CLK") != exp:    # ends up comparing the Q_n output with the Q_n+1 expectation
    return "mismatch"

# ✅ Correct pattern (Check-then-Update): verify this cycle's registered output, then update state for the next cycle
div = s.get("DIVIDER", 0)
exp = self.model.sd_clk_o    # 1. Check: verify the registered output valid in this cycle
if s.get("SD_CLK") != exp:
    return f"mismatch: expected {exp}, got {s.get('SD_CLK')}"
self.model.step(div)         # 2. Update: update the reference model state for the next clock edge
```

- **When inputs are sampled**: when the harness changes inputs on the falling edge (`negedge CLK`), the DUT latches them on the next rising edge (`posedge CLK`). The reference model's state transition (`step`) must likewise be computed from the input values valid at that rising edge.

## Scenarios

- Use the example scenarios in SPEC section 8 as directed tests as-is.
- Random tests use `random.Random(<fixed seed>)`.
- Include at least one test with backpressure (`set_ready`) and input gaps (`idle`). (Only for blocks with bundles.)
- Include at least one test that feeds input valid (a bundle's valid or a standalone valid flag) continuously without gaps, including the case where the next input
  arrives in the very cycle the previous result comes out. Tests with gaps between inputs alone cannot catch designs that miss back-to-back inputs.

## Checks

- `python3 tools/pl.py model <test file> l1.json`: runs the model with random inputs without a simulator to check there are no exceptions.
  If there are inputs the SPEC does not allow (undefined), add `Model.legal(self, stream, txn) -> bool` to filter them out.
- There must be no syntax errors (`python3 -m py_compile <file>`).
