"""P4: task runner, role settings, agent tool CLI."""
import json
import re
import subprocess
import sys
from pathlib import Path

from pipeline.agents.runner import AgentConfig
from pipeline.agents.task import QuotaExceeded, Task, prepare, run_task
from test_pipeline import LIB, ROOT

FAKE = str(ROOT / "tests" / "fake_agent.py")


def _cfg(mode, **env):
    return AgentConfig("fake", "Test", "fake", [sys.executable, FAKE], "m", env={"FAKE_MODE": mode, **env}, timeout_s=120)


def _task(**kw):
    return Task("author", "author/x/c0", "task", inputs={"input.txt": "original"}, tools=False, outputs=["out/result.txt"],
                isolate=False, **kw)  # the fake agent uses Python and scripts inside the repository, so no isolation


def test_task_collects_outputs_and_records(tmp_path):
    r = run_task(_cfg("task_write"), _task(), tmp_path / "w")
    assert r.ok and r.outputs == {"out/result.txt": str(tmp_path / "w" / "out" / "result.txt")} and r.violations == []
    rec = json.loads((tmp_path / "w" / ".task.json").read_text())
    assert rec["role"] == "author" and rec["runs"][0]["returncode"] == 0


def test_task_rejects_writes_outside_scope(tmp_path):
    r = run_task(_cfg("task_escape"), _task(), tmp_path / "w")
    assert not r.ok and r.violations == ["modified: input.txt"]


