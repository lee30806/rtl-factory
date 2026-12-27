"""Reset during the test: see that the harness discards the transfers left in the input queue of that domain."""
import cocotb
from cocotb.triggers import ClockCycles
from pkt_parser_harness import make


class Count:
    def __init__(self):
        self.n = 0

    def on_input(self, stream, txn):
        self.n += 1
        return []


@cocotb.test()
async def reset_flushes_inputs(dut):
    m = Count()
    h = make(dut, m, name="reset_flushes_inputs")
    await h.start()
    for i in range(40):
        h.send("s", {"s_data": i}, idle=1)
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)
    dut.rst_n.value = 1
    accepted = m.n
    await h.drain()
    assert 0 < accepted < 40 and m.n == accepted, (accepted, m.n)   # nothing more goes in after reset
    h.send("s", {"s_data": 7})   # what is sent again after releasing reset goes in
    await h.drain()
    assert m.n == accepted + 1
    h.finish()
