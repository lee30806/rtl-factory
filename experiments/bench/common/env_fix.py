"""Submission environment: preprocessor lines of the header, classification of grading failure causes, environment fix by Repair (preprocessor lines only).

There are three causes.
- code: the design is wrong (target of SPEC correction and Repair)
- submission: the design stays and only preprocessor lines of the result file need filling (target of environment fix)
- grading: a problem on the grading side (left unfixed)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from experiments.bench.common.ext_fix import failure_lines
from experiments.bench.common.schema import BenchItem
from experiments.bench.common.to_spec import _read_header_text

ENV_FILE = "env_directives.txt"
ENV_ROUNDS = 2
_DIRECTIVE_LINE = re.compile(r"^\s*`(define|include|timescale|ifdef|ifndef|elsif|else|endif|undef)\b")
_NOT_PLAIN = re.compile(r"^\s*(module|package|interface|program|primitive|typedef|function|task)\b", re.M)


def include_files(item: BenchItem) -> dict[str, Path]:
    """Provided files that may be included (name → path): those that declare no module etc. and are not reference or TB files.
    Empty for CVDP because its official runner takes no include paths."""
    if item.benchmark == "cvdp":
        return {}
    barred = {Path(p).resolve() for p in [*item.reference_rtl, *(item.eval.tb_files if item.eval else [])]}
    found = [f for d in item.incdirs if Path(d).is_dir() for f in sorted(Path(d).iterdir())]
    out: dict[str, Path] = {}
    for f in found:
        if f.suffix not in (".v", ".sv", ".vh", ".svh") or not f.is_file() or f.resolve() in barred or f.stem.endswith("_ref") or f.name == "gold.v":
            continue
        if not _NOT_PLAIN.search(f.read_text(encoding="utf-8", errors="replace")):
            out.setdefault(f.name, f)
    return out


def header_lines(item: BenchItem, header: str) -> str:
    """Only the preprocessor lines of the header (code is not carried over: header_sv may be a reference file path).
    Directive lines before the first module and `define lines after it. include only for files in include_files."""
    head = re.split(r"^\s*module\b", header, maxsplit=1, flags=re.M)[0]
    tail = header[len(head):]
    opened = len(re.findall(r"^\s*`ifn?def\b", head, re.M))
    balanced = opened == len(re.findall(r"^\s*`endif\b", head, re.M))
    allowed = include_files(item)
    out: list[str] = []
    cont = False
    for part, is_head in ((head, True), (tail, False)):
        for line in part.splitlines():
            if cont:
                out.append(line.rstrip())
                cont = line.rstrip().endswith("\\")
                continue
            m = _DIRECTIVE_LINE.match(line)
            if not m or (not is_head and m.group(1) != "define"):
                continue
            kind = m.group(1)
            if kind in ("ifdef", "ifndef", "elsif", "else", "endif") and not balanced:
                continue
            if kind == "include":
                inc = re.search(r'"([^"]+)"', line)
                if not inc or inc.group(1) not in allowed:
                    continue
            out.append(line.strip())
            cont = kind == "define" and line.rstrip().endswith("\\")
    return "\n".join(out)


# ---------------------------------------------------------------- cause classification
_UNDEF = re.compile(r"Define or directive not defined: '`(\w+)'|macro (\w+) undefined")
_UNKNOWN_MOD = re.compile(r"Unknown module type: (\w+)|Cannot find file containing module: '(\w+)'")
_PORT = re.compile(r"connect to '(\w+)', but it is a variable|Pin not found: '(\w+)'|port ``(\w+)'' is not a port")
_SUMMARY = re.compile(r"Exiting due to|error\(s\)|were missing|referenced \d+ times")


def provided_define(item: BenchItem, name: str) -> str | None:
    """Name of an includable provided file that defines name."""
    pat = re.compile(rf"^\s*`define\s+{re.escape(name)}\b", re.M)
    return next((n for n, f in include_files(item).items() if pat.search(f.read_text(encoding="utf-8", errors="replace"))), None)


def _provided_modules(item: BenchItem) -> set[str]:
    from experiments.bench.common.modules import modules_in_files
    tb = [Path(p) for p in (item.eval.extra.get("tb_side", []) if item.eval else [])]
    return modules_in_files([Path(c) for c in item.cells] + tb)


def failure_cause(item: BenchItem, result: dict[str, Any], log: str, header: str) -> str | None:
    """Cause from the grading result and log. None if it passed. code unless there is clear evidence."""
    if result.get("ok"):
        return None
    if result.get("stage") == "tool_error" or result.get("status") in ("reference_fail", "equivalence_timeout"):
        return "grading"
    text = f"{log}\n{result.get('log_tail', '')}\n{result.get('diagnosis', '')}"
    if any(provided_define(item, a or b) for a, b in _UNDEF.findall(text)):
        return "submission"   # syntax errors that follow come from the missing definition
    causes: set[str] = set()
    errors = [ln for ln in text.splitlines() if (re.search(r"%Error|\berror:", ln) or _PORT.search(ln)) and not _SUMMARY.search(ln)]
    for ln in errors:
        if m := _UNKNOWN_MOD.search(ln):
            causes.add("submission" if (m.group(1) or m.group(2)) in _provided_modules(item) else "code")
        elif m := _PORT.search(ln):
            name = next(g for g in m.groups() if g)
            # a name present in the contract (header) or original text is a design fault. Errors in the candidate file are design faults too.
            # cocotb's "no child object" may be a design-internal name the TB reads, so it is not used as evidence (code)
            where = re.search(r"([\w.-]+\.s?v):\d+", ln)
            in_design = where is not None and not re.search(r"testbench|_tb\b|_tb\.|^tb|stimulus|_ref\.", where.group(1))
            causes.add("code" if in_design or re.search(rf"\b{re.escape(name)}\b", header + "\n" + item.prompt_text) else "grading")
        else:
            causes.add("code")
    return next((c for c in ("code", "submission", "grading") if c in causes), "code")


