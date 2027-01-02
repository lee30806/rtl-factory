"""External TB correction: fix the SPEC based on external testbench results. The runner reruns the pipeline with the corrected SPEC.

The external testbench is the final criterion of the design. The SPEC is corrected in two cases.
- external_fail: all candidates failed the external TB. The behavior the external TB expects is not defined by the SPEC or defined differently.
- internal_mismatch: a candidate passed the external TB but internal verification (Verifier tests, Arbiter verdict) did not pass it.
  The internal tests read the SPEC differently from the external criterion.
The corrected SPEC is the basis on which the pipeline rebuilds RTL and internal tests from scratch, so mismatches with internal verification are resolved too.
For every changed requirement a reason (`changes.json`) and a section 10 `[SPEC review alarm]` are left.
Neither the reference RTL nor any grading file (testbench, expected-value files, raw logs) is given: only which part of the grading failed (failure_summary).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from experiments.bench.common.schema import BenchItem
from experiments.bench.common.to_spec import attachment_inputs, strip_prompt_appendix, undeclared_edge_errors, with_prompt_appendix
from pipeline.agents import roles as roles_mod, spec_writer
from pipeline.agents.task import PROVIDED_NOTE, RUNS, Task, TaskResult, provided_files, run_task
from pipeline.spec.parse import REVIEW_ALARM, load as load_spec

OUT = "out/spec.md"
CHANGES = "out/changes.json"
ALARM = REVIEW_ALARM
_SECTION_REF = re.compile(r"(?i:section)\s+(?:10|[1-9])(?!\d)")   # fixes in places without IDs such as tables and body text

_HOST_DATASET_PATH_RE = re.compile(
    r"/(?:[^\s\"'`()\[\]{}:;,]*/)*(?:datasets|ChipVerilog|Des|RealBench|RTLLM|cvdp_datasets)(?:/[^\s\"'`()\[\]{}:;,]*)*"
)


_FAIL_LINE = re.compile(r"fail|error|mismatch|expected|incorrect|timed? ?out|undefined|not defined", re.I)
_SOURCE_ECHO = re.compile(r"^\s*(?:\d*\s*\||\^|>|WARNING|INFO|DEBUG)|\$readmem")
_HOST_DIR = re.compile(r"(?:/[^\s:'\"()]+)*/(?=[^\s/:'\"()]+)")
_NUMBER = r"-?(?:0x[0-9a-fA-F]+|\d+)"
_PLAIN_ASSERT = re.compile(rf"^assert {_NUMBER} (?:==|!=|<=?|>=?) {_NUMBER}$")
SUMMARY_CHARS = 4000


def failure_lines(text: str) -> str:
    """Lines of a grading log that say what failed. Echoed testbench source, warnings and host directories are left out."""
    out = []
    for line in text.splitlines():
        stripped = line.strip().removeprefix("E ").strip()
        if not _FAIL_LINE.search(stripped) or _SOURCE_ECHO.search(line):
            continue
        if stripped.startswith("assert ") and not _PLAIN_ASSERT.match(stripped):   # a source line of the test
            continue
        out.append(_HOST_DIR.sub("", stripped))
    return "\n".join(dict.fromkeys(out))


def failure_summary(result: dict[str, Any]) -> str:
    """Which part of the grading failed: failed tests, mismatching outputs, cycles, expected and actual values. No testbench source or data files."""
    parts = []
    if result.get("failed_tests"):
        parts.append("failed tests: " + ", ".join(map(str, result["failed_tests"])))
    diagnosis = sanitize_log_text(str(result.get("diagnosis") or ""))
    if result.get("failed_tests"):   # already listed above; what follows it may be a source line of the test
        diagnosis = re.sub(r"^failed tests \[.*?\]\.\s*", "", diagnosis)
    if diagnosis:
        parts.append(" | ".join(p for p in diagnosis.split(" | ") if not p.startswith("assert ") or _PLAIN_ASSERT.match(p)))
    if not diagnosis or result.get("stage") == "compile":
        parts.append(failure_lines(sanitize_log_text(str(result.get("log_tail") or ""))))
    if result.get("unproven_outputs"):
        parts.append("outputs not proven equivalent: " + ", ".join(map(str, result["unproven_outputs"])))
    return "\n".join(p for p in parts if p)[:SUMMARY_CHARS] or f"failed at stage {result.get('stage') or 'unknown'} with no further detail"


def sanitize_log_text(text: str, item: BenchItem | None = None) -> str:
    """Mask the reference RTL (reference_rtl) and host dataset paths in log text with <REDACTED_REF> to block leakage."""
    if not text:
        return text
    if item is not None:
        for ref_p in (item.reference_rtl or []):
            candidates = {str(ref_p), str(Path(ref_p).resolve()), str(Path(ref_p).parent), str(Path(ref_p).resolve().parent)}
            for p_str in sorted(candidates, key=len, reverse=True):
                if p_str and p_str != ".":
                    text = text.replace(p_str, "<REDACTED_REF>")
    return _HOST_DATASET_PATH_RE.sub("<REDACTED_REF>", text)


SITUATION = {
    "external_fail": "All candidates failed the external testbench.",
    "internal_mismatch": "Some candidates passed the external testbench, but the pipeline's internal verification (Verifier tests, Arbiter verdicts) did not "
                         "pass them. The internal tests read the SPEC differently from the external reference. `internal.json` contains the internal verification's review "
                         "items and the candidates that passed the external testbench.",
}

TASK = """\
# Task: fix the SPEC from external testbench results ({top})

