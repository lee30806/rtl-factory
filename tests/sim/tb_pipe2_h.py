"""Harness helpers of a block without bundles: valid flag stream, input column (drive), __reset__ of property samples."""
import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from pipe2_harness import make


class Model:
    streams = set()   # default comparison of lone outputs off. Results compared only with flag_output

    def on_input(self, stream, txn):
        return [("res", {"sum": txn["a"] + txn["b"]})]


@cocotb.test()
async def flag_streams_ignore_latency(dut):
    """Compare in order, without knowing the latency (2 cycles), that a, b of cycles with i_en 1 come out as sum of cycles with o_en 1."""
    h = make(dut, Model(), name="flag_streams")
    h.flag_input("op", "i_en", ["a", "b"])
    h.flag_output("res", "o_en", ["sum"])
    await h.start()
    h.drive("i_en", [1, 1, 0, 1, 0])
    h.drive("a", [1, 200, 0, 255, 0])
    h.drive("b", [2, 100, 0, 255, 0])
    await h.drain()
    assert h.sb.matched == 3, h.sb.matched
    h.finish()


@cocotb.test()
async def drive_starts_at_cycle_zero(dut):
    """The first value fed right after start() is visible in the sample of cycle 0."""
    h = make(dut, None, name="drive_cycle0")
    seen = {}
    h.add_property("a_seq", "sys", lambda s, c: seen.setdefault(c, s["a"]) and None)
    await h.start()
    h.drive("a", [11, 22, 33])
    await h.drain()
    assert [seen[c] for c in range(4)] == [11, 22, 33, 33], seen
    h.finish()


@cocotb.test()
async def mid_cycle_reset_is_flagged(dut):
    """An asynchronous reset applied and released in the middle of a cycle is also visible as __reset__ of the next sample. The start reset is not included."""
    h = make(dut, None, name="mid_reset")
    flagged = []
    h.add_property("rst", "sys", lambda s, c: flagged.append(c) if s["__reset__"] else None)
    await h.start()
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)
    await Timer(1, unit="ns")   # after the sample, before the next rising edge
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 3)
    assert len(flagged) == 1 and flagged[0] > 0, flagged
    h.finish()


@cocotb.test()
async def api_misuse_errors_are_clear(dut):
    """Handling a lone port with the bundle API or giving an async function as a property raises an error that says how to fix it."""
    h = make(dut, Model(), name="api_errors")
    for call, kind, hint in [(lambda: h.send("op", {"a": 1}), KeyError, "h.drive"),
                             (lambda: h.set_ready("res", [1]), KeyError, "flag_output"),
                             (lambda: h.add_property("p", "nope", lambda s, c: None), ValueError, "sys"),
                             (lambda: h.add_property("p", "sys", _async_prop), TypeError, "async")]:
        try:
            call()
        except kind as e:
            assert hint in str(e), str(e)
        else:
            raise AssertionError(f"{kind.__name__} was not raised")


async def _async_prop(s, c):
    return None
