"""P4 completion criterion: run the porting test blocks from SPEC to the end without human intervention and judge the result RTL with the original testbench.

    .venv/bin/python tests/golden/e2e.py [block ...]

The scheduler is run with real coding agents (config/roles.json, isolated) per block. The run state stays in build/e2e/<block>/,
and after stopping (usage limit etc.) running the same command again resumes.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import run_golden  # noqa: E402

from pipeline.agents import roles  # noqa: E402
from pipeline.scheduler.run import Run  # noqa: E402

BLOCKS = ["axis_adapter", "axis_cobs_decode", "axis_async_fifo"]


def e2e(block: str) -> dict:
    out = ROOT / "build" / "e2e" / block
    cells = [(HERE / block / c).resolve() for c in json.loads((HERE / block / "golden.json").read_text()).get("cells", [])]
    t0 = time.time()
    rep = Run(out, HERE / block / "block_spec.md", roles.load(), cells=cells or None).execute()
    rec = {"block": block, "status": rep["status"], "agent_runs": rep["agent_runs"], "chosen": rep["chosen"],
           "candidates": rep["candidates"], "minutes": round((time.time() - t0) / 60, 1),
           "review_codes": sorted({r["code"] for r in rep["review"]})}
    if rep["status"] == "pass":
        irs = {p.name.removesuffix(".ir.json"): json.loads(p.read_text()) for p in (out / "ir").glob("*.ir.json")}
        g = run_golden.run_block(block, out / "upstream_tb", ir_override=irs)
        rec["upstream_tb"] = [{"tb": x["tb"], "passed": x["tests"] - len(x["failed"]), "tests": x["tests"],
                               "failed": x["failed"][:5]} for x in g.get("e2", [])]
        rec["upstream_ok"] = g["ok"]
        golden = json.loads((HERE / block / json.loads((HERE / block / "golden.json").read_text())["ir"][0]).read_text())
        rec["identical_to_golden"] = any(ir.get("blocks") == golden.get("blocks") for ir in irs.values())
    (out / "e2e.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1))
    return rec


def main(argv=None) -> int:
    blocks = (argv if argv is not None else sys.argv[1:]) or BLOCKS
    for b in blocks:
        rec = e2e(b)
        print(json.dumps(rec, ensure_ascii=False)[:2500], flush=True)
        if rec["status"] == "paused_quota":
            print("stopped at the usage limit. Run the same command after the limit resets to continue", flush=True)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
