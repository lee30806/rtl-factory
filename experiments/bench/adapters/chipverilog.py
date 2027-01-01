"""B2: ChipVerilog loader and grading (BENCHMARK_PLAN B2).

The input is the CVDP-format JSONL (`build/cvdp_datasets/cvdp_chipverilog.jsonl`) prepared in pymtl for fair comparison between engines.
The record's `input` (original prompt + additional prompt) is used as SPEC writing input, and header includes and reusable cells are taken from `harness.files`.

Grading uses the official ChipVerilog tool (`build/datasets/ChipVerilog/tools/formal_equivalence.py verify`): an iverilog compile gate,
simulation if a self-checking TB exists, otherwise Yosys equivalence (induction/bounded depth). Only the official verdict `status == "pass"` passes.
The reference RTL (`Des/`) is used only for grading and never given to agents.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from experiments.bench.common.modules import dedupe_modules, modules_in_files  # noqa: F401  (the tests and the pymtl comparison script import dedupe_modules from here)
from experiments.bench.common.proc import run_group
from experiments.bench.common.schema import BenchItem, EvalSpec

# search upward for data whether in this repository (experiments/bench/adapters) or pymtl (src/rtl_factory/bench/adapters)
CV_ROOT = next((d / "build" / "datasets" / "ChipVerilog" for d in Path(__file__).resolve().parents
                if (d / "build" / "datasets" / "ChipVerilog" / "tools").exists()), Path("build/datasets/ChipVerilog"))
TOOL = CV_ROOT / "tools" / "formal_equivalence.py"


def load_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def des_dir(original_id: str) -> Path:
    hits = [p for p in CV_ROOT.glob(f"Des/*/{original_id}") if p.is_dir()]
    if len(hits) != 1:
        raise FileNotFoundError(f"ChipVerilog Des directory not found: {original_id} ({hits})")
    return hits[0]


def reference_file(d: Path) -> Path:
    """Same rule as the official tool (discover_reference_file): `<module>.v`, otherwise the only .v in the directory."""
    if (f := d / f"{d.name}.v").exists():
        return f
    vs = sorted(d.glob("*.v"))
    if len(vs) != 1:
        raise FileNotFoundError(f"cannot determine the answer file: {d}")
    return vs[0]


def raw_description(original_id: str) -> Path:
    """Original ChipVerilog task description (`Src/**/des/**/description.txt`). The directory name equals Des (only fpu's original is fpu_double).
    It is the only input the ChipVerilog paper protocol (run_codex_batch_txt.sh) gives the model."""
    name = "fpu_double" if original_id == "fpu" else original_id
    hits = [p for p in CV_ROOT.glob("Src/**/description.txt") if p.parent.name == name]
    if len(hits) != 1:
        raise FileNotFoundError(f"ChipVerilog original description not found: {original_id} ({hits})")
    return hits[0]


PROMPT_SOURCES = ("cvdp", "raw")

_SECTION = re.compile(r"^\s*(Input|Output|Inout|Bidirectional)\s+ports?\s*:\s*$", re.I | re.M)
_SECTION_PORT = re.compile(r"^ {1,8}(?:(?:input|output|inout)\s+)?(?:reg\s+|wire\s+)?([A-Za-z_]\w*)\s*(\[[^\]]+\])?\s*:", re.M)
_DIRS = {"input": "input", "output": "output", "inout": "inout", "bidirectional": "inout"}


def _decl_ports(text: str, top: str) -> list[tuple[str, str | None, str]] | None:
    """Ports of the original module declaration (name, direction or None, width). An ANSI declaration inherits direction and width from the previous port (Verilog rule)."""
    m = re.search(r"\bmodule\s+" + re.escape(top) + r"\b\s*(?:#\s*\((?:[^()]|\([^()]*\))*\)\s*)?\((.*?)\)\s*;", text, re.S)
    if not m:
        return None
    body = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S))
    body = re.sub(r"^\s*`.*$", "", body, flags=re.M)        # directive lines such as `ifdef
    out, d, w = [], None, ""
    for part in body.split(","):
        part = part.strip()
        if not part:
            continue
        if dm := re.match(r"(input|output|inout)\b\s*(?:reg|wire|logic)?\s*(?:signed\s*)?(\[[^\]]+\])?", part):
            d, w = dm.group(1), dm.group(2) or ""
        names = re.findall(r"[A-Za-z_]\w*", re.sub(r"\[[^\]]*\]", "", part))
        if names:
            out.append((names[-1], d, w))
    return out


def header_from_description(text: str, top: str) -> tuple[str, list[str]]:
    """Make the header from the original description.txt only: port order from the module declaration; direction and width prefer the `Input ports:`/`Output ports:` sections.
    Ports not in the sections follow the declaration. ("", reason) if it cannot be made. The second value lists ports where declaration and section disagreed and the section was followed."""
    decl = _decl_ports(text, top)
    if not decl:
        return "", ["no module declaration"]
    sec: dict[str, tuple[str, str]] = {}
    heads = list(_SECTION.finditer(text))
    for i, h in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        chunk = text[h.end():end]
        stop = re.search(r"^\S", chunk, re.M)                  # the section ends at the next unindented paragraph
        for pm in _SECTION_PORT.finditer(chunk[: stop.start()] if stop else chunk):
            sec.setdefault(pm.group(1), (_DIRS[h.group(1).lower()], pm.group(2) or ""))
    lines, fixed = [], []
    for name, d, w in decl:
        sd, sw = sec.get(name, (None, ""))
        if sd and sd != d:
            if d:                                                 # a non-ANSI declaration (no direction) normally follows the section, so it is not listed
                fixed.append(f"{name}: declaration {d}{w} → section {sd}{sw}")
            d, w = sd, sw
        elif sd and sw and sw.replace(" ", "") != w.replace(" ", ""):
            fixed.append(f"{name}: declared width {w or '1 bit'} → section {sw}")
            w = sw
        if not d:
            return "", [f"cannot determine the direction of port {name}"]
        lines.append(f"    {d} {w + ' ' if w else ''}{name}")
    return f"module {top} (\n" + ",\n".join(lines) + "\n);\nendmodule\n", fixed


def _header_ports(header: str, top: str) -> list[tuple[str, str | None, str]]:
    return _decl_ports(header, top) or []


def to_item(rec: dict, src_root: Path, prompt_source: str = "cvdp") -> BenchItem:
    """prompt_source: `cvdp` is the pymtl converted `input` (original + additional guidance), `raw` is only the original description.txt (for paper and fair cross-engine comparison)."""
    h, meta = rec["harness"], rec["metadata"]
    d = Path(src_root).resolve() / rec["id"]
    for rel, text in h["files"].items():
        if rel.startswith(("rtl/", "src/")):   # the reference (ref/) and TB (tb/) are not taken
            p = d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
    top = meta["top_module"]
    header = meta.get("header_sv") or rec["context"].get(f"rtl/{top}.sv", "")
    header_lessons: list[str] = []
    # some pymtl converted headers differ from the original module declaration (3 i2c: missing ports, prose words used as ports). Rebuild from the original.
    # keep the converted `define lines in front (macros present in the original prompt)
    desc = raw_description(meta["original_id"]).read_text(encoding="utf-8")
    new_hdr, fixed = header_from_description(desc, top)
    if new_hdr and [(n, d) for n, d, _ in _header_ports(header, top)] != [(n, d) for n, d, _ in _header_ports(new_hdr, top)]:
        defs = "".join(ln + "\n" for ln in header.splitlines() if ln.lstrip().startswith("`define"))
        header_lessons.append(f"[header] the header ports of the converted copy differ from the module declaration of the original, so the header was rebuilt from the original description.txt"
                              + (f" (the original declaration and the port description sections disagree; the description sections are followed: {'; '.join(fixed)[:400]})" if fixed else ""))
        header = defs + new_hdr
    return BenchItem(
        benchmark="chipverilog",
        id=rec["id"],
        category=meta.get("tier", "standalone"),
        top=top,
        prompt_text=(raw_description(meta["original_id"]).read_text(encoding="utf-8") if prompt_source == "raw" else rec["input"]),
        header_sv=header,
        incdirs=[str(d / x) for x in h.get("include_dirs", [])],
        cells=[str(d / c) for c in h.get("cell_files", [])],
        reference_rtl=[str(reference_file(des_dir(meta["original_id"])))],
        eval=EvalSpec(kind="chipverilog", extra={"header_lessons": header_lessons} if header_lessons else {}),
    )


def load_chipverilog(path: Path, src_root: Path, prompt_source: str = "cvdp") -> list[BenchItem]:
    if prompt_source not in PROMPT_SOURCES:
        raise ValueError(f"prompt_source is one of {PROMPT_SOURCES}: {prompt_source}")
    return [to_item(r, src_root, prompt_source) for r in load_records(path)]


_CHECK_RE = re.compile(r"^\s*\d+\s*ps\s+(Answer is correct|Error! \S+ is incorrect)\s+([0-9a-fA-Fxz]+)", re.M)
_EXPECT_RE = re.compile(r"==\s*\d+'h([0-9a-fA-F_]+)")
_STIM_RE = re.compile(r"^\s*(\w+)\s*=\s*\d+'([bh])([0-9a-fA-F_]+)\s*;", re.M)


def tb_stimuli(tb_text: str) -> list[dict[str, str]]:
    """Group the input assignments of the TB source (`opa = 64'b...;`) in check order. Only the most often assigned signals (operands) are used;
    signals assigned a few times such as clk, rst, enable are dropped. When the same name appears again it is the next check's input. Values in hexadecimal."""
    found = _STIM_RE.findall(tb_text)
    if not found:
        return []
    counts: dict[str, int] = {}
    for name, _, _ in found:
        counts[name] = counts.get(name, 0) + 1
    top = max(counts.values())
    recs: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for name, base, val in found:
        if counts[name] != top:
            continue
        if name in cur:
            recs.append(cur)
            cur = {}
        v = val.replace("_", "")
        cur[name] = format(int(v, 2), "x") if base == "b" else v.lower()
    if cur:
        recs.append(cur)
    return recs


def diagnose_sim(sim_log: str, tb_text: str = "") -> str:
    """Make a one-line diagnosis for Repair from the self-checking TB output ("Answer is correct / Error! out is incorrect <value>").
    It looks at whether only values are wrong, whether the same value appears at all check points (suspect pipeline depth or enable handling), and by how many checks expected values are shifted.
    If the TB source exists it is compared with the `== 64'h...` expected list. Empty string if the format does not match."""
    checks = _CHECK_RE.findall(sim_log)
    if not checks:
        return ""
    actual = [v.lower().replace("_", "") for _, v in checks]
    n_ok = sum(1 for k, _ in checks if k.startswith("Answer"))
    parts = [f"{n_ok} of {len(checks)} self checks match"]
    if len(actual) > 1 and len(set(actual)) == 1:
        parts.append("the output has the same value at every check: consecutive inputs do not come out in order, so first suspect pipeline depth (latency) or enable handling")
    expected = [v.lower().replace("_", "") for v in _EXPECT_RE.findall(tb_text)] if tb_text else []
    stim = tb_stimuli(tb_text) if tb_text else []
    if expected and len(expected) == len(actual) and n_ok < len(actual):
        # list input (if known), expected and actual for each wrong check: so Repair can recognize undefined inputs such as special values (denormal, overflow)
        bad = [i for i, (k, _) in enumerate(checks) if not k.startswith("Answer")][:5]
        parts += [f"check {i + 1}: " + (f"input {stim[i]} " if len(stim) == len(actual) else "")
                  + f"expected {expected[i]} actual {actual[i]}" for i in bad]
        best_k, best_hits = 0, 0
        for k in range(-(len(actual) - 1), len(actual)):
            hits = sum(1 for i, a in enumerate(actual) if 0 <= i - k < len(expected) and a == expected[i - k])
            if hits > best_hits:
                best_k, best_hits = k, hits
        if best_k and best_hits >= 2:
            # k>0: expected value i-k is seen at check i = output is late = the candidate latency is longer than the reference
            parts.append(f"the expected values come out {abs(best_k)} check interval(s) {'late' if best_k > 0 else 'early'} ({best_hits} match): "
                         f"the latency is {'longer' if best_k > 0 else 'shorter'} than the answer")
    return ". ".join(parts) + "."


def _verify(text: str, name: str, root: Path, timeout: int) -> tuple[dict | None, Path, str]:
    cdir = root / "result_root" / "rtlf" / name
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / f"{name}_t1.v").write_text(text, encoding="utf-8")
    p = run_group([sys.executable, str(TOOL), "verify", str(cdir), "--result-root", str(root / "result_root"),
                   "--report-dir", str(root / "reports"), "--timeout", str(timeout)], cwd=CV_ROOT, timeout=timeout + 30)
    (root / "verify.log").write_text(p.stdout + p.stderr, encoding="utf-8")
    rf = cdir / f"{name}_t1" / "result.json"
    return (json.loads(rf.read_text(encoding="utf-8")) if rf.exists() else None), cdir / f"{name}_t1", p.stdout + p.stderr


