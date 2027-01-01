"""B4: CVDP adapter and grading (BENCHMARK_PLAN B4). Only the spec-to-RTL categories `cid003` (Spec-to-RTL) and `cid005` (module reuse) are used.

The input is the public NVIDIA CVDP JSONL originals (`build/datasets/CVDP_raw/cvdp_v1.0.3_*code_generation*.jsonl`). There are two formats.
- non-agentic: `input.prompt`, `input.context` (provided files), `output.context` (names of files to produce), `harness.files`
- agentic: `prompt`, `context`, `patch` (names of files to produce), `harness` (file map)
The public release has no reference RTL. Module headers are also rarely in the prompt (2 of 78), so before SPEC writing the HeaderWriter agent writes the header
from the prompt and provided documents only (`to_spec.ensure_header`). Tests (cocotb) are not used for header writing, per the official setup.
A testbench shipped inside the problem context is part of the problem: it goes into the prompt as an example, never into the cells or a submission.
The grading harness is never given to an agent.

Grading runs the official harness (cocotb + Icarus) without Docker: replace the `/code` and `/src` paths of `src/.env` with the grading directory and
run `src/test_runner.py` with pytest; exit code 0 passes.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from experiments.bench.common.modules import drop_modules, merge_candidate, module_names, modules_in_files
from experiments.bench.common.proc import run_group
from experiments.bench.common.schema import BenchItem, EvalSpec

ROOT = next((d for d in Path(__file__).resolve().parents if (d / "build" / "datasets").exists()), Path(__file__).resolve().parents[3])
RAW_DEFAULT = ROOT / "build" / "datasets" / "CVDP_raw"
CIDS = ("cid003", "cid005")
_MODULE_HDR_RE = re.compile(r"(?<![\w.])module\s+([A-Za-z_]\w*)\s*(?:#\s*\([\s\S]*?\)\s*)?\([\s\S]*?\)\s*;")
_DOC_SUFFIXES = (".md", ".txt", ".rst", ".json", ".csv", ".yaml", ".yml")
_FIG_SUFFIXES = (".png", ".jpg", ".jpeg", ".svg", ".gif", ".pdf")
_MD_FIG_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_HF_BUNDLE_BASE = "https://huggingface.co/datasets/nvidia/cvdp-benchmark-dataset/resolve/main/cvdp_v1.1.0_agentic_heavy_code_generation_public"


def _is_heavy_context(ctx: dict) -> bool:
    return isinstance(ctx, dict) and set(ctx.keys()) == {"repo", "commit"} and isinstance(ctx.get("repo"), str)


def _is_lfs_pointer(bfile: Path) -> bool:
    return bfile.exists() and bfile.stat().st_size < 1000 and bfile.read_bytes()[:100].startswith(b"version https://git-lfs.github.com/spec/v1")


def ensure_heavy_bundle(raw_dir: Path, repo: str) -> Path:
    """If the Git bundle file for agentic_heavy is missing or is a Git LFS pointer, download it from the HuggingFace original dataset."""
    import urllib.request
    bdir = Path(raw_dir) / "cvdp_v1.1.0_agentic_heavy_code_generation_public"
    bfile = bdir / f"{repo}.bundle"
    if not bfile.exists() or _is_lfs_pointer(bfile):
        bdir.mkdir(parents=True, exist_ok=True)
        url = f"{_HF_BUNDLE_BASE}/{repo}.bundle"
        urllib.request.urlretrieve(url, bfile)
    return bfile


def unpack_heavy_bundle(
    raw_dir: Path,
    repo: str,
    commit: str,
    dst_dir: Path,
    prompt: str,
    env: dict[str, str],
) -> tuple[dict[str, str], list[str]]:
    """Unpack the context-<commit[:8]> tree of the agentic_heavy Git bundle and restore related RTL, specification documents and figure files into dst_dir."""
    import io
    import tarfile
    import tempfile
    bfile = ensure_heavy_bundle(raw_dir, repo)
    if not bfile.exists() or _is_lfs_pointer(bfile):
        return {}, []
    tree_files: dict[str, bytes] = {}
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "init", "-q", "--bare", tmp], check=True)
        ref = f"refs/heads/context-{commit[:8]}"
        subprocess.run(["git", "-C", tmp, "fetch", "-q", str(bfile), f"{ref}:refs/heads/ctx"], check=True)
        raw_tar = subprocess.check_output(["git", "-C", tmp, "archive", "--format=tar", "ctx"])
        with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:") as tf:
            for m in tf.getmembers():
                if not m.isfile() or m.name.endswith(".gitkeep"):
                    continue
                ef = tf.extractfile(m)
                if ef is None:
                    continue
                rel = m.name[len("external/"):] if m.name.startswith("external/") else m.name
                tree_files[rel] = ef.read()

    v_sources = [s.replace("/code/", "") for s in env.get("VERILOG_SOURCES", "").split()]
    selected_rtl: list[str] = []
    for vs in v_sources:
        if vs in tree_files and vs not in selected_rtl:
            selected_rtl.append(vs)
    for rel in sorted(tree_files):
        if rel.endswith((".v", ".sv", ".vh", ".svh")) and rel in prompt and rel not in selected_rtl:
            selected_rtl.append(rel)
    rtl_dirs = {str(Path(r).parent) for r in selected_rtl}
    for rel in sorted(tree_files):
        if rel.endswith((".vh", ".svh")) and str(Path(rel).parent) in rtl_dirs and rel not in selected_rtl:
            selected_rtl.append(rel)

    selected_docs: list[str] = []
    prompt_lower = prompt.lower()
    for rel in sorted(tree_files):
        if rel.lower().endswith(_DOC_SUFFIXES):
            base = Path(rel).name.lower()
            alt_base = base.replace("specs_", "spec_")
            if (rel.lower() in prompt_lower or base in prompt_lower or alt_base in prompt_lower
                    or base.startswith(("spec_", "specs_"))):
                selected_docs.append(rel)
    if "docs/user_manual.doc" in prompt_lower and "docs/source/load_store_unit.rst" in tree_files:
        if "docs/source/load_store_unit.rst" not in selected_docs:
            selected_docs.append("docs/source/load_store_unit.rst")
    if not selected_docs:
        for cand in ("usb_cdc/README.md", "docs/hardware.md", "README.md"):
            if cand in tree_files and cand not in selected_docs:
                selected_docs.append(cand)

    selected_figs: list[str] = []
    for dpath in selected_docs:
        dtxt = tree_files[dpath].decode("utf-8", errors="replace")
        for link in _MD_FIG_RE.findall(dtxt):
            if link.startswith(("http://", "https://")):
                continue
            clean = link.split("?")[0].replace("%20", " ")
            parts: list[str] = []
            for part in (Path(dpath).parent / clean).as_posix().split("/"):
                if part in ("", "."):
                    continue
                elif part == "..":
                    if parts:
                        parts.pop()
                else:
                    parts.append(part)
            norm_p = "/".join(parts)
            if norm_p in tree_files and norm_p.lower().endswith(_FIG_SUFFIXES) and norm_p not in selected_figs:
                selected_figs.append(norm_p)
    for rel in sorted(tree_files):
        if rel.lower().endswith(_FIG_SUFFIXES):
            if any(seg in rel for seg in ("Doc/", "readme_files/", "docs/images/")) and rel not in selected_figs:
                selected_figs.append(rel)

    ctx_map: dict[str, str] = {}
    for rel in [*selected_rtl, *selected_docs]:
        text = tree_files[rel].decode("utf-8", errors="replace")
        ctx_map[rel] = text
        p = dst_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    fig_paths: list[str] = []
    for rel in selected_figs:
        p = dst_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(tree_files[rel])
        fig_paths.append(str(p))

    return ctx_map, fig_paths


def _norm(rec: dict) -> dict:
    """Bring both formats into one shape: prompt, context, targets (files to produce), files (harness file map)."""
    if "input" in rec:
        h = rec["harness"]
        return {"id": rec["id"], "categories": rec["categories"], "prompt": rec["input"]["prompt"],
                "context": rec["input"].get("context", {}) or {}, "targets": list((rec.get("output") or {}).get("context", {}) or {}),
                "files": h.get("files", h), "track": "nonagentic"}
    h = rec["harness"]
    ctx = rec.get("context", {}) or {}
    track = "agentic_heavy" if _is_heavy_context(ctx) else "agentic"
    return {"id": rec["id"], "categories": rec["categories"], "prompt": rec["prompt"], "context": ctx,
            "targets": list(rec.get("patch", {}) or {}), "files": h.get("files", h), "track": track}


def parse_env(text: str) -> dict[str, str]:
    env: dict[str, str] = {}
    for ln in text.splitlines():
        if "=" in ln and not ln.strip().startswith("#"):
            k, v = ln.split("=", 1)
            env[k.strip()] = v.strip()
    return env


_HDL = (".v", ".sv")
_CONTAINER_PATH = re.compile(r"""(?<=["'])/(code|src)/""")


def rtl_targets(targets: list[str]) -> list[str]:
    """The files to produce that hold RTL. A problem may also ask for documents, which are not where the design goes."""
    return [t for t in targets if t.endswith(_HDL)]


def design_top(toplevel: str, targets: list[str], sources: list[str]) -> str:
    """The module to design. TOPLEVEL names what the test runs; when that is a provided wrapper and the one file to write is
    another compiled source, the design is the module of that file."""
    rtl = rtl_targets(targets)
    if len(rtl) != 1 or Path(rtl[0]).stem == toplevel or rtl[0] not in sources:
        return toplevel
    wrapper = any(Path(s).stem == toplevel and s not in rtl and s.endswith(_HDL) for s in sources)
    return Path(rtl[0]).stem if wrapper else toplevel


def localize_paths(files: list[Path], root: Path) -> None:
    """Point the absolute container paths written inside provided files (/code/..., /src/...) at the grading directory."""
    for f in files:
        text = f.read_text(encoding="utf-8", errors="surrogateescape")
        new = _CONTAINER_PATH.sub(lambda m: f"{root}/" if m[1] == "code" else f"{root}/src/", text)
        if new != text:
            f.write_text(new, encoding="utf-8", errors="surrogateescape")


def dataset_files(raw_dir: Path) -> list[Path]:
    """Use only the code_generation JSONL of the newest version (cvdp_v1.0.3_*) (older versions duplicate the same problems)."""
    files = sorted(Path(raw_dir).glob("cvdp_v*code_generation*.jsonl"))
    if not files:
        return []
    newest = max(re.match(r"(cvdp_v[\d.]+)_", f.name).group(1) for f in files if re.match(r"(cvdp_v[\d.]+)_", f.name))
    return [f for f in files if f.name.startswith(newest + "_")]


def load_records(raw_dir: Path, cids: tuple[str, ...] = CIDS) -> list[dict]:
    recs: list[dict] = []
    seen: set[str] = set()
    for f in dataset_files(raw_dir):
        for ln in f.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            r = json.loads(ln)
            if r.get("categories", [""])[0] in cids and r["id"] not in seen:
                seen.add(r["id"])
                recs.append(_norm(r) | {"source_file": f.name, "raw_dir": str(Path(raw_dir).resolve())})
    return recs


def header_from_prompt(prompt: str, top: str) -> str:
    """If the prompt contains a `module <top> (...);` declaration, use it as the header. Otherwise an empty string (the HeaderWriter writes it)."""
    for m in _MODULE_HDR_RE.finditer(prompt):
        if m.group(1) == top:
            return m.group(0) + "\nendmodule\n"
    return ""


_TESTBENCH = re.compile(r"(^|/)(verif|tb|testbench)/|(^|/)tb_[^/]*$|_tb\.s?v$|testbench", re.I)
_EXAMPLE_CHARS = 20000


def quotes_existing_code(prompt: str, top: str, existing: list[str]) -> bool:
    """True when the module the prompt shows is the code the task changes (it has logic and the same ports), not an interface the result must have."""
    shown = re.search(rf"^\s*module\s+{re.escape(top)}\b.*?^\s*endmodule", prompt, re.M | re.S)
    if not shown or not re.search(r"^\s*(always\w*|assign)\b", shown.group(0), re.M):
        return False
    ports = lambda text: re.findall(r"\b(?:input|output|inout)\b[^,;()]*?([A-Za-z_]\w*)\s*(?=[,)\n;]|//)", header_from_prompt(text, top) or "")
    return any(ports(code) and ports(code) == ports(shown.group(0)) for code in existing)


def to_item(rec: dict, src_root: Path) -> BenchItem:
    n = rec if "files" in rec else _norm(rec)
    d = Path(src_root).resolve() / n["id"]
    env = parse_env(n["files"].get("src/.env", ""))
    top = env.get("TOPLEVEL", "")
    if not top:
        raise ValueError(f"CVDP record has no TOPLEVEL: {n['id']}")
    for rel, text in n["files"].items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    if _is_heavy_context(n["context"]):
        raw_dir = Path(rec.get("raw_dir") or RAW_DEFAULT)
        ctx_files, attachments = unpack_heavy_bundle(
            raw_dir, n["context"]["repo"], n["context"]["commit"], d, n["prompt"], env
        )
    else:
        ctx_files = dict(n["context"])
        attachments = []
        for rel, text in ctx_files.items():
            p = d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")

    sources = [v.replace("/code/", "") for v in env.get("VERILOG_SOURCES", "").split()]
    toplevel, top = top, design_top(top, n["targets"], sources)

    # testbenches shipped inside the problem context are examples for the agents, not reusable cells and not part of a submission
    examples = [rel for rel in ctx_files if rel.endswith((".v", ".sv")) and rel not in n["targets"] and _TESTBENCH.search(rel)]
    rtl_ctx = [rel for rel in ctx_files
               if rel.endswith((".v", ".sv", ".svh", ".vh")) and rel not in n["targets"] and rel not in examples]
    # a wrapper around the module to design cannot be a reusable cell: it instantiates what does not exist yet
    wrappers = [rel for rel in rtl_ctx if top != toplevel and re.search(rf"^\s*{top}\s*(?:#\s*\(|\w+\s*\()", str(ctx_files[rel]), re.M)]
    target_rtl_ctx = [
        rel for rel in ctx_files
        if rel.endswith((".v", ".sv", ".svh", ".vh")) and rel in n["targets"] and str(ctx_files[rel]).strip()
    ]
    docs = [
        rel for rel in ctx_files
        if rel not in rtl_ctx and rel not in target_rtl_ctx and rel not in examples and rel.lower().endswith(_DOC_SUFFIXES)
    ]
    prompt = n["prompt"].strip()
    for rel in docs:
        prompt += f"\n\n---\n## Provided document `{rel}`\n\n{ctx_files[rel].strip()}\n"
    if rtl_ctx:
        prompt += "\n\n---\n## Provided RTL (reusable cells, do not modify)\n" + "\n".join(f"- `{rel}`" for rel in rtl_ctx) + "\n"
    for rel in target_rtl_ctx:
        prompt += f"\n\n---\n## Existing RTL (to modify or integrate) `{rel}`\n\n```systemverilog\n{ctx_files[rel].strip()}\n```\n"
    for rel in examples:
        prompt += f"\n\n---\n## Example testbench shipped with the problem `{rel}`\n\n```systemverilog\n{ctx_files[rel].strip()[:_EXAMPLE_CHARS]}\n```\n"
    if attachments or "![" in prompt:
        from experiments.bench.common.figure_to_nl import inject_figure_descriptions
        prompt, _ = inject_figure_descriptions(prompt, fig_paths=attachments, module_name=top)
    cells = [str(d / rel) for rel in rtl_ctx if rel.endswith((".v", ".sv")) and rel not in wrappers]
    incs = sorted({str((d / rel).parent) for rel in ctx_files if rel.endswith((".svh", ".vh", ".v", ".sv"))})
    tests = sorted(rel for rel in n["files"] if rel.startswith("src/") and rel.endswith(".py"))
    hdr = header_from_prompt(prompt, top)
    from_rtl = not hdr or quotes_existing_code(prompt, top, [ctx_files[r] for r in target_rtl_ctx])
    if not hdr:
        for rel in target_rtl_ctx:
            hdr = header_from_prompt(ctx_files[rel], top)
            if hdr:
                break
    return BenchItem(
        benchmark="cvdp",
        id=n["id"],
        category=n["categories"][0],
        top=top,
        prompt_text=prompt,
        header_sv=hdr,
        header_from_rtl=from_rtl and bool(hdr),
        incdirs=incs,
        cells=cells,
        attachments=attachments,
        eval=EvalSpec(kind="cvdp", tb_files=[str(d / t) for t in tests],
                      extra={"harness_dir": str(d), "env": env, "targets": n["targets"],
                             "context_rtl": [str(d / r) for r in rtl_ctx],
                             "target_context_rtl": [str(d / r) for r in target_rtl_ctx],
                             "track": n["track"], "difficulty": n["categories"][1] if len(n["categories"]) > 1 else "",
                             "source_file": rec.get("source_file", "")}),
    )


def load_cvdp(raw_dir: Path | None, src_root: Path, cids: tuple[str, ...] = CIDS) -> list[BenchItem]:
    items: list[BenchItem] = []
    for r in load_records(Path(raw_dir or RAW_DEFAULT), cids):
        try:
            items.append(to_item(r, src_root))
        except ValueError as e:   # records whose harness has no TOPLEVEL cannot be graded by the official tool either
            print(f"[cvdp] skipped: {e}", flush=True)
    return items


def _runner_file(src: Path) -> Path | None:
    for cand in ("test_runner.py", "runner.py"):
        if (src / cand).exists():
            return src / cand
    hits = sorted(p for p in src.glob("*runner*.py"))
    return hits[0] if hits else None


def bundle_used(text: str, files: list[Path], compiled: set[str]) -> str:
    """Fetch from the provided files the modules that text instantiates (transitively) but that are defined nowhere, and append them."""
    provided: dict[str, str] = {}
    for f in files:
        if f.is_file():
            for m in re.finditer(r"^[ \t]*module\s+(\w+)\b.*?^[ \t]*endmodule\b[^\n]*", f.read_text(encoding="utf-8", errors="replace"),
                                 re.M | re.S):
                provided.setdefault(m.group(1), m.group(0))
    while True:
        have = set(module_names(text)) | compiled
        code = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S)
        used = [n for n in provided if n not in have and re.search(rf"^\s*{n}\s*(?:#\s*\(|\w+\s*(?:\[[^\]]*\]\s*)?\()", code, re.M)]
        if not used:
            return text
        text += "".join(f"\n\n{provided[n]}" for n in used)