# ---------------------------------------------------------------- environment fix
def undefined_names(log: str) -> list[str]:
    return sorted({a or b for a, b in _UNDEF.findall(log)})


def allowed_lines(item: BenchItem, proposal: dict[str, Any], log: str, header: str) -> list[str]:
    """Preprocessor lines allowed among Repair's proposals. include only names in include_files; define only names the log calls undefined
    whose values are written in prompt.txt or header.sv."""
    out = [f'`include "{n}"' for n in proposal.get("includes", []) if n in include_files(item)]
    undefined = set(undefined_names(log))
    source = item.prompt_text + "\n" + header
    for name, value in (proposal.get("defines") or {}).items():
        value = str(value).strip()
        if name in undefined and re.fullmatch(r"[\w']+", value) and re.search(rf"\b{re.escape(name)}\b[^\n]*?(?<![\w']){re.escape(value)}(?![\w'])", source):
            out.append(f"`define {name} {value}")
    return out


ENV_TASK = """The graded file failed to compile because preprocessor lines are missing. Do not change the design.
Read `compile.log` (the errors), `header.sv` and `prompt.txt`. The files you may include are listed in `includes.txt`.
Write `out/env.json`: {"includes": ["file name"], "defines": {"NAME": "value"}}.
Only names that compile.log reports as undefined may be defined, with a value written in prompt.txt or header.sv.
"""


def agent_lines(item: BenchItem, rdir: Path, log: str, header: str, roles, isolate: bool) -> list[str]:
    """Have the Repair agent fix only the environment (preprocessor lines)."""
    from pipeline.agents.task import RUNS, Task, run_task
    import hashlib

    task = Task("repair", f"env_repair/{item.id}/{rdir.name}", ENV_TASK,
                inputs={"compile.log": failure_lines(log)[-6000:], "header.sv": header, "prompt.txt": item.prompt_text,
                        "includes.txt": "\n".join(include_files(item))},
                tools=False, outputs=["out/env.json"], isolate=isolate)
    work = RUNS / f"env-{hashlib.sha256(str(rdir).encode()).hexdigest()[:8]}" if isolate else rdir / "work"
    res = run_task(roles.agents["repair"], task, work, run_root=RUNS if isolate else None)
    try:
        proposal = json.loads(Path(res.outputs["out/env.json"]).read_text(encoding="utf-8"))
        return allowed_lines(item, proposal, log, header)
    except (KeyError, ValueError, AttributeError, TypeError):
        return []


def next_lines(item: BenchItem, rdir: Path, log: str, header: str, roles, isolate: bool) -> list[str]:
    """One environment fix: the tool picks an include if a provided file has the definition, otherwise it is left to Repair."""
    auto = sorted({f'`include "{f}"' for n in undefined_names(log) if (f := provided_define(item, n))})
    return auto or agent_lines(item, rdir, log, header, roles, isolate)


def add_lines(sv_files: list[Path], top: str, lines: list[str]) -> None:
    """Append preprocessor lines not yet present to the end of the Block Top file."""
    for f in (Path(p) for p in sv_files):
        if f.stem == top and lines:
            text = f.read_text(encoding="utf-8")
            new = [ln for ln in lines if ln not in text.splitlines()]
            if new:
                f.write_text(text.rstrip("\n") + "\n" + "\n".join(new) + "\n", encoding="utf-8")


def problem_dir(run_dir: Path) -> Path:
    """Problem directory (above run, extN/run, ext_repair/run). Environment fix lines are one per problem, so later rounds use them too."""
    parent = Path(run_dir).parent
    return parent.parent if re.fullmatch(r"ext(\d+|_repair)", parent.name) else parent


def graded(item: BenchItem, sv_files: list[Path], eval_dir: Path, run_dir: Path, evaluate, roles, isolate: bool) -> dict[str, Any]:
    """Grade with the saved environment lines; if it is a submission environment problem, add lines and regrade up to ENV_ROUNDS times."""
    store = problem_dir(run_dir) / ENV_FILE
    lines = store.read_text(encoding="utf-8").splitlines() if store.exists() else []
    add_lines(sv_files, item.top, lines)
    result = evaluate(item, sv_files, eval_dir)
    for n in range(1, ENV_ROUNDS + 1):
        if result.get("cause") != "submission":
            break
        log = "\n".join(f.read_text(encoding="utf-8", errors="replace")[-20000:] for f in sorted(Path(eval_dir).rglob("compile.log")))
        found = next_lines(item, Path(eval_dir).parent / f"env{n}", log + "\n" + str(result.get("log_tail", "")),
                           _read_header_text(item.header_sv), roles, isolate)
        new = [ln for ln in found if ln not in lines]
        if not new:
            break
        lines += new
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text("\n".join(lines) + "\n", encoding="utf-8")
        add_lines(sv_files, item.top, new)
        result = {**evaluate(item, sv_files, eval_dir), "env_fixed": list(lines)}
    return result
