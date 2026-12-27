"""Impact of a SPEC revision: changed requirement IDs, changed example scenarios, whether the Block Top L1 changed.

If L1 (tables of SPEC sections 2-4) changes, the interface changed, so run again from the start.
If section 9 (implementation constraints) changes, run again from the start too. Structural constraints do not show in tests, so the path of fixing only failed modules cannot reflect them.
If L1 is the same, the Verifier updates the tests to the changed requirements and the chosen RTL is verified again with them, fixing only the failed modules.
"""
from __future__ import annotations

from pathlib import Path

from pipeline.ir.model import frozen_l1
from pipeline.spec.l1 import block_top_l1
from pipeline.spec.parse import load


def diff(old: str | Path, new: str | Path) -> dict:
    a, b = load(old), load(new)
    ra = {r.id: (r.level, r.text) for r in a.requirements}
    rb = {r.id: (r.level, r.text) for r in b.requirements}
    sa = {s["id"]: s for s in a.scenarios}
    sb = {s["id"]: s for s in b.scenarios}
    la, _ = block_top_l1(a)
    lb, _ = block_top_l1(b)
    cons = [_constraints(x) for x in (a, b)]
    changed = sorted(i for i in ra.keys() & rb.keys() if ra[i] != rb[i])
    scen_changed = sorted(i for i in sa.keys() & sb.keys()
                          if (sa[i].get("title"), sa[i].get("table")) != (sb[i].get("title"), sb[i].get("table")))
    return {"added": sorted(rb.keys() - ra.keys()), "removed": sorted(ra.keys() - rb.keys()), "changed": changed,
            "scenarios_added": sorted(sb.keys() - sa.keys()), "scenarios_removed": sorted(sa.keys() - sb.keys()),
            "scenarios_changed": scen_changed, "l1_changed": frozen_l1(la) != frozen_l1(lb),
            "constraints_changed": cons[0] != cons[1], "module": b.module}


def _constraints(spec) -> list[str]:
    sec = spec.sections.get(9)
    return [ln.strip() for _, ln in sec.lines if ln.strip()] if sec else []


def full_rerun(d: dict) -> bool:
    return bool(d["l1_changed"] or d.get("constraints_changed"))


def affected_reqs(d: dict) -> list[str]:
    return sorted(set(d["added"]) | set(d["removed"]) | set(d["changed"]))
