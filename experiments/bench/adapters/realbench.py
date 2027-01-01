"""B3: RealBench adapter and grading (BENCHMARK_PLAN B3).

Two inputs are combined.
- The original dataset (`build/datasets/RealBench`): `<domain>/<module>/<module>.md` (decrypted specification; refers to block and FSM figures in `figures/`) and
  `verification/` (Verilator self-checking TB). The specification body is the original .md as is. The defines document appended by `problems.jsonl` and the
  additional guidance of the pymtl converted version are not included: macros are given as include files (`rtl/include`), and the guidance is an interpretation not in the original.
- pymtl converted version (`build/cvdp_datasets/cvdp_realbench.jsonl`): module header (`metadata.header_sv`), include files, system-level submodules,
  TB bundle (`tb/`: *_testbench.sv, *_stimulus_gen.sv, *_ref.sv, library .v).

Grading is the same as the official flow (run_verify.py: run the TB with Verilator; pass if there is no "Hint: Output 'x' has N mismatches" line).
The reference model (`tb/*_ref.sv`, `ref/gold.v`) is used only for grading and never given to agents. No formal verification (JasperGold).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from experiments.bench.common import mismatch_trace
from experiments.bench.common.modules import merge_candidate, modules_in_files, module_names
from experiments.bench.common.schema import BenchItem, EvalSpec

ROOT = next((d for d in Path(__file__).resolve().parents if (d / "build" / "datasets").exists()), Path(__file__).resolve().parents[3])
CONV_DEFAULT = ROOT / "build" / "cvdp_datasets" / "cvdp_realbench.jsonl"
RAW_DEFAULT = ROOT / "build" / "datasets" / "RealBench"

# same Verilator options as the official Makefile/run_sim.sh (warnings are not fatal)
VERILATOR_FLAGS = ["-cc", "--exe", "--binary", "--timing", "--assert", "-j", "0", "-Wno-fatal",
                   "-Wno-DECLFILENAME", "-Wno-PINMISSING", "-Wno-IMPLICIT", "-Wno-WIDTHTRUNC", "-Wno-WIDTHEXPAND",
                   "-Wno-CASEINCOMPLETE", "-Wno-CASEOVERLAP", "-Wno-LATCH", "-Wno-UNOPTFLAT", "-Wno-MULTIDRIVEN",
                   "-Wno-ASCRANGE", "-Wno-EOFNEWLINE", "-Wno-TIMESCALEMOD"]
_MISMATCH_RE = re.compile(r"Hint: Output '(\w+)' has (\d+) mismatches\. First mismatch occurred at time (\d+)")
# another TB format: "Hint: Output m_wb_cyc_o: 473 errors, first at time 265" (sd_fifo_tx_filler, etc.)
_MISMATCH2_RE = re.compile(r"Hint: Output `?'?(\w+)'?`?: (\d+) errors, first at time (\d+)")
_TOTAL_RE = re.compile(r"Total mismatched samples is (\d+) out of (\d+) samples")
_FIG_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def load_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def raw_doc(raw_root: Path, domain: str, module: str) -> Path:
    """Original specification .md. System-level ones are also under the domain directory (sdc/sdc_controller/sdc_controller.md)."""
    p = Path(raw_root) / domain / module / f"{module}.md"
    if not p.exists():
        raise FileNotFoundError(f"no RealBench original spec (check that make decrypt was run): {p}")
    return p


def ensure_figure(doc: Path, rel_link: str) -> Path:
    """If figure files referenced by the specification are missing locally, restore them automatically from the local git repository or the original dataset (HuggingFace/GitHub)."""
    import urllib.parse
    import urllib.request
    clean_rel = rel_link.split("?")[0].replace("%20", " ").lstrip("./")
    p = doc.parent / clean_rel
    if p.exists():
        return p
    raw_root = doc.parents[2]
    try:
        repo_rel = p.resolve().relative_to(raw_root.resolve()).as_posix()
    except ValueError:
        return p
    if (raw_root / ".git").exists():
        subprocess.run(["git", "-C", str(raw_root), "checkout", "-q", "--", repo_rel], check=False)
        if p.exists():
            return p
    quoted = "/".join(urllib.parse.quote(seg) for seg in repo_rel.split("/"))
    for base_url in (
        "https://huggingface.co/datasets/Pengwei-Jin/RealBench/resolve/main",
        "https://raw.githubusercontent.com/IPRC-DIP/RealBench/main",
    ):
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(f"{base_url}/{quoted}", p)
            if p.exists() and p.stat().st_size > 0:
                return p
        except Exception:
            if p.exists():
                p.unlink(missing_ok=True)
    return p


def figures_of(doc: Path, text: str) -> list[Path]:
    """Collect the figures referenced by the specification (restored from the original if missing) and unlinked figures in figures/<subfolder>/ (sd_cmd_master fig5, fig6, etc.)."""
    out: list[Path] = []
    for rel in _FIG_RE.findall(text):
        if rel.startswith(("http://", "https://")):
            continue
        p = ensure_figure(doc, rel)
        if p.exists() and p not in out:
            out.append(p)
    fig_dir = doc.parent / "figures"
    if fig_dir.is_dir():
        for sub_img in sorted(fig_dir.glob("*/*")):
            if sub_img.is_file() and sub_img.suffix.lower() in (".png", ".jpg", ".jpeg") and sub_img not in out:
                out.append(sub_img)
    return out


def _is_tb_side(rel: str) -> bool:
    return rel.startswith("tb/") and rel.endswith((".v", ".sv")) and not rel.endswith(("_testbench.sv", "_stimulus_gen.sv", "_ref.sv"))


def to_item(rec: dict, raw_root: Path, src_root: Path) -> BenchItem:
    h, meta = rec["harness"], rec["metadata"]
    # system-level original_id has the system_ prefix. The converted top_module is wrong in places (e203_cpu_top → configuration), so it is not used
    module, domain, level = re.sub(r"^system_", "", meta["original_id"]), meta["ip_domain"], meta["level"]
    d = Path(src_root).resolve() / rec["id"]
    for rel, text in h["files"].items():
        if rel.startswith("src/") or rel == "run_sim.sh":
            continue
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    doc = raw_doc(raw_root, domain, module)
    raw_prompt_txt = doc.read_text(encoding="utf-8", errors="replace")
    fig_list = [str(f) for f in figures_of(doc, raw_prompt_txt)]
    from experiments.bench.common.figure_to_nl import inject_figure_descriptions
    prompt, _ = inject_figure_descriptions(raw_prompt_txt, fig_paths=fig_list, module_name=module)
    incs = sorted({str((d / rel).parent) for rel in h["files"] if rel.startswith("rtl/include/")})
    tb = sorted(rel for rel in h["files"] if rel.startswith("tb/"))
    testbench = [rel for rel in tb if rel.endswith("_testbench.sv")]
    stimulus = [rel for rel in tb if rel.endswith("_stimulus_gen.sv")]
    refs = [rel for rel in tb if rel.endswith("_ref.sv")] + (["ref/gold.v"] if "ref/gold.v" in h["files"] else [])
    # cells the candidate may use: system-level submodules and TB-side libraries (sirv_gnrl_*, etc.). defines/config are include files, so excluded
    # if the same module is in two places, show the design the TB-side version that grading compiles (the earlier one stays)
    raw_cells = [rel for rel in tb if _is_tb_side(rel) and not re.search(r"defines|config", Path(rel).name)]
    raw_cells += [rel for rel in h["files"] if rel.startswith("rtl/submodules/")]
    seen_mods: set[str] = set()
    cells = []
    for rel in raw_cells:
        mods = module_names(h["files"][rel])
        if mods and all(m in seen_mods for m in mods):
            continue
        seen_mods.update(mods)
        cells.append(rel)
    if not testbench:
        raise FileNotFoundError(f"no RealBench TB: {rec['id']}")
    tb_top = re.search(r"^\s*module\s+(\w+)", h["files"][testbench[0]], re.M)
    # the converted header was made from the port declaration of the reference. If the module name differs (conversion defect), give the reference file path so strip_to_header extracts only the ports
    header = meta.get("header_sv", "")
    if not re.search(rf"^\s*module\s+{re.escape(module)}\b", header, re.M):
        header = str(d / "ref" / "gold.v")
    return BenchItem(
        benchmark="realbench",
        id=rec["id"],
        category=level,
        top=module,
        prompt_text=prompt,
        header_sv=header,
        incdirs=incs + [str(d / "tb"), str(d)],
        cells=[str(d / c) for c in cells],
        reference_rtl=[str(d / r) for r in refs],
        attachments=fig_list,
        eval=EvalSpec(kind="realbench", tb_files=[str(d / r) for r in testbench + stimulus],
                      extra={"harness_dir": str(d), "tb_top": tb_top.group(1) if tb_top else "tb",
                             "tb_side": [str(d / r) for r in tb if _is_tb_side(r)], "level": level, "domain": domain}),
    )


def load_realbench(conv_path: Path | None, src_root: Path, raw_root: Path | None = None) -> list[BenchItem]:
    return [to_item(r, Path(raw_root or RAW_DEFAULT), src_root) for r in load_records(Path(conv_path or CONV_DEFAULT))]


def diagnose(sim_log: str) -> tuple[list[dict[str, Any]], tuple[int, int] | None]:
    """Extract (list of wrong outputs, (total mismatches, total samples)) from the TB output."""
    bad = [{"output": o, "mismatches": int(n), "first_time": int(t)}
           for o, n, t in _MISMATCH_RE.findall(sim_log) + _MISMATCH2_RE.findall(sim_log)]
    tot = _TOTAL_RE.search(sim_log)
    return bad, ((int(tot.group(1)), int(tot.group(2))) if tot else None)


def evaluate(item: BenchItem, sv_files: list[Path], eval_dir: Path, timeout: int = 1800) -> dict[str, Any]:
    """Merge candidate SV into one file (excluding modules the TB side compiles separately) and run it with the official TB in Verilator."""
    if not shutil.which("verilator"):
        return {"ok": False, "kind": "realbench", "stage": "tool_error", "log_tail": "verilator is not installed"}
    eval_dir = Path(eval_dir).resolve()
    eval_dir.mkdir(parents=True, exist_ok=True)
    x = item.eval.extra
    hdir = Path(x["harness_dir"])
    tb_side = [Path(p) for p in x.get("tb_side", [])]
    refs = [Path(p) for p in item.reference_rtl if Path(p).name.endswith("_ref.sv")]
    provided = modules_in_files(tb_side + refs)
    text, dropped = merge_candidate([Path(p) for p in sv_files], provided)
    cand = eval_dir / f"{item.top}.sv"
    cand.write_text(text, encoding="utf-8")
    tb_top = x.get("tb_top", "tb")
    # the official Makefile compiles `*v` in name order. The reference (_ref) that includes definitions must come before the TB so the TB sees the macros
    files = sorted([str(cand), *[str(Path(p)) for p in item.eval.tb_files], *[str(p) for p in refs], *[str(p) for p in tb_side]],
                   key=lambda f: Path(f).name)
    incs = [f"-I{i}" for i in [str(eval_dir), *item.incdirs, str(hdir / "tb"), str(hdir / "rtl" / "include")]]
    cmd = ["verilator", *VERILATOR_FLAGS, *incs, "--Mdir", str(eval_dir / "obj_dir"), "--top", tb_top, *files]
    try:
        comp = subprocess.run(cmd, cwd=eval_dir, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "kind": "realbench", "stage": "compile", "log_tail": "Verilator build timeout"}
    (eval_dir / "compile.log").write_text(" ".join(cmd) + "\n" + comp.stdout + comp.stderr, encoding="utf-8")
    if comp.returncode != 0 or not (eval_dir / "obj_dir" / f"V{tb_top}").exists():
        errs = [ln for ln in (comp.stdout + comp.stderr).splitlines() if ln.startswith("%Error")]
        return {"ok": False, "kind": "realbench", "stage": "compile", "returncode": comp.returncode, "deduped_modules": dropped,
                "log_tail": ("\n".join(errs) or comp.stdout + comp.stderr)[-1500:]}
    try:
        sim = subprocess.run([str(eval_dir / "obj_dir" / f"V{tb_top}")], cwd=eval_dir, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "kind": "realbench", "stage": "sim_timeout", "deduped_modules": dropped, "log_tail": "simulation timeout"}
    out = sim.stdout + sim.stderr
    (eval_dir / "sim.log").write_text(out, encoding="utf-8")
    bad, total = diagnose(out)
    ok = sim.returncode == 0 and not bad and total is not None and total[0] == 0 and total[1] > 0
    diag = ""
    if bad:
        diag = "wrong outputs: " + ", ".join(f"{b['output']} ({b['mismatches']}, first mismatch {b['first_time']}ps)" for b in bad[:8]) + "."
    elif total is None:
        diag = "the TB printed no result summary (the simulation did not finish or was stopped)."
    trace = ""
    if not ok:
        try:
            trace = trace_mismatch(item, cmd, files, eval_dir, timeout)
        except (OSError, subprocess.SubprocessError, ValueError):
            trace = ""
        if trace:
            (eval_dir / "mismatch_trace.log").write_text(trace + "\n", encoding="utf-8")
            diag += "\n" + trace
    return {"ok": ok, "kind": "realbench", "stage": "sim", "returncode": sim.returncode, "mismatches": bad, "total": total,
            "deduped_modules": dropped, "diagnosis": diag,
            "log_tail": "" if ok else (diag + " " + out[-1200:])[:1500 + len(trace)]}


_SAMPLE_RE = re.compile(r"always\s*@\s*\(([^)]*)\)\s*begin\s*\n\s*stats1\.clocks\s*\+\+")


def trace_mismatch(item: BenchItem, cmd: list[str], files: list[str], eval_dir: Path, timeout: int) -> str:
    """Add a sample recorder to a copy of the official TB, rerun, and summarize the first mismatch per signal with the inputs, expected (reference model) and actual values around it.
    Records at the same edge as the sample points the TB compares (the always block counting stats1.clocks). Not used for the official verdict."""
    from experiments.bench.adapters.chipverilog import _decl_ports
    tb_top = item.eval.extra.get("tb_top", "tb")
    tb_file = next((Path(f) for f in files if re.search(rf"^\s*module\s+{re.escape(tb_top)}\b", Path(f).read_text(
        encoding="utf-8", errors="replace"), re.M)), None)
    if tb_file is None:
        return ""
    text = tb_file.read_text(encoding="utf-8", errors="replace")
    ports = _decl_ports(item.header_sv, item.top) or []
    has = lambda n: re.search(rf"\b{re.escape(n)}\b", text) is not None
    outs = [n for n, d, _ in ports if d == "output" and has(f"{n}_ref") and has(f"{n}_dut")]
    ins = [n for n, d, _ in ports if d == "input" and has(n)]
    m = _SAMPLE_RE.search(text)
    event = m.group(1) if m else ("posedge clk" if has("clk") else "")
    if not outs or not event:
        return ""
    clocks = [re.sub(r"\b(?:posedge|negedge)\s+", "", e).strip() for e in event.split(",")]
    clock = clocks[0]
    ins = [n for n in ins if n not in clocks]   # the clock of the sampling edge always has the same value, so it is left out of the table
    fmt = " ".join(["%0t", *["%b"] * len(ins), "|", *["%b"] * (2 * len(outs))])
    args = ", ".join(["$time", *ins, *[f"{o}_ref, {o}_dut" for o in outs]])
    # registers and wires of the candidate (top and submodules): our own values, which show where inside the design the first mismatch comes from
    codes = [Path(f).read_text(encoding="utf-8", errors="replace") for f in files if Path(f).suffix in (".sv", ".v") and Path(f) != tb_file]
    inst = re.search(rf"^\s*{re.escape(item.top)}\b\s*(?:#\s*\((?:[^()]|\([^()]*\))*\)\s*)?([A-Za-z_]\w*)\s*\(", text, re.M)
    inner, deps = signal_graph(codes, item.top) if inst else ([], {})
    inner = [n for n in inner if n not in {p for p, _, _ in ports}]
    if inner:
        fmt += " | " + " ".join(["%b"] * len(inner))
        args += "".join(f", {inst.group(1)}.{n}" for n in inner)
    mon = (f"\n    // rtl-factory mismatch recorder (unrelated to the official verdict)\n    integer rtlf_fd = $fopen(\"trace.txt\", \"w\");\n"
           f"    always @({event}) $fdisplay(rtlf_fd, \"{fmt}\", {args});\n")
    start = re.search(rf"^\s*module\s+{re.escape(tb_top)}\b", text, re.M).start()
    end = text.find("endmodule", start)
    if end < 0:
        return ""
    tdir = eval_dir / "trace"
    tdir.mkdir(exist_ok=True)
    (tdir / tb_file.name).write_text(text[:end] + mon + text[end:], encoding="utf-8")
    tcmd = [c if c != str(tb_file) else str(tdir / tb_file.name) for c in cmd]
    tcmd[tcmd.index("--Mdir") + 1] = str(tdir / "obj_dir")
    comp = subprocess.run(tcmd, cwd=tdir, capture_output=True, text=True, timeout=timeout)
    if comp.returncode != 0 or not (tdir / "obj_dir" / f"V{tb_top}").exists():
        return ""
    subprocess.run([str(tdir / "obj_dir" / f"V{tb_top}")], cwd=tdir, capture_output=True, text=True, timeout=timeout)
    rows, internal = [], []
    for i, ln in enumerate((tdir / "trace.txt").read_text(encoding="utf-8", errors="replace").splitlines()):
        left, _, right = ln.partition("|")
        right, _, deep = right.partition("|")
        lv, rv = left.split(), right.split()
        if len(lv) != 1 + len(ins) or len(rv) != 2 * len(outs):
            continue
        rows.append({"cyc": i, "time": lv[0], "ins": dict(zip(ins, lv[1:])),
                     "exp": {o: rv[2 * k] for k, o in enumerate(outs)}, "act": {o: rv[2 * k + 1] for k, o in enumerate(outs)}})
        internal.append(deep.split())
    out = mismatch_trace.summarize(rows, clock, "official TB stimulus, expected = output of the TB's answer model")
    first = next((k for k, r in enumerate(rows) if any(mismatch_trace.differs(r["exp"][o], r["act"][o]) for o in outs)), None)
    if out and inner and first is not None:
        wrong = [o for o in outs if mismatch_trace.differs(rows[first]["exp"][o], rows[first]["act"][o])]
        shown = [inner.index(n) for n in nearest(wrong, inner, deps)]
        out += "\ninternal signals of your design before the first mismatch (cycle: name=value):" + "".join(
            f"\n{rows[k]['cyc']}: " + " ".join(f"{inner[j]}={mismatch_trace.show(internal[k][j])}" for j in shown if j < len(internal[k]))
            for k in range(max(0, first - 3), first + 1))
    return out


_DECL = re.compile(r"^\s*(?:(?:input|output|inout)\s+)?(?:reg|logic|wire)\b(?:\s+(?:signed|unsigned))?(?:\s*\[[^\]]*\])*\s+([A-Za-z_]\w*)\s*(?:;|=|,|$)", re.M)
_PORT_OUT = re.compile(r"\boutput\b\s*(?:reg|logic|wire)?\s*(?:signed\s*)?(?:\[[^\]]*\]\s*)*([A-Za-z_]\w*)")
_INST = re.compile(r"^\s*([A-Za-z_]\w*)\s*(?:#\s*\((?:[^()]|\([^()]*\))*\)\s*)?([A-Za-z_]\w*)\s*\(((?:[^;])*)\)\s*;", re.M)
_CONN = re.compile(r"\.([A-Za-z_]\w*)\s*\(((?:[^()]|\([^()]*\))*)\)")


def signal_graph(codes: list[str], top: str, limit: int = 200) -> tuple[list[str], dict[str, set[str]]]:
    """(packed signals of `top` and the modules below it as hierarchical names, without top's ports; {signal: signals it is computed from}).
    A text scan of emitted RTL: arrays are left out and a dependency may be counted that a parser would not, which only affects the order."""
    mods: dict[str, tuple[str, str]] = {}
    for code in codes:
        code = re.sub(r"//[^\n]*|/\*.*?\*/", "", code, flags=re.S)
        for m in re.finditer(r"^\s*module\s+(\w+)(.*?\))\s*;(.*?)^\s*endmodule", code, re.M | re.S):
            mods.setdefault(m.group(1), (m.group(2), re.sub(r"\b(function|task)\b.*?\bend\1\b", "", m.group(3), flags=re.S)))
    names: list[str] = []
    deps: dict[str, set[str]] = {}

    def walk(module: str, prefix: str, depth: int) -> None:
        header, body = mods[module]
        declared = _DECL.findall(body)
        if prefix:
            declared += _PORT_OUT.findall(header)
        names.extend(prefix + n for n in dict.fromkeys(declared))
        for chunk in re.split(r"^(?=\s*(?:always\w*|assign)\b)", body, flags=re.M):
            if not re.match(r"\s*(always|assign)", chunk):
                continue
            used = {prefix + i for i in re.findall(r"(?<![\w'.])[A-Za-z_]\w*", chunk)}
            for lhs in re.findall(r"\b([A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)?(?:<=|(?<![=!<>])=(?!=))", chunk):
                deps.setdefault(prefix + lhs, set()).update(used - {prefix + lhs})
        for child, inst, conns in _INST.findall(body):
            if child not in mods or depth > 4:
                continue
            outs = set(_PORT_OUT.findall(mods[child][0]))
            for port, expr in _CONN.findall(conns):
                inner, outer = f"{prefix}{inst}.{port}", {prefix + i for i in re.findall(r"(?<![\w'.])[A-Za-z_]\w*", expr)}
                if port in outs:
                    for o in outer:
                        deps.setdefault(o, set()).add(inner)
                else:
                    deps.setdefault(inner, set()).update(outer)
            walk(child, f"{prefix}{inst}.", depth + 1)

    if top in mods:
        walk(top, "", 0)
    return names[:limit], deps


def nearest(outputs: list[str], names: list[str], deps: dict[str, set[str]], limit: int = 24) -> list[str]:
    """The traced signals the wrong outputs are computed from, closest first; then the rest in declaration order."""
    seen, order, front = set(outputs), [], list(outputs)
    while front:
        front = [d for n in front for d in sorted(deps.get(n, ())) if d not in seen and not seen.add(d)]
        order += front
    known = set(names)
    return list(dict.fromkeys([n for n in order if n in known] + names))[:limit]
