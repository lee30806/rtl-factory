"""P4 scheduler: flow from SPEC to integration, resume and usage limit stop with a fake agent (writes per-role answer files)."""
import copy
import json
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("cocotb_tools.runner")
if not shutil.which("verilator"):
    pytest.skip("no verilator", allow_module_level=True)

from pipeline.agents.roles import Roles  # noqa: E402
from pipeline.agents.runner import AgentConfig  # noqa: E402
from pipeline.ir.model import frozen_l1  # noqa: E402
from pipeline.scheduler.run import Run  # noqa: E402
from pipeline.spec.l1 import block_top_l1  # noqa: E402
from pipeline.spec.parse import load  # noqa: E402
from test_pipeline import ROOT  # noqa: E402

G = ROOT / "tests" / "golden" / "axis_adapter"
SPEC = G / "block_spec.md"
FAKE = str(ROOT / "tests" / "fake_agent.py")


def _files(tmp_path, author_ir=None):
    """Architect: one child axis_adapter_core under Block Top (axis_adapter). Author: golden IR. Verifier: hand-written harness TB."""
    top, _ = block_top_l1(load(SPEC))
    golden = json.loads((G / "ir" / "axis_adapter.ir.json").read_text())
    core = copy.deepcopy(golden)
    core["module"] = "axis_adapter_core"
    child_l1 = frozen_l1(core)
    top = {**top, "instances": [{"name": "u_core", "module": "axis_adapter_core",
                                 "params": {p["name"]: p["name"] for p in top["params"]}, "domain_map": {"sys": "sys"}}],
           "connections": [{"id": "c_s", "from": "self.s_axis", "to": "u_core.s_axis"},
                           {"id": "c_m", "from": "u_core.m_axis", "to": "self.m_axis"}]}
    tb = tmp_path / "tb.py"
    tb.write_text((G / "harness" / "tb_axis_adapter_h.py").read_text().replace(
        "class Model:\n", "class Model:\n    def legal(self, s, t):\n        return t['s_axis_tkeep'] in (1, 3, 7, 15)\n\n", 1))
    return {
        "Architect": {"out/ir/axis_adapter.ir.json": json.dumps(top), "out/ir/axis_adapter_core.ir.json": json.dumps(child_l1),
                      "out/assumptions.json": json.dumps({"assumptions": ["the behavior is kept in one submodule (axis_adapter_core)"]})},
        "Author": {"out/axis_adapter_core.ir.json": json.dumps(author_ir or core)},
        "Verifier": {"out/test_axis_adapter.py": f"@{tb}"},
    }


def _roles(tmp_path, files, mode="roles", author_mode=None):
    env = {"FAKE_MODE": mode, "FAKE_FILES": json.dumps(files), "FAKE_LOG": str(tmp_path / "calls.log")}
    cfg = AgentConfig("fake", "Test", "fake", [sys.executable, FAKE], "m", env=env, timeout_s=120)
    agents = {r: cfg for r in ("architect", "author", "verifier", "repair", "arbiter")}
    if author_mode:
        agents["author"] = AgentConfig("fake-a", "Other", "fake", [sys.executable, FAKE], "m", env={**env, "FAKE_MODE": author_mode})
    return Roles(agents, {"author": 2, "verifier": 2}, {"repair_per_candidate": 2, "agent_retries": 0, "budget_agent_runs": 50})


def _calls(tmp_path):
    p = tmp_path / "calls.log"
    return p.read_text().split() if p.exists() else []


def test_spec_to_rtl_with_fake_agents(tmp_path):
    run = Run(tmp_path / "run", SPEC, _roles(tmp_path, _files(tmp_path)), isolate=False)
    rep = run.execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:2000]
    assert rep["chosen"] == {"axis_adapter_core": 0}
    assert all(c["status"] == "pass" for c in rep["candidates"].values()) and len(rep["candidates"]) == 2
    assert (tmp_path / "run" / "rtl" / "axis_adapter.sv").exists() and (tmp_path / "run" / "rtl" / "axis_adapter_core.sv").exists()
    codes = {r["code"] for r in rep["review"]}
    assert {"ASSUMPTION", "MODEL_FAMILY"} <= codes   # the fake agent has the same family for Author and Verifier, so a warning remains
    assert not codes & {"VERIFIER_DIFF", "VERIFIER_DIFF_SKIPPED", "CANDIDATE_DIFF"}   # same TB, same IR
    assert sorted(_calls(tmp_path)) == ["Architect", "Author", "Author", "Verifier", "Verifier"]


def test_first_pass_stops_slower_candidates(tmp_path):
    """roles.first_pass: once one of the Author set and Verifier passes, stop without waiting for the slow rest (c1, v1)."""
    import time
    roles = _roles(tmp_path, _files(tmp_path))
    roles.first_pass = True
    roles.agents["author"].env.update(FAKE_SLOW_IN="__c1,verifier__v1", FAKE_SLOW_S="90")   # all roles share the settings
    t0 = time.monotonic()
    rep = Run(tmp_path / "run", SPEC, roles, isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:2000]
    assert rep["chosen"] == {"axis_adapter_core": 0}
    assert time.monotonic() - t0 < 80   # does not wait for the slow candidate (90 s)
    assert sorted(_calls(tmp_path)) == ["Architect", "Author", "Verifier"]   # the stopped candidate ends before writing files
    state = json.loads((tmp_path / "run" / "state.json").read_text())
    assert sum(e["kind"] == "first_pass" for e in state["events"]) == 2


