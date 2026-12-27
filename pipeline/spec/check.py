"""Tool checks of the SPEC check gate. Results are collected as review items (review).

Checks
- the 10 required sections with titles and order
- parsing of the section 2-4 tables and Validator V1~V3 of the Block Top L1 made from them
- requirements: duplicate IDs, obligation level marks (required/recommended/allowed/Undefined), existence of cited IDs, one behavior per sentence (warning)
- ports: for every output port there is a requirement covering it (error); input ports are referenced by requirements (warning)
- whether bundle protocol tags are in the standard list (warning)
- signal references: a port whose name is an English word is referenced only as `name` in backticks or as name=value / name[bits]
- example scenarios: at least one normal and one corner, each scenario with a table of inputs and expected outputs
- reset sentences (warning): sentences in a synchronous reset domain demanding the very cycle the reset is applied, like "while reset is 1 / in that cycle the output is ~"
  (P8 CRC-E01, P8a COBS-E01·AFIFO-E02: a registered output changes only in the cycle after it sees reset). There are two or more reset domains (different
  clocks) and no usage condition sentence applying all resets together (P11 axis_async_fifo: one-sided reset behavior varies with the two clock phases)
- domains without reset (error): sentences fixing initial values of that domain's outputs (RTLLM right_shifter: IR has no initial, so it cannot be satisfied).
  Simulation models do not use IR, so they are excepted
- implementation kind (error): a block without input ports states `Implementation kind: synthesis` or `Implementation kind: simulation model` in section 9.
  Without inputs a synthesized circuit can only produce constants, so time-varying outputs mean a simulation model
- if a register map is given, register checks and comparison with the SPEC (`regmap.py`)
Raised as review items: undefined behavior (`Undefined:` in section 7), open questions (section 10), warnings of the above checks,
and questions of the LLM check (`--llm`, llm_check.py)

    python3 -m pipeline.spec.check <spec.md> [--regmap registers.csv] [--array DCT=DAT_DEPTH] -o <dir>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pipeline.spec.issues import SpecIssue, errors
from pipeline.spec.parse import REVIEW_ALARM, TEMPLATE, Spec, load, mentions

PROTOCOLS = {"valid_ready"}   # temporary standard (experiments/p0/substitutes.md). Change when the in-house list is received
LEVELS = {"required", "recommended", "allowed", "undefined"}
KIND_RE = re.compile(r"^\s*-\s*implementation kind:\s*(synthesis|simulation model)\s*$", re.I)
INIT_WORDS = re.compile(r"\binitially\b|\binitial(?:ization)?\s+(?:value|state|time)s?\b|\b(?:simulation start|start of (?:the )?simulation)\b"
                        r"|\bpower[- ]?(?:on|up)\b", re.I)


def check_sections(spec: Spec) -> list[SpecIssue]:
    out, f = [], _name(spec)
    for n, title in TEMPLATE.items():
        s = spec.sections.get(n)
        if s is None:
            out.append(SpecIssue("SEC_MISSING", "error", f, f"section {n} '{title}' is missing"))
        elif s.title.lower() != title.lower():
            out.append(SpecIssue("SEC_TITLE", "warning", f"{f}:{s.line}", f"title of section {n} differs from the template: '{s.title}' (template: '{title}')"))
    lines = [spec.sections[n].line for n in sorted(spec.sections)]
    if lines != sorted(lines):
        out.append(SpecIssue("SEC_ORDER", "error", f, "sections are not in number order"))
    return out


def _name(spec: Spec) -> str:
    return spec.path.name if spec.path else "spec"


def check_l1(spec: Spec) -> tuple[dict | None, list[SpecIssue]]:
    from pipeline.ir.model import Module
    from pipeline.spec.l1 import SpecTableError, block_top_l1
    from pipeline.validator.checks import validate

    f = _name(spec)
    try:
        ir, prov = block_top_l1(spec)
    except (SpecTableError, KeyError) as e:
        return None, [SpecIssue("TABLE_PARSE", "error", f, f"cannot build L1 from the tables of sections 2-4: {e}")]
    out = []
    for i in validate(Module(ir), {}, upto=3):
        if "must be handled by one tristate block" in i.message:
            continue   # L1 of the SPEC tables has no blocks. The tristate handling inout is placed by the Architect and Author (2026-10-22 od_top)
        line = prov.get(i.node) or prov.get(i.node.rsplit("/", 1)[0])
        out.append(SpecIssue(f"L1_{i.stage}", "error", f"{f}:{line}" if line else i.node, i.message))
    for p in ir["ports"]:
        if "bundle" in p and p["protocol"] not in PROTOCOLS:
            out.append(SpecIssue("PROTOCOL_TAG", "warning", f'{f}:{prov.get("ports/" + p["bundle"])}',
                                 f'protocol tag {p["protocol"]!r} of bundle {p["bundle"]} is not in the standard list ({sorted(PROTOCOLS)}). '
                                 "No harness or protocol checker can be built"))
    return ir, out


def check_requirements(spec: Spec) -> list[SpecIssue]:
    out, f = [], _name(spec)
    ids = [r.id for r in spec.requirements]
    for rid in sorted({i for i in ids if ids.count(i) > 1}):
        lines = [str(r.line) for r in spec.requirements if r.id == rid]
        out.append(SpecIssue("REQ_DUP", "error", f"{f}:{lines[0]}", f"requirement ID {rid} appears more than once (lines {', '.join(lines)})"))
    known = set(ids)
    for r in spec.requirements:
        w = f"{f}:{r.line}"
        if r.section in (5, 6, 7) and r.level not in LEVELS:
            out.append(SpecIssue("REQ_LEVEL", "error", w, f"{r.id} has no obligation level (required), (recommended), (allowed) or `Undefined:` mark"))
        for ref in r.refs:
            if ref not in known:
                out.append(SpecIssue("REQ_REF", "error", w, f"{r.id} cites requirement {ref}, which does not exist"))
        body = re.sub(r"`[^`]*`", "X", r.text)   # dots inside code spans are not sentence ends
        body = re.sub(r"\([^)]*\)|\[[^\]]*\]|\b(?:e\.g|i\.e|etc|vs)\.", "", body)
        if len(re.findall(r"[.!?](?=\s|$)", body)) > 1:
            out.append(SpecIssue("REQ_MULTI", "warning", w, f"{r.id} has more than one sentence. Write one behavior per sentence"))
    return out


def check_ports(spec: Spec, ir: dict | None) -> list[SpecIssue]:
    if ir is None:
        return []
    from pipeline.spec.l1 import ports as port_rows

    f = _name(spec)
    _, prov = port_rows(spec, ir["domains"])
    text = "\n".join(r.text for r in spec.requirements if r.section in (5, 6, 7))
    # cells of decode tables (| condition | output |) under a requirement line are part of that requirement too
    text += "\n" + "\n".join(" ".join(t.header + [c for row in t.rows for c in row])
                             for n in (5, 6, 7) if n in spec.sections for t in spec.sections[n].tables)
    cells = {c.strip("`") for n in (5, 6, 7) if n in spec.sections for t in spec.sections[n].tables for row in [t.header, *t.rows] for c in row}
    out = []
    for p in ir["ports"]:
        sigs = p["signals"] if "bundle" in p else [p]
        for s in sigs:
            if mentions(s["name"]).search(text) or s["name"] in cells:
                continue
            node = f'ports/{p["bundle"]}/{s["name"]}' if "bundle" in p else f'ports/{s["name"]}'
            w = f"{f}:{prov.get(node)}"
            if s["dir"] == "output":
                out.append(SpecIssue("OUTPUT_NO_BEHAVIOR", "error", w, f"no requirement defines the behavior of output {s['name']} (sections 5-7 never refer to it; write it as `{s['name']}`)"))
            else:
                out.append(SpecIssue("PORT_UNREFERENCED", "warning", w, f"no requirement refers to input {s['name']} (write it as `{s['name']}`)"))
    return out


def check_scenarios(spec: Spec) -> list[SpecIssue]:
    f = _name(spec)
    out = []
    kinds = {s["kind"] for s in spec.scenarios}
    for k in ("normal", "corner"):
        if k not in kinds:
            out.append(SpecIssue("SCENARIO_MISSING", "error", f, f"no {k} example scenario (each Block Top needs at least one normal and one corner)"))
    for s in spec.scenarios:
        t = s["table"]
        if t is None or not any("input" in h.lower() for h in t.header) or not any("expected" in h.lower() for h in t.header) or not t.rows:
            out.append(SpecIssue("SCENARIO_TABLE", "error", f"{f}:{s['line']}", f"{s['id']} has no table with an input column and an expected output column"))
    return out


def impl_kind(spec: Spec) -> str | None:
    """The implementation kind line of section 9."""
    sec = spec.sections.get(9)
    return next((m.group(1).lower() for _, ln in (sec.lines if sec else []) if (m := KIND_RE.match(ln))), None)


def is_sim_model(spec: Spec) -> bool:
    return impl_kind(spec) == "simulation model"


def check_impl_kind(spec: Spec, ir: dict | None) -> list[SpecIssue]:
    if ir is None or impl_kind(spec) or ir["domains"]:   # clocks and resets are in domains, not in the port list
        return []
    if any(s["dir"] == "input" for p in ir["ports"] for s in (p["signals"] if "bundle" in p else [p])):
        return []
    return [SpecIssue("NO_INPUT_KIND", "error", _name(spec),
                      "block without input ports. State `- Implementation kind: simulation model` (outputs that change over time) or "
                      "`- Implementation kind: synthesis` (constant outputs) in section 9")]


_RST_ADJ = r"(?:[\s,]+(?:active[- ](?:low|high)|global|system|hard))*[\s,]+"
_SYNC = rf"(?:\bsynchronous(?:ly)?{_RST_ADJ}reset\b|\breset\s+synchronously\b)"
_ASYNC = rf"(?:\basynchronous(?:ly)?{_RST_ADJ}reset\b|\breset\s+asynchronously\b)"
_SYNC_RST, _ASYNC_RST = re.compile(_SYNC, re.I), re.compile(_ASYNC, re.I)


def _forbidding(rst: str) -> re.Pattern:
    """A prohibition of that reset style itself ("must not change while the asynchronous reset is active" is not one)."""
    before = r"(?:\b(?:do not|don't|must not|shall not|may not|never|cannot)\s+(?:use|implement|have|add|employ|make)|\b(?:prohibit|forbid)\w*)\b"
    after = r"\b(?:forbidden|prohibited|not (?:allowed|permitted|used))\b"
    return re.compile(rf"{before}[^.;\n]{{0,30}}?{rst}|{rst}[^.;,\n]{{0,20}}?{after}", re.I)


_SYNC_FORBID, _ASYNC_FORBID = _forbidding(_SYNC), _forbidding(_ASYNC)
_REQUIRE = re.compile(r"\b(?:implement\w*|uses?|is|are|must be|shall be|operates?)\b", re.I)


def _names(port: str, text: str) -> bool:
    if port.lower() == "reset":   # the bare word is also the English noun
        return bool(mentions(port).search(text))
    return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(port)}(?![A-Za-z0-9_])", text))


def _reset_sync_conflicts(spec: Spec, rdoms: list[dict], inputs: list[str], f: str) -> list[SpecIssue]:
    """Error if the synchronous/asynchronous reset of the section 2 table (L1) contradicts the sentences of sections 5-9. The Architect follows the table and Repair section 9, and they collide
    (ChipVerilog register_file: the table says asynchronous, section 9 says "implement as synchronous reset, asynchronous reset forbidden")."""
    out = []
    lines: list[tuple[int, str, bool]] = []   # (line, text, under a prohibition item)
    for n in (5, 6, 7, 8, 9):
        forbid_ctx, comment = False, False
        for ln, text in getattr(spec.sections.get(n), "lines", []):
            if comment or "<!--" in text:   # template guidance is not a statement about this design
                comment = "-->" not in text
                continue
            if text.lstrip().startswith("#"):
                forbid_ctx = bool(re.search(r"prohibit|forbidden", text, re.I))
                continue
            lines.append((ln, text, forbid_ctx))
    for d in rdoms:
        is_async, port = bool(d["reset"].get("async")), d["reset"]["port"]
        other = [n for n in inputs if n != port and re.search(r"rst|reset", n, re.I)]
        for ln, text, forbid_ctx in lines:
            if any(_names(n, text) for n in other) and not _names(port, text):
                continue   # the sentence is about another reset input (a soft or synchronous one), not this domain's reset
            no_sync = bool((forbid_ctx and _SYNC_RST.search(text)) or _SYNC_FORBID.search(text))
            no_async = bool((forbid_ctx and _ASYNC_RST.search(text)) or _ASYNC_FORBID.search(text))
            wants_sync = bool(_SYNC_RST.search(text) and not forbid_ctx and not no_sync and _REQUIRE.search(text))
            wants_async = bool(_ASYNC_RST.search(text) and not forbid_ctx and not no_async and _REQUIRE.search(text))
            if is_async and (no_async or wants_sync):
                out.append(SpecIssue("RESET_SYNC_CONFLICT", "error", f"{f}:{ln}",
                                     f"the section 2 table makes {port} an asynchronous reset, but this sentence requires a synchronous reset or prohibits an "
                                     "asynchronous one. Make the section 2 table (L1) and the sentence agree"))
                break
            if not is_async and (no_sync or wants_async):
                out.append(SpecIssue("RESET_SYNC_CONFLICT", "error", f"{f}:{ln}",
                                     f"the section 2 table makes {port} a synchronous reset, but this sentence requires an asynchronous reset or prohibits a "
                                     "synchronous one. Make the section 2 table (L1) and the sentence agree"))
                break
    return out


_NEXT_CYCLE = re.compile(r"\b(?:next|following)\s+(?:rising\s+|falling\s+)?(?:clock\s+)?(?:cycle|clock|edge)\b|\b(?:cycle|clock|edge) after\b", re.I)


def check_resets(spec: Spec, ir: dict | None) -> list[SpecIssue]:
    if ir is None:
        return []
    f, out = _name(spec), []
    reqs = [r for r in spec.requirements if r.section in (5, 6, 7) and r.level != "undefined"]
    rdoms = [d for d in ir["domains"] if d.get("reset")]
    for d in rdoms:
        rs = d["reset"]
        if rs.get("async"):
            continue
        port, act = rs["port"], "0" if rs["active"] == "low" else "1"
        level = "low" if rs["active"] == "low" else "high"
        same = re.compile(rf"\b(?:while|when(?:ever)?|during|in (?:every|any|each|the|a) cycle (?:where|in which|when))\s+`?{re.escape(port)}`?"
                          rf"\s*(?:(?:=|is)\s*(?:1'b)?{act}(?![\w'])|is\s+(?:{level}|asserted|active)\b)", re.I)
        for r in reqs:
            if same.search(r.text) and not _NEXT_CYCLE.search(r.text):
                out.append(SpecIssue("RESET_SAME_CYCLE", "warning", f"{f}:{r.line}",
                                     f"{r.id}: fixes the output in the very cycle synchronous reset ({port}) is applied. A registered output changes only "
                                     f"from the cycle after it sees reset, so write it as \"from the cycle after {port}={act} is seen\""))
    # sentences demanding initial values for outputs of domains without reset: IR has no initial and the simulator randomizes initial values,
    # so no RTL can satisfy them (RTLLM right_shifter, square_wave)
    norst = {d["name"] for d in ir["domains"] if not d.get("reset")}
    outs = [s["name"] for p in ir["ports"] for s in (p["signals"] if "bundle" in p else [p])
            if s["dir"] == "output" and (s.get("domain") or p.get("domain")) in norst]
    for r in [] if is_sim_model(spec) else reqs:
        if INIT_WORDS.search(r.text) and (hit := [o for o in outs if mentions(o).search(r.text)]):
            out.append(SpecIssue("INIT_NO_RESET", "error", f"{f}:{r.line}",
                                 f"{r.id}: fixes an initial value for output ({', '.join(hit)}) of a domain without reset. An initial value cannot be guaranteed "
                                 "without reset (no initial statements), so add a reset or write the output before its first value as `Undefined:`"))
    inputs = [s["name"] for p in ir["ports"] for s in (p["signals"] if "bundle" in p else [p]) if s["dir"] == "input"]
    out += _reset_sync_conflicts(spec, rdoms, inputs, f)
    clocks = {d["clock"] for d in rdoms}
    ports = sorted({d["reset"]["port"] for d in rdoms})
    if len(clocks) > 1 and len(ports) > 1 and not any(
            re.search(r"\btogether\b", r.text, re.I) and all(mentions(p).search(r.text) for p in ports) for r in reqs):
        out.append(SpecIssue("MULTI_RESET_USAGE", "warning", f,
                             f"reset domains span {len(clocks)} clocks but no usage-condition sentence applies resets {', '.join(ports)} together. "
                             "Write \"all resets are asserted together for at least N cycles of the slowest clock\" and that resetting only one side is undefined"))
    return out


def review_items(spec: Spec) -> list[SpecIssue]:
    """Items a person should see at final approval: undefined behavior and open questions."""
    f = _name(spec)
    out = [SpecIssue("UNDEFINED", "info", f"{f}:{r.line}", f"{r.id} undefined: {r.text}") for r in spec.requirements if r.level == "undefined"]
    out += [SpecIssue("SPEC_REVIEW" if REVIEW_ALARM.lower() in q["text"].lower() else "OPEN_QUESTION", "question", f"{f}:{q['line']}", f"{q['id']} {q['text']}", "open_question") for q in spec.questions]
    return out


def run(spec: Spec, regmap: Path | None = None, array_depth: dict[str, str] | None = None,
        llm_review: list[dict] | None = None) -> dict:
    """llm_review: questions from llm_check.py (added to the review items as is)."""
    issues = check_sections(spec)
    ir, l1 = check_l1(spec)
    issues += l1 + check_requirements(spec) + check_ports(spec, ir) + check_scenarios(spec) + check_resets(spec, ir) + check_impl_kind(spec, ir)
    if regmap:
        from pipeline.spec import regmap as rm

        fields, ri = rm.parse(regmap)
        params = {p["name"]: int(p["default"]) for p in (ir or {}).get("params", []) if str(p["default"]).isdigit()}
        addr_bits = None
        for p in (ir or {}).get("ports", []):
            for s in p.get("signals", []):
                m = re.search(r"\[(\d+):0\]", s["type"])
                if p.get("protocol") == "apb" and s["name"].endswith("addr") and m:
                    addr_bits = int(m.group(1)) + 1
        issues += ri + rm.check(fields, params, array_depth, addr_bits, Path(regmap).name) + rm.cross_check(spec, fields)
    items = review_items(spec)
    return {"spec": str(spec.path) if spec.path else None, "module": spec.module,
            "requirements": len(spec.requirements), "gate": "pass" if not errors(issues) else "fail",
            "issues": [i.to_dict() for i in issues],
            "review": [i.to_dict() for i in items + [x for x in issues if x.severity == "warning"]] + list(llm_review or []),
            "l1": ir}


def _esc(text: str) -> str:
    return text.replace("|", "\\|").replace("~", "\\~")


def to_markdown(res: dict) -> str:
    lines = [f"# SPEC check: {res['module']}", "", f"- Gate: **{res['gate']}**",
             f"- Requirements: {res['requirements']}",
             f"- Errors {sum(i['severity'] == 'error' for i in res['issues'])}, warnings {sum(i['severity'] == 'warning' for i in res['issues'])}",
             "", "## Errors and warnings", "", "| Severity | Code | Location | Message |", "| --- | --- | --- | --- |"]
    for i in res["issues"]:
        lines.append(f"| {i['severity']} | {i['code']} | {i['where']} | {_esc(i['message'])} |")
    lines += ["", "## Review items (check at final approval)", "", "| Source | Code | Location | Message |", "| --- | --- | --- | --- |"]
    for i in res["review"]:
        lines.append(f"| {i['source']} | {i['code']} | {i['where']} | {_esc(i['message'])} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SPEC tool check")
    ap.add_argument("spec")
    ap.add_argument("--regmap")
    ap.add_argument("--array", action="append", default=[])
    ap.add_argument("--llm", help="llm_review.json of llm_check.py (adds its questions to the review items)")
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args(argv)
    llm = json.loads(Path(args.llm).read_text(encoding="utf-8"))["review"] if args.llm else None
    res = run(load(args.spec), Path(args.regmap) if args.regmap else None, dict(a.split("=", 1) for a in args.array), llm)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "review.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "review.md").write_text(to_markdown(res), encoding="utf-8")
    if res["l1"]:
        (out / f"{res['module']}.ir.json").write_text(json.dumps(res["l1"], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"gate {res['gate']}: errors {sum(i['severity'] == 'error' for i in res['issues'])}, "
          f"warnings {sum(i['severity'] == 'warning' for i in res['issues'])}, review items {len(res['review'])} → {out}/review.md")
    return 0 if res["gate"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
