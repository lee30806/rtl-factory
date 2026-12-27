"""Make the Block Top L1 (IR) from the tables of SPEC sections 2-4. A deterministic tool.

    2. Clocks, reset, power → domains, power_domains
    3. Interfaces           → ports (a bold row `**name** (role)` starts a bundle; rows below with an empty domain cell are bundle signals)
    4. Parameters           → params

Clock and reset ports are derived from domains, so they are not put in ports. A port with domain "비동기" has domain null.

Cells of the section 2 table:
- reset port and reset polarity: with several separated by commas the first is the main reset and the rest are extra synchronous resets (`reset.extra`). Reset port "없음" means a domain without reset.
- reset sync: "비동기" present means asynchronous reset. "블록 안에서 동기화" present means `reset.synchronize`.
- relation between domains: "<domain>과 비동기" is `async_to`, "<domain>에서 N분주" is `sync_to`.
  If the clock port equals an earlier domain's, it is taken as the same clock as that domain (`sync_to`, same division ratio).
- the clock edge is fixed at rising (falling-edge domains are not used).
- combinational block (no clock): only one row with both domain and clock port cells "없음". This row is not a domain, so domains is empty.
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

ASYNC_WORDS = ("비동기", "async", "none", "-", "–", "")
NONE_WORDS = ("없음", "none", "-", "–", "")


class SpecTableError(Exception):
    pass


def _table(spec: Spec, sec: int, must: tuple[str, ...]) -> Table:
    s = spec.sections.get(sec)
    if s is None:
        raise SpecTableError(f"{sec}번 섹션이 없음")
    for t in s.tables:
        if all(c in t.header for c in must):
            return t
    raise SpecTableError(f"{sec}번 섹션에 {must} 열을 가진 표가 없음")


def _freq_mhz(text: str) -> float | None:
    m = re.search(r"([\d.]+)\s*(G|M|k)?Hz", text, re.I)
    if not m:
        return None
    scale = {"g": 1000.0, "m": 1.0, "k": 0.001, None: 1e-6}[(m.group(2) or "").lower() or None]
    return float(m.group(1)) * scale


def domains(spec: Spec) -> tuple[list[dict], list[dict], dict]:
    t = _table(spec, 2, ("도메인", "클럭 포트", "리셋 포트", "리셋 극성"))
    rows = [(r, line) for r, line in zip(t.dicts(), t.row_lines)
            if not (r["도메인"] in NONE_WORDS and r["클럭 포트"] in NONE_WORDS)]   # marker row of a combinational block
    names = [r["도메인"] for r, _ in rows]
    doms, pds, prov = [], {}, {}
    for r, line in rows:
        rports = [x.strip() for x in r["리셋 포트"].split(",")]
        actives = ["low" if "low" in x.lower() else "high" for x in r["리셋 극성"].split(",")]
        actives += actives[-1:] * (len(rports) - len(actives))   # a single polarity applies to all
        sync_col = r.get("리셋 동기", "")
        edge_col = r.get("클럭 에지", "").lower()   # optional column; rising edge if absent
        d = {"name": r["도메인"], "clock": r["클럭 포트"],
             "edge": "neg" if any(w in edge_col for w in ("하강", "neg", "fall")) else "pos",
             "reset": {"port": rports[0], "active": actives[0],
                       "async": "비동기" in sync_col or "async" in sync_col.lower()}}
        if rports[0] in NONE_WORDS:   # domain without reset
            del d["reset"]
        elif len(rports) > 1:
            d["reset"]["extra"] = [{"port": p, "active": a} for p, a in zip(rports[1:], actives[1:])]
        if "블록 안에서 동기화" in sync_col and "reset" in d:
            d["reset"]["synchronize"] = True
        f = _freq_mhz(r.get("주파수", ""))
        if f:
            d["freq_mhz"] = f
        rel = r.get("도메인 간 관계", "")
        # a Korean particle may follow directly, so search with ASCII identifier boundaries instead of \b.
        others = [n for n in names if n != d["name"] and re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", rel)]
        if others and ("비동기" in rel or "async" in rel.lower()):
            d["async_to"] = others
        m = re.search(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\s*에서\s*(\d+)\s*분주", rel)
        if m:
            d["sync_to"] = {"domain": m.group(1), "div": int(m.group(2))}
        else:
            same = next((x for x in doms if x["clock"] == d["clock"]), None)
            if same is not None:   # earlier domain with the same clock port: same clock
                d["sync_to"] = dict(same["sync_to"]) if same.get("sync_to") else {"domain": same["name"], "div": 1}
        pd = r.get("전력 도메인", "")
        if pd not in NONE_WORDS:
            d["power_domain"] = pd
            ent = {"name": pd}
            for k in ("isolation", "retention"):
                v = r.get(k, "")
                if v and v not in ("없음", "none", "-", "–"):
                    ent[k] = v
            pds[pd] = ent
        doms.append(d)
        prov[f'domains/{d["name"]}'] = line
    return doms, list(pds.values()), prov


def ports(spec: Spec, doms: list[dict]) -> tuple[list[dict], dict]:
    t = _table(spec, 3, ("포트 또는 번들", "방향", "타입", "도메인"))
    derived = {d["clock"] for d in doms} | {x["port"] for d in doms if d.get("reset") for x in [d["reset"], *d["reset"].get("extra", [])]}
    out, prov, bundle = [], {}, None
    for r, line in zip(t.dicts(), t.row_lines):
        name = r["포트 또는 번들"]
        m = re.match(r"^(\w+)\s*\((\w+)\)$", name)
        if m and not r["방향"]:
            bundle = {"bundle": m.group(1), "protocol": r.get("프로토콜 태그", ""), "role": m.group(2),
                      "domain": r["도메인"], "signals": []}
            out.append(bundle)
            prov[f"ports/{bundle['bundle']}"] = line
            continue
        if bundle is not None and not r["도메인"]:
            bundle["signals"].append({"name": name, "dir": r["방향"], "type": r["타입"]})
            prov[f"ports/{bundle['bundle']}/{name}"] = line
            continue
        bundle = None
        if name in derived:
            continue
        dom = r["도메인"]
        out.append({"name": name, "dir": r["방향"], "type": r["타입"], "domain": None if dom in ASYNC_WORDS else dom})
        prov[f"ports/{name}"] = line
    return out, prov


def params(spec: Spec) -> tuple[list[dict], dict]:
    if 4 not in spec.sections or not spec.sections[4].tables:
        return [], {}
    t = _table(spec, 4, ("이름", "타입", "기본값"))
    out, prov = [], {}
    for r, line in zip(t.dicts(), t.row_lines):
        p = {"name": r["이름"], "type": r["타입"], "default": r["기본값"]}
        if r.get("허용 범위"):
            p["range"] = r["허용 범위"]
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

    ap = argparse.ArgumentParser(description="SPEC 표 → Block Top L1")
    ap.add_argument("spec")
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args(argv)
    ir, prov = block_top_l1(load(args.spec))
    issues = validate(Module(ir), {}, upto=3)
    Path(args.out).write_text(json.dumps(ir, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    Path(args.out).with_suffix(".provenance.json").write_text(json.dumps(prov, indent=1), encoding="utf-8")
    for i in issues:
        print(i)
    print(f"{args.out}: V1~V3 {'통과' if not issues else f'{len(issues)}건'}")
    return 0 if not issues else 1


if __name__ == "__main__":
    sys.exit(main())
