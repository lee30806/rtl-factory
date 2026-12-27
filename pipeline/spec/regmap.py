"""Parse and check the register map (Excel master, CSV allowed) directly.

Columns: register, offset, field, bits, access, reset, description
- The same (register, offset) is one register word. One register can span several words.
- Array registers have `[i]` appended to the name and an offset like `0x100+0x10*i`. The array size comes from a parameter
  (`<name>_DEPTH` or given by `array_depth`).
- Register tables inside documents (Word/PDF) are copies with some columns missing, so they are not used as input; only a warning if they differ from Excel.

    python3 -m pipeline.spec.regmap <registers.xlsx|csv> [--spec spec.md] [--array DCT=DAT_DEPTH]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from pipeline.spec.issues import SpecIssue

COLUMNS = ("register", "offset", "field", "bits", "access", "reset", "description")
ACCESS = {"RW", "RO", "WO", "W1C", "W1S", "RC", "RS"}
WORD_BITS = 32


@dataclass(frozen=True)
class Field:
    register: str          # for an array, the name without `[i]`
    array: bool
    offset: str            # source text (may be an expression)
    name: str
    hi: int
    lo: int
    access: str
    reset: int | None
    description: str
    row: int               # source row number (header is 1)

    @property
    def width(self) -> int:
        return self.hi - self.lo + 1


def read_rows(path: Path) -> list[dict[str, str]]:
    """Excel (.xlsx, first sheet) or CSV. Column names are lowercased."""
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        import openpyxl

        ws = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
        rows = [[("" if v is None else str(v)).strip() for v in r] for r in ws.iter_rows(values_only=True)]
    else:
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = [[c.strip() for c in r] for r in csv.reader(f)]
    head = [h.lower() for h in rows[0]]
    return [dict(zip(head, r)) for r in rows[1:] if any(r)]


def _int(text: str) -> int | None:
    t = text.strip().replace("_", "")
    try:
        return int(t, 0)
    except ValueError:
        return None


def parse(path: str | Path) -> tuple[list[Field], list[SpecIssue]]:
    path = Path(path)
    rows = read_rows(path)
    issues: list[SpecIssue] = []
    missing = [c for c in COLUMNS if rows and c not in rows[0]]
    if missing:
        return [], [SpecIssue("REG_COLUMNS", "error", path.name, f"required columns are missing: {missing}")]
    out = []
    for n, r in enumerate(rows, start=2):
        where = f"{path.name}:{n}"
        m = re.fullmatch(r"(\d+)(?::(\d+))?", r["bits"])
        if not m:
            issues.append(SpecIssue("REG_BITS", "error", where, f"bad bits format: {r['bits']!r} (e.g. 7:0, 3)"))
            continue
        hi, lo = int(m.group(1)), int(m.group(2) if m.group(2) is not None else m.group(1))
        if hi < lo or hi >= WORD_BITS:
            issues.append(SpecIssue("REG_BITS", "error", where, f"bad bits range: {r['bits']} (0~{WORD_BITS - 1}, high first)"))
            continue
        if r["access"].upper() not in ACCESS:
            issues.append(SpecIssue("REG_ACCESS", "error", where, f"unknown access: {r['access']} (allowed: {sorted(ACCESS)})"))
        reset = _int(r["reset"]) if r["reset"] else None
        if r["reset"] and reset is None:
            issues.append(SpecIssue("REG_RESET", "error", where, f"cannot read the reset value: {r['reset']}"))
        elif reset is not None and reset >= (1 << (hi - lo + 1)):
            issues.append(SpecIssue("REG_RESET", "error", where, f"reset value {r['reset']} exceeds the field width of {hi - lo + 1} bits"))
        name = r["register"]
        array = name.endswith("[i]")
        out.append(Field(name[:-3] if array else name, array, r["offset"], r["field"], hi, lo, r["access"].upper(),
                         reset, r["description"], n))
    return out, issues


def _offsets(f: Field, depth: int | None) -> list[int] | None:
    if not f.array:
        v = _int(f.offset)
        return None if v is None else [v]
    if depth is None:
        depth = 1
    try:
        return [int(eval(f.offset, {"__builtins__": {}}, {"i": i})) for i in range(depth)]  # expression: 0x100+0x10*i
    except Exception:
        return None


def check(fields: list[Field], params: dict[str, int] | None = None, array_depth: dict[str, str] | None = None,
          addr_bits: int | None = None, where: str = "registers") -> list[SpecIssue]:
    """Offset alignment, field overlap, word overlap (after array expansion), address width."""
    params, array_depth = params or {}, array_depth or {}
    issues: list[SpecIssue] = []
    words: dict[tuple[str, str], list[Field]] = {}
    for f in fields:
        words.setdefault((f.register, f.offset), []).append(f)
    occupied: dict[int, tuple[str, int]] = {}
    for (reg, off), fs in words.items():
        w = f"{where}:{fs[0].row}"
        for a in range(len(fs)):
            for b in range(a + 1, len(fs)):
                x, y = fs[a], fs[b]
                if x.lo <= y.hi and y.lo <= x.hi:
                    issues.append(SpecIssue("REG_FIELD_OVERLAP", "error", w, f"{x.name}[{x.hi}:{x.lo}] and {y.name}[{y.hi}:{y.lo}] of {reg} overlap"))
        names = [f.name for f in fs]
        for dup in sorted({n for n in names if names.count(n) > 1}):
            issues.append(SpecIssue("REG_FIELD_DUP", "error", w, f"{reg} has field {dup} twice"))
        depth = None
        if fs[0].array:
            pname = array_depth.get(reg, f"{reg}_DEPTH")
            depth = params.get(pname)
            if depth is None:
                issues.append(SpecIssue("REG_ARRAY_DEPTH", "warning", w, f"size of array {reg} is unknown (no parameter {pname}). Only the first item is checked"))
        offs = _offsets(fs[0], depth)
        if offs is None:
            issues.append(SpecIssue("REG_OFFSET", "error", w, f"cannot read the offset: {off}"))
            continue
        for o in offs:
            if o % 4:
                issues.append(SpecIssue("REG_ALIGN", "error", w, f"{reg} offset 0x{o:X} is not 4-byte aligned"))
            if addr_bits is not None and o >= (1 << addr_bits):
                issues.append(SpecIssue("REG_ADDR_RANGE", "error", w, f"{reg} offset 0x{o:X} exceeds the address width of {addr_bits} bits"))
            if o in occupied and occupied[o][0] != reg:
                issues.append(SpecIssue("REG_WORD_OVERLAP", "error", w, f"{reg} and {occupied[o][0]} use the same address 0x{o:X}"))
            occupied.setdefault(o, (reg, fs[0].row))
    return issues


# ASCII identifier boundaries, so text attached to "CTRL.enable" does not hide it.
_REF = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]*[A-Z0-9])\.([a-z][a-z0-9_]*)(?![A-Za-z0-9_])")
_REGWORD = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]*[A-Z0-9])(?:\[[^\]]*\])?\s+(?i:registers?)\b")


def cross_check(spec, fields: list[Field]) -> list[SpecIssue]:
    """Whether `register.field` and "<name> register" cited in the SPEC body are in the map. Also compared with register tables in the document."""
    have = {(f.register, f.name) for f in fields}
    regs = {f.register for f in fields}
    issues: list[SpecIssue] = []
    fname = spec.path.name if spec.path else "spec"
    for sec in spec.sections.values():
        for no, ln in sec.lines:
            for reg, fld in _REF.findall(ln):
                if reg in regs and (reg, fld) not in have:
                    issues.append(SpecIssue("REG_REF_FIELD", "error", f"{fname}:{no}", f"field not in the register map: {reg}.{fld}"))
                elif reg not in regs:
                    issues.append(SpecIssue("REG_REF_REG", "warning", f"{fname}:{no}", f"register not in the register map: {reg} ({reg}.{fld})"))
            for reg in _REGWORD.findall(ln):
                if reg not in regs:  # "<name> register" is a guess (e.g. "handled as an APB register"), so only a warning
                    issues.append(SpecIssue("REG_REF_REG", "warning", f"{fname}:{no}", f"possibly a register not in the register map: {reg}"))
        for t in sec.tables:
            cols = {h.lower(): h for h in t.header}
            rk = next((cols[k] for k in ("register",) if k in cols), None)
            fk = next((cols[k] for k in ("field",) if k in cols), None)
            bk = next((cols[k] for k in ("bits",) if k in cols), None)
            if not (rk and fk):
                continue
            for r, no in zip(t.dicts(), t.row_lines):
                reg = r[rk].removesuffix("[i]")
                f = next((x for x in fields if x.register == reg and x.name == r[fk]), None)
                if f is None:
                    issues.append(SpecIssue("REG_DOC_TABLE", "warning", f"{fname}:{no}", f"{r[rk]}.{r[fk]} of the document table is not in the register map"))
                elif bk and r[bk] and r[bk] != (f"{f.hi}:{f.lo}" if f.hi != f.lo else str(f.hi)):
                    issues.append(SpecIssue("REG_DOC_TABLE", "warning", f"{fname}:{no}",
                                            f"bits of {r[rk]}.{r[fk]} in the document table ({r[bk]}) differ from the register map ({f.hi}:{f.lo}). The register map is followed"))
    return issues


def main(argv=None) -> int:
    from pipeline.spec.l1 import block_top_l1
    from pipeline.spec.parse import load

    ap = argparse.ArgumentParser(description="parse and check a register map")
    ap.add_argument("regmap")
    ap.add_argument("--spec")
    ap.add_argument("--array", action="append", default=[], help="array size parameter (e.g. DCT=DAT_DEPTH)")
    args = ap.parse_args(argv)
    fields, issues = parse(args.regmap)
    params, addr_bits, spec = {}, None, None
    if args.spec:
        spec = load(args.spec)
        ir, _ = block_top_l1(spec)
        params = {p["name"]: int(p["default"]) for p in ir["params"] if str(p["default"]).isdigit()}
        paddr = next((s for p in ir["ports"] if p.get("protocol") == "apb" for s in p["signals"] if s["name"].endswith("addr")), None)
        m = re.search(r"\[(\d+):0\]", paddr["type"]) if paddr else None
        addr_bits = int(m.group(1)) + 1 if m else None
    issues += check(fields, params, dict(a.split("=", 1) for a in args.array), addr_bits, Path(args.regmap).name)
    if spec:
        issues += cross_check(spec, fields)
    print(json.dumps({"fields": len(fields), "registers": len({f.register for f in fields}),
                      "issues": [i.to_dict() for i in issues]}, ensure_ascii=False, indent=1))
    return 1 if any(i.severity == "error" for i in issues) else 0


if __name__ == "__main__":
    sys.exit(main())
