# Fix plan and pipeline consistency review

Written 2026-12-27 against commit a8a2c6d. Sections 1-2 record the plan and the current behaviour. Section 3 lists contradictions found. Section 4 proposes plan changes that are **not yet approved**.

## 1. Plan

| Step | Work | Status |
|---|---|---|
| 0 | Commit the pending fixes (submission contents, environment failures, missing table ports) | Done |
| 1 | Comments, docstrings and documents in English | Done |
| 2-3 | SPEC format and SPEC checks in English | Done |
| 4 | Prompts, messages and reports in English; test that fails on Hangul. Korean *input* stays supported | Done |
| + | Latch check read a freed parse tree (crashes and wrong names) | Done |
| 5 | Compare a few problems before and after the conversion | Not done |
| 6 | Show the test code shipped *inside the problem context* to all stages as examples | Done |
| 6-1 | Keep that test code out of reusable cells and submissions | Done |
| 6-2 | Policy text: provided examples are used, grading files are not (see C1) | Done |
| 6-3 | Agents never receive grading test files; they receive which part failed (see below) | Done |
| 7 | A design rejected before grading gets a revision round from the rejection messages | Done |
| 7-1 | On an external TB failure, judge "SPEC wrong / code wrong / undetermined" before revising the SPEC | Done |
| 8 | Do not show or submit the dataset's broken stand-in part (`_support_stubs.v`) | Open |
| 9 | Provide standard latch and clock gate cells | Open |
| 10 | SPEC lists internal signals named in the prompt (width, registered or not) and checks them | Open |
| 11 | When one rule is revised, recheck the related rules | Open |
| 12 | Fix clock labels of synchronous inputs; tell the Architect the ports of provided parts | Open |
| 13 | Format errors, unreadable input header shapes, `/code` include path | Open |
| 14 | Read the unexplained behaviour failures (55 in the previous analysis) before promising fixes | Open |
| 15 | Rerun once in a new result folder | Open |

Decision (user, 2026-12-27) for step 6-3: Repair and SPEC revision must not be given grading testbench files. From the test result they are given which part failed (failing test or check, output signal, cycle, and expected and actual values where the log reports them). This removes `tb_files` from the failure report and `tb/` from SPEC revision. The full run started the same day was stopped for this reason; its results are not used.

Excluded: tests that require names appearing nowhere in the problem.

Verification for each step: a test that fails before the change and passes after, the full test suite, and a rerun of the affected problems.

Detail of step 7-1: trigger when Repair asks for a SPEC change. The judge sees prompt, SPEC, current code, mismatch and Repair's claim. "SPEC wrong" names the requirement and quotes the prompt. "Code wrong" returns to Repair once per round. "Undetermined" lists unsupported assumptions and varies one that was never changed. No extra revision rounds.

## 2. Stages as the code runs them (benchmark mode, internal Verifier skipped)

| # | Stage | Input | Output / decision |
|---|---|---|---|
| 1 | Header | Problem header; CVDP: HeaderWriter from the prompt; RTLLM: see C4 | Module interface |
| 2 | SpecWriter and SPEC gate | Prompt, tables, attachments | `spec.md`; up to 2 retries; failure ends the problem |
| 3 | Architect | SPEC | Module tree, then frozen |
| 4 | Author (one SystemVerilog candidate) | SPEC, module interface | Code fragments |
| 5 | Validator, emit, lint | Code | Errors go back to the same stage |
| 6 | External TB as verification | Official testbench | Pass, or failure report with diagnosis **and test files** |
| 7 | Repair (up to 3) | SPEC, code, failure report | Patch, or "request SPEC change" which stops the candidate |
| 8 | Grading and golden choice | Candidate RTL | Recorded as the first result (pass@1) |
| 9 | SPEC revision (up to 4 rounds) | SPEC, **full external TB**, candidates, logs | New SPEC; stages 3-8 run again from scratch |

The Arbiter is not part of this mode. In the run in progress: 73 problems started, 82 Repair tasks, 0 Arbiter tasks.

## 3. Contradictions