# states where the grading environment could not decide, not a candidate defect. There is no counterexample or failed check for Repair to work from
GRADER_DEFECT_STATUS = {
    "equivalence_error": "the equivalence tool could not judge (e.g. it cannot translate the memory cell $mem_v2 to SAT)",
    "equivalence_timeout": "equivalence check timeout",
    "reference_fail": "the answer RTL does not compile in the grading tool",
}


def grader_defect(r: dict) -> str:
    """The reason if the official verdict is a grading environment defect; empty if it is a failure the candidate must fix (compile, function, interface) or a pass."""
    why = GRADER_DEFECT_STATUS.get(r.get("status") or "")
    return f'{r.get("status")}: {why}. {str(r.get("reason", ""))[:300]}' if why else ""


def refute(item: BenchItem, text: str, eval_dir: Path, verdict: dict) -> dict:
    """An equivalence check that timed out says nothing. A random-input comparison can still show the candidate is wrong: then it is an ordinary
    function failure that Repair can work on. Finding no mismatch proves nothing, so the verdict stays a timeout (never a pass)."""
    try:
        cex = counterexample(item, text, Path(eval_dir) / "cex")
    except (OSError, subprocess.SubprocessError, ValueError):
        cex = ""
    if not cex:
        return verdict
    (Path(eval_dir) / "counterexample.log").write_text(cex + "\n", encoding="utf-8")
    return {**verdict, "status": "function_fail", "stage": "sim", "grader_defect": "", "diagnosis": cex,
            "log_tail": f"function_fail: {cex} (the official equivalence check timed out; this mismatch comes from a random-input comparison)"}


