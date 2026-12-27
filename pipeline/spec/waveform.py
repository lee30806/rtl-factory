"""Timing diagram → WaveJSON. A coding agent using a vision model converts and a person cross-checks.

- Figures: cut the figure area above the `Figure N` caption from the PDF page into PNG (Word uses the original figure file)
- Conversion: put the figure and TASK.md in the work directory, run a coding agent headless and receive `out/wave.json`
- Cache: the key is the hash of the figure bytes and the model. An unchanged figure is not converted again
- Cross-check: redraw the conversion result (`wavejson.render`) and make a review page next to the original (a person checks everything)
- Tags: the author attaches per figure normative/example, description, requirement ID (normative) or scenario ID (example).
  Since the PDF original cannot be edited they go into a per-figure annotation file (JSON). Normative without a requirement in section 6 is an error

    python3 -m pipeline.spec.waveform <spec.pdf> --figures 14,16 --agents <agents.json> --agent <name> -o <dir>
        [--spec spec.md --annotations figures.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

from pipeline.agents.runner import AgentConfig, load_agents, run_agent
from pipeline.spec.issues import SpecIssue
from pipeline.spec.wavejson import expand, flatten, parse_wavejson, render

TASK_VERSION = "1"
TASK = """\
# Task: convert a timing diagram to WaveJSON

`{image}` is a timing diagram from a digital circuit specification. Look at the figure, convert it to WaveDrom WaveJSON, and write it to `out/wave.json`.

