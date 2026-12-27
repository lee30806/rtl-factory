"""BENCHMARK_PLAN B0/B1 unit and integration tests:
1. original axis_adapter header + description → to_spec.py L1 extraction and 10-section spec.md generation and verification (reference RTL isolation checked)
2. unattended approval loop (auto_decide): expected value fix approval (expectation_change) and Repair conflict (first time architect restructure, then designate repair module)
3. RTLLM 2.0 pulse_detect pilot example: header extraction → SPEC generation → pipeline (c0 SV, c1 Python) → iverilog external TB grading and Yosys PPA aggregation
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.bench.adapters.rtllm import load_rtllm_dir, materialize_builtin_pilot  # noqa: E402
from experiments.bench.common.metrics import write_summary  # noqa: E402
from experiments.bench.common.runner import auto_decide, evaluate_ppa, evaluate_rtl, run_bench_item  # noqa: E402
from experiments.bench.common.schema import BenchItem, EvalSpec  # noqa: E402
from experiments.bench.common.to_spec import extract_header_l1, generate_spec, make_bench_spec_task  # noqa: E402
from pipeline.agents.roles import Roles  # noqa: E402
from pipeline.agents.runner import AgentConfig  # noqa: E402
from pipeline.importer.spec_tables import comparable, roundtrip_diff  # noqa: E402
from pipeline.spec.l1 import block_top_l1  # noqa: E402
from pipeline.spec.parse import load as load_spec  # noqa: E402

G = ROOT / "tests" / "golden" / "axis_adapter"
FAKE = str(ROOT / "tests" / "fake_agent.py")


def _fake_roles(tmp_path: Path, files: dict[str, dict[str, str]]) -> Roles:
    env = {"FAKE_MODE": "roles", "FAKE_FILES": json.dumps(files), "FAKE_LOG": str(tmp_path / "calls.log")}
    cfg = AgentConfig("fake", "Test", "fake", [sys.executable, FAKE], "m", env=env, timeout_s=120)
    agents = {r: cfg for r in ("architect", "author", "verifier", "repair", "arbiter", "spec_writer")}
    roles = Roles(agents, {"author": 2, "verifier": 2}, {"repair_per_candidate": 2, "agent_retries": 0, "budget_agent_runs": 50})
    roles.author_langs = ("sv", "py")
    return roles


def test_b0_axis_adapter_header_to_spec_and_isolation(tmp_path: Path):
    """B0 completion criterion 2: given only the original header and description of axis_adapter, to_spec.py makes a valid 10-section spec.md that passes spec.check.
    Also confirm reference_rtl is not exposed to the SpecWriter work directory even if present."""
    golden_cfg = json.loads((G / "golden.json").read_text(encoding="utf-8"))
    params = {k: str(v) for k, v in golden_cfg["upstream_params"]["axis_adapter"].items()}
    upstream_v = G / "upstream" / "rtl" / "axis_adapter.v"
    prompt_text = (G / "spec.md").read_text(encoding="utf-8") + "\nClock: posedge clk, synchronous active-high reset rst."

    item = BenchItem(
        benchmark="rtllm",
        id="axis_adapter",
        category="sequential",
        top="axis_adapter",
        prompt_text=prompt_text,
        header_sv=str(upstream_v),
        params=params,
        reference_rtl=[str(upstream_v)],
    )

    top_l1, tables, notes = extract_header_l1(item, tmp_path / "l1")
    golden_spec_l1, _ = block_top_l1(load_spec(G / "block_spec.md"))
    assert roundtrip_diff(top_l1, golden_spec_l1) == []
    assert comparable(top_l1) == comparable(golden_spec_l1)

    # reference RTL isolation check: reference_rtl or implementation body does not enter Task inputs
    hdr_text = (tmp_path / "l1" / "header.sv").read_text(encoding="utf-8")
    assert "always" not in hdr_text
    task = make_bench_spec_task(item, tables, hdr_text, notes)
    assert all("upstream" not in k and "source/" not in k for k in task.inputs)

    files = {"SpecWriter": {"out/spec.md": f"@{G / 'block_spec.md'}"}}
    spec_path, errs, res = generate_spec(item, tmp_path / "spec_out", _fake_roles(tmp_path, files), isolate=False)
    assert res.ok and not errs and spec_path is not None and spec_path.exists()


def test_b0_auto_decide_expectation_and_conflict(tmp_path: Path):
    """B0 completion criterion 1 (unattended approval policy):
    - expectation_change: auto approve (approved) up to max_auto_approves, reject (rejected) beyond
    - repair_conflict: first conflict is an architect restructure; after the restructure limit, designate repair to the module with the most Repair budget left"""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    spec_file = G / "block_spec.md"

    # 1) expectation_change twice (with max_auto_approves=1, the first is approved and the second rejected)
    state = {
        "spec": str(spec_file),
        "status": "waiting_approval",
        "pending": [
            {"id": "E1", "kind": "expectation_change", "c": 0, "mods": ["m_core"], "verifier": 0, "reqs": ["ADP-01"]},
            {"id": "E2", "kind": "expectation_change", "c": 0, "mods": ["m_core"], "verifier": 1, "reqs": ["ADP-02"]},
        ],
    }
    (run_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    decs = auto_decide(run_dir, max_auto_approves=1, max_arch_revisions=1)
    assert [(d["id"], d["decision"], d["by"]) for d in decs] == [
        ("E1", "approved", "bench_auto"),
        ("E2", "rejected", "bench_auto"),
    ]

    # 2) first repair_conflict → architect restructure
    state["pending"].append(
        {
            "id": "E3",
            "kind": "repair_conflict",
            "group": "m_a+m_b",
            "c": 0,
            "mods": ["m_a", "m_b"],
            "remaining": {"m_a": 1, "m_b": 2},
            "claims": [],
        }
    )
    (run_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    decs2 = auto_decide(run_dir, max_auto_approves=1, max_arch_revisions=1)
    assert [(d["id"], d["decision"]) for d in decs2] == [("E3", "architect")]

    # 3) second repair_conflict (architect limit reached) → designate repair to m_b with the larger remaining (2 > 1)
    state["pending"].append(
        {
            "id": "E4",
            "kind": "repair_conflict",
            "group": "m_a+m_b",
            "c": 0,
            "mods": ["m_a", "m_b"],
            "remaining": {"m_a": 1, "m_b": 2},
            "claims": [],
        }
    )
    (run_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    decs3 = auto_decide(run_dir, max_auto_approves=1, max_arch_revisions=1)
    assert [(d["id"], d["decision"], d.get("module")) for d in decs3] == [("E4", "repair", "m_b")]


PULSE_SPEC_MD = """\
# pulse_detect SPEC

## 1. Purpose and scope

`pulse_detect` is a synchronous detector that detects a 1-clock-wide positive pulse (`0 -> 1 -> 0`) on the single-bit serial input `data_in` and reports it on `data_out`.
Out of scope are multi-bit bus inputs and variable-width pulse detection.

## 2. Clock, reset and power

| Domain | Clock port | Frequency | Reset port | Reset polarity | Reset sync | Domain relation | Power domain | isolation | retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sys | clk | 100 MHz | rst_n | low | asynchronous | single domain | none | none | none |

## 3. Interfaces

| Port or bundle | Direction | Type | Protocol tag | Domain |
| --- | --- | --- | --- | --- |
| clk | input | logic | – | sys |
| rst_n | input | logic | – | sys |
| data_in | input | logic | – | sys |
| data_out | output | logic | – | sys |

## 4. Parameters

| Name | Type | Default | Allowed range |
| --- | --- | --- | --- |

## 5. Functional requirements

- PD-01 (required) Sample the input `data_in` at every `clk` rising edge, and when `data_in` of the two previous clocks and the current clock is `0 -> 1 -> 0`, drive `data_out` to 1 right after that third clock edge.
- PD-02 (required) Drive `data_out` to 0 in every cycle where `data_in` is 1 for two or more consecutive clocks (`0 -> 1 -> 1 -> 0`) or the `0 -> 1 -> 0` condition does not hold.
- PD-03 (required) For an overlapping input sequence such as `0 -> 1 -> 0 -> 1 -> 0`, drive `data_out` to 1 in the cycle of the second `0` and of the third `0`.