def evaluate(item: BenchItem, sv_files: list[Path], eval_dir: Path, timeout: int = 1800) -> dict[str, Any]:
    """Merge the candidate SV files into one, put it in the official result tree (`<root>/rtlf/<module>/<module>_t1.v`) and run the official verify.
    If two modules have the same name only the first (provided cell) is kept."""
    eval_dir = Path(eval_dir).resolve()
    des = Path(item.reference_rtl[0]).parent
    name = ("mips_" if des.parent.name == "mips_16" else "") + des.name
    # SVA of the emitted RTL is inside `ifndef SYNTHESIS. iverilog cannot read concurrent assertions, so turn it off as in RTLLM grading (-DSYNTHESIS)
    body, dropped = dedupe_modules("\n\n".join(Path(p).read_text(encoding="utf-8") for p in sv_files))
    text = "`define SYNTHESIS\n" + body
    try:
        r, adir, log = _verify(text, name, eval_dir, timeout)
    except subprocess.TimeoutExpired:   # the official tool overran its own --timeout: no verdict, and one problem must not stop the suite
        return refute(item, text, eval_dir, {"ok": False, "kind": "chipverilog", "status": "equivalence_timeout", "stage": "tool_error",
                                             "log_tail": "the official tool did not finish in time",
                                             "grader_defect": grader_defect({"status": "equivalence_timeout"})})
    if not r:
        return {"ok": False, "kind": "chipverilog", "stage": "tool_error", "log_tail": log[-1000:],
                "grader_defect": "the official tool left no result (grading tool error)"}
    ok = r.get("status") == "pass"
    # if equivalence fails keep the names of unproven outputs (a clue for Repair; the official counterexample summary is often only a banner)
    unproven = []
    if (eq := adir / "equivalence.log").exists():
        for m in re.finditer(r"Unproven \$equiv \S+: \\(\S+?)_gold(?: \[(\d+)\])?", eq.read_text(errors="replace")):
            if m.group(1) not in unproven:
                unproven.append(m.group(1))
    stage = {"compile_fail": "compile"}.get(r.get("status"), "sim")
    try:   # submodules the official tool could not find on the reference side and replaced with stubs (JSON string). If present, the grading criterion is not the reference
        stubs = json.loads(r.get("generated_stub_modules") or "[]")
    except (TypeError, ValueError):
        stubs = []
    # for a failed self-checking TB, Repair cannot see latency problems from the value list alone. Read the output pattern and prefix a one-line diagnosis
    diag = ""
    if not ok and (sl := adir / "sim.log").exists():
        tbs = sorted(p for p in des.glob("*.v") if re.search(r"tb|test", p.name, re.I))
        diag = diagnose_sim(sl.read_text(errors="replace"), tbs[0].read_text(errors="replace") if tbs else "")
    # problems graded only by equivalence have no TB, so Repair and external correction have no evidence. Run reference and candidate on the same random inputs and give the first mismatch as a counterexample
    if not ok and r.get("flow") == "equivalence" and r.get("status") == "function_fail" and not stubs:
        try:
            cex = counterexample(item, text, eval_dir / "cex")
        except (OSError, subprocess.SubprocessError, ValueError):
            cex = ""
        if cex:
            (eval_dir / "counterexample.log").write_text(cex + "\n", encoding="utf-8")
            diag = (diag + "\n" if diag else "") + cex
    gd = grader_defect(r)
    if not ok and stubs and not gd:
        gd = f"missing_submodules: official tool graded with stub(s) {stubs} missing from dataset"
    verdict = {"ok": ok, "kind": "chipverilog", "status": r.get("status"), "flow": r.get("flow"), "proof_type": r.get("proof_type"),
            "stage": stage, "unproven_outputs": unproven, "deduped_modules": dropped, "diagnosis": diag, "stub_modules": stubs,
            "grader_defect": gd,
            "log_tail": "" if ok else (f'{r.get("status")}: ' + (diag + " " if diag else "")
                                       + (f"submodule {stubs} of the answer is not in the dataset, so graded with the official tool's stub (grading defect). " if stubs else "")
                                       + (f"outputs not proven equivalent to the answer {unproven[:20]} (cycle-by-cycle comparison). " if unproven else "")
                                       + f'{r.get("reason", "")} {r.get("counterexample_summary", "")}')[:1500 + len(diag)]}
    return refute(item, text, eval_dir, verdict) if r.get("status") == "equivalence_timeout" and not stubs else verdict


