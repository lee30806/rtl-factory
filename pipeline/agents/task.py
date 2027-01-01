"""Agent task interface. The scheduler treats every agent the same way.

Give input artifacts, a tool set and a write scope, run the coding agent headless, then receive the output artifacts.
- Work directory: input files, TASK.md, `tools/` (a copy of the pipeline that runs alone inside the work directory, and `pl.py`)
- Write scope: snapshots before and after are compared and the result is rejected on changes outside the scope (no reliance on runtime hooks)
- Retry: if check(work directory) returns errors, attach them to TASK.md and run again up to retries times
- Record: `.task.json` keeps exit code, time, tail of output and check result per run (stored per run ID, for reproduction)
- Isolation: the agent process cannot read or write the whole repository, sibling repositories (deny_paths), or other work directories
  of the same run (other candidates, other roles).
  Work directories are outside the repository (RUNS, default ~/.cache/rtl-factory/runs). Inside the repository is rejected.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from pipeline.agents.runner import AgentConfig, run_agent, scope_violations, snapshot

ROOT = Path(__file__).resolve().parents[2]
SPEC_GUIDE = ROOT / "docs" / "spec_reading_guide.md"
RUNS = Path(os.environ.get("CHIPDEPT_RUNS", Path.home() / ".cache" / "rtl-factory" / "runs"))

# phrases with which a runtime reports a usage limit. In that case do not retry; the scheduler stops and resumes later.
# same when subscription access is blocked (2026-10-22 P11 R6: recorded as failure and lost a round)
QUOTA_PATTERNS = ("RESOURCE_EXHAUSTED", "quota reached", "rate limit", "Rate limit", "429", "usage limit", "hit your limit",
                  "weekly limit", "session limit", "hour limit", "disabled Claude subscription access",
                  # the API cannot be reached: the same, or every problem run during an outage is recorded as failed (2026-12-28)
                  "Can't reach the API server", "ENOTFOUND")


class QuotaExceeded(RuntimeError):
    pass


def deny_paths(root: Path = ROOT) -> list[Path]:
    """Places to block the agent from reading or writing: root and the whole repository containing it (original datasets, references, earlier results), the parent directory
    with sibling repositories, Claude session records, paths in CHIPDEPT_DENY (separated by os.pathsep). The home directory or above would stop the agent CLI
    from running, so it is not used as a repository or parent directory."""
    repo = next((p for p in (root, *root.parents) if (p / ".git").exists()), root)
    deny = [root, *(p for p in (repo, repo.parent) if not Path.home().is_relative_to(p))]
    deny.append(Path.home() / ".claude" / "projects")
    deny += [Path(p).expanduser() for p in os.environ.get("CHIPDEPT_DENY", "").split(os.pathsep) if p]
    return list(dict.fromkeys(p.resolve() for p in deny))


def readonly_paths(deny: list[Path]) -> list[Path]:
    """Python virtual environments inside blocked places that must be readable (runs with the repository's .venv in PATH)."""
    envs = [Path(p).resolve() for p in (sys.prefix, os.environ.get("VIRTUAL_ENV")) if p]
    return [e for e in dict.fromkeys(envs) if any(e != d and e.is_relative_to(d) for d in deny)]


RETRY = """

## Check results of the previous attempt (retry {n})
The result did not pass the checks. Fix the errors below.

{errors}
"""


@dataclass
class Task:
    role: str                                   # architect | author | verifier | repair | arbiter | spec_check
    name: str                                   # unique within a run (e.g. author/axis_adapter/c0)
    text: str                                   # TASK.md body
    inputs: dict[str, str | Path] = field(default_factory=dict)   # path relative to the work directory → content (str) or source file (Path)
    tools: bool = True                          # whether to put the pipeline copy and pl.py in tools/
    outputs: list[str] = field(default_factory=list)   # expected output files (relative to the work directory)
    write_scope: list[str] = field(default_factory=lambda: ["out/"])
    isolate: bool = True                        # False only in tests using a fake agent


@dataclass
class TaskResult:
    task: str
    role: str
    agent: str
    workdir: str
    ok: bool
    attempts: int
    duration_s: float
    outputs: dict[str, str]                     # output relative path → absolute path (only those present)
    missing: list[str]
    violations: list[str]
    errors: list[str]                           # errors of the last check
    runs: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


STUB_DIR = ROOT / "pipeline" / "emitter" / "stubs"
_INCLUDE = re.compile(r'^\s*`include\s+"([^"]+)"', re.M)
PROVIDED_NOTE = """
## Provided RTL and headers (cells/)
`cells/` holds the RTL and header files the design is built with (read only). Take macro values, port widths, and the behavior and latency of
provided modules from these files rather than estimating them. Do not rewrite a provided module.
`cells/timing.md`, when present, holds values measured by simulating the clocked modules alone: the latency a design uses and how long it drives
each control must agree with it.
"""


def provided_files(cells, incdirs=()) -> dict[str, Path]:
    """Work-directory inputs for the provided RTL: the problem's cells, and the header files (no module in them) that the cells
    include or whose macros the cells use. The pipeline's own stub cells are not part of a problem."""
    own = [Path(c).resolve() for c in cells or [] if Path(c).is_file() and Path(c).resolve().parent != STUB_DIR.resolve()]
    if not own:
        return {}
    texts = [c.read_text(encoding="utf-8", errors="replace") for c in own]
    used = {m for t in texts for m in re.findall(r"`([A-Za-z_]\w*)", t)}
    wanted = {Path(n).name for t in texts for n in _INCLUDE.findall(t)}
    headers: dict[str, Path] = {}
    dirs = dict.fromkeys(Path(d).resolve() for d in [*(c.parent for c in own), *(incdirs or ())])
    for f in (f for d in dirs if d.is_dir() for f in sorted(d.iterdir()) if f.suffix in (".v", ".vh", ".sv", ".svh") and f.is_file()):
        text = f.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^\s*module\b", text, re.M):
            continue
        if f.name in wanted or used & set(re.findall(r"^\s*`define\s+(\w+)", text, re.M)):
            headers.setdefault(f.name, f)
    files = {f"cells/{f.name}": f for f in [*headers.values(), *own]}
    from pipeline.agents.cell_probe import timing_report
    if report := timing_report(own, [*dict.fromkeys([*(f.parent for f in [*own, *headers.values()]), *dirs])], RUNS.parent / "cell_timing",
                                list(headers.values())):
        files["cells/timing.md"] = report
    return files


def install_tools(work: Path) -> None:
    """Tools the agent uses inside the work directory. A pipeline copy, so it runs without seeing the repository."""
    tools = work / "tools"
    shutil.copytree(ROOT / "pipeline", tools / "pipeline", ignore=shutil.ignore_patterns("__pycache__"))
    (tools / "schema").mkdir()
    shutil.copy(ROOT / "schema" / "ir.schema.json", tools / "schema" / "ir.schema.json")
    shutil.copy(ROOT / "pipeline" / "agents" / "pl.py", tools / "pl.py")


def prepare(task: Task, work: Path) -> None:
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    for rel, src in task.inputs.items():
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(src, Path):
            shutil.copytree(src, p) if src.is_dir() else shutil.copy(src, p)
        else:
            p.write_text(src, encoding="utf-8")
    for s in task.write_scope:
        if s.endswith("/"):
            (work / s).mkdir(parents=True, exist_ok=True)
    if task.tools:
        install_tools(work)


def restore(task: Task, work: Path, before: dict[str, str], exclude: tuple[str, ...]) -> None:
    """Undo changes outside the write scope: rewrite input files and delete files that did not exist at first. Reinstall the tool copy (tools/) if changed."""
    now = snapshot(work, exclude)
    for rel in now:
        if rel not in before:
            (work / rel).unlink()
    for rel, src in task.inputs.items():
        p = work / rel
        if isinstance(src, Path):
            if src.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                shutil.copytree(src, p)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(src, p)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(src, encoding="utf-8")
    if task.tools and any(k.startswith("tools/") and before.get(k) != now.get(k) for k in set(before) | set(now)):
        shutil.rmtree(work / "tools", ignore_errors=True)
        install_tools(work)


def run_task(cfg: AgentConfig, task: Task, work: Path, check: Callable[[Path], list[str]] | None = None,
             retries: int = 0, run_root: Path | None = None, cancel=None) -> TaskResult:
    """Run one task. check looks at the work directory and returns a list of errors (empty means pass).
    run_root holds the work directories of one run. An agent can see only its own work directory within it.
    When cancel (threading.Event) is set, stop the agent and do not retry."""
    work = work.resolve()
    sandbox = None
    if task.isolate:
        if work.is_relative_to(ROOT.resolve()):
            raise ValueError(f"the work directory cannot be inside the repository (isolation): {work}")
        deny = deny_paths()
        sandbox = ([*deny, (run_root or work.parent).resolve()], [work], readonly_paths(deny))
    prepare(task, work)
    exclude = tuple(task.write_scope) + ("TASK.md", ".task.json")
    before = snapshot(work, exclude)
    text, runs, errors, t0 = task.text, [], [], time.monotonic()
    attempts = 0
    for attempts in range(1, retries + 2):
        r = run_agent(cfg, work, text, sandbox=sandbox, cancel=cancel)
        if cancel is not None and cancel.is_set():
            errors = ["cancelled: another candidate passed first"]
            break
        if not r.exit_ok and any(q in r.stderr_tail + r.stdout_tail for q in QUOTA_PATTERNS):
            # keep the line with the limit phrase (the first line may be another notice of the runtime)
            line = next((ln for ln in (r.stderr_tail + "\n" + r.stdout_tail).splitlines() if any(q in ln for q in QUOTA_PATTERNS)), "")
            raise QuotaExceeded(f"{cfg.name}: usage limit or no connection ({line.strip()[:200]})")
        missing = [o for o in task.outputs if not (work / o).exists()]
        errors = [f"output file missing: {m}" for m in missing]
        if not errors and check:
            errors = check(work)
        # if input files were edited or files created outside the write scope, undo and ask again (Repair edited ir.json directly instead of out/patches.json)
        stray = scope_violations(before, snapshot(work, exclude))
        if stray:
            critical_stray = [v for v in stray if not v.startswith("added: ")]
            if not errors and not critical_stray:
                # with checks passing and output files fine, merely added temporary files are cleaned up automatically and accepted as success
                for v in stray:
                    if v.startswith("added: "):
                        rel = v.split("added: ", 1)[1].strip()
                        p = work / rel
                        if p.is_file() or p.is_symlink():
                            p.unlink(missing_ok=True)
                        elif p.is_dir():
                            shutil.rmtree(p, ignore_errors=True)
            elif attempts <= retries:
                errors = [f"change outside the write scope (reverted): {v}. Do not modify input files; write only output files in {', '.join(task.write_scope)}"
                          for v in stray[:10]] + errors
                restore(task, work, before, exclude)
        runs.append({"attempt": attempts, "returncode": r.returncode, "timed_out": r.timed_out,
                     "duration_s": round(r.duration_s, 1), "stdout_tail": r.stdout_tail[-1500:],
                     "stderr_tail": r.stderr_tail[-1500:], "errors": errors[:20], **({"usage": r.usage} if r.usage else {})})
        if not errors:
            break
        text = task.text + RETRY.format(n=attempts, errors="\n".join(f"- {e}" for e in errors[:20]))
    violations = scope_violations(before, snapshot(work, exclude))
    if not errors and violations:
        critical = [v for v in violations if not v.startswith("added: ")]
        if not critical:
            for v in violations:
                if v.startswith("added: "):
                    rel = v.split("added: ", 1)[1].strip()
                    p = work / rel
                    if p.is_file() or p.is_symlink():
                        p.unlink(missing_ok=True)
                    elif p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
            violations = []
    outs = {o: str(work / o) for o in task.outputs if (work / o).exists()}
    res = TaskResult(task.name, task.role, cfg.name, str(work), not errors and not violations, attempts,
                     round(time.monotonic() - t0, 1), outs, [o for o in task.outputs if o not in outs], violations,
                     errors + [f"change outside the write scope: {v}" for v in violations], runs)
    (work / ".task.json").write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    return res