## 6. Timing and performance

- PD-T01 (required) `data_out` stays 1 for one clock from the `clk` rising edge at which the third value (`0`) of `data_in` is sampled.

## 7. Exceptions and corner cases

- PD-E01 (required) When the asynchronous active-low reset `rst_n` is 0, clear the internal history at once and drive `data_out` to 0.

## 8. Example scenarios

### SC-01 normal: single and overlapping pulse detection

| input (data_in sequence) | expected output (data_out sequence) |
| --- | --- |
| 0, 1, 0, 1, 0 | 0, 0, 1, 0, 1 |

### SC-02 corner: ignoring 1 for two cycles

| input (data_in sequence) | expected output (data_out sequence) |
| --- | --- |
| 0, 1, 1, 0 | 0, 0, 0, 0 |

## 9. Implementation constraints

### Required structure
- Implement as a single clock (`clk`) domain with asynchronous active-low reset (`rst_n`).

### Prohibited
- Do not use external memory or combinational loops.

## 10. Open questions

- none
"""


def _pulse_detect_fake_files(tmp_path: Path) -> dict[str, dict[str, str]]:
    top_ir = {
        "module": "pulse_detect",
        "role": "block_top",
        "params": [],
        "domains": [{"name": "sys", "clock": "clk", "edge": "pos", "freq_mhz": 100.0, "reset": {"port": "rst_n", "active": "low", "async": True}}],
        "ports": [
            {"name": "data_in", "dir": "input", "type": "logic", "domain": "sys"},
            {"name": "data_out", "dir": "output", "type": "logic", "domain": "sys", "kind": "wire"},
        ],
        "instances": [{"name": "u_core", "module": "pulse_detect_core", "params": {}, "domain_map": {"sys": "sys"}}],
        "connections": [
            {"id": "c_in", "from": "self.data_in", "to": "u_core.data_in"},
            {"id": "c_out", "from": "u_core.data_out", "to": "self.data_out"},
        ],
    }
    child_l1 = {
        "module": "pulse_detect_core",
        "role": "module",
        "params": [],
        "domains": [{"name": "sys", "clock": "clk", "edge": "pos", "freq_mhz": 100.0, "reset": {"port": "rst_n", "active": "low", "async": True}}],
        "ports": [
            {"name": "data_in", "dir": "input", "type": "logic", "domain": "sys"},
            {"name": "data_out", "dir": "output", "type": "logic", "domain": "sys", "kind": "reg", "reset": "1'b0"},
        ],
    }
    core_sv = {
        **child_l1,
        "types": [{"name": "state_e", "kind": "enum", "members": ["S_IDLE", "S_ZERO", "S_ONE"]}],
        "signals": [],
        "blocks": [
            {
                "id": "k_fsm",
                "kind": "fsm",
                "domain": "sys",
                "state_type": "state_e",
                "state_name": "state",
                "reset_state": "S_IDLE",
                "reads": ["data_in"],
                "transitions": [
                    {"id": "tr_i0", "from": "S_IDLE", "to": "S_ZERO", "cond": "!data_in"},
                    {"id": "tr_z1", "from": "S_ZERO", "to": "S_ONE", "cond": "data_in"},
                    {"id": "tr_z0", "from": "S_ZERO", "to": "S_ZERO", "cond": "!data_in"},
                    {"id": "tr_o0", "from": "S_ONE", "to": "S_ZERO", "cond": "!data_in"},
                    {"id": "tr_o1", "from": "S_ONE", "to": "S_IDLE", "cond": "data_in"},
                ],
            },
            {
                "id": "k_out",
                "kind": "seq",
                "domain": "sys",
                "reads": ["state_q", "data_in"],
                "writes": ["data_out"],
                "body": "data_out <= (state_q == S_ONE) && !data_in;",
            },
        ],
    }
    core_py = {
        **core_sv,
        "lang": "py",
        "blocks": [
            {
                **core_sv["blocks"][0],
                "transitions": [
                    {"id": "tr_i0", "from": "S_IDLE", "to": "S_ZERO", "cond": "not data_in"},
                    {"id": "tr_z1", "from": "S_ZERO", "to": "S_ONE", "cond": "data_in"},
                    {"id": "tr_z0", "from": "S_ZERO", "to": "S_ZERO", "cond": "not data_in"},
                    {"id": "tr_o0", "from": "S_ONE", "to": "S_ZERO", "cond": "not data_in"},
                    {"id": "tr_o1", "from": "S_ONE", "to": "S_IDLE", "cond": "data_in"},
                ],
            },
            {
                "id": "k_out",
                "kind": "seq",
                "domain": "sys",
                "reads": ["state_q", "data_in"],
                "writes": ["data_out"],
                "body": "data_out = 1 if (state_q == S_ONE and not data_in) else 0",
            },
        ],
    }
    tb_code = """\
import cocotb
from cocotb.triggers import FallingEdge
from pulse_detect_harness import make


class Model:
    streams = set()

    def on_input(self, stream, t):
        return []


def attach_checker(h):
    hist = []

    def check_pulse(s, c):
        if s.get("rst_n") == 0:
            hist.clear()
            return None if s["data_out"] == 0 else "reset: data_out != 0"
        exp = 1 if len(hist) >= 2 and hist[-2:] == [0, 1] and s["data_in"] == 0 else 0
        # the output is registered, so the result of the sequence sampled at the previous clock edge is seen in the next cycle
        hist.append(s["data_in"])
        if len(hist) >= 4:
            exp_reg = 1 if hist[-4:-1] == [0, 1, 0] else 0
            if s["data_out"] != exp_reg:
                return f"cycle {c}: got {s['data_out']}, exp {exp_reg}"
        return None

    h.add_property("pulse_check", "sys", check_pulse, ["PD-01", "PD-02", "PD-03", "PD-T01", "PD-E01"])


@cocotb.test()
async def test_directed_pulse(dut):
    h = make(dut, Model(), name="test_directed_pulse")
    attach_checker(h)
    await h.start()
    for s in [0, 1, 0, 1, 0, 0, 1, 0]:
        await FallingEdge(dut.clk)
        dut.data_in.value = s
    await h.drain()
    h.finish()


@cocotb.test()
async def test_ignore_long_high(dut):
    h = make(dut, Model(), name="test_ignore_long_high")
    attach_checker(h)
    await h.start()
    for s in [0, 1, 1, 0, 1, 1, 1, 0, 1, 0]:
        await FallingEdge(dut.clk)
        dut.data_in.value = s
    await h.drain()
    h.finish()
