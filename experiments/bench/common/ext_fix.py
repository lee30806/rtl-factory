"""External TB correction: fix the SPEC based on external testbench results. The runner reruns the pipeline with the corrected SPEC.

The external testbench is the final criterion of the design. The SPEC is corrected in two cases.
- external_fail: all candidates failed the external TB. The behavior the external TB expects is not defined by the SPEC or defined differently.
- internal_mismatch: a candidate passed the external TB but internal verification (Verifier tests, Arbiter verdict) did not pass it.
  The internal tests read the SPEC differently from the external criterion.
The corrected SPEC is the basis on which the pipeline rebuilds RTL and internal tests from scratch, so mismatches with internal verification are resolved too.
For every changed requirement a reason (`changes.json`) and a section 10 `[SPEC review alarm]` are left.
The reference RTL (reference_rtl) is not given. Only the external TB and its data files, candidate RTL and grading logs are given.
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Any

from experiments.bench.common.schema import BenchItem
from experiments.bench.common.to_spec import attachment_inputs, strip_prompt_appendix, with_prompt_appendix
from pipeline.agents import roles as roles_mod, spec_writer
from pipeline.agents.task import RUNS, Task, TaskResult, run_task
from pipeline.spec.parse import REVIEW_ALARM, load as load_spec

OUT = "out/spec.md"
CHANGES = "out/changes.json"
ALARM = REVIEW_ALARM
_SECTION_REF = re.compile(r"(?i:section)\s+(?:10|[1-9])(?!\d)")   # fixes in places without IDs such as tables and body text

_HOST_DATASET_PATH_RE = re.compile(
    r"/(?:[^\s\"'`()\[\]{}:;,]*/)*(?:datasets|ChipVerilog|Des|RealBench|RTLLM|cvdp_datasets)(?:/[^\s\"'`()\[\]{}:;,]*)*"
)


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
The external testbench is the final reference for this design. Write to `{out}` the whole SPEC fixed so that it pins down the behavior the external testbench expects.
With the fixed SPEC, the pipeline rebuilds the RTL and internal tests from scratch.

## Core principles (full isolation & SPEC-First & no external exploration/web search)
1. **Accessing the file system outside the working directory and searching for reference RTL are absolutely forbidden (Zero-Leakage Isolation)**:
   - Apart from the local files provided inside the current working directory (`.`) (`spec.md`, `prompt.txt`, `header.sv`, `tables.md`, `template.md`, `tb/`, `candidates/`, `internal.json`), exploring or reading the parent directory (`..`) or the host file system (e.g. `/Users/...`, `build/datasets/...`, original reference RTL files) is strictly forbidden.
   - Infer the expected behavior deductively, based only on the input/output data of the external testbench (`tb/`) and the counterexample/simulation logs (`candidates/c<k>/counterexample.log`, `mismatch_trace.log`, `sim.log`, `result.json`) provided in the working directory.
2. **Web search and external reverse engineering are absolutely forbidden (NO WebSearch / NO WebFetch)**:
   - Never call web search or external network tools such as `search_web`, `WebSearch` or `WebFetch`.
3. **SPEC requirements take top priority (SPEC-First vs Schema/Lint Constraints)**:
   - **When the SPEC requirements conflict with the IR schema or static lint rules, always specify the SPEC requirements with top priority.**
   - Do not arbitrarily reduce to constants or omit dynamic resets (e.g. `except_prefix` branches) or special control behavior required by the external testbench or counterexamples out of concern for the constraints of downstream tools or the IR schema.

## Inputs
- `spec.md`: the current SPEC
- `prompt.txt`: the original natural-language specification. `header.sv`: the module header. `tables.md`: the section 2–4 tables
- `template.md`: the SPEC authoring template (format rules)
- `tb/`: the external testbench and its data files (including expected-value files the testbench reads)
- `candidates/c<k>/rtl/`: candidate RTL. `candidates/c<k>/result.json`: external grading result (`ok`, failed stage, log tail).
  `candidates/c<k>/compile.log`, `sim.log`: compile and simulation logs (only if present)
  `candidates/c<k>/mismatch_trace.log`: per signal, the first mismatch cycle and the inputs, expected values (reference outputs) and actual values in the cycles around it (only if present)
  `candidates/c<k>/counterexample.log`: a counterexample for problems graded by equivalence with the reference without a testbench. The same random inputs are fed to the reference and the candidate,
  giving the first differing cycle and the inputs, expected values and actual values around it (only if present). In this case `tb/` is empty and this counterexample is the basis of the external reference
- `internal.json`: the pipeline result status, the internal verification's review items (`review`: codes and messages), and the candidates that passed the external testbench

## What to do
1. Read what inputs the external testbench applies when, and what outputs it expects when. If it compares with expected-value files, look at those values too.
   For failed candidates, start from the first mismatch in the log (time or cycle, expected value, actual value). If `mismatch_trace.log` or `counterexample.log` is present,
   infer the expected behavior from the input order in the cycles around it (do not guess from counts alone).
2. Compare the difference between the expected behavior and the candidates' behavior with the SPEC sentences to determine the cause: the SPEC does not define it, it can be read two ways, it defines it differently from the external reference,
   or the internal tests read the SPEC differently from the external reference.
3. Starting from `spec.md`, fix or add the relevant requirements, timing, exceptions and scenarios to match the behavior the external testbench expects.
   Follow it as-is even if the external testbench expects behavior that differs from standard practice (latency cycle counts, synchronizer stage counts, toggle phase, values right after reset, etc.).
   Fix sentences the internal tests read differently from the external reference so they can be read only one way.
   - **Rules for inferring fine timing and latency:** precisely analyze the external testbench's input drive time (t_drive), output check time (t_check), and the clock edges between them (t_clk):
     - **Same-cycle/immediately registered check:** if the output is checked right after the first clock edge after driving the input (T_sample) (e.g. at the next falling edge `FallingEdge` or T_sample + eps), the design must register the output as 1 immediately at that clock edge T_sample.
     - **Latency cycle calculation:** if t_check occurs after the K-th rising clock edge from T_sample, the pipeline latency is exactly K cycles.
     - **Avoid 1-cycle latency distortion:** do not use the vague phrase "next cycle"; describe clock edges and register stage counts concretely, as in "registered at clock edge Tn where the input transition is first sampled and held for 1 cycle until Tn+1 (no extra 2-stage flip-flop delay)".
4. In section 10, for each changed requirement add `- Q-xx {alarm} changed <requirement ID> based on the external testbench: <what and how>. Evidence: <file and time, expected value>`,
   numbering after the existing questions. If you followed behavior that differs from standard or looks like a testbench defect, record that judgment too.
5. Write the changes and fix rationale to `{changes}` as a JSON array. One item has the form below. Each entry of `reqs` is a requirement ID, a scenario ID (`SC-xx`) or a question ID (`Q-xx`) that exists in the fixed SPEC. For a change to a place without an ID (a table or sentence), use the section number, such as `"section 2"` or `"section 9"`.
   {{"reqs": ["changed or added requirement ID"], "before": "previous sentence (empty string if newly added)", "after": "new sentence",
    "evidence": "basis in the external testbench (file, time or cycle, expected value)", "reason": "fix rationale (which cause from step 2, and why it is fixed this way)"}}
6. Fix until `python3 tools/pl.py spec_gate {out} --tables tables.md --top {top}` gives `"ok": true`.

## Rules
- Write the SPEC text in English, even when the inputs are in another language (section names, requirement levels and markers are parsed literally).
- Do not create or modify files other than `{out}` and `{changes}`.
- Keep the section 3 ports (name, direction, type) and section 4 parameters exactly as in `tables.md`. However, if the external testbench or `prompt.txt` expects a different reset synchronicity (`synchronous`/`asynchronous`) or reset polarity (`high`/`low`) than section 2, fix the reset synchronicity/polarity in the section 2 table as well.
- Write requirements as values and cycles observed at the ports. Do not copy the candidate RTL's code structure. Write internal structure only where `prompt.txt` states it explicitly.
- Fine timing (edge detection, pulses, flag valid windows): describe a pulse that the external testbench checks right after a particular clock edge (e.g. the falling edge) as a synchronous registered output held for 1 cycle from the clock edge that sampled the input transition, and do not put unnecessary 2-stage shift register delays or glitch-prone combinational outputs into the requirements.
- Do not change requirements unrelated to the external testbench.
"""