Update after implementing steps 6-3 and 7-1: C1 (no testbench files or raw logs reach agents), C2 (one rule: the SPEC decides; otherwise request a change) and C3 (judgment stage) are addressed, not yet measured on benchmarks. C7 is settled: the request does not count against the Repair limit. Some RTLLM testbenches print only "Error", so for them the agents get no detail. Sections 2 and 3 below describe the code before this change.

### High

**C1. Grading tests are given to the agents.** Stages 6-7 put the official testbench files into Repair's input (CVDP harness `test_*.py`, RTLLM `testbench.v`, ChipVerilog `*_TB.v`, head of each file), and stage 9 gives the whole testbench to SpecWriter with the instruction to make the SPEC match it, latency counts included. This contradicts step 6-2, the header writer's statement that the testbench is not used, and step 7-1's "no grading files".
Effect: results, **including pass@1** (stage 8 already contains up to 3 such Repairs), measure "fit to the grading test with feedback" and are not comparable with published benchmark numbers. The run in progress is affected.

**C2. Repair has two opposite rules.** `pipeline/agents/repair.py` says the SPEC is the only truth and that undefined behaviour or a SPEC-TB conflict must never be patched. The same prompt, under Inputs, says that for undefined behaviour the test's expected value is correct and must be put into the code. `external_evidence` repeats the second rule.

**C3. Nobody judges "SPEC wrong or code wrong".** Repair's claim is accepted as is. The Arbiter is only called when there is no external TB or when internal Verifiers disagree. With internal Verifiers on, a `spec_ambiguous` verdict on an external failure is also forced to `rtl_wrong` (`scheduler/run.py`, `arbitrate`), so step 7-1 cannot simply reuse that path.

### Medium

**C4. RTLLM interfaces come from the reference design.** All 50 descriptions lack a module header, so ports, types and parameters are read from `verified_*.v`. Elsewhere the code states the reference is never given. Only the interface is taken, and descriptions list the same ports in prose.

**C5. SPEC revision fits symptoms.** Each round changes the sentences the last mismatch touched and keeps unquestioned estimates. Observed on `fpu_add`: four revisions of sign timing and reset wording, the 3-cycle data latency never revisited. Step 11 covers related rules, not never-tested assumptions.

**C6. Step 7 and 7-1 are undefined against each other.** Both act on rejections. Current revision needs a graded candidate, so designs rejected by the Validator get no round (step 7). Step 7-1 acts after grading. A problem can qualify for only one, but the plan does not say which counter each uses.

**C7. Step 7-1 "return to Repair" has no budget.** Repair is limited to 3 per candidate, and a hash-oscillation check can stop it. The plan does not say whether the returned attempt counts.

### Low

**C8. Order of steps 5 and 15.** The full run now in progress was started before step 5 and before steps 6-14. It can serve as the baseline after conversion, but it does not isolate the effect of the conversion, and step 15 will be a further run.

**C9. Docstring of the scheduler.** It describes Arbiter steps on L1 change requests and repeated failures that do not happen in benchmark mode.

### Checked, no contradiction found

CVDP context test files (46 records with `verif/` files) are not byte-identical to any grading file, so step 6 does not leak a grading file by itself. Partial overlap was not checked.

## 4. Proposed plan changes (need approval)

1. C1 is decided (step 6-3). Numbers still come from a loop with failure feedback from the grading test, so reports must say so.
2. Fix C2 by one rule: the SPEC decides; an undefined behaviour or a conflict goes to the judgment of step 7-1, never straight into the code.
3. In step 7-1 add a verdict of its own that is not forced to `rtl_wrong`, one returned Repair that does not count against the limit of 3, and order it after step 7.
4. Add to step 11: after two failed rounds, list estimates never changed (latency, stage count) and require one of them to be re-derived from the prompt.
5. RTLLM (C4): build the header from the description with the HeaderWriter, or state in reports that the interface comes from the reference.

## 5. Plan from the failures of the 2026-12-27 run (approved 2026-12-27, implemented, not measured on benchmarks)

### Rules for every fix

- A fix is a general capability or rule. State the class of designs it covers, not the problem that exposed it.
- No benchmark problem names, signals or values in code, prompts or guides.
- Test it with a new synthetic example, different from the problem that exposed it. The benchmark rerun is a measurement, not the acceptance test.
- If no general form exists, do not fix it; report it.

