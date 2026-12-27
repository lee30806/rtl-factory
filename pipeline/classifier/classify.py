"""Classifier: split failures into types and decide where to handle them.

There are three kinds of input. All are classified deterministically.
- Validator results (`Issue`)
- Verify results (`Finding`). Reports of tools outside the pipeline (Superlint, DCLint, etc.) are converted to the same format and fed in.
- patches rejected by the patch tool

lint results are mapped to IR nodes by the Emitter source map. Lines of LLM-written content (`fragment` items) go to Repair,
skeleton lines are treated as generator bugs and sent to a person.

Of the 11 failure types the four below cannot be determined from a single tool result; the scheduler attaches them from loop history or agent verdicts
(P4): suspected expected value error, suspected child module cause, disagreement between Verifiers, disagreement between candidates.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from pathlib import Path

from pipeline.patch.apply import writable

# type: (description, where handled)
TYPES = {
    "schema":                 ("schema violation", "retry"),           # retry the same agent
    "ir_semantic":            ("IR semantic error", "repair"),
    "lint_fragment":          ("lint error inside a fragment", "repair"),
    "lint_skeleton":          ("lint error in the skeleton", "human"),       # generator bug
    "sim_mismatch":           ("sim mismatch", "repair"),           # after N failures the scheduler escalates to the Arbiter
    "tb_error":               ("TB execution error", "verifier"),
    "expectation_suspect":    ("suspected expected-value error", "arbiter"),
    "child_suspect":          ("child module suspected", "human"),
    "interface_change":       ("interface change needed", "architect"),
    "verifier_disagreement":  ("disagreement between Verifiers", "arbiter"),
    "candidate_disagreement": ("disagreement between candidates", "verifier"),
}
_L1 = {"module", "role", "params", "domains", "power_domains", "ports", "instances"}
_SECTIONS = _L1 | {"types", "signals", "blocks", "connections", "functions", "assertions"}
_USAGE_RULES = {"UNUSEDSIGNAL", "UNUSED", "UNDRIVEN", "UNUSEDPARAM"}


@dataclass(frozen=True)
class Classified:
    type: str
    route: str
    module: str | None
    node: str | None      # target IR node. Repair only needs to fix this node
    message: str
    source: dict          # original result (Issue, Finding, rejected patch)

    @classmethod
    def of(cls, type_: str, module, node, message, source) -> "Classified":
        src = asdict(source) if is_dataclass(source) else dict(source)
        return cls(type_, TYPES[type_][1], module, node, message, src)


def classify_issues(module: str, issues) -> list[Classified]:
    """Validator results. Warnings are not failures and are skipped."""
    out = []
    for i in issues:
        if i.severity != "error":
            continue
        t = "schema" if i.stage == "V1" else "interface_change" if i.stage == "V11" else "ir_semantic"
        out.append(Classified.of(t, module, i.node, f"[{i.stage}] {i.message}", i))
    return out


def locate(sourcemap: list[dict], line: int) -> tuple[str | None, bool]:
    """Emitted line → (narrowest IR node, whether it is LLM-written content)."""
    hits = [e for e in sourcemap if e["start"] <= line <= e["end"]]
    frags = [e for e in hits if e.get("fragment")]
    pick = frags or hits
    if not pick:
        return None, False
    best = min(pick, key=lambda e: e["end"] - e["start"])
    return best["node"], bool(frags)


def py_line(sourcemap: list[dict], line: int) -> int | None:
    """Emitted line → line within the Python fragment (when it is a fragment of a `lang: py` module)."""
    hits = [e for e in sourcemap if "py_line" in e and e["start"] <= line <= e["end"]]
    return min(hits, key=lambda e: e["end"] - e["start"])["py_line"] if hits else None


def classify_findings(findings, sourcemaps: dict[str, list[dict]], roles: dict[str, str]) -> list[Classified]:
    """Verify results and external reports. The keys of `sourcemaps` and `roles` are module names (the emitted file is `<module>.sv`)."""
    out = []
    for f in findings:
        if f.severity not in ("error", "warning"):
            continue
        if f.tool == "sva":
            # IR SVA failure: assert means the RTL breaks design intent (Repair), assume means the test input breaks the assumption (Verifier)
            t = "tb_error" if f.rule == "SVA_ASSUME" else "sim_mismatch"
            out.append(Classified.of(t, Path(f.file).stem if f.file else None, f.message.split(" ", 1)[0],
                                     f"{f.test}: [SVA] {f.message}" if f.test else f"[SVA] {f.message}", f))
            continue
        if f.tool == "cocotb":
            # T1_INIT: results differ with initial values. An RTL problem such as a register missing reset.
            t = "sim_mismatch" if f.rule in ("AssertionError", "T1_INIT") else "tb_error"
            out.append(Classified.of(t, None, None, f"{f.test}: {f.message}" if f.test else f.message, f))
            continue
        module = Path(f.file).stem if f.file else None
        if module not in sourcemaps or f.line is None:
            # results on files not emitted (standard cells, hand-written code) or without a location
            out.append(Classified.of("lint_skeleton", module if module in sourcemaps else None, None,
                                     f"[{f.tool} {f.rule}] {f.message}", f))
            continue
        node, frag = locate(sourcemaps[module], f.line)
        msg = f"[{f.tool} {f.rule}] {f.message}"
        if frag and (pl := py_line(sourcemaps[module], f.line)) is not None:
            msg += f" (Python fragment line {pl})"
        if not frag:
            t = "lint_skeleton"
        elif writable(roles.get(module, ""), node):
            t = "lint_fragment"
        elif node.startswith("ports/") and f.rule in _USAGE_RULES and roles.get(module) == "module":
            t = "ir_semantic"  # fix the side that reads or drives the port (block, connection)
        else:
            t = "interface_change"  # a frozen L1 value (port type, reset value, etc.) is the cause
        out.append(Classified.of(t, module, node, msg, f))
    return out


def classify_rejections(module: str, rejected: list[dict]) -> list[Classified]:
    """Patch rejected by the patch tool. If it tried to fix L1 or the freeze scope, treat it as an interface change request."""
    out = []
    for r in rejected:
        p = r.get("patch") or {}
        target = p.get("target") if isinstance(p, dict) else None
        section = target.split("/", 1)[0] if isinstance(target, str) else None
        # a real section this role cannot write is an interface change request. A typo or missing section is a format error.
        frozen = section in _L1 or "frozen" in r["reason"] or (r["reason"].startswith("outside the write scope") and section in _SECTIONS)
        out.append(Classified.of("interface_change" if frozen else "schema", module, target, r["reason"], r))
    return out
