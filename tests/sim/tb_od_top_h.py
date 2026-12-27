"""Run an inout Block Top (open-drain pad) with the generated harness (od_top_harness) (P11). The harness treats the pad as sda_pad_o/sda_pad_oe (outside device) and
sda_pad_val (pad value)."""
import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly
from od_top_harness import make


@cocotb.test()
async def pad_pullup_and_external_drive(dut):
    h = make(dut, None, name="pad_pullup_and_external_drive")
    await h.start()
    await FallingEdge(dut.clk)
    dut.sda_pad_o.value = 0
    dut.sda_pad_oe.value = 1          # the outside device drives 0
    await ClockCycles(dut.clk, 10)
    await ReadOnly()
    assert int(dut.shift.value) == 0 and int(dut.sda_pad_val.value) == 0
    await FallingEdge(dut.clk)
    dut.sda_pad_oe.value = 0          # the outside device releases: the block does not drive either (shift[3]^shift[0] = 0), so 1 from the pull-up
    await ReadOnly()
    assert int(dut.sda_pad_val.value) == 1
    h.finish()