def test_resume_after_interruption(tmp_path, monkeypatch):
    files = _files(tmp_path)
    run = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False)
    monkeypatch.setattr(Run, "step_modules", lambda self, *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run.execute()
    assert sorted(_calls(tmp_path)) == ["Architect", "Verifier", "Verifier"]
    monkeypatch.undo()
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()   # start from the state file like a new process
    assert rep["status"] == "pass"
    assert sorted(_calls(tmp_path)) == ["Architect", "Author", "Author", "Verifier", "Verifier"]   # finished tasks are not called again
    assert any(e["kind"] == "resume" for e in rep["events"])


def test_quota_pauses_and_frozen_change_is_rejected(tmp_path):
    rep = Run(tmp_path / "q", SPEC, _roles(tmp_path, _files(tmp_path), author_mode="quota"), isolate=False).execute()
    assert rep["status"] == "paused_quota"
    core = json.loads(_files(tmp_path)["Author"]["out/axis_adapter_core.ir.json"])
    core["ports"][0]["signals"][0]["type"] = "logic [15:0]"   # change the frozen L1
    rep = Run(tmp_path / "f", SPEC, _roles(tmp_path, _files(tmp_path, core)), isolate=False).execute()
    assert rep["status"] == "failed"
    assert all("Author failed" in (c["reason"] or "") for c in rep["candidates"].values())


def _out_module() -> dict:
    """Module that passes valid/ready of the M side width through (for testing a tree with two children)."""
    names = ["tdata", "tkeep", "tvalid", "tready", "tlast", "tid", "tdest", "tuser"]
    types = {"tdata": "logic [M_DATA_WIDTH-1:0]", "tkeep": "logic [M_KEEP_WIDTH-1:0]", "tid": "logic [ID_WIDTH-1:0]",
             "tdest": "logic [DEST_WIDTH-1:0]", "tuser": "logic [USER_WIDTH-1:0]"}

    def sig(side, n, d):
        s = {"name": f"{side}_axis_{n}", "dir": d, "type": types.get(n, "logic")}
        return {**s, "kind": "wire"} if d == "output" else s
    ports = [{"bundle": "s_axis", "protocol": "valid_ready", "role": "sink", "domain": "sys",
              "signals": [sig("s", n, "output" if n == "tready" else "input") for n in names]},
             {"bundle": "m_axis", "protocol": "valid_ready", "role": "source", "domain": "sys",
              "signals": [sig("m", n, "input" if n == "tready" else "output") for n in names]}]
    outs = [n for n in names if n != "tready"]
    body = "\n".join([f"m_axis_{n} = s_axis_{n};" for n in outs] + ["s_axis_tready = m_axis_tready;"])
    return {"module": "axis_adapter_out", "role": "module",
            "params": [{"name": p, "type": "int", "default": d} for p, d in
                       (("M_DATA_WIDTH", "8"), ("M_KEEP_WIDTH", "1"), ("ID_WIDTH", "8"), ("DEST_WIDTH", "8"), ("USER_WIDTH", "1"))],
            "domains": [{"name": "sys", "clock": "clk", "edge": "pos", "reset": {"port": "rst", "active": "high", "async": False}}],
            "ports": ports, "types": [], "signals": [],
            "blocks": [{"id": "k_pass", "kind": "comb", "reads": [f"s_axis_{n}" for n in outs] + ["m_axis_tready"],
                        "writes": [f"m_axis_{n}" for n in outs] + ["s_axis_tready"], "body": body}]}


def _files2(tmp_path, core_ir=None, repair=None):
    """Two children: axis_adapter_core (golden) → axis_adapter_out (pass-through). out drives the outputs."""
    f = _files(tmp_path)
    top = json.loads(f["Architect"]["out/ir/axis_adapter.ir.json"])
    core = json.loads(f["Author"]["out/axis_adapter_core.ir.json"])
    out = _out_module()
    top["instances"].append({"name": "u_out", "module": "axis_adapter_out",
                             "params": {p: p for p in ("M_DATA_WIDTH", "M_KEEP_WIDTH", "ID_WIDTH", "DEST_WIDTH", "USER_WIDTH")},
                             "domain_map": {"sys": "sys"}})
    top["connections"] = [{"id": "c_s", "from": "self.s_axis", "to": "u_core.s_axis"},
                          {"id": "c_mid", "from": "u_core.m_axis", "to": "u_out.s_axis"},
                          {"id": "c_m", "from": "u_out.m_axis", "to": "self.m_axis"}]
    f["Architect"]["out/ir/axis_adapter.ir.json"] = json.dumps(top)
    f["Architect"]["out/ir/axis_adapter_out.ir.json"] = json.dumps(frozen_l1(out))
    f["Architect"]["out/contracts.json"] = json.dumps({"contracts": [
        {"from": "u_core.m_axis", "to": "u_out.s_axis", "carries": "converted output bits", "timing": "out passes them on combinationally"}]})
    f["Author"] = {"out/axis_adapter_core.ir.json": json.dumps(core_ir or core), "out/axis_adapter_out.ir.json": json.dumps(out)}
    if repair is not None:
        f["Repair"] = {"out/patches.json": json.dumps(repair)}
    return f


def test_two_modules_verified_together(tmp_path):
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, _files2(tmp_path)), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    assert rep["chosen"] == {"axis_adapter_core": 0, "axis_adapter_out": 0}
    assert len(rep["candidates"]) == 4 and all(c["status"] == "pass" for c in rep["candidates"].values())
    assert sorted(_calls(tmp_path)) == ["Architect"] + ["Author"] * 4 + ["Verifier"] * 2
    # the Architect's connection contract goes to the Authors of both modules
    for m in ("axis_adapter_core", "axis_adapter_out"):
        c = json.loads((tmp_path / "run" / "work" / f"author__{m}__c0" / "contracts.json").read_text())["contracts"]
        assert [(x["from"], x["to"]) for x in c] == [("u_core.m_axis", "u_out.s_axis")]


def test_repair_goes_to_driver_then_suspected_sibling(tmp_path):
    sys.path.insert(0, str(ROOT / "tests" / "golden"))
    from bugs import BUGS

    core = json.loads(_files(tmp_path)["Author"]["out/axis_adapter_core.ir.json"])
    BUGS["adapter_shift"][1](core)
    # Repair always names core: Repair of the output driving module (out) → Repair of core. If core names itself the gate rejects it
    files = _files2(tmp_path, core, [{"op": "suspect_module", "module": "axis_adapter_core", "reason": "the data is wrong in core"}])
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "failed"
    assert all("not a sibling module: axis_adapter_core" in c["reason"] for c in rep["candidates"].values())
    sus = [e["msg"] for e in rep["events"] if e["kind"] == "suspect"]
    assert sum(m.startswith("axis_adapter_out → axis_adapter_core") for m in sus) == 2   # both sets start at out
    agents = [e["msg"].split(":")[0] for e in rep["events"] if e["kind"] == "agent" and e["msg"].startswith("repair/")]
    assert sorted(agents) == ["repair/axis_adapter_core/c0/r0", "repair/axis_adapter_core/c1/r0",
                              "repair/axis_adapter_out/c0/r0", "repair/axis_adapter_out/c1/r0"]
    # the fan-in of the mismatch report continues through instance inputs to sibling modules, and instance port values are in the trace
    fail = json.loads((tmp_path / "run" / "work" / "repair__axis_adapter_out__c0__r0" / "failure.json").read_text())
    assert fail["report"]["fanin"]["nodes"] == ["instances/u_out", "instances/u_core"]
    assert "u_out.s_axis_tdata" in fail["report"]["fanin"]["values"][-1]


def _files_wrong_v1(tmp_path):
    """Only Verifier 1's test has a wrong property. The Arbiter says test_wrong and the approved fix task writes the correct test."""
    f = _files(tmp_path)
    good = Path(f["Verifier"]["out/test_axis_adapter.py"][1:])
    bad = tmp_path / "tb_bad.py"
    bad.write_text(good.read_text().replace(
        "    await h.start()\n",
        "    h.add_property('bogus', 'sys', lambda s, c: 'always fails' if c == 30 else None, 'ADP-01')\n    await h.start()\n", 1))
    verdict = {"verdict": "test_wrong", "reqs": ["ADP-01"], "reason": "a check not in the SPEC", "proposal": "remove the bogus property"}
    return {"Architect": f["Architect"], "Author": f["Author"],
            "Verifier|fix the expected values": {"out/test_axis_adapter.py": f"@{good}"},
            "Verifier|verifier__v1": {"out/test_axis_adapter.py": f"@{bad}"},
            "Verifier": {"out/test_axis_adapter.py": f"@{good}"},
            "Arbiter": {"out/verdict.json": json.dumps(verdict)}}


