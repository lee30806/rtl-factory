"""동기화 셀 없이 다른 클럭 그룹(또는 비동기 입력)의 값을 seq 블록이 읽어도 되는, 널리 쓰는 안전한 형태.

- 2단 플립플롭 (자동 인식): 1비트 레지스터나 입력을 `q1 <= src;`로만 받고, q1은 같은 도메인의 `q2 <= q1;`에만 쓴다.
- 그레이 코드 (블록의 crossing 표시 `gray`): 같은 2단 형태의 여러 비트 레지스터. 그레이 코드인지는 확인하지 못해 경고를 남긴다.
- 허가 신호 (crossing 표시 `qualified`, `enable`): src를 읽는 모든 곳이 동기화한 enable이 1일 때만 실행되는 if 안에 있다.

그 밖의 교차는 V8이 그대로 거절한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pyslang

from pipeline.ir.model import Module


@dataclass
class _Assign:
    lhs: str | None          # 이름 하나에 대한 대입이면 그 이름
    rhs: str | None          # 오른쪽이 이름 하나면 그 이름
    node: object
    guards: tuple            # 이 문장을 감싼 if의 조건식 (참 가지만)
    nonblocking: bool = True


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
    """seq 조각의 대입문과, 신호마다 읽는 곳(대입의 오른쪽·첨자, 조건식)의 (대입문 또는 None, 감싼 조건) 목록."""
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
            if a.lhs is None:   # 첨자나 이어 붙인 왼쪽: 대상이 아닌 이름(첨자)은 읽는 것으로 본다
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
    """조건식이 참이면 반드시 참인 이름 (&&로 묶인 항 가운데 이름 하나인 것)."""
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
    """(허용하는 (블록 id, 신호), 표시했지만 조건에 맞지 않는 (블록 id, 신호) → 이유, 경고 (블록 id, 문장))."""
    storage = m.storage()
    ports = {p.name: p for p in m.ports}
    seqs = {b["id"]: b for b in m.blocks if b["kind"] == "seq"}
    scans = {bid: _scan(b.get("body", "")) for bid, b in seqs.items()}
    other_reads = {r for b in m.blocks if b["kind"] != "seq" for r in b.get("reads", [])}
    other_reads |= {r for a in m.assertions for r in a.get("reads", [])} | wired   # wired: 인스턴스에 연결한 넷
    for b in m.blocks:   # reads에 없는 블록 필드의 입력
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
        """src를 받는 2단이 맞으면 2단째 레지스터 이름."""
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
    synced: dict[tuple[str, str], set] = {}   # (도메인, 동기화한 1비트 신호) → 원래 신호의 도메인
    for b in m.blocks:
        if b["kind"] == "cdc_sync":
            synced[b["dst_domain"], b["dst"]] = set(dom.get(b["src"], ())) or {b.get("src_domain")}

    def same_source(data: set, enable: set) -> bool:
        """데이터와 허가 신호의 원래 신호가 같은 클럭 그룹인지 (비동기 입력끼리는 허용)."""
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
        if mark.get("method") == "gray":
            if two_stage(bid, r):
                allowed.add((bid, r))
                warnings.append((bid, f"그레이 코드 교차: {r}가 한 번에 한 비트만 바뀌는지 확인해야 함"))
            else:
                refused[bid, r] = "gray는 `q1 <= src;`와 `q2 <= q1;` 2단이어야 하고 q1은 다른 곳에서 읽지 않음"
        elif mark.get("method") == "qualified":
            en = mark.get("enable")
            reads = scans[bid][1].get(r, [])
            source = synced.get((seqs[bid]["domain"], en))
            if source is None or not same_source(set(dom.get(r, ())), source):
                refused[bid, r] = f"qualified의 enable({en})은 {r}와 같은 클럭 그룹에서 온 신호를 2단 동기화한 것(또는 cdc_sync의 dst)이어야 함"
            elif not reads or not all(any(en in _conjuncts(g) for g in guards) for _, guards in reads):
                refused[bid, r] = f"{r}를 읽는 모든 곳이 `if ({en} ...)`의 참 가지 안에 있어야 함"
            else:
                allowed.add((bid, r))
    return allowed, refused, warnings
