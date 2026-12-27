"""Test attaching a hand-written reference model to the generated harness (pkt_parser_harness). The form of test a Verifier will write.

The Verifier looks only at SPEC and L1 (harness). Internal signal names do not appear in this file.
"""
import random

import cocotb
from pkt_parser_harness import make

SYNC = 0xA5


class Model:
    """SPEC FR-01~03: sync byte → length N → N payload bytes. pkt_valid once when the last byte is received."""

    def __init__(self):
        self.state, self.left = "IDLE", 0

    def on_input(self, stream, txn):
        b = txn["s_data"]
        if self.state == "IDLE":
            if b == SYNC:
                self.state = "HEADER"
        elif self.state == "HEADER":
            self.state, self.left = "PAYLOAD", b
        elif self.state == "PAYLOAD":
            self.left = (self.left - 1) & 0xFF
            if self.left == 0:
                self.state = "IDLE"
                return [("pkt_valid", {"pkt_valid": 1}, "FR-03")]
        return []


def properties(h):
    """T4. FR-04: s_ready is always 1. FR-05: pkt_valid is a one-cycle pulse."""
    last = {"pv": 0}

    def ready_always(s, c):
        return None if s["s_ready"] == 1 else f"s_ready={s['s_ready']}"

    def pulse(s, c):
        bad = last["pv"] == 1 and s["pkt_valid"] == 1
        last["pv"] = s["pkt_valid"]
        return "pkt_valid is 1 for two consecutive cycles" if bad else None

    h.add_property("ready_always", "sys", ready_always, "FR-04")
    h.add_property("pkt_valid_pulse", "sys", pulse, "FR-05")
    # samples also contain the reset port (samples are read from the cycle reset is released, so always inactive in this test)
    h.add_property("reset_in_sample", "sys", lambda s, c: None if s.get("rst_n") == 1 else f"rst_n={s.get('rst_n')}")


def packet(n, rng=None, gap=0):
    out = [(SYNC, 0), (n, 0)]
    for _ in range(n):
        out.append((rng.randrange(256) if rng else 0x5A, rng.randint(0, gap) if rng else gap))
    return out


async def run(dut, name, items):
    h = make(dut, Model(), name=name)
    properties(h)
    await h.start()
    for data, idle in items:
        h.send("s", {"s_data": data}, idle=idle)
    await h.drain()
    h.finish()


@cocotb.test()
async def single_packet(dut):
    await run(dut, "single_packet", packet(3))


@cocotb.test()
async def noise_and_gaps(dut):
    await run(dut, "noise_and_gaps", [(0x00, 0), (0x13, 1)] + packet(1) + packet(4, gap=2) + [(0x77, 0)])


@cocotb.test()
async def properties_only(dut):
    """Test looking only at properties without a reference model. Outputs do not go to the scoreboard."""
    h = make(dut, None, name="properties_only")
    properties(h)
    await h.start()
    for data, idle in packet(2):
        h.send("s", {"s_data": data}, idle=idle)
    await h.drain()
    h.finish()


@cocotb.test()
async def cocotb_seeded_stimulus(dut):
    """The module-level random is fixed by the cocotb seed. The T1 comparison must not mistake it for an initial value difference."""
    items = []
    for _ in range(10):
        items += packet(random.randint(1, 4), random, gap=1)
    await run(dut, "cocotb_seeded_stimulus", items)


@cocotb.test()
async def random_traffic(dut):
    rng = random.Random(7)
    items = []
    for _ in range(30):
        items += packet(rng.randint(1, 6), rng, gap=2) if rng.random() < 0.6 else [(rng.randrange(256), rng.randint(0, 2))]
    await run(dut, "random_traffic", items)