def test_approved_expectation_change_revises_test_and_resumes(tmp_path):
    from pipeline.scheduler import approve

    files = _files_wrong_v1(tmp_path)
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "waiting_approval"
    items = approve.pending(tmp_path / "run")
    # two candidates fail the same test of the same Verifier for the same reason: grouped into one item (P8 retrospective)
    assert [(p["verifier"], sorted([p["c"]] + [x["c"] for x in p.get("also", [])])) for p in items] == [(1, [0, 1])]
    first = items[0]["id"]
    with pytest.raises(ValueError):
        approve.decide(tmp_path / "run", [first], "approved", by="")   # a decider is required
    approve.decide(tmp_path / "run", [first], "approved", by="design-lead", note="a check not in the SPEC")
    with pytest.raises(ValueError):
        approve.decide(tmp_path / "run", [first], "rejected", by="x")   # cannot decide twice
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    calls = _calls(tmp_path)
    assert calls.count("Verifier|fix_the_expected_values") == 1 and calls.count("Arbiter") == 2   # one fix, no second judgment
    decisions = {p["id"]: p["decision"]["decision"] for p in rep["pending"]}
    assert list(decisions.values()) == ["approved"]   # one decision releases both candidates
    exp = [r for r in rep["review"] if r["code"] == "EXPECTATION_CHANGE"]
    assert all(r["decided"]["by"] == "design-lead" and "awaiting human approval" not in r["message"] for r in exp)   # changed to the decision result
    st = json.loads((tmp_path / "run" / "state.json").read_text())
    assert len(st["tb_history"]) == 1 and st["tb_history"][0]["verifier"] == 1
    d = json.loads((tmp_path / "run" / "decisions.json").read_text())[0]
    assert d["by"] == "design-lead" and d["reqs"] == ["ADP-01"] and d["spec_sha256"] and d["run_id"] == "run"
    assert approve.pending(tmp_path / "run") == []


def test_rejected_expectation_change_goes_to_repair(tmp_path):
    from pipeline.scheduler import approve

    files = _files_wrong_v1(tmp_path)
    Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    approve.decide(tmp_path / "run", [p["id"] for p in approve.pending(tmp_path / "run")], "rejected", by="design-lead")
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    calls = _calls(tmp_path)
    assert calls.count("Arbiter") == 2 and "Verifier|fix_the_expected_values" not in calls   # not judged again, and the test not fixed
    # the fake Repair writes no patch so it fails at the gate: evidence that it went to Repair
    assert rep["status"] == "failed"
    assert all("Repair failed" in (c["reason"] or "") for c in rep["candidates"].values())


def test_candidate_diffsim_finds_test_gap_and_verifier_closes_it(tmp_path):
    """Two candidates both pass weak tests but behave differently → differential simulation finds it, and after the Verifier strengthens the test the wrong candidate drops out."""
    sys.path.insert(0, str(ROOT / "tests" / "golden"))
    from bugs import BUGS

    f = _files(tmp_path)
    good_ir = json.loads(f["Author"]["out/axis_adapter_core.ir.json"])
    bad_ir = copy.deepcopy(good_ir)
    BUGS["adapter_shift"][1](bad_ir)
    good_tb = Path(f["Verifier"]["out/test_axis_adapter.py"][1:])
    weak = tmp_path / "tb_weak.py"   # a test that expects no output (looks only at the protocol)
    weak.write_text(good_tb.read_text().replace("    def on_input(self, stream, t):\n",
                                                "    def on_input(self, stream, t):\n        return []\n", 1)
                    .replace("class Model:\n", "class Model:\n    streams = set()\n", 1))
    verdict = {"verdict": "rtl_wrong", "reqs": ["ADP-01"], "reason": "the byte order differs from the SPEC", "proposal": ""}
    files = {"Architect": f["Architect"],
             "Author|author__axis_adapter_core__c1": {"out/axis_adapter_core.ir.json": json.dumps(bad_ir)},
             "Author": {"out/axis_adapter_core.ir.json": json.dumps(good_ir)},
             "Verifier|cross-candidate differential": {"out/test_axis_adapter.py": f"@{good_tb}"},
             "Verifier": {"out/test_axis_adapter.py": f"@{weak}"},
             "Arbiter": {"out/verdict.json": json.dumps(verdict)}}
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    assert rep["chosen"] == {"axis_adapter_core": 0}
    assert rep["candidates"]["axis_adapter_core/c1"]["status"] == "failed"   # strengthened test → Arbiter rtl_wrong → Repair (fake, fails)
    calls = _calls(tmp_path)
    assert calls.count("Verifier|cross-candidate_differential") == 1 and calls.count("Arbiter") == 1
    st = json.loads((tmp_path / "run" / "state.json").read_text())
    d = st["steps"]["candidate_diffsim_r0"]["difference"]
    assert d["mode"] == "steady" and d["difference"]["kind"] == "data"
    mini = st["steps"]["candidate_diffsim_r0_min"]   # data errors are independent of backpressure, so all events are removed
    assert mini["episodes"] == 0 and mini["difference"]["kind"] == "data" and mini["total_cycles"] < 3600
    assert st["tb_history"][-1]["diff_round"] == 0


def test_augmented_test_that_cannot_split_candidates_is_not_adopted(tmp_path):
    """If the strengthened test does not separate the candidates (all pass), try again; if it still does not, do not adopt it and leave a review item."""
    sys.path.insert(0, str(ROOT / "tests" / "golden"))
    from bugs import BUGS

    f = _files(tmp_path)
    good_ir = json.loads(f["Author"]["out/axis_adapter_core.ir.json"])
    bad_ir = copy.deepcopy(good_ir)
    BUGS["adapter_shift"][1](bad_ir)
    good_tb = Path(f["Verifier"]["out/test_axis_adapter.py"][1:])
    weak = tmp_path / "tb_weak.py"
    weak.write_text(good_tb.read_text().replace("    def on_input(self, stream, t):\n",
                                                "    def on_input(self, stream, t):\n        return []\n", 1)
                    .replace("class Model:\n", "class Model:\n    streams = set()\n", 1))
    weak2 = tmp_path / "tb_weak2.py"   # changed but still does not look at outputs
    weak2.write_text(weak.read_text() + "\n# strengthening attempt\n")
    files = {"Architect": f["Architect"],
             "Author|author__axis_adapter_core__c1": {"out/axis_adapter_core.ir.json": json.dumps(bad_ir)},
             "Author": {"out/axis_adapter_core.ir.json": json.dumps(good_ir)},
             "Verifier|cross-candidate differential": {"out/test_axis_adapter.py": f"@{weak2}"},
             "Verifier": {"out/test_axis_adapter.py": f"@{weak}"}}
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass"
    assert _calls(tmp_path).count("Verifier|cross-candidate_differential") == 2   # two attempts
    assert any(r["code"] == "CANDIDATE_DIFF" and "did not separate" in r["message"] for r in rep["review"])
    st = json.loads((tmp_path / "run" / "state.json").read_text())
    assert "tb_history" not in st   # not adopted


