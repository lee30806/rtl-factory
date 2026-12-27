"""Values at the design's own ports around an external testbench failure.

The failed design is simulated once more with a recorder added to a copy of its top module. Only the ports of the design are recorded:
no testbench source, reference or expected value. The recorded inputs are the stimulus the testbench applied, so results obtained with
this trace are not comparable with runs that give only the failure message. The grading result is never taken from this second run.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pyslang

BEFORE, AFTER = 30, 5
MARK = "RTLF_TRACE "


def port_names(source: str, top: str) -> list[str]:
    """Names of the ports of module top (ANSI header). Unpacked array ports are left out."""
    root = pyslang.SyntaxTree.fromText(source).root
    # the root is the module itself when the file holds nothing else
    for member in [root] if root.kind == pyslang.SyntaxKind.ModuleDeclaration else root.members:
        if member.kind == pyslang.SyntaxKind.ModuleDeclaration and member.header.name.valueText == top:
            names = []
            for port in getattr(member.header.ports, "ports", []):
                decl = getattr(port, "declarator", None)
                if decl is not None and not len(decl.dimensions):
                    names.append(decl.name.valueText)
            return names
    return []


def instrument(source: str, top: str) -> str | None:
    """source with a recorder (it prints to the simulation output) before the endmodule of top. None if top is not in source."""
    ports = port_names(source, top)
    head = re.search(rf"^\s*module\s+{re.escape(top)}\b", source, re.M)
    end = re.search(r"^\s*endmodule\b", source[head.end():], re.M) if head else None
    if not ports or not end:
        return None
    fmt = " ".join(f"{p}=%h" for p in ports)
    recorder = f"""
`ifndef YOSYS
  /* verilator lint_off */
  always @({" or ".join(ports)}) $display("{MARK}%0t {fmt}", $time, {", ".join(ports)});
  /* verilator lint_on */
`endif
"""
    at = head.end() + end.start()
    return source[:at] + recorder + source[at:]


def settle(lines: list[str]) -> list[str]:
    """One line per time step, the last one. Time 0 is kept as is: some testbenches never advance the time."""
    out: list[str] = []
    for line in lines:
        stamp = line.split(" ", 1)[0]
        if out and stamp != "0" and out[-1].split(" ", 1)[0] == stamp:
            out[-1] = line
        else:
            out.append(line)
    return out


def window(lines: list[str], at: int | None) -> list[str]:
    """Lines around time at. Without a time (or when no line has a later time), the last lines."""
    if at is not None:
        for i, line in enumerate(lines):
            stamp = line.split(" ", 1)[0]
            if stamp.isdigit() and int(stamp) >= at:
                return lines[max(0, i - BEFORE):i + AFTER]
    return lines[-BEFORE:]


def recorded(work: Path) -> list[str]:
    """Recorder lines from the simulation logs under work. A harness may copy its output into several logs, so the longest one is used."""
    best: list[str] = []
    for log in sorted(work.rglob("*.log")):
        with log.open(encoding="utf-8", errors="replace") as f:
            lines = [line[line.index(MARK) + len(MARK):].rstrip() for line in f if MARK in line]
        if len(lines) > len(best):
            best = lines
    return best


def collect(item: Any, sv_files: list[Path], top: str, eval_dir: Path, result: dict[str, Any], evaluate) -> list[str]:
    """Trace lines for a failed simulation; empty if the design cannot be traced."""
    work = Path(eval_dir).resolve() / "trace"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    files, traced = [], False
    for f in map(Path, sv_files):
        text = None if traced else instrument(f.read_text(encoding="utf-8", errors="replace"), top)
        if text is not None:
            f, traced = work / f.name, True
            f.write_text(text, encoding="utf-8")
        files.append(f)
    if not traced:
        return []
    try:
        evaluate(item, files, work / "sim")
    except Exception:  # the trace is extra evidence; a failing second run must not change the grading result
        return []
    times = [m["first_time"] for m in result.get("mismatches") or [] if isinstance(m.get("first_time"), int)]
    lines = window(settle(recorded(work / "sim")), min(times, default=None))
    shutil.rmtree(work / "sim", ignore_errors=True)   # large, and its logs must not be read as grading logs
    return lines
