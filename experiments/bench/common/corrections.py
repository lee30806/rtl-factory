"""Corrections of dataset defects, kept apart from the datasets (`experiments/bench/corrections/<bench>/<id>.json`).

An entry is {"edits": [{"file": "prompt.txt" or a testbench file name, "old", "new"}]}. `old` must occur exactly once; an empty `old` appends to the prompt.
Problems are corrected after loading, so the dataset files stay as published. Results obtained with corrections are not comparable with published numbers.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from experiments.bench.adapters.cvdp import header_from_prompt
from experiments.bench.common.schema import BenchItem

ROOT = Path(__file__).resolve().parents[1] / "corrections"
HEADING = "\n\n## Clarifications\n"


def _replace(text: str, old: str, new: str, where: str) -> str:
    if (n := text.count(old)) != 1:
        raise ValueError(f"{where}: the text to correct occurs {n} times: {old[:80]!r}")
    return text.replace(old, new)


def apply(item: BenchItem, bench: str, work: Path, root: Path = ROOT) -> int:
    """Apply the corrections of this problem to the loaded item. Edited testbenches are written under work. Returns the number of edits."""
    path = root / bench / f"{item.id}.json"
    if not path.exists():
        return 0
    edits = json.loads(path.read_text(encoding="utf-8"))["edits"]
    prompt, added, tb = item.prompt_text, [], {}
    for e in edits:
        if e["file"] != "prompt.txt":
            tb.setdefault(e["file"], []).append(e)
        elif e["old"]:
            prompt = _replace(prompt, e["old"], e["new"], f"{item.id} prompt")
        else:
            added.append(e["new"].strip())
    # a header that was cut out of the prompt has to be cut again from the corrected prompt
    from_prompt = bench == "cvdp" and item.header_sv and item.header_sv == header_from_prompt(item.prompt_text, item.top)
    item.prompt_text = prompt + (HEADING + "\n".join(added) + "\n" if added else "")
    if from_prompt:
        item.header_sv = header_from_prompt(item.prompt_text, item.top)
    if tb:
        _correct_testbenches(item, tb, Path(work).resolve() / item.id)
    return len(edits)


def _correct_testbenches(item: BenchItem, tb: dict[str, list[dict]], work: Path) -> None:
    files = [Path(f) for f in item.eval.tb_files]
    # a testbench that still lies in the dataset is copied first, with the data files next to it
    if not all(f.is_relative_to(work.parent.parent) for f in files):
        work.mkdir(parents=True, exist_ok=True)
        for folder in {f.parent for f in files}:
            shutil.copytree(folder, work, dirs_exist_ok=True)
        files = [work / f.name for f in files]
        item.eval.tb_files = [str(f) for f in files]
    for name, edits in tb.items():
        target = next((f for f in files if f.name == name), None)
        if target is None:
            raise ValueError(f"{item.id}: no testbench file {name}")
        text = target.read_text(encoding="utf-8")
        for e in edits:
            text = _replace(text, e["old"], e["new"], f"{item.id} {name}")
        target.write_text(text, encoding="utf-8")