def test_python_fragment_candidate_with_translator_check(tmp_path):
    """Candidate 1 is a Python fragment (IR writing the same behavior in Python). It passes with the SV candidate via the translator check, and there is no difference between candidates."""
    f = _files(tmp_path)
    py = json.loads((ROOT / "tests" / "fixtures" / "py" / "axis_adapter.ir.json").read_text())
    py["module"] = "axis_adapter_core"
    files = {"Architect": f["Architect"],
             "Author|author__axis_adapter_core__c1": {"out/axis_adapter_core.ir.json": json.dumps(py)},
             "Author": f["Author"], "Verifier": f["Verifier"]}
    roles = _roles(tmp_path, files)
    roles.author_langs = ("sv", "py")
    rep = Run(tmp_path / "run", SPEC, roles, isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    assert all(c["status"] == "pass" for c in rep["candidates"].values())
    c1 = json.loads((tmp_path / "run" / "modules" / "axis_adapter_core__c1.json").read_text())
    assert c1["lang"] == "py" and c1["ir"]["lang"] == "py"
    eq = list((tmp_path / "run" / "verify").glob("*_c1_*/pyequiv_axis_adapter_core/pyequiv_result.json"))
    assert eq and json.loads(eq[0].read_text())["ok"]
    assert not list((tmp_path / "run" / "verify").glob("*_c0_*/pyequiv_*"))   # SV candidates have no translator check
    assert not any(r["code"] in ("CANDIDATE_DIFF", "PY_EQUIV") for r in rep["review"])


def _files_conflict(tmp_path):
    """Bug in core of two children (core → out). The Repair of out names core and the Repair of core names out, so they conflict.
    If the lead designates core that Repair fixes it; if an Architect restructure is requested, the tree is decided again with one child (core)."""
    sys.path.insert(0, str(ROOT / "tests" / "golden"))
    from bugs import BUGS

    good = json.loads(_files(tmp_path)["Author"]["out/axis_adapter_core.ir.json"])
    core = copy.deepcopy(good)
    BUGS["adapter_shift"][1](core)
    f = _files2(tmp_path, core)
    fix = [{"op": "set", "target": "blocks/k_data", "field": "body",
            "value": next(b for b in good["blocks"] if b["id"] == "k_data")["body"]}]
    single = _files(tmp_path)
    return {"Architect|Restructuring request": single["Architect"], "Architect": f["Architect"],
            "Author|__a1": single["Author"], "Author": f["Author"], "Verifier": f["Verifier"],
            "Repair|Lead assignment": {"out/patches.json": json.dumps(fix)},
            "Repair|repair__axis_adapter_out": {"out/patches.json": json.dumps(
                [{"op": "suspect_module", "module": "axis_adapter_core", "reason": "the data is wrong in core"}])},
            "Repair|repair__axis_adapter_core": {"out/patches.json": json.dumps(
                [{"op": "suspect_module", "module": "axis_adapter_out", "reason": "core output is right and out is wrong"}])},
            # Arbiter judgment before raising the conflict to the lead: the test is right
            "Arbiter": {"out/verdict.json": json.dumps({"verdict": "rtl_wrong", "reqs": ["ADP-01"], "reason": "the expected value follows the SPEC"})}}


def _conflicts(tmp_path, files):
    from pipeline.scheduler import approve

    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "waiting_approval", json.dumps(rep, ensure_ascii=False)[:3000]
    items = {p["c"]: p for p in approve.pending(tmp_path / "run")}
    assert sorted(items) == [0, 1] and all(p["kind"] == "repair_conflict" for p in items.values())
    p = items[0]
    assert p["chain"] == ["axis_adapter_out", "axis_adapter_core", "axis_adapter_out"]
    assert [(x["module"], x["suspects"]) for x in p["claims"]] == [("axis_adapter_out", "axis_adapter_core"),
                                                                    ("axis_adapter_core", "axis_adapter_out")]
    assert "REPAIR_CONFLICT" in {r["code"] for r in rep["review"]}
    return items


def test_repair_conflict_lead_pins_module(tmp_path):
    from pipeline.scheduler import approve

    files = _files_conflict(tmp_path)
    items = _conflicts(tmp_path, files)
    run = tmp_path / "run"
    with pytest.raises(ValueError, match="approved"):
        approve.decide(run, [items[0]["id"]], "approved", by="lead")   # a conflict is not approve/reject
    with pytest.raises(ValueError, match="module to fix"):
        approve.decide(run, [items[0]["id"]], "repair", by="lead", module="nope")
    for p in items.values():
        approve.decide(run, [p["id"]], "repair", by="lead", note="the shift amount is wrong in core", module="axis_adapter_core")
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    calls = _calls(tmp_path)
    assert calls.count("Repair|Lead_assignment") == 2 and calls.count("Architect") == 1   # only Repair of the designated module, no restructure
    lead = json.loads((run / "work" / "repair__axis_adapter_core__c0__r1" / "lead.json").read_text())
    assert lead["note"] == "the shift amount is wrong in core" and lead["module"] == "axis_adapter_core"
    assert sorted(p["decision"]["module"] for p in rep["pending"]) == ["axis_adapter_core"] * 2


def test_repair_conflict_lead_requests_architect_revision(tmp_path):
    from pipeline.scheduler import approve

    files = _files_conflict(tmp_path)
    items = _conflicts(tmp_path, files)
    run = tmp_path / "run"
    approve.decide(run, [items[0]["id"]], "architect", by="lead", note="one module must decide output timing and ready")
    # the conflict of candidate 1 was not decided, but the tree changes so it closes as superseded
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    assert rep["chosen"] == {"axis_adapter_core": 0}
    calls = _calls(tmp_path)
    assert calls.count("Architect|Restructuring_request") == 1 and calls.count("Author|__a1") == 2
    conflict = json.loads((run / "work" / "architect__rev1" / "conflict.json").read_text())
    assert conflict[0]["lead_note"] == "one module must decide output timing and ready" and conflict[0]["chain"][0] == "axis_adapter_out"
    assert (run / "work" / "architect__rev1" / "current" / "axis_adapter_out.ir.json").exists()
    st = json.loads((run / "state.json").read_text())
    assert st["arch_rev"] == 1 and sorted(st["steps"]["architect"]["children"]) == ["axis_adapter_core"]
    assert sorted(p.name for p in (run / "modules_a0").glob("*.json"))[0] == "axis_adapter_core__c0.json"   # previous candidates kept
    assert sorted(p.name for p in (run / "modules").glob("*.json")) == ["axis_adapter_core__c0.json", "axis_adapter_core__c1.json"]
    res = {p["c"]: p["decision"].get("result", p["decision"]["decision"]) for p in rep["pending"]}
    assert res == {0: "architect", 1: "superseded"} and approve.pending(run) == []
    assert "ARCHITECTURE_REVISED" in {r["code"] for r in rep["review"]}


def _external_run(tmp_path, judgment):
    """External TB only. It fails once; the first Repair asks for a SPEC change, the second patches."""
    files = _files(tmp_path)
    core = json.loads(files["Author"]["out/axis_adapter_core.ir.json"])
    block = next(b for b in core["blocks"] if b["kind"] == "comb")
    files["Repair|__r1"] = {"out/patches.json": json.dumps([{"op": "set", "target": f"blocks/{block['id']}", "field": "body",
                                                            "value": block["body"] + "\n// reordered"}])}
    files["Repair"] = {"out/patches.json": json.dumps([{"op": "request_interface_change", "reason": "[SPEC-TB mismatch] byte order"}])}
    files["Arbiter|judge"] = {"out/judgment.json": json.dumps(judgment)}
    seen = []

    def external_tb(sv_files, top, eval_dir):
        seen.append(top)
        return {"ok": True} if len(seen) > 1 else {"ok": False, "stage": "sim", "log_tail": "check 1: expected 1 actual 0"}

    roles = _roles(tmp_path, files)
    roles.counts["author"] = 1
    run = tmp_path / "run"
    return run, Run(run, SPEC, roles, isolate=False, external_tb=external_tb, co_verify=False).execute()


def test_external_failure_judged_code_wrong_returns_to_repair(tmp_path):
    run, rep = _external_run(tmp_path, {"verdict": "code_wrong", "reqs": ["ADP-01"], "reason": "the SPEC states the order", "fix": "reorder the bytes"})
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:2000]
    codes = [r["code"] for r in rep["review"]]
    assert "JUDGMENT" in codes and "INTERFACE_CHANGE" not in codes
    given = json.loads((run / "work" / "repair__axis_adapter_core__c0__r1" / "failure.json").read_text())
    assert given["judgment"]["fix"] == "reorder the bytes"
    assert rep["candidates"]["axis_adapter_core/c0"]["repairs"] == 1   # the request itself is not counted


