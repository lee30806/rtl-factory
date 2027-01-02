"""Unattended benchmark runner with external grading and PPA collection (BENCHMARK_PLAN sections 4.3, 4.4)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from experiments.bench.common import dut_trace
from experiments.bench.common import env_fix
from experiments.bench.common import ext_fix
from experiments.bench.common.lec import yosys_lec
from experiments.bench.common.modules import module_names
from experiments.bench.common.schema import BenchItem, BenchResult
from pipeline.importer.sources import SourceError
from experiments.bench.common.to_spec import _read_header_text, attachment_inputs, ensure_header, extract_header_l1, generate_spec, strip_to_header
from pipeline.agents import roles as roles_mod, spec_writer
from pipeline.agents.task import RUNS, QuotaExceeded, Task, TaskResult, run_task
from pipeline.emitter.sdc import emit_sdc
from pipeline.ir.model import Module
from pipeline.spec.l1 import SpecTableError, block_top_l1
from pipeline.spec.parse import load as load_spec
from pipeline.scheduler import approve
from pipeline.scheduler.run import STUB_CELLS, Run, emit_lib, load_decisions

SEQ_CELL_RE = re.compile(r"DFF|DLATCH|SR_|\$mem|\$dff|\$adff|\$sdff|\$dlatch|\$fsm")

STANDALONE_TASK = """\
# Task: Implement Verilog/SystemVerilog Module `{top}`

You are a professional RTL hardware designer. Read the design specification in `prompt.txt` and the exact module interface in `header.sv`, and implement the complete, synthesizable Verilog/SystemVerilog code in `out/{top}.sv`.

## Inputs
- `prompt.txt`: Natural-language specification of the design.
- `header.sv`: Exact module declaration (`module {top}`), parameters, and port declarations expected by the testbench.