_EXCEPTION = re.compile(r"^\s*(?:E\s+)?((?:\w+\.)*[A-Z]\w*(?:Error|Exception): .*)$", re.M)
_BUILD_ERROR = re.compile(r"^.*:\d+: (?:error|sorry|syntax error).*$", re.M)


def diagnose(out: str, logs: list[Path]) -> tuple[str, str]:
    """Clues for Repair from a failed cocotb run, and the failed stage: failed test names, build errors written to the
    harness logs, exceptions raised by the test and assertion lines."""
    fails = sorted(set(re.findall(r"^\s*(?:FAIL|FAILED)\s+(\S+)", out, re.M)))
    text = "\n".join([out, *(log.read_text(encoding="utf-8", errors="replace") for log in logs)])
    build = [] if "TESTS=" in text else list(dict.fromkeys(m.strip() for m in _BUILD_ERROR.findall(text)))[:5]
    raised = [e.strip() for e in dict.fromkeys(_EXCEPTION.findall(out)) if not e.startswith("AssertionError")][:3]
    asserts = [ln.strip() for ln in out.splitlines() if "AssertionError" in ln or "assert " in ln][:5]
    diag = (f"failed tests {fails[:5]}. " if fails else "") + " | ".join([*build, *raised, *asserts])
    return diag, "compile" if build else "sim"