def test_judge_sees_the_block_top_and_the_ruling_is_kept(tmp_path):
    run, rep = _external_run(tmp_path, {"verdict": "structure_wrong", "reason": "the child lacks a port", "fix": "add the port"})
    assert "INTERFACE_CHANGE" in [r["code"] for r in rep["review"]]
    judge_dir = next((run / "work").glob("arbiter__judge*"))
    assert json.loads((judge_dir / "block.json").read_text())["top"] == "axis_adapter"
    assert json.loads((run / "judgments.json").read_text())[0]["verdict"] == "structure_wrong"


def test_feedback_of_a_previous_round_reaches_architect_and_author(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "feedback.json").write_text('{"failures": ["f"], "judgments": []}')
    Run(run, SPEC, _roles(tmp_path, _files(tmp_path)), isolate=False).execute()
    for name in ("architect", "author__axis_adapter_core__c0"):
        assert (run / "work" / name / "feedback.json").exists(), name


def test_external_failure_judged_spec_wrong_stops_for_spec_revision(tmp_path):
    _, rep = _external_run(tmp_path, {"verdict": "spec_wrong", "reqs": ["ADP-01"], "reason": "the prompt says otherwise", "prompt_quote": "little end first"})
    codes = [r["code"] for r in rep["review"]]
    assert rep["status"] == "failed" and "JUDGMENT" in codes and "INTERFACE_CHANGE" in codes
    assert _calls(tmp_path).count("Repair") == 1 and "Repair|__r1" not in _calls(tmp_path)


def test_lint_only_failure_does_not_end_in_an_interface_change_at_once(tmp_path):
    """No testbench ran: the first interface change request of a lint failure is sent back to Repair as a code fix."""
    files = _files(tmp_path)
    core = json.loads(files["Author"]["out/axis_adapter_core.ir.json"])
    block = next(b for b in core["blocks"] if b["kind"] == "comb")
    good = block["body"]
    # an operand width mismatch: accepted by the Validator, reported by the Verilator lint of the fragment
    block["body"] = good + f"\nif ({block['reads'][0]} == 40'd0) begin end"
    files["Author"]["out/axis_adapter_core.ir.json"] = json.dumps(core)
    files["Repair|__r1"] = {"out/patches.json": json.dumps([{"op": "set", "target": f"blocks/{block['id']}", "field": "body", "value": good}])}
    files["Repair"] = {"out/patches.json": json.dumps([{"op": "request_interface_change", "reason": "lint"}])}
    roles = _roles(tmp_path, files)
    roles.counts["author"] = 1
    run = tmp_path / "run"
    rep = Run(run, SPEC, roles, isolate=False, external_tb=lambda *a: {"ok": True}, co_verify=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:2000]
    assert "INTERFACE_CHANGE" not in [r["code"] for r in rep["review"]]
    given = json.loads((run / "work" / "repair__axis_adapter_core__c0__r1" / "failure.json").read_text())
    assert "lint-only" in given["judgment"]["fix"]


def _files_interface_change(tmp_path, verdict):
    """Both Verifiers fail on a wrong property and Repair requests an L1 change. The Arbiter judges each failing Verifier."""
    f = _files_wrong_v1(tmp_path)
    good = f["Verifier"]
    bad = f.pop("Verifier|verifier__v1")
    v = {"verdict": verdict, "reqs": ["ADP-01"], "reason": "expected value stricter than the SPEC" if verdict == "test_wrong" else "follows the SPEC",
         "proposal": "remove the bogus property"}
    return {"Architect": f["Architect"], "Author": f["Author"], "Verifier|fix the expected values": good, "Verifier": bad,
            "Repair": {"out/patches.json": json.dumps([{"op": "request_interface_change", "reason": "the reset port must be read"}])},
            "Arbiter|__ic__": {"out/verdict.json": json.dumps(v)}}


def test_interface_change_request_goes_to_arbiter_first(tmp_path):
    from pipeline.scheduler import approve

    files = _files_interface_change(tmp_path, "test_wrong")
    run = tmp_path / "run"
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "waiting_approval", json.dumps(rep, ensure_ascii=False)[:3000]
    items = approve.pending(run)
    # one item per Verifier, grouped because both candidates fail for the same reason
    assert sorted((p["verifier"], sorted([p["c"]] + [x["c"] for x in p.get("also", [])])) for p in items) == [(0, [0, 1]), (1, [0, 1])]
    assert all(p["repair_claim"]["reason"] == "the reset port must be read" for p in items)
    mm = json.loads((run / "work" / "arbiter__axis_adapter_core__c0__r0__ic__v0" / "mismatch.json").read_text())
    assert mm["repair_claim"]["module"] == "axis_adapter_core"
    assert "INTERFACE_CHANGE" not in {r["code"] for r in rep["review"]}
    # deciding only some of the items a candidate waits on does not rerun it yet
    approve.decide(run, [p["id"] for p in items if p["verifier"] == 0], "approved", by="design-lead")
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "waiting_approval"
    assert _calls(tmp_path).count("Verifier|fix_the_expected_values") == 1
    approve.decide(run, [p["id"] for p in approve.pending(run)], "approved", by="design-lead")
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    assert _calls(tmp_path).count("Verifier|fix_the_expected_values") == 2


def test_interface_change_stands_when_arbiter_says_rtl_wrong(tmp_path):
    files = _files_interface_change(tmp_path, "rtl_wrong")
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "failed"
    assert all(c["status"] == "interface_change" for c in rep["candidates"].values())
    assert "INTERFACE_CHANGE" in {r["code"] for r in rep["review"]} and not rep["pending"]
    assert _calls(tmp_path).count("Arbiter|__ic__") == 4   # two candidates × two failing Verifiers


def test_skeleton_lint_error_stops_as_generator_bug(tmp_path, monkeypatch):
    """A lint error in the emitted skeleton (outside fragments) is a generator bug: stop the candidate without going to Repair or a TB error."""
    from pipeline.scheduler import run as run_mod

    real = run_mod.emit

    def broken(m, lib=None):
        e = real(m, lib)
        if m.role == "block_top":
            e.text = e.text.replace("endmodule", "  logic [NOPE-1:0] bad_wire;\nendmodule")
        return e
    monkeypatch.setattr(run_mod, "emit", broken)
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, _files(tmp_path)), isolate=False).execute()
    assert rep["status"] == "failed"
    assert all("generator bug" in (c["reason"] or "") for c in rep["candidates"].values())
    codes = {r["code"] for r in rep["review"]}
    assert "GENERATOR_BUG" in codes and "TB_ERROR" not in codes
    assert "Repair" not in _calls(tmp_path)


def test_fragment_lint_warning_goes_to_repair_not_tb_error(tmp_path):
    """A lint warning of a fragment (WIDTHTRUNC) stops the E2 build too. It does not stop as a TB execution error; Repair fixes it (RTLLM multi_16bit)."""
    f = _files(tmp_path)
    core = json.loads(f["Author"]["out/axis_adapter_core.ir.json"])
    k = next(b for b in core["blocks"] if b["id"] == "k_ports")
    good = k["body"]
    first, rest = good.split("\n", 1)
    # bit select with leftover index width (Verilator WIDTHTRUNC). A later assignment overwrites, so behavior is equal and only the warning remains
    k["body"] = f"{first}\ns_axis_tready = s_axis_tkeep[{{8'd0, s_axis_tvalid_reg}}];\n{rest}"
    f["Author"] = {"out/axis_adapter_core.ir.json": json.dumps(core)}
    f["Repair"] = {"out/patches.json": json.dumps([{"op": "set", "target": "blocks/k_ports", "field": "body", "value": good}])}
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, f), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    assert "TB_ERROR" not in {r["code"] for r in rep["review"]}
    assert _calls(tmp_path).count("Repair") == 2   # once per candidate
    v0 = tmp_path / "run" / "verify" / "axis_adapter_core_c0_r0"
    assert not (v0 / "sim_v0").exists()   # E2 is not run before lint is fixed


def _files_repeat(tmp_path, verdict):
    """Both Verifiers fail on the same wrong property and Repair produces a different (ineffective) patch each time. After two the Arbiter judges."""
    f = _files_wrong_v1(tmp_path)
    good = f["Verifier"]
    bad = f.pop("Verifier|verifier__v1")
    body = json.loads(f["Author"]["out/axis_adapter_core.ir.json"])
    k = next(b for b in body["blocks"] if b["id"] == "k_ports")["body"]
    v = {"verdict": verdict, "reqs": ["ADP-01"], "reason": "a check not in the SPEC", "proposal": "remove the bogus property"}
    files = {"Architect": f["Architect"], "Author": f["Author"], "Verifier|fix the expected values": good, "Verifier": bad,
             "Arbiter|__repeat__": {"out/verdict.json": json.dumps(v)}}
    for n in range(5):   # Repair r0, r1, ...: bodies differing only in comments (IR hash differs each time)
        files[f"Repair|__r{n}"] = {"out/patches.json": json.dumps(
            [{"op": "set", "target": "blocks/k_ports", "field": "body", "value": f"// repair {n}\n{k}"}])}
    return files


def test_repeated_failure_goes_to_arbiter_before_limit(tmp_path):
    from pipeline.scheduler import approve

    files = _files_repeat(tmp_path, "test_wrong")
    run = tmp_path / "run"
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "waiting_approval", json.dumps(rep, ensure_ascii=False)[:3000]
    calls = _calls(tmp_path)
    assert calls.count("Arbiter|__repeat__") == 4   # two candidates × two failing Verifiers, once each
    assert all(c["repairs"] == 2 for c in rep["candidates"].values())   # after two Repairs, before the limit (2)
    items = approve.pending(run)
    assert all(p["repeated_failure"]["repairs"] == 2 for p in items)
    approve.decide(run, [p["id"] for p in items], "approved", by="design-lead")
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]


def test_repeated_failure_rtl_wrong_keeps_repairing(tmp_path):
    files = _files_repeat(tmp_path, "rtl_wrong")
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "failed"
    assert all("Repair limit" in (c["reason"] or "") for c in rep["candidates"].values())
    assert _calls(tmp_path).count("Arbiter|__repeat__") == 4   # the same failure is judged once only
    best = [r for r in rep["review"] if r["code"] == "BEST_REVISION"]   # keep the revision with the fewest failing tests
    assert len(best) == 2 and all(r["where"].endswith("/rtl") and "_r0" in r["message"] for r in best), best


def test_lead_pinned_repair_that_regresses_is_rolled_back(tmp_path):
    """If failing tests increase after the Repair of the lead-designated module, revert that Repair and ask the lead again.
    Add to the testbench a test that passes from the start (quiet after reset) and make the designated Repair break that test too."""
    from pipeline.scheduler import approve

    files = _files_conflict(tmp_path)
    tb = Path(files["Verifier"]["out/test_axis_adapter.py"][1:])
    quiet = tmp_path / "tb_quiet.py"
    quiet.write_text(tb.read_text() + '''

@cocotb.test()
async def quiet_after_reset(dut):
    h = make(dut, Model(), name="quiet_after_reset")
    await h.start()
    await h.drain(extra=20)
    h.finish()
''')
    files["Verifier"] = {"out/test_axis_adapter.py": f"@{quiet}"}
    files["Repair|Lead assignment"] = {"out/patches.json": json.dumps([
        {"op": "set", "target": "blocks/k_ctl", "field": "body", "value": "m_axis_tvalid <= 1'b1;\ns_axis_tvalid_reg <= 1'b0;"},
        {"op": "set", "target": "blocks/k_ctl", "field": "reads", "value": []}])}
    items = _conflicts(tmp_path, files)
    run = tmp_path / "run"
    before = json.loads((run / "modules" / "axis_adapter_core__c0.json").read_text())["ir"]
    for p in items.values():
        approve.decide(run, [p["id"]], "repair", by="lead", module="axis_adapter_core")
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "waiting_approval", json.dumps(rep, ensure_ascii=False)[:3000]
    again = [p for p in approve.pending(run) if p.get("regressed")]
    assert sorted(p["c"] for p in again) == [0, 1] and all(p["chain"] == ["axis_adapter_core"] for p in again)
    assert "LEAD_REPAIR_REGRESSED" in {r["code"] for r in rep["review"]}
    st = json.loads((run / "modules" / "axis_adapter_core__c0.json").read_text())
    assert st["ir"] == before and "lead_repair" not in st   # reverted and designation released


