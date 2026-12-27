"""B5: RTL-BenchLS Task 1 (Round-Trip) loader.

Write the original RTL of a record (one line of `data/slice_XX.jsonl`) to a file and make a BenchItem. The original is kept in `reference_rtl` and used as
the input of the P11 round trip (original → IR and SPEC → regeneration from the SPEC only) and as the reference of Yosys equivalence grading. The official grading scripts (JasperGold SEC,
Conformal LEC) are not used.
"""
from __future__ import annotations

import json
from pathlib import Path

from experiments.bench.common.schema import BenchItem, EvalSpec


def gold_keys(rec: dict) -> list[str]:
    """Original RTL file: `<name>_combined.v` with submodules merged, otherwise `<name>.v`, otherwise the spec side of the pair files (`.v0.v`)."""
    fs = rec["files"]
    if comb := [k for k in fs if k.endswith("_combined.v")]:
        return comb
    if (k := rec["design_name"] + ".v") in fs:
        return [k]
    if v0 := [k for k in fs if k.endswith(".v0.v")]:
        return v0
    return [k for k in fs if k.endswith(".v") and k != "lib.v"]


def load_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def to_item(rec: dict, gold_root: Path) -> BenchItem:
    d = Path(gold_root) / rec["task_id"]
    d.mkdir(parents=True, exist_ok=True)
    files = []
    for k in gold_keys(rec):
        p = d / k
        p.write_text(rec["files"][k], encoding="utf-8")
        files.append(str(p))
    return BenchItem(benchmark="rtl_benchls", id=rec["task_id"], category=rec["design_type"], top=rec["top_module"],
                     prompt_text="", header_sv="", reference_rtl=files, eval=EvalSpec(kind="yosys_lec"))


def load_benchls(path: Path, gold_root: Path) -> list[BenchItem]:
    return [to_item(r, gold_root) for r in load_records(path)]
