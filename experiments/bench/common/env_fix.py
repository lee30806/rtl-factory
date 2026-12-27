"""제출물 환경: 헤더의 전처리 줄, 채점 실패의 원인 분류, Repair의 환경 수정 (전처리 줄만).

원인은 셋이다.
- code: 설계가 틀림 (SPEC 수정·Repair 대상)
- submission: 설계는 두고 결과 파일의 전처리 줄만 채우면 되는 것 (환경 수정 대상)
- grading: 채점 쪽 문제 (고치지 않고 남긴다)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from experiments.bench.common.schema import BenchItem
from experiments.bench.common.to_spec import _read_header_text

ENV_FILE = "env_directives.txt"
ENV_ROUNDS = 2
_DIRECTIVE_LINE = re.compile(r"^\s*`(define|include|timescale|ifdef|ifndef|elsif|else|endif|undef)\b")
_NOT_PLAIN = re.compile(r"^\s*(module|package|interface|program|primitive|typedef|function|task)\b", re.M)


def include_files(item: BenchItem) -> dict[str, Path]:
    """include해도 되는 제공 파일 (이름 → 경로): 모듈 등을 선언하지 않고, 정답·TB 파일이 아닌 것.
    CVDP 공식 러너는 include 경로를 받지 않으므로 비운다."""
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
    """헤더의 전처리 줄만 (코드는 옮기지 않는다: header_sv가 정답 파일 경로일 수 있다).
    첫 module 앞의 지시문 줄과, 그 뒤의 `define 줄. include는 include_files에 있는 파일만."""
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


# ---------------------------------------------------------------- 원인 분류
_UNDEF = re.compile(r"Define or directive not defined: '`(\w+)'|macro (\w+) undefined")
_UNKNOWN_MOD = re.compile(r"Unknown module type: (\w+)|Cannot find file containing module: '(\w+)'")
_PORT = re.compile(r"connect to '(\w+)', but it is a variable|Pin not found: '(\w+)'|port ``(\w+)'' is not a port")
_SUMMARY = re.compile(r"Exiting due to|error\(s\)|were missing|referenced \d+ times")


def provided_define(item: BenchItem, name: str) -> str | None:
    """name을 정의하는 include 가능 제공 파일 이름."""
    pat = re.compile(rf"^\s*`define\s+{re.escape(name)}\b", re.M)
    return next((n for n, f in include_files(item).items() if pat.search(f.read_text(encoding="utf-8", errors="replace"))), None)


def _provided_modules(item: BenchItem) -> set[str]:
    from experiments.bench.common.modules import modules_in_files
    tb = [Path(p) for p in (item.eval.extra.get("tb_side", []) if item.eval else [])]
    return modules_in_files([Path(c) for c in item.cells] + tb)


def failure_cause(item: BenchItem, result: dict[str, Any], log: str, header: str) -> str | None:
    """채점 결과와 로그의 원인. 통과면 None. 확실한 증거가 없으면 code."""
    if result.get("ok"):
        return None
    if result.get("stage") == "tool_error" or result.get("status") in ("reference_fail", "equivalence_timeout"):
        return "grading"
    text = f"{log}\n{result.get('log_tail', '')}\n{result.get('diagnosis', '')}"
    if any(provided_define(item, a or b) for a, b in _UNDEF.findall(text)):
        return "submission"   # 뒤따르는 문법 오류는 정의가 없어 생긴 것
    causes: set[str] = set()
    errors = [ln for ln in text.splitlines() if (re.search(r"%Error|\berror:", ln) or _PORT.search(ln)) and not _SUMMARY.search(ln)]
    for ln in errors:
        if m := _UNKNOWN_MOD.search(ln):
            causes.add("submission" if (m.group(1) or m.group(2)) in _provided_modules(item) else "code")
        elif m := _PORT.search(ln):
            name = next(g for g in m.groups() if g)
            # 계약(헤더)이나 원문에 있는 이름이면 설계 잘못. 후보 파일의 오류도 설계 잘못.
            # cocotb의 "no child object"는 TB가 읽는 설계 내부 이름일 수 있어 증거로 쓰지 않는다 (code)
            where = re.search(r"([\w.-]+\.s?v):\d+", ln)
            in_design = where is not None and not re.search(r"testbench|_tb\b|_tb\.|^tb|stimulus|_ref\.", where.group(1))
            causes.add("code" if in_design or re.search(rf"\b{re.escape(name)}\b", header + "\n" + item.prompt_text) else "grading")
        else:
            causes.add("code")
    return next((c for c in ("code", "submission", "grading") if c in causes), "code")


# ---------------------------------------------------------------- 환경 수정
def undefined_names(log: str) -> list[str]:
    return sorted({a or b for a, b in _UNDEF.findall(log)})


def allowed_lines(item: BenchItem, proposal: dict[str, Any], log: str, header: str) -> list[str]:
    """Repair가 낸 제안 가운데 허용하는 전처리 줄. include는 include_files의 이름만, define은 로그가 미정의라고 한
    이름이고 값이 prompt.txt나 header.sv에 적혀 있는 것만."""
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
    """Repair 에이전트에게 환경(전처리 줄)만 고치게 한다."""
    from pipeline.agents.task import RUNS, Task, run_task
    import hashlib

    task = Task("repair", f"env_repair/{item.id}/{rdir.name}", ENV_TASK,
                inputs={"compile.log": log[-6000:], "header.sv": header, "prompt.txt": item.prompt_text,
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
    """환경 수정 한 번: 정의를 가진 제공 파일이 있으면 도구가 include를 고르고, 없으면 Repair에 맡긴다."""
    auto = sorted({f'`include "{f}"' for n in undefined_names(log) if (f := provided_define(item, n))})
    return auto or agent_lines(item, rdir, log, header, roles, isolate)


def add_lines(sv_files: list[Path], top: str, lines: list[str]) -> None:
    """Block Top 파일 끝에 아직 없는 전처리 줄을 붙인다."""
    for f in (Path(p) for p in sv_files):
        if f.stem == top and lines:
            text = f.read_text(encoding="utf-8")
            new = [ln for ln in lines if ln not in text.splitlines()]
            if new:
                f.write_text(text.rstrip("\n") + "\n" + "\n".join(new) + "\n", encoding="utf-8")


def problem_dir(run_dir: Path) -> Path:
    """문제 디렉터리 (run, extN/run, ext_repair/run의 위). 환경 수정 줄은 문제마다 하나라 다음 회차도 쓴다."""
    parent = Path(run_dir).parent
    return parent.parent if re.fullmatch(r"ext(\d+|_repair)", parent.name) else parent


def graded(item: BenchItem, sv_files: list[Path], eval_dir: Path, run_dir: Path, evaluate, roles, isolate: bool) -> dict[str, Any]:
    """저장한 환경 줄을 붙여 채점하고, 제출물 환경 문제면 ENV_ROUNDS번까지 줄을 더해 다시 채점한다."""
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
