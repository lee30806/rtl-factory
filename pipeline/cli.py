"""rtlf: a runner that bundles the CLI entry points of RTL generation and original RTL → IR/SPEC conversion into one command. Arguments are passed to the module as is.

    rtlf                         list of commands
    rtlf <group>                 list of commands of a group
    rtlf <group> <command> [args...]  run (help is the command's --help)
    rtlf <command> [args...]     commands without a group (run, approve)

Call `rtlf` after `pip install -e .`, or `python3 -m pipeline` from the repository root if not installed.
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (group, command) → (kind, target, description). Kind "module" is python -m, "path" is a script file in the repository
COMMANDS: dict[tuple[str, str], tuple[str, str, str]] = {
    ("spec", "pdf"): ("module", "pipeline.spec.pdf", "PDF SPEC → Markdown"),
    ("spec", "waveform"): ("module", "pipeline.spec.waveform", "timing diagram → WaveJSON (vision coding agent)"),
    ("spec", "regmap"): ("module", "pipeline.spec.regmap", "parse and check a register map (xlsx, CSV)"),
    ("spec", "check"): ("module", "pipeline.spec.check", "SPEC check gate (tool checks, review items)"),
    ("spec", "llm-check"): ("module", "pipeline.spec.llm_check", "SPEC LLM check (ambiguous sentences, contradictions, missing corner cases)"),
    ("spec", "l1"): ("module", "pipeline.spec.l1", "SPEC section 2-4 tables → Block Top L1"),
    ("", "run"): ("module", "pipeline.scheduler.run", "run the pipeline (SPEC → RTL)"),
    ("", "approve"): ("module", "pipeline.scheduler.approve", "view and decide the human decisions a run is waiting for"),
    ("port", ""): ("module", "pipeline.scheduler.port", "porting flow (original RTL → ported IR, SPEC): start, answer, resume, status"),
    ("ir", "r1"): ("module", "pipeline.importer.r1", "original RTL → per-module L1/L0 draft (porting R1 only)"),
    ("ir", "patch"): ("module", "pipeline.patch.apply", "apply a patch to the IR (write and frozen scope enforced)"),
    ("ir", "emit"): ("module", "pipeline.emitter.sv", "IR → SystemVerilog, source map"),
    ("ir", "pyequiv"): ("module", "pipeline.verify.pyequiv", "translator check: lang: py design model against the emitted RTL"),
    ("tb", "gen"): ("module", "pipeline.tb.gen", "L1 → cocotb harness"),
    ("tb", "report"): ("module", "pipeline.tb.report", "sim mismatch report and FSM transition coverage"),
    ("verify", ""): ("module", "pipeline.verify.run", "E1 Verilator lint, E2 Verilator sim: lint, sim"),
    ("report", ""): ("module", "pipeline.feedback.reports", "parser of external check reports (config/report_formats)"),
    ("tool", ""): ("path", "pipeline/agents/pl.py", "agent tools: validate, emit, fanin, pysim, porteq, refsim, etc."),
}
GROUPS = {
    "spec": "SPEC conversion and check",
    "port": "porting original RTL",
    "ir": "IR tools",
    "tb": "testbench",
    "verify": "Verify",
    "report": "external reports",
    "tool": "agent tools",
}


def _usage(group: str | None = None) -> str:
    lines = []
    if group is None:
        lines += ["Usage: rtlf <group> <command> [args...]  or  rtlf <command> [args...]", ""]
    rows = []
    for (g, c), (_, _, desc) in COMMANDS.items():
        if group is not None and g != group:
            continue
        rows.append((" ".join(x for x in (g, c) if x), desc))
    w = max(len(r[0]) for r in rows)
    lines += [f"  {name.ljust(w)}  {desc}" for name, desc in rows]
    lines += ["", "See the arguments of each command with `rtlf ... <command> --help`."]
    return "\n".join(lines)


def resolve(argv: list[str]) -> tuple[tuple[str, str] | None, list[str]]:
    """Find the command in argv and return (key, remaining arguments). key is None if not found."""
    if not argv:
        return None, argv
    head = argv[0]
    if ("", head) in COMMANDS:
        return ("", head), argv[1:]
    if (head, "") in COMMANDS:
        return (head, ""), argv[1:]
    if head in GROUPS and len(argv) > 1 and (head, argv[1]) in COMMANDS:
        return (head, argv[1]), argv[2:]
    return None, argv


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(_usage())
        return 0
    key, rest = resolve(argv)
    if key is None:
        group = argv[0] if argv[0] in GROUPS else None
        if group is not None and (len(argv) == 1 or argv[1] in ("-h", "--help")):
            print(_usage(group))
            return 0
        print(f"rtlf: unknown command: {' '.join(argv[:2])}\n", file=sys.stderr)
        print(_usage(group), file=sys.stderr)
        return 2
    kind, target, _ = COMMANDS[key]
    sys.path.insert(0, str(ROOT))
    if key == ("tool", ""):
        os.environ.setdefault("PL_NO_LOG", "1")   # .tools.log is for measuring agent tool use
    sys.argv = [target] + rest   # runpy replaces argv[0] with the target file path, so usage shows the original module name
    try:
        if kind == "module":
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            runpy.run_path(str(ROOT / target), run_name="__main__")
    except SystemExit as e:
        if e.code is None or isinstance(e.code, int):
            return e.code or 0
        print(e.code, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