## Rules
- The file content is a single JSON object of the form {{"signal": [...]}}.
- Write signal names exactly as written in the figure.
- One character of a wave string is one clock cycle (or one interval of the figure if there is no clock). Make the wave length of every signal the same.
- Use p (starts with a rising edge) and '.' for clocks, 0 and 1 for 0/1 levels, '=' with data labels for buses whose value changes, x for unknown values, and z for high impedance or released lines.
- Use '.' when the same value as before continues.
- Do not invent parts that cannot be read from the figure; leave them as x.
- Do not create or modify files other than `out/wave.json`.
"""


def image_key(image: Path, cfg: AgentConfig) -> str:
    h = hashlib.sha256(image.read_bytes())
    h.update(f"|{cfg.runtime}|{cfg.model}|{TASK_VERSION}".encode())
    return h.hexdigest()[:20]


def lint_wavejson(wj: dict) -> list[str]:
    """Format check: signal list, names, same length."""
    sigs = list(flatten(wj).values())
    if not sigs:
        return ["there is no signal"]
    out = []
    lens = {s.get("name", "?"): len(expand(s)) for s in sigs}
    if len(set(lens.values())) > 1:
        out.append(f"cycle counts differ between signals: {lens}")
    if any(not s.get("name") for s in sigs):
        out.append("there is a signal without a name")
    return out


def convert(image: Path, cfg: AgentConfig, cache: Path) -> dict:
    """Convert one figure. If cached, the agent is not called."""
    cache.mkdir(parents=True, exist_ok=True)
    key = image_key(image, cfg)
    hit = cache / f"{key}.json"
    if hit.exists():
        return {**json.loads(hit.read_text(encoding="utf-8")), "cached": True}
    work = cache / "work" / key
    if work.exists():
        shutil.rmtree(work)
    (work / "out").mkdir(parents=True)
    shutil.copy(image, work / image.name)
    run = run_agent(cfg, work, TASK.format(image=image.name), extra={"image": image.name})
    res = {"key": key, "image": str(image), "agent": cfg.name, "model": cfg.model, "duration_s": round(run.duration_s, 1),
           "exit_ok": run.exit_ok, "wavejson": None, "issues": []}
    out = work / "out" / "wave.json"
    if not out.exists():
        res["issues"].append("no result file out/wave.json")
    else:
        try:
            res["wavejson"] = parse_wavejson(out.read_text(encoding="utf-8"))
            res["issues"] += lint_wavejson(res["wavejson"])
        except Exception as e:
            res["issues"].append(f"cannot read the WaveJSON: {e}")
    if res["wavejson"] and not res["issues"]:
        render(res["wavejson"], cache / f"{key}.png")
        res["render"] = str(cache / f"{key}.png")
        hit.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")  # cache only successes
    return {**res, "cached": False}


def extract_figure(pdf: Path, page_no: int, caption_y: float, out_png: Path, zoom: float = 2.0) -> Path:
    """Cut the figure area directly above the caption into PNG. Collects shapes attached upward from the caption and the text inside them."""
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf

    page = pymupdf.open(pdf)[page_no - 1]
    rects = [d["rect"] for d in page.get_drawings() if d["rect"].y1 <= caption_y + 2 and d["rect"].height < 500]
    rects += [pymupdf.Rect(r) for img in page.get_images() for r in page.get_image_rects(img[0]) if r.y1 <= caption_y + 2]
    if not rects:
        raise ValueError(f"no figure above the caption on page {page_no}")
    # figures are mostly lines with zero width or height. Rect union (|) ignores zero-area rectangles, so merge by coordinates directly.
    rects.sort(key=lambda r: -r.y1)
    x0, y0, x1, y1 = rects[0].x0, rects[0].y0, rects[0].x1, rects[0].y1
    for r in rects[1:]:  # only those continuing upward within 30pt
        if r.y1 >= y0 - 30:
            x0, y0, x1, y1 = min(x0, r.x0), min(y0, r.y0), max(x1, r.x1), max(y1, r.y1)
    for b in page.get_text("dict")["blocks"]:  # signal names inside the figure, etc.
        bx0, by0, bx1, by1 = b["bbox"]
        if by0 >= y0 - 5 and by1 <= caption_y and bx1 >= x0 - 80 and bx0 <= x1:
            x0, y0, x1, y1 = min(x0, bx0), min(y0, by0), max(x1, bx1), max(y1, by1)
    box = pymupdf.Rect(x0, y0, x1, y1)
    box = (box + (-6, -6, 6, 6)) & page.rect
    page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=box).save(out_png)
    return out_png


def check_annotations(spec, annotations: list[dict], fname: str = "figures.json") -> list[SpecIssue]:
    """Normative figures must be linked to section 6 requirements and example figures to section 8 scenarios."""
    reqs = {r.id: r for r in spec.requirements}
    scs = {s["id"] for s in spec.scenarios}
    out = []
    for a in annotations:
        w = f"{fname}:Figure {a.get('figure')}"
        tag = a.get("tag")
        if tag not in ("normative", "example"):
            out.append(SpecIssue("WAVE_TAG", "error", w, f"the tag must be normative or example: {tag!r}"))
        if not a.get("description"):
            out.append(SpecIssue("WAVE_DESC", "error", w, "no description (which part is required and which is one example)"))
        if tag == "normative":
            ids = a.get("reqs", [])
            if not ids:
                out.append(SpecIssue("WAVE_REQ", "error", w, "a normative figure has no linked requirement"))
            for rid in ids:
                r = reqs.get(rid)
                if r is None:
                    out.append(SpecIssue("WAVE_REQ", "error", w, f"no such requirement {rid}"))
                elif r.section != 6:
                    out.append(SpecIssue("WAVE_REQ", "warning", w, f"{rid} is not a requirement of section 6 (Timing and performance)"))
        if tag == "example" and a.get("scenario") not in scs:
            out.append(SpecIssue("WAVE_SCENARIO", "warning", w, f"example figure is not included in a section 8 scenario: {a.get('scenario')!r}"))
    return out


def review_page(items: list[dict], out: Path) -> Path:
    """Review page with original and redrawn figures side by side (Markdown)."""
    lines = ["# Timing diagram conversion review", "", "Compare the original (left) with a redrawing of the converted result (right). A human checks every figure.", ""]
    for it in items:
        lines += [f"## Figure {it['figure']}: {it.get('caption', '')}", "",
                  f"- page {it.get('page')}, agent {it['agent']} ({it['model']}), {it['duration_s']}s, cache {'used' if it.get('cached') else 'not used'}"]
        if it.get("annotation"):
            a = it["annotation"]
            lines.append(f"- tag {a.get('tag')}, requirements {a.get('reqs', [])}, scenario {a.get('scenario')}: {a.get('description')}")
        for i in it.get("issues", []):
            lines.append(f"- **problem:** {i}")
        lines += ["", "| original | converted |", "| --- | --- |",
                  f"| ![]({Path(it['image']).name}) | " + (f"![]({Path(it['render']).name}) |" if it.get("render") else "(none) |"), ""]
        if it.get("wavejson"):
            lines += ["```json", json.dumps(it["wavejson"], ensure_ascii=False), "```", ""]
    p = out / "waveform_review.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def main(argv=None) -> int:
    from pipeline.spec.pdf import convert as pdf_convert

    ap = argparse.ArgumentParser(description="timing diagram → WaveJSON (coding agent)")
    ap.add_argument("pdf")
    ap.add_argument("--figures", required=True, help="list of figure numbers. e.g. 14,16")
    ap.add_argument("--pages", help="page range in which to find figures (e.g. 80-100)")
    ap.add_argument("--agents", required=True)
    ap.add_argument("--agent", required=True)
    ap.add_argument("--spec")
    ap.add_argument("--annotations")
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args(argv)
    cfg = next(a for a in load_agents(args.agents) if a.name == args.agent)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pages = None
    if args.pages:
        a, b = (int(x) for x in args.pages.split("-"))
        pages = range(a - 1, b)
    figs = {f["number"]: f for f in pdf_convert(args.pdf, pages)["figures"]}
    anns = {a["figure"]: a for a in json.loads(Path(args.annotations).read_text())} if args.annotations else {}
    items = []
    for n in (int(x) for x in args.figures.split(",")):
        f = figs[n]
        png = extract_figure(Path(args.pdf), f["page"], f["bbox"][1], out / f"figure_{n}.png")
        r = convert(png, cfg, out / "cache")
        if r.get("render"):
            shutil.copy(r["render"], out / f"figure_{n}.wave.png")
            r["render"] = str(out / f"figure_{n}.wave.png")
        items.append({**r, "figure": n, "caption": f["caption"], "page": f["page"], "image": str(png), "annotation": anns.get(n)})
        took = "cache used" if r["cached"] else f'{r["duration_s"]}s'
        print(f"Figure {n}: {took}, problems {r['issues'] or 'none'}")
    issues = []
    if args.spec and anns:
        from pipeline.spec.parse import load

        issues = check_annotations(load(args.spec), list(anns.values()), Path(args.annotations).name)
    (out / "waveform.json").write_text(json.dumps({"items": items, "issues": [i.to_dict() for i in issues]},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
    print(review_page(items, out))
    return 0 if all(not it["issues"] for it in items) and not any(i.severity == "error" for i in issues) else 1


if __name__ == "__main__":
    sys.exit(main())
