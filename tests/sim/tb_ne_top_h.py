"""Run a block with a falling-edge domain with the generated harness (ne_top_harness).

The rising-edge domain (clk) changes inputs at the falling edge and the falling-edge domain (clk_neg) at the rising edge.
- m_data (clk_neg output) emits received byte ^ 0x5A half a period later (a transaction each time the value changes).
- n_cnt (clk_neg) adds n_in at every falling edge. If samples follow the falling-edge domain cycle, n_cnt(c) = n_cnt(c-1) + n_in(c-1).
"""
import random

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge
from ne_top_harness import make


class Model:
    """NE-01: received byte ^ 0x5A. At the first falling edge after reset it changes once from 0 (reset value) → 0x5A (conversion of held value 0)."""
    streams = {"m_data"}

    def __init__(self):
        self.first = True

    def on_input(self, stream, txn):
        out = [("m_data", {"m_data": 0x5A}, "NE-01")] if self.first else []
        self.first = False
        return out + [("m_data", {"m_data": txn["s_data"] ^ 0x5A}, "NE-01")]


@cocotb.test()
async def neg_edge_domains(dut):
    h = make(dut, Model(), name="neg_edge_domains")
    prev = {}

    def acc(s, c):
        if s["rst_n"] == 0:
            prev.clear()
            return None
        bad = None
        if prev and s["n_cnt"] != (prev["n_cnt"] + prev["n_in"]) & 0xFF:
            bad = f'n_cnt={s["n_cnt"]}, previous cycle n_cnt={prev["n_cnt"]} n_in={prev["n_in"]}'
        prev.update(n_cnt=s["n_cnt"], n_in=s["n_in"])
        return bad
    h.add_property("acc_on_falling_edge", "clk_neg", acc, "NE-02")
    await h.start()
    rng = random.Random(3)

    async def drive_n_in():
        while True:
            await RisingEdge(dut.clk)   # inputs of the falling-edge domain change at the rising edge
            dut.n_in.value = rng.randrange(16)
    async def drive_m_ready():   # m is not a bundle (m_data is in the falling-edge domain), so the test drives ready directly
        pattern = [1, 1, 0, 1, 0, 0, 1]
        for i in range(10**6):
            await FallingEdge(dut.clk)
            dut.m_ready.value = pattern[i % len(pattern)]
    cocotb.start_soon(drive_n_in())
    cocotb.start_soon(drive_m_ready())
    last = 0
    for _ in range(40):
        d = rng.randrange(1, 256)
        while d == last:   # while the same value continues m_data does not change and no transaction occurs
            d = rng.randrange(1, 256)
        last = d
        h.send("s", {"s_data": d}, idle=rng.randint(0, 2))
    await h.drain()
    h.finish()