You are the SpecWriter agent of an RTL generation pipeline. RTL candidates built from `spec.md` alone were graded with this design's external testbench.
{situation}
The external testbench is the final reference for this design. You are not shown it: you are told which part of it failed. Write to `{out}` the whole SPEC fixed
so that it pins down the behavior those failures show to be expected.
With the fixed SPEC, the pipeline rebuilds the RTL and internal tests from scratch.

## Core principles (full isolation & SPEC-First & no external exploration/web search)
1. **Accessing the file system outside the working directory and searching for reference RTL are absolutely forbidden (Zero-Leakage Isolation)**:
   - Apart from the local files provided inside the current working directory (`.`) (`spec.md`, `prompt.txt`, `header.sv`, `tables.md`, `template.md`, `candidates/`, `cells/`, `internal.json`), exploring or reading the parent directory (`..`) or the host file system (e.g. `/Users/...`, `build/datasets/...`, original reference RTL files) is strictly forbidden.
   - Infer the expected behavior deductively, based only on `prompt.txt` and the failure reports (`candidates/c<k>/result.json`) provided in the working directory.
2. **Web search and external reverse engineering are absolutely forbidden (NO WebSearch / NO WebFetch)**:
   - Never call web search or external network tools such as `search_web`, `WebSearch` or `WebFetch`.
3. **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints)**:
   - **When the SPEC requirements conflict with the IR schema or static lint rules, always specify the SPEC requirements with top priority.**
   - Do not arbitrarily reduce to constants or omit dynamic resets (e.g. `except_prefix` branches) or special control behavior required by the failure reports out of concern for the constraints of downstream tools or the IR schema.

## Inputs
- `spec.md`: the current SPEC
- `prompt.txt`: the original natural-language specification. `header.sv`: the module header. `tables.md`: the section 2–4 tables
- `template.md`: the SPEC authoring template (format rules)
- `candidates/c<k>/rtl/`: candidate RTL
- `candidates/c<k>/result.json`: the grading result. `failure` names what failed: failing tests or checks, output signals, cycles, and expected and actual values where grading reports them.
  `trace`, if present, lists the values at the design's own ports around the failure
- `internal.json`: the pipeline result status, the review items (`review`: codes and messages), and the candidates that passed the external testbench

## What to do
1. Read `failure` of every failed candidate: which output, at which cycle or check, what was expected and what came out.
2. Compare that with the SPEC sentences and `prompt.txt` to determine the cause: the SPEC does not define it, it can be read two ways, it defines it differently from what grading expects,
   or the internal tests read the SPEC differently.
   A `JUDGMENT` review item records a ruling on who is wrong: for `spec_wrong`, fix the requirements it names first; for `code_wrong`, keep the requirements it names;
   for `undetermined`, pick one of the listed assumptions that no earlier `{alarm}` item changed and change it.
   `changes_that_made_grading_worse` in `internal.json`, if present, lists changes already tried from this same SPEC that moved away from passing: do not make them again.
