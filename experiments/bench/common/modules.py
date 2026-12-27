"""Handling module blocks in SV text: find names, remove duplicate definitions, remove definitions overlapping provided cells (shared by ChipVerilog, RealBench, CVDP grading)."""
from __future__ import annotations

import re
from pathlib import Path

MODULE_BLOCK_RE = re.compile(r"^\s*module\s+([A-Za-z_]\w*)\b.*?\bendmodule\b", re.M | re.S)
MODULE_NAME_RE = re.compile(r"^\s*module\s+([A-Za-z_]\w*)\b", re.M)


def module_names(text: str) -> list[str]:
    return MODULE_NAME_RE.findall(text)


def modules_in_files(files: list[Path]) -> set[str]:
    names: set[str] = set()
    for f in files:
        names.update(module_names(Path(f).read_text(encoding="utf-8", errors="replace")))
    return names


def dedupe_modules(text: str) -> tuple[str, list[str]]:
    """If there are two or more module definitions of the same name, keep only the first (provided cells come first in the file list)."""
    seen: set[str] = set()
    dropped: list[str] = []

    def keep(m: re.Match) -> str:
        if m.group(1) in seen:
            dropped.append(m.group(1))
            return f"// [rtlf] duplicate definition removed: {m.group(1)} (the provided cell is used)"
        seen.add(m.group(1))
        return m.group(0)

    return MODULE_BLOCK_RE.sub(keep, text), dropped


def drop_modules(text: str, names: set[str]) -> tuple[str, list[str]]:
    """Remove from the candidate text definitions with the same name as modules the grading environment compiles separately (provided cells, testbench-side libraries)."""
    dropped: list[str] = []

    def keep(m: re.Match) -> str:
        if m.group(1) in names:
            dropped.append(m.group(1))
            return f"// [rtlf] removed because it overlaps a module provided by the grading environment: {m.group(1)}"
        return m.group(0)

    return MODULE_BLOCK_RE.sub(keep, text), dropped


def merge_candidate(sv_files: list[Path], provided: set[str] | None = None) -> tuple[str, list[str]]:
    """Merge candidate SV files into one text: keep only the first of duplicate definitions and remove modules the grading environment provides."""
    text, dropped = dedupe_modules("\n\n".join(Path(p).read_text(encoding="utf-8", errors="replace") for p in sv_files))
    if provided:
        text, d2 = drop_modules(text, provided)
        dropped += d2
    return text, dropped