def make_task(item: BenchItem, trigger: str, spec_path: Path, tables: str, header_text: str,
              tb_dir: Path, candidates: dict[str, dict[str, Any]], internal: dict[str, Any]) -> Task:
    """candidates: {"c0": {"rtl": [Path], "result": dict, "logs": [Path]}}."""
    inputs: dict[str, str | Path] = {
        "spec.md": strip_prompt_appendix(Path(spec_path).read_text(encoding="utf-8")),   # with an appendix the agent writes section 10 items after it
        "prompt.txt": item.prompt_text,
        "header.sv": header_text,
        "tables.md": tables,
        "template.md": spec_writer.TEMPLATE,
        "tb": Path(tb_dir),
        "internal.json": json.dumps(internal, ensure_ascii=False, indent=1),
    }
    inputs.update(attachment_inputs(item.attachments))
    for ck, c in candidates.items():
        for f in c["rtl"]:
            inputs[f"candidates/{ck}/rtl/{Path(f).name}"] = Path(f)
        res_json = json.dumps(c["result"], ensure_ascii=False, indent=1)
        inputs[f"candidates/{ck}/result.json"] = sanitize_log_text(res_json, item)
        for f in c["logs"]:
            p = Path(f)
            if p.name == "equivalence.log":
                continue
            log_txt = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
            inputs[f"candidates/{ck}/{p.name}"] = sanitize_log_text(log_txt, item)
    text = TASK.format(top=item.top, situation=SITUATION[trigger], out=OUT, changes=CHANGES, alarm=ALARM)
    return Task("spec_writer", f"bench_extfix/{item.id}", text, inputs=inputs, outputs=[OUT, CHANGES], write_scope=["out/"])


