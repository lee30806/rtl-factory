"""Compare the emitted pkt_parser RTL with a SPEC-based reference model cycle by cycle (cocotb)."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

SYNC = 0xA5


class RefModel:
    """SPEC FR-01~05: sync byte → header (length N) → N payload bytes, pkt_valid for 1 cycle in the cycle after the last byte."""

    def __init__(self):
        self.state, self.cnt, self.pkt_valid = "IDLE", 0, 0

    def step(self, valid: int, data: int) -> None:
        nxt_valid = 0
        if self.state == "IDLE":
            if valid and data == SYNC:
                self.state = "HEADER"
        elif self.state == "HEADER":
            if valid:
                self.cnt, self.state = data, "PAYLOAD"
        elif self.state == "PAYLOAD":
            if valid:
                if self.cnt == 1:
                    nxt_valid, self.state = 1, "IDLE"
                self.cnt = (self.cnt - 1) & 0xFF
        self.pkt_valid = nxt_valid


async def run_stream(dut, stream):
    """stream: list of (valid, data). Compare pkt_valid and s_ready of RTL and model every cycle."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.s_valid.value, dut.s_data.value, dut.rst_n.value = 0, 0, 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    model, pulses = RefModel(), 0
    await FallingEdge(dut.clk)
    for cycle, (v, d) in enumerate(stream + [(0, 0)] * 3):
        # change inputs at the falling edge; at the rising edge RTL and model advance one cycle together.
        dut.s_valid.value, dut.s_data.value = v, d
        await RisingEdge(dut.clk)
        model.step(v, d)
        await FallingEdge(dut.clk)
        assert int(dut.s_ready.value) == 1, f"cycle {cycle}: s_ready is always 1 (FR-04)"
        got = int(dut.pkt_valid.value)
        assert got == model.pkt_valid, f"cycle {cycle}: pkt_valid RTL={got} model={model.pkt_valid}"
        pulses += got
    return pulses


def packet(n, gap=0, rng=None):
    out = [(1, SYNC), (1, n)]
    for _ in range(n):
        out += [(0, 0)] * (rng.randint(0, gap) if rng else gap)
        out.append((1, rng.randrange(256) if rng else 0x5A))
    return out


@cocotb.test()
async def single_packet(dut):
    assert await run_stream(dut, packet(3)) == 1


@cocotb.test()
async def noise_then_packets_with_gaps(dut):
    stream = [(1, 0x00), (1, 0x13), (0, SYNC)] + packet(1) + packet(4, gap=2) + [(1, 0x77)]
    assert await run_stream(dut, stream) == 2


@cocotb.test()
async def random_traffic(dut):
    rng = random.Random(1)
    stream = []
    for _ in range(40):
        stream += packet(rng.randint(1, 6), gap=2, rng=rng) if rng.random() < 0.5 else [(rng.randint(0, 1), rng.randrange(256))]
    await run_stream(dut, stream)
