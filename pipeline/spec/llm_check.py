"""LLM check of the SPEC check gate. A coding agent raises ambiguous sentences, contradictions and missing corner cases as questions.

The agent sees only `spec.md` and TASK.md in the work directory and writes `out/questions.json`. The tool checks the result format, the cited
requirement IDs and the write scope, and turns questions into review items. Questions passed over without answer remain in the review items of
final approval as "points where interpretation diverged".

    python3 -m pipeline.spec.llm_check <spec.md> --agents <agents.json> --agent <name> -o <dir>
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from pipeline.agents.runner import AgentConfig, load_agents, run_agent, scope_violations, snapshot
from pipeline.spec.issues import SpecIssue
from pipeline.spec.parse import Spec, load

KINDS = {"ambiguous": "ambiguous sentence", "contradiction": "contradicting requirements", "missing_corner": "missing corner case"}

TASK = """\
# Task: write SPEC review questions

`spec.md` is the SPEC of a hardware block. Find places where the person writing the RTL and the person verifying it could read the same SPEC differently,
and turn them into questions to send to the author.

## What to look for
- ambiguous: requirement sentences that can be interpreted in two or more ways (missing numbers, conditions or ordering)
- contradiction: requirements that are inconsistent with each other
- missing_corner: corner cases that are not defined and not marked as `Undefined:` either

## Result
Write one JSON of the form below to `out/questions.json`. Write at most {max_items} questions, most important first. Write `question` and `why` in English.

{{"items": [{{"kind": "ambiguous|contradiction|missing_corner", "refs": ["related requirement ID"], "question": "sentence asking the author", "why": "why you see it that way"}}]}}

- In refs, use only requirement IDs that actually exist in spec.md (e.g. FR-BUS-01, TR-07, EX-02). If there are no related IDs, an empty list.
- Do not repeat what is already in section 10 (open questions).
- Do not create or modify files other than `out/questions.json`.
"""


def validate(raw: object, spec: Spec, fname: str) -> tuple[list[SpecIssue], list[str]]:
    """(review items, format problems)."""
    problems: list[str] = []
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return [], ["the top level is not of the form {\"items\": [...]}"]
    known = {r.id: r for r in spec.requirements}
    out = []
    for n, it in enumerate(raw["items"]):
        if not isinstance(it, dict) or it.get("kind") not in KINDS or not str(it.get("question", "")).strip():
            problems.append(f"item {n}: kind ({sorted(KINDS)}) or question is missing")
            continue
        refs = [r for r in it.get("refs", []) if isinstance(r, str)]
        unknown = [r for r in refs if r not in known]
        if unknown:
            problems.append(f"item {n}: cites requirements not in the SPEC {unknown}")
        line = next((known[r].line for r in refs if r in known), None)
        msg = f"[{KINDS[it['kind']]}] {it['question'].strip()}"
        if refs:
            msg += f" (related: {', '.join(refs)})"
        if it.get("why"):
            msg += f" — reason: {str(it['why']).strip()}"
        out.append(SpecIssue(f"LLM_{it['kind'].upper()}", "question", f"{fname}:{line}" if line else fname, msg, "llm"))
    return out, problems


def run(spec_path: Path, cfg: AgentConfig, work: Path, max_items: int = 15) -> dict:
    spec = load(spec_path)
    if work.exists():
        shutil.rmtree(work)
    (work / "out").mkdir(parents=True)
    shutil.copy(spec_path, work / "spec.md")
    before = snapshot(work, ("out/",))
    r = run_agent(cfg, work, TASK.format(max_items=max_items))
    scope = scope_violations(before, snapshot(work, ("out/", "TASK.md")))
    res = {"agent": cfg.name, "model": cfg.model, "duration_s": round(r.duration_s, 1), "exit_ok": r.exit_ok,
           "scope_violations": scope, "problems": [], "review": []}
    out = work / "out" / "questions.json"
    if not out.exists():
        res["problems"].append("result file out/questions.json is missing")
        return res
    try:
        raw = json.loads(out.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        res["problems"].append(f"JSON parse failed: {e}")
        return res
    items, problems = validate(raw, spec, spec_path.name)
    res["problems"] += problems + [f"change outside the write scope: {s}" for s in scope]
    res["review"] = [i.to_dict() for i in items]
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SPEC LLM check (coding agent)")
    ap.add_argument("spec")
    ap.add_argument("--agents", required=True)
    ap.add_argument("--agent", required=True)
    ap.add_argument("--max-items", type=int, default=15)
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args(argv)
    cfg = next(a for a in load_agents(args.agents) if a.name == args.agent)
    out = Path(args.out)
    res = run(Path(args.spec), cfg, out / "work", args.max_items)
    (out / "llm_review.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{res['agent']} {res['duration_s']}s: {len(res['review'])} questions, problems {res['problems'] or 'none'}")
    for i in res["review"]:
        print(f"  {i['where']}: {i['message'][:150]}")
    return 0 if not res["problems"] else 1


if __name__ == "__main__":
    sys.exit(main())
