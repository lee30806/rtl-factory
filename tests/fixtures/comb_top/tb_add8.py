"""Verifier test of a combinational Block Top (add8). The harness runs in domain comb of one virtual clock (tb_comb_clk).
Inputs change at the falling edge, and whether the output is a function of the inputs is checked by a property (T4) on samples of the same cycle."""
import random

import cocotb
from cocotb.triggers import FallingEdge
from add8_harness import make


class Model:
    """Outputs are not compared by scoreboard (there is no input bundle). Checked by properties."""
    streams = set()

    def on_input(self, stream, txn):
        return []


def add_ok(s, c):
    want = s["a"] + s["b"] + s["cin"]
    if (s["sum"], s["cout"]) != (want & 0xFF, want >> 8):
        return f'a={s["a"]} b={s["b"]} cin={s["cin"]}: sum={s["sum"]} cout={s["cout"]}, expected {want & 0xFF}, {want >> 8}'
    return None


async def _run(dut, name, vectors):
    h = make(dut, Model(), name=name)
    h.add_property("sum_is_a_plus_b", "comb", add_ok, ["ADD-01", "ADD-T01"])
    await h.start()
    for a, b, cin in vectors:
        await FallingEdge(dut.tb_comb_clk)
        dut.a.value, dut.b.value, dut.cin.value = a, b, cin
    await h.drain(extra=2)
    h.finish()


@cocotb.test()
async def random_vectors(dut):
    rng = random.Random(1)
    await _run(dut, "random_vectors", [(rng.randrange(256), rng.randrange(256), rng.randrange(2)) for _ in range(200)])


@cocotb.test()
async def corners(dut):
    await _run(dut, "corners", [(1, 2, 0), (0x80, 0x80, 1), (0xFF, 0xFF, 1), (0, 0, 0), (0xFF, 0, 1)])
