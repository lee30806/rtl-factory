"""Run a coding agent headless once.

Same way as the pipeline. The scheduler (here an experiment script) does not call the model API.
Put the task file and tools in the work directory, launch the coding agent process,
and when it ends collect the result files at the given paths and check them.

Each runtime runs headless differently, so the command is taken as a template from the settings file.
Template placeholders: {prompt} {task} {prompt_file} {workdir} {model}, plus per-task values (e.g. {image} of X2)
  {prompt} is the short instruction "read TASK.md", {task} is the whole body of TASK.md.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

KICKOFF = (
    "Read TASK.md in the working directory and do as it instructs. "
    "Web search (WebSearch, search_web) and external URL access (WebFetch) are strictly forbidden. "
    "Refer only to local files in the working directory, work deductively by the SPEC-First principle, and exit when done."
)


@dataclass
class AgentConfig:
    name: str                   # name used in result tables
    family: str                 # model family (to detect Author/Verifier family overlap)
    runtime: str                # pi, codex, claude-code, etc.
    command: list[str]          # run command template
    model: str = ""
    env: dict[str, str] = field(default_factory=dict)
    vision: bool = False        # whether the configuration can read image files
    timeout_s: float = 1800


def load_agents(path: str | Path) -> list[AgentConfig]:
    """In env values {config_dir} is replaced by the directory of the settings file and a leading ~ by the home directory."""
    path = Path(path).resolve()
    raw = json.loads(path.read_text(encoding="utf-8"))
    agents = []
    for a in raw["agents"]:
        # keys starting with "_" are descriptive notes and ignored.
        a = {k: v for k, v in a.items() if not k.startswith("_")}
        a["env"] = {k: os.path.expanduser(v.replace("{config_dir}", str(path.parent))) for k, v in a.get("env", {}).items()}
        agents.append(AgentConfig(**a))
    return agents


@dataclass
class AgentRun:
    returncode: int | None
    timed_out: bool
    duration_s: float
    stdout_tail: str
    stderr_tail: str
    usage: dict = field(default_factory=dict)

    @property
    def exit_ok(self) -> bool:
        return not self.timed_out and self.returncode == 0


class IsolationUnavailable(RuntimeError):
    pass


def sandbox_profile(deny: list[Path], allow: list[Path], readonly: list[Path] = ()) -> str:
    """macOS sandbox-exec profile: no read or write under deny, only allow (read/write) and readonly (read) within it (later rules win)."""
    q = lambda p: str(Path(p).resolve()).replace('"', '\\"')  # noqa: E731
    rules = ["(version 1)", "(allow default)"]
    rules += [f'(deny file-read* file-write* (subpath "{q(p)}"))' for p in deny]
    rules += [f'(allow file-read* (subpath "{q(p)}"))' for p in readonly]
    rules += [f'(allow file-read* file-write* (subpath "{q(p)}"))' for p in allow]
    return "".join(rules)


def isolate(cmd: list[str], deny: list[Path], allow: list[Path], readonly: list[Path] = ()) -> list[str]:
    """Wrap the agent process so it cannot see deny (repository, work directories of other candidates, etc.).
    Isolation is enforced by the file system, not by instructions. If there is no means, do not run."""
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return ["sandbox-exec", "-p", sandbox_profile(deny, allow, readonly), *cmd]
    raise IsolationUnavailable("no isolation mechanism is available on this OS (macOS sandbox-exec. Linux to be added with bubblewrap etc.)")


def run_agent(cfg: AgentConfig, workdir: Path, task: str, extra: dict[str, str] | None = None,
              sandbox: tuple[list[Path], ...] | None = None, cancel: threading.Event | None = None) -> AgentRun:
    """Write TASK.md and run the agent in workdir. With sandbox=(deny, allow[, readonly]) run inside file system isolation.
    When cancel is set, end the agent process group immediately (when another candidate passed first)."""
    prompt_file = workdir / "TASK.md"
    prompt_file.write_text(task, encoding="utf-8")
    subs = {"prompt": KICKOFF, "task": task, "prompt_file": str(prompt_file), "workdir": str(workdir), "model": cfg.model,
            **(extra or {})}
    # str.format would break braces in the task body, so only the placeholders are replaced directly.
    cmd = []
    for part in cfg.command:
        for k, v in subs.items():
            part = part.replace("{" + k + "}", v)
        cmd.append(part)
    env = {**os.environ, **cfg.env}
    if sandbox is not None:
        cmd = isolate(cmd, *sandbox)

    t0 = time.monotonic()
    try:
        p = subprocess.Popen(cmd, cwd=workdir, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        while True:
            try:
                out, err = p.communicate(timeout=1)
                rc, timed_out = p.returncode, False
                break
            except subprocess.TimeoutExpired:
                cancelled = cancel is not None and cancel.is_set()
                if cancelled or time.monotonic() - t0 > cfg.timeout_s:
                    os.killpg(p.pid, signal.SIGKILL)
                    out, err = p.communicate()
                    rc, timed_out = None, not cancelled
                    break
    except FileNotFoundError as e:
        rc, timed_out, out, err = 127, False, "", str(e)
    return AgentRun(rc, timed_out, time.monotonic() - t0, out[-4000:], err[-4000:], parse_usage(out))


USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def parse_usage(stdout: str) -> dict:
    """Extract token usage if the agent CLI produces a JSON result (claude `--output-format json`). Empty dict for text output.
    Used to match cost between engines in comparison experiments (PAPER_EVAL_PLAN D9)."""
    text = stdout.strip()
    if not text.startswith("{"):
        return {}
    try:
        obj = json.loads(text)
    except ValueError:
        return {}
    u = obj.get("usage") if isinstance(obj, dict) else None
    if not isinstance(u, dict):
        return {}
    out = {k: int(u[k]) for k in USAGE_KEYS if isinstance(u.get(k), (int, float))}
    if isinstance(obj.get("total_cost_usd"), (int, float)):
        out["cost_usd"] = float(obj["total_cost_usd"])
    return out


# build outputs that appear when the agent runs a simulator. Not taken as results, so excluded from the write scope check
# (RTLLM adder_pipe_64bit: Repair created build/sim/Vtop.cpp and failed on a write scope violation)
BUILD_OUTPUTS = ("obj_dir/", "sim_build/", "build/", "results.xml")


def snapshot(root: Path, exclude: tuple[str, ...]) -> dict[str, str]:
    """Hashes of files under root. Excludes relative paths starting with exclude, build outputs and hidden top-level items."""
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if (not p.is_file() or rel.startswith(exclude) or rel.startswith(BUILD_OUTPUTS)
                or rel.split("/")[0].startswith(".") or "__pycache__" in rel):
            continue
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def scope_violations(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Files created, changed or deleted outside the write scope."""
    changed = [f"modified: {k}" for k in before if k in after and before[k] != after[k]]
    removed = [f"removed: {k}" for k in before if k not in after]
    added = [f"added: {k}" for k in after if k not in before]
    return changed + removed + added
