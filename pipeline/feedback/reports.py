"""Parser of external check reports. Each tool is defined by a format file (`config/report_formats/<name>.json`).

Adding or editing a format file is enough to accept reports of a new tool, with no code change. See README.md for the format.
Results are the same `Finding` as Verify (tool, rule, file, line, message, severity), so the Classifier maps them to IR nodes with the source map.

    python3 -m pipeline.feedback.reports <format name> <report file>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pipeline.verify.run import Finding

ROOT = Path(__file__).resolve().parents[2]
FORMATS = ROOT / "config" / "report_formats"
_FIELDS = ("severity", "rule", "file", "line", "message")


class FormatError(ValueError):
    pass


def formats(root: Path = FORMATS) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(root).glob("*.json"))}


def check_format(fmt: dict) -> list[str]:
    """Format error of a format file."""
    errs = []
    if not isinstance(fmt.get("tool"), str) or not fmt["tool"]:
        errs.append("tool (tool name) is required")
    pats = fmt.get("patterns")
    if not isinstance(pats, list) or not pats:
        errs.append("at least one of patterns (list of regular expressions) is required")
        return errs
    for i, p in enumerate(pats):
        try:
            rx = re.compile(p["regex"])
        except (KeyError, TypeError, re.error) as e:
            errs.append(f"patterns[{i}].regex: {e}")
            continue
        if "message" not in rx.groupindex and "message" not in p.get("defaults", {}):
            errs.append(f"patterns[{i}]: a message group or default is required")
        extra = set(rx.groupindex) - set(_FIELDS)
        if extra:
            errs.append(f"patterns[{i}]: unknown group {sorted(extra)} (usable: {list(_FIELDS)})")
    for i, rx in enumerate(fmt.get("ignore", [])):
        try:
            re.compile(rx)
        except re.error as e:
            errs.append(f"ignore[{i}]: {e}")
    return errs


def parse(fmt: dict, text: str) -> list[Finding]:
    """Report text → list of Findings. For each line the patterns are tried in order and the first match is used.
    With continuation, lines matching that regex are appended to the message of the previous result."""
    errs = check_format(fmt)
    if errs:
        raise FormatError("; ".join(errs))
    pats = [(re.compile(p["regex"]), p.get("defaults", {})) for p in fmt["patterns"]]
    ignore = [re.compile(x) for x in fmt.get("ignore", [])]
    cont = re.compile(fmt["continuation"]) if fmt.get("continuation") else None
    sev_map = {str(k).lower(): v for k, v in fmt.get("severity_map", {}).items()}
    out: list[Finding] = []
    for ln in text.splitlines():
        if any(r.search(ln) for r in ignore):
            continue
        for rx, defaults in pats:
            m = rx.search(ln)
            if not m:
                continue
            g = {**defaults, **{k: v for k, v in m.groupdict().items() if v is not None}}
            sev = sev_map.get(str(g.get("severity", "error")).lower(), str(g.get("severity", "error")).lower())
            line = g.get("line")
            out.append(Finding(fmt["tool"], str(g.get("rule") or fmt.get("default_rule", "REPORT")), g.get("file"),
                               int(line) if line not in (None, "") else None, str(g.get("message", "")).strip(),
                               "error" if sev not in ("error", "warning", "info") else sev))
            break
        else:
            if cont and out and cont.match(ln):
                f = out[-1]
                out[-1] = Finding(f.tool, f.rule, f.file, f.line, f"{f.message} {ln.strip()}", f.severity, f.test)
    return out


def parse_named(name: str, text: str, root: Path = FORMATS) -> list[Finding]:
    fmts = formats(root)
    if name not in fmts:
        raise FormatError(f"no such format file: {name} (existing: {sorted(fmts)})")
    return parse(fmts[name], text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="parser of external check reports")
    ap.add_argument("format")
    ap.add_argument("report", type=Path)
    a = ap.parse_args(argv)
    try:
        fs = parse_named(a.format, a.report.read_text(encoding="utf-8", errors="replace"))
    except FormatError as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps([f.__dict__ for f in fs], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