"""
    tb_file = tmp_path / "test_pulse_detect.py"
    tb_file.write_text(tb_code, encoding="utf-8")
    return {
        "SpecWriter": {"out/spec.md": PULSE_SPEC_MD},
        "Architect": {
            "out/ir/pulse_detect.ir.json": json.dumps(top_ir),
            "out/ir/pulse_detect_core.ir.json": json.dumps(child_l1),
            "out/assumptions.json": json.dumps({"assumptions": [{"text": "built as a single submodule", "affects": []}]}),
        },
        "Author|__c1": {"out/pulse_detect_core.ir.json": json.dumps(core_py)},
        "Author": {"out/pulse_detect_core.ir.json": json.dumps(core_sv)},
        "Verifier": {"out/test_pulse_detect.py": f"@{tb_file}"},
    }


def test_b1_rtllm_pulse_detect_e2e(tmp_path: Path):
    """Load the RTLLM 2.0 pulse_detect pilot problem and verify SPEC conversion → pipeline (SV & Python candidates) → iverilog grading → Yosys PPA."""
    pytest.importorskip("cocotb_tools.runner")
    if not shutil.which("verilator") or not shutil.which("iverilog") or not shutil.which("yosys"):
        pytest.skip("needs verilator/iverilog/yosys")

    pilot_item = materialize_builtin_pilot(tmp_path / "dataset")
    loaded = load_rtllm_dir(tmp_path / "dataset", subset="sequential")
    assert len(loaded) == 1 and loaded[0].id == "pulse_detect" and loaded[0].top == "pulse_detect"

    roles = _fake_roles(tmp_path, _pulse_detect_fake_files(tmp_path))
    res = run_bench_item(pilot_item, tmp_path / "out" / "pulse_detect", roles, isolate=False, auto_approve=True)

    assert res.spec_gate_ok
    assert res.pipeline_status == "pass"
    assert res.bench_pass_chosen
    assert res.bench_pass_any
    assert res.candidates["c0"]["lang"] == "sv" and res.candidates["c0"]["bench_eval"]["ok"]
    assert res.candidates["c1"]["lang"] == "py" and res.candidates["c1"]["bench_eval"]["ok"]
    assert res.ppa_chosen is not None and res.ppa_chosen["synth_ok"] and res.ppa_chosen["comb_loops"] == 0

    summary = write_summary([res], tmp_path / "out")
    assert summary["rates"]["bench_pass_chosen"] == 1.0
    assert (tmp_path / "out" / "summary.md").exists()


# ---------------------------------------------------------------- external TB correction
def _axis_item_and_l1(tmp_path: Path):
    golden_cfg = json.loads((G / "golden.json").read_text(encoding="utf-8"))
    params = {k: str(v) for k, v in golden_cfg["upstream_params"]["axis_adapter"].items()}
    upstream_v = G / "upstream" / "rtl" / "axis_adapter.v"
    item = BenchItem(benchmark="rtllm", id="axis_adapter", category="sequential", top="axis_adapter",
                     prompt_text=(G / "spec.md").read_text(encoding="utf-8") + "\nClock: posedge clk, synchronous active-high reset rst.",
                     header_sv=str(upstream_v), params=params, reference_rtl=[str(upstream_v)])
    top_l1, tables, _ = extract_header_l1(item, tmp_path / "l1")
    return item, top_l1, tables


def _revised_spec(tmp_path: Path, alarm: bool = True) -> Path:
    text = (G / "block_spec.md").read_text(encoding="utf-8")
    text = text.replace("`m_axis_tkeep` is always 1.", "`m_axis_tkeep` is always 1 after reset is released.")
    if alarm:
        text += "- Q-02 [SPEC review alarm] ADP-04 changed on the evidence of the external testbench: the value during reset is not specified. Evidence: testbench.v 40ns\n"
    p = tmp_path / ("spec_alarm.md" if alarm else "spec_noalarm.md")
    p.write_text(text, encoding="utf-8")
    return p


CHANGE = [{"reqs": ["ADP-04"], "before": "`m_axis_tkeep` is always 1.", "after": "`m_axis_tkeep` is always 1 after reset is released.",
           "evidence": "testbench.v 40ns: m_axis_tkeep is compared only after reset is released", "reason": "the SPEC defines the value during reset differently from the external reference"}]


def test_ext_fix_check_requires_change_reasons_and_alarm(tmp_path: Path):
    """A corrected SPEC passes the gate, has changed, and every changed requirement has a reason and a section 10 review alarm."""
    from experiments.bench.common import ext_fix

    _, top_l1, _ = _axis_item_and_l1(tmp_path)
    prev = (G / "block_spec.md").read_text(encoding="utf-8")
    chk = ext_fix.check(top_l1, prev)

    def work(spec: Path, changes) -> Path:
        w = tmp_path / f"w{len(list(tmp_path.glob('w*')))}"
        (w / "out").mkdir(parents=True)
        (w / "out" / "spec.md").write_text(spec.read_text(encoding="utf-8"), encoding="utf-8")
        (w / "out" / "changes.json").write_text(json.dumps(changes, ensure_ascii=False), encoding="utf-8")
        return w

    assert chk(work(_revised_spec(tmp_path), CHANGE)) == []
    assert any("did not change" in e for e in chk(work(G / "block_spec.md", CHANGE)))
    assert any("review alarm" in e for e in chk(work(_revised_spec(tmp_path, alarm=False), CHANGE)))
    assert any("reason" in e for e in chk(work(_revised_spec(tmp_path), [{**CHANGE[0], "reason": ""}])))
    assert any("not in the fixed SPEC" in e for e in chk(work(_revised_spec(tmp_path), [{**CHANGE[0], "reqs": ["ADP-99"]}])))
    assert any("at least one" in e for e in chk(work(_revised_spec(tmp_path), [])))
    # changes outside requirements: scenario and question IDs and section numbers are accepted, unknown IDs rejected
    assert chk(work(_revised_spec(tmp_path), [{**CHANGE[0], "reqs": ["SC-01", "Q-02", "section 2", "section 8 SC-01", "section 10 Q-01"]}])) == []
    assert len(chk(work(_revised_spec(tmp_path), [{**CHANGE[0], "reqs": ["SC-99", "Q-99", "section 11"]}]))) == 3
    w = work(_revised_spec(tmp_path), [{**CHANGE[0], "reqs": ["SC-09"]}])
    md = (w / "out" / "spec.md").read_text(encoding="utf-8")
    (w / "out" / "spec.md").write_text(md.replace("\n## 9.", "\n### SC-09 a title without a kind\n\n## 9."), encoding="utf-8")
    assert chk(w) == []


def test_ext_fix_revise_spec_with_agent_hides_reference_rtl(tmp_path: Path):
    """The SpecWriter receives external TB, candidate RTL and logs and fixes the SPEC. The reference RTL does not enter the work directory."""
    from experiments.bench.common import ext_fix
    from experiments.bench.common.runner import _prepare_iverilog_tb
    from experiments.bench.common.to_spec import with_prompt_appendix

    item, top_l1, tables = _axis_item_and_l1(tmp_path)
    src = tmp_path / "ds"
    src.mkdir()
    (src / "testbench.v").write_text("module tb; endmodule\n", encoding="utf-8")
    (src / "expected.txt").write_text("1\n0\n", encoding="utf-8")
    shutil.copy(item.reference_rtl[0], src / "verified_axis_adapter.v")
    item.eval = EvalSpec(tb_files=[str(src / "testbench.v")])
    item.reference_rtl = [str(src / "verified_axis_adapter.v")]
    tb_dir = ext_fix.tb_bundle(item, tmp_path / "tb", _prepare_iverilog_tb)
    assert sorted(p.name for p in tb_dir.iterdir()) == ["expected.txt", "testbench.v"]

    rtl = tmp_path / "c0.sv"
    rtl.write_text("module axis_adapter; endmodule\n", encoding="utf-8")
    log = tmp_path / "sim.log"
    log.write_text("Failed at 40: m_axis_tkeep=0 (expected 1)\n", encoding="utf-8")
    cands = {"c0": {"rtl": [rtl], "result": {"ok": False, "stage": "sim"}, "logs": [log]}}
    task = ext_fix.make_task(item, "external_fail", G / "block_spec.md", tables, "module axis_adapter; endmodule", tb_dir, cands, {})
    assert "candidates/c0/sim.log" in task.inputs and "tb" in task.inputs
    assert not any("verified" in k or "upstream" in k for k in task.inputs)

    # the original text appendix is not given to the agent. A SPEC equal to the one without the appendix is 'unchanged'
    with_appx = tmp_path / "with_appendix.md"
    with_appx.write_text(with_prompt_appendix((G / "block_spec.md").read_text(encoding="utf-8"), item.prompt_text), encoding="utf-8")
    given = ext_fix.make_task(item, "external_fail", with_appx, tables, "", tb_dir, cands, {}).inputs["spec.md"]
    assert "Appendix A" not in given
    same = {"SpecWriter|from external testbench results": {"out/spec.md": given, "out/changes.json": json.dumps(CHANGE, ensure_ascii=False)}}
    (tmp_path / "f2").mkdir()
    unchanged, _, errs, _ = ext_fix.revise_spec(item, tmp_path / "ext0", "external_fail", with_appx, top_l1, tables, "",
                                                tb_dir, cands, {}, _fake_roles(tmp_path / "f2", same), isolate=False)
    assert unchanged is None and any("did not change" in e for e in errs)

    files = {"SpecWriter|from external testbench results": {"out/spec.md": f"@{_revised_spec(tmp_path)}",
                                         "out/changes.json": json.dumps(CHANGE, ensure_ascii=False)}}
    new, changes, errs, res = ext_fix.revise_spec(item, tmp_path / "ext1", "external_fail", G / "block_spec.md", top_l1, tables,
                                                  "module axis_adapter; endmodule", tb_dir, cands, {}, _fake_roles(tmp_path, files),
                                                  isolate=False)
    assert res.ok and not errs and new is not None
    assert "after reset is released" in new.read_text(encoding="utf-8")
    assert changes == CHANGE and (tmp_path / "ext1" / "changes.json").exists()


def _scored(status: str, chosen_ok: bool, c_ok: list[bool | None]) -> dict:
    cands = {f"c{i}": {"lang": "sv", "pipeline_ok": status == "pass", "repairs": 0, "py_equiv": {},
                       "bench_eval": {"ok": False, "skipped": "no IR generated"} if ok is None else {"ok": ok, "stage": "sim"}, "ppa": None}
             for i, ok in enumerate(c_ok)}
    from experiments.bench.common.runner import select_golden
    rep = {"status": status, "chosen": {"m": 0} if status == "pass" else None, "review": [], "agent_runs": 3,
           "candidates": {f"m/c{i}": {"status": "pass" if ok else "failed"} for i, ok in enumerate(c_ok) if ok is not None}}
    golden = select_golden(rep, cands, chosen_ok)
    return {"rep": rep, "auto_decs": [], "candidates": cands, "eval_root": Path("/nonexistent"),
            "bench_pass_chosen": chosen_ok, "bench_pass_any": chosen_ok or any(c_ok), "ppa_chosen": None,
            "golden": golden, "golden_pass": golden is not None}


def test_ext_fix_trigger():
    from experiments.bench.common.runner import ext_fix_trigger

    item = BenchItem(benchmark="rtllm", id="x", category="sequential", top="x", prompt_text="", header_sv="")
    assert ext_fix_trigger(item, _scored("pass", True, [True, True])) is None
    assert ext_fix_trigger(item, _scored("pass", False, [False, False])) == "external_fail"
    assert ext_fix_trigger(item, _scored("waiting_approval", False, [True, False])) is None   # a passing candidate is chosen as golden, no correction needed
    no_golden = {**_scored("waiting_approval", False, [True, False]), "golden": None, "golden_pass": False}
    assert ext_fix_trigger(item, no_golden) == "internal_mismatch"
    assert ext_fix_trigger(item, _scored("failed", False, [None, None])) is None          # no candidate reached grading: no evidence
    assert ext_fix_trigger(item, _scored("paused_quota", False, [False, None])) is None
    item.eval = EvalSpec(kind="yosys_lec")
    assert ext_fix_trigger(item, _scored("pass", False, [False, False])) is None


def test_ext_fix_trigger_chipverilog_tb_or_counterexample(tmp_path: Path):
    """ChipVerilog gets external correction whether it has a self-checking TB or is equivalence-graded only (counterexample.log is the evidence). Not without a reference."""
    from experiments.bench.common.runner import ext_fix_trigger, has_external_tb, repair_trigger, _grading_defects
    des = tmp_path / "des"
    des.mkdir()
    (des / "x.v").write_text("module x; endmodule\n", encoding="utf-8")
    item = BenchItem("chipverilog", "x", "standalone", "x", "", "", reference_rtl=[str(des / "x.v")], eval=EvalSpec(kind="chipverilog"))
    sc = _scored("failed", False, [False, False])
    assert has_external_tb(item) and ext_fix_trigger(item, sc) == "external_fail"   # equivalence only: the counterexample is the evidence
    no_ref = BenchItem("chipverilog", "y", "standalone", "y", "", "", eval=EvalSpec(kind="chipverilog"))
    assert not has_external_tb(no_ref) and ext_fix_trigger(no_ref, sc) is None
    (des / "x_TB.v").write_text('module tb; initial $display("Error! out is incorrect"); endmodule\n', encoding="utf-8")
    assert has_external_tb(item) and ext_fix_trigger(item, sc) == "external_fail"
    sc["rep"]["review"] = [{"code": "UNDEFINED", "message": "EXC-03 Undefined: special values"}]
    assert repair_trigger(item, sc) == 0
    sc["candidates"]["c0"]["bench_eval"]["stub_modules"] = ["or1200_sb_fifo"]
    assert "or1200_sb_fifo" in _grading_defects(sc)[0] and "grading defect" in _grading_defects(sc)[0]


def test_run_bench_item_ext_fix_keeps_first_result(tmp_path: Path, monkeypatch):
    """After external TB correction the pass@1 fields stay at the first run result; correction results and reasons stay separately in ext_fix and *_final."""
    from experiments.bench.common import runner as rmod

    spec_dir = tmp_path / "out" / "spec"
    spec_dir.mkdir(parents=True)
    shutil.copy(G / "block_spec.md", spec_dir / "spec.md")
    runs = iter([_scored("pass", False, [False, False]), _scored("pass", True, [True, False])])
    calls = []
    monkeypatch.setattr(rmod, "run_and_score", lambda item, run_dir, eval_root, spec, *a, **k: (calls.append((run_dir.name, spec)), next(runs))[1])
    revised = tmp_path / "rev.md"
    revised.write_text("x", encoding="utf-8")
    monkeypatch.setattr(rmod, "_ext_fix_spec", lambda item, rdir, trig, spec, out, scored, roles, iso: (revised, CHANGE, [], 1))

    item = BenchItem(benchmark="rtllm", id="axis_adapter", category="sequential", top="axis_adapter", prompt_text="", header_sv="")
    roles = Roles({}, {"author": 2}, {})
    res = rmod.run_bench_item(item, tmp_path / "out", roles, isolate=False, ext_fix_rounds=2)
    assert [c[0] for c in calls] == ["run", "run"] and calls[1][1] == revised
    assert res.bench_pass_chosen is False and res.bench_pass_any is False          # first result as is
    assert res.bench_pass_chosen_final and res.bench_pass_any_final
    assert len(res.ext_fix) == 1 and res.ext_fix[0]["trigger"] == "external_fail" and res.ext_fix[0]["changes"] == CHANGE
    assert res.agent_runs == 3 + 1 + 3

    s = write_summary([res], tmp_path / "out")
    assert s["counts"]["bench_pass_chosen"] == 0 and s["counts"]["bench_pass_chosen_final"] == 1
    assert "after external TB correction" in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


def test_select_golden_prefers_pipeline_then_external_tb():
    """Golden is the candidate the pipeline chose if it passes the external TB, else a candidate passing the external TB (pipeline pass, fewest Repairs)."""
    from experiments.bench.common.runner import select_golden
    cands = lambda *oks, repairs=(0, 0), pipe=(True, True): {   # noqa: E731
        f"c{i}": {"pipeline_ok": pipe[i], "repairs": repairs[i], "bench_eval": {"ok": ok, "stage": "sim"}} for i, ok in enumerate(oks)}
    rep = {"chosen": {"a": 0, "b": 0}, "candidates": {"a/c0": {}, "b/c0": {}, "a/c1": {}, "b/c1": {}}}
    assert select_golden(rep, cands(True, False), True) == {"chosen": {"a": 0, "b": 0}, "by": "pipeline", "candidate": 0}
    g = select_golden({**rep, "chosen": None}, cands(False, True), False)
    assert g == {"chosen": {"a": 1, "b": 1}, "by": "external_tb", "candidate": 1}
    g = select_golden({**rep, "chosen": None}, cands(True, True, repairs=(2, 1), pipe=(True, True)), False)
    assert g["candidate"] == 1                                       # candidate with fewer Repairs
    g = select_golden({**rep, "chosen": None}, cands(True, True, repairs=(2, 1), pipe=(True, False)), False)
    assert g["candidate"] == 0                                       # pipeline-passing candidate first
    assert select_golden({**rep, "chosen": None}, cands(False, False), False) is None


def test_repair_trigger_needs_spec_gaps_and_candidate():
    from experiments.bench.common.runner import repair_trigger, spec_gaps
    item = BenchItem(benchmark="rtllm", id="x", category="sequential", top="x", prompt_text="", header_sv="")
    sc = _scored("failed", False, [False, False])
    sc["candidates"]["c1"]["pipeline_ok"] = True
    assert repair_trigger(item, sc) is None                          # no undefined behavior: no basis for Repair to fix
    sc["rep"]["review"] = [{"code": "UNDEFINED", "message": "EXC-06 Undefined: value of rdata while rempty=1"},
                           {"code": "ASSUMPTION", "message": "[spec_gap, reset] a winc=1 write while wfull=1 is blocked"},
                           {"code": "ASSUMPTION", "message": "[timing] the Gray pointer is latched one cycle late"}]
    assert spec_gaps(sc) == ["EXC-06 Undefined: value of rdata while rempty=1", "[spec_gap, reset] a winc=1 write while wfull=1 is blocked"]
    assert repair_trigger(item, sc) == 1                             # bring in the candidate that passed the pipeline
    assert repair_trigger(item, _scored("pass", True, [True, False])) is None
    assert repair_trigger(item, {**sc, "rep": {**sc["rep"], "sim_model": True}}) is None
    item.eval = EvalSpec(kind="yosys_lec")
    assert repair_trigger(item, sc) is None


def test_run_bench_item_external_repair_round_then_golden(tmp_path: Path, monkeypatch):
    """With external TB failure + SPEC-undefined behavior, before fixing the SPEC run a round (ext_repair) where Repair looks at the external TB with the same SPEC.
    If a candidate passes the external TB in that round, choose it as golden for a final PASS and run no SPEC correction round."""
    from experiments.bench.common import runner as rmod

    spec_dir = tmp_path / "out" / "spec"
    spec_dir.mkdir(parents=True)
    shutil.copy(G / "block_spec.md", spec_dir / "spec.md")
    first = _scored("failed", False, [False, False])
    first["rep"]["review"] = [{"code": "UNDEFINED", "message": "EXC-06 Undefined: value of rdata while rempty=1"}]
    first["candidates"]["c1"]["pipeline_ok"] = True
    repaired = _scored("failed", False, [True, None])                # only the brought-in c0 runs and passes the external TB; the pipeline verdict is failure
    runs = iter([first, repaired])
    calls = []
    monkeypatch.setattr(rmod, "run_and_score", lambda item, run_dir, eval_root, spec, *a, **k: (calls.append((run_dir.parent.name, k)), next(runs))[1])
    monkeypatch.setattr(rmod, "_ext_fix_spec", lambda *a: (_ for _ in ()).throw(AssertionError("SPEC correction must not run")))

    item = BenchItem(benchmark="rtllm", id="axis_adapter", category="sequential", top="axis_adapter", prompt_text="", header_sv="")
    res = rmod.run_bench_item(item, tmp_path / "out", Roles({}, {"author": 2}, {}), isolate=False, ext_fix_rounds=1)
    assert [c[0] for c in calls] == ["out", "ext_repair"]
    seed = calls[1][1]["seed"]
    assert seed["kind"] == "external_repair" and seed["candidate"] == 1 and seed["parent"].endswith("/out/run") and calls[1][1]["skip_verifier"]
    assert res.bench_pass_chosen is False and res.bench_pass_chosen_final and res.bench_pass_any_final
    assert res.golden == {"chosen": {"m": 0}, "by": "external_tb", "candidate": 0, "round": 0}
    assert len(res.ext_fix) == 1 and res.ext_fix[0]["trigger"] == "external_repair" and res.ext_fix[0]["seed_candidate"] == 1
    assert res.ext_fix[0]["spec_gaps"] == ["EXC-06 Undefined: value of rdata while rempty=1"]
    write_summary([res], tmp_path / "out")
    text = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "1 time(s) (undefined-behavior Repair)" in text and "c0 chosen by external TB PASS" in text


def test_run_bench_item_golden_without_rounds(tmp_path: Path, monkeypatch):
    """Even if the pipeline could not choose in the first run, a candidate passing the external TB is golden and there is no correction round."""
    from experiments.bench.common import runner as rmod
    spec_dir = tmp_path / "out" / "spec"
    spec_dir.mkdir(parents=True)
    shutil.copy(G / "block_spec.md", spec_dir / "spec.md")
    monkeypatch.setattr(rmod, "run_and_score", lambda *a, **k: _scored("failed", False, [False, True]))
    item = BenchItem(benchmark="rtllm", id="axis_adapter", category="sequential", top="axis_adapter", prompt_text="", header_sv="")
    res = rmod.run_bench_item(item, tmp_path / "out", Roles({}, {"author": 2}, {}), isolate=False, ext_fix_rounds=1)
    assert res.ext_fix == [] and res.bench_pass_chosen is False and res.bench_pass_chosen_final
    assert res.golden == {"chosen": {"m": 1}, "by": "external_tb", "candidate": 1, "round": None}


def test_run_spec_gaps_and_external_evidence(tmp_path: Path):
    """Run attaches the UNDEFINED items of the SPEC check and the spec_gap assumptions of the Architect to external TB failure items (so Repair decides by TB expected values)."""
    from pipeline.scheduler.run import Run
    run = Run(tmp_path / "run", _tick_spec(tmp_path), _fake_roles(tmp_path, {}), isolate=False)
    run.state["review"] = [{"code": "UNDEFINED", "message": "EXC-01 Undefined: result of denormal inputs"}, {"code": "ASSUMPTION", "message": "x"}]
    run.state["steps"]["architect"] = {"assumptions": [{"affects": ["spec_gap"], "text": "overflow gives infinity"},
                                                       {"affects": ["timing"], "text": "latency 2"}]}
    assert run.spec_gaps() == ["EXC-01 Undefined: result of denormal inputs", "Architect assumption: [spec_gap] overflow gives infinity"]
    ev = run.external_evidence({"ok": False, "stage": "sim", "diagnosis": "8 of 10 self checks match.", "tb_files": {"tb.v": "..."}, "log_tail": "x"})
    assert ev["spec_gaps"][0].startswith("EXC-01") and ev["external_tb"]["diagnosis"].startswith("8 of 10 self checks")
    assert ev["external_tb"]["tb_files"] == {"tb.v": "..."} and "undefined" in ev["external_tb"]["note"]
    assert "log_tail" not in ev["external_tb"]


def test_seed_modules_takes_candidate_when_parent_chose_none(tmp_path: Path):
    """Even if the parent run did not choose a candidate, bring the module IR of the candidate named by seed["candidate"] in as c0."""
    from pipeline.scheduler.run import Run
    parent = tmp_path / "parent"
    (parent / "modules").mkdir(parents=True)
    tree = {"top": {"module": "tick"}, "children": {"m": {"role": "module"}, "cell": {"role": "external"}}}
    (parent / "state.json").write_text(json.dumps({"steps": {"architect": tree}, "chosen": None}), encoding="utf-8")
    (parent / "modules" / "m__c1.json").write_text(json.dumps({"ir": {"module": "m", "blocks": []}}), encoding="utf-8")
    run = Run(tmp_path / "run", _tick_spec(tmp_path), _fake_roles(tmp_path, {}), isolate=False, external_tb=lambda *a: {"ok": True},
              seed={"parent": str(parent), "kind": "external_repair", "candidate": 1, "failures": {}})
    run.seed_modules(run.parent_state())
    st = run.modules()["m/c0"]
    assert st["from_parent"] == "m/c1" and st["ir"]["module"] == "m" and st["status"] == "running"
    assert run.state["author_count"] == 1


def test_external_tb_files_excludes_reference(tmp_path: Path):
    from experiments.bench.common.runner import external_tb_files
    src = tmp_path / "src"
    src.mkdir()
    (src / "testbench.v").write_text("module tb; endmodule\n", encoding="utf-8")
    (src / "expected.txt").write_text("1\n", encoding="utf-8")
    (src / "ref.v").write_text("module ref; endmodule\n", encoding="utf-8")
    item = BenchItem("rtllm", "x", "sequential", "x", "", "", reference_rtl=[str(src / "ref.v")],
                     eval=EvalSpec(tb_files=[str(src / "testbench.v")]))
    assert external_tb_files(item) == {"expected.txt": "1\n", "testbench.v": "module tb; endmodule\n"}
    des = tmp_path / "des"
    des.mkdir()
    (des / "ref.v").write_text("module ref; endmodule\n", encoding="utf-8")
    tb = 'module ref_tb; initial $display("Error! mismatch"); endmodule\n'
    (des / "ref_TB.v").write_text(tb, encoding="utf-8")
    cv = BenchItem("chipverilog", "y", "standalone", "y", "", "", reference_rtl=[str(des / "ref.v")], eval=EvalSpec(kind="chipverilog"))
    assert external_tb_files(cv) == {"ref_TB.v": tb}
    assert external_tb_files(BenchItem("x", "z", "c", "z", "", "", eval=EvalSpec(kind="yosys_lec"))) == {}


# -- simulation model path --
TICK_L1 = {"module": "tick", "role": "block_top", "params": [{"name": "HALF", "type": "int", "default": "5"}], "domains": [],
           "ports": [{"name": "o", "dir": "output", "type": "logic", "domain": None}]}
TICK_MODEL = "`timescale 1ns/1ps\nmodule tick #(parameter HALF = 5) (output logic o);\n  initial o = 1'b0;\n  always #HALF o <= ~o;\nendmodule\n"
TICK_STUCK = "`timescale 1ns/1ps\nmodule tick #(parameter HALF = 5) (output logic o);\n  initial o = 1'b0;\nendmodule\n"
TICK_TB = """`timescale 1ns/1ps
module tick_tb;
  logic o;
  tick dut(.o(o));
  initial begin
    #2; if (o !== 1'b0) begin $display("TEST FAILED: t=2 o=%b", o); $finish; end
    #5; if (o !== 1'b1) begin $display("TEST FAILED: t=7 o=%b", o); $finish; end
    #5; if (o !== 1'b0) begin $display("TEST FAILED: t=12 o=%b", o); $finish; end
    $display("TEST PASSED"); $finish;
  end
endmodule
"""


def _tick_spec(tmp_path: Path, kind: str = "- Implementation kind: simulation model") -> Path:
    from pipeline.importer import spec_tables
    t = spec_tables.tables_md(TICK_L1)
    p = tmp_path / "tick_spec.md"
    p.write_text(f"""# tick SPEC

## 1. Purpose and scope
An output that toggles over time.

{t}

## 5. Functional requirements
- FR-01 (required) Output `o` is 0 at time 0 and inverts every HALF time units.

## 6. Timing and performance
- TIM-01 (required) The interval between changes of output `o` is HALF time units.

## 7. Exceptions and corner cases
- EXC-01 Undefined: output `o` when HALF is 0

## 8. Example scenarios
### SC-01 normal: toggle
| input (time) | expected output |
| --- | --- |
| 0 | 0 |

### SC-02 corner: second toggle
| input (time) | expected output |
| --- | --- |
| 10 | 0 |

## 9. Implementation constraints
{kind}

## 10. Open questions
- none
""", encoding="utf-8")
    return p


def test_spec_gate_requires_kind_for_block_without_inputs(tmp_path: Path):
    from pipeline.spec import check
    spec = load_spec(_tick_spec(tmp_path, ""))
    assert "NO_INPUT_KIND" in [i["code"] for i in check.run(spec)["issues"]]
    assert not check.is_sim_model(spec)
    spec = load_spec(_tick_spec(tmp_path))
    res = check.run(spec)
    assert res["gate"] == "pass", res["issues"]
    assert check.is_sim_model(spec)
    assert not check.is_sim_model(load_spec(G / "block_spec.md"))
    # a block with only output ports but with a clock domain is a block with inputs
    clocked = {"ports": TICK_L1["ports"], "domains": [{"name": "sys", "clock": "clk"}]}
    assert check.check_impl_kind(load_spec(_tick_spec(tmp_path, "")), clocked) == []


def test_sim_model_gates(tmp_path: Path):
    from pipeline.agents import sim_model as sm
    (tmp_path / "out").mkdir()
    m, tb = tmp_path / "out" / "tick.sv", tmp_path / "out" / "tick_tb.sv"
    m.write_text(TICK_MODEL, encoding="utf-8")
    assert sm.check_model(TICK_L1)(tmp_path) == []
    m.write_text("module tick(output logic x); endmodule\n", encoding="utf-8")
    errs = " ".join(sm.check_model(TICK_L1)(tmp_path))
    assert "port" in errs and "parameter" in errs and "timescale" in errs

    tb.write_text(TICK_TB, encoding="utf-8")
    assert sm.check_tb(TICK_L1)(tmp_path) == []
    # a testbench checking nothing and a testbench that never ends are caught by the fake model
    tb.write_text('`timescale 1ns/1ps\nmodule tick_tb; logic o; tick d(.o(o));\n'
                  'initial begin $display("TEST PASSED"); if (0) $display("TEST FAILED"); $finish; end endmodule\n', encoding="utf-8")
    assert "passes" in " ".join(sm.check_tb(TICK_L1)(tmp_path))
    tb.write_text(TICK_TB.replace("logic o;", "logic o, x;").replace("$display(\"TEST PASSED\"); $finish;", "$display(\"TEST PASSED\");")
                  .replace("#2; if", "#2; forever begin #1 x = 0; end\n    if"), encoding="utf-8")
    sm.SIM_TIMEOUT_S, keep = 2, sm.SIM_TIMEOUT_S
    try:
        assert "timeout" in " ".join(sm.check_tb(TICK_L1)(tmp_path))
    finally:
        sm.SIM_TIMEOUT_S = keep


