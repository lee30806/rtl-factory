"""PDF SPEC → Markdown conversion. Table and heading structure is inferred from layout (font size, weight, section numbers, lines).

PDF has no structural information, so a person reviews the whole result. This tool also produces a report to help the review.
- headings: lines in text larger than the body, or bold and starting with a section number (`4.3.2`). If the PDF has an outline
  the inferred headings are compared with it and the match rate reported (the outline is used only for verification, not conversion)
- tables: tables drawn with lines are found. Tables with differing cell counts per row or many empty cells are marked for review
- figures: `Figure N` captions and page numbers. Becomes the candidate list of timing diagram conversion (waveform.py)
- pages with little text: treated as scans and marked as needing OCR (no OCR is done)
- 10-section template: template section names are looked up in headings to build a mapping. Documents not following the template have an empty mapping,
  and a person must write it

    python3 -m pipeline.spec.pdf <spec.pdf> -o <dir> [--pages 37-80]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

try:
    import pymupdf
except ImportError:  # old name
    import fitz as pymupdf

from pipeline.spec import ko_input
from pipeline.spec.parse import TEMPLATE

_NUM = re.compile(r"^(\d+(?:\.\d+){0,5})\.?\s+(\S.*)$")
_FIG = re.compile(rf"^(Figure|{ko_input.FIGURE})\s+(\d+)[.:]?\s+(.*)$")
_TAB = re.compile(rf"^(Table|{ko_input.TABLE})\s+(\d+)[.:]?\s+(.*)$")
SCANNED_CHARS = 50


def _raw_lines(page) -> list[dict]:
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if not spans:
                continue
            out.append({"text": "".join(s["text"] for s in spans).strip(), "size": max(round(s["size"], 1) for s in spans),
                        "bold": bool(all(("Bold" in s["font"]) or (s["flags"] & 16) for s in spans)),
                        "y": ln["bbox"][1], "bbox": list(ln["bbox"])})
    return out


def _lines(page, drop: set | None = None) -> list[dict]:
    """Merge per line on screen. PDFs often put the section number and title on different lines at the same height.
    drop is headers/footers repeated on each page (y, text)."""
    raw = [ln for ln in _raw_lines(page) if not drop or (round(ln["y"]), ln["text"]) not in drop]
    raw.sort(key=lambda ln: (round(ln["y"]), ln["bbox"][0]))
    out: list[dict] = []
    for ln in raw:
        prev = out[-1] if out else None
        if prev and abs(prev["y"] - ln["y"]) < 2 and prev["size"] == ln["size"] and prev["bold"] == ln["bold"]:
            prev["text"] += " " + ln["text"]
            prev["bbox"] = [min(prev["bbox"][0], ln["bbox"][0]), min(prev["bbox"][1], ln["bbox"][1]),
                            max(prev["bbox"][2], ln["bbox"][2]), max(prev["bbox"][3], ln["bbox"][3])]
        else:
            out.append(dict(ln))
    return out


def _running(doc, pages) -> set:
    """Lines with the same text at the same height on 30% or more of pages (headers, footers)."""
    c = Counter()
    for i in pages:
        for k in {(round(ln["y"]), ln["text"]) for ln in _raw_lines(doc[i])}:
            c[k] += 1
    return {k for k, n in c.items() if n >= max(3, 0.3 * len(pages))}


def _body_size(doc, pages, drop) -> float:
    c = Counter()
    for i in pages:
        for ln in _lines(doc[i], drop):
            c[ln["size"]] += len(ln["text"])
    return c.most_common(1)[0][0] if c else 10.0


def _md_table(rows: list[list]) -> str:
    rows = [[("" if c is None else str(c)).replace("\n", " ").replace("|", "\\|").strip() for c in r] for r in rows]
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


def convert(path: str | Path, pages: range | None = None) -> dict:
    doc = pymupdf.open(path)
    pages = pages or range(doc.page_count)
    drop = _running(doc, pages)
    body = _body_size(doc, pages, drop)
    md: list[str] = []
    headings, tables, figures, scanned, ragged = [], [], [], [], []
    for i in pages:
        page = doc[i]
        # also drop line numbers in the margin (lines with only digits smaller than the body)
        lines = [ln for ln in _lines(page, drop) if not (ln["text"].isdigit() and ln["size"] < body)]
        if sum(len(ln["text"]) for ln in lines) < SCANNED_CHARS:
            scanned.append(i + 1)
        try:
            found = page.find_tables().tables
        except Exception:
            found = []
        tboxes = [t.bbox for t in found]

        def in_table(bb):
            return any(b[0] - 1 <= bb[0] and bb[2] <= b[2] + 1 and b[1] - 1 <= bb[1] and bb[3] <= b[3] + 1 for b in tboxes)

        emitted = set()
        para: list[str] = []
        for ln in lines:
            if in_table(ln["bbox"]):
                idx = next(k for k, b in enumerate(tboxes) if b[1] - 1 <= ln["bbox"][1] <= b[3] + 1)
                if idx not in emitted:
                    if para:
                        md.append(" ".join(para))
                        para = []
                    rows = found[idx].extract()
                    widths = {sum(1 for c in r if c not in (None, "")) for r in rows}
                    tables.append({"page": i + 1, "rows": len(rows), "cols": max(len(r) for r in rows) if rows else 0})
                    if len(widths) > 2 or any(all(c in (None, "") for c in r) for r in rows):
                        ragged.append({"page": i + 1, "table": len(tables), "reason": "rows have different numbers of filled cells or there is an empty row"})
                    md.append(_md_table(rows) if rows else "")
                    emitted.add(idx)
                continue
            m = _NUM.match(ln["text"])
            if m and (ln["size"] > body + 0.5 or ln["bold"]) and len(ln["text"]) < 120:
                if para:
                    md.append(" ".join(para))
                    para = []
                level = min(m.group(1).count(".") + 2, 6)
                headings.append({"page": i + 1, "number": m.group(1), "title": m.group(2), "level": level})
                md.append("#" * level + " " + ln["text"])
                continue
            f = _FIG.match(ln["text"])
            if f and ln["bold"]:
                figures.append({"page": i + 1, "number": int(f.group(2)), "caption": f.group(3), "bbox": ln["bbox"]})
            para.append(ln["text"])
        if para:
            md.append(" ".join(para))
    report = {"pdf": str(path), "pages": [pages[0] + 1, pages[-1] + 1], "body_font": body,
              "headings": len(headings), "tables": len(tables), "figures": len(figures),
              "scanned_pages": scanned, "ragged_tables": ragged}
    toc = [t for t in doc.get_toc() if pages[0] + 1 <= t[2] <= pages[-1] + 1]
    if toc:
        def norm(t):  # treat "1. Title" and "1 Title" as the same
            return re.sub(r"^(\d+(?:\.\d+)*)\.?\s+", r"\1 ", re.sub(r"\s+", " ", t).strip())

        found_titles = {norm(h["number"] + " " + h["title"]) for h in headings}
        toc_titles = [norm(t[1]) for t in toc if _NUM.match(t[1])]
        missed = [t for t in toc_titles if t not in found_titles]
        report["toc_check"] = {"toc_numbered": len(toc_titles), "matched": len(toc_titles) - len(missed),
                               "ratio": round(1 - len(missed) / len(toc_titles), 3) if toc_titles else None,
                               "missed": missed[:30]}
    sec_map = {}
    for n, name in TEMPLATE.items():
        h = next((h for h in headings if name in h["title"]), None)
        sec_map[n] = f'{h["number"]} {h["title"]} (p.{h["page"]})' if h else None
    report["template_map"] = sec_map
    report["template_matched"] = sum(v is not None for v in sec_map.values())
    return {"markdown": "\n\n".join(md) + "\n", "headings": headings, "tables": tables, "figures": figures, "report": report}


def review_markdown(r: dict) -> str:
    rep = r["report"]
    out = [f"# PDF conversion review: {Path(rep['pdf']).name}", "", "A human reviews the whole conversion result. Below are the places to look at first.", "",
           f"- pages: {rep['pages'][0]}\\~{rep['pages'][1]}, body font size {rep['body_font']}",
           f"- estimated {rep['headings']} headings, {rep['tables']} tables, {rep['figures']} figure captions"]
    if "toc_check" in rep:
        t = rep["toc_check"]
        out.append(f"- against the PDF table of contents: {t['matched']} of {t['toc_numbered']} numbered entries found as headings ({t['ratio']})")
    out.append(f"- match with the 10-section template: {rep['template_matched']}/10" + (" (the document does not follow the template. A human writes the mapping)" if rep["template_matched"] < 10 else ""))
    out.append(f"- pages with almost no text (blank or scanned; OCR needed if scanned): {rep['scanned_pages'] or 'none'}")
    if rep["ragged_tables"]:
        out += ["", "## Irregular tables", "", "| page | table number | reason |", "| --- | --- | --- |"]
        out += [f"| {x['page']} | {x['table']} | {x['reason']} |" for x in rep["ragged_tables"]]
    if rep.get("toc_check", {}).get("missed"):
        out += ["", "## Entries in the table of contents not found as headings", ""] + [f"- {m}" for m in rep["toc_check"]["missed"]]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PDF SPEC → Markdown")
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--pages", help="e.g. 37-80 (from 1)")
    args = ap.parse_args(argv)
    pages = None
    if args.pages:
        a, b = (int(x) for x in args.pages.split("-"))
        pages = range(a - 1, b)
    r = convert(args.pdf, pages)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(args.pdf).stem
    (out / f"{stem}.md").write_text(r["markdown"], encoding="utf-8")
    (out / f"{stem}.figures.json").write_text(json.dumps(r["figures"], ensure_ascii=False, indent=1), encoding="utf-8")
    (out / f"{stem}.review.json").write_text(json.dumps(r["report"], ensure_ascii=False, indent=1), encoding="utf-8")
    (out / f"{stem}.review.md").write_text(review_markdown(r), encoding="utf-8")
    print(review_markdown(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
