"""sim mismatch report and FSM transition coverage. Made from the results left by the harness, traces and IR.

The mismatch report bundles the four things passed to Repair.
- first mismatched transaction (the first among scoreboard, protocol checker and properties)
- FSM state trace around that time
- signal values in the fan-in of the mismatched output, chosen by block reads/writes
- related SPEC passages (lines containing requirement IDs)

    python3 -m pipeline.tb.report <ir.json> <x.result.json> <x.trace.json> [--spec spec.md]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pipeline.ir.model import Module, load

WINDOW_BEFORE, WINDOW_AFTER = 8, 2


def _writers(m: Module, library: dict[str, Module] | None) -> dict[str, list[tuple[str, list[str]]]]:
    """signal → [(writing node, signals that node reads)]. The fan-in of an instance output is the input ports (`<instance>.<port>`) of that instance."""
    from pipeline.validator.checks import _endpoint_ports

    out: dict[str, list[tuple[str, list[str]]]] = {}
    for b in m.blocks:
        node = f'blocks/{b["id"]}'
        if b["kind"] in ("comb", "seq"):
            for w in b["writes"]:
                out.setdefault(w, []).append((node, list(b["reads"])))
        elif b["kind"] == "fsm":
            q = f'{b["state_name"]}_q'
            out.setdefault(q, []).append((node, list(b["reads"]) + [q]))
        elif b["kind"] == "cdc_sync":
            out.setdefault(b["dst"], []).append((node, [b["src"]]))
    lib = {**(library or {}), m.name: m}
    inst_mod = {i["name"]: lib.get(i["module"]) for i in m.instances}

    def inputs(inst: str) -> list[str]:
        # the fan-in of an instance output is the input ports of that instance (it continues there if a sibling instance drives them)
        child = inst_mod.get(inst)
        return [f"{inst}.{p.name}" for p in child.ports if p.dir == "input" and not p.derived] if child else []

    for c in m.connections:
        ends = [_endpoint_ports(m, c[k], lib) for k in ("from", "to")]
        owners = [c[k].split(".", 1)[0] for k in ("from", "to")]
        if not all(ends):
            continue
        for (da, na), (db, nb) in zip(*ends):  # bundles are expanded per signal
            for (d, n, own), (_, other, oown) in (((da, na, owners[0]), (db, nb, owners[1])),
                                                  ((db, nb, owners[1]), (da, na, owners[0]))):
                # instance output port → signal on the other side (own port or internal signal; other instances are nets)
                if own != "self" and d == "output":
                    out.setdefault(other if oown == "self" else f"{oown}.{other}", []).append((f"instances/{own}", inputs(own)))
    return out


def fanin(m: Module, signals: list[str], library: dict[str, Module] | None = None) -> tuple[list[str], list[str]]:
    """Fan-in of output signals → (node list, signal list). Stops at input ports; instances continue through input ports to sibling instances."""
    writers = _writers(m, library)
    seen_sig, nodes, todo = set(), [], list(signals)
    while todo:
        s = todo.pop(0)
        if s in seen_sig:
            continue
        seen_sig.add(s)
        for node, reads in writers.get(s, []):
            if node not in nodes:
                nodes.append(node)
            todo += [r for r in reads if r not in seen_sig]
    return nodes, sorted(seen_sig)


def _stream_signals(m: Module, stream: str) -> list[str]:
    b = next((p for p in m.raw["ports"] if p.get("bundle") == stream), None)
    return [s["name"] for s in b["signals"] if s["dir"] == "output"] if b else [stream]


def _state_names(m: Module) -> dict[str, list[str]]:
    """FSM state register → enum members (value = order)."""
    enums = {t["name"]: t["members"] for t in m.types if t["kind"] == "enum"}
    return {f'{b["state_name"]}_q': enums.get(b["state_type"], []) for b in m.blocks if b["kind"] == "fsm"}


def _state(names: list[str], v):
    return names[v] if isinstance(v, int) and 0 <= v < len(names) else v


def _first_failure(result: dict) -> dict | None:
    cands = []
    if result.get("scoreboard"):
        sb = result["scoreboard"]
        missing = sb["kind"] == "missing" and sb.get("expected_since") is not None
        anchor = sb["expected_since"] if missing else sb["cycle"]
        dom = sb.get("expected_domain") if missing else sb.get("domain")
        cands.append({"check": "T3", **sb, "anchor": anchor, "anchor_domain": dom, "signals_from": sb["stream"]})
    for v in result.get("protocol", []):
        cands.append({"check": "T2", **v, "anchor": v["cycle"], "anchor_domain": v.get("domain"), "signals_from": v["bundle"]})
    for p in result.get("properties", []):
        cands.append({"check": "T4", **p, "anchor": p["cycle"], "anchor_domain": p.get("domain"), "signals_from": None})
    # cycles are counted per domain, so with mixed domains "earliest" is approximate. Exact within one domain.
    # failures without a known cycle (missing of expected values the test added without a cycle) go last
    return min(cands, key=lambda c: (c["anchor"] is None, c["anchor"] or 0)) if cands else None


def mismatch_report(m: Module, result: dict, trace: list[dict], spec_text: str | None = None,
                    library: dict[str, Module] | None = None) -> dict | None:
    first = _first_failure(result)
    if first is None:
        return None
    dom = first.get("anchor_domain")
    if first["anchor"] is None:   # cycle unknown: show the end of the trace (output that never came)
        first["anchor"] = max((t["cycle"] for t in trace if dom is None or t["domain"] == dom), default=0)
        first["anchor_note"] = "failing cycle unknown. The end of the trace"
    lo, hi = first["anchor"] - WINDOW_BEFORE, first["anchor"] + WINDOW_AFTER
    window = [t for t in trace if lo <= t["cycle"] <= hi and (dom is None or t["domain"] == dom)]
    outs = _stream_signals(m, first["signals_from"]) if first["signals_from"] else \
        [p.name for p in m.ports if p.dir == "output"]
    nodes, sigs = fanin(m, outs, library)
    states = _state_names(m)
    fsm_trace, fsm_nodes = {}, []
    for b in m.blocks:
        if b["kind"] == "fsm" and f'blocks/{b["id"]}' in nodes:
            q = f'{b["state_name"]}_q'
            fsm_trace[q] = [{"cycle": t["cycle"], "state": _state(states[q], t["values"][q])}
                            for t in window if q in t["values"]]
            fsm_nodes += [f'blocks/{b["id"]}/transitions/{tr["id"]}' for tr in b["transitions"]]
    values = [{"cycle": t["cycle"], **{s: t["values"][s] for s in sigs if s in t["values"]}} for t in window]
    req = first.get("req")
    reqs = [req] if isinstance(req, str) else list(req or [])  # one expected value may have several requirements
    clauses = [ln.strip() for ln in (spec_text or "").splitlines() if any(r in ln for r in reqs)]
    return {"test": result.get("test"), "first_failure": {k: v for k, v in first.items() if k != "signals_from"},
            "fsm_trace": fsm_trace, "fanin": {"outputs": outs, "nodes": nodes, "fsm_transitions": fsm_nodes,
                                              "signals": sigs, "values": values},
            "spec": {"req": req, "clauses": clauses}}


def fsm_coverage(m: Module, traces: list[list[dict]]) -> dict[str, dict]:
    """Part of T5. See whether IR transitions are covered by observed (previous state, next state) pairs.

    Several transitions with the same from/to are all counted covered. Transitions with from == to cannot be observed as a state change.
    """
    states = _state_names(m)
    out = {}
    for b in m.blocks:
        if b["kind"] != "fsm":
            continue
        q, names = f'{b["state_name"]}_q', states[f'{b["state_name"]}_q']
        seen = set()
        for tr in traces:
            vals = [t["values"].get(q) for t in tr if q in t["values"]]
            for a, c in zip(vals, vals[1:]):
                if a != c:
                    seen.add((_state(names, a), _state(names, c)))
        trs = b["transitions"]
        out[f'blocks/{b["id"]}'] = {
            "covered": [t["id"] for t in trs if (t["from"], t["to"]) in seen],
            "uncovered": [t["id"] for t in trs if t["from"] != t["to"] and (t["from"], t["to"]) not in seen],
            "unobservable": [t["id"] for t in trs if t["from"] == t["to"]],
        }
    return out


_REQ = re.compile(r"^\s*[-*]\s*([A-Z][A-Z0-9]*-\d+)\s*:", re.M)


def req_coverage(results: list[dict], spec_text: str) -> dict:
    """T5. Requirement IDs in the SPEC that were exercised in tests (an expected value matched, a property was evaluated, or a checker checked it)."""
    spec = _REQ.findall(spec_text)
    hit = set().union(*(set(r.get("reqs", [])) for r in results)) if results else set()
    return {"total": len(spec), "covered": sorted(set(spec) & hit), "missed": [r for r in spec if r not in hit],
            "ratio": round(len(set(spec) & hit) / len(spec), 3) if spec else None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="sim mismatch report")
    ap.add_argument("ir")
    ap.add_argument("result")
    ap.add_argument("trace")
    ap.add_argument("--spec")
    args = ap.parse_args(argv)
    rep = mismatch_report(load(args.ir), json.loads(Path(args.result).read_text()), json.loads(Path(args.trace).read_text()),
                          Path(args.spec).read_text(encoding="utf-8") if args.spec else None)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
