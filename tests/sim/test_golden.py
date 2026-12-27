"""Porting test regression: the emitted RTL of hand-ported IR passes the existing testbench of the original block, and E1 results do not point at the skeleton."""
import json
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("cocotbext.axi")
if not shutil.which("verilator"):
    pytest.skip("no verilator", allow_module_level=True)

GOLDEN = Path(__file__).resolve().parents[1] / "golden"
sys.path.insert(0, str(GOLDEN))
import run_golden  # noqa: E402

from pipeline.classifier.classify import classify_findings  # noqa: E402
from pipeline.ir.model import load_library  # noqa: E402
from pipeline.verify.run import Finding  # noqa: E402

BLOCKS = sorted(p.parent.name for p in GOLDEN.glob("*/golden.json"))


@pytest.mark.parametrize("block", BLOCKS)
def test_emitted_rtl_passes_upstream_testbench(tmp_path, block):
    r = run_golden.run_block(block, tmp_path)
    assert r["ok"], json.dumps(r, ensure_ascii=False, indent=1)
    assert all(x["tests"] > 0 for x in r["e2"])
    # all E1 results must map back to IR nodes (L1 declarations, etc.). Pointing at the skeleton (lines written by the Emitter) is a generator bug.
    cfg = json.loads((GOLDEN / block / "golden.json").read_text())
    lib = load_library([GOLDEN / block / f for f in cfg["ir"]])
    maps = {n: json.loads((tmp_path / block / "ir" / f"{n}.srcmap.json").read_text()) for n in lib if lib[n].role != "external"}
    for top, lines in r["e1"].items():
        for ln in lines:
            rule, loc = ln.split(" ", 2)[:2]
            f = Finding("verilator", rule, loc.split(":")[0], int(loc.split(":")[1]), ln)
            (c,) = classify_findings([f], maps, {n: m.role for n, m in lib.items()})
            assert c.type != "lint_skeleton", ln