def test_snapshot_ignores_simulator_build_outputs(tmp_path):
    """Build outputs of a simulator the agent ran are not a write scope violation (RTLLM adder_pipe_64bit)."""
    from pipeline.agents.runner import scope_violations, snapshot

    (tmp_path / "ir.json").write_text("{}")
    before = snapshot(tmp_path, ("out/",))
    for rel in ("build/sim/Vtop.cpp", "obj_dir/Vtop.mk", "sim_build/x.o", "results.xml"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x")
    (tmp_path / "notes.txt").write_text("x")
    assert scope_violations(before, snapshot(tmp_path, ("out/",))) == ["added: notes.txt"]


def test_verifier_check_rejects_harness_api_misuse():
    """Passing a lone port name to h.send/h.set_ready in a block without bundles turns into a Verifier retry before simulation."""
    import ast
    from pipeline.agents.verifier import api_misuse

    l1 = json.loads((ROOT / "tests" / "fixtures" / "flag_top" / "pipe2.ir.json").read_text())
    good = (ROOT / "tests" / "sim" / "tb_pipe2_h.py").read_text().split("@cocotb.test()\nasync def api_misuse")[0]
    assert api_misuse(ast.parse(good), l1) == []
    bad = good + '\nh.send("op", {"a": 1})\nh.set_ready("sum", [1])\nh.flag_output("r", "o_en", ["nope"])\nh.add_property("x", "clk", f)\n'
    errs = api_misuse(ast.parse(bad), l1)
    assert [re.search(r"h\.\w+\('[^']*'\)", e).group(0) for e in errs] == [
        "h.send('op')", "h.set_ready('sum')", "h.flag_output('nope')", "h.add_property('clk')"], errs


def test_task_restores_stray_writes_and_retries(tmp_path):
    """An attempt that edited input files or made files outside the scope is reverted and rerun with the error attached (only if retries remain)."""
    r = run_task(_cfg("task_escape_once"), _task(), tmp_path / "w", retries=1)
    assert r.ok and r.attempts == 2 and r.violations == [], r
    assert any("change outside the write scope (reverted): modified: input.txt" in e for e in r.runs[0]["errors"])
    assert (tmp_path / "w" / "input.txt").read_text() == "original" and not (tmp_path / "w" / "notes.txt").exists()
    r = run_task(_cfg("task_escape"), _task(), tmp_path / "w2", retries=1)   # if it keeps editing, fails with the violation of the last attempt
    assert not r.ok and r.attempts == 2 and r.violations == ["modified: input.txt"]


def test_task_retries_with_check_errors(tmp_path):
    def check(work):
        return [] if (work / "out" / "result.txt").read_text() == "good" else ["the result is bad"]

    r = run_task(_cfg("task_retry"), _task(), tmp_path / "w", check=check, retries=1)
    assert r.ok and r.attempts == 2 and r.runs[0]["errors"] == ["the result is bad"]
    r = run_task(_cfg("task_retry"), _task(), tmp_path / "w2", check=lambda w: ["always fails"], retries=0)
    assert not r.ok and r.attempts == 1 and r.errors == ["always fails"]


def test_missing_output_is_an_error(tmp_path):
    r = run_task(_cfg("crash"), _task(), tmp_path / "w")
    assert not r.ok and r.missing == ["out/result.txt"]


def test_roles_warn_on_same_family():
    from pipeline.agents.roles import load

    roles = load()
    assert roles.agents["author"].model == "qwen3.5-9b:q4" and roles.counts["author"] == 2   # 2026-12-04 Pi + Kapitsa, same model for all roles
    assert roles.warnings() and "Qwen" in roles.warnings()[0]


# ---------------------------------------------------------------- tool CLI (copy installed in the work directory)
def _installed(tmp_path):
    w = tmp_path / "w"
    raw = LIB["pkt_parser"].raw
    l1 = {k: raw[k] for k in ("module", "role", "params", "domains", "ports")}
    prepare(Task("author", "t", "x", inputs={"in/ir.json": json.dumps(raw), "in/l1.json": json.dumps(l1),
                                              "in/spec.md": (ROOT / "examples/i3c_basic_controller/spec.md").read_text()}), w)
    return w


def _pl(w, *args):
    p = subprocess.run([sys.executable, "tools/pl.py", *args], cwd=w, capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout)


def test_tools_cli_in_workdir(tmp_path):
    w = _installed(tmp_path)
    assert _pl(w, "validate", "in/ir.json", "--l1", "in/l1.json") == (0, {"ok": True, "errors": [], "warnings": []})
    raw = json.loads((w / "in/ir.json").read_text())
    raw["ports"][1]["reset"] = "1'b1"          # the output reset value is decided by the Author (not frozen)
    (w / "in/ok.json").write_text(json.dumps(raw))
    assert _pl(w, "validate", "in/ok.json", "--l1", "in/l1.json")[0] == 0
    raw["ports"][1]["type"] = "logic [1:0]"    # port types are frozen
    (w / "in/bad.json").write_text(json.dumps(raw))
    rc, out = _pl(w, "validate", "in/bad.json", "--l1", "in/l1.json")
    assert rc == 1 and any("[frozen] ports" in e for e in out["errors"])
    (w / "in/p.json").write_text(json.dumps([{"op": "set", "target": "ports/pkt_valid", "field": "reset", "value": "1"}]))
    rc, out = _pl(w, "patch", "in/ir.json", "in/p.json")
    assert rc == 1 and out["rejected"]
    out = _pl(w, "spec", "in/spec.md", "TR-07", "FR-99")[1]
    assert out["unknown"] == ["FR-99"] and out["requirements"][0]["text"].startswith("The Bus Available")
    assert "blocks/k_cnt" in _pl(w, "fanin", "in/ir.json", "pkt_valid")[1]["nodes"]
    assert "module pkt_parser" in _pl(w, "emit", "in/ir.json")[1]["sv"]
    assert (w / _pl(w, "harness", "in/l1.json", "-o", "out/tb")[1]["harness"]).exists()
    (w / "out/model.py").write_text("class Model:\n    def on_input(self, s, t):\n        return [('pkt_valid', {'pkt_valid': 1})]\n")
    assert _pl(w, "model", "out/model.py", "in/l1.json", "--n", "20")[1] == {"ok": True, "inputs": 20, "skipped": 0, "expected_outputs": {"pkt_valid": 20}}
    (w / "out/bad_model.py").write_text("class Model:\n    def on_input(self, s, t):\n        return 1/0\n")
    assert _pl(w, "model", "out/bad_model.py", "in/l1.json")[1]["ok"] is False
    assert len((w / ".tools.log").read_text().splitlines()) == 10


def test_model_check_without_input_bundles(tmp_path):
    # blocks with lone ports only (fn_top, od_top): not a failure even with no transactions to feed, and the harness/ the test imports is found
    w = _installed(tmp_path)
    (w / "in/fn.json").write_text((ROOT / "tests/fixtures/v1ext/fn_mod.ir.json").read_text())
    (w / "in/harness").mkdir()
    (w / "in/harness/fn_harness.py").write_text("X = 1\n")
    (w / "out/m.py").write_text("import fn_harness\n\nclass Model:\n    pass\n")
    out = _pl(w, "model", "out/m.py", "in/fn.json")[1]
    assert out["ok"] is True and out["inputs"] == 0


def test_agent_can_call_tools(tmp_path):
    raw = LIB["pkt_parser"].raw
    t = Task("author", "t", "x", inputs={"in/ir.json": json.dumps(raw)}, outputs=["out/result.txt"], isolate=False)
    r = run_task(_cfg("task_tools"), t, tmp_path / "w")
    assert r.ok and json.loads(Path(r.outputs["out/result.txt"]).read_text())["ok"] is True


# ---------------------------------------------------------------- isolation
import shutil  # noqa: E402

import pytest  # noqa: E402

from pipeline.agents.runner import IsolationUnavailable, isolate, sandbox_profile  # noqa: E402
from pipeline.agents.task import deny_paths, readonly_paths  # noqa: E402


def test_workdir_inside_repo_is_refused():
    t = Task("author", "t", "x", tools=False)
    with pytest.raises(ValueError):
        run_task(_cfg("task_write"), t, ROOT / "build" / "isolation_test")


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="no macOS sandbox-exec")
def test_sandbox_blocks_repo_and_sibling_candidates(tmp_path):
    run = tmp_path / "run"
    (run / "author_c1").mkdir(parents=True)
    (run / "author_c1" / "answer.ir.json").write_text("secret-answer")
    me = run / "author_c0"
    me.mkdir()
    cmd = ["/bin/sh", "-c", f"cat {ROOT}/README.md; cat {run}/author_c1/answer.ir.json; echo ok > {me}/w.txt && echo own-ok"]
    p = subprocess.run(isolate(cmd, [ROOT, run], [me]), capture_output=True, text=True)
    assert "own-ok" in p.stdout and "secret-answer" not in p.stdout
    assert "README.md: Operation not permitted" in p.stderr and "answer.ir.json: Operation not permitted" in p.stderr


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="no macOS sandbox-exec")
def test_deny_paths_cover_datasets_and_sibling_repos(tmp_path, monkeypatch):
    """Even if the package is a subfolder of a repository (src/x), block the repository's datasets, sibling repositories and CHIPDEPT_DENY and leave .venv readable."""
    proj = tmp_path / "proj"
    for rel in ("repo/.git", "repo/src/x", "repo/build/datasets", "repo/.venv", "sibling", "extra"):
        (proj / rel).mkdir(parents=True)
    for rel in ("repo/build/datasets/gold.v", "repo/.venv/ok", "sibling/gold.v", "extra/gold.v"):
        (proj / rel).write_text("SECRET" if rel.endswith("gold.v") else "venv-ok")
    me = tmp_path / "me"
    me.mkdir()
    monkeypatch.setenv("CHIPDEPT_DENY", str(proj / "extra"))
    monkeypatch.setenv("VIRTUAL_ENV", str(proj / "repo/.venv"))
    deny = deny_paths(proj / "repo/src/x")
    cmd = ["/bin/sh", "-c", f"cat {proj}/repo/build/datasets/gold.v {proj}/sibling/gold.v {proj}/extra/gold.v; "
                            f"cat {proj}/repo/.venv/ok; echo x > {proj}/repo/.venv/new; echo ok > w.txt && echo own-ok"]
    p = subprocess.run(isolate(cmd, deny, [me], readonly_paths(deny)), cwd=me, capture_output=True, text=True)
    assert "own-ok" in p.stdout and "venv-ok" in p.stdout and "SECRET" not in p.stdout
    assert p.stderr.count("Operation not permitted") == 4


