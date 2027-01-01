"""Evidence from the grading run: judge IDs, CVDP exceptions and build errors, the trace target and process cleanup."""
from __future__ import annotations

import inspect
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from experiments.bench.adapters import chipverilog, cvdp
from experiments.bench.common import proc, runner
from pipeline.agents import arbiter

ROOT = Path(__file__).resolve().parents[1]


def test_judge_accepts_question_and_scenario_ids(tmp_path):
    spec = ROOT / "tests" / "golden" / "axis_adapter" / "block_spec.md"
    (tmp_path / "out").mkdir()
    (tmp_path / arbiter.JUDGE_OUT).write_text(json.dumps(
        {"verdict": "code_wrong", "reqs": ["ADP-01", "Q-01", "section 5"], "reason": "r", "fix": "f"}))
    assert arbiter.check_judge(spec)(tmp_path) == []


def test_cvdp_diagnosis_keeps_the_exception():
    out = ('    raise AttributeError(f"{self._path} contains no child object named {name}")\n'
           "  AttributeError: top contains no child object named reset\nFAILED test_runner.py::test_top\n")
    diag, stage = cvdp.diagnose(out, [])
    assert "AttributeError: top contains no child object named reset" in diag and "raise " not in diag
    assert stage == "sim"


def test_cvdp_build_error_in_a_harness_log_is_a_compile_failure(tmp_path):
    log = tmp_path / "sim.log"
    log.write_text("/x/top.sv:12: error: Unable to bind wire/reg/memory `q'\n1 error(s) during elaboration.\n")
    diag, stage = cvdp.diagnose("FAILED test_runner.py::test_top\n", [log])
    assert stage == "compile" and "Unable to bind" in diag


def test_trace_is_recorded_in_the_design_not_in_its_wrapper():
    assert "dut_trace.collect(item, sv_files, item.top," in inspect.getsource(runner.run_and_score)


@pytest.mark.skipif(os.name != "posix", reason="process groups")
def test_timeout_stops_child_processes(tmp_path):
    pid_file = tmp_path / "pid"
    code = ("import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            f"open({str(pid_file)!r}, 'w').write(str(p.pid)); time.sleep(60)")
    with pytest.raises(subprocess.TimeoutExpired):
        proc.run_group([sys.executable, "-c", code], timeout=2)
    child = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    os.kill(child, 9)
    pytest.fail("the child process survived the timeout")


def test_a_grading_tool_that_overruns_gives_no_verdict_instead_of_crashing(tmp_path, monkeypatch):
    def overrun(*_args):
        raise subprocess.TimeoutExpired("verify", 1)

    monkeypatch.setattr(chipverilog, "_verify", overrun)
    (tmp_path / "a.sv").write_text("module a; endmodule\n")
    item = SimpleNamespace(reference_rtl=[str(tmp_path / "a" / "a.v")], header_sv="", top="a", prompt_text="")
    r = chipverilog.evaluate(item, [tmp_path / "a.sv"], tmp_path / "eval")
    assert not r["ok"] and r["grader_defect"].startswith("equivalence_timeout")