def evaluate(item: BenchItem, sv_files: list[Path], eval_dir: Path, timeout: int = 1800) -> dict[str, Any]:
    """Put the harness (src/) and provided RTL in the grading directory, merge the candidate into the file to produce, and run the cocotb runner with pytest."""
    if not shutil.which("iverilog"):
        return {"ok": False, "kind": "cvdp", "stage": "tool_error", "log_tail": "iverilog is not installed"}
    try:
        import cocotb_tools.runner  # noqa: F401
    except ImportError:
        return {"ok": False, "kind": "cvdp", "stage": "tool_error", "log_tail": "cocotb (cocotb_tools.runner) is not installed"}
    eval_dir = Path(eval_dir).resolve()
    if eval_dir.exists():
        shutil.rmtree(eval_dir)
    x = item.eval.extra
    hdir = Path(x["harness_dir"])
    shutil.copytree(hdir / "src", eval_dir / "src")
    ctx_rtl = [Path(p) for p in x.get("context_rtl", [])]
    for p in ctx_rtl:
        dst = eval_dir / p.relative_to(hdir)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
    targets = rtl_targets(x.get("targets") or []) or [f"rtl/{item.top}.sv"]
    cand = eval_dir / targets[0]
    cand.parent.mkdir(parents=True, exist_ok=True)
    # replace the container paths of .env with the grading directory. The files to produce are replaced by the one merged candidate
    env = dict(x.get("env", {}))
    srcs: list[str] = []
    for s in env.get("VERILOG_SOURCES", "").split():
        rel = s.replace("/code/", "")
        if rel in targets:
            if str(cand) not in srcs:
                srcs.append(str(cand))
        else:
            srcs.append(str(eval_dir / rel))
    if str(cand) not in srcs:
        srcs.insert(0, str(cand))
    # remove all provided modules from the candidate and re-add only what the source list does not compile, as far as the candidate uses it
    compiled = modules_in_files([Path(p) for p in srcs if p != str(cand)])
    text, dropped = merge_candidate([Path(p) for p in sv_files], modules_in_files(ctx_rtl))
    cand_mods = set(module_names(text))
    for p_str in x.get("target_context_rtl", []):
        tp = Path(p_str)
        if tp.is_file():
            kept, _ = drop_modules(tp.read_text(encoding="utf-8", errors="replace"), cand_mods | modules_in_files(ctx_rtl))
            if module_names(kept):
                text = text + "\n\n" + kept
                cand_mods |= set(module_names(kept))
    text = bundle_used(text, ctx_rtl, compiled)
    cand.write_text(text, encoding="utf-8")
    localize_paths([p for p in {*map(Path, srcs), *(eval_dir / "src").rglob("*.py"), *eval_dir.rglob("*.vh"), *eval_dir.rglob("*.svh")}
                    if p.is_file()], eval_dir)
    env["VERILOG_SOURCES"] = " ".join(srcs)
    env["PYTHONPATH"] = str(eval_dir / "src")
    env = {k: v.replace("/code/", f"{eval_dir}/").replace("/src", str(eval_dir / "src")) if k not in ("VERILOG_SOURCES", "PYTHONPATH") else v
           for k, v in env.items()}
    # fast compile gate: do not run cocotb if the sources do not compile as they are
    gate = subprocess.run(["iverilog", "-g2012", "-o", str(eval_dir / "gate.vvp"), *[f"-I{i}" for i in item.incdirs], *srcs],
                          cwd=eval_dir, capture_output=True, text=True, timeout=120)
    (eval_dir / "compile.log").write_text(gate.stdout + gate.stderr, encoding="utf-8")
    if gate.returncode != 0:
        return {"ok": False, "kind": "cvdp", "stage": "compile", "returncode": gate.returncode, "deduped_modules": dropped,
                "log_tail": (gate.stdout + gate.stderr)[-1500:]}
    runner = _runner_file(eval_dir / "src")
    if runner is None:
        return {"ok": False, "kind": "cvdp", "stage": "tool_error", "log_tail": "the harness has no test_runner.py"}
    cmd = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", str(runner)]
    try:
        sim = run_group(cmd, cwd=eval_dir / "src", timeout=timeout, env={**os.environ, **env, "PYTHONDONTWRITEBYTECODE": "1"})
    except subprocess.TimeoutExpired:
        return {"ok": False, "kind": "cvdp", "stage": "sim_timeout", "deduped_modules": dropped, "log_tail": "cocotb run timeout"}
    out = sim.stdout + sim.stderr
    (eval_dir / "sim.log").write_text(out, encoding="utf-8")
    ok = sim.returncode == 0
    fails = sorted(set(re.findall(r"^\s*(?:FAIL|FAILED)\s+(\S+)", out, re.M)))
    diag, stage = ("", "sim") if ok else diagnose(out, sorted((eval_dir / "src").rglob("*.log")))
    return {"ok": ok, "kind": "cvdp", "stage": stage, "returncode": sim.returncode, "deduped_modules": dropped,
            "failed_tests": fails, "diagnosis": diag[:600],
            "log_tail": "" if ok else (diag + "\n" + out[-1200:])[:1500]}
