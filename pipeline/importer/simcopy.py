"""P11 R1: copy of the original for simulation. Constructs Verilator does not accept are replaced with equivalents (not used for IR extraction).

- `defparam` pointing to instances inside generate arrays (Verilator: "defparam with arrayed instance" unsupported):
  remove the `defparam` statement and replace the parameter assignment of the target instance with a conditional expression choosing the elaborated value per array element.
  e.g. `leaf #(.V(i)) u_l` + `defparam g[1].u_l.V = 7` → `leaf #(.V((i == 0) ? 0 : (i == 1) ? 7 : 2)) u_l`
Copies are made only of changed files, and R4/R6 compile the copy instead of the original.
"""
from __future__ import annotations

from pathlib import Path

import pyslang

from pipeline.importer.extract import const_text
from pipeline.importer.sources import KW_OPEN, Design

SK = pyslang.SymbolKind


def _walk(scope, out: list):
    for m in scope:
        if m.kind == SK.DefParam:
            out.append(m)
        elif m.kind == SK.Instance:
            _walk(m.body, out)
        elif m.kind == SK.GenerateBlock and not m.isUninstantiated:
            _walk(m, out)
        elif m.kind == SK.GenerateBlockArray:
            for e in m:
                if e.kind == SK.GenerateBlock and not e.isUninstantiated:
                    _walk(e, out)


def _instances(scope, path: list, out: list):
    """(instance, [(genvar name, value), ...]) — into the chosen generate branches and array elements."""
    for m in scope:
        if m.kind == SK.Instance:
            out.append((m, list(path)))
            _instances(m.body, [], out)
        elif m.kind == SK.GenerateBlock and not m.isUninstantiated:
            _instances(m, path, out)
        elif m.kind == SK.GenerateBlockArray:
            for e in m:
                if e.kind == SK.GenerateBlock and not e.isUninstantiated:
                    gv = next((x.name for x in e if x.kind == SK.Parameter), None)
                    _instances(e, [*path, (gv, e.arrayIndex)], out)


def make(design: Design, out_dir: Path) -> dict[str, str]:
    """Files needing a copy → copy path. Empty dict if not needed."""
    dps: list = []
    _walk(design.top.body, dps)
    arrayed = [d for d in dps if "[" in d.target.hierarchicalPath.rsplit(".", 2)[0]]
    if not arrayed:
        return {}
    insts: list = []
    _instances(design.top.body, [], insts)
    edits: dict[str, list[tuple[int, int, str]]] = {}   # file → (start, end, new text) byte positions

    def add(node, text: str):
        r = design.sm.getFullyOriginalRange(node.sourceRange)
        f = str(design.sm.getFullPath(r.start.buffer))
        off = len(KW_OPEN.encode()) if f in design.wrapped else 0
        edits.setdefault(f, []).append((r.start.offset - off, r.end.offset - off, text))

    done_stmt, done_inst = set(), set()
    for d in arrayed:
        stmt = d.syntax.parent   # DefParam statement
        key = (design.where(stmt.sourceRange.start))
        if key not in done_stmt:
            done_stmt.add(key)
            keep = [a for a in stmt.assignments if "[" not in design.text(a).split("=")[0].rsplit(".", 2)[0]] \
                if hasattr(stmt, "assignments") else []
            add(stmt, ("defparam " + ", ".join(design.text(a) for a in keep) + ";") if keep else
                "/* defparam: moved to an instance parameter in the P11 simulation copy */")
        inst_path, pname = d.target.hierarchicalPath.rsplit(".", 1)
        target = next((i for i, _ in insts if i.hierarchicalPath == inst_path), None)
        if target is None:
            continue
        loc = design.where(target.syntax.sourceRange.start)
        if (loc, pname) in done_inst:
            continue
        done_inst.add((loc, pname))
        same = [(i, p) for i, p in insts if design.where(i.syntax.sourceRange.start) == loc]
        vals = []
        for i, path in same:
            v = next((const_text(p.value) for p in i.body.parameters if p.name == pname), None)
            cond = " && ".join(f"({g} == {idx})" for g, idx in path if g)
            vals.append((cond, v))
        expr = vals[-1][1]
        for cond, v in reversed(vals[:-1]):
            expr = f"{cond} ? {v} : {expr}" if cond else v
        hi = target.syntax.parent
        pv = hi.parameters
        if pv is not None:
            named = [a for a in pv.parameters if a.kind == pyslang.SyntaxKind.NamedParamAssignment and a.name.valueText == pname]
            if named and named[0].expr is not None:
                add(named[0].expr, f"({expr})")
            else:
                last = list(pv.parameters)[-1]
                r_text = design.text(last)
                add(last, f"{r_text}, .{pname}({expr})")
        else:
            add(hi.type, f"{design.text(hi.type)} #(.{pname}({expr}))")
    out = {}
    out_dir.mkdir(parents=True, exist_ok=True)
    for f, es in edits.items():
        data = Path(f).read_bytes()
        for a, b, t in sorted(es, reverse=True):
            data = data[:a] + t.encode() + data[b:]
        dst = out_dir / Path(f).name
        dst.write_bytes(data)
        out[str(Path(f).resolve())] = str(dst)
    return out