### Items

| Item | General capability or rule | Class covered | Acceptance test |
|---|---|---|---|
| G1 | An output port may forward a declared clock or reset port unchanged. Gating, division and reading clocks in logic stay forbidden | Designs that pass a clock or reset on to another part | Synthetic design: validate, lint, simulate; gating is still rejected |
| G2 | Judge and Repair treat a failure report as possibly partial or mislabelled: before calling the test wrong, derive the reported expected value from the SPEC for neighbouring cycles and inputs | Any design with latency, any testbench message | Synthetic delayed design with a message naming the wrong input |
| G3 | Give Repair and its judge the candidate's own port trace around the failure. No testbench files, no reference. It reveals test stimulus, so reports must say so | Failures reported only as mismatch counts | Synthetic mismatch: trace holds only DUT ports |
| G4 | When the prompt names a standard and its tables or rules are partial, the SPEC writer lists the missing cases, fills them from the standard and records each as an assumption | Codes, protocols, checksums, encodings | SPEC writer check on a synthetic partial table |

Not fixed: a problem statement that contradicts the graded behaviour. Reports count it as a "problem statement defect"; no rule guesses the reference.

Decision (user, 2026-12-27) for G3: allowed. Showing the stimulus values through the design's own port trace does not break the principle that grading files and the reference are never given.

Implementation: G1 is the port field `forward` (`schema/ir.schema.json`, validator V5, emitter). G2 and G4 are prompt rules (`repair.py`, `arbiter.py`, `to_spec.py`). G3 is `experiments/bench/common/dut_trace.py`: a second simulation of the failed design with a recorder in a copy of its top module.

Limits: G3 gives no trace for ChipVerilog problems graded only by equivalence. G2 and G4 change agent instructions, so only a benchmark run can show their effect. Reports state that the trace exposes testbench stimulus.

## 6. Plan from the harness analysis (approved 2026-12-29)

Sources: an analysis of the valid results of the 2026-12-27 run, and the differences between this repository and an independently changed copy (`../rtl-factory-review`).

| Step | Work | Source | Status |
|---|---|---|---|
| 0 | Pause the run when the API cannot be reached | analysis | Done |
| 1a | A passing structural top counts as passing on the first attempt | copy | Done |
| 1b | A lint-only failure cannot end in an interface change request at once | copy | Done |
| 1c | A grading failure with a stub part does not revise the SPEC | copy | Done |
| 1d | Prompt lines: fix lint in the code; never edit `spec.md` in place | copy | Done |
| 1e | The judge accepts question and scenario IDs | analysis | Done |
| 1f | CVDP exceptions and build errors reach the agents | analysis | Done |
| 1g | The port trace is recorded in the design, not in its wrapper | analysis | Done |
| 1h | A timed-out simulation is stopped with all its processes | analysis | Done |
| 2 | Tool defects (generator, grading tool) stop SPEC revision and are counted apart | analysis | Done |
| 3 | Judge and Repair see the module structure; a "structure wrong" verdict; `code_wrong` keeps the SPEC | analysis | Done |
| 4 | Provided files to be modified are authored; continue from the best result; break identical repeats; a design rejected before grading gets a round | analysis, step 7 | Done |
| 5 | Context test code shown (step 6); port trace to SPEC revision; memory initial values; grader front end in lint | analysis | Done |

Not taken from the copy: "accept a passing grade despite lint warnings". The grading test is not run when a fragment has lint errors, so the branch is unreachable for SystemVerilog-only runs, and with Python designs it would override a translator check mismatch.

Decisions: the port trace also goes to SPEC revision (same principle as G3). Rewriting the module header after an interface failure is on hold until the effect of step 5 is measured.

Verification: a failing test before each change, then the full suite. One benchmark rerun after all steps.

How the steps were done: a ruling of `code_wrong` or `structure_wrong` rebuilds from the same SPEC with the failure as feedback, not twice in a row. A grading failure that does not move after a Repair asks for a ruling. A Repair that raises the mismatch count is undone, and a candidate that never passes is graded at its best revision. Test files shipped inside a CVDP problem context are examples in the prompt. Lint also compiles with Icarus Verilog; Yosys is not added.
