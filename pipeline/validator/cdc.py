"""Widely used safe forms in which a seq block may read values of another clock group (or an asynchronous input) without a synchronizer cell.

- 2-stage flip-flop (recognized automatically): a 1-bit register or input received only as `q1 <= src;`, with q1 used only in `q2 <= q1;` of the same domain.
- Gray code (crossing mark `gray` of the block): multi-bit registers of the same 2-stage form. Whether it is Gray code cannot be checked, so a warning is left.
- permission signal (crossing mark `qualified`, `enable`): every place reading src is inside an if executed only when a synchronized enable is 1.

V8 rejects other crossings as before.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pyslang

from pipeline.ir.model import Module


@dataclass
class _Assign:
    lhs: str | None          # the name if it is an assignment to one name
    rhs: str | None          # the name if the right side is one name
    node: object
    guards: tuple            # if conditions enclosing this statement (true branches only)
    nonblocking: bool = True


APPENDIX_HEAD = "## Appendix A. Original specification"


def stated_quote_errors(ir: dict, spec_text: str) -> list[str]:
    """A `stated` mark lifts a clock domain rule, so it must quote the original specification (the appendix of the SPEC if it has one)."""
    squash = lambda s: " ".join(re.sub(r"[`*_]", "", s).split()).lower()
    original = squash(spec_text.split(APPENDIX_HEAD, 1)[-1])
    errs = []
    for b in ir.get("blocks", []):
        for c in b.get("crossing", []):
            quote = squash(str(c.get("quote", "")))
            if c.get("method") == "stated" and (len(quote) < 20 or quote not in original):
                errs.append(f'[V8] blocks/{b.get("id")}: the "quote" of a stated crossing ({c.get("signal")}) must be a sentence copied verbatim '
                            "from the original specification that asks for this structure")
    return errs


def _names(node) -> list[str]:
    out: list[str] = []

    def visit(n):
        if str(getattr(n, "kind", "")).endswith(("IdentifierName", "IdentifierSelectName")):
            out.append(n.identifier.valueText)
        return pyslang.VisitAction.Advance

    node.visit(visit)
    return out


def _plain(node) -> str | None:
    return node.identifier.valueText if str(node.kind).endswith("IdentifierName") else None


def _scan(body: str) -> tuple[list[_Assign], dict[str, list]]:
    """Assignments of seq fragments and, per signal, a list of the places reading it (right side and index of assignments, conditions): (assignment or None, enclosing conditions)."""
    tree = pyslang.SyntaxTree.fromText(f"module __d; always_ff begin\n{body}\nend endmodule")
    assigns: list[_Assign] = []
    uses: dict[str, list] = {}

    def use(node, assign, guards):
        for n in _names(node):
            uses.setdefault(n, []).append((assign, guards))

    def walk(n, guards):
        if not isinstance(n, pyslang.SyntaxNode):
            return
        kind = str(n.kind)
        if kind.endswith("ConditionalStatement"):
            use(n.predicate, None, guards)
            walk(n.statement, (*guards, n.predicate))
            if n.elseClause is not None:
                walk(n.elseClause, guards)
            return
        if kind.endswith("CaseStatement"):
            use(n.expr, None, guards)
            for item in n.items:
                walk(item, guards)
            return
        if kind.endswith("AssignmentExpression"):
            a = _Assign(_plain(n.left), _plain(n.right), n, guards, kind.endswith("NonblockingAssignmentExpression"))
            assigns.append(a)
            use(n.right, a, guards)
            if a.lhs is None:   # indexed or concatenated left side: names that are not targets (indexes) count as reads
                use(n.left, a, guards)
            return
        if kind.endswith(("IdentifierName", "IdentifierSelectName")):
            use(n, None, guards)
            return
        for i in range(len(n)):
            walk(n[i], guards)

    walk(tree.root, ())
    return assigns, uses


def _conjuncts(node) -> set[str]:
    """Names necessarily true when the condition is true (terms that are a single name among those joined by &&)."""
    kind = str(node.kind)
    if kind.endswith("ConditionalPredicate"):
        return set().union(*[_conjuncts(c.expr) for c in node.conditions if isinstance(c, pyslang.SyntaxNode)])
    if kind.endswith(("LogicalAndExpression", "BinaryAndExpression")):
        return _conjuncts(node.left) | _conjuncts(node.right)
    if kind.endswith("ParenthesizedExpression"):
        return _conjuncts(node.expression)
    name = _plain(node)
    return {name} if name else set()


def safe_crossings(m: Module, dom: dict[str, set], wired: set[str]) -> tuple[set[tuple[str, str]], dict[tuple[str, str], str], list[tuple[str, str]]]:
    """(allowed (block id, signal), (block id, signal) marked but not meeting the condition → reason, warnings (block id, sentence))."""
    storage = m.storage()
    ports = {p.name: p for p in m.ports}
    seqs = {b["id"]: b for b in m.blocks if b["kind"] == "seq"}
    scans = {bid: _scan(b.get("body", "")) for bid, b in seqs.items()}
    other_reads = {r for b in m.blocks if b["kind"] != "seq" for r in b.get("reads", [])}
    other_reads |= {r for a in m.assertions for r in a.get("reads", [])} | wired   # wired: nets connected to instances
    for b in m.blocks:   # inputs of block fields not in reads
        if b["kind"] == "cdc_sync":
            other_reads.add(b["src"])
        elif b["kind"] == "cdc_fifo":
            other_reads |= {b["src"]["valid"], b["src"]["data"], b["dst"]["ready"]}
        elif b["kind"] == "tristate":
            other_reads |= {b.get("o"), b.get("oe")}

    def type_of(name):
        s = storage.get(name)
        return (s.type if s else ports[name].type if name in ports else "").strip()

    def one_bit(name):
        return re.fullmatch(r"(logic|bit|reg|wire)", type_of(name)) is not None

    def foreign(name, here):
        return any(d is not None and (d not in m.domains or not m.same_clock(d, here)) for d in dom.get(name, ()))

    def registered(name):
        s = storage.get(name)
        return (s is not None and s.kind == "reg") or (name in ports and ports[name].dir == "input")

    def two_stage(bid, src) -> str | None:
        """Name of the second-stage register if the 2 stages receiving src are right."""
        here = seqs[bid]["domain"]
        assigns, uses = scans[bid]
        reads = uses.get(src, [])
        if len(reads) != 1:
            return None
        first, guards = reads[0]
        if first is None or guards or first.rhs != src or first.lhs is None or not first.nonblocking:
            return None
        q1 = first.lhs
        if q1 in ports or q1 in other_reads or sum(a.lhs == q1 for a in assigns) != 1:
            return None
        second = [(b, a, g) for b, (_, u) in scans.items() for a, g in u.get(q1, [])]
        if len(second) != 1:
            return None
        b2, a2, g2 = second[0]
        if a2 is None or g2 or a2.rhs != q1 or a2.lhs is None or a2.lhs == q1 or seqs[b2]["domain"] != here:
            return None
        q2 = a2.lhs
        if not a2.nonblocking or sum(a.lhs == q2 for a in assigns) != 1:
            return None
        return q2

    allowed: set[tuple[str, str]] = set()
    refused: dict[tuple[str, str], str] = {}
    warnings: list[tuple[str, str]] = []
    synced: dict[tuple[str, str], set] = {}   # (domain, synchronized 1-bit signal) → domains of the original signal
    for b in m.blocks:
        if b["kind"] == "cdc_sync":
            synced[b["dst_domain"], b["dst"]] = set(dom.get(b["src"], ())) or {b.get("src_domain")}

    def same_source(data: set, enable: set) -> bool:
        """Whether the original signals of data and permission signal are in the same clock group (asynchronous inputs among themselves allowed)."""
        return all(d == e or (d in m.domains and e in m.domains and m.same_clock(d, e)) for d in data for e in enable)
    crossing = [(bid, r) for bid, b in seqs.items() for r in b.get("reads", []) if foreign(r, b["domain"]) and registered(r)]
    for bid, r in crossing:
        if one_bit(r) and (q2 := two_stage(bid, r)):
            allowed.add((bid, r))
            synced[seqs[bid]["domain"], q2] = set(dom.get(r, ()))
    for bid, r in crossing:
        if (bid, r) in allowed:
            continue
        mark = next((c for c in seqs[bid].get("crossing", []) if c.get("signal") == r), None)
        if mark is None:
            continue
        if mark.get("method") == "stated":
            allowed.add((bid, r))
            warnings.append((bid, f"{r} is read without synchronization because the specification states it"))
        elif mark.get("method") == "gray":
            if two_stage(bid, r):
                allowed.add((bid, r))
                warnings.append((bid, f"Gray code crossing: check that {r} changes only one bit at a time"))
            else:
                refused[bid, r] = "gray needs two stages `q1 <= src;` and `q2 <= q1;`, with q1 read nowhere else"
        elif mark.get("method") == "qualified":
            en = mark.get("enable")
            reads = scans[bid][1].get(r, [])
            source = synced.get((seqs[bid]["domain"], en))
            if source is None or not same_source(set(dom.get(r, ())), source):
                refused[bid, r] = f"the enable({en}) of qualified must be a signal from the same clock group as {r}, synchronized in two stages (or a dst of cdc_sync)"
            elif not reads or not all(any(en in _conjuncts(g) for g in guards) for _, guards in reads):
                refused[bid, r] = f"every place reading {r} must be inside the true branch of `if ({en} ...)`"
            else:
                allowed.add((bid, r))
    return allowed, refused, warnings
