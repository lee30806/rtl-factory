"""Original-preserving rules of bench SPECs: original text appendix, ban on undefined outputs, original coverage, named registers, port references in decode tables."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.bench.common.to_spec import (  # noqa: E402
    APPENDIX_HEAD, OUT, bench_spec_check, coverage_errors, named_registers, prompt_coverage, strip_prompt_appendix,
    undefined_output_errors, with_prompt_appendix,
)
from pipeline.spec.check import run as check_run  # noqa: E402
from pipeline.spec.parse import parse  # noqa: E402

HEAD = """# dec SPEC

## 1. Purpose and scope
x

## 2. Clock, reset and power

| Domain | Clock port | Frequency | Reset port | Reset polarity | Reset sync | Domain relation | Power domain | isolation | retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sys | clk | 100 MHz | rst_n | low | asynchronous | – | none | none | none |

## 3. Interfaces

| Port or bundle | Direction | Type | Protocol tag | Domain |
| --- | --- | --- | --- | --- |
| adr | input | logic [1:0] | – | sys |
| dout | output | logic [7:0] | – | sys |
| busy | output | logic | – | sys |

## 4. Parameters

| Name | Type | Default | Allowed range |
| --- | --- | --- | --- |
"""

TAIL = """
## 6. Timing and performance

- TIM-01 (required) `busy` updates at the clk edge after `adr` changes.

## 7. Exceptions and corner cases

- EXC-01 (required) While rst_n=0, `busy` is 0.
{exc}
## 8. Example scenarios

### SC-01 normal: read

| input | expected output |
| --- | --- |
| adr=0 | dout=1 |

### SC-02 corner: reset

| input | expected output |
| --- | --- |
| rst_n=0 | busy=0 |

## 9. Implementation constraints

### Required structure
- none

### Prohibited
- intentional latches

## 10. Open questions

- none
"""

SEC5_TABLE = """
## 5. Functional requirements

- FR-RD-01 (required) The read data selected by `adr` follows the table below.

