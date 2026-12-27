"""Read the fixed SPEC Markdown (10-section template) into a structure.

    sections: `## <number>. <title>`, subsections: `### ...`
    tables: consecutive lines starting with `|`. The first line is the header, the second the separator
    requirements: `- <ID> (required|recommended|allowed) <sentence>` or `- <ID> Undefined: <sentence>`
    scenarios: table under `### SC-xx normal|corner: <title>`
    open questions: `- Q-xx <sentence>` in section 10

Every item has its source line number (so check results and review items point to the source).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

TEMPLATE = {1: "Purpose and scope", 2: "Clock, reset and power", 3: "Interfaces", 4: "Parameters", 5: "Functional requirements",
            6: "Timing and performance", 7: "Exceptions and corner cases", 8: "Example scenarios", 9: "Implementation constraints", 10: "Open questions"}
REVIEW_ALARM = "[SPEC review alarm]"
REQ_ID = r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-[A-Z]?\d+"
_SEC = re.compile(r"^##\s+(\d+)\.\s+(.+?)\s*$")
_APPENDIX = re.compile(r"^##\s+Appendix\b")   # below this are appendices such as the original specification. Not read as sections, requirements or tables
_SUB = re.compile(r"^###\s+(.+?)\s*$")
_REQ = re.compile(rf"^-\s+({REQ_ID})\s+(?:\((?i:(required|recommended|allowed))\)\s+|(?i:(undefined)):\s*)?(.*)$")
_Q = re.compile(r"^-\s+(Q-\d+)\s+(.*)$")
_SC = re.compile(r"^(SC-\d+)\s+(?i:(normal|corner)):\s*(.*)$")
_REF = re.compile(rf"(?<![A-Za-z0-9_-])({REQ_ID})(?![A-Za-z0-9_])")  # found even when other text follows directly


@dataclass
class Table:
    header: list[str]
    rows: list[list[str]]
    line: int                      # header line number (from 1)
    row_lines: list[int] = field(default_factory=list)

    def dicts(self) -> list[dict[str, str]]:
        return [dict(zip(self.header, r)) for r in self.rows]


@dataclass
class Requirement:
    id: str
    level: str | None              # required | recommended | allowed | undefined | None (unmarked)
    text: str
    section: int
    line: int
    refs: list[str] = field(default_factory=list)   # IDs of other requirements cited in the sentence


@dataclass
class Section:
    num: int
    title: str
    line: int
    lines: list[tuple[int, str]] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)


@dataclass
class Spec:
    path: Path | None
    title: str
    sections: dict[int, Section]
    requirements: list[Requirement]
    scenarios: list[dict]
    questions: list[dict]

    @property
    def module(self) -> str:
        return self.title.split()[0] if self.title else ""

    def requirement(self, rid: str) -> Requirement | None:
        return next((r for r in self.requirements if r.id == rid), None)


def mentions(name: str) -> re.Pattern:
    """Where SPEC text refers to a signal. A name that is also an English word (`in`, `full`, `done`) only counts inside
    backticks or directly before `=` or `[`; names with `_` or digits also count bare."""
    n = re.escape(name)
    if re.fullmatch(r"[A-Za-z]+", name):
        # backticks are paired from the start of the line, so the text between two code spans is not taken for one
        span = rf"^(?:[^`\n]*`[^`\n]*`)*[^`\n]*`[^`\n]*(?<![A-Za-z0-9_]){n}(?![A-Za-z0-9_])[^`\n]*`"
        return re.compile(rf"{span}|(?<![A-Za-z0-9_]){n}(?=\s*[=\[])", re.M)
    return re.compile(rf"(?<![A-Za-z0-9_]){n}(?![A-Za-z0-9_])")


_NUMBER_WORDS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")


def number_words(text: str) -> str:
    """`two clock cycles` → `2 clock cycles`, for readers of cycle counts."""
    return re.sub(rf"\b({'|'.join(_NUMBER_WORDS)})\b", lambda m: str(_NUMBER_WORDS.index(m.group(1).lower()) + 1), text, flags=re.I)


_CYCLES = r"(\d+)[\s-]*(?:clock[\s-]*)?(?:cycles?|clocks?)\b"
_DURATION = re.compile(rf"\bfor\s+(?:exactly\s+|only\s+|at least\s+)?{_CYCLES}|{_CYCLES}[\s-]+(?:wide|long|pulse|strobe)\b", re.I)


def cycle_counts(text: str) -> list[int]:
    """Cycle counts that can state a latency: pulse widths and durations ("for one cycle", "2-cycle pulse") are left out."""
    return [int(v) for v in re.findall(_CYCLES, _DURATION.sub("", number_words(text)), re.I)]


def clean(cell: str) -> str:
    """Strip Markdown decoration from table cells (bold, code, escapes)."""
    c = cell.strip().replace("\\~", "~").replace("\\|", "|")
    c = re.sub(r"\*\*(.+?)\*\*", r"\1", c)
    return c.strip()


def _split_row(line: str) -> list[str]:
    cells, cur, esc, code = [], "", False, False
    for ch in line.strip().strip("|"):
        if esc:
            cur += ch
            esc = False
        elif ch == "\\":
            cur += ch
            esc = True
        elif ch == "`":
            code = not code
            cur += ch
        elif ch == "|" and not code:
            cells.append(cur)
            cur = ""
        else:
            cur += ch
    cells.append(cur)
    return [c.strip() for c in cells]


def parse(text: str, path: Path | None = None) -> Spec:
    lines = text.splitlines()
    title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")), "")
    sections: dict[int, Section] = {}
    cur: Section | None = None
    sub: str | None = None
    reqs, scenarios, questions = [], [], []
    i = 0
    while i < len(lines):
        ln, no = lines[i], i + 1
        if _APPENDIX.match(ln):
            break
        m = _SEC.match(ln)
        if m:
            cur = Section(int(m.group(1)), m.group(2), no)
            sections[cur.num] = cur
            sub = None
            i += 1
            continue
        if cur is None:
            i += 1
            continue
        m = _SUB.match(ln)
        if m:
            sub = m.group(1)
            sc = _SC.match(sub)
            if sc and cur.num == 8:
                scenarios.append({"id": sc.group(1), "kind": sc.group(2).lower(), "title": sc.group(3), "line": no, "table": None})
        if ln.lstrip().startswith("|"):
            start = i
            block = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                block.append((i + 1, lines[i]))
                i += 1
            if len(block) >= 2 and set(block[1][1].replace("|", "").strip()) <= set("-: "):
                t = Table([clean(c) for c in _split_row(block[0][1])],
                          [[clean(c) for c in _split_row(b)] for _, b in block[2:]], start + 1, [n for n, _ in block[2:]])
                cur.tables.append(t)
                if scenarios and cur.num == 8 and scenarios[-1]["table"] is None:
                    scenarios[-1]["table"] = t
            continue
        cur.lines.append((no, ln))
        m = _REQ.match(ln)
        if m and cur.num in (5, 6, 7, 9):
            rid, level, undef, body = m.groups()
            reqs.append(Requirement(rid, (level or undef or "").lower() or None, body.strip(), cur.num, no,
                                    [r for r in _REF.findall(body) if r != rid]))
        m = _Q.match(ln)
        if m and cur.num == 10:
            questions.append({"id": m.group(1), "text": m.group(2).strip(), "line": no})
        i += 1
    return Spec(path, title, sections, reqs, scenarios, questions)


def load(path: str | Path) -> Spec:
    path = Path(path)
    return parse(path.read_text(encoding="utf-8"), path)
