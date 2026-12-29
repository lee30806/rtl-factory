"""Benchmark result aggregation and Markdown/JSON report generator (BENCHMARK_PLAN section 6)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from experiments.bench.common.schema import BenchResult


def _all_grader_defect(r) -> bool:
    evals = [c.get("bench_eval") or {} for c in r.candidates.values()]
    evals = [e for e in evals if e.get("status") or e.get("stage")]
    return bool(evals) and all(e.get("grader_defect") for e in evals)


def summarize(results: list[BenchResult]) -> dict[str, Any]:
    total = len(results)
    if total == 0:
        return {
            "total": 0,
            "spec_gate_pass": 0.0,
            "pipeline_pass": 0.0,
            "bench_pass_chosen": 0.0,
            "bench_pass_any": 0.0,
            "by_lang": {},
            "items": [],
        }

    spec_ok = sum(1 for r in results if r.spec_gate_ok)
    pipe_ok = sum(1 for r in results if r.pipeline_status == "pass")
    chosen_ok = sum(1 for r in results if r.bench_pass_chosen)
    any_ok = sum(1 for r in results if r.bench_pass_any)
    # after external TB correction (same as the first result for problems without correction). Since the SPEC was fixed based on the external TB, counted separately from pass@1
    chosen_final = sum(1 for r in results if r.bench_pass_chosen or r.bench_pass_chosen_final)
    any_final = sum(1 for r in results if r.bench_pass_any or r.bench_pass_any_final)
    ext_fixed = sum(1 for r in results if r.ext_fix)
    # problems the grading environment could not decide (no passing candidate, and every candidate that reached grading hit an equivalence tool error, timeout or reference defect). Counted separately from engine performance
    grader_defect = sum(1 for r in results if not r.bench_pass_any and _all_grader_defect(r))

    # our own generator emitted broken code: a tool defect, counted separately from engine performance
    generator_defect = sum(1 for r in results if not r.bench_pass_any and "GENERATOR_BUG" in r.review_codes)

    lang_stats: dict[str, dict[str, Any]] = {}
    for r in results:
        for c_info in r.candidates.values():
            lang = c_info.get("lang", "sv")
            st = lang_stats.setdefault(lang, {"total": 0, "pipeline_pass": 0, "bench_pass": 0, "repairs_sum": 0})
            st["total"] += 1
            if c_info.get("pipeline_ok"):
                st["pipeline_pass"] += 1
            if c_info.get("bench_eval", {}).get("ok"):
                st["bench_pass"] += 1
            st["repairs_sum"] += int(c_info.get("repairs", 0))

    by_lang = {}
    for lang, st in lang_stats.items():
        n = max(st["total"], 1)
        by_lang[lang] = {
            "total": st["total"],
            "pipeline_pass_rate": round(st["pipeline_pass"] / n, 4),
            "bench_pass_rate": round(st["bench_pass"] / n, 4),
            "avg_repairs": round(st["repairs_sum"] / n, 2),
        }

    return {
        "total": total,
        "counts": {
            "spec_gate_pass": spec_ok,
            "pipeline_pass": pipe_ok,
            "bench_pass_chosen": chosen_ok,
            "bench_pass_any": any_ok,
            "bench_pass_chosen_final": chosen_final,
            "bench_pass_any_final": any_final,
            "ext_fix_items": ext_fixed,
            "grader_defect_items": grader_defect,
            "generator_defect_items": generator_defect,
        },
        "rates": {
            "spec_gate_pass": round(spec_ok / total, 4),
            "pipeline_pass": round(pipe_ok / total, 4),
            "bench_pass_chosen": round(chosen_ok / total, 4),
            "bench_pass_any": round(any_ok / total, 4),
            "bench_pass_chosen_final": round(chosen_final / total, 4),
            "bench_pass_any_final": round(any_final / total, 4),
        },
        "avg_agent_runs": round(sum(r.agent_runs for r in results) / total, 2),
        "avg_minutes": round(sum(r.minutes for r in results) / total, 2),
        # tokens are counted only for runs where the CLI produced a JSON result (claude `--output-format json`). 0 otherwise
        "tokens_total": {k: sum(int(r.tokens.get(k, 0)) for r in results)
                         for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "runs_with_usage")},
        "auto_approvals_total": sum(len(r.auto_approvals) for r in results),
        "by_lang": by_lang,
        "items": [r.to_dict() for r in results],
    }


def _ext_cell(r: BenchResult) -> str:
    """External TB correction cell: number of rounds (including Repair rounds), last trigger and state, golden candidate chosen by external TB, final external TB result."""
    parts = []
    if r.ext_fix:
        last = r.ext_fix[-1]
        trig = {"external_fail": "external fail", "internal_mismatch": "internal mismatch", "external_repair": "undefined-behavior Repair"}.get(
            last.get("trigger"), last.get("trigger"))
        parts.append(f"{len(r.ext_fix)} time(s) ({trig}) `{last.get('pipeline_status')}`")
    if r.golden and r.golden.get("by") == "external_tb":
        parts.append(f"c{r.golden.get('candidate')} chosen by external TB")
    if not parts:
        return "-"
    return " ".join(parts) + (" PASS" if r.bench_pass_chosen_final else " FAIL")


def _lec_cell(r: BenchResult) -> str:
    """Equivalence grading method of the chosen candidate of the first round: proof (equiv, comb_sat) or bounded BMC."""
    idx = set((r.chosen or {}).values())
    ev = r.candidates.get(f"c{next(iter(idx))}", {}).get("bench_eval", {}) if len(idx) == 1 else {}
    if not ev.get("ok"):
        return "-"
    return f"BMC {ev.get('depth')}" if ev.get("bounded") else "proven"


def _roundtrip_lines(results: list[BenchResult], s: dict[str, Any]) -> list[str]:
    n, c = s["total"], s["counts"]
    pct = lambda k: f"{c[k]}/{n} ({c[k] / n * 100:.1f}%)"  # noqa: E731
    bounded = sum(1 for r in results if r.bench_pass_chosen and _lec_cell(r).startswith("BMC"))
    lines = [
        "# Benchmark Summary (RTL-BenchLS Round-Trip)",
        "",
        f"- **Total Items**: {n}",
        f"- **SPEC generation (R5 gate)**: {pct('spec_gate_pass')}",
        f"- **P11 completed (`pass`)**: {pct('pipeline_pass')}",
        "- Repair and its judge receive a trace of the design's own ports around an external testbench failure, so testbench stimulus reaches them. "
        "Do not compare these numbers with published benchmark results or with runs without the trace.",
        f"- **one round-trip equivalence (`pass@round1`, chosen candidate)**: {pct('bench_pass_chosen')} — of which {bounded} checked only by bounded BMC",
        f"- **one round-trip equivalence (any candidate)**: {pct('bench_pass_any')}",
        f"- **after R6 SPEC correction (`pass@r6`, chosen candidate)**: {pct('bench_pass_chosen_final')}",
        f"- **after R6 SPEC correction (candidate of any round)**: {pct('bench_pass_any_final')}",
        "",
        "Equivalence grading uses Yosys (`equiv_*` induction proof, miter + `sat` on failure). It differs from official grading (JasperGold SEC, Conformal LEC).",
        "",
        "| ID | Type | P11 | R6 rounds | round1 chosen | round1 c0 | round1 c1 | equivalence method | chosen after correction | Agent Runs | Min |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        ok = lambda k: "PASS" if r.candidates.get(k, {}).get("bench_eval", {}).get("ok") else ("-" if k not in r.candidates else "FAIL")  # noqa: E731
        lines.append(f"| `{r.id}` | {r.category} | `{r.pipeline_status}` | {len(r.round_trip)} | {'PASS' if r.bench_pass_chosen else 'FAIL'} "
                     f"| {ok('c0')} | {ok('c1')} | {_lec_cell(r)} | {'PASS' if r.bench_pass_chosen_final else 'FAIL'} "
                     f"| {r.agent_runs} | {r.minutes} |")
    return lines


def write_summary(results: list[BenchResult], out_dir: Path) -> dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(results)
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if results and all(r.benchmark == "rtl_benchls" for r in results):
        (out_dir / "summary.md").write_text("\n".join(_roundtrip_lines(results, summary)) + "\n", encoding="utf-8")
        return summary

    lines = [
        "# Benchmark Summary",
        "",
        f"- **Total Items**: {summary['total']}",
        f"- **SPEC Gate Pass**: {summary.get('counts', {}).get('spec_gate_pass', 0)}/{summary['total']} ({summary.get('rates', {}).get('spec_gate_pass', 0) * 100:.1f}%)",
        f"- **Pipeline Pass**: {summary.get('counts', {}).get('pipeline_pass', 0)}/{summary['total']} ({summary.get('rates', {}).get('pipeline_pass', 0) * 100:.1f}%)",
        f"- **Bench Pass (`pass@1` chosen)**: {summary.get('counts', {}).get('bench_pass_chosen', 0)}/{summary['total']} ({summary.get('rates', {}).get('bench_pass_chosen', 0) * 100:.1f}%)",
        f"- **Bench Pass (any candidate)**: {summary.get('counts', {}).get('bench_pass_any', 0)}/{summary['total']} ({summary.get('rates', {}).get('bench_pass_any', 0) * 100:.1f}%)",
        f"- **final (golden, after external TB correction)**: {summary.get('counts', {}).get('bench_pass_chosen_final', 0)}/{summary['total']} ({summary.get('rates', {}).get('bench_pass_chosen_final', 0) * 100:.1f}%)"
        f" — {summary.get('counts', {}).get('ext_fix_items', 0)} problem(s) corrected. Not pass@1: a candidate passing the external TB was chosen as golden and Repair/SPEC correction used the external TB as evidence",
        f"- **grading environment defect (no passing candidate and every verdict is tool error, timeout or answer defect)**: {summary.get('counts', {}).get('grader_defect_items', 0)}/{summary['total']}",
        f"- **generator defect (no passing candidate and our generator emitted broken code)**: {summary.get('counts', {}).get('generator_defect_items', 0)}/{summary['total']}",
        f"- **after external TB correction (any candidate)**: {summary.get('counts', {}).get('bench_pass_any_final', 0)}/{summary['total']} ({summary.get('rates', {}).get('bench_pass_any_final', 0) * 100:.1f}%)",
        f"- **simulation models (no synthesis or PPA)**: {sum(r.sim_model for r in results)}/{summary['total']}",
        "",
        "## Per-Item Results",
        "",
        "| ID | Top | SPEC Gate | Pipeline | Chosen `pass@1` | c0 (SV) | c1 (Py) | external TB correction | Synth Cells | Comb Loops | Agent Runs |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        c0_ok = r.candidates.get("c0", {}).get("bench_eval", {}).get("ok")
        c1_ok = r.candidates.get("c1", {}).get("bench_eval", {}).get("ok")
        ppa = r.ppa_chosen or r.candidates.get("c0", {}).get("ppa") or {}
        cells = ppa.get("cells", "-")
        loops = ppa.get("comb_loops", "-")
        lines.append(
            f"| `{r.id}`{' (simulation model)' if r.sim_model else ''} | `{r.top}` | {'PASS' if r.spec_gate_ok else 'FAIL'} | `{r.pipeline_status}` "
            f"| {'PASS' if r.bench_pass_chosen else 'FAIL'} | {'PASS' if c0_ok else 'FAIL'} "
            f"| {'PASS' if c1_ok else ('-' if 'c1' not in r.candidates else 'FAIL')} | {_ext_cell(r)} | {cells} | {loops} | {r.agent_runs} |"
        )
    if with_lessons := [r for r in results if r.lessons]:
        lines += ["", "## LESSONs and review alarms (header, reset and parameter decisions and SPEC writer assumptions for a human to check)", ""]
        lines += [f"- `{r.id}`: {x}" for r in with_lessons for x in r.lessons]
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary
