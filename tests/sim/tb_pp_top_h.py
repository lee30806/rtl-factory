"""Pad checker of the generated harness (pp_top_harness): if the block (push-pull) drives 1 while the outside device drives 0, a simultaneous drive conflict (T2)."""
import cocotb
from cocotb.triggers import ClockCycles, FallingEdge
from pp_top_harness import make


@cocotb.test()
async def pad_conflict_is_reported(dut):
    h = make(dut, None, name="pad_conflict_is_reported")
    await h.start()
    await FallingEdge(dut.clk)
    dut.pad_pad_o.value = 0
    dut.pad_pad_oe.value = 1          # the block flips pad_oe every cycle while driving pad_o (1, 2, ...)
    await ClockCycles(dut.clk, 6)
    try:
        h.finish()
    except AssertionError as e:
        assert "pad drive contention" in str(e), e
    else:
        raise AssertionError("the contention was not reported")
