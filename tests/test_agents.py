"""P4: 작업 실행기, 역할 설정, 에이전트 도구 CLI."""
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
    return Task("author", "author/x/c0", "과제", inputs={"input.txt": "원본"}, tools=False, outputs=["out/result.txt"],
                isolate=False, **kw)  # 가짜 agent는 저장소 안의 파이썬과 스크립트를 쓰므로 격리 없이


def test_task_collects_outputs_and_records(tmp_path):
    r = run_task(_cfg("task_write"), _task(), tmp_path / "w")
    assert r.ok and r.outputs == {"out/result.txt": str(tmp_path / "w" / "out" / "result.txt")} and r.violations == []
    rec = json.loads((tmp_path / "w" / ".task.json").read_text())
    assert rec["role"] == "author" and rec["runs"][0]["returncode"] == 0


def test_task_rejects_writes_outside_scope(tmp_path):
    r = run_task(_cfg("task_escape"), _task(), tmp_path / "w")
    assert not r.ok and r.violations == ["수정: input.txt"]


def test_snapshot_ignores_simulator_build_outputs(tmp_path):
    """에이전트가 돌린 시뮬레이터의 빌드 산출물은 쓰기 범위 위반이 아니다 (RTLLM adder_pipe_64bit)."""
    from pipeline.agents.runner import scope_violations, snapshot

    (tmp_path / "ir.json").write_text("{}")
    before = snapshot(tmp_path, ("out/",))
    for rel in ("build/sim/Vtop.cpp", "obj_dir/Vtop.mk", "sim_build/x.o", "results.xml"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x")
    (tmp_path / "notes.txt").write_text("x")
    assert scope_violations(before, snapshot(tmp_path, ("out/",))) == ["추가: notes.txt"]


def test_verifier_check_rejects_harness_api_misuse():
    """번들이 없는 블록에서 h.send/h.set_ready에 단독 포트 이름을 넘기면 시뮬레이션 전에 Verifier 재시도로 돌린다."""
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
    """입력 파일을 고치거나 범위 밖에 파일을 만든 시도는 되돌리고 오류를 붙여 다시 시킨다 (재시도가 남았을 때만)."""
    r = run_task(_cfg("task_escape_once"), _task(), tmp_path / "w", retries=1)
    assert r.ok and r.attempts == 2 and r.violations == [], r
    assert any("쓰기 범위 밖 변경 (되돌림): 수정: input.txt" in e for e in r.runs[0]["errors"])
    assert (tmp_path / "w" / "input.txt").read_text() == "원본" and not (tmp_path / "w" / "notes.txt").exists()
    r = run_task(_cfg("task_escape"), _task(), tmp_path / "w2", retries=1)   # 계속 고치면 마지막 시도의 위반으로 실패
    assert not r.ok and r.attempts == 2 and r.violations == ["수정: input.txt"]


def test_task_retries_with_check_errors(tmp_path):
    def check(work):
        return [] if (work / "out" / "result.txt").read_text() == "good" else ["결과가 bad임"]

    r = run_task(_cfg("task_retry"), _task(), tmp_path / "w", check=check, retries=1)
    assert r.ok and r.attempts == 2 and r.runs[0]["errors"] == ["결과가 bad임"]
    r = run_task(_cfg("task_retry"), _task(), tmp_path / "w2", check=lambda w: ["항상 실패"], retries=0)
    assert not r.ok and r.attempts == 1 and r.errors == ["항상 실패"]


def test_missing_output_is_an_error(tmp_path):
    r = run_task(_cfg("crash"), _task(), tmp_path / "w")
    assert not r.ok and r.missing == ["out/result.txt"]


def test_roles_warn_on_same_family():
    from pipeline.agents.roles import load

    roles = load()
    assert roles.agents["author"].model == "qwen3.5-9b:q4" and roles.counts["author"] == 2   # 2026-12-04 Pi + Kapitsa, 모든 역할 같은 모델
    assert roles.warnings() and "Qwen" in roles.warnings()[0]


# ---------------------------------------------------------------- 도구 CLI (작업 디렉터리에 설치된 사본)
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
    raw["ports"][1]["reset"] = "1'b1"          # 출력의 리셋값은 Author가 정함 (동결 아님)
    (w / "in/ok.json").write_text(json.dumps(raw))
    assert _pl(w, "validate", "in/ok.json", "--l1", "in/l1.json")[0] == 0
    raw["ports"][1]["type"] = "logic [1:0]"    # 포트 타입은 동결
    (w / "in/bad.json").write_text(json.dumps(raw))
    rc, out = _pl(w, "validate", "in/bad.json", "--l1", "in/l1.json")
    assert rc == 1 and any("[동결] ports" in e for e in out["errors"])
    (w / "in/p.json").write_text(json.dumps([{"op": "set", "target": "ports/pkt_valid", "field": "reset", "value": "1"}]))
    rc, out = _pl(w, "patch", "in/ir.json", "in/p.json")
    assert rc == 1 and out["rejected"]
    out = _pl(w, "spec", "in/spec.md", "TR-07", "FR-99")[1]
    assert out["unknown"] == ["FR-99"] and out["requirements"][0]["text"].startswith("Bus Available")
    assert "blocks/k_cnt" in _pl(w, "fanin", "in/ir.json", "pkt_valid")[1]["nodes"]
    assert "module pkt_parser" in _pl(w, "emit", "in/ir.json")[1]["sv"]
    assert (w / _pl(w, "harness", "in/l1.json", "-o", "out/tb")[1]["harness"]).exists()
    (w / "out/model.py").write_text("class Model:\n    def on_input(self, s, t):\n        return [('pkt_valid', {'pkt_valid': 1})]\n")
    assert _pl(w, "model", "out/model.py", "in/l1.json", "--n", "20")[1] == {"ok": True, "inputs": 20, "skipped": 0, "expected_outputs": {"pkt_valid": 20}}
    (w / "out/bad_model.py").write_text("class Model:\n    def on_input(self, s, t):\n        return 1/0\n")
    assert _pl(w, "model", "out/bad_model.py", "in/l1.json")[1]["ok"] is False
    assert len((w / ".tools.log").read_text().splitlines()) == 10


def test_model_check_without_input_bundles(tmp_path):
    # 단독 포트만 있는 블록(fn_top, od_top): 넣을 트랜잭션이 없어도 실패가 아니고, 테스트가 import하는 harness/를 찾는다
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


# ---------------------------------------------------------------- 격리
import shutil  # noqa: E402

import pytest  # noqa: E402

from pipeline.agents.runner import IsolationUnavailable, isolate, sandbox_profile  # noqa: E402
from pipeline.agents.task import deny_paths, readonly_paths  # noqa: E402


def test_workdir_inside_repo_is_refused():
    t = Task("author", "t", "x", tools=False)
    with pytest.raises(ValueError):
        run_task(_cfg("task_write"), t, ROOT / "build" / "isolation_test")


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="macOS sandbox-exec 없음")
def test_sandbox_blocks_repo_and_sibling_candidates(tmp_path):
    run = tmp_path / "run"
    (run / "author_c1").mkdir(parents=True)
    (run / "author_c1" / "answer.ir.json").write_text("정답")
    me = run / "author_c0"
    me.mkdir()
    cmd = ["/bin/sh", "-c", f"cat {ROOT}/README.md; cat {run}/author_c1/answer.ir.json; echo ok > {me}/w.txt && echo own-ok"]
    p = subprocess.run(isolate(cmd, [ROOT, run], [me]), capture_output=True, text=True)
    assert "own-ok" in p.stdout and "정답" not in p.stdout
    assert "README.md: Operation not permitted" in p.stderr and "answer.ir.json: Operation not permitted" in p.stderr


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="macOS sandbox-exec 없음")
def test_deny_paths_cover_datasets_and_sibling_repos(tmp_path, monkeypatch):
    """패키지가 저장소 하위 폴더(src/x)여도 저장소의 데이터셋, 형제 저장소, CHIPDEPT_DENY를 막고 .venv는 읽게 둔다."""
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