def test_failure_without_harness_result_still_reports_test_and_message(tmp_path):
    """Even if it fails by an assert inside a test with no harness result file, keep the first failure (test and message) for Repair and lead."""
    run = Run.__new__(Run)
    (tmp_path / "out").mkdir()
    v = {"out": str(tmp_path / "out"), "findings": [{"test": "sc02_reset", "rule": "AssertionError", "message": "tlast too early"}]}
    rep = run.failure_report({}, "t", v)
    assert rep["report"]["first_failure"] == {"check": "assertion", "test": "sc02_reset", "message": "tlast too early"}
    assert rep["classified"][0]["type"] == "sim_mismatch"


def test_review_noise_assumptions_and_model_family(tmp_path):
    """Assumptions touching L1, timing, reset or SPEC gaps only become review items. MODEL_FAMILY only for role settings seen for the first time."""
    files = _files(tmp_path)
    files["Architect"]["out/assumptions.json"] = json.dumps({"assumptions": [
        {"text": "the behavior is kept in one submodule", "affects": []},
        {"text": "output is the clock after the input", "affects": ["timing"]},
        "an untagged assumption"]})
    rep = Run(tmp_path / "a", SPEC, _roles(tmp_path, files), isolate=False).execute()
    msgs = sorted(r["message"] for r in rep["review"] if r["code"] == "ASSUMPTION")
    assert msgs == ["[timing] output is the clock after the input", "an untagged assumption"]
    assert "MODEL_FAMILY" in {r["code"] for r in rep["review"]}
    rep = Run(tmp_path / "b", SPEC, _roles(tmp_path, files), isolate=False).execute()   # new run with the same role settings
    assert "MODEL_FAMILY" not in {r["code"] for r in rep["review"]}


def test_comb_path_constraint_is_reviewed(tmp_path, monkeypatch):
    """If SPEC section 9 blocks input→output combinational paths, report the paths of the passing candidate as review items (not a failure)."""
    from pipeline.scheduler import run as run_mod

    spec = tmp_path / "spec.md"
    spec.write_text(SPEC.read_text().replace("### Prohibited\n", "### Prohibited\n- input to output combinational pass-through (feedthrough)\n", 1))
    seen = []

    def fake(m, lib, rule):
        seen.append(rule)
        return [("s_axis_tdata", "m_axis_tdata")]
    monkeypatch.setattr(run_mod, "feedthrough_paths", fake)
    rep = Run(tmp_path / "run", spec, _roles(tmp_path, _files(tmp_path)), isolate=False).execute()
    assert rep["status"] == "pass" and seen and seen[0] == [("", "")]
    comb = [r for r in rep["review"] if r["code"] == "COMB_PATH"]
    assert comb and "s_axis_tdata→m_axis_tdata" in comb[0]["message"]