def test_run_sim_model_path_repairs_and_skips_ir(tmp_path: Path):
    """Run only testbench and behavioral model without Architect or IR, and fix with failure logs."""
    from pipeline.scheduler.run import Run
    from experiments.bench.common.runner import extract_candidate_rtl
    spec = _tick_spec(tmp_path)
    files = {"Verifier|simulation model": {"out/tick_tb.sv": TICK_TB},
             "Author|failures.json": {"out/tick.sv": TICK_MODEL},
             "Author|simulation model": {"out/tick.sv": TICK_STUCK}}
    run_dir = tmp_path / "run"
    rep = Run(run_dir, spec, _fake_roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass" and rep["sim_model"], rep
    assert rep["chosen"] == {"tick": 0}
    assert rep["candidates"]["tick/c0"]["repairs"] == 1 and rep["candidates"]["tick/c1"]["status"] == "pass"
    assert "SIM_MODEL" in {r["code"] for r in rep["review"]}
    assert "architect" not in json.loads((run_dir / "state.json").read_text(encoding="utf-8"))["steps"]
    assert (run_dir / "rtl" / "tick.sv").read_text(encoding="utf-8") == TICK_MODEL
    assert [p.name for p in extract_candidate_rtl(run_dir, 1, tmp_path / "c1")] == ["tick.sv"]


def test_run_sim_model_fails_when_repairs_run_out(tmp_path: Path):
    from pipeline.scheduler.run import Run
    files = {"Verifier|simulation model": {"out/tick_tb.sv": TICK_TB}, "Author|simulation model": {"out/tick.sv": TICK_STUCK}}
    rep = Run(tmp_path / "run", _tick_spec(tmp_path), _fake_roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "failed" and not rep["chosen"]
    assert rep["candidates"]["tick/c0"]["repairs"] == 2 and "TEST FAILED" in rep["candidates"]["tick/c0"]["reason"]


def test_bench_sim_model_scores_without_ppa(tmp_path: Path):
    """Even if the external TB reads values at the output change time, a non-blocking assignment model shows the value before change and passes."""
    from experiments.bench.common.runner import run_and_score
    tb = tmp_path / "ext_tb.v"
    tb.write_text("""module ext_tb;
  wire o; reg res = 0; integer e = 0;
  tick d(.o(o));
  initial begin
    repeat (10) begin #5; e = (res == o) ? e : e + 1; res = res + 1; end
    if (e == 0) $display("Your Design Passed"); else $display("failures %d", e);
    $finish;
  end
endmodule
""", encoding="utf-8")
    item = BenchItem("rtllm", "tick", "combinational", "tick", "p", "module tick(output o); endmodule", eval=EvalSpec(tb_files=[str(tb)]))
    files = {"Verifier|simulation model": {"out/tick_tb.sv": TICK_TB}, "Author|simulation model": {"out/tick.sv": TICK_MODEL}}
    scored = run_and_score(item, tmp_path / "run", tmp_path / "eval", _tick_spec(tmp_path), _fake_roles(tmp_path, files), [], isolate=False)
    assert scored["bench_pass_chosen"] and scored["ppa_chosen"] is None
    assert scored["candidates"]["c0"]["lang"] == "sim_model" and scored["candidates"]["c0"]["ppa"] is None


def test_skip_verifier_sim_model(tmp_path: Path):
    """With skip_verifier=True the simulation model path also calls no Verifier agent and verifies and repairs directly with the external TB."""
    from experiments.bench.common.runner import run_and_score
    tb = tmp_path / "ext_tb.v"
    tb.write_text("""`timescale 1ns/1ps
module ext_tb;
  wire o; reg res = 0; integer e = 0;
  tick d(.o(o));
  initial begin
    repeat (10) begin #5; e = (res == o) ? e : e + 1; res = res + 1; end
    if (e == 0) $display("Your Design Passed"); else $display("failures %d", e);
    $finish;
  end
endmodule
""", encoding="utf-8")
    item = BenchItem("rtllm", "tick", "combinational", "tick", "p", "module tick(output o); endmodule", eval=EvalSpec(tb_files=[str(tb)]))
    # even without Verifier responses, with skip_verifier=True Author + external TB suffice, and if the first attempt fails it is repaired with the external TB log.
    files = {
        "Author|failures.json": {"out/tick.sv": TICK_MODEL},
        "Author|simulation model": {"out/tick.sv": TICK_STUCK},
    }
    scored = run_and_score(item, tmp_path / "run", tmp_path / "eval", _tick_spec(tmp_path), _fake_roles(tmp_path, files), [],
                           isolate=False, skip_verifier=True)
    assert scored["bench_pass_chosen"]
    # 2 Verifier runs are omitted and each of 2 Author candidates runs initial 1 + repair 1 = 4 runs in total
    assert scored["rep"]["agent_runs"] == 4
    calls = (tmp_path / "calls.log").read_text(encoding="utf-8")
    assert "verifier" not in calls.lower()


def test_skip_verifier_rtllm_pulse_detect_e2e(tmp_path: Path):
    """With skip_verifier=True the normal RTL pipeline omits the Verifier agents (v0, v1) and runs the external TB directly at E2."""
    if not shutil.which("verilator") or not shutil.which("iverilog") or not shutil.which("yosys"):
        pytest.skip("needs verilator/iverilog/yosys")

    pilot_item = materialize_builtin_pilot(tmp_path / "dataset")
    fake_files = _pulse_detect_fake_files(tmp_path)
    fake_files.pop("Verifier", None)  # remove the Verifier agent response

    roles = _fake_roles(tmp_path, fake_files)
    res = run_bench_item(pilot_item, tmp_path / "out" / "pulse_detect", roles, isolate=False, auto_approve=True, skip_verifier=True)

    assert res.spec_gate_ok
    assert res.pipeline_status == "pass"
    assert res.bench_pass_chosen
    assert res.bench_pass_any
    # SpecWriter(1) + Architect(1) + Author c0, c1(2) = 4 runs (2 Verifier runs saved from 6)
    assert res.agent_runs == 4
    st = json.loads((tmp_path / "out" / "pulse_detect" / "run" / "state.json").read_text(encoding="utf-8"))
    assert st["steps"]["verifiers"] == ["external_tb"]



def test_strip_to_header_conditional_directives_and_lessons():
    """Conditional directives are not removed as duplicates but paired. A module inside `ifdef is closed and a LESSON left."""
    from experiments.bench.common.to_spec import strip_to_header
    lessons: list[str] = []
    hdr = strip_to_header("`ifdef A\n`endif\n`ifdef B\n`endif\n`define W 8\n`define W 8\nmodule t(input a);\nendmodule\n", "t", lessons)
    assert hdr.count("`ifdef") == hdr.count("`endif") == 2 and hdr.count("`define W 8") == 1
    assert lessons == []
    hdr = strip_to_header("`ifdef USE_T\nmodule t(input a);\nassign x = a;\nendmodule\n`endif\n", "t", lessons)
    assert hdr.rstrip().endswith("endmodule\n`endif")
    assert len(lessons) == 1 and "directive defect" in lessons[0]


def test_reset_traits_follow_prompt_and_record_lesson():
    """If the prompt states synchronous reset, write it as synchronous regardless of `!rst_n` or module name, and leave a LESSON if it disagrees with the name guess."""
    from experiments.bench.common.to_spec import infer_reset_and_clock_traits as traits
    lessons: list[str] = []
    assert traits("Synchronous reset. if (!rst_n) q <= 0;", "clk", "rst_n", lessons=lessons) == ("pos", "low", False)
    assert lessons == []
    assert traits("Synchronous reset: if (!wrstn) clear.", "wclk", "wrstn", top="asyn_fifo", lessons=lessons) == ("pos", "low", False)
    assert len(lessons) == 1 and "conflict" in lessons[0]
    lessons.clear()
    assert traits("dual clock FIFO", "wclk", "wrstn", top="asyn_fifo", lessons=lessons)[2] is True
    assert len(lessons) == 1 and "default" in lessons[0]
    assert traits("always @(posedge clk or negedge rst_n)", "clk", "rst_n")[2] is True


def test_reset_falling_edge_phrase_is_async_and_default_lesson():
    """The prompt's "falling edge of reset signal B (brstn)" is an asynchronous reset (RTLLM synchronizer). Asynchronous + LESSON if not mentioned."""
    from experiments.bench.common.to_spec import infer_reset_and_clock_traits as traits
    assert traits("On the positive edge of clock B (clk_b) or the falling edge of reset signal B (brstn), update.",
                  "clk_b", "brstn")[2] is True
    lessons: list[str] = []
    assert traits("Counts up on every clock.", "clk", "rst_n", lessons=lessons)[2] is True
    assert len(lessons) == 1 and "default" in lessons[0]


def test_header_l1_does_not_read_reference_rtl(tmp_path: Path):
    """Header extraction does not read reference RTL: the same L1 comes out without the reference file (fair cross-engine comparison)."""
    item = BenchItem(benchmark="rtllm", id="t", category="sequential", top="t", header_sv="module t(input clk, input rst_n, input a, output reg y);\nendmodule\n",
                     prompt_text="On the rising edge of clk, y <= a. Synchronous reset when rst_n is low.",
                     reference_rtl=[str(tmp_path / "missing_gold.v")])
    l1, _, _ = extract_header_l1(item, tmp_path / "l1")
    assert l1["domains"][0]["reset"]["async"] is False


def test_dedupe_modules_keeps_first_definition():
    from experiments.bench.adapters.chipverilog import dedupe_modules
    text, dropped = dedupe_modules("module m(input a);\nendmodule\nmodule top(input a);\n  m u(.a(a));\nendmodule\nmodule m (input a);\n  wire x;\nendmodule\n")
    assert dropped == ["m"] and text.count("module m") == 1 and "module top" in text


def test_reset_sync_phrase_variants_are_explicit():
    """An order like "rst (Active-High, Synchronous to `clk`)" also states synchronous (ChipVerilog additional prompt). No false 'default' LESSON."""
    from experiments.bench.common.to_spec import infer_reset_and_clock_traits as traits
    lessons: list[str] = []
    assert traits("- **Reset Signal**: `rst` (Active-High (1 to reset), Synchronous to `clk`).", "clk", "rst", top="fpu_mul", lessons=lessons) == ("pos", "high", False)
    assert lessons == []
    assert traits("The reset is synchronized to the clock.", "clk", "rst_n", lessons=lessons)[2] is False
    assert lessons == []


def test_prompt_param_conflicts_and_stage_depth():
    """Header DEPTH=16 vs body "depth 8" is a conflict LESSON (asyn_fifo). Stage number registers sign_1~sign_20 of a fixed latency design are a depth 20 hint (fpu_mul_pipeline)."""
    from experiments.bench.common.to_spec import prompt_param_conflicts, prompt_stage_depth
    params = [{"name": "DEPTH", "default": 16}, {"name": "WIDTH", "default": 8}]
    out = prompt_param_conflicts("parameter DEPTH = 16, WIDTH = 8. Use 4-bit Gray code as pointer for a FIFO with depth 8.", params)
    assert len(out) == 1 and "DEPTH=16" in out[0] and " 8" in out[0]
    assert prompt_param_conflicts("depth is configurable (DEPTH = 16).", params) == []
    assert prompt_stage_depth("A fixed-latency pipeline. reg sign_1: Stage-1 copy. reg sign_2. reg sign_20: Stage-20 copy. reg rm_1, rm_2, rm_15.") == (20, "stage-numbered registers sign_1 ~ sign_20 in prompt.txt")
    assert prompt_stage_depth("A 3-stage pipeline multiplier.")[0] == 3
    assert prompt_stage_depth("Combinational adder with a_1 and a_2 inputs.") == (None, None)


def test_header_l1_records_param_conflict_and_depth_hint(tmp_path: Path):
    item = BenchItem(benchmark="rtllm", id="t", category="sequential", top="t",
                     header_sv="module t #(parameter int DEPTH = 16) (input clk, input rst_n, input a, output reg y);\nendmodule\n",
                     prompt_text="Synchronous reset when rst_n is low. A fixed-latency pipeline with depth 8 (DEPTH 8): regs s_1, s_2, s_3 and s_4.",
                     reference_rtl=[])
    _, _, notes = extract_header_l1(item, tmp_path / "l1")
    assert len(notes["param_conflicts"]) == 1 and notes["stage_depth_hint"] == 4
    assert any("parameter conflict" in x for x in notes["lessons"]) and any("latency estimate" in x for x in notes["lessons"])


def test_lessons_collect_spec_alarms(tmp_path: Path):
    """The result lessons merge the LESSON of notes.json and the [LESSON] and [SPEC review alarm] lines of SPEC section 10, keeping equal sentences once."""
    from experiments.bench.common.runner import _lessons
    (tmp_path / "spec" / "l1_extract").mkdir(parents=True)
    (tmp_path / "spec" / "l1_extract" / "notes.json").write_text(json.dumps({"lessons": ["reset decision default: x"]}), encoding="utf-8")
    (tmp_path / "spec" / "spec.md").write_text("# t SPEC\n\n## 9. Implementation constraints\n- Q-00 [LESSON] a section 9 line is ignored\n\n## 10. Open questions\n\n- Q-01 [LESSON] reset decision default: x\n"
                                               "- Q-02 [SPEC review alarm] DEPTH=16 and depth 8 disagree\n- Q-03 an ordinary question is not included\n", encoding="utf-8")
    assert _lessons(tmp_path) == ["reset decision default: x", "[SPEC review alarm] DEPTH=16 and depth 8 disagree"]


def test_chipverilog_diagnose_sim():
    from experiments.bench.adapters.chipverilog import diagnose_sim
    log = "\n".join(f"   {220 + 10 * i}000ps Error! out is incorrect aaaa" for i in range(3)) + "\n   250000ps Answer is correct aaaa\n"
    d = diagnose_sim(log)
    assert "1 of 4 self checks match" in d and "same value" in d
    tb = "if (outfp==64'h1111) ...\nif (outfp==64'h2222)\nif (outfp==64'h3333)\nif (outfp==64'h4444)\n"
    lag = "   1ps Error! out is incorrect 0000\n   2ps Error! out is incorrect 1111\n   3ps Error! out is incorrect 2222\n   4ps Error! out is incorrect 3333\n"
    d = diagnose_sim(lag, tb)
    assert "1 check interval(s) late" in d and "longer" in d
    assert diagnose_sim("no checks here") == ""
    # per wrong check: input (TB assignments grouped in check order), expected, actual, so Repair recognizes undefined inputs (special values)
    from experiments.bench.adapters.chipverilog import tb_stimuli
    tb2 = ("rst = 1'b1;\nopa = 64'b0100;\nopb = 64'h0001;\n#10;\nopa = 64'b1111;\nopb = 64'hfff0_0000;\n"
           "if (out==64'h1111) ...\nif (out==64'h2222)\n")
    assert tb_stimuli(tb2) == [{"opa": "4", "opb": "0001"}, {"opa": "f", "opb": "fff00000"}]   # rst is rarer than operands, so dropped
    two = "   1ps Answer is correct 1111\n   2ps Error! out is incorrect 0000\n"
    d = diagnose_sim(two, tb2)
    assert "check 2: input {'opa': 'f', 'opb': 'fff00000'} expected 2222 actual 0000" in d


def test_generate_spec_proceeds_with_warning_when_only_undefined_output_remains(tmp_path: Path):
    """If retries (spec_retries) are used up and only undefined outputs remain, write the SPEC and leave a warning. Other gate errors are failures."""
    from experiments.bench.common.to_spec import generate_spec

    item, _, _ = _axis_item_and_l1(tmp_path)
    base = (G / "block_spec.md").read_text(encoding="utf-8")
    assert "## 8." in base
    undef = base.replace("## 8.", "- EXC-09 Undefined: the value of `m_axis_tdata` when there is no input\n\n## 8.")

    def gen(name: str, spec: str):
        d = tmp_path / name
        d.mkdir()
        (d / "spec.md").write_text(spec, encoding="utf-8")
        roles = _fake_roles(d, {"SpecWriter": {"out/spec.md": f"@{d / 'spec.md'}"}})
        roles.limits["spec_retries"] = 2
        return d / "work", generate_spec(item, d / "work", roles, isolate=False)

    work, (spec, errs, res) = gen("warn", undef)
    assert spec is not None and errs == [] and res.attempts == 3
    assert "EXC-09" in (work / "spec_warnings.txt").read_text(encoding="utf-8")
    _, (spec, errs, _) = gen("fail", undef.replace("## 4.", "## 4x."))
    assert spec is None and errs


def test_header_l1_resolves_nested_macro_widths(tmp_path: Path):
    """A width macro referencing another macro (e203 `E203_DTCM_RAM_AW) leaves no macro name in the port type."""
    inc = tmp_path / "inc"
    inc.mkdir()
    (inc / "d.v").write_text("`define CFG_W 16\n`define RAM_AW (`CFG_W-2)\n`define RAM_AW2 `RAM_AW\n")
    header = '`include "d.v"\nmodule t(input clk, input [`RAM_AW2-1:0] a, output y);\nendmodule\n'
    item = BenchItem(benchmark="realbench", id="t", category="module_level", top="t", header_sv=header,
                     prompt_text="y is the OR of a.", incdirs=[str(inc)])
    l1, _, _ = extract_header_l1(item, tmp_path / "l1")
    a = next(p for p in l1["ports"] if p["name"] == "a")
    assert a["type"].endswith("[13:0]"), a["type"]   # width 16-2 folded to a number


def test_header_l1_does_not_bundle_two_handshake_pairs(tmp_path: Path):
    """With two handshake pairs of the same prefix (e203 nice_o), do not group into one bundle so the test harness is made."""
    from pipeline.ir.model import Module
    from pipeline.tb.gen import harness_config

    header = ("module t(input clk, input rst_n, output o_valid, input o_ready, output o_data,\n"
              "         output o_tag_valid, input o_tag_ready, output o_tag);\nendmodule\n")
    item = BenchItem(benchmark="realbench", id="t", category="module_level", top="t", header_sv=header,
                     prompt_text="On the rising edge of clk the outputs are updated. rst_n is an active-low reset.")
    l1, _, _ = extract_header_l1(item, tmp_path / "l1")
    assert not any(p.get("bundle") == "o" for p in l1["ports"])
    harness_config(Module(l1))