| condition | output |
| --- | --- |
| adr=0 | dout=8'h01 |
| adr=1 | dout=8'h02 |
| otherwise | dout=0 |
"""

TOP_L1 = {"module": "dec", "ports": [{"name": "adr", "dir": "input", "type": "logic [1:0]"},
                                     {"name": "dout", "dir": "output", "type": "logic [7:0]"},
                                     {"name": "busy", "dir": "output", "type": "logic"}]}


def test_decode_table_cells_count_as_port_references():
    spec = HEAD + SEC5_TABLE + TAIL.format(exc="")
    res = check_run(parse(spec))
    codes = {i["code"] for i in res["issues"] if i["severity"] == "error"}
    assert "OUTPUT_NO_BEHAVIOR" not in codes, res["issues"]
    assert "REQ_MULTI" not in {i["code"] for i in res["issues"]}


def test_appendix_is_not_parsed_and_is_idempotent():
    spec = HEAD + SEC5_TABLE + TAIL.format(exc="")
    prompt = "## 5. Fake section\n- FR-X-99 (required) A fake requirement.\n| a | b |\n| --- | --- |\n| 1 | 2 |\n- Q-77 a fake question\n"
    once = with_prompt_appendix(spec, prompt)
    twice = with_prompt_appendix(once, prompt)
    assert once == twice and once.count(APPENDIX_HEAD) == 1 and prompt.strip() in once
    s = parse(once)
    assert "FR-X-99" not in {r.id for r in s.requirements} and not any(q["id"] == "Q-77" for q in s.questions)
    assert len(s.sections) == 10 and strip_prompt_appendix(once).rstrip() == spec.rstrip()
    # a SPEC with the appendix passes the checker as is
    assert check_run(s)["gate"] == check_run(parse(spec))["gate"]


def test_undefined_output_is_an_error_except_reset_and_initial():
    spec = HEAD + SEC5_TABLE + TAIL.format(
        exc="- EXC-02 Undefined: the value of `dout` when `adr` is 3\n- EXC-03 Undefined: the first value of `busy` before reset\n- EXC-04 Undefined: the width of the internal counter\n")
    errs = undefined_output_errors(spec, TOP_L1)
    assert len(errs) == 1 and "EXC-02" in errs[0] and "dout" in errs[0]


def test_undefined_output_exempts_reset_port_and_quoted_prompt():
    spec = HEAD + SEC5_TABLE + TAIL.format(
        exc='- EXC-02 Undefined: the value of `dout` while only wrstn is 0\n- EXC-03 Undefined: a write while `busy` (original "Writing while busy is undefined")\n'
            '- EXC-04 Undefined: the value of `dout` (original "dout is undefined")\n')
    top = {**TOP_L1, "domains": [{"reset": {"port": "wrstn"}}]}
    errs = undefined_output_errors(spec, top, "Writing while   busy is undefined.")
    assert len(errs) == 1 and "EXC-04" in errs[0]   # a quote not in the original is not an exception


def test_prompt_coverage_and_named_registers():
    prompt = ("sum_2 and exponent_3 feed sign_20; wb_dat_o[7:0] reads prer[15:8] at 0x01; ctr[7] is EN. "
              "The flag 1'b1 is ignored. data_in[31:0] is the input bus. sr[4:2] are reserved. "
              "Signals a_is_zero, b_is_inf, count_ready_0 gate the stages.")
    assert named_registers(prompt) == ["count_ready_0", "exponent_3", "sign_20", "sum_2"]
    spec = "# t SPEC\n- REQ-01 (required) wb_dat_o equals prer[15:8].\n- REQ-02 (required) data_in is an input.\n"
    cov = prompt_coverage(prompt, spec, "t")
    assert "1'b1" not in cov["missing"] and "data_in[31:0]" not in cov["missing"]   # 1-bit literals excluded, full-width notation accepted as the name
    assert {"sum_2", "0x01", "ctr[7]", "sr[4:2]", "a_is_zero"} <= set(cov["missing"]) and cov["ratio"] < 0.8
    assert coverage_errors(prompt, spec, "t") and "PROMPT_COVERAGE" in coverage_errors(prompt, spec, "t")[0]
    assert coverage_errors(prompt, with_prompt_appendix(spec, prompt), "t")   # the appendix does not count as coverage
    assert coverage_errors("short a_b", spec, "t") == []                         # not checked if there are few tokens


def test_bench_spec_check_reports_coverage_once_and_undefined_always(tmp_path: Path):
    prompt = " ".join(f"reg_{i}[7:0] holds field_{i}" for i in range(20))
    spec = HEAD + SEC5_TABLE + TAIL.format(exc="- EXC-02 Undefined: the value of `dout` when `adr` is 3\n")
    (tmp_path / "out").mkdir()
    (tmp_path / OUT).write_text(spec, encoding="utf-8")
    chk = bench_spec_check(TOP_L1, prompt, "dec")
    first = chk(tmp_path)
    second = chk(tmp_path)
    assert any("PROMPT_COVERAGE" in e for e in first) and not any("PROMPT_COVERAGE" in e for e in second)
    assert any("UNDEFINED_OUTPUT" in e for e in first) and any("UNDEFINED_OUTPUT" in e for e in second)


def test_every_spec_reader_gets_the_reading_guide():
    """Every role task that takes spec.md also gets the SPEC reading guide in docs/ as spec_guide.md."""
    from pipeline.agents import arbiter, architect, author, repair, sim_model, verifier
    from pipeline.agents.task import SPEC_GUIDE

    assert SPEC_GUIDE.exists() and "## 10. Open questions" in SPEC_GUIDE.read_text(encoding="utf-8")
    l1 = {"module": "m", "role": "block_top", "params": [], "domains": [], "ports": [{"name": "a", "dir": "input", "type": "logic"},
                                                                                     {"name": "y", "dir": "output", "type": "logic"}]}
    spec = Path("spec.md")
    tasks = [author.make_task("a", l1, spec), architect.make_task("b", l1, spec), verifier.make_task("v", l1, spec),
             repair.make_task("r", {"module": "m"}, spec, {}, []), arbiter.make_task("x", spec, {}, Path("t.py")),
             arbiter.make_r6_task("x6", spec, {}) if hasattr(arbiter, "make_r6_task") else None,
             sim_model.author_task("s", "m", spec, "{}"), sim_model.verifier_task("sv", "m", spec, "{}")]
    for t in filter(None, tasks):
        assert t.inputs.get("spec_guide.md") == SPEC_GUIDE, t.name
        assert "spec_guide.md" in t.text, t.name
