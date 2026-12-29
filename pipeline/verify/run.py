"""Verify: E1 Verilator lint, E2 Verilator sim (cocotb). Results have the same format regardless of stage.

One result is (tool, rule, file, line, message). E3 (VC SpyGlass) will be added in the same format once the in-house run template and report format are settled.
Reports from tools outside the pipeline are also converted to this format and fed to the Classifier.

If the RTL was emitted with IR SVA (`assertions`), E2 builds with `--assert`. When a property fails, the RTL prints a `[SVA] FAIL ...` line and
the simulation continues. Those lines are read from the test log, and each failed property produces one result (tool `sva`, rule `SVA_ASSERT`/`SVA_ASSUME`,
file `<module>.sv`, first word of the message is the IR node `assertions/<id>`) as a failure of that test. It is a failure even if the cocotb test passes.

    python3 -m pipeline.verify.run lint --top pkt_parser out/*.sv
    python3 -m pipeline.verify.run sim  --top pkt_parser --tests tb_pkt_parser --test-dir tests/sim out/*.sv
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

LINT_ARGS = ["-Wall", "-Wno-UNUSEDPARAM"]
_TIMESCALE = re.compile(r"^\s*`timescale\s+(\d+\s*[munpf]?s)\s*/\s*(\d+\s*[munpf]?s)", re.M)


def mixed_timescale(files: list[Path]) -> tuple[str, str] | None:
    """If only some files have `timescale, return that value (from the first). Given as the default to modules without a timescale,
    it removes Verilator TIMESCALEMOD (an error under -Wall) without a warning exception. None if all or none have it (unchanged behavior)."""
    found, missing = None, False
    for f in files:
        try:
            m = _TIMESCALE.search(Path(f).read_text(errors="replace"))
        except OSError:
            continue
        if m:
            found = found or (m.group(1).replace(" ", ""), m.group(2).replace(" ", ""))
        else:
            missing = True
    return found if found and missing else None
_VLT = re.compile(r"^%(Warning|Error)(?:-([A-Z0-9_]+))?: (?:(\S+?):(\d+):(?:\d+:)?\s*)?(.*)$")


@dataclass(frozen=True)
class Finding:
    tool: str
    rule: str
    file: str | None
    line: int | None
    message: str
    severity: str = "error"  # error | warning
    test: str | None = None  # sim results only: test name


@dataclass
class StageResult:
    stage: str               # E1 | E2 | E3
    ok: bool
    findings: list[Finding] = field(default_factory=list)
    log: str = ""            # tool output (truncated)
    coverage: dict | None = None  # when coverage=True in E2: {points, hit, ratio} per kind (T5)

    def to_dict(self) -> dict:
        return {"stage": self.stage, "ok": self.ok, "findings": [asdict(f) for f in self.findings], "log": self.log,
                "coverage": self.coverage}


def parse_verilator(text: str, tool: str = "verilator") -> list[Finding]:
    out = []
    for ln in text.splitlines():
        mo = _VLT.match(ln)
        if not mo:
            continue
        kind, rule, file, line, msg = mo.groups()
        if kind == "Error" and not rule and not file and msg.startswith("Exiting due to"):
            continue  # summary line
        out.append(Finding(tool, rule or ("ERROR" if kind == "Error" else "WARNING"), file,
                           int(line) if line else None, msg.strip(), "error" if kind == "Error" else "warning"))
    return out


def lint(files: list[Path], top: str, extra_args: list[str] | None = None) -> StageResult:
    """E1. -Wall warnings count as failures too (waivers are not used)."""
    ts = mixed_timescale(files)
    cmd = ["verilator", "--lint-only", *LINT_ARGS, *(["--timescale", "/".join(ts)] if ts else []), *(extra_args or []),
           "--top-module", top, *map(str, files)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    findings = parse_verilator(p.stderr + p.stdout)
    if p.returncode != 0 and not findings:
        findings = [Finding("verilator", "TOOL", None, None, (p.stderr or p.stdout).strip()[-2000:])]
    ok = p.returncode == 0 and not findings
    if ok:
        findings = icarus_errors(files, top, extra_args)
        ok = not findings
    return StageResult("E1", ok, findings, (p.stderr + p.stdout)[-20000:])


_IVL = re.compile(r"^(.+?):(\d+): (?:syntax )?(error|sorry)\b:? ?(.*)$", re.M)


def icarus_errors(files: list[Path], top: str, extra_args: list[str] | None = None) -> list[Finding]:
    """Compile errors of Icarus Verilog, which several grading environments use and which accepts less than Verilator. Empty without iverilog."""
    if not shutil.which("iverilog"):
        return []
    incs = [a for a in extra_args or [] if a.startswith("-I")]
    p = subprocess.run(["iverilog", "-g2012", "-DSYNTHESIS", "-tnull", "-s", top, *incs, *map(str, files)], capture_output=True, text=True, timeout=120)
    if p.returncode == 0:
        return []
    return [Finding("iverilog", "ERROR", f, int(line), msg.strip() or kind, "error") for f, line, kind, msg in _IVL.findall(p.stderr + p.stdout)]


def parse_cocotb_results(path: Path) -> tuple[int, list[Finding]]:
    """cocotb results.xml → (number of tests, failures). The rule is the exception type (AssertionError is an expected value mismatch)."""
    out, total = [], 0
    for tc in ET.parse(path).getroot().iter("testcase"):
        total += 1
        bad = tc.find("failure")
        if bad is None:
            bad = tc.find("error")
        if bad is None:
            continue
        props = {p.get("name"): p.get("value") for p in tc.iter("property")}
        line = props.get("line")
        out.append(Finding("cocotb", bad.get("type") or "Error", props.get("file"), int(line) if line else None,
                           (bad.get("message") or "").strip(), test=tc.get("name")))
    return total, out


REPO = Path(__file__).resolve().parents[2]
# T1: Verilator is 2-state and cannot see X. Randomize initial values per seed and see whether results change.
RANDOM_INIT_BUILD = ["-x-assign", "unique", "-x-initial", "unique"]
# Coverage instrumentation splits always blocks and produces combinational loop warnings (UNOPTFLAT) that do not really exist. This warning is looked at
# in the uninstrumented build and E1 (confirmed in the axis_cobs_decode porting test).
COVERAGE_BUILD = ["--coverage", "-Wno-UNOPTFLAT"]


_COV = re.compile(r"^C '(.*)' (\d+)$")


def parse_coverage(paths: list[Path]) -> dict:
    """Merge Verilator coverage.dat files into coverage per kind (line, toggle, branch, etc.) and uncovered lines."""
    points: dict[str, int] = {}
    for p in paths:
        for ln in Path(p).read_text(errors="replace").splitlines():
            mo = _COV.match(ln)
            if mo:
                points[mo.group(1)] = max(points.get(mo.group(1), 0), int(mo.group(2)))
    out: dict = {}
    for key, n in points.items():
        f = dict(x.split("\x02", 1) for x in key.split("\x01") if "\x02" in x)
        t = out.setdefault(f.get("t", "?"), {"points": 0, "hit": 0, "missed": []})
        t["points"] += 1
        if n:
            t["hit"] += 1
        elif f.get("t") != "toggle":
            t["missed"].append(f'{Path(f.get("f", "?")).name}:{f.get("l", "?")}')
    for t in out.values():
        t["ratio"] = round(t["hit"] / t["points"], 3) if t["points"] else None
        t["missed"] = sorted(set(t["missed"]))[:50]
    return out


SIM_TIMEOUT_S = float(os.environ.get("CHIPDEPT_SIM_TIMEOUT", "900"))
SVA_MARK = "[SVA] FAIL"   # same as SVA_FAIL in pipeline/emitter/sv.py
_SVA_LINE = re.compile(r"\[SVA\] FAIL module=(\S+) id=(\S+) kind=(\S+) at (\S+)")
_RUNNING = re.compile(r"running \S+?\.(\S+) \(")


def parse_sva(log: str) -> list[Finding]:
    """SVA failure lines of the test log → one result per (test, module, property). A line belongs to the test of the preceding `running <test>` line
    (the RTL calls $fflush after each report line, so the order matches the cocotb log)."""
    test, seen, out = None, {}, []
    for ln in log.splitlines():
        if mo := _RUNNING.search(ln):
            test = mo.group(1)
        elif mo := _SVA_LINE.search(ln):
            mod, aid, kind, where = mo.groups()
            key = (test, mod, aid)
            seen[key] = seen.get(key, 0) + 1
            if seen[key] == 1:
                out.append([test, mod, aid, kind, where])
    return [Finding("sva", "SVA_ASSUME" if kind == "assume" else "SVA_ASSERT", f"{mod}.sv", None,
                    f"assertions/{aid} ({mod}, {where}) {kind} failed {seen[(test, mod, aid)]} time(s)", test=test)
            for test, mod, aid, kind, where in out]


def sim(files: list[Path], top: str, test_module: str, test_dir: Path, build_dir: Path,
        build_args: list[str] | None = None, seed: int | None = None, seeds: list[int] | None = None,
        harness_dir: Path | None = None, trace: Path | None = None, env: dict[str, str] | None = None,
        timescale: tuple[str, str] | None = None, coverage: bool = False, timeout_s: float = SIM_TIMEOUT_S,
        rebuild: bool = True) -> StageResult:
    """E2. cocotb + Verilator. A build failure is also reported as a failure of this stage.

    With rebuild=False the simulator already built in build_dir is reused (when running the same RTL several times with different stimulus).
    If one seed run exceeds timeout_s seconds the simulator is killed and `SIM_TIMEOUT` reported (when the RTL hangs and the test never ends).

    Given seeds, initial values are randomized and run per seed (T1; only the Verilator seed changes, the Python random seed is fixed to seed), and if the failing tests differ by seed
    that itself is reported as a failure (`T1_INIT`). harness_dir is the directory with the generated harness, trace is the list of internal signals
    (`<module>_trace.json`). Harness results (first mismatch, trace) remain in `build_dir/tb_out/<seed>/`.
    With coverage=True, Verilator line/toggle coverage is merged over all seeds into `coverage` (T5).
    """
    from cocotb_tools.runner import get_runner

    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    build_log = build_dir / "build.log"
    runner = get_runner("verilator")
    timescale = timescale or mixed_timescale(files)   # when only cells have a timescale (same rule as lint)
    # only RTL with IR SVA is built with --assert (so checks such as unique case of the original RTL are not newly enabled)
    sva = any(SVA_MARK in Path(f).read_text(errors="replace") for f in files)
    # cocotb keeps this process's sys.path as the PYTHONPATH of the build environment. If the python3 that make calls during the build is another version,
    # it reads the wrong standard library and dies, so this interpreter's python3 is put first in PATH
    py_bin = str(Path(sys.executable).parent)
    if not os.environ.get("PATH", "").startswith(py_bin + os.pathsep):
        os.environ["PATH"] = py_bin + os.pathsep + os.environ.get("PATH", "")
    try:
        # the runner requires build to be called on the same object before test. When reusing, always=False builds only if the source changed
        runner.build(sources=[Path(f) for f in files], hdl_toplevel=top, build_dir=build_dir,
                     build_args=[*(build_args or []), "-Wno-fatal", *(["--assert"] if sva else []), *(RANDOM_INIT_BUILD if seeds else []),
                                 *(COVERAGE_BUILD if coverage else [])],
                     always=rebuild or not (build_dir / top).exists(),
                     log_file=build_log, timescale=timescale)
    except (Exception, SystemExit):
        text = build_log.read_text(errors="replace") if build_log.exists() else ""
        findings = parse_verilator(text) or [Finding("verilator", "BUILD", None, None, text.strip()[-2000:])]
        return StageResult("E2", False, findings, text[-20000:])
    paths = [str(REPO)] + ([str(Path(harness_dir).resolve())] if harness_dir else [])
    per_seed: dict[int | None, list[Finding]] = {}
    logs = []
    for s in (seeds or [seed]):
        tag = "default" if s is None else str(s)
        results, test_log = build_dir / f"results.{tag}.xml", build_dir / f"test.{tag}.log"
        results.unlink(missing_ok=True)
        env = {**(env or {}), "TB_OUT": str((build_dir / "tb_out" / tag).resolve())}
        if trace:
            env["TB_TRACE"] = str(Path(trace).resolve())
        plus = [f"+verilator+seed+{s}", "+verilator+rand+reset+2"] if seeds else []
        cov_file = build_dir / f"coverage.{tag}.dat"
        if coverage:
            cov_file.unlink(missing_ok=True)
            plus.append(f"+verilator+coverage+file+{cov_file.resolve()}")
        saved = list(sys.path)
        sys.path[:0] = paths  # the runner sets PYTHONPATH from this process's sys.path
        timed_out = threading.Event()
        # the runner runs the simulator as a subprocess. Find and kill only that process by the executable path in the build directory
        watchdog = threading.Timer(timeout_s, lambda: (timed_out.set(), subprocess.run(
            ["pkill", "-f", str((build_dir / top).resolve())], capture_output=True)))
        watchdog.start()
        try:
            # fix the cocotb (Python random) seed so the stimulus does not change with the seed.
            runner.test(hdl_toplevel=top, test_module=test_module, test_dir=Path(test_dir), build_dir=build_dir,
                        results_xml=str(results), seed=(seed if seed is not None else 1) if seeds else s,
                        log_file=test_log, extra_env=env, plusargs=plus, timescale=timescale)
        except (Exception, SystemExit):
            pass  # the runner raises if a test fails. The verdict comes from the results file.
        finally:
            watchdog.cancel()
            sys.path[:] = saved
        full_log = test_log.read_text(errors="replace") if test_log.exists() else ""
        logs.append(full_log[-20000:])
        if timed_out.is_set():
            running = re.findall(r"running \S+?\.(\S+) \(", logs[-1])
            last = running[-1] if running else None
            # if simulation time is stuck at 0, the likely cause is not slow RTL but a combinational path (loop) that does not converge
            stamps = [float(x) for x in re.findall(r"^\s*(\d+\.\d+)ns\s", logs[-1], re.M)]
            hint = (" Simulation time does not advance from 0ns: first suspect a combinational loop or a non-converging always_comb."
                    if stamps and max(stamps) == 0.0 else "")
            per_seed[s] = [Finding("cocotb", "SIM_TIMEOUT", None, None,
                                   f"stopped because it did not finish within {timeout_s:.0f} seconds (last test {last}, seed {tag}).{hint}", test=last)]
            continue
        if not results.exists():
            per_seed[s] = [Finding("cocotb", "NO_RESULTS", None, None, f"no result file (abnormal simulator exit, seed {tag})")]
            continue
        total, findings = parse_cocotb_results(results)
        if total == 0:
            findings = [Finding("cocotb", "NO_TESTS", None, None, f"no test ran in {test_module}")]
        per_seed[s] = findings + (parse_sva(full_log) if sva else [])
    findings = list(dict.fromkeys(f for fs in per_seed.values() for f in fs))
    failed_sets = {frozenset(f.test for f in fs) for fs in per_seed.values()}
    if len(failed_sets) > 1:
        detail = ", ".join(f"seed {s}: {sorted(f.test for f in fs) or 'pass'}" for s, fs in per_seed.items())
        findings.insert(0, Finding("cocotb", "T1_INIT", None, None, f"the result depends on initial values ({detail})"))
    elif seeds and trace and len(seeds) > 1 and len(json.loads(Path(trace).read_text()).get("domains", [None])) == 1:
        # with several clocks, initial value randomization also changes the clock inputs' initial values, so the phase between domains differs per seed.
        # then when outputs appear differs normally because of CDC latency, so only the failure list comparison (above) is used.
        tcfg = json.loads(Path(trace).read_text())
        diff = _compare_outputs(build_dir / "tb_out", [str(s) for s in seeds], tcfg["outputs"], tcfg.get("qualifiers", {}))
        if diff:
            findings.insert(0, Finding("cocotb", "T1_INIT", None, None, f"the outputs depend on initial values ({diff})", test=diff.split(":")[0]))
    cov = parse_coverage(sorted(build_dir.glob("coverage.*.dat"))) if coverage else None
    return StageResult("E2", not findings, findings, "\n".join(logs)[-20000:], cov)


def sim_sv(files: list[Path], top: str, tb_file: Path, build_dir: Path,
           build_args: list[str] | None = None, timeout_s: float = 60.0) -> StageResult:
    """E2 (path for self-checking SystemVerilog testbenches). Compile and run with iverilog -g2012 + vvp."""
    import shutil

    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    tb_file = Path(tb_file).resolve()
    test_name = tb_file.stem
    if not shutil.which("iverilog") or not shutil.which("vvp"):
        return StageResult("E2", False, [Finding("sv_tb", "TOOL", tb_file.name, None, "iverilog/vvp is not installed", test=test_name)])
    tb_text = tb_file.read_text(encoding="utf-8", errors="replace")
    tb_mods = re.findall(r"^\s*module\s+([A-Za-z_]\w*)", tb_text, re.M)
    tb_top = f"test_{top}" if f"test_{top}" in tb_mods else (tb_mods[0] if tb_mods else f"test_{top}")
    inc_flags = [a for a in (build_args or []) if a.startswith(("-I", "-D"))]
    vvp_bin = build_dir / "sim.vvp"
    cmd = ["iverilog", "-g2012", *inc_flags, "-s", tb_top, "-o", str(vvp_bin), *[str(Path(f).resolve()) for f in files], str(tb_file)]
    comp = subprocess.run(cmd, cwd=build_dir, capture_output=True, text=True, timeout=60)
    comp_log = comp.stdout + comp.stderr
    (build_dir / "build.log").write_text(comp_log, encoding="utf-8")
    if comp.returncode != 0:
        return StageResult("E2", False, [Finding("sv_tb", "TB_COMPILE", tb_file.name, None, comp_log.strip()[-1500:], test=test_name)],
                           comp_log[-20000:])
    sva = any(SVA_MARK in Path(f).read_text(errors="replace") for f in files)
    try:
        p = subprocess.run(["vvp", str(vvp_bin)], cwd=build_dir, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return StageResult("E2", False, [Finding("sv_tb", "SIM_TIMEOUT", tb_file.name, None,
                                                 f"stopped because it did not finish within {timeout_s:.0f} seconds ({test_name})", test=test_name)], "SIM_TIMEOUT")
    full_log = p.stdout + p.stderr
    (build_dir / "test.default.log").write_text(full_log, encoding="utf-8")
    sva_findings = parse_sva(full_log) if sva else []
    if p.returncode == 0 and "TEST PASSED" in full_log and "TEST FAILED" not in full_log and not sva_findings:
        return StageResult("E2", True, [], full_log[-20000:])
    fail_lines = [ln.strip() for ln in full_log.splitlines() if "TEST FAILED" in ln]
    if not fail_lines:
        tail = [ln.strip() for ln in full_log.splitlines() if ln.strip()][-3:]
        fail_msg = "; ".join(tail) if tail else f"simulation failed (returncode={p.returncode})"
    else:
        fail_msg = "; ".join(fail_lines[:3])
    rule = "SIM_TIMEOUT" if "SIM_TIMEOUT" in fail_msg else "AssertionError"
    findings = [Finding("sv_tb", rule, tb_file.name, None, fail_msg[:500], test=test_name), *sva_findings]
    return StageResult("E2", False, findings, full_log[-20000:])


def _compare_outputs(tb_out: Path, tags: list[str], outputs: list[str], qualifiers: dict[str, str] | None = None) -> str | None:
    """Compare DUT output values cycle by cycle in the per-seed traces and return the first difference.
    A data output of qualifiers is not compared if valid is 0 on both sides (initial value of a data register without reset)."""
    qualifiers = qualifiers or {}
    base = tb_out / tags[0]
    for f in sorted(base.glob("*.trace.json")):
        ref = json.loads(f.read_text())
        for tag in tags[1:]:
            other = tb_out / tag / f.name
            if not other.exists():
                continue
            oth = {(t["domain"], t["cycle"]): t for t in json.loads(other.read_text())}
            # with several domains the item order may differ per run, so pair by (domain, cycle).
            for a in ref:
                b = oth.get((a["domain"], a["cycle"]))
                if b is None:
                    return (f'{f.name.removesuffix(".trace.json")}: run lengths differ '
                            f'({a["domain"]} cycle {a["cycle"]} is not in seed {tag})')
                for o in outputs:
                    if o not in a["values"] and o not in b["values"]:
                        continue  # output not read in this domain
                    q = qualifiers.get(o)
                    if q and not a["values"].get(q) and not b["values"].get(q):
                        continue
                    if a["values"].get(o) != b["values"].get(o):
                        return (f'{f.name.removesuffix(".trace.json")}: {a["domain"]} cycle {a["cycle"]} {o} = '
                                f'{a["values"].get(o)} (seed {tags[0]}) / {b["values"].get(o)} (seed {tag})')
            if len(ref) != len(oth):
                return (f'{f.name.removesuffix(".trace.json")}: run lengths differ '
                        f'({len(ref)} (seed {tags[0]}) / {len(oth)} (seed {tag}))')
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="E1 lint / E2 sim")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("lint")
    a.add_argument("--top", required=True)
    a.add_argument("files", nargs="+")
    b = sub.add_parser("sim")
    b.add_argument("--top", required=True)
    b.add_argument("--tests", required=True, help="cocotb test module name")
    b.add_argument("--test-dir", required=True)
    b.add_argument("--build-dir", default="build/sim")
    b.add_argument("--seed", type=int)
    b.add_argument("files", nargs="+")
    args = ap.parse_args(argv)
    files = [Path(f) for f in args.files]
    if args.cmd == "lint":
        r = lint(files, args.top)
    else:
        r = sim(files, args.top, args.tests, Path(args.test_dir), Path(args.build_dir), seed=args.seed)
    d = r.to_dict()
    d.pop("log")
    print(json.dumps(d, ensure_ascii=False, indent=1))
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main())
