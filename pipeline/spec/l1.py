"""Make the Block Top L1 (IR) from the tables of SPEC sections 2-4. A deterministic tool.

    2. Clocks, reset, power → domains, power_domains
    3. Interfaces           → ports (a bold row `**name** (role)` starts a bundle; rows below with an empty domain cell are bundle signals)
    4. Parameters           → params

Clock and reset ports are derived from domains, so they are not put in ports. A port with domain "asynchronous" has domain null. Column names and cell words are matched ignoring case.

Cells of the section 2 table:
- reset port and reset polarity: with several separated by commas the first is the main reset and the rest are extra synchronous resets (`reset.extra`). Reset port "none" means a domain without reset.
- reset sync: "asynchronous" present means asynchronous reset. "synchronized inside the block" present means `reset.synchronize`.
- domain relation: "asynchronous to <domain>" is `async_to`, "<domain> divided by N" is `sync_to`.
  If the clock port equals an earlier domain's, it is taken as the same clock as that domain (`sync_to`, same division ratio).
- the clock edge is fixed at rising (falling-edge domains are not used).
- combinational block (no clock): only one row with both domain and clock port cells "none". This row is not a domain, so domains is empty.
  Ports in section 3 then have "–" in the domain cell.
Also returns, as `provenance`, which SPEC line each node of the built IR came from.

    python3 -m pipeline.spec.l1 <spec.md> -o <block_top.ir.json>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pipeline.spec.parse import Spec, Table, load

ASYNC_WORDS = ("asynchronous", "async", "none", "-", "–", "")
NONE_WORDS = ("none", "-", "–", "")


class SpecTableError(Exception):
    pass


def _table(spec: Spec, sec: int, must: tuple[str, ...]) -> Table:
    s = spec.sections.get(sec)
    if s is None:
        raise SpecTableError(f"section {sec} is missing")
    for t in s.tables:
        if all(c in [h.lower() for h in t.header] for c in must):
            return t
    raise SpecTableError(f"section {sec} has no table with columns {must}")


def _freq_mhz(text: str) -> float | None:
    m = re.search(r"([\d.]+)\s*(G|M|k)?Hz", text, re.I)
    if not m:
        return None
    scale = {"g": 1000.0, "m": 1.0, "k": 0.001, None: 1e-6}[(m.group(2) or "").lower() or None]
    return float(m.group(1)) * scale


def _rows(t: Table) -> list[dict[str, str]]:
    return [{k.lower(): v for k, v in d.items()} for d in t.dicts()]


def domains(spec: Spec) -> tuple[list[dict], list[dict], dict]:
    t = _table(spec, 2, ("domain", "clock port", "reset port", "reset polarity"))
    rows = [(r, line) for r, line in zip(_rows(t), t.row_lines)
            if not (r["domain"].lower() in NONE_WORDS and r["clock port"].lower() in NONE_WORDS)]   # marker row of a combinational block
    names = [r["domain"] for r, _ in rows]
    doms, pds, prov = [], {}, {}
    for r, line in rows:
        rports = [x.strip() for x in r["reset port"].split(",")]
        actives = ["low" if "low" in x.lower() else "high" for x in r["reset polarity"].split(",")]
        actives += actives[-1:] * (len(rports) - len(actives))   # a single polarity applies to all
        sync_col = r.get("reset sync", "").lower()
        edge_col = r.get("clock edge", "").lower()   # optional column; rising edge if absent
        d = {"name": r["domain"], "clock": r["clock port"],
             "edge": "neg" if any(w in edge_col for w in ("neg", "fall")) else "pos",
             "reset": {"port": rports[0], "active": actives[0],
                       "async": "async" in sync_col}}
        if rports[0].lower() in NONE_WORDS:   # domain without reset
            del d["reset"]
        elif len(rports) > 1:
            d["reset"]["extra"] = [{"port": p, "active": a} for p, a in zip(rports[1:], actives[1:])]
        if "synchronized inside the block" in sync_col and "reset" in d:
            d["reset"]["synchronize"] = True
        f = _freq_mhz(r.get("frequency", ""))
        if f:
            d["freq_mhz"] = f
        rel = r.get("domain relation", "")
        # search with ASCII identifier boundaries.
        others = [n for n in names if n != d["name"] and re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", rel)]
        if others and "async" in rel.lower():
            d["async_to"] = others
        m = re.search(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\s+divided\s+by\s+(\d+)", rel)
        if m:
            d["sync_to"] = {"domain": m.group(1), "div": int(m.group(2))}
        else:
            same = next((x for x in doms if x["clock"] == d["clock"]), None)
            if same is not None:   # earlier domain with the same clock port: same clock
                d["sync_to"] = dict(same["sync_to"]) if same.get("sync_to") else {"domain": same["name"], "div": 1}
        pd = r.get("power domain", "")
        if pd.lower() not in NONE_WORDS:
            d["power_domain"] = pd
            ent = {"name": pd}
            for k in ("isolation", "retention"):
                v = r.get(k, "")
                if v and v.lower() not in NONE_WORDS:
                    ent[k] = v
            pds[pd] = ent
        doms.append(d)
        prov[f'domains/{d["name"]}'] = line
    return doms, list(pds.values()), prov


def ports(spec: Spec, doms: list[dict]) -> tuple[list[dict], dict]:
    t = _table(spec, 3, ("port or bundle", "direction", "type", "domain"))
    derived = {d["clock"] for d in doms} | {x["port"] for d in doms if d.get("reset") for x in [d["reset"], *d["reset"].get("extra", [])]}
    out, prov, bundle = [], {}, None
    for r, line in zip(_rows(t), t.row_lines):
        name = r["port or bundle"]
        m = re.match(r"^(\w+)\s*\((\w+)\)$", name)
        if m and not r["direction"]:
            bundle = {"bundle": m.group(1), "protocol": r.get("protocol tag", ""), "role": m.group(2),
                      "domain": r["domain"], "signals": []}
            out.append(bundle)
            prov[f"ports/{bundle['bundle']}"] = line
            continue
        if bundle is not None and not r["domain"]:
            bundle["signals"].append({"name": name, "dir": r["direction"].lower(), "type": r["type"]})
            prov[f"ports/{bundle['bundle']}/{name}"] = line
            continue
        bundle = None
        if name in derived:
            continue
        dom = r["domain"]
        out.append({"name": name, "dir": r["direction"].lower(), "type": r["type"], "domain": None if dom.lower() in ASYNC_WORDS else dom})
        prov[f"ports/{name}"] = line
    return out, prov


def params(spec: Spec) -> tuple[list[dict], dict]:
    if 4 not in spec.sections or not spec.sections[4].tables:
        return [], {}
    t = _table(spec, 4, ("name", "type", "default"))
    out, prov = [], {}
    for r, line in zip(_rows(t), t.row_lines):
        p = {"name": r["name"], "type": r["type"], "default": r["default"]}
        if r.get("allowed range"):
            p["range"] = r["allowed range"]
        out.append(p)
        prov[f'params/{p["name"]}'] = line
    return out, prov


def block_top_l1(spec: Spec) -> tuple[dict, dict]:
    """(IR, provenance). provenance maps IR node → SPEC line number."""
    doms, pds, p1 = domains(spec)
    prts, p2 = ports(spec, doms)
    prms, p3 = params(spec)
    ir = {"module": spec.module, "role": "block_top", "params": prms, "domains": doms}
    if pds:
        ir["power_domains"] = pds
    ir["ports"] = prts
    return ir, {**p1, **p2, **p3}


def main(argv=None) -> int:
    from pipeline.ir.model import Module
    from pipeline.validator.checks import validate

    ap = argparse.ArgumentParser(description="SPEC tables → Block Top L1")
    ap.add_argument("spec")
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args(argv)
    ir, prov = block_top_l1(load(args.spec))
    issues = validate(Module(ir), {}, upto=3)
    Path(args.out).write_text(json.dumps(ir, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    Path(args.out).with_suffix(".provenance.json").write_text(json.dumps(prov, indent=1), encoding="utf-8")
    for i in issues:
        print(i)
    print(f"{args.out}: V1~V3 {'passed' if not issues else f'{len(issues)} issues'}")
    return 0 if not issues else 1


if __name__ == "__main__":
    sys.exit(main())