def test_deny_paths_never_include_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / "repo/.git").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    deny = deny_paths(home / "repo")
    assert (home / "repo").resolve() in deny and home.resolve() not in deny


def test_profile_and_missing_isolation(monkeypatch):
    prof = sandbox_profile([Path("/a")], [Path("/a/b")])
    assert prof.index('(deny file-read* file-write* (subpath "/a"))') < prof.index('(allow file-read* file-write* (subpath "/a/b"))')
    monkeypatch.setattr("pipeline.agents.runner.sys.platform", "linux")
    with pytest.raises(IsolationUnavailable):
        isolate(["true"], [], [])


# ---------------------------------------------------------------- differential check
def test_verifier_and_candidate_diff(tmp_path):
    from pipeline.scheduler.run import candidate_diff, verifier_diff

    raw = LIB["pkt_parser"].raw
    l1 = {k: raw[k] for k in ("module", "role", "params", "domains", "ports")}
    a, b = tmp_path / "va.py", tmp_path / "vb.py"
    a.write_text("class Model:\n    def on_input(self, s, t):\n        return [('pkt_valid', {'pkt_valid': 1})] if t['s_data'] == 0xA5 else []\n")
    b.write_text("class Model:\n    def on_input(self, s, t):\n        return [('pkt_valid', {'pkt_valid': 1})] if t['s_data'] == 0x5A else []\n")
    assert verifier_diff([str(a), str(a)], l1) is None
    assert "s_data" in verifier_diff([str(a), str(b)], l1)
    for name, outs in (("c0", {"m": [{"x": 1}]}), ("c1", {"m": [{"x": 1}]}), ("c2", {"m": [{"x": 2}]})):
        (tmp_path / name).mkdir()
        (tmp_path / name / "t1.result.json").write_text(json.dumps({"outputs": outs}))
    assert candidate_diff([[str(tmp_path / "c0")], [str(tmp_path / "c1")]]) is None
    assert candidate_diff([[str(tmp_path / "c0")], [str(tmp_path / "c2")]]) == "t1"


