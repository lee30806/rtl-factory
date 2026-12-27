"""P11 R1: read original RTL sources and elaborate them as one compilation unit.

- The file list is ordered. Lines of `-f filelist.f` (file, `+incdir+`, `-I`, `+define+`, `-D`, comments `//`, `#`) are accepted too.
- Headers (`.vh`, `.svh`, `.h`, `.inc`, or files another file `` `include``s) are not compiled separately and are found only through include paths.
- The other files are read in the given order as one compilation unit (macros of earlier files are visible in later ones, like commercial simulators).
  A macro used before its definition is rejected, naming the file that defines it.
- Verilog files (`.v`, or lang="verilog") are first read as they are; on error they are read again wrapped in `` `begin_keywords "1364-2005" ``.
  This also reads originals using SV reserved words (`logic`, etc.) as names. The wrapping text is put at the start of the same line so line numbers do not change. Wrapped files
  are kept in `wrapped` so R4 wraps them the same way when simulating the original.
- The original text is retrieved with `text(node)` (text before macro expansion).
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

import pyslang

HEADER_EXT = {".vh", ".svh", ".h", ".inc", ".vinc", ".svi"}
VERILOG_EXT = {".v", ".vlog"}
KW_OPEN = '`begin_keywords "1364-2005" '
KW_CLOSE = "\n`end_keywords\n"
DEFINE_RE = re.compile(r"^[ \t]*`define[ \t]+([A-Za-z_][A-Za-z0-9_$]*)(\([^)]*\))?[ \t]*((?:[^\n\\]|\\\n|\\.)*)", re.M)
INCLUDE_RE = re.compile(r'`include[ \t]+"([^"]+)"')
DIRECTIVE_RE = re.compile(r"`(ifdef|ifndef|elsif|else|endif|define|undef|include)\b(?:[ \t]+([A-Za-z_][A-Za-z0-9_$]*))?")
COMMENT_RE = re.compile(r'("(?:\\.|[^"\\\n])*")|//[^\n]*|/\*.*?\*/', re.S)
NUM_RE = re.compile(r"^(?:\d[\d_]*|\d*\s*'[sS]?[bBoOdDhH]\s*[0-9a-fA-F_xXzZ?]+)$")
CONST_EXPR_RE = re.compile(r"^[\s\d_'sSbBoOdDhHa-fA-FxXzZ?()+\-*/%<>&|^~`A-Za-z0-9_$]+$")


class SourceError(Exception):
    """Cases rejected before R1 reads (missing file, file order error, syntax error)."""

    def __init__(self, items: list[dict]):
        super().__init__("; ".join(i["message"] for i in items))
        self.items = items


@dataclass
class Inputs:
    files: list[Path]
    top: str
    params: dict[str, str] = field(default_factory=dict)
    incdirs: list[Path] = field(default_factory=list)
    defines: dict[str, str] = field(default_factory=dict)
    lang: str | None = None          # if None, decided by extension. "verilog" | "sv"

    def to_dict(self) -> dict:
        return {"files": [str(f) for f in self.files], "top": self.top, "params": self.params,
                "incdirs": [str(d) for d in self.incdirs], "defines": self.defines, "lang": self.lang}


def read_filelist(path: Path) -> tuple[list[Path], list[Path], dict[str, str]]:
    """`-f` file list → (files, include paths, defines). Relative paths are relative to the list file's folder."""
    base = path.parent
    files, incs, defs = [], [], {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = re.sub(r"//.*|#.*", "", line).strip()
        if not line:
            continue
        for tok in shlex.split(line):
            if tok.startswith("+incdir+"):
                incs += [base / p for p in tok[len("+incdir+"):].split("+") if p]
            elif tok.startswith("+define+"):
                for d in tok[len("+define+"):].split("+"):
                    if d:
                        k, _, v = d.partition("=")
                        defs[k] = v or "1"
            elif tok.startswith("-I"):
                incs.append(base / tok[2:])
            elif tok.startswith("-D"):
                k, _, v = tok[2:].partition("=")
                defs[k] = v or "1"
            elif tok.startswith("-f"):
                f2, i2, d2 = read_filelist(base / tok[2:].strip())
                files += f2
                incs += i2
                defs.update(d2)
            else:
                files.append(base / tok)
    return files, incs, defs


def _resolve_include(name: str, frm: Path, incdirs: list[Path]) -> Path | None:
    for d in (frm.parent, *incdirs):
        p = (d / name)
        if p.is_file():
            return p.resolve()
    return None


@dataclass
class Macro:
    name: str
    value: str
    file: str
    line: int
    args: bool = False

    @property
    def numeric(self) -> bool:
        """Whether it is a numeric constant macro (no arguments; the value is a literal or an arithmetic expression of literals and other numeric macros)."""
        return not self.args and bool(self.value) and bool(CONST_EXPR_RE.match(self.value)) and not re.search(r"\$|\b(begin|end|if|assign)\b", self.value)


class Design:
    """Compiled original. Original text positions are retrieved through sm."""

    def __init__(self, inp: Inputs):
        self.inp = inp
        self.files = [Path(f).resolve() for f in inp.files]
        missing = [f for f in self.files if not f.is_file()]
        if missing:
            raise SourceError([{"kind": "missing_file", "message": f"no such file: {f}"} for f in missing])
        self.incdirs = [Path(d).resolve() for d in inp.incdirs]
        self.headers, self.units = self._classify()
        self.macros: dict[str, Macro] = {}
        self._scan_macros()
        # Verilog files are first read as is (with SV syntax, like commercial tools); on error they are read again wrapped in 1364-2005 keywords.
        # wrapping lets originals using SV reserved words as names be read, but Verilator rejects SV system tasks such as `$error`, so wrap only when needed.
        self.wrapped: set[str] = set()
        self._compile(wrap=False)
        if any(d.isError() for d in self.diags) and any(self.is_verilog(f) for f in self.units):
            self._compile(wrap=True)
        self._check_errors()
        tops = [t for t in self.comp.getRoot().topInstances if t.name == inp.top]
        if not tops:
            raise SourceError([{"kind": "no_top", "message": f"no top module: {inp.top}"}])
        self.top = tops[0]

    def _compile(self, wrap: bool) -> None:
        inp = self.inp
        self.sm = pyslang.SourceManager()
        self.sm.setDisableProximatePaths(True)
        for d in self.incdirs:
            self.sm.addUserDirectories(str(d))
        self.wrapped = set()
        bufs = []
        for f in self.units:
            text = f.read_text(encoding="utf-8", errors="replace")
            if wrap and self.is_verilog(f):
                text = KW_OPEN + text + KW_CLOSE
                self.wrapped.add(str(f))
            bufs.append(self.sm.assignText(str(f), text))
        bag = pyslang.Bag()
        po = pyslang.PreprocessorOptions()
        po.predefines = [f"{k}={v}" for k, v in inp.defines.items()]
        po.additionalIncludePaths = [str(d) for d in self.incdirs]
        co = pyslang.CompilationOptions()
        co.topModules = {inp.top}
        # if only some files have `timescale, slang rejects the rest with MissingTimeScale (CVDP provided cells). Give files without it a default
        co.defaultTimeScale = pyslang.TimeScale.fromString("1ns/1ps")
        co.paramOverrides = [f"{k}={v}" for k, v in inp.params.items()]
        bag.preprocessorOptions, bag.compilationOptions = po, co
        self.tree = pyslang.SyntaxTree.fromBuffers(bufs, self.sm, bag)
        self.comp = pyslang.Compilation(bag)
        self.comp.addSyntaxTree(self.tree)
        self.diags = list(self.comp.getAllDiagnostics())
        self._bytes = {}

    # -- files --
    def is_verilog(self, f: Path) -> bool:
        if self.inp.lang:
            return self.inp.lang == "verilog"
        return f.suffix.lower() in VERILOG_EXT

    def _classify(self) -> tuple[list[Path], list[Path]]:
        included: set[Path] = set()
        for f in self.files:
            for name in INCLUDE_RE.findall(f.read_text(encoding="utf-8", errors="replace")):
                p = _resolve_include(name, f, self.incdirs)
                if p:
                    included.add(p)
        headers = [f for f in self.files if f.suffix.lower() in HEADER_EXT or f in included]
        # headers not in the list are also found on include paths, so add their folder after the include paths
        for h in headers:
            if h.parent not in self.incdirs:
                self.incdirs.append(h.parent)
        return headers, [f for f in self.files if f not in headers]

    def _scan_macros(self) -> None:
        seen: set[Path] = set()
        defined: set[str] = set(self.inp.defines)

        def scan(f: Path):
            if f in seen:
                return
            seen.add(f)
            text = f.read_text(encoding="utf-8", errors="replace")
            # directives inside comments are not looked at (newlines kept so line numbers stay)
            text = COMMENT_RE.sub(lambda m: m.group(1) or "\n" * m.group(0).count("\n"), text)
            conds: list[tuple[bool, bool]] = []   # per `ifdef level (current branch on, some branch on at this level)
            pos = 0
            while d := DIRECTIVE_RE.search(text, pos):
                pos = d.end()
                kind, name = d.group(1), d.group(2)
                outer = all(c[0] for c in conds[:-1])
                if kind in ("ifdef", "ifndef"):
                    on = (name in defined) == (kind == "ifdef")
                    conds.append((on, on))
                elif kind in ("elsif", "else") and conds:
                    taken = conds[-1][1]
                    on = not taken and (kind == "else" or name in defined)
                    conds[-1] = (on, taken or on)
                elif kind == "endif" and conds:
                    conds.pop()
                elif not (outer and all(c[0] for c in conds[-1:])):
                    continue
                elif kind == "define" and (m := DEFINE_RE.match(text, text.rfind("\n", 0, d.start()) + 1)):
                    pos = m.end()   # skip directives inside a multi-line body
                    defined.add(m.group(1))
                    if m.group(1) not in self.macros or self.macros[m.group(1)].file != "-D":
                        value = re.sub(r"\\\n", " ", m.group(3)).strip()
                        line = text.count("\n", 0, m.start()) + 1
                        self.macros[m.group(1)] = Macro(m.group(1), value, str(f), line, bool(m.group(2)))
                elif kind == "undef":
                    defined.discard(name)
                elif kind == "include" and (inc := INCLUDE_RE.match(text, d.start())):
                    if p := _resolve_include(inc.group(1), f, self.incdirs):
                        scan(p)

        for k, v in self.inp.defines.items():
            self.macros[k] = Macro(k, v, "-D", 0)
        for f in self.units:
            scan(f)

    def _check_errors(self) -> None:
        items = []
        for d in self.diags:
            if not d.isError():
                continue
            code = str(d.code).removeprefix("DiagCode(").removesuffix(")")
            file, line = self.where(d.location)
            item = {"kind": "compile", "code": code, "file": file, "line": line, "message": f"{file}:{line} {code}"}
            if code == "UnknownDirective":
                name = self._directive_name(d.location)
                if name and name in self.macros and self.macros[name].file != "-D":
                    item = {"kind": "macro_order", "code": code, "file": file, "line": line, "macro": name,
                            "message": f"{file}:{line} use of macro `{name} comes before its definition ({self.macros[name].file}:{self.macros[name].line}). "
                                       f"Move {Path(self.macros[name].file).name} before {Path(file).name} in the file list"}
                elif name:
                    item["message"] = f"{file}:{line} undefined macro `{name}"
            if item not in items:
                items.append(item)
        if items:
            raise SourceError(items)

    def _directive_name(self, loc) -> str | None:
        try:
            text = self._slice(loc.buffer, loc.offset, loc.offset + 80)
        except Exception:
            return None
        m = re.match(r"`([A-Za-z_][A-Za-z0-9_$]*)", text)
        return m.group(1) if m else None

    # -- positions and source --
    def where(self, loc) -> tuple[str, int]:
        try:
            loc = self.sm.getFullyOriginalLoc(loc)
            return self.sm.getFileName(loc), self.sm.getLineNumber(loc)
        except Exception:
            return "?", 0

    def text(self, node) -> str:
        """Original text of a syntax node (before macro expansion). Surrounding whitespace removed."""
        if node is None:
            return ""
        r = self.sm.getFullyOriginalRange(node.sourceRange)
        return self._slice(r.start.buffer, r.start.offset, r.end.offset).strip()

    def _slice(self, buf, a: int, b: int) -> str:
        """Text of byte positions [a, b) of a buffer. pyslang positions are in bytes, so with non-ASCII comments they differ from string indices."""
        key = buf.id if hasattr(buf, "id") else buf
        cache = self.__dict__.setdefault("_bytes", {})
        if key not in cache:
            cache[key] = self.sm.getSourceText(buf).encode("utf-8")
        return cache[key][a:b].decode("utf-8", errors="replace")

    def warnings(self) -> list[dict]:
        out = []
        for d in self.diags:
            if d.isError():
                continue
            code = str(d.code).removeprefix("DiagCode(").removesuffix(")")
            file, line = self.where(d.location)
            out.append({"code": code, "file": file, "line": line})
        return out

    def module_source(self, defn) -> dict:
        """Original text of a module definition (file, start and end lines, text). The wrapping keyword text is removed."""
        syn = defn.syntax
        r = self.sm.getFullyOriginalRange(syn.sourceRange)
        text = self._slice(r.start.buffer, r.start.offset, r.end.offset)
        file = self.sm.getFileName(r.start)
        return {"file": file, "line": self.sm.getLineNumber(r.start), "end_line": self.sm.getLineNumber(r.end),
                "text": text.replace(KW_OPEN, "")}

    def headers_text(self) -> dict[str, str]:
        return {str(h): h.read_text(encoding="utf-8", errors="replace") for h in self.headers}


def rel(path: str | Path, base: Path) -> str:
    try:
        return os.path.relpath(path, base)
    except ValueError:
        return str(path)
