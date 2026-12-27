"""Human decisions: look at the items the scheduler is stopped waiting on and decide. There are two kinds of items.
- expected value fix proposals (expectation_change): the approver approves or rejects.
- Repair conflicts (repair_conflict): Repairs of sibling modules pass the cause to each other. The Design-lead designates the module to fix or requests an Architect restructure.

    python3 -m pipeline.scheduler.approve <run_dir> list
    python3 -m pipeline.scheduler.approve <run_dir> show <id>
    python3 -m pipeline.scheduler.approve <run_dir> approve <id>... --by <name> [--note "..."]
    python3 -m pipeline.scheduler.approve <run_dir> reject <id>... --by <name> [--note "..."]
    python3 -m pipeline.scheduler.approve <run_dir> resolve <id> (--repair <module> | --architect) --by <name> [--note "..."]

Decisions accumulate in `<run_dir>/decisions.json` (with run ID, requirement ID, SPEC version) and are applied when the scheduler is run again with the same command.
- approve: that Verifier fixes its test as proposed, and all candidates waiting on that Verifier are verified again.
- reject: the test is considered correct, and that candidate's failure of that Verifier goes to Repair without the Arbiter.
- designate module: the candidate set is verified again and Repair happens only in the designated module (naming sibling modules forbidden).
- Architect restructure: the Architect looks at the conflict history and decides the module tree again, and all candidates are rerun from the Author.
Decisions are not undone. The same item cannot be decided twice.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from pipeline.scheduler.run import load_decisions


def _state(run_dir: Path) -> dict:
    return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))


def pending(run_dir: Path) -> list[dict]:
    """Items waiting for a decision (already decided ones excluded)."""
    decided = {d["id"] for d in load_decisions(run_dir)}
    return [p for p in _state(run_dir).get("pending", []) if p["id"] not in decided and not p.get("applied")]


DECISIONS = {"expectation_change": ("approved", "rejected"), "repair_conflict": ("repair", "architect")}


def decide(run_dir: Path, ids: list[str], decision: str, by: str, note: str = "", module: str | None = None) -> list[dict]:
    """module: the module to fix when deciding a repair_conflict as repair (one of the candidate set modules of the item)."""
    if not by.strip():
        raise ValueError("the deciding person (--by) is required")
    st = _state(run_dir)
    items = {p["id"]: p for p in st.get("pending", [])}
    open_ids = {p["id"] for p in pending(run_dir)}
    for i in ids:
        if i not in items:
            raise ValueError(f"no such item: {i}")
        if i not in open_ids:
            raise ValueError(f"item already decided: {i}")
        kind = items[i]["kind"]
        if decision not in DECISIONS[kind]:
            raise ValueError(f"the decision of {i}({kind}) is {' or '.join(DECISIONS[kind])}: {decision}")
        if kind == "repair_conflict" and decision == "repair" and module not in items[i]["mods"]:
            raise ValueError(f"{i}: the module to fix must be one of {items[i]['mods']} (now {module})")
        if kind == "repair_conflict" and decision == "repair" and items[i].get("remaining", {}).get(module) == 0:
            raise ValueError(f"{i}: {module} has used up its Repair limit, so naming it fails without Repair. Choose another module or architect")
    spec = Path(st["spec"])
    spec_sha = hashlib.sha256(spec.read_bytes()).hexdigest()[:16] if spec.exists() else None
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    new = [{"id": i, "decision": decision, "by": by, "note": note, "at": now, "run_id": run_dir.name,
            "reqs": items[i].get("reqs"), "spec_sha256": spec_sha, "kind": items[i]["kind"]}
           | ({"module": module} if decision == "repair" else {}) for i in ids]
    path = run_dir / "decisions.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(load_decisions(run_dir) + new, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return new


def _reqs(p: dict) -> str:
    """Requirement IDs (Repair conflicts have a list per Repair, so flatten them)."""
    out = []
    for r in p.get("reqs") or []:
        out += r if isinstance(r, list) else [r]
    return ",".join(dict.fromkeys(out))


def _summary(p: dict) -> str:
    ff = p.get("first_failure") or {}
    if p["kind"] == "repair_conflict":
        left = "  remaining Repair " + ", ".join(f"{m} {n}" for m, n in p["remaining"].items()) if p.get("remaining") else ""
        return (f"{p['id']}  Repair conflict  {p['group']} candidate {p['c']}  {_reqs(p)}  {ff.get('reason', '')}{left}\n"
                + "\n".join(f"    {x['module']}" + (f" → {x['suspects']}" if x.get('suspects') else "") + f": {x['reason'][:160]}" for x in p["claims"]))
    where = ff.get("property") or ff.get("stream") or ff.get("bundle") or ""
    cs = ",".join(str(c) for c in [p["c"]] + [x["c"] for x in p.get("also", [])])   # candidates grouped by the same failure
    return (f"{p['id']}  {p['group']} candidate {cs}  Verifier {p['verifier']}  {_reqs(p)}  "
            f"{ff.get('check', '')} {where}\n    proposal: {(p.get('proposal') or '')[:200]}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="human approval")
    ap.add_argument("run_dir", type=Path)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sh = sub.add_parser("show")
    sh.add_argument("id")
    for name in ("approve", "reject"):
        p = sub.add_parser(name)
        p.add_argument("ids", nargs="+")
        p.add_argument("--by", required=True)
        p.add_argument("--note", default="")
    r = sub.add_parser("resolve")
    r.add_argument("id")
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--repair", metavar="MODULE")
    g.add_argument("--architect", action="store_true")
    r.add_argument("--by", required=True)
    r.add_argument("--note", default="")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        items = pending(a.run_dir)
        print("\n".join(_summary(p) for p in items) if items else "no item is waiting for a decision")
        return 0
    if a.cmd == "show":
        p = next((x for x in _state(a.run_dir).get("pending", []) if x["id"] == a.id), None)
        if p is None:
            print(f"no such item: {a.id}", file=sys.stderr)
            return 1
        print(json.dumps(p, ensure_ascii=False, indent=1))
        return 0
    try:
        if a.cmd == "resolve":
            new = decide(a.run_dir, [a.id], "architect" if a.architect else "repair", a.by, a.note, module=a.repair)
        else:
            new = decide(a.run_dir, a.ids, "approved" if a.cmd == "approve" else "rejected", a.by, a.note)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(new, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