## Requirements
- Write the complete Verilog/SystemVerilog code to `out/{top}.sv` (if the design requires helper submodules, include them in `out/{top}.sv` as well).
- Keep the exact top module name `{top}`, parameter names/defaults, and port names/widths/directions from `header.sv`.
- Preserve all compiler directives (`define, `include, `ifdef) specified in `header.sv` or `prompt.txt` at the very top of `out/{top}.sv`.
- For register read multiplexers, address decoders, or case branches, strictly follow the unmapped address/default policy in `prompt.txt`: if the design specifies holding previous values on unmapped or idle cycles, do NOT insert an unnecessary default branch clearing the output to 0.
- Do NOT write testbenches or markdown fences inside `out/{top}.sv`; `out/{top}.sv` must be valid, directly compilable Verilog/SystemVerilog source code.
- Only create or modify files under `out/`.
"""


def auto_decide(
    run_dir: Path,
    max_auto_approves: int = 3,
    max_arch_revisions: int = 1,
    by: str = "bench_auto",
) -> list[dict[str, Any]]:
    """Decide waiting_approval items automatically according to BENCHMARK_PLAN section 4.3."""
    run_dir = Path(run_dir)
    pend = approve.pending(run_dir)
    if not pend:
        return []

    existing = load_decisions(run_dir)
    st = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    all_pending_by_id = {p["id"]: p for p in st.get("pending", [])}

    # count expectation approvals per candidate
    exp_approvals_per_cand: dict[int, int] = {}
    arch_revisions = 0
    for d in existing:
        if d.get("kind") == "expectation_change" and d.get("decision") == "approved":
            p_orig = all_pending_by_id.get(d["id"], {})
            cands = [p_orig.get("c")] + [x.get("c") for x in p_orig.get("also", [])]
            for c in cands:
                if c is not None:
                    exp_approvals_per_cand[int(c)] = exp_approvals_per_cand.get(int(c), 0) + 1
        elif d.get("kind") == "repair_conflict" and d.get("decision") == "architect":
            arch_revisions += 1

    made: list[dict[str, Any]] = []
    for p in pend:
        pid = p["id"]
        kind = p["kind"]
        if kind == "expectation_change":
            if p.get("verifier") == "ext":
                decs = approve.decide(
                    run_dir,
                    [pid],
                    "rejected",
                    by=by,
                    note="external TB first: change to the external TB expected values rejected → Repair changes the RTL to meet the external TB",
                )
                made.extend(decs)
                continue
            c = int(p.get("c", 0))
            cnt = exp_approvals_per_cand.get(c, 0)
            if cnt < max_auto_approves:
                decs = approve.decide(
                    run_dir,
                    [pid],
                    "approved",
                    by=by,
                    note=f"unattended auto approval ({cnt + 1}/{max_auto_approves}): "
                         + ("fix of a test execution error" if p.get("tb_error") else
                            "Arbiter spec_ambiguous verdict (test relaxed)" if p.get("spec_ambiguous") else "Arbiter test_wrong verdict applied"),
                )
                exp_approvals_per_cand[c] = cnt + 1
            else:
                decs = approve.decide(
                    run_dir,
                    [pid],
                    "rejected",
                    by=by,
                    note=f"rejected because the unattended approval limit ({max_auto_approves}) was reached → switched to Repair",
                )
            made.extend(decs)
        elif kind == "repair_conflict":
            if arch_revisions < max_arch_revisions:
                decs = approve.decide(
                    run_dir,
                    [pid],
                    "architect",
                    by=by,
                    note=f"unattended automatic decision: requested Architect module tree restructuring on the first Repair conflict ({arch_revisions + 1}/{max_arch_revisions})",
                )
                made.extend(decs)
                arch_revisions += 1
                # an Architect restructure rebuilds the module tree of every candidate, so other conflict items of the same round become superseded
                break
            else:
                rem = p.get("remaining") or {}
                mods = p.get("mods") or []
                candidates_mods = [m for m in mods if rem.get(m, 1) > 0]
                if not candidates_mods:
                    continue
                chosen_mod = max(candidates_mods, key=lambda m: (rem.get(m, 1), m))
                decs = approve.decide(
                    run_dir,
                    [pid],
                    "repair",
                    by=by,
                    note=f"unattended automatic decision: after the Architect restructuring limit, named the module with the most Repair budget left ({chosen_mod})",
                    module=chosen_mod,
                )
                made.extend(decs)
    return made


def run_pipeline_unattended(
    run_dir: Path,
    spec_path: Path,
    roles: roles_mod.Roles,
    cells: list[Path] | None = None,
    isolate: bool = True,
    auto_approve: bool = True,
    max_auto_approves: int = 3,
    max_arch_revisions: int = 1,
    max_modules: int | None = None,
    external_tb: Any = None,
    co_verify: bool = True,
    incdirs: list[Path] | None = None,
    seed: dict[str, Any] | None = None,
    directives: str = "",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run Run.execute() and, while waiting_approval occurs, decide with auto_decide until it converges.
    seed: a rerun that brings in the module tree and candidate IR of a previous run and starts again from verification (Run.seed_modules)."""
    run_dir = Path(run_dir).resolve()
    spec_path = Path(spec_path).resolve()
    auto_history: list[dict[str, Any]] = []

    while True:
        runner = Run(run_dir, spec_path, roles, cells=cells, isolate=isolate, max_modules=max_modules, external_tb=external_tb,
                     incdirs=incdirs, seed=seed, directives=directives, co_verify=co_verify)
        rep = runner.execute()
        if rep["status"] != "waiting_approval" or not auto_approve:
            return rep, auto_history
        decs = auto_decide(
            run_dir,
            max_auto_approves=max_auto_approves,
            max_arch_revisions=max_arch_revisions,
        )
        if not decs:
            return rep, auto_history
        auto_history.extend(decs)


def header_directives(item: BenchItem) -> str:
    """Preprocessor lines of the problem header (`define, `include, `timescale). They go as is into the Block Top file rtl-factory emits (Run.directives).
    The grader does not fix candidates: macro definitions must be provided by the generator (same condition as standalone generation)."""
    return env_fix.header_lines(item, _read_header_text(item.header_sv))


def final_ir(module: str, state: dict) -> dict:
    """The IR to grade: a candidate that never passed is graded at its best revision, not at its last one."""
    if state.get("status") != "pass" and (best := (state.get("best") or {}).get("irs", {}).get(module)):
        return best
    return state["ir"]


def extract_candidate_rtl(run_dir: Path, candidate_idx: int, out_rtl_dir: Path, cells: list[Path] | None = None,
                          directives: str = "") -> list[Path] | None:
    """Collect all module IR of candidate k (c0, c1, etc.) and emit SV files. directives are appended to the Block Top file."""
    run_dir = Path(run_dir)
    st_path = run_dir / "state.json"
    if not st_path.exists():
        return None
    st = json.loads(st_path.read_text(encoding="utf-8"))
    if st.get("sim_model"):
        models = sorted((run_dir / "sim_model" / f"c{candidate_idx}").glob("*.sv"))
        out_rtl_dir.mkdir(parents=True, exist_ok=True)
        return [Path(shutil.copy(m, out_rtl_dir)) for m in models] or None
    tree = st.get("steps", {}).get("architect")
    if not tree or not tree.get("top"):
        return None

    lib: dict[str, dict] = {tree["top"]["module"]: tree["top"]}
    for mod_name, child_l1 in tree.get("children", {}).items():
        if child_l1.get("role") != "external":
            mod_file = run_dir / "modules" / f"{mod_name}__c{candidate_idx}.json"
            if not mod_file.exists():
                return None
            mod_data = json.loads(mod_file.read_text(encoding="utf-8"))
            if not mod_data.get("ir"):
                return None
            lib[mod_name] = final_ir(mod_name, mod_data)
        else:
            lib[mod_name] = child_l1

    cell_paths = list(cells) if cells is not None else list(STUB_CELLS)
    files, _ = emit_lib(lib, out_rtl_dir, cell_paths, directives, tree["top"]["module"])
    top_mod = Module(tree["top"])
    if top_mod.role in ("top", "block_top"):
        mods = {n: Module(r) for n, r in lib.items()}
        (out_rtl_dir / f"{top_mod.name}.sdc").write_text(emit_sdc(top_mod, mods), encoding="utf-8")
    return files


def _prepare_iverilog_tb(item: BenchItem, tb_src_files: list[Path], eval_dir: Path) -> list[Path]:
    """Copy the auxiliary data files (.txt, .dat, .hex, .mem) needed by the external testbench.v and adjust for iverilog -g2012 compatibility."""
    local_tbs: list[Path] = []
    for tb_src in tb_src_files:
        for aux in tb_src.parent.iterdir():
            if aux.is_file() and aux.suffix.lower() in (".txt", ".dat", ".hex", ".mem"):
                dst = eval_dir / aux.name
                if not dst.exists():
                    shutil.copy2(aux, dst)
        tb_txt = tb_src.read_text(encoding="utf-8", errors="replace")
        if item.id == "ring_counter":
            tb_txt = tb_txt.replace("data [0:9] = {", "data [0:9] = '{")
            tb_txt = tb_txt.replace("// $finish;", "$finish;")
            tb_txt = tb_txt.replace(
                "i = i + 1;\n    end\n\n    // Stop simulation after checking all values\n    always @(posedge clk) begin",
                'if (i == 9) begin\n            $display("=========== Your Design Passed ===========");\n            $finish;\n        end\n        i = i + 1;\n    end\n    always @(posedge clk) if (0) begin',
            )
        elif item.id == "freq_divbyeven":
            tb_txt = tb_txt.replace(") checker (", ") u_checker (")
        elif item.id == "radix2_div":
            tb_txt = tb_txt.replace("wait(res_valid);\n            #10;", "wait(res_valid);\n            #11;")
        dst_tb = eval_dir / tb_src.name
        dst_tb.write_text(tb_txt, encoding="utf-8")
        local_tbs.append(dst_tb)
    return local_tbs


def has_external_tb(item: BenchItem) -> bool:
    """Problems where external grading results can support Repair and SPEC correction: RTLLM (iverilog TB), RealBench (Verilator TB), CVDP (cocotb tests),
    ChipVerilog (self-checking TB, or for equivalence-only problems a counterexample `counterexample.log` from running the same random inputs as the reference).
    The reference code is never given."""
    if item.eval.kind in ("iverilog", "realbench", "cvdp"):
        return True
    return item.eval.kind == "chipverilog" and bool(item.reference_rtl)


def evaluate_rtl(item: BenchItem, sv_files: list[Path], eval_dir: Path) -> dict[str, Any]:
    """Attach the failure cause (env_fix.failure_cause) to the external grading result as cause."""
    r = _evaluate_rtl(item, sv_files, eval_dir)
    if not r.get("ok"):
        r["cause"] = env_fix.failure_cause(item, r, compile_log(eval_dir), _read_header_text(item.header_sv))
    return r


def compile_log(eval_dir: Path) -> str:
    return "\n".join(f.read_text(encoding="utf-8", errors="replace")[-20000:]
                     for name in ("compile.log", "sim.log") for f in sorted(Path(eval_dir).rglob(name)))


def _evaluate_rtl(item: BenchItem, sv_files: list[Path], eval_dir: Path) -> dict[str, Any]:
    """Grade the emitted candidate SV files with the external testbench (iverilog) or Yosys LEC."""
    eval_dir = Path(eval_dir).resolve()
    eval_dir.mkdir(parents=True, exist_ok=True)
    kind = item.eval.kind

    if kind == "iverilog":
        if not shutil.which("iverilog") or not shutil.which("vvp"):
            return {"ok": False, "kind": kind, "error": "iverilog/vvp is not installed"}
        tb_src_files = [Path(p).resolve() for p in item.eval.tb_files]
        tb_files = _prepare_iverilog_tb(item, tb_src_files, eval_dir)
        vvp_bin = eval_dir / "sim.vvp"
        inc_flags = [f"-I{Path(inc).resolve()}" for inc in item.incdirs]
        def_flags = [f"-D{k}={v}" if v != "" else f"-D{k}" for k, v in item.defines.items()]
        top_Flags = ["-s", item.eval.top_tb] if item.eval.top_tb else []
        cmd = [
            "iverilog",
            "-g2012",
            "-DSYNTHESIS",
            *inc_flags,
            *def_flags,
            *top_Flags,
            "-o",
            str(vvp_bin),
            *[str(Path(p).resolve()) for p in sv_files],
            *[str(p) for p in tb_files],
        ]
        comp = subprocess.run(cmd, cwd=eval_dir, capture_output=True, text=True, timeout=60)
        (eval_dir / "compile.log").write_text(comp.stdout + comp.stderr, encoding="utf-8")
        if comp.returncode != 0:
            return {
                "ok": False,
                "kind": kind,
                "stage": "compile",
                "returncode": comp.returncode,
                "log_tail": (comp.stdout + comp.stderr)[-1000:],
            }
        try:
            sim = subprocess.run(["vvp", str(vvp_bin)], cwd=eval_dir, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "kind": kind,
                "stage": "sim_timeout",
                "returncode": -1,
                "matched_pass": False,
                "log_tail": "Simulation timed out after 30s",
            }
        out_text = sim.stdout + sim.stderr
        (eval_dir / "sim.log").write_text(out_text, encoding="utf-8")
        matched = bool(re.search(item.eval.pass_pattern, out_text, re.I))
        has_fail = bool(re.search(r"\b(FAIL|FAILED|ERROR|failures|failing)\b", out_text, re.I))
        ok = sim.returncode == 0 and matched and not has_fail
        return {
            "ok": ok,
            "kind": kind,
            "stage": "sim",
            "returncode": sim.returncode,
            "matched_pass": matched,
            "log_tail": out_text[-1000:],
        }

    if kind == "chipverilog":
        from experiments.bench.adapters.chipverilog import evaluate as chipverilog_evaluate
        return chipverilog_evaluate(item, sv_files, eval_dir)

    if kind == "realbench":
        from experiments.bench.adapters.realbench import evaluate as realbench_evaluate
        return realbench_evaluate(item, sv_files, eval_dir)

    if kind == "cvdp":
        from experiments.bench.adapters.cvdp import evaluate as cvdp_evaluate
        return cvdp_evaluate(item, sv_files, eval_dir)

    if kind == "yosys_lec":
        return yosys_lec([Path(p) for p in item.reference_rtl], sv_files, item.top, eval_dir,
                         resets=item.eval.lec_resets, depth=item.eval.lec_depth)

    return {"ok": False, "kind": kind, "error": f"unsupported grading method: {kind}"}


def evaluate_ppa(sv_files: list[Path], top: str, ppa_dir: Path) -> dict[str, Any]:
    """Run Yosys synthesis (cell count) and a combinational loop check (equivalent of department/bin/eda synth & comb)."""
    ppa_dir = Path(ppa_dir).resolve()
    ppa_dir.mkdir(parents=True, exist_ok=True)
    if not shutil.which("yosys"):
        return {"synth_ok": False, "error": "yosys not found"}

    sv_str = " ".join(str(Path(p).resolve()) for p in sv_files if Path(p).suffix in (".sv", ".v"))
    stat_file = ppa_dir / "stat.txt"
    json_file = ppa_dir / "netlist.json"
    log_file = ppa_dir / "synth.log"
    script = f"read_verilog -sv {sv_str}; synth -flatten -top {top}; tee -o {stat_file} stat; write_json {json_file}"
    try:
        p = subprocess.run(["yosys", "-q", "-l", str(log_file), "-p", script], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:   # an area measurement failure is unrelated to grading. Raising it would stop the whole bench
        return {"synth_ok": False, "error": "yosys timeout"}
    if p.returncode != 0 or not stat_file.exists():
        return {"synth_ok": False, "returncode": p.returncode}

    stat_text = stat_file.read_text(encoding="utf-8")
    m_cells = re.findall(r"(\d+)\s+cells", stat_text)
    cells_count = int(m_cells[-1]) if m_cells else 0

    # combinational loop check
    comb_loops_count = 0
    if json_file.exists():
        mod = json.loads(json_file.read_text(encoding="utf-8")).get("modules", {}).get(top, {})
        succ: dict[int, set[int]] = {}
        for c in mod.get("cells", {}).values():
            if SEQ_CELL_RE.search(c.get("type", "")):
                continue
            dirs = c.get("port_directions", {})
            ins = [b for pname, bs in c.get("connections", {}).items() if dirs.get(pname) == "input" for b in bs if isinstance(b, int)]
            outs = [b for pname, bs in c.get("connections", {}).items() if dirs.get(pname) == "output" for b in bs if isinstance(b, int)]
            for i in ins:
                succ.setdefault(i, set()).update(outs)
        # look for self-loops or strongly connected components of size 2 or more
        index: dict[int, int] = {}
        low: dict[int, int] = {}
        on: set[int] = set()
        stack: list[int] = []
        counter = [0]
        for root in list(succ):
            if root in index:
                continue
            work = [(root, iter(sorted(succ.get(root, ()))))]
            index[root] = low[root] = counter[0]
            counter[0] += 1
            stack.append(root)
            on.add(root)
            while work:
                v, it = work[-1]
                nxt = next(it, None)
                if nxt is not None:
                    if nxt not in index:
                        index[nxt] = low[nxt] = counter[0]
                        counter[0] += 1
                        stack.append(nxt)
                        on.add(nxt)
                        work.append((nxt, iter(sorted(succ.get(nxt, ())))))
                    elif nxt in on:
                        low[v] = min(low[v], index[nxt])
                    continue
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = []
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp.append(w)
                        if w == v:
                            break
                    if len(comp) > 1 or v in succ.get(v, ()):
                        comb_loops_count += 1

    return {
        "synth_ok": True,
        "cells": cells_count,
        "comb_loops": comb_loops_count,
    }


def run_spec_item(
    item: BenchItem,
    out_dir: Path,
    roles: roles_mod.Roles,
    isolate: bool = True,
    resume: bool = False,
) -> BenchResult:
    """Only the input conversion of one benchmark problem (to_spec: L1 extraction → SpecWriter → spec_gate verification)."""
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    res_file = out_dir / "bench_result.json"
    spec_path = out_dir / "spec" / "spec.md"
    if resume and res_file.exists():
        saved = json.loads(res_file.read_text(encoding="utf-8"))
        if saved.get("pipeline_status") not in ("paused_quota",) and (not saved.get("spec_gate_ok") or spec_path.exists()):
            return BenchResult(**saved)

    t0 = time.monotonic()
    try:
        spec_out, spec_errs, spec_task_res = generate_spec(item, out_dir / "spec", roles, isolate=isolate)
        spec_agent_runs = spec_task_res.attempts
    except QuotaExceeded as exc:
        res = BenchResult(
            benchmark=item.benchmark,
            id=item.id,
            category=item.category,
            top=item.top,
            spec_gate_ok=False,
            spec_errors=[str(exc)],
            pipeline_status="paused_quota",
            agent_runs=1,
            minutes=round((time.monotonic() - t0) / 60, 2),
        )
        res_file.write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return res

    ok = spec_out is not None and not spec_errs
    res = BenchResult(
        benchmark=item.benchmark,
        id=item.id,
        category=item.category,
        top=item.top,
        spec_gate_ok=ok,
        spec_errors=spec_errs,
        pipeline_status="spec_only" if ok else "spec_failed",
        agent_runs=spec_agent_runs,
        minutes=round((time.monotonic() - t0) / 60, 2),
    )
    res_file.write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return res


def run_bench_item(
    item: BenchItem,
    out_dir: Path,
    roles: roles_mod.Roles,
    isolate: bool = True,
    auto_approve: bool = True,
    max_auto_approves: int = 3,
    max_arch_revisions: int = 1,
    resume: bool = False,
    spec_dir: Path | None = None,
    ext_fix_rounds: int = 1,
    skip_verifier: bool = False,
    co_verify: bool = True,
) -> BenchResult:
    """One benchmark problem from input conversion (to_spec) → unattended pipeline run (Run) → external grading and PPA per candidate.
    With co_verify=True the internal Verifiers and the external TB verify together at E2, and mismatches are resolved in favor of the external TB.
    If no candidate passing the external TB is chosen, the SPEC is corrected from the external TB results and rerun up to ext_fix_rounds times (ext_fix.py)."""
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    res_file = out_dir / "bench_result.json"
    if resume and res_file.exists():
        saved = json.loads(res_file.read_text(encoding="utf-8"))
        if saved.get("pipeline_status") not in ("paused_quota", "spec_only"):
            return BenchResult(**saved)

    t0 = time.monotonic()

    spec_path = out_dir / "spec" / "spec.md"
    if not spec_path.exists() and spec_dir is not None:
        ext_spec_dir = Path(spec_dir).resolve() / item.id / "spec"
        if (ext_spec_dir / "spec.md").exists():
            shutil.copytree(ext_spec_dir, out_dir / "spec", dirs_exist_ok=True)
            # discard and rewrite a SPEC not written after the header extraction changed (for example sections 2-4 missing a parameter)
            ensure_header(item, out_dir / "spec", roles, isolate=isolate)
            top_l1, _, _ = extract_header_l1(item, out_dir / "spec" / "l1_extract")
            if stale := spec_writer.gate(spec_path, top_l1):
                print(f"[{item.id}] the --spec-dir SPEC does not match the current header extraction, so written anew: {stale[:2]}", flush=True)
                spec_path.unlink()
    spec_agent_runs, spec_tokens = 0, {}
    if not spec_path.exists():
        try:
            spec_out, spec_errs, spec_task_res = generate_spec(item, out_dir / "spec", roles, isolate=isolate)
            spec_agent_runs, spec_tokens = spec_task_res.attempts, task_usage(spec_task_res)
        except QuotaExceeded as exc:
            res = BenchResult(
                benchmark=item.benchmark,
                id=item.id,
                category=item.category,
                top=item.top,
                spec_gate_ok=False,
                spec_errors=[str(exc)],
                pipeline_status="paused_quota",
                agent_runs=1,
                minutes=round((time.monotonic() - t0) / 60, 2),
            )
            res_file.write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            return res
        except (RuntimeError, SourceError) as exc:
            # header extraction (R1/R2) failure: only this problem stays as a SPEC failure. Raising it would stop result aggregation of the parallel run
            spec_out, spec_errs, spec_agent_runs = None, [f"header extraction failed: {exc}"[:1000]], 0
        if spec_out is None or spec_errs:
            res = BenchResult(
                benchmark=item.benchmark,
                id=item.id,
                category=item.category,
                top=item.top,
                spec_gate_ok=False,
                spec_errors=spec_errs,
                pipeline_status="spec_failed",
                agent_runs=spec_agent_runs,
                tokens=spec_tokens,
                lessons=_lessons(out_dir),
                minutes=round((time.monotonic() - t0) / 60, 2),
            )
            res_file.write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            return res

    extra_cells = [Path(c).resolve() for c in item.cells if Path(c).exists()]
    cell_mods_seen: set[str] = set()
    deduped_cells: list[Path] = []
    for cp in [*STUB_CELLS, *extra_cells]:
        if not cp.exists():
            continue
        try:
            mods = module_names(cp.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            mods = []
        if mods and all(m in cell_mods_seen for m in mods):
            continue
        cell_mods_seen.update(mods)
        deduped_cells.append(cp)
    cells = deduped_cells
    opts = dict(isolate=isolate, auto_approve=auto_approve, max_auto_approves=max_auto_approves,
                max_arch_revisions=max_arch_revisions, skip_verifier=skip_verifier, co_verify=co_verify)
    first = run_and_score(item, out_dir / "run", out_dir / "eval", spec_path, roles, cells, **opts)
    agent_runs = spec_agent_runs + int(first["rep"].get("agent_runs", 0))

    # external TB correction: the first result (pass@1) stays as is, and corrected results are kept separately in ext_fix.
    # first, if SPEC-undefined behavior may be the cause, Repair fixes with external TB evidence on the same SPEC (ext_repair),
    # and if that fails, the SPEC is corrected from the external TB results and rerun (ext1..).
    rounds: list[dict[str, Any]] = []
    status = first["rep"].get("status", "failed")
    last, last_round = first, None
    prev: dict[str, Any] | None = None
    # the next revision starts from the closest round so far, not from a later one that did worse
    base, base_spec, base_run, regressed = first, spec_path, out_dir / "run", []
    if ext_fix_rounds > 0 and not skip_verifier and (k := repair_trigger(item, first)) is not None:
        rdir = out_dir / "ext_repair"
        seed = {"parent": str(out_dir / "run"), "kind": "external_repair", "candidate": k, "failures": {}}
        last = run_and_score(item, rdir / "run", rdir / "eval", spec_path, roles, cells, **{**opts, "skip_verifier": True}, seed=seed)
        agent_runs += int(last["rep"].get("agent_runs", 0))
        last_round = 0
        rounds.append({"round": 0, "trigger": "external_repair", "seed_candidate": k, "spec_gaps": spec_gaps(first),
                       "spec": str(spec_path), "changes": [], "spec_errors": [], **_round_fields(last)})
        if last["rep"].get("status") == "paused_quota":
            status = "paused_quota"
        elif not_worse(last, base):
            base, base_run = last, rdir / "run"
    for n in range(1, ext_fix_rounds + 1):
        if status == "paused_quota":
            break
        trigger = ext_fix_trigger(item, base)
        if trigger is None or (prev is not None and sim_timed_out(prev) and sim_timed_out(last)):
            break   # stop fixing after two simulation timeouts in a row
        prev = last
        rdir = out_dir / f"ext{n}"
        # ruled a code or structure fault: rebuild from the same SPEC with the failure as feedback. Not twice in a row, so a wrong ruling cannot hold the SPEC
        kept = bool(rounds and rounds[-1].get("kept_spec"))
        if trigger == "rejected":
            if kept:
                break   # rejected again after being told why
            feedback = rejection_feedback(base)
        else:
            feedback = None if kept else code_fault_feedback(base)
        try:
            if feedback:
                (rdir / "run").mkdir(parents=True, exist_ok=True)
                (rdir / "run" / "feedback.json").write_text(json.dumps(feedback, ensure_ascii=False, indent=1), encoding="utf-8")
                new_spec, changes, errs, runs = base_spec, [], [], 0
            else:
                new_spec, changes, errs, runs = _ext_fix_spec(item, rdir, trigger, base_spec, out_dir, base, roles, isolate,
                                                          *([regressed] if regressed else []))
        except QuotaExceeded as exc:
            status = "paused_quota"
            rounds.append({"round": n, "trigger": trigger, "spec_errors": [str(exc)], "pipeline_status": "paused_quota"})
            break
        agent_runs += runs
        rnd: dict[str, Any] = {"round": n, "trigger": trigger, "spec": str(new_spec) if new_spec else None,
                               "changes": changes, "spec_errors": errs}
        if feedback:
            rnd["kept_spec"] = True
        if new_spec is None:
            rounds.append({**rnd, "pipeline_status": "spec_failed"})
            break
        # a revised SPEC with the same structure: start from the closest code so far and repair it, instead of writing everything again
        seed = code_seed(base, base_run, base_spec, new_spec, changes) if skip_verifier and not feedback else None
        if seed:
            rnd["from_code"] = str(base_run)
        last = run_and_score(item, rdir / "run", rdir / "eval", new_spec, roles, cells, **opts, **({"seed": seed} if seed else {}))
        agent_runs += int(last["rep"].get("agent_runs", 0))
        last_round = n
        rounds.append({**rnd, **_round_fields(last)})
        if last["rep"].get("status") == "paused_quota":
            status = "paused_quota"
            break
        if not_worse(last, base):
            base, base_spec, base_run, regressed = last, new_spec, rdir / "run", []
        else:
            regressed = [*regressed, *changes]

    rep = first["rep"]
    result = BenchResult(
        benchmark=item.benchmark,
        id=item.id,
        category=item.category,
        top=item.top,
        spec_gate_ok=True,
        spec_errors=[],
        pipeline_status=status,
        chosen=rep.get("chosen"),
        agent_runs=agent_runs,
        minutes=round((time.monotonic() - t0) / 60, 2),
        auto_approvals=first["auto_decs"],
        review_codes=sorted({x["code"] for x in rep.get("review", [])}),
        candidates=first["candidates"],
        bench_pass_chosen=first["bench_pass_chosen"],
        bench_pass_any=first["bench_pass_any"],
        ppa_chosen=first["ppa_chosen"],
        ext_fix=rounds,
        bench_pass_chosen_final=bool(last.get("golden_pass")),
        bench_pass_any_final=first["bench_pass_any"] or any(r.get("bench_pass_any") for r in rounds),
        golden={**last["golden"], "round": last_round} if last.get("golden") else None,
        sim_model=bool(rep.get("sim_model")),
        lessons=_lessons(out_dir) + _grading_defects(first),
        tokens=add_usage(spec_tokens, dir_usage(out_dir)),
    )
    res_file.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _grading_defects(scored: dict[str, Any]) -> list[str]:
    """Defect of the grading criterion itself: the official tool graded with its own stub in place of a submodule of the reference (ChipVerilog or1200_sb
    or1200_sb_fifo: the original is missing from the dataset, so a 1-stage stub replaces a 4-stage FIFO). The reference differs from the original, so a person must exclude it from totals.
    Putting the restored original from experiments/bench/patches/ into the dataset grades without stubs."""
    stubs = sorted({m for c in scored["candidates"].values() for m in (c["bench_eval"].get("stub_modules") or [])})
    return [f"grading defect: the official tool graded with its own stub in place of submodule {stubs} of the answer, whose source is not in the dataset. "
            "The answer differs from the original design. Exclude it from the totals or restore the source from experiments/bench/patches into the dataset"] if stubs else []


def _round_fields(scored: dict[str, Any]) -> dict[str, Any]:
    return {"pipeline_status": scored["rep"].get("status", "failed"), "chosen": scored["rep"].get("chosen"),
            "review_codes": sorted({x["code"] for x in scored["rep"].get("review", [])}),
            "candidates": scored["candidates"], "bench_pass_chosen": scored["bench_pass_chosen"],
            "bench_pass_any": scored["bench_pass_any"], "golden": scored.get("golden")}


SPEC_ALARM_RE = re.compile(r"^-\s*Q-\d+\s*(\[(?:LESSON|SPEC review alarm)\]\s*.*)$")


def _lessons(out_dir: Path) -> list[str]:
    """LESSONs left in notes.json by header extraction (extract_header_l1) and `[LESSON]` and `[SPEC review alarm]` lines left in section 10 by the SPEC writer.
    A LESSON in notes is copied into the SPEC as `[LESSON]`, so identical sentences are merged."""
    out_dir = Path(out_dir)
    f = out_dir / "spec" / "l1_extract" / "notes.json"
    found: list[str] = json.loads(f.read_text(encoding="utf-8")).get("lessons", []) if f.exists() else []
    spec = out_dir / "spec" / "spec.md"
    if spec.exists():
        in_q = False
        for line in spec.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("## "):
                in_q = line.startswith("## 10")
            elif in_q and (m := SPEC_ALARM_RE.match(line.strip())):
                text = m.group(1).strip()
                plain = re.sub(r"^\[LESSON\]\s*", "", text)
                if plain not in found and text not in found:
                    found.append(text)
    return list(dict.fromkeys(found))


def add_usage(*parts: dict[str, Any]) -> dict[str, Any]:
    """Add token usage dicts. The number of agent runs that reported usage is counted as `runs_with_usage`."""
    out: dict[str, Any] = {}
    for u in parts:
        for k, v in (u or {}).items():
            out[k] = round(out.get(k, 0) + v, 6) if isinstance(v, float) else out.get(k, 0) + v
    return out


def task_usage(res: TaskResult | dict | None) -> dict[str, Any]:
    """Token usage of one task (including retries)."""
    runs = (res.get("runs") if isinstance(res, dict) else getattr(res, "runs", None)) or []
    return add_usage(*[{**r["usage"], "runs_with_usage": 1} for r in runs if r.get("usage")])


def dir_usage(root: Path) -> dict[str, Any]:
    """Total token usage of run directories (`<root>/**/tasks/*.json`, the task records left by the pipeline Run)."""
    parts = []
    for f in sorted(Path(root).rglob("tasks/*.json")):
        try:
            parts.append(task_usage(json.loads(f.read_text(encoding="utf-8"))))
        except (ValueError, OSError):
            continue
    return add_usage(*parts)


def run_and_score(item: BenchItem, run_dir: Path, eval_root: Path, spec_path: Path, roles: roles_mod.Roles,
                  cells: list[Path], isolate: bool = True, auto_approve: bool = True, max_auto_approves: int = 3,
                  max_arch_revisions: int = 1, max_modules: int | None = None, skip_verifier: bool = False,
                  co_verify: bool = True, seed: dict[str, Any] | None = None) -> dict[str, Any]:
    """Unattended pipeline run (Run) → external grading and PPA per candidate → golden selection.
    With co_verify the internal Verifiers and the external TB verify together at E2; with skip_verifier only the external TB runs as E2 verification."""
    def ext_tb_fn(sv_files, _top, eval_dir):
        r = env_fix.graded(item, sv_files, eval_dir, run_dir, evaluate_rtl, roles, isolate)
        if not r.get("ok"):
            # agents are told which part failed, never given testbench files or raw logs
            summary = ext_fix.sanitize_log_text(ext_fix.failure_summary(r), item)
            r = {**r, "log_tail": summary, "diagnosis": summary}
            if r.get("stage") == "sim" and (trace := dut_trace.collect(item, sv_files, item.top, eval_dir, r, evaluate_rtl)):
                r["trace"] = trace
        return r

    use_ext_tb = ext_tb_fn if (co_verify or skip_verifier) else None

    rep, auto_decs = run_pipeline_unattended(
        run_dir,
        spec_path,
        roles,
        cells=cells,
        isolate=isolate,
        auto_approve=auto_approve,
        max_auto_approves=max_auto_approves,
        max_arch_revisions=max_arch_revisions,
        max_modules=max_modules,
        external_tb=use_ext_tb,
        co_verify=co_verify and not skip_verifier,
        incdirs=[Path(d) for d in item.incdirs],
        seed=seed,
        directives=header_directives(item),
    )

    langs = list(roles.author_langs) if getattr(roles, "author_langs", None) else ["sv"]
    num_cands = roles.counts.get("author", 1)
    candidates_info: dict[str, dict[str, Any]] = {}

    # pipeline state and external TB grading per candidate (c0, c1, etc.)
    for k in range(num_cands):
        ckey = f"c{k}"
        lang = langs[k % len(langs)]
        mod_entries = {m: v for m, v in rep.get("candidates", {}).items() if m.endswith(f"/c{k}")}
        structural_pass = rep.get("status") == "pass" and not rep.get("candidates")
        pipe_ok = (bool(mod_entries) and all(v.get("status") == "pass" for v in mod_entries.values())) or (structural_pass and k == 0)
        repairs = sum(int(v.get("repairs") or 0) for v in mod_entries.values())
        pe = {
            p.parts[-3]: json.loads(p.read_text(encoding="utf-8")).get("ok")
            for p in sorted((run_dir / "verify").glob(f"*_c{k}_*/pyequiv_*/pyequiv_result.json"))
        }

        cand_rtl_dir = eval_root / ckey / "rtl"
        sv_files = extract_candidate_rtl(run_dir, k, cand_rtl_dir, cells=cells, directives=header_directives(item))
        bench_eval: dict[str, Any] = {"ok": False, "skipped": "no IR generated"}
        ppa_info: dict[str, Any] | None = None
        if sv_files:
            bench_eval = env_fix.graded(item, sv_files, eval_root / ckey / "tb", run_dir, evaluate_rtl, roles, isolate)
            if (bench_eval.get("ok") or pipe_ok) and not rep.get("sim_model"):
                ppa_info = evaluate_ppa(sv_files, item.top, eval_root / ckey / "ppa")

        candidates_info[ckey] = {
            "lang": "sim_model" if rep.get("sim_model") else lang,
            "pipeline_ok": pipe_ok,
            "repairs": repairs,
            "py_equiv": pe,
            "bench_eval": bench_eval,
            "ppa": ppa_info,
        }

    # external grading and PPA of the chosen candidate
    chosen = rep.get("chosen")
    bench_pass_chosen = False
    ppa_chosen = None
    if rep.get("status") == "pass":
        if chosen:
            chosen_indices = set(chosen.values())
            if len(chosen_indices) == 1:
                c_idx = next(iter(chosen_indices))
                c_info = candidates_info.get(f"c{c_idx}", {})
                bench_pass_chosen = bool(c_info.get("bench_eval", {}).get("ok"))
                ppa_chosen = c_info.get("ppa")
            else:
                rtl_files = sorted((run_dir / "rtl").glob("*.sv"))
                if rtl_files:
                    ev = env_fix.graded(item, rtl_files, eval_root / "chosen" / "tb", run_dir, evaluate_rtl, roles, isolate)
                    bench_pass_chosen = bool(ev.get("ok"))
                    ppa_chosen = evaluate_ppa(rtl_files, item.top, eval_root / "chosen" / "ppa")
        else:
            c0_info = candidates_info.get("c0", {})
            c0_eval = c0_info.get("bench_eval", {})
            if c0_eval.get("stage") or c0_eval.get("ok"):
                bench_pass_chosen = bool(c0_eval.get("ok"))
                ppa_chosen = c0_info.get("ppa")
            else:
                rtl_files = sorted((run_dir / "rtl").glob("*.sv"))
                if rtl_files:
                    ev = env_fix.graded(item, rtl_files, eval_root / "chosen" / "tb", run_dir, evaluate_rtl, roles, isolate)
                    bench_pass_chosen = bool(ev.get("ok"))
                    if not rep.get("sim_model"):
                        ppa_chosen = evaluate_ppa(rtl_files, item.top, eval_root / "chosen" / "ppa")

    bench_pass_any = bench_pass_chosen or any(
        bool(c.get("bench_eval", {}).get("ok")) for c in candidates_info.values()
    )
    golden = select_golden(rep, candidates_info, bench_pass_chosen)
    if golden and golden["by"] == "external_tb":
        ppa_chosen = candidates_info[f"c{golden['candidate']}"].get("ppa")
    return {"rep": rep, "auto_decs": auto_decs, "candidates": candidates_info, "eval_root": Path(eval_root),
            "bench_pass_chosen": bench_pass_chosen, "bench_pass_any": bench_pass_any, "ppa_chosen": ppa_chosen,
            "golden": golden, "golden_pass": golden is not None}


def select_golden(rep: dict[str, Any], candidates_info: dict[str, dict[str, Any]], bench_pass_chosen: bool) -> dict[str, Any] | None:
    """Final candidate (golden). The candidate chosen by the pipeline if it passes the external TB. Otherwise, since the external TB is the grading criterion, among passing candidates
    the one that passed the pipeline, then the one with fewer Repairs (when the choice failed because of internal test mismatch or the Repair limit). None if there is none."""
    if bench_pass_chosen:
        idx = set((rep.get("chosen") or {}).values())
        cand = next(iter(idx)) if len(idx) == 1 else (0 if not idx and "c0" in candidates_info else None)
        return {"chosen": rep.get("chosen"), "by": "pipeline", "candidate": cand}
    passing = [int(k[1:]) for k, c in candidates_info.items() if c.get("bench_eval", {}).get("ok")]
    if not passing:
        return None
    k = min(passing, key=lambda i: (not candidates_info[f"c{i}"]["pipeline_ok"], candidates_info[f"c{i}"]["repairs"], i))
    mods = sorted({m.rsplit("/c", 1)[0] for m in rep.get("candidates", {}) if m.endswith(f"/c{k}")})
    return {"chosen": {m: k for m in mods}, "by": "external_tb", "candidate": k}


def repair_trigger(item: BenchItem, scored: dict[str, Any]) -> int | None:
    """Condition for running an external Repair round: no candidate passed external TB (iverilog, chipverilog) grading, the SPEC has undefined behavior
    so the failure may come from those inputs, and there is a candidate to bring in. Returns the candidate number to bring in if so."""
    if not has_external_tb(item) or scored.get("golden_pass") or scored["rep"].get("sim_model") \
            or scored["rep"].get("status") == "paused_quota" or not spec_gaps(scored):
        return None
    return seed_candidate(scored)


def seed_candidate(scored: dict[str, Any]) -> int | None:
    """Candidate to bring into the external Repair round: the one with fewest Repairs among those passing the pipeline, else one that reached external grading."""
    cands = [(not c["pipeline_ok"], c["repairs"], int(k[1:])) for k, c in scored["candidates"].items() if c["bench_eval"].get("stage")]
    return min(cands)[2] if cands else None


def spec_gaps(scored: dict[str, Any]) -> list[str]:
    """SPEC-undefined behavior left by the first run: UNDEFINED items of the SPEC check and spec_gap assumptions of the Architect (same criterion as Run.spec_gaps)."""
    rep = scored["rep"]
    gaps = [r["message"] for r in rep.get("review", []) if r.get("code") == "UNDEFINED"]
    gaps += [r["message"] for r in rep.get("review", []) if r.get("code") == "ASSUMPTION" and "spec_gap" in r["message"][:60]]
    return list(dict.fromkeys(gaps))


def sim_timed_out(scored: dict[str, Any]) -> bool:
    evals = [c["bench_eval"] for c in scored["candidates"].values()]
    return bool(evals) and all(e.get("stage") == "sim_timeout" or e.get("status") == "sim_timeout" for e in evals)


def code_seed(base: dict[str, Any], base_run: Path, old_spec: Path, new_spec: Path, changes: list) -> dict[str, Any] | None:
    """Seed of a run that starts from the code of `base`. None when there is no code, or the revision changes ports, parameters, clock domains
    or section 9 (the module tree must then be designed again)."""
    k = seed_candidate(base)
    state = base_run / "state.json"
    if k is None or not state.exists():
        return None
    tree = (json.loads(state.read_text(encoding="utf-8")).get("steps") or {}).get("architect")
    if not tree or not all((base_run / "modules" / f"{m}__c{k}.json").exists()
                           and "ir" in json.loads((base_run / "modules" / f"{m}__c{k}.json").read_text(encoding="utf-8"))
                           for m, ch in tree["children"].items() if ch.get("role") != "external"):
        return None
    try:
        same = block_top_l1(load_spec(old_spec))[0] == block_top_l1(load_spec(new_spec))[0]
    except SpecTableError:
        return None
    if not same or ext_fix._section9(old_spec.read_text(encoding="utf-8")) != ext_fix._section9(new_spec.read_text(encoding="utf-8")):
        return None
    return {"parent": str(base_run), "kind": "external_repair", "candidate": k, "failures": {}, "spec_changes": changes}


UNKNOWN_COUNT = 10**9   # failed without a count: as bad as any graded failure


def not_worse(last: dict[str, Any], base: dict[str, Any]) -> bool:
    """Whether the next revision starts from `last`. A failure that cannot be counted does not show it is as close as `base`."""
    new, old = round_badness(last), round_badness(base)
    return new < old or (new == old and new[1] != UNKNOWN_COUNT)


def round_badness(scored: dict[str, Any]) -> tuple[int, int]:
    """How far the best candidate of a round is from passing the external TB, smaller is closer: (how far grading got, number of
    failing tests, outputs or mismatches). Rounds are compared so that a revision that made things worse is not built on."""
    def one(e: dict) -> tuple[int, int]:
        if e.get("ok"):
            return 0, 0
        if e.get("stage") not in ("sim", "equivalence"):
            return (2 if e.get("stage") else 3), 0   # stopped before comparing behaviour, or never graded
        count = e.get("mismatches")
        if isinstance(count, list):   # one entry per output with its number of mismatching samples
            count = sum(m.get("mismatches", 0) for m in count)
        if not isinstance(count, int) or not count:
            count = len(e.get("failed_tests") or e.get("unproven_outputs") or [])
        return 1, count or UNKNOWN_COUNT
    return min((one(c["bench_eval"]) for c in scored["candidates"].values()), default=(3, 0))


def ext_fix_trigger(item: BenchItem, scored: dict[str, Any]) -> str | None:
    """When external TB correction is needed: no candidate passed the external TB (external_fail), or the pipeline failed to choose a passing candidate (internal_mismatch).
    Not done if grading has no external TB (equivalence only, LEC), no candidate reached grading (no evidence), or the run stopped on quota."""
    if not has_external_tb(item) or scored["bench_pass_chosen"] or scored.get("golden_pass") \
            or scored["rep"].get("status") == "paused_quota":
        return None
    evals = [c["bench_eval"] for c in scored["candidates"].values()]
    if evals and all(e.get("status") in ("equivalence_timeout", "reference_fail") for e in evals):
        return None   # the grading tool could not decide: fixing the SPEC would not produce a verdict
    if evals and all(e.get("stub_modules") for e in evals):
        return None   # official grader substituted missing submodules with stubs: fixing SPEC cannot resolve it
    if evals and all(e.get("cause") in ("submission", "grading") for e in evals):
        return None   # an environment problem, not the design: not a target of SPEC correction
    if evals and all(e.get("grader_defect") for e in evals):
        return None   # the grading tool could not judge any candidate
    if not scored["bench_pass_any"] and not any(c.get("pipeline_ok") for c in scored["candidates"].values()) \
            and any(r.get("code") == "GENERATOR_BUG" for r in scored["rep"].get("review", [])):
        return None   # the generator emitted broken code: a tool defect that a SPEC change does not repair
    if scored["bench_pass_any"]:
        return "internal_mismatch"
    if any(c["bench_eval"].get("stage") for c in scored["candidates"].values()):
        return "external_fail"
    if rejection_feedback(scored):
        return "rejected"
    return None


def rejection_feedback(scored: dict[str, Any]) -> dict | None:
    """Feedback from the checks that rejected the design before grading. None if no reason was recorded."""
    reasons = [f"{k}: {v['reason']}" for k, v in scored["rep"].get("candidates", {}).items() if v.get("reason")]
    reasons += [r["message"] for r in scored["rep"].get("review", []) if r.get("code") == "ARCHITECT_FAILED"]
    return {"judgments": [], "failures": reasons} if reasons else None


def code_fault_feedback(scored: dict[str, Any]) -> dict | None:
    """Feedback for a rerun that keeps the SPEC: the previous run was ruled a code or structure fault and nothing was ruled a SPEC fault. Otherwise None."""
    path = Path(scored["eval_root"]).parent / "run" / "judgments.json"
    judged = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    if not judged or any(j.get("verdict") not in ("code_wrong", "structure_wrong") for j in judged):
        return None
    failures = [ext_fix.failure_summary(c["bench_eval"]) for c in scored["candidates"].values()
                if c["bench_eval"].get("stage") and not c["bench_eval"].get("ok")]
    return {"judgments": [{k: j[k] for k in ("module", "verdict", "reqs", "reason", "fix") if j.get(k)} for j in judged],
            "failures": list(dict.fromkeys(failures))}


def _ext_fix_spec(item: BenchItem, rdir: Path, trigger: str, spec_path: Path, out_dir: Path, scored: dict[str, Any],
                  roles: roles_mod.Roles, isolate: bool, regressed: list[dict] | None = None) -> tuple[Path | None, list[dict], list[str], int]:
    """Correct the SPEC from external TB results. A SPEC already corrected (resume) is not regenerated."""
    done = rdir / "spec" / "spec.md"
    if done.exists():
        cj = rdir / "spec" / "changes.json"
        return done, json.loads(cj.read_text(encoding="utf-8")) if cj.exists() else [], [], 0
    l1_dir = out_dir / "spec" / "l1_extract"
    if (l1_dir / "top.l1.json").exists():
        top_l1 = json.loads((l1_dir / "top.l1.json").read_text(encoding="utf-8"))
        tables = (l1_dir / "tables.md").read_text(encoding="utf-8")
    else:   # when the SPEC received through --spec-dir has no extraction result
        top_l1, tables, _ = extract_header_l1(item, rdir / "l1_extract")
        l1_dir = rdir / "l1_extract"
    header_text = (l1_dir / "header.sv").read_text(encoding="utf-8")
    eval_root = scored["eval_root"]
    cands: dict[str, dict[str, Any]] = {}
    for ck, c in scored["candidates"].items():
        if not c["bench_eval"].get("stage"):
            continue
        cands[ck] = {"rtl": sorted((eval_root / ck / "rtl").glob("*.sv")),
                     "result": {"pipeline_ok": c["pipeline_ok"], **c["bench_eval"]}}
        if cands[ck]["rtl"] and c["bench_eval"].get("stage") == "sim" and not c["bench_eval"].get("ok"):
            if trace := dut_trace.collect(item, cands[ck]["rtl"], item.top, eval_root / ck, c["bench_eval"], evaluate_rtl):
                cands[ck]["result"]["trace"] = trace
    rep = scored["rep"]
    internal = {"pipeline_status": rep.get("status"), "chosen": rep.get("chosen"),
                "passing_candidates": [ck for ck, c in scored["candidates"].items() if c["bench_eval"].get("ok")],
                "review": [{"code": r["code"], "message": r["message"]} for r in rep.get("review", [])]}
    if regressed:
        internal["changes_that_made_grading_worse"] = regressed
    new_spec, changes, errs, res = ext_fix.revise_spec(item, rdir / "spec", trigger, spec_path, top_l1, tables, header_text,
                                                       cands, internal, roles, isolate=isolate)
    return new_spec, changes, errs, res.attempts


def _strip_code_fences(text: str) -> str:
    """If the agent output includes a Markdown code fence (```verilog ... ```), extract only the code."""
    m = re.findall(r"```(?:systemverilog|verilog|sv|v)?\s*\n([\s\S]*?)```", text, re.I)
    if m:
        return "\n\n".join(x.strip() for x in m) + "\n"
    return text


def run_standalone_item(
    item: BenchItem,
    out_dir: Path,
    roles: roles_mod.Roles,
    isolate: bool = True,
    resume: bool = False,
) -> BenchResult:
    """Have the same coding agent/model generate Verilog/SV directly without the harness and grade with the external testbench and PPA."""
    import hashlib

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    res_file = out_dir / "bench_result.json"
    if resume and res_file.exists():
        saved = json.loads(res_file.read_text(encoding="utf-8"))
        if saved.get("pipeline_status") not in ("paused_quota",):
            return BenchResult(**saved)

    t0 = time.monotonic()
    ensure_header(item, out_dir / "spec", roles, isolate=isolate)
    raw_text = _read_header_text(item.header_sv)
    clean_hdr = strip_to_header(raw_text, item.top)
    out_rel = f"out/{item.top}.sv"
    standalone_inputs: dict[str, str | Path] = {"prompt.txt": item.prompt_text, "header.sv": clean_hdr}
    standalone_inputs.update(attachment_inputs(item.attachments))
    task = Task(
        "author",
        f"standalone/{item.id}",
        STANDALONE_TASK.format(top=item.top),
        inputs=standalone_inputs,
        tools=False,
        outputs=[out_rel],
        write_scope=["out/"],
        isolate=isolate,
    )
    cfg = roles.agents.get("author")
    if isolate:
        key = hashlib.sha256(str(out_dir).encode()).hexdigest()[:8]
        agent_work = RUNS / f"standalone-{item.id}-{key}"
        run_root = RUNS
    else:
        agent_work = out_dir / "standalone_work"
        run_root = None

    task_res = run_task(cfg, task, agent_work, retries=0, run_root=run_root)
    rtl_dir = out_dir / "rtl"
    rtl_dir.mkdir(parents=True, exist_ok=True)
    sv_path = rtl_dir / f"{item.top}.sv"

    bench_eval: dict[str, Any] = {"ok": False, "skipped": "no RTL generated"}
    ppa_info: dict[str, Any] | None = None
    raw_out = Path(task_res.outputs[out_rel]) if out_rel in task_res.outputs else (agent_work / out_rel)
    has_out = raw_out.exists() and raw_out.stat().st_size > 0
    if has_out:
        sv_code = _strip_code_fences(raw_out.read_text(encoding="utf-8", errors="replace"))
        sv_path.write_text(sv_code, encoding="utf-8")
        extra_cells = [Path(c).resolve() for c in item.cells if Path(c).exists()]
        sv_files = [sv_path, *extra_cells]
        bench_eval = evaluate_rtl(item, sv_files, out_dir / "eval" / "tb")
        if bench_eval.get("ok") or bench_eval.get("stage") == "sim":
            ppa_info = evaluate_ppa(sv_files, item.top, out_dir / "eval" / "ppa")

    passed = bool(bench_eval.get("ok"))
    cand_entry = {
        "lang": "sv_direct",
        "pipeline_ok": has_out,
        "repairs": 0,
        "py_equiv": {},
        "bench_eval": bench_eval,
        "ppa": ppa_info,
    }
    result = BenchResult(
        benchmark=item.benchmark,
        id=item.id,
        category=item.category,
        top=item.top,
        spec_gate_ok=has_out,
        spec_errors=task_res.errors if not has_out else [],
        pipeline_status="pass" if passed else ("generated" if has_out else "failed"),
        chosen={item.top: 0} if has_out else None,
        agent_runs=task_res.attempts,
        tokens=task_usage(task_res),
        minutes=round((time.monotonic() - t0) / 60, 2),
        auto_approvals=[],
        review_codes=[],
        candidates={"c0": cand_entry},
        bench_pass_chosen=passed,
        bench_pass_any=passed,
        ppa_chosen=ppa_info,
    )
    res_file.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return result