CEX_CYCLES = 300
CEX_SEEDS = ((1, 0.0), (2, 0.04), (3, 0.04))   # (random seed, probability of reapplying reset). The first 2 cycles are always reset


def _width(w: str) -> int:
    m = re.fullmatch(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", w.strip()) if w else None
    return abs(int(m.group(1)) - int(m.group(2))) + 1 if m else (1 if not w.strip() else 64)


def counterexample(item: BenchItem, cand_text: str, work: Path) -> str:
    """Simulate the reference RTL and the candidate separately on the same random inputs (initial reset, occasional reset after) and compare outputs every cycle.
    Summarize the first mismatch and the inputs, expected and actual values around it (the reference code is not given). Same cycle-level comparison as the official verdict (bounded-depth equivalence)."""
    import random
    import shutil
    from experiments.bench.common import mismatch_trace
    from experiments.bench.common.to_spec import port_reset_traits
    if not shutil.which("iverilog"):
        return ""
    ports = _decl_ports(item.header_sv, item.top) or []
    ins = [(n, _width(w)) for n, d, w in ports if d == "input"]
    outs = [(n, _width(w)) for n, d, w in ports if d == "output"]
    if not outs:
        return ""
    clocks = [n for n, w in ins if w == 1 and re.search(r"(?:^|_)(?:clk|clock)(?:_|$)|^clk|clk$", n, re.I)]
    resets = {}
    for n, w in ins:
        if w == 1 and n not in clocks and re.search(r"rst|reset", n, re.I):
            active, _ = port_reset_traits(item.prompt_text, n)
            resets[n] = active or ("low" if re.search(r"(?:_n|n)$|^n[A-Z_]", n) else "high")
    data = [(n, w) for n, w in ins if n not in clocks and n not in resets]
    des = Path(item.reference_rtl[0]).parent
    incs = [f"-I{d}" for d in [*item.incdirs, str(des), str(des.parent)]]
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    (work / "cand.v").write_text(cand_text, encoding="utf-8")
    best: tuple[int, str] | None = None
    for seed, p_rst in CEX_SEEDS:
        rnd = random.Random(seed)
        stim = []
        for c in range(CEX_CYCLES):
            v = {n: format(rnd.getrandbits(w), f"0{w}b") for n, w in data}
            for n, a in resets.items():
                on = c < 2 or rnd.random() < p_rst
                v[n] = "1" if on == (a == "high") else "0"
            stim.append(v)
        decl = "".join(f"  reg {f'[{w - 1}:0] ' if w > 1 else ''}{n};\n" for n, w in ins) \
            + "".join(f"  wire {f'[{w - 1}:0] ' if w > 1 else ''}{n};\n" for n, w in outs)
        conn = ", ".join(f".{n}({n})" for n, _, _ in ports if any(n == x for x, _ in ins + outs))
        body = "".join("    " + " ".join(f"{n} = {len(b)}'b{b};" for n, b in v.items())
                       + f" #3 $fdisplay(fd, \"{' '.join(['%b'] * len(outs))}\", {', '.join(n for n, _ in outs)}); #7;\n" for v in stim)
        tb = ("`timescale 1ns/1ps\nmodule rtlf_cex_tb;\n" + decl + f"  {item.top} dut({conn});\n  integer fd;\n"
              + "".join(f"  initial {c} = 1'b0;\n  always #5 {c} = ~{c};\n" for c in clocks)
              + "  initial begin\n    fd = $fopen(\"out.txt\", \"w\");\n    #1;\n" + body + "    $fclose(fd);\n    $finish;\n  end\nendmodule\n")
        (work / "tb.v").write_text(tb, encoding="utf-8")
        res = {}
        for side, src in (("ref", item.reference_rtl[0]), ("cand", str(work / "cand.v"))):
            # provided submodules the source instantiates but does not define itself
            own = modules_in_files([Path(src)])
            extra = [c for c in item.cells if Path(c).is_file() and not own & modules_in_files([Path(c)])]
            d = work / f"s{seed}_{side}"
            d.mkdir(exist_ok=True)
            comp = subprocess.run(["iverilog", "-g2012", *incs, "-o", str(d / "sim"), "-s", "rtlf_cex_tb", str(work / "tb.v"), src, *extra],
                                  capture_output=True, text=True, timeout=300)
            if comp.returncode != 0:
                return ""
            subprocess.run(["vvp", "-n", str(d / "sim")], cwd=d, capture_output=True, text=True, timeout=300)
            res[side] = (d / "out.txt").read_text(encoding="utf-8", errors="replace").split("\n") if (d / "out.txt").exists() else []
        rows = []
        for c, (le, la) in enumerate(zip(res["ref"], res["cand"])):
            e, a = le.split(), la.split()
            if len(e) != len(outs) or len(a) != len(outs):
                break
            rows.append({"cyc": c, "time": None, "ins": {n: stim[c][n] for n in [*resets, *(x for x, _ in data)]},
                         "exp": {n: e[k] for k, (n, _) in enumerate(outs)}, "act": {n: a[k] for k, (n, _) in enumerate(outs)}})
        first = next((i for i, r in enumerate(rows) if any(mismatch_trace.differs(r["exp"][o], r["act"][o]) for o in r["exp"])), None)
        if first is not None and (best is None or first < best[0]):
            src = f"same random inputs to answer and candidate, seed {seed}, reset in the first 2 cycles" + (f", then reset with probability {p_rst:.0%} each cycle" if p_rst else "")
            best = (first, mismatch_trace.summarize(rows, clocks[0] if clocks else "clk", src))
    return best[1] if best else ""


def official_verdict(rec: dict, rtl_code: str, work_dir: Path) -> dict[str, Any]:
    """Grade one CVDP record and any engine's generated RTL string with the official tool (same verdict for all engines in cross-engine comparison).
    `include files added by the CVDP conversion (e.g. defines.vh) do not exist in the official tool, so they are expanded with the record's file of the same name."""
    work_dir = Path(work_dir).resolve()
    files = {**rec.get("context", {}), **rec["harness"]["files"]}   # include targets are looked up in harness, otherwise context

    def inline(m: re.Match) -> str:
        name = m.group(1)
        return next((v for k, v in files.items() if k == name or k.endswith("/" + name)), m.group(0))

    if not rtl_code.strip():
        return {"ok": False, "kind": "chipverilog", "status": "no_rtl", "log_tail": "no generated RTL"}
    work_dir.mkdir(parents=True, exist_ok=True)
    cand = work_dir / "cand.v"
    cand.write_text(re.sub(r'`include\s+"([^"]+)"', inline, rtl_code), encoding="utf-8")
    return evaluate(to_item(rec, work_dir / "src"), [cand], work_dir / "eval")