def test_claude_code_session_limit_is_quota(tmp_path):
    """Claude Code's session limit notice must stop as a usage limit, not a Repair failure (P8a async_fifo)."""
    with pytest.raises(QuotaExceeded):
        run_task(_cfg("quota_cc"), _task(), tmp_path / "w", retries=1)


def test_claude_code_hour_limit_is_quota(tmp_path):
    """An hourly limit notice must also stop as a usage limit, not an agent failure."""
    with pytest.raises(QuotaExceeded):
        run_task(_cfg("quota_cc_hours"), _task(), tmp_path / "w", retries=1)


def test_unreachable_api_pauses_like_a_limit(tmp_path):
    """A network outage must pause the run, not record every running problem as failed."""
    with pytest.raises(QuotaExceeded):
        run_task(_cfg("quota_offline"), _task(), tmp_path / "w", retries=1)


def test_architect_rejects_packed_word_between_modules():
    """Passing a word bundling several fields between child modules is rejected. Also caught when hidden by binding the sum to one child parameter (P8a async_fifo)."""
    from pipeline.agents.architect import packed_ports

    def mod(name, port, typ, d, params=()):
        return {"module": name, "role": "module", "params": [{"name": p, "type": "int", "default": "8"} for p in params],
                "ports": [{"name": port, "dir": d, "type": typ, "domain": "sys"}]}
    top = {"module": "t", "params": [{"name": "DW", "type": "int", "default": "8"}, {"name": "IW", "type": "int", "default": "4"}],
           "instances": [{"name": "u_w", "module": "w", "params": {"DW": "DW", "IW": "IW"}},
                         {"name": "u_r", "module": "r", "params": {"WW": "DW+IW+1"}}],
           "connections": [{"id": "c", "from": "u_w.word", "to": "u_r.word"}]}
    kids = {"w": mod("w", "word", "logic [DW+IW:0]", "output", ("DW", "IW")), "r": mod("r", "word", "logic [WW-1:0]", "input", ("WW",))}
    errs = packed_ports(top, kids)
    assert len(errs) == 2 and all("[bundled word]" in e for e in errs)
    kids["w"]["ports"][0]["type"] = kids["r"]["ports"][0]["type"] = "logic [DW-1:0]"   # one field
    top["instances"][1]["params"] = {"WW": "DW"}
    kids["r"]["ports"][0]["type"] = "logic [WW-1:0]"
    assert packed_ports(top, kids) == []


