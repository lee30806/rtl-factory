"""Entry point of the integrated benchmark CLI (BENCHMARK_PLAN section 3, B0, B1).

    python3 -m experiments.bench.run_bench --bench rtllm [--dataset <dir>] [--mode harness|standalone|both] [--workers 4] [--resume]
    python3 -m experiments.bench.run_bench --bench rtl_benchls --dataset <slice_XX.jsonl> [--filter ...] [--limit N]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import sys
import threading
from pathlib import Path

# bench designs are small, so a simulation running for more than a few minutes is hung. The default watch time (900 s) costs 15 minutes per hang, so it is reduced.
# if already set by an environment variable, follow it. Must be set before importing pipeline.
os.environ.setdefault("CHIPDEPT_SIM_TIMEOUT", "180")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.bench.adapters.chipverilog import load_chipverilog  # noqa: E402
from experiments.bench.adapters.cvdp import load_cvdp  # noqa: E402
from experiments.bench.adapters.realbench import load_realbench  # noqa: E402
from experiments.bench.adapters.rtl_benchls import load_benchls  # noqa: E402
from experiments.bench.adapters.rtllm import load_rtllm_dir, materialize_builtin_pilot  # noqa: E402
from experiments.bench.common import corrections
from experiments.bench.common.metrics import write_summary  # noqa: E402
from experiments.bench.common.roundtrip import rescore_item, run_roundtrip_item, run_roundtrip_standalone  # noqa: E402
from experiments.bench.common.runner import run_bench_item, run_spec_item, run_standalone_item  # noqa: E402
from experiments.bench.common.schema import BenchItem, BenchResult  # noqa: E402
from pipeline.agents import roles as roles_mod  # noqa: E402

MANIFEST = Path(__file__).resolve().parent / "datasets.json"   # sources, graders and excluded problems of the 4 evaluation datasets


def manifest(bench: str) -> dict:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8")).get(bench, {})
    except (OSError, json.JSONDecodeError):
        return {}


def _run_suite(
    items: list[BenchItem],
    out_dir: Path,
    roles: roles_mod.Roles,
    mode: str,
    isolate: bool,
    auto_approve: bool,
    resume: bool,
    workers: int,
    max_auto_approves: int = 3,
    spec_dir: Path | None = None,
    ext_fix_rounds: int = 1,
    skip_verifier: bool = False,
    co_verify: bool = True,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    results_by_id: dict[str, BenchResult] = {}
    if resume:
        for it in items:
            rf = out_dir / it.id / "bench_result.json"
            if rf.exists():
                saved = json.loads(rf.read_text(encoding="utf-8"))
                skip_statuses = ("paused_quota",) if mode == "spec" else ("paused_quota", "spec_only")
                if saved.get("pipeline_status") not in skip_statuses:
                    results_by_id[it.id] = BenchResult(**saved)
    quota_event = threading.Event()

    def _job(it: BenchItem) -> BenchResult | None:
        if quota_event.is_set():
            return None
        if it.benchmark == "rtl_benchls" and mode == "standalone":
            res = run_roundtrip_standalone(it, out_dir / it.id, roles, isolate=isolate, resume=resume)
        elif it.benchmark == "rtl_benchls":
            res = run_roundtrip_item(it, out_dir / it.id, roles, isolate=isolate, resume=resume,
                                     max_auto_approves=max_auto_approves, skip_verifier=skip_verifier)
        elif mode == "standalone":
            res = run_standalone_item(it, out_dir / it.id, roles, isolate=isolate, resume=resume)
        elif mode == "spec":
            res = run_spec_item(it, out_dir / it.id, roles, isolate=isolate, resume=resume)
        else:
            res = run_bench_item(
                it,
                out_dir / it.id,
                roles,
                isolate=isolate,
                auto_approve=auto_approve,
                max_auto_approves=max_auto_approves,
                resume=resume,
                spec_dir=spec_dir,
                ext_fix_rounds=ext_fix_rounds,
                skip_verifier=skip_verifier,
                co_verify=co_verify,
            )
        if res.pipeline_status == "paused_quota":
            quota_event.set()
        return res

    if workers <= 1:
        for idx, it in enumerate(items, 1):
            res = _job(it)
            if res is None:
                break
            results_by_id[it.id] = res
            print(
                f"[{mode} {idx}/{len(items)}] {it.id}: status={res.pipeline_status} "
                f"chosen_pass={res.bench_pass_chosen} any_pass={res.bench_pass_any} "
                f"runs={res.agent_runs} min={res.minutes}",
                flush=True,
            )
            write_summary([results_by_id[x.id] for x in items if x.id in results_by_id], out_dir)
            if res.pipeline_status == "paused_quota":
                print("paused at the usage limit (paused_quota). Resume with --resume after the limit resets.", file=sys.stderr)
                break
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            fut_to_item = {ex.submit(_job, it): it for it in items}
            done_cnt = 0
            for fut in concurrent.futures.as_completed(fut_to_item):
                it = fut_to_item[fut]
                res = fut.result()
                if res is None:
                    continue
                done_cnt += 1
                results_by_id[it.id] = res
                print(
                    f"[{mode} {done_cnt}/{len(items)}] {it.id}: status={res.pipeline_status} "
                    f"chosen_pass={res.bench_pass_chosen} any_pass={res.bench_pass_any} "
                    + (f"ext_fix={len(res.ext_fix)} final_chosen_pass={res.bench_pass_chosen_final} " if res.ext_fix else "")
                    + f"runs={res.agent_runs} min={res.minutes}",
                    flush=True,
                )
                ordered = [results_by_id[x.id] for x in items if x.id in results_by_id]
                write_summary(ordered, out_dir)

    ordered_results = [results_by_id[x.id] for x in items if x.id in results_by_id]
    summary = write_summary(ordered_results, out_dir)
    print(f"\n[{mode} Summary saved to {out_dir / 'summary.json'} and {out_dir / 'summary.md'}]", flush=True)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="external RTL benchmark runner")
    ap.add_argument("--bench", choices=["rtllm", "rtl_benchls", "chipverilog", "realbench", "cvdp"], default="rtllm", help="target benchmark")
    ap.add_argument("--dataset", type=Path, help="benchmark dataset directory; slice_XX.jsonl for rtl_benchls (if omitted rtllm uses the built-in pilot examples, "
                                                 "chipverilog/realbench/cvdp use the default path of experiments/bench/datasets.json)")
    ap.add_argument("--no-corrections", action="store_true",
                    help="run the datasets as published, without experiments/bench/corrections (use this to compare with published numbers)")
    ap.add_argument("--include-defects", action="store_true",
                    help="also run the exclude entries of datasets.json (problems whose answer itself does not pass grading)")
    ap.add_argument("--prompt-source", choices=["cvdp", "raw"], default="cvdp",
                    help="chipverilog input: cvdp (pymtl converted copy, original + extra guidance) or raw (original description.txt only; for comparison across papers and engines)")
    ap.add_argument("--subset", choices=["sequential", "combinational", "all"], default="sequential")
    ap.add_argument("--mode", choices=["harness", "standalone", "both", "spec"], default="harness", help="run mode")
    ap.add_argument("--spec-dir", type=Path, help="directory of pre-written SPECs (if given, <spec-dir>/<id>/spec is copied and reused)")
    ap.add_argument("--filter", default="", help="substring or regular expression filter on problem IDs")
    ap.add_argument("--limit", type=int, default=0, help="maximum number of problems (0 = no limit)")
    ap.add_argument("--workers", type=int, default=1, help="number of parallel problem workers")
    ap.add_argument("--resume", action="store_true", help="skip completed problems and continue")
    ap.add_argument("--roles", type=Path, default=ROOT / "config" / "roles.json", help="role configuration JSON")
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "bench" / "rtllm", help="result directory")
    ap.add_argument("--auto-approve", action="store_true", default=True, help="enable unattended automatic decisions for waiting_approval")
    ap.add_argument("--no-auto-approve", dest="auto_approve", action="store_false")
    ap.add_argument("--max-auto-approves", type=int, default=3, help="limit of unattended expected-value approvals per problem")
    ap.add_argument("--ext-fix-rounds", type=int, default=1,
                    help="maximum number of times to fix the SPEC from external TB results and rerun when no chosen candidate passes the external TB (0 = never)")
    ap.add_argument("--skip-verifier", action="store_true",
                    help="with an external TB, skip the internal Verifier agent and run the external TB directly in E2 verification")
    ap.add_argument("--no-co-verify", dest="co_verify", action="store_false", default=True,
                    help="turn off concurrent verification of the internal Verifier and the external TB (co-verify) and run sequentially")
    ap.add_argument("--tb-lang", choices=["cocotb", "sv"],
                    help="testbench language the internal Verifier agent writes (cocotb or sv; default: roles.json or cocotb)")
    ap.add_argument("--no-isolate", action="store_true", help="disable sandbox isolation, for tests")
    ap.add_argument("--rescore", action="store_true", help="rtl_benchls: rescore stored candidate RTL with the current equivalence grading (no agent calls)")
    args = ap.parse_args(argv)

    roles = roles_mod.load(args.roles)
    if args.tb_lang:
        roles.tb_lang = args.tb_lang
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    # keep agents from reading datasets and results (reference copies _src, grading logs) even if they are outside the repository
    outside = [os.environ.get("CHIPDEPT_DENY", ""), str(out_dir), str(args.dataset.resolve()) if args.dataset else "", str(corrections.ROOT)]
    os.environ["CHIPDEPT_DENY"] = os.pathsep.join(p for p in outside if p)

    if args.bench == "rtl_benchls":
        if args.mode not in ("harness", "standalone"):
            ap.error("rtl_benchls supports only --mode harness (P11 round trip) or standalone (RTL → natural language → RTL with the same model)")
        items = load_benchls(args.dataset, out_dir / "_gold")
        if args.rescore:
            items = [it for it in items if args.filter in it.id or re.fullmatch(args.filter or ".*", it.id)][: args.limit or None]
            res = [r for it in items if (r := rescore_item(it, out_dir / it.id))]
            write_summary(res, out_dir)
            print(f"rescored {len(res)}: {out_dir / 'summary.md'}")
            return 0
    elif args.bench == "chipverilog":
        items = load_chipverilog(args.dataset or ROOT / "build" / "cvdp_datasets" / "cvdp_chipverilog.jsonl", out_dir / "_src",
                                 args.prompt_source)
    elif args.bench == "realbench":
        items = load_realbench(args.dataset, out_dir / "_src")
    elif args.bench == "cvdp":
        items = load_cvdp(args.dataset, out_dir / "_src")
    elif args.dataset and args.dataset.exists():
        items = load_rtllm_dir(args.dataset, subset=args.subset)
    else:
        items = [materialize_builtin_pilot(out_dir / "_pilot_src")]

    if not args.include_defects and (excl := manifest(args.bench).get("exclude")):
        dropped = [it.id for it in items if it.id in excl]
        items = [it for it in items if it.id not in excl]
        if dropped:
            print(f"[{args.bench}] {len(dropped)} excluded for dataset defects (include with --include-defects): {dropped}", flush=True)
    if args.filter:
        items = [it for it in items if args.filter in it.id or args.filter in it.top
                 or re.fullmatch(args.filter, it.id) or re.fullmatch(args.filter, it.top)]
    if args.limit > 0:
        items = items[: args.limit]

    if not args.no_corrections:
        applied = {it.id: n for it in items if (n := corrections.apply(it, args.bench, out_dir / "_corrected"))}
        (out_dir / "corrections_applied.json").write_text(json.dumps(applied, indent=1), encoding="utf-8")
        print(f"[{args.bench}] dataset corrections applied to {len(applied)} of {len(items)} problems; "
              "results are not comparable with published numbers (--no-corrections to turn off)", flush=True)

    if args.mode == "both":
        s_sum = _run_suite(
            items,
            out_dir / "standalone",
            roles,
            "standalone",
            isolate=not args.no_isolate,
            auto_approve=args.auto_approve,
            resume=args.resume,
            workers=args.workers,
            max_auto_approves=args.max_auto_approves,
        )
        h_sum = _run_suite(
            items,
            out_dir / "harness",
            roles,
            "harness",
            isolate=not args.no_isolate,
            auto_approve=args.auto_approve,
            resume=args.resume,
            workers=args.workers,
            max_auto_approves=args.max_auto_approves,
            spec_dir=args.spec_dir,
            ext_fix_rounds=args.ext_fix_rounds,
            skip_verifier=args.skip_verifier,
            co_verify=args.co_verify,
        )
        return 0 if (s_sum["total"] > 0 or h_sum["total"] > 0) else 1

    summary = _run_suite(
        items,
        out_dir,
        roles,
        args.mode,
        isolate=not args.no_isolate,
        auto_approve=args.auto_approve,
        resume=args.resume,
        workers=args.workers,
        max_auto_approves=args.max_auto_approves,
        spec_dir=args.spec_dir,
        ext_fix_rounds=args.ext_fix_rounds,
        skip_verifier=args.skip_verifier,
        co_verify=args.co_verify,
    )
    if args.mode == "spec":
        return 0 if summary["total"] > 0 and summary["counts"]["spec_gate_pass"] > 0 else 1
    return 0 if summary["total"] > 0 and summary["counts"]["bench_pass_any"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
