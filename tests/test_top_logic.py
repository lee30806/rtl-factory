"""A Block Top with instances may hold logic of its own (`has_logic`): the Author writes it next to the submodules and Repair may fix it."""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from pipeline.agents.roles import Roles
from pipeline.agents.runner import AgentConfig
from pipeline.ir.model import Module
from pipeline.patch.apply import apply, edit_role
from pipeline.scheduler.run import Run, authored_children
from pipeline.spec.l1 import block_top_l1
from pipeline.spec.parse import load as load_spec
from pipeline.validator.structure import frozen_scope

ROOT = Path(__file__).resolve().parents[1]
G = ROOT / "tests" / "golden" / "axis_adapter"
INV = {"module": "inv", "role": "module", "params": [], "domains": [{"name": "sys", "clock": "clk", "edge": "pos"}],
       "ports": [{"name": "a", "dir": "input", "type": "logic", "domain": "sys"},
                 {"name": "y", "dir": "output", "type": "logic", "domain": "sys"}]}
INV_BODY = {**INV, "blocks": [{"id": "k_inv", "kind": "comb", "reads": ["a"], "writes": ["y"], "body": "y = ~a;"}]}


def _designs():
    """(Architect's Block Top, the Author's Block Top): the golden design with its input valid taken through an inverter instance."""
    top_l1, _ = block_top_l1(load_spec(G / "block_spec.md"))
    inst = [{"name": "u_inv", "module": "inv", "domain_map": {}}]
    planned = {**top_l1, "has_logic": True, "instances": inst}
    done = json.loads((G / "ir" / "axis_adapter.ir.json").read_text(encoding="utf-8"))
    # the Architect's L1, keeping the reg kind and reset values the Author chose for the output ports
    impl = {s["name"]: {k: s[k] for k in ("kind", "reset") if k in s} for p in done["ports"] for s in p.get("signals", [p])}
    ports = [{**p, "signals": [{**s, **impl[s["name"]]} for s in p["signals"]]} for p in top_l1["ports"]]
    done = {**done, **top_l1, "ports": ports, "params": [*top_l1["params"], *[p for p in done["params"] if p.get("local")]]}
    inst[0]["domain_map"] = {"sys": "sys"}
    done.update(has_logic=True, instances=inst,
                connections=[{"id": "c_a", "from": "self.s_axis_tvalid", "to": "u_inv.a"}, {"id": "c_y", "from": "u_inv.y", "to": "self.tvalid_n"}])
    done["signals"] = [*done["signals"], {"name": "tvalid_n", "kind": "wire", "type": "logic"}]
    for b in done["blocks"]:
        if "s_axis_tvalid" in b.get("reads", []):
            b["reads"] = ["tvalid_n" if r == "s_axis_tvalid" else r for r in b["reads"]]
            b["body"] = re.sub(r"\bs_axis_tvalid\b", "(!tvalid_n)", b["body"])
    return planned, done


def test_a_top_with_logic_is_authored_and_repairable():
    planned, done = _designs()
    assert set(authored_children(planned, {"inv": INV})) == {"inv", "axis_adapter"}
    assert set(authored_children({**planned, "has_logic": False}, {"inv": INV})) == {"inv"}
    assert edit_role("block_top", planned["instances"], True) == "module" and edit_role("block_top", planned["instances"]) == "block_top"
    # the wiring written with the logic is not frozen, the instances are
    assert frozen_scope({"axis_adapter": Module(planned)}) == frozen_scope({"axis_adapter": Module(done)})
    block = next(b for b in done["blocks"] if b["kind"] == "comb")
    assert apply(done, [{"op": "set", "target": f"blocks/{block['id']}", "field": "body", "value": block["body"]}]).ok
    assert not apply(done, [{"op": "remove", "target": "instances/u_inv"}]).ok


@pytest.mark.skipif(not shutil.which("verilator") or not shutil.which("iverilog"), reason="simulators not installed")
def test_the_scheduler_builds_and_repairs_a_top_with_logic(tmp_path: Path):
    planned, done = _designs()
    fix = next(b for b in done["blocks"] if b["kind"] == "comb")
    files = {
        "Architect": {"out/ir/axis_adapter.ir.json": json.dumps(planned), "out/ir/inv.ir.json": json.dumps(INV),
                      "out/assumptions.json": json.dumps({"assumptions": [{"text": "one inverter", "affects": []}]}),
                      "out/contracts.json": json.dumps({"contracts": []})},
        "Author|author__inv": {"out/inv.ir.json": json.dumps(INV_BODY)},
        "Author|author__axis_adapter": {"out/axis_adapter.ir.json": json.dumps(done)},
        "Repair|repair__inv": {"out/patches.json": json.dumps([{"op": "suspect_module", "module": "axis_adapter", "reason": "the fault is in the top"}])},
        "Repair|repair__axis_adapter": {"out/patches.json": json.dumps(
            [{"op": "set", "target": f"blocks/{fix['id']}", "field": "body", "value": fix["body"] + " // repaired"}])},
    }
    env = {"FAKE_MODE": "roles", "FAKE_FILES": json.dumps(files)}
    cfg = AgentConfig("fake", "Test", "fake", [sys.executable, str(ROOT / "tests" / "fake_agent.py")], "m", env=env, timeout_s=120)
    roles = Roles({r: cfg for r in ("architect", "author", "verifier", "repair", "arbiter", "spec_writer")}, {"author": 1, "verifier": 1},
                  {"repair_per_candidate": 1, "agent_retries": 0, "budget_agent_runs": 20})
    graded = []

    def external_tb(sv_files, top, eval_dir):
        graded.append({Path(f).name: Path(f).read_text(encoding="utf-8") for f in sv_files})
        return {"ok": len(graded) > 1, "stage": "sim", "log_tail": "FAIL m_axis_tvalid"}

    sch = Run(tmp_path / "run", G / "block_spec.md", roles, isolate=False, external_tb=external_tb, co_verify=False)
    sch.execute()
    assert graded, json.dumps(sch.state, default=str)[:3000]
    top = graded[-1]["axis_adapter.sv"]
    assert "u_inv" in top and "always_ff" in top
    assert len(graded) >= 2 and "// repaired" in top and "// repaired" not in graded[0]["axis_adapter.sv"]


@pytest.mark.skipif(not shutil.which("verilator") or not shutil.which("iverilog"), reason="simulators not installed")
def test_a_revision_round_starts_from_the_best_code(tmp_path: Path):
    from experiments.bench.common.runner import code_seed
    planned, done = _designs()
    fix = next(b for b in done["blocks"] if b["kind"] == "comb")
    files = {
        "Architect": {"out/ir/axis_adapter.ir.json": json.dumps(planned), "out/ir/inv.ir.json": json.dumps(INV),
                      "out/assumptions.json": json.dumps({"assumptions": [{"text": "one inverter", "affects": []}]}),
                      "out/contracts.json": json.dumps({"contracts": []})},
        "Author|author__inv": {"out/inv.ir.json": json.dumps(INV_BODY)},
        "Author|author__axis_adapter": {"out/axis_adapter.ir.json": json.dumps(done)},
        "Repair|repair__inv": {"out/patches.json": json.dumps([{"op": "suspect_module", "module": "axis_adapter", "reason": "the fault is in the top"}])},
        "Repair|repair__axis_adapter": {"out/patches.json": json.dumps(
            [{"op": "set", "target": f"blocks/{fix['id']}", "field": "body", "value": fix["body"] + " // revised"}])},
    }
    log = tmp_path / "calls.log"
    env = {"FAKE_MODE": "roles", "FAKE_FILES": json.dumps(files), "FAKE_LOG": str(log)}
    cfg = AgentConfig("fake", "Test", "fake", [sys.executable, str(ROOT / "tests" / "fake_agent.py")], "m", env=env, timeout_s=120)
    roles = Roles({r: cfg for r in ("architect", "author", "verifier", "repair", "arbiter", "spec_writer")}, {"author": 1, "verifier": 1},
                  {"repair_per_candidate": 1, "agent_retries": 0, "budget_agent_runs": 20})
    passing = {"on": True}
    tb = lambda sv_files, top, eval_dir: {"ok": passing["on"] or "// revised" in "".join(Path(f).read_text() for f in sv_files), "stage": "sim"}
    old = tmp_path / "old.md"
    old.write_text((G / "block_spec.md").read_text(encoding="utf-8"), encoding="utf-8")
    Run(tmp_path / "base", old, roles, isolate=False, external_tb=tb, co_verify=False).execute()
    new = tmp_path / "new.md"
    new.write_text(old.read_text(encoding="utf-8").replace("ADP-01", "ADP-01 ", 1), encoding="utf-8")
    base = {"candidates": {"c0": {"pipeline_ok": True, "repairs": 0, "bench_eval": {"stage": "sim"}}}}
    seed = code_seed(base, tmp_path / "base", old, new, [{"reqs": ["ADP-01"]}])
    assert seed and seed["candidate"] == 0
    # a revision of section 9 asks for a new design
    other = tmp_path / "other.md"
    other.write_text(old.read_text(encoding="utf-8").replace("\n## 10.", "\nAdd a second stage.\n\n## 10."), encoding="utf-8")
    assert code_seed(base, tmp_path / "base", old, other, []) is None
    log.write_text("")
    passing["on"] = False
    run = Run(tmp_path / "next", new, roles, isolate=False, external_tb=tb, co_verify=False, seed=seed)
    run.execute()
    assert run.state["status"] == "pass", json.dumps(run.state, default=str)[:2000]
    assert set(log.read_text().split()) <= {"Repair|repair__inv", "Repair|repair__axis_adapter"}   # no Architect or Author: the code was kept and repaired