def test_repair_conflict_goes_to_arbiter_first(tmp_path):
    """When Repairs pass to each other the Arbiter judges before raising to the lead. A test-side problem goes to expected value fix approval."""
    from pipeline.scheduler import approve

    files = _files_conflict(tmp_path)
    files["Arbiter"] = {"out/verdict.json": json.dumps({"verdict": "test_wrong", "reqs": ["ADP-01"], "reason": "the test uses ready wrongly",
                                                        "proposal": "fix the ready pattern"})}
    rep = Run(tmp_path / "run", SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "waiting_approval"
    items = approve.pending(tmp_path / "run")
    # both Verifiers fail: one item per Verifier, both candidates grouped
    assert sorted((p["kind"], p["verifier"], sorted([p["c"]] + [x["c"] for x in p.get("also", [])])) for p in items) == \
        [("expectation_change", 0, [0, 1]), ("expectation_change", 1, [0, 1])]
    assert "REPAIR_CONFLICT" not in {r["code"] for r in rep["review"]}
    assert all("pass the cause to each other" in p["repeated_failure"]["note"] for p in approve.pending(tmp_path / "run"))


def test_approved_test_fix_refunds_repairs_and_revives_capped_candidate(tmp_path):
    """Candidate 0 stops after using up the Repair limit trying to fit a wrong test; candidate 1 waits for expected value fix approval.
    When the approval changes the test, Repair counts are refunded and candidate 0 runs again and passes (P8a async_fifo SV candidate)."""
    from pipeline.scheduler import approve

    f = _files_wrong_v1(tmp_path)
    body = json.loads(f["Author"]["out/axis_adapter_core.ir.json"])
    k = next(b for b in body["blocks"] if b["id"] == "k_ports")["body"]
    tw = {"verdict": "test_wrong", "reqs": ["ADP-01"], "reason": "a check not in the SPEC", "proposal": "remove the bogus property"}
    files = {"Architect": f["Architect"], "Author": f["Author"], "Verifier|fix the expected values": f["Verifier|fix the expected values"],
             "Verifier|verifier__v1": f["Verifier|verifier__v1"], "Verifier": f["Verifier"],
             "Arbiter|__c0__": {"out/verdict.json": json.dumps({**tw, "verdict": "rtl_wrong", "proposal": ""})},
             "Arbiter|__c1__": {"out/verdict.json": json.dumps(tw)}}
    for n in range(6):
        files[f"Repair|__r{n}"] = {"out/patches.json": json.dumps(
            [{"op": "set", "target": "blocks/k_ports", "field": "body", "value": f"// repair {n}\n{k}"}])}
    run = tmp_path / "run"
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    c0 = json.loads((run / "modules" / "axis_adapter_core__c0.json").read_text())
    assert c0["status"] == "failed" and "Repair limit" in c0["reason"] and c0["repairs"] == 2, json.dumps(rep, ensure_ascii=False)[:2000]
    approve.decide(run, [p["id"] for p in approve.pending(run)], "approved", by="design-lead")
    rep = Run(run, SPEC, _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    assert all(c["status"] == "pass" for c in rep["candidates"].values())
    c0 = json.loads((run / "modules" / "axis_adapter_core__c0.json").read_text())
    assert c0["repairs"] == 0 and c0["refunds"][0]["repairs"] == 2 and c0["repair_seq"] == 2   # task numbers keep increasing


def test_lead_cannot_pin_module_without_repairs_left(tmp_path):
    """A Repair conflict item shows the Repair count left per module, and a module that used all of it cannot be designated."""
    from pipeline.scheduler import approve

    run = tmp_path / "run"
    run.mkdir()
    item = {"id": "E1", "kind": "repair_conflict", "group": "g", "mods": ["a", "b"], "c": 0, "chain": ["a", "b", "a"],
            "claims": [{"module": "a", "suspects": "b", "reason": "x"}], "remaining": {"a": 0, "b": 2}}
    (run / "state.json").write_text(json.dumps({"status": "waiting_approval", "spec": str(SPEC), "pending": [item], "review": []}))
    assert "remaining Repair a 0, b 2" in approve._summary(item)
    with pytest.raises(ValueError, match="used up its Repair limit"):
        approve.decide(run, ["E1"], "repair", by="lead", module="a")
    assert approve.decide(run, ["E1"], "repair", by="lead", module="b")[0]["module"] == "b"


def test_comb_block_top_with_fake_agents(tmp_path):
    """Combinational Block Top without clock: the "none" row of SPEC section 2 → L1 without domains → the harness verifies with a virtual clock wrapper."""
    C = ROOT / "tests" / "fixtures" / "comb_top"
    files = {
        "Architect": {"out/ir/add8.ir.json": f"@{C / 'add8.ir.json'}", "out/ir/add8_core.ir.json": f"@{C / 'add8_core.ir.json'}",
                      "out/assumptions.json": json.dumps({"assumptions": ["the behavior is kept in one submodule (add8_core)"]})},
        "Author": {"out/add8_core.ir.json": f"@{C / 'add8_core.ir.json'}"},
        "Verifier": {"out/test_add8.py": f"@{C / 'tb_add8.py'}"},
    }
    run = Run(tmp_path / "run", C / "add8.spec.md", _roles(tmp_path, files), isolate=False)
    rep = run.execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:2000]
    assert block_top_l1(load(C / "add8.spec.md"))[0]["domains"] == []
    rtl = (tmp_path / "run" / "rtl" / "add8.sv").read_text()
    assert "tb_comb_clk" not in rtl and "always_ff" not in (tmp_path / "run" / "rtl" / "add8_core.sv").read_text()


def test_comb_block_top_wrong_design_fails(tmp_path):
    C = ROOT / "tests" / "fixtures" / "comb_top"
    bad = json.loads((C / "add8_core.ir.json").read_text())
    bad["blocks"][0]["body"] = bad["blocks"][0]["body"].replace("a + b + {7'b0, cin}", "a + b")   # drop cin
    files = {
        "Architect": {"out/ir/add8.ir.json": f"@{C / 'add8.ir.json'}", "out/ir/add8_core.ir.json": f"@{C / 'add8_core.ir.json'}",
                      "out/assumptions.json": json.dumps({"assumptions": ["the behavior is kept in one submodule (add8_core)"]})},
        "Author": {"out/add8_core.ir.json": json.dumps(bad)},
        "Verifier": {"out/test_add8.py": f"@{C / 'tb_add8.py'}"},
    }
    rep = Run(tmp_path / "run", C / "add8.spec.md", _roles(tmp_path, files), isolate=False).execute()
    assert rep["status"] != "pass"
    props = [x for f in (tmp_path / "run" / "verify").rglob("*.result.json") for x in json.loads(f.read_text())["properties"]]
    assert props and {x["property"] for x in props} == {"sum_is_a_plus_b"}   # caught by the property (T4) on virtual clock samples


def test_comb_block_top_python_fragment_candidate(tmp_path):
    """Python fragment candidate of a combinational Block Top: passes with the SV candidate via the translator check (module without domains)."""
    C = ROOT / "tests" / "fixtures" / "comb_top"
    files = {
        "Architect": {"out/ir/add8.ir.json": f"@{C / 'add8.ir.json'}", "out/ir/add8_core.ir.json": f"@{C / 'add8_core.ir.json'}",
                      "out/assumptions.json": json.dumps({"assumptions": ["the behavior is kept in one submodule (add8_core)"]})},
        "Author|author__add8_core__c1": {"out/add8_core.ir.json": f"@{C / 'add8_core.py.ir.json'}"},
        "Author": {"out/add8_core.ir.json": f"@{C / 'add8_core.ir.json'}"},
        "Verifier": {"out/test_add8.py": f"@{C / 'tb_add8.py'}"},
    }
    roles = _roles(tmp_path, files)
    roles.author_langs = ("sv", "py")
    rep = Run(tmp_path / "run", C / "add8.spec.md", roles, isolate=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:3000]
    assert all(c["status"] == "pass" for c in rep["candidates"].values())
    eq = list((tmp_path / "run" / "verify").glob("*_c1_*/pyequiv_add8_core/pyequiv_result.json"))
    assert eq and json.loads(eq[0].read_text())["ok"]
    assert not any(r["code"] in ("CANDIDATE_DIFF", "PY_EQUIV") for r in rep["review"])


def test_a_repair_that_makes_grading_worse_is_undone(tmp_path):
    """Mismatch counts 14 → 1908 → pass: the second Repair starts from the code that had 14."""
    files = _files(tmp_path)
    core = json.loads(files["Author"]["out/axis_adapter_core.ir.json"])
    block = next(b for b in core["blocks"] if b["kind"] == "comb")
    for r, tail in (("|__r1", "// two"), ("", "// one")):   # the fake agent takes the first key that matches
        files[f"Repair{r}"] = {"out/patches.json": json.dumps([{"op": "set", "target": f"blocks/{block['id']}", "field": "body",
                                                                "value": block["body"] + "\n" + tail}])}
    counts = [14, 1908, 14]

    def external_tb(sv_files, top, eval_dir):
        if not counts:
            return {"ok": True}
        return {"ok": False, "stage": "sim", "log_tail": "wrong outputs", "mismatches": [{"output": "q", "mismatches": counts.pop(0)}]}

    roles = _roles(tmp_path, files)
    roles.counts["author"] = 1
    run = tmp_path / "run"
    rep = Run(run, SPEC, roles, isolate=False, external_tb=external_tb, co_verify=False).execute()
    assert "REVERTED" in [r["code"] for r in rep["review"]], json.dumps(rep, ensure_ascii=False)[:2000]
    second = json.loads((run / "work" / "repair__axis_adapter_core__c0__r1" / "ir.json").read_text())
    assert "// one" not in json.dumps(second)


def test_the_same_grading_failure_twice_asks_for_a_ruling(tmp_path):
    """A Repair that changes nothing at grading: the next one gets the judge's ruling."""
    files = _files(tmp_path)
    core = json.loads(files["Author"]["out/axis_adapter_core.ir.json"])
    block = next(b for b in core["blocks"] if b["kind"] == "comb")
    for r, tail in (("|__r1", "// two"), ("", "// one")):   # the fake agent takes the first key that matches
        files[f"Repair{r}"] = {"out/patches.json": json.dumps([{"op": "set", "target": f"blocks/{block['id']}", "field": "body",
                                                                "value": block["body"] + "\n" + tail}])}
    files["Arbiter|judge"] = {"out/judgment.json": json.dumps({"verdict": "code_wrong", "reqs": ["ADP-01"], "reason": "r", "fix": "count beats"})}
    seen = []

    def external_tb(sv_files, top, eval_dir):
        seen.append(top)
        return {"ok": True} if len(seen) > 2 else {"ok": False, "stage": "sim", "log_tail": "check 1: expected 1 actual 0"}

    roles = _roles(tmp_path, files)
    roles.counts["author"] = 1
    run = tmp_path / "run"
    rep = Run(run, SPEC, roles, isolate=False, external_tb=external_tb, co_verify=False).execute()
    assert rep["status"] == "pass", json.dumps(rep, ensure_ascii=False)[:2000]
    given = json.loads((run / "work" / "repair__axis_adapter_core__c0__r1" / "failure.json").read_text())
    assert given["judgment"]["fix"] == "count beats"
    assert "judgment" not in json.loads((run / "work" / "repair__axis_adapter_core__c0__r0" / "failure.json").read_text())
