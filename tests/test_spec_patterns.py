"""The text patterns of the English SPEC checks (each fires and stays quiet), and Korean wording in *input* documents."""
import json
import re
from pathlib import Path

import pytest

from experiments.bench.common import to_spec as ts
from pipeline.agents.architect import spec_latency
from pipeline.spec import check, ko_input
from pipeline.spec.parse import mentions, parse
from pipeline.spec.regmap import _REGWORD

HANGUL = "[\uac00-\ud7a3]"
SYNC = {"domains": [{"name": "sys", "clock": "clk", "reset": {"port": "rst", "active": "high", "async": False}}], "ports": []}
NORESET = {"domains": [{"name": "sys", "clock": "clk"}],
           "ports": [{"name": "full", "dir": "output", "domain": "sys"}]}


def spec_of(body: str, section: int = 5):
    return parse(f"# t SPEC\n\n## {section}. x\n\n{body}\n")


def codes(body: str, ir: dict, section: int = 5) -> set[str]:
    return {i.code for i in check.check_resets(spec_of(body, section), ir)}


@pytest.mark.parametrize("name, text, hit", [
    ("full", "Drive `full` high.", True), ("full", "full=1 when the FIFO has no room.", True),
    ("full", "The full width is used.", False),
    ("full", "`wr_en` is ignored when full and `rd_en` is 0.", False), ("full", "Set `a` and `full` to 0.", True), ("wr_en", "wr_en starts a write.", True), ("wr_en", "wr_enable is unused.", False),
])
def test_port_mention(name, text, hit):
    assert bool(mentions(name).search(text)) is hit


@pytest.mark.parametrize("text, multi", [
    ("Set `q` to 1. Then clear it.", True), ("The count is kept. `count` wraps.", True), ("Data is valid. tkeep is all ones.", True),
    ("Set `a.b` to 1.5 (see Fig. 2).", False), ("Use a strobe, e.g. on reset.", False),
])
def test_one_sentence_per_requirement(text, multi):
    found = {i.code for i in check.check_requirements(spec_of(f"- R-1 (required) {text}"))}
    assert ("REQ_MULTI" in found) is multi


@pytest.mark.parametrize("text, hit", [
    ("- R-1 (required) While `rst`=1, `q` is 0.", True),
    ("- R-1 (required) When rst is 1, clear `q`.", True),
    ("- R-1 (required) While `rst` is asserted, `q` is 0.", True), ("- R-1 (required) While `rst` = 1'b0, `q` counts.", False),
    ("- R-1 (required) From the next cycle after rst=1 is seen, while rst=1, `q` is 0.", False),
])
def test_output_fixed_in_the_cycle_of_a_synchronous_reset(text, hit):
    assert ("RESET_SAME_CYCLE" in codes(text, SYNC)) is hit


@pytest.mark.parametrize("text, hit", [
    ("- R-1 (required) `full` is initially 0.", True),
    ("- R-1 (required) The initial value of `full` is 0.", True),
    ("- R-1 (required) After power-up `full` is 0.", True),
    ("- R-1 (required) `full` is 1 when there is no room.", False),
])
def test_initial_value_in_a_domain_without_reset(text, hit):
    assert ("INIT_NO_RESET" in codes(text, NORESET)) is hit


@pytest.mark.parametrize("line, hit", [
    ("- Implement an asynchronous reset.", True), ("- The reset is applied: use a synchronous reset.", False),
    ("- Do not use a synchronous reset.", True), ("- Do not use an asynchronous reset.", False),
    ("### Prohibited\n- synchronous reset", True), ("<!-- use an asynchronous reset -->", False),
])
def test_reset_synchrony_against_a_synchronous_table(line, hit):
    # the table says synchronous: requiring an asynchronous reset, or forbidding a synchronous one, contradicts it
    assert ("RESET_SYNC_CONFLICT" in codes(line, SYNC, section=9)) is hit