def check(top_l1: dict, prev_text: str, item: BenchItem | None = None):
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
        for doc_name, doc_txt in ((OUT, spec_raw), (CHANGES, changes_raw)):
            if _HOST_DATASET_PATH_RE.search(doc_txt):
                errs.append(f"isolation violation (Zero-Leakage): {doc_name} contains a reference to a host dataset or reference RTL path")
            elif item is not None:
                for ref_p in (item.reference_rtl or []):
                    if str(ref_p) in doc_txt or str(Path(ref_p).resolve()) in doc_txt:
                        errs.append(f"isolation violation (Zero-Leakage): {doc_name} contains an absolute path of the reference RTL")
                        break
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


def revise_spec(item: BenchItem, work_dir: Path, trigger: str, spec_path: Path, top_l1: dict, tables: str, header_text: str,
                tb_dir: Path, candidates: dict[str, dict[str, Any]], internal: dict[str, Any], roles: roles_mod.Roles,
                isolate: bool = True) -> tuple[Path | None, list[dict], list[str], TaskResult]:
    """Correct the SPEC and write work_dir/spec.md. Returns (corrected SPEC or None, reasons, errors, run result)."""
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    task = make_task(item, trigger, spec_path, tables, header_text, tb_dir, candidates, internal)
    task.isolate = isolate
    cfg = roles.agents.get("spec_writer") or roles.agents.get("verifier")
    if isolate:
        key = hashlib.sha256(str(work_dir).encode()).hexdigest()[:8]
        agent_work, run_root = RUNS / f"bench-extfix-{item.id}-{key}", RUNS
    else:
        agent_work, run_root = work_dir / "agent_work", None
    prev = strip_prompt_appendix(Path(spec_path).read_text(encoding="utf-8"))
    res = run_task(cfg, task, agent_work, check=check(top_l1, prev, item=item), retries=roles.limits.get("agent_retries", 2), run_root=run_root)
    if not res.ok:
        return None, [], res.errors, res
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


_TB_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_TB_FAIL_TOKEN = re.compile(r"fail|error|mismatch|wrong|incorrect", re.I)


def tb_is_self_checking(text: str) -> bool:
    """Same rule as the official tool (`formal_equivalence.tb_is_self_checking`): a self-checking TB if any string constant (comments removed) can state a failure verdict.
    A TB that only prints is not used by official grading, which goes to equivalence checking, so its results cannot be a basis for Repair or SPEC correction."""
    text = re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))
    return any(_TB_FAIL_TOKEN.search(s) for s in _TB_STRING.findall(text))


def chipverilog_tb_files(item: BenchItem) -> list[Path]:
    """Self-checking TB the official ChipVerilog grading uses for its verdict (*TB*.v / *tb*.v in the reference directory). The reference RTL and print-only TBs are excluded.
    None means a problem graded by equivalence only."""
    if item.eval.kind != "chipverilog" or not item.reference_rtl:
        return []
    des = Path(item.reference_rtl[0]).parent
    ref = {Path(p).resolve().name for p in item.reference_rtl}
    return sorted(f for f in des.glob("*.v") if f.name not in ref and re.search(r"tb|test", f.name, re.I)
                  and tb_is_self_checking(f.read_text(encoding="utf-8", errors="replace")))


def tb_bundle(item: BenchItem, dst: Path, prepare) -> Path:
    """Collect the external TB and data files into dst (with the same adjustments used for grading). The reference RTL is not included."""
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    if item.eval.kind == "chipverilog":
        for f in chipverilog_tb_files(item):
            (dst / f.name).write_bytes(f.read_bytes())
        return dst
    with tempfile.TemporaryDirectory() as tmp:
        prepare(item, [Path(p).resolve() for p in item.eval.tb_files], Path(tmp))
        ref = {Path(p).resolve().name for p in item.reference_rtl}
        for f in Path(tmp).iterdir():
            if f.is_file() and f.name not in ref:
                (dst / f.name).write_bytes(f.read_bytes())
    return dst