3. Starting from `spec.md`, fix or add the relevant requirements, timing, exceptions and scenarios.
   Follow the expected behavior even if it differs from standard practice (latency cycle counts, synchronizer stage counts, toggle phase, values right after reset, etc.).
   Fix sentences the internal tests read differently so they can be read only one way.
   When you change a requirement, change every other sentence, table row and example that states the same matter, section 9 in particular: a
   SPEC whose section 9 still asks for the old behavior cannot be implemented.
   For latency, derive the register stage count from the processing steps in `prompt.txt` and check it against the failing cycles; describe clock edges and stage counts
   concretely, not as "next cycle".
4. In section 10, for each changed requirement add `- Q-xx {alarm} changed <requirement ID> based on the external testbench: <what and how>. Evidence: <failed test or signal, cycle, expected value>`,
   numbering after the existing questions. If you followed behavior that differs from standard or looks like a testbench defect, record that judgment too.
5. Write the changes and fix rationale to `{changes}` as a JSON array. One item has the form below. Each entry of `reqs` is a requirement ID, a scenario ID (`SC-xx`) or a question ID (`Q-xx`) that exists in the fixed SPEC. For a change to a place without an ID (a table or sentence), use the section number, such as `"section 2"` or `"section 9"`.
   {{"reqs": ["changed or added requirement ID"], "before": "previous sentence (empty string if newly added)", "after": "new sentence",
    "evidence": "basis in the failure report (test or signal, cycle, expected value)", "reason": "fix rationale (which cause from step 2, and why it is fixed this way)"}}
6. Fix until `python3 tools/pl.py spec_gate {out} --tables tables.md --top {top}` gives `"ok": true`.

## Rules
- Write the SPEC text in English, even when the inputs are in another language (section names, requirement levels and markers are parsed literally).
- Do not create or modify files other than `{out}` and `{changes}`. Never modify `spec.md` in place; write the complete revised SPEC only to `{out}` and the change log only to `{changes}`.
- Keep the section 3 ports (name, direction, type) and section 4 parameters exactly as in `tables.md`. However, if the failure reports or `prompt.txt` show a different reset synchronicity (`synchronous`/`asynchronous`) or reset polarity (`high`/`low`) than section 2, fix the reset synchronicity/polarity in the section 2 table as well.
- Write requirements as values and cycles observed at the ports. Do not copy the candidate RTL's code structure. Write internal structure only where `prompt.txt` states it explicitly.
- Fine timing (edge detection, pulses, flag valid windows): describe a pulse that grading checks right after a particular clock edge (e.g. the falling edge) as a synchronous registered output held for 1 cycle from the clock edge that sampled the input transition, and do not put unnecessary 2-stage shift register delays or glitch-prone combinational outputs into the requirements.
- An edge of a named signal that `prompt.txt` states stays that edge; do not turn it into sampling by the main clock. When that edge writes state, section 2
  needs a domain row with that signal as clock port (reset port `none`) and section 3 gives the signal that domain.