@pytest.mark.parametrize("line, hit", [
    ("- While the asynchronous reset is active, `q` must not change.", False),
    ("- Use a synchronous active-low reset.", True), ("- `rst` is a synchronous, active-high reset.", True),
    ("- Reset: asynchronous assert, synchronous deassert.", False), ("- A synchronous reset is prohibited.", False),
    ("- An asynchronous reset is not allowed.", True), ("- Implement an asynchronous reset.", False),
])
def test_reset_synchrony_against_an_asynchronous_table(line, hit):
    ir = {"domains": [{"name": "sys", "clock": "clk", "reset": {"port": "rst", "active": "high", "async": True}}], "ports": []}
    assert ("RESET_SYNC_CONFLICT" in codes(line, ir, section=9)) is hit


@pytest.mark.parametrize("text, hit", [
    ("`a_rst` and `b_rst` are asserted together for 4 cycles.", False),
    ("`a_rst` and `b_rst` clear the pointers.", True),
])
def test_reset_usage_condition_for_two_clocks(text, hit):
    ir = {"domains": [{"name": n, "clock": f"{n}_clk", "reset": {"port": f"{n}_rst", "active": "high", "async": True}} for n in "ab"],
          "ports": []}
    assert ("MULTI_RESET_USAGE" in codes(f"- R-1 (required) {text}", ir)) is hit


@pytest.mark.parametrize("text, cycles", [
    ("The output follows 3 cycles after the input.", 3), ("The latency is 2 clock cycles.", 2), ("A delay of 4-cycle applies.", 4), ("The output follows two clock cycles after the input.", 2),
    ("`done` is high for one cycle after the last beat.", None), ("`done` pulses for one cycle, 3 cycles after start.", 3),
    ("A 1-cycle pulse appears 2 cycles after `start`.", 2),
    ("Latency is implementation dependent (not verified), about 3 cycles.", None), ("The counter wraps every 8 cycles.", None),
])
def test_fixed_latency_of_section_6(tmp_path, text, cycles):
    p = tmp_path / "spec.md"
    p.write_text(f"## 6. Timing and performance\n\n- T-1 (required) {text}\n", encoding="utf-8")
    assert spec_latency(p) == cycles


@pytest.mark.parametrize("text, regs", [("the CTRL register", ["CTRL"]), ("INT_EN[0] Registers", ["INT_EN"]), ("the APB bus", [])])
def test_register_word(text, regs):
    assert _REGWORD.findall(text) == regs


KO = json.loads((Path(__file__).parent / "fixtures" / "korean_input" / "input.json").read_text(encoding="utf-8"))


def test_korean_input_wording_is_still_read():
    """Prompts and datasheets may be Korean; only what the harness writes is English."""
    assert ts.infer_reset_and_clock_traits(KO["reset_async_low"], "clk", "rst_n") == ("pos", "low", True)
    assert ts.infer_reset_and_clock_traits(KO["reset_sync_high_negedge"], "clk", "rst") == ("neg", "high", False)
    assert ts.prompt_stage_depth(KO["pipeline"])[0] == 3
    assert ts.edge_detection_hint(KO["edge_detect"]) is not None
    assert re.search(ko_input.FIGURE, KO["figure"]) and re.search(ko_input.TABLE, KO["table"])



def test_korean_port_table_adds_the_missing_port():
    """A port table of a Korean original (name, direction and width columns) is read like an English one; the header text stays English."""
    header = "module t (\n    input clk,\n    input rst,\n    input [7:0] d,\n    output [7:0] q\n);\nendmodule\n"
    prompt = KO["port_table"]
    lessons: list[str] = []
    out = ts.add_table_ports(header, header, prompt, "t", lessons)
    assert "output valid" in out and len(lessons) == 1 and not re.search(HANGUL, out + lessons[0])


@pytest.mark.parametrize("line, hit", [
    ("- `rst` is a synchronous, active-high reset.", False), ("- `nReset` is a synchronous reset.", True),
    ("- Use a synchronous active-low reset.", True),
])
def test_reset_synchrony_of_another_reset_input_is_not_this_domains(line, hit):
    ir = {"domains": [{"name": "sys", "clock": "clk", "reset": {"port": "nReset", "active": "low", "async": True}}],
          "ports": [{"name": n, "dir": "input", "domain": "sys"} for n in ("nReset", "rst")]}
    assert ("RESET_SYNC_CONFLICT" in codes(line, ir, section=9)) is hit
