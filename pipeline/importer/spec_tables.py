"""P11 R5: Block Top L1 → tables of SPEC sections 2-4 (Markdown). The reverse of `pipeline.spec.l1`, so reading the produced tables back gives the same L1.

Excluded from comparison: role (the top of the ported IR may have role module while the SPEC L1 is block_top), allowed parameter ranges (filled by the SpecWriter),
local parameters (not in the SPEC tables).
"""
from __future__ import annotations

from pipeline.ir.model import frozen_l1

SEC2_HEAD = ["Domain", "Clock port", "Frequency", "Reset port", "Reset polarity", "Reset sync", "Domain relation", "Power domain", "isolation", "retention"]
SEC3_HEAD = ["Port or bundle", "Direction", "Type", "Protocol tag", "Domain"]
SEC4_HEAD = ["Name", "Type", "Default", "Allowed range"]


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


def _table(head: list[str], rows: list[list[str]]) -> str:
    return "\n".join([_row(head), _row(["---"] * len(head)), *(_row(r) for r in rows)])


def _freq(f) -> str:
    if f is None:
        return "–"
    f = float(f)
    return f"{int(f)} MHz" if f.is_integer() else f"{f:g} MHz"


def section2(l1: dict) -> str:
    doms = l1["domains"]
    rows = []
    pds = {p["name"]: p for p in l1.get("power_domains", [])}
    for d in doms:
        r = d.get("reset")
        if r:
            ports = [r["port"], *(x["port"] for x in r.get("extra", []))]
            acts = [r["active"], *(x["active"] for x in r.get("extra", []))]
            sync = ("asynchronous (synchronized inside the block)" if r.get("synchronize") else "asynchronous") if r["async"] else "synchronous"
        else:   # domain without reset
            ports, acts, sync = ["none"], ["–"], "–"
        rel = []
        s = d.get("sync_to")
        same_clock = next((x for x in doms if x is not d and x["clock"] == d["clock"] and doms.index(x) < doms.index(d)), None)
        if s and not (same_clock and s["div"] == 1 and s["domain"] == same_clock["name"]):
            rel.append(f"{s['domain']} divided by {s['div']}")
        if d.get("async_to"):
            rel.append(f"asynchronous to {', '.join(d['async_to'])}")
        if not rel:
            rel.append("same clock" if same_clock else ("single domain" if len(doms) == 1 else "–"))
        pd = d.get("power_domain")
        p = pds.get(pd, {})
        rows.append([d["name"], d["clock"], _freq(d.get("freq_mhz")), ", ".join(ports), ", ".join(acts), sync, ", ".join(rel),
                     pd or "none", p.get("isolation", "none"), p.get("retention", "none")])
    if not doms:   # combinational block: one marker row that is not a domain (l1 does not read it)
        rows.append(["none", "none", "–", "none", "–", "–", "combinational block", "none", "none", "none"])
    if any(d["edge"] == "neg" for d in doms):   # add the clock edge column only when there is a falling-edge domain
        head = SEC2_HEAD[:2] + ["Clock edge"] + SEC2_HEAD[2:]
        rows = [r[:2] + ["falling" if d["edge"] == "neg" else "rising"] + r[2:] for r, d in zip(rows, doms)]
        return _table(head, rows)
    return _table(SEC2_HEAD, rows)


def section3(l1: dict) -> str:
    rows = []
    for d in l1["domains"]:
        rows.append([d["clock"], "input", "logic", "–", d["name"]])
        r = d.get("reset") or {}
        for p in ([r["port"], *(x["port"] for x in r.get("extra", []))] if r else []):
            if p not in [x[0] for x in rows]:
                rows.append([p, "input", "logic", "–", d["name"]])
    for p in l1["ports"]:
        if "bundle" in p:
            rows.append([f"**{p['bundle']}** ({p['role']})", "", "", p["protocol"], p["domain"]])
            for s in p["signals"]:
                rows.append([s["name"], s["dir"], s["type"], "", ""])
        else:
            rows.append([p["name"], p["dir"], p["type"], "–", p["domain"] if p["domain"] is not None else "asynchronous" if l1["domains"] else "–"])
    return _table(SEC3_HEAD, rows)


def section4(l1: dict) -> str:
    rows = [[p["name"], p["type"], p["default"], p.get("range", "")] for p in l1["params"] if not p.get("local")]
    return _table(SEC4_HEAD, rows)


def comparable(l1: dict) -> dict:
    """L1 for the SPEC round-trip comparison: without role, allowed parameter ranges, local parameters, output kind and reset value."""
    out = frozen_l1(l1)
    out.pop("role", None)
    out["params"] = [{k: v for k, v in p.items() if k != "range"} for p in out["params"]]
    for d in out.get("domains", []):
        if "freq_mhz" in d:
            d["freq_mhz"] = float(d["freq_mhz"])
        if "async_to" in d:
            d["async_to"] = sorted(d["async_to"])
    return out


def roundtrip_diff(ir_l1: dict, spec_l1: dict) -> list[str]:
    a, b = comparable(ir_l1), comparable(spec_l1)
    out = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            out.append(f"{k}: IR {a.get(k)!r} / SPEC {b.get(k)!r}")
    return out


def interface_ports(l1: dict) -> dict[str, dict]:
    """Whole external pin interface of L1 (section 2 clock/reset ports + section 3 plain/bundle ports): {port name: {"dir": direction, "type": type}}."""
    out: dict[str, dict] = {}
    for d in l1.get("domains", []):
        if d.get("clock"):
            out[d["clock"]] = {"dir": "input", "type": "logic"}
        r = d.get("reset") or {}
        for p in ([r["port"], *(x["port"] for x in r.get("extra", []))] if r.get("port") else []):
            out.setdefault(p, {"dir": "input", "type": "logic"})
    for p in l1.get("ports", []):
        for s in (p["signals"] if "bundle" in p else [p]):
            out[s["name"]] = {"dir": s["dir"], "type": s["type"]}
    return out


def interface_diff(header_l1: dict, spec_l1: dict) -> list[str]:
    """Comparison for header-only benches and natural language specifications: compare only module name, parameters (section 4) and the whole set of external ports (name, direction, type) with the header,
    and allow the values confirmed in the natural language specification for section 2 clock/reset domain attributes (synchronous/asynchronous, polarity, edge, combinational/sequential)."""
    a, b = comparable(header_l1), comparable(spec_l1)
    out = []
    for k in ("module", "params"):
        if a.get(k) != b.get(k):
            out.append(f"{k}: IR {a.get(k)!r} / SPEC {b.get(k)!r}")
    pa, pb = interface_ports(a), interface_ports(b)
    if pa != pb:
        out.append(f"ports: IR {pa!r} / SPEC {pb!r}")
    return out


def tables_md(l1: dict) -> str:
    """SPEC sections 2-4 (titles included). The SpecWriter puts them in as they are."""
    return (f"## 2. Clock, reset and power\n\n{section2(l1)}\n\n## 3. Interfaces\n\n{section3(l1)}\n\n"
            f"## 4. Parameters\n\n{section4(l1)}\n")