# ---------------------------------------------------------------- 차분 검사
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
    """Claude Code의 세션 한도 안내는 Repair 실패가 아니라 사용량 한도로 멈춰야 한다 (P8a async_fifo)."""
    with pytest.raises(QuotaExceeded):
        run_task(_cfg("quota_cc"), _task(), tmp_path / "w", retries=1)


def test_claude_code_hour_limit_is_quota(tmp_path):
    """시간 단위 한도 안내도 에이전트 실패가 아니라 사용량 한도로 멈춰야 한다."""
    with pytest.raises(QuotaExceeded):
        run_task(_cfg("quota_cc_hours"), _task(), tmp_path / "w", retries=1)


def test_architect_rejects_packed_word_between_modules():
    """하위 모듈끼리 여러 필드를 묶은 워드를 넘기면 거부한다. 자식 파라미터 하나에 합을 바인딩해 숨겨도 잡는다 (P8a async_fifo)."""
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
    assert len(errs) == 2 and all("[묶음 워드]" in e for e in errs)
    kids["w"]["ports"][0]["type"] = kids["r"]["ports"][0]["type"] = "logic [DW-1:0]"   # 필드 하나
    top["instances"][1]["params"] = {"WW": "DW"}
    kids["r"]["ports"][0]["type"] = "logic [WW-1:0]"
    assert packed_ports(top, kids) == []


def test_architect_contracts_and_module_limit(tmp_path):
    """하위 모듈끼리 잇는 연결마다 계약(carries, timing)이 있어야 하고, 계약은 그 연결의 양쪽 모듈에게 간다.
    max_modules(P11 R6 재생성)를 넘으면 거부한다."""
    from pipeline.agents import architect

    top = {"instances": [{"name": "u_a", "module": "a"}, {"name": "u_b", "module": "b"}, {"name": "u_c", "module": "c"}],
           "connections": [{"id": "c1", "from": "self.s", "to": "u_a.s"}, {"id": "c2", "from": "u_a.m", "to": "u_b.s"},
                           {"id": "c3", "from": "u_b.m", "to": "self.m"}]}
    assert architect.sibling_links(top) == [("u_a.m", "u_b.s")]
    errs = architect.contract_errors(top, [])
    assert len(errs) == 1 and "u_a.m → u_b.s" in errs[0]
    ok = [{"from": "u_a.m", "to": "u_b.s", "carries": "디코드한 바이트", "timing": "a는 입력 다음 사이클, ready는 조합 아님"}]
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
    assert not any("하위 모듈(role module)" in e for e in architect.check(l1)(work))
    assert any("하위 모듈(role module)이 2개" in e for e in architect.check(l1, max_modules=1)(work))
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
    """제공 셀과 같은 이름의 하위 모듈은 external(셀 파일)로 바뀌고, 방출 목록에는 셀 파일 하나만 들어간다."""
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
    """기본은 단일 모듈: 인스턴스 없는 Block Top은 로직을 가질 수 있고 Author가 직접 쓴다. 인스턴스가 있으면 로직을 둘 수 없다."""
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
    # Repair는 단일 모듈 Block Top의 동작을 고칠 수 있다
    fix = [{"op": "set", "target": "blocks/b0", "field": "body", "value": "t = a;"}]
    assert apply_patches(authored, fix).ok
    assert not apply_patches(wrapper, fix).ok
    child = {"m": {"module": "m"}}
    assert authored_children({**l1, "instances": wrapper["instances"]}, child) is child
