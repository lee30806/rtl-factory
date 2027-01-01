"""Measured timing of provided RTL cells.

A design that instantiates a provided module has to know how long its result takes and how long its start or enable signal must last.
Agents guessed these from names, so each clocked cell is simulated alone instead: random data, one control input at a time, held for the
whole run or pulsed for 1-3 cycles. Only the provided files are used.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
from functools import lru_cache
from pathlib import Path

CYCLES = 300        # cycles simulated after the control is applied
VECTORS = 8         # random data sets
PULSES = (1, 2, 3)
_CLOCK = re.compile(r"(^|_)[a-z]?(clk|clock)(_i)?$|^(clk|clock)", re.I)
_RESET = re.compile(r"(^|_)[a-z]?(rst|reset)(_?n)?i?(_i)?$|^(rst|reset)", re.I)


def _modules(files: list[Path], incdirs: list[Path]) -> dict[str, list[tuple[str, str, int]]]:
    """{module: [(port, "in" | "out", width)]} for the modules the files define."""
    import pyslang

    sm = pyslang.SourceManager()
    for d in incdirs:
        sm.addUserDirectories(str(d))
    comp = pyslang.Compilation()
    for f in files:
        comp.addSyntaxTree(pyslang.SyntaxTree.fromFile(str(f), sm))
    out: dict[str, list[tuple[str, str, int]]] = {}
    for inst in comp.getRoot().topInstances:
        ports = []
        for p in inst.body.portList:
            name = getattr(p, "name", "")
            direction = str(getattr(p, "direction", ""))
            if not name or not direction:
                ports = []
                break
            ports.append((name, "out" if direction.endswith("Out") else "in", p.type.bitWidth))
        if ports:
            out[inst.name] = ports
    return out


def _testbench(module: str, ports, clocks: list[str], resets: list[str], controls: list[str], data) -> str:
    level = {r: ("1'b0", "1'b1") if r.lower().rstrip("i").rstrip("_").endswith("n") else ("1'b1", "1'b0") for r in resets}
    assert_reset = " ".join(f"{r} = {level[r][0]};" for r in resets)
    release_reset = " ".join(f"{r} = {level[r][1]};" for r in resets)
    clock = clocks[0]
    decl = "\n".join(f"  {'reg' if d == 'in' else 'wire'} [{w - 1}:0] {n};" for n, d, w in ports)
    conns = ", ".join(f".{n}({n})" for n, _, _ in ports)
    outs = ", ".join(n for n, d, _ in ports if d == "out")
    rand = " ".join(f"{n} = {{{', '.join(['$urandom(seed)'] * ((w + 31) // 32))}}};" for n, w in data)
    modes = [(c, w) for c in range(max(1, len(controls))) for w in (0, *PULSES)]
    calls = "\n".join(f"      run(v, {c}, {w});" for c, w in modes)
    drive = " ".join(f"{n} = (c == {k}) && (w == 0 || i < w);" for k, n in enumerate(controls))
    return f"""`timescale 1ns/1ps
module rtlf_probe_tb;
{decl}
  integer v, i, seed;
  {module} dut({conns});
  initial begin {" ".join(f"{c} = 0;" for c in clocks)} end
  always #5 begin {" ".join(f"{c} = ~{c};" for c in clocks)} end
  task run(input integer vec, input integer c, input integer w);
    begin
      @(negedge {clock}); seed = 1000 + vec;
      {assert_reset} {" ".join(f"{n} = 0;" for n in controls)} {rand}
      repeat (3) @(negedge {clock});
      {release_reset}
      repeat (2) @(negedge {clock});
      for (i = 0; i < {CYCLES}; i = i + 1) begin
        {drive}
        @(negedge {clock});
        $display("R %0d %0d %0d %0d %b", vec, c, w, i, {{{outs}}});
      end
    end
  endtask
  initial begin
    for (v = 0; v < {VECTORS}; v = v + 1) begin
{calls}
    end
    $finish;
  end
endmodule
"""


def _settle(seq: list[str]) -> int:
    """Number of rising edges after which the output keeps its final value."""
    k = len(seq) - 1
    while k > 0 and seq[k - 1] == seq[-1]:
        k -= 1
    return k + 1


def _describe(controls: list[str], rows: dict[tuple[int, int, int], list[str]]) -> list[str]:
    lines = []
    for c, name in enumerate(controls or [None]):
        modes = (*PULSES, 0) if name else (0,)
        runs = {w: [rows.get((v, c, w)) for v in range(VECTORS)] for w in modes}
        if any(not s for seqs in runs.values() for s in seqs):
            return ["- not measured: the simulation output is incomplete"]
        label = f"control `{name}`" if name else "no control input"
        if all(len(set(s)) == 1 for seqs in runs.values() for s in seqs):
            lines.append(f"- {label}: no output change observed with only this input driven")
            continue
        lines.append(f"- {label}:")
        groups: dict[tuple[str, ...], list[str]] = {}
        for w in modes:
            drive = "held at 1" if w == 0 else f"1 for {w} cycle(s)"
            late = max(_settle(s) for s in runs[w])
            when = f"keeps changing for all {CYCLES} cycles" if late > CYCLES - 10 else f"outputs settle after up to {late} rising edges"
            lines.append(f"  - {drive}: {when}")
            groups.setdefault(tuple(s[-1] for s in runs[w]), []).append(drive)
        if len(groups) > 1:
            lines.append("  - the final result DEPENDS on how long it lasts. Same result: " + "; ".join("[" + ", ".join(g) + "]" for g in groups.values()))
        elif name:
            lines.append("  - every drive length gives the same final result")
    return lines


def _probe(module: str, ports, files: list[Path], incdirs: list[Path], work: Path) -> list[str]:
    inputs = [(n, w) for n, d, w in ports if d == "in"]
    clocks = [n for n, w in inputs if w == 1 and _CLOCK.search(n)]
    resets = [n for n, w in inputs if w == 1 and _RESET.search(n)]
    if not clocks or not any(d == "out" for _, d, _ in ports):
        return ["- not measured: no clock input or no output"]
    controls = [n for n, w in inputs if w == 1 and n not in clocks + resets]
    data = [(n, w) for n, w in inputs if w > 1]
    tb, exe = work / f"tb_{module}.sv", work / f"tb_{module}.vvp"
    tb.write_text(_testbench(module, ports, clocks, resets, controls, data), encoding="utf-8")
    try:
        comp = subprocess.run(["iverilog", "-g2012", *[f"-I{d}" for d in incdirs], "-o", str(exe), "-s", "rtlf_probe_tb", str(tb), *map(str, files)],
                              capture_output=True, text=True, timeout=60)
        if comp.returncode != 0:
            return ["- not measured: the cell does not compile alone"]
        sim = subprocess.run(["vvp", str(exe)], capture_output=True, text=True, timeout=120, cwd=work)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"- not measured: {type(exc).__name__}"]
    rows: dict[tuple[int, int, int], list[str]] = {}
    for ln in sim.stdout.splitlines():
        p = ln.split()
        if len(p) == 6 and p[0] == "R":
            rows.setdefault((int(p[1]), int(p[2]), int(p[3])), []).append(p[5])
    note = [f"- {len(clocks)} clock inputs were driven by one clock; with different clock rates the counts differ"] if len(clocks) > 1 else []
    return note + _describe(controls, rows)


@lru_cache(maxsize=64)
def _report(files: tuple[tuple[str, str], ...], incdirs: tuple[str, ...], cache: str) -> Path | None:
    paths, incs = [Path(f) for f, _ in files], [Path(d) for d in incdirs]
    key = hashlib.sha256("".join(h for _, h in files).encode() + f"{CYCLES},{VECTORS}".encode()).hexdigest()[:16]
    work = Path(cache) / key
    out = work / "timing.md"
    if out.exists():
        return out
    try:
        modules = _modules(paths, incs)
    except Exception:  # noqa: BLE001 — a cell slang cannot read is simply not measured
        return None
    work.mkdir(parents=True, exist_ok=True)
    body = []
    for module, ports in sorted(modules.items()):
        if any(d == "in" and w == 1 and _CLOCK.search(n) for n, d, w in ports):
            body += [f"## {module}", *_probe(module, ports, paths, incs, work), ""]
    if not body:
        return None
    head = ["# Measured timing of the provided modules", "",
            "Each clocked module was simulated alone with constant random data, one 1-bit control at a time (other controls 0), counting rising edges from "
            "the first edge that sees the control. Settle times are lower bounds from random data. Use them instead of estimates: do not use a shorter latency, "
            "and drive a control the way that produces the completed result (a signal that restarts a computation must be a pulse; one that gates a pipeline "
            "must stay asserted until the result is taken).", ""]
    out.write_text("\n".join(head + body), encoding="utf-8")
    return out


def timing_report(cells: list[Path], incdirs: list[Path], cache: Path, headers: list[Path] = ()) -> Path | None:
    """The report file for these cells, or None when there is no clocked cell to measure."""
    files = tuple((str(c), hashlib.sha256(c.read_bytes()).hexdigest()) for c in sorted(cells))
    # header files are compiled first, so a cell that uses their macros without an include directive still compiles
    first = tuple((str(h), hashlib.sha256(h.read_bytes()).hexdigest()) for h in sorted(headers))
    return _report(first + files, tuple(str(d) for d in incdirs), str(cache))
