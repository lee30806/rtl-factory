"""Run a multi-clock Block Top with the generated harness (mc_top_harness) (P10). Checks edge alignment of divided clocks, extra synchronous reset and reset synchronization inside a block."""
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from cocotb.utils import get_sim_time
from mc_top_harness import make


class Model:
    """MC-01: emit received byte + 1 in the same order."""
    streams = {"out"}

    def on_input(self, stream, txn):
        return [("out", {"out_data": (txn["in_data"] + 1) & 0xFF}, "MC-01")]


@cocotb.test()
async def bytes_and_soft_reset(dut):
    h = make(dut, Model(), name="bytes_and_soft_reset")
    h.add_property("ready_low_in_soft_reset", "a",
                   lambda s, c: "in_ready=1 while a_soft_rst=1" if s["a_soft_rst"] == 1 and s["in_ready"] == 1 else None, "MC-03")
    rises = {"a": [], "a2": []}

    async def watch(name, clk):
        for _ in range(40):
            await RisingEdge(clk)
            rises[name].append(get_sim_time("ps"))
    cocotb.start_soon(watch("a", dut.a_clk))
    cocotb.start_soon(watch("a2", dut.a2_clk))
    await h.start()
    rng = random.Random(1)
    h.set_ready("out", [1, 0, 1, 1, 0])
    for _ in range(30):
        h.send("in", {"in_data": rng.randrange(256)}, idle=rng.randint(0, 2))
    await h.drain()
    await FallingEdge(dut.a_clk)
    dut.a_soft_rst.value = 1
    await ClockCycles(dut.a_clk, 4)
    await FallingEdge(dut.a_clk)
    dut.a_soft_rst.value = 0
    for _ in range(10):
        h.send("in", {"in_data": rng.randrange(256)})
    await h.drain()
    # all rising edges of the divided clock (a2 = a / 2) coincide with rising edges of a
    a2 = [x for x in rises["a2"] if x <= rises["a"][-1]]
    assert len(a2) >= 10 and set(a2) <= set(rises["a"]), rises
    assert rises["a2"][1] - rises["a2"][0] == 2 * (rises["a"][1] - rises["a"][0])
    h.finish()