- A latency or signal duration must agree with `cells/timing.md` when it is present.
- Do not change requirements unrelated to the failures.
"""


def make_task(item: BenchItem, trigger: str, spec_path: Path, tables: str, header_text: str,
              candidates: dict[str, dict[str, Any]], internal: dict[str, Any]) -> Task:
    """candidates: {"c0": {"rtl": [Path], "result": grading result dict}}. Of the result only failure_summary reaches the agent."""
    inputs: dict[str, str | Path] = {
        "spec.md": strip_prompt_appendix(Path(spec_path).read_text(encoding="utf-8")),   # with an appendix the agent writes section 10 items after it
        "prompt.txt": item.prompt_text,
        "header.sv": header_text,
        "tables.md": tables,
        "template.md": spec_writer.TEMPLATE,
        "internal.json": json.dumps(internal, ensure_ascii=False, indent=1),
    }
    inputs.update(attachment_inputs(item.attachments))
    inputs.update(provided := provided_files(item.cells, item.incdirs))
    for ck, c in candidates.items():
        for f in c["rtl"]:
            inputs[f"candidates/{ck}/rtl/{Path(f).name}"] = Path(f)
        r = c["result"]
        report = {k: r[k] for k in ("pipeline_ok", "ok", "stage", "status") if r.get(k) is not None}
        if not r.get("ok"):
            report["failure"] = failure_summary(r)
        if r.get("trace"):
            report["trace"] = r["trace"]
        inputs[f"candidates/{ck}/result.json"] = sanitize_log_text(json.dumps(report, ensure_ascii=False, indent=1), item)
    text = TASK.format(top=item.top, situation=SITUATION[trigger], out=OUT, changes=CHANGES, alarm=ALARM)
    text += PROVIDED_NOTE if provided else ""
    return Task("spec_writer", f"bench_extfix/{item.id}", text, inputs=inputs, outputs=[OUT, CHANGES], write_scope=["out/"])


def _section9(text: str) -> str:
    m = re.search(r"^## 9\..*?(?=^## 10\.|\Z)", text, re.M | re.S)
    return " ".join(m.group(0).split()) if m else ""


def check(top_l1: dict, prev_text: str, item: BenchItem | None = None, internal: dict | None = None):
    """SPEC gate, whether the SPEC changed, whether there are reasons (changes.json) and review alarms, and no leak of host dataset paths."""
    spec_check = spec_writer.check(top_l1, prev_text, allow_domain_refine=True)

    def _check(work: Path) -> list[str]:
        errs = spec_check(work)
        try:
            changes_raw = (work / CHANGES).read_text(encoding="utf-8")
            changes = json.loads(changes_raw)
        except (OSError, json.JSONDecodeError) as e:
            return errs + [f"cannot read the change reasons ({CHANGES}): {e}"]
        if not isinstance(changes, list) or not changes:
            return errs + [f"{CHANGES} must be a JSON array with at least one change"]
        try:
            spec_raw = (work / OUT).read_text(encoding="utf-8")
            spec = load_spec(work / OUT)
        except (OSError, UnicodeDecodeError):
            return errs
        errs += undeclared_edge_errors(work / OUT)
        for doc_name, doc_txt in ((OUT, spec_raw), (CHANGES, changes_raw)):
            if _HOST_DATASET_PATH_RE.search(doc_txt):
                errs.append(f"isolation violation (Zero-Leakage): {doc_name} contains a reference to a host dataset or reference RTL path")
            elif item is not None:
                for ref_p in (item.reference_rtl or []):
                    if str(ref_p) in doc_txt or str(Path(ref_p).resolve()) in doc_txt:
                        errs.append(f"isolation violation (Zero-Leakage): {doc_name} contains an absolute path of the reference RTL")
                        break
        blames_9 = any(r.get("code") == "JUDGMENT" and re.search(r"(spec|structure)_wrong", r.get("message", "")) and re.search(r"(?i)section 9", r.get("message", ""))
                       for r in (internal or {}).get("review", []))
        if blames_9 and _section9(spec_raw) == _section9(prev_text):
            errs.append("a JUDGMENT names section 9 as part of the cause, but section 9 is unchanged: fix it together with the requirements")
        known = {r.id for r in spec.requirements} | {x["id"] for x in spec.scenarios + spec.questions}
        known |= set(re.findall(r"^###\s+(SC-\d+)\b", spec_raw, re.M))   # scenarios whose title omits normal/corner
        for i, c in enumerate(changes):
            if not isinstance(c, dict):
                errs.append(f"{CHANGES}[{i}] is not an object")
                continue
            if not c.get("reqs"):
                errs.append(f"{CHANGES}[{i}]: no changed requirement ID (reqs)")
            errs += [f"{CHANGES}[{i}]: requirement {r} is not in the fixed SPEC" for r in c.get("reqs") or []
                     if r not in known and not _SECTION_REF.match(str(r))]
            for k in ("after", "evidence", "reason"):
                if not str(c.get(k, "")).strip():
                    errs.append(f"{CHANGES}[{i}]: {k} is empty")
        if not any(ALARM in q["text"] for q in spec.questions):
            errs.append(f"section 10 has no `- Q-xx {ALARM} ...` item (one per changed requirement)")
        return errs
    return _check


def _agree_with_timing(item: BenchItem, task: Task, res: TaskResult, cfg, agent_work: Path, run_root, isolate: bool, header_text: str, gate) -> TaskResult:
    """One more revision when the revised SPEC states timing that disagrees with the measured timing of the provided modules.
    Only timing is reviewed: other differences from the original may be what external grading asks for."""
    from experiments.bench.common.to_spec import review_spec
    draft = Path(res.outputs[OUT]).read_text(encoding="utf-8")
    findings = [f for f in review_spec(item, draft, header_text, cfg, agent_work.with_name(f"{agent_work.name}-timing"), run_root, isolate)
                if f["kind"] == "timing"]
    if not findings:
        return res
    again = Task(task.role, task.name, task.text + "\n## Timing\n`previous_revision.md` is your revision and `review.json` lists where its timing disagrees "
                 "with `cells/timing.md`. Correct those and keep the rest.\n",
                 inputs={**task.inputs, "previous_revision.md": draft, "review.json": json.dumps({"findings": findings}, ensure_ascii=False, indent=1)},
                 outputs=task.outputs, write_scope=task.write_scope)
    again.isolate = task.isolate
    fixed = run_task(cfg, again, agent_work.with_name(f"{agent_work.name}-retime"), check=gate, retries=1, run_root=run_root)
    if not fixed.ok:
        return res
    fixed.attempts += res.attempts
    return fixed


def revise_spec(item: BenchItem, work_dir: Path, trigger: str, spec_path: Path, top_l1: dict, tables: str, header_text: str,
                candidates: dict[str, dict[str, Any]], internal: dict[str, Any], roles: roles_mod.Roles,
                isolate: bool = True) -> tuple[Path | None, list[dict], list[str], TaskResult]:
    """Correct the SPEC and write work_dir/spec.md. Returns (corrected SPEC or None, reasons, errors, run result)."""
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    task = make_task(item, trigger, spec_path, tables, header_text, candidates, internal)
    task.isolate = isolate
    cfg = roles.agents.get("spec_writer") or roles.agents.get("verifier")
    if isolate:
        key = hashlib.sha256(str(work_dir).encode()).hexdigest()[:8]
        agent_work, run_root = RUNS / f"bench-extfix-{item.id}-{key}", RUNS
    else:
        agent_work, run_root = work_dir / "agent_work", None
    prev = strip_prompt_appendix(Path(spec_path).read_text(encoding="utf-8"))
    res = run_task(cfg, task, agent_work, check=check(top_l1, prev, item=item, internal=internal), retries=roles.limits.get("agent_retries", 2), run_root=run_root)
    if not res.ok:
        return None, [], res.errors, res
    if "cells/timing.md" in task.inputs:
        res = _agree_with_timing(item, task, res, cfg, agent_work, run_root, isolate, header_text, check(top_l1, prev, item=item, internal=internal))
    out = work_dir / "spec.md"
    out.write_text(with_prompt_appendix(Path(res.outputs[OUT]).read_text(encoding="utf-8"), item.prompt_text), encoding="utf-8")
    changes = json.loads(Path(res.outputs[CHANGES]).read_text(encoding="utf-8"))
    (work_dir / "changes.json").write_text(json.dumps(changes, ensure_ascii=False, indent=1), encoding="utf-8")
    errs = spec_writer.gate(out, top_l1, allow_domain_refine=True)
    if not errs:
        from pipeline.importer import spec_tables
        from pipeline.spec.l1 import block_top_l1
        final_l1, _ = block_top_l1(load_spec(out))
        (work_dir / "top.l1.json").write_text(json.dumps(final_l1, ensure_ascii=False, indent=2), encoding="utf-8")
        (work_dir / "tables.md").write_text(spec_tables.tables_md(final_l1), encoding="utf-8")
    return (out if not errs else None), changes, errs, res