def test_architect_contracts_and_module_limit(tmp_path):
    """Every connection between child modules needs a contract (carries, timing), and the contract goes to the modules on both sides.
    Exceeding max_modules (P11 R6 regeneration) is rejected."""
    from pipeline.agents import architect

    top = {"instances": [{"name": "u_a", "module": "a"}, {"name": "u_b", "module": "b"}, {"name": "u_c", "module": "c"}],
           "connections": [{"id": "c1", "from": "self.s", "to": "u_a.s"}, {"id": "c2", "from": "u_a.m", "to": "u_b.s"},
                           {"id": "c3", "from": "u_b.m", "to": "self.m"}]}
    assert architect.sibling_links(top) == [("u_a.m", "u_b.s")]
    errs = architect.contract_errors(top, [])
    assert len(errs) == 1 and "u_a.m → u_b.s" in errs[0]
    ok = [{"from": "u_a.m", "to": "u_b.s", "carries": "decoded byte", "timing": "a: cycle after the input, ready is not combinational"}]
    assert architect.contract_errors(top, ok) == []
    assert "timing" in architect.contract_errors(top, [{**ok[0], "timing": " "}])[0]
    assert architect.contracts_for(ok, top, "b") == ok and architect.contracts_for(ok, top, "c") == []

    work = tmp_path / "w"
    (work / "out" / "ir").mkdir(parents=True)
    rx = json.loads((ROOT / "tests" / "fixtures" / "pkt_rx_top.ir.json").read_text())
    parser = json.loads((ROOT / "tests" / "fixtures" / "pkt_parser.ir.json").read_text())
    l1 = {k: rx[k] for k in ("module", "role", "params", "domains", "ports")}
    (work / "out" / "ir" / "pkt_rx_top.ir.json").write_text(json.dumps(rx))
    (work / "out" / "ir" / "pkt_parser.ir.json").write_text(json.dumps(parser))
    (work / "out" / "ir" / "pkt_extra.ir.json").write_text(json.dumps({**parser, "module": "pkt_extra"}))
    (work / "out" / "assumptions.json").write_text(json.dumps({"assumptions": [{"text": "x", "affects": []}]}))
    assert not any("submodules (role module)" in e for e in architect.check(l1)(work))
    assert any("there are 2 submodules (role module)" in e for e in architect.check(l1, max_modules=1)(work))
    assert "at most 1 submodules" in architect.make_task("architect", l1, ROOT / "IMPLEMENTATION.md", max_modules=1).text
    assert "Use at most" not in architect.make_task("architect", l1, ROOT / "IMPLEMENTATION.md").text


