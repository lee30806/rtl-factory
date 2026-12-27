"""fn_mod (function/task, SVA) test TB. Only feeds inputs without a harness. The verdict comes from the IR SVA (Verify reads failures from the log).
- within_assumption: b < 8 (keeps design assumption m_b_small)
- breaks_assumption: b chosen from 0~255 (assume fails)"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge


async def _run(dut, bmax: int, seed: int):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.a.value = 0
    dut.b.value = 0
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    rng = random.Random(seed)
    for _ in range(60):
        dut.a.value = rng.randrange(256)
        dut.b.value = rng.randrange(bmax)
        await FallingEdge(dut.clk)


@cocotb.test()
async def within_assumption(dut):
    await _run(dut, 8, 1)


@cocotb.test()
async def breaks_assumption(dut):
    await _run(dut, 256, 2)