def test_author_gets_contracts():
    from pipeline.agents import author

    l1 = json.loads((ROOT / "tests" / "fixtures" / "pkt_parser.ir.json").read_text())
    c = [{"from": "u_a.m", "to": "u_parser.s", "carries": "x", "timing": "y"}]
    t = author.make_task("author/pkt_parser/c0", l1, ROOT / "IMPLEMENTATION.md", contracts=c)
    assert json.loads(t.inputs["contracts.json"])["contracts"] == c and "contracts.json" in t.text
    assert "contracts.json" not in author.make_task("author/pkt_parser/c0", l1, ROOT / "IMPLEMENTATION.md").inputs


def test_emit_lib_uses_cell_for_external_and_reuse_cells(tmp_path):
    """A child with the same name as a provided cell becomes external (cell file), and only one cell file goes into the emission list."""
    from pipeline.scheduler.run import cell_modules, emit_lib
    cell = tmp_path / "data_mem.v"
    cell.write_text("module data_mem(input clk, input [3:0] a, output [7:0] d);\n  assign d = 8'd0;\nendmodule\n")
    assert cell_modules([cell]) == {"data_mem": cell.resolve()}
    ext = {"module": "data_mem", "role": "external", "rtl_files": [str(cell)], "params": [], "domains": [],
           "ports": [{"name": "clk", "dir": "input", "type": "logic"}, {"name": "a", "dir": "input", "type": "logic [3:0]"},
                     {"name": "d", "dir": "output", "type": "logic [7:0]"}]}
    files, _ = emit_lib({"data_mem": ext}, tmp_path / "rtl", [cell])
    assert [Path(f).resolve() for f in files] == [cell.resolve()]


def test_single_module_block_top_is_authored_and_not_frozen_by_its_signals(tmp_path):
    """Default is a single module: a Block Top without instances may hold logic and the Author writes it directly. With instances logic is not allowed."""
    from pipeline.agents import architect
    from pipeline.ir.model import Module
    from pipeline.patch.apply import apply as apply_patches
    from pipeline.scheduler.run import authored_children
    from pipeline.validator.checks import errors, validate
    from pipeline.validator.structure import frozen_scope, v11_frozen
    l1 = {"module": "inv", "role": "block_top", "params": [], "domains": [],
          "ports": [{"name": "a", "dir": "input", "type": "logic", "domain": None},
                    {"name": "y", "dir": "output", "type": "logic", "domain": None}]}
    (tmp_path / "out" / "ir").mkdir(parents=True)
    (tmp_path / "out" / "ir" / "inv.ir.json").write_text(json.dumps(l1), encoding="utf-8")
    (tmp_path / "out" / "assumptions.json").write_text('{"assumptions": [{"text": "one module", "affects": []}]}', encoding="utf-8")
    assert architect.check(l1)(tmp_path) == []
    kids = authored_children(l1, {})
    assert list(kids) == ["inv"] and kids["inv"]["role"] == "block_top"

    body = {"id": "b0", "kind": "comb", "reads": ["a"], "writes": ["t"], "body": "t = !a;"}
    out = {"id": "b1", "kind": "comb", "reads": ["t"], "writes": ["y"], "body": "y = t;"}
    authored = {**l1, "ports": [l1["ports"][0], {**l1["ports"][1], "kind": "wire"}],
                "signals": [{"name": "t", "kind": "wire", "type": "logic"}], "blocks": [body, out]}
    assert errors(validate(Module(authored), {})) == []
    assert v11_frozen({"inv": Module(authored)}, frozen_scope({"inv": Module(l1)})) == []

    wrapper = {**authored, "instances": [{"name": "u", "module": "m", "params": {}, "domain_map": {}}]}
    assert any(i.stage == "V1" for i in errors(validate(Module(wrapper), {}, upto=1)))
    # Repair can fix the behavior of a single-module Block Top
    fix = [{"op": "set", "target": "blocks/b0", "field": "body", "value": "t = a;"}]
    assert apply_patches(authored, fix).ok
    assert not apply_patches(wrapper, fix).ok
    child = {"m": {"module": "m"}}
    assert authored_children({**l1, "instances": wrapper["instances"]}, child) is child
