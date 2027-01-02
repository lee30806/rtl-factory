"""Pipeline scheduler. The control flow is deterministic; agents run headless, one task at a time.

    SPEC check → Block Top L1 → Architect (module tree, frozen) → Verifier candidates (reference model, tests) and differential check
    → Author candidates per module (fragment language sv/py per candidate) → candidates with the same number are bundled
       [Validator → emit → E1 → (py modules) translator check → E2 (tests of every Verifier)]
       Translator check failure or lint error in the skeleton (outside fragments): a generator bug, so the candidate stops without Repair and a review item is left
       Failure: classify → Repair (patch) of the suspect module (the module of the instance driving the mismatched output) → again from the Validator
             (limit, IR hash oscillation detection. If Repair points at a sibling module, hand over to that module's Repair)
             If Repairs keep handing the cause to each other (conflict), wait for a Design-lead decision: name the module to fix (only its Repair, no sibling hand-over)
             or restructure with the Architect (rebuild the module tree from the conflict history and restart from Author. Block Top L1 and Verifier tests stay)
             If failed tests increase after a Repair named by the lead, that Repair is reverted and the lead is asked again
             Fails in only some Verifiers → Arbiter (Repair if rtl_wrong, wait for human approval if test_wrong, review item if ambiguous)
             If the same test still fails for the same reason after two Repairs, the Arbiter rules on each failed Verifier before the limit
             If Repair requests an L1 change, the Arbiter first rules on each failed Verifier (test_wrong: wait for approval of the new expectation,
             ambiguous: review item, rtl_wrong: leave the L1 change request as a review item and stop the candidate)
    → bundle selection (all modules pass, few Repairs, few lint findings) and differential check between Author candidates → integration (E1, E2) → final report

If SPEC section 9 says `Implementation kind: simulation model`, none of the above runs: only Verifier testbench → Author behavioral model → iverilog verdict → Author fixes (limited)
(`agents/sim_model.py`). No IR, synthesis or Architect.

State is saved to `state.json` after every step. Parallel candidates and agent tasks save to their own files (`modules/`, `tasks/`). After a forced stop, rerunning the same command skips finished steps and
finished agent tasks and continues. Agent working directories live outside the repository and are isolated from each other.

    python3 -m pipeline.scheduler.run <spec.md> --run-dir <dir> [--roles config/roles.json] [--cells <standard cell.sv>...]
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import random
import re
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from pipeline.spec.parse import REVIEW_ALARM
from pipeline.agents import arbiter, architect, author, repair, roles as roles_mod, sim_model, verifier
from pipeline.agents.task import PROVIDED_NOTE, QuotaExceeded, ROOT, RUNS, TaskResult, provided_files, run_task
from pipeline.classifier.classify import classify_findings
from pipeline.emitter.sv import emit
from pipeline.ir.model import Module
from pipeline.patch.apply import edit_role, apply, ir_hash
from pipeline.spec import check as spec_check
from pipeline.spec.l1 import block_top_l1
from pipeline.spec.parse import load as load_spec
from pipeline.tb.gen import harness_source, pad_top, trace_names
from pipeline.tb.diffsim import compare, describe, episodes, make_plan, truncate, without
from pipeline.tb.report import mismatch_report
from pipeline.validator.checks import errors, validate
from pipeline.importer.extract import Extractor
from pipeline.importer.sources import Design, Inputs
from pipeline.validator.structure import feedthrough_paths, feedthrough_rule, frozen_scope, v11_frozen, v8_domain
from pipeline.verify import pyequiv
from pipeline.verify.run import lint, sim, sim_sv

STUB_CELLS = sorted((ROOT / "pipeline" / "emitter" / "stubs").glob("*.sv"))   # temporary standard cells (synchronizer, reset synchronizer, async FIFO)


FEEDBACK = """

## Previous design
A design built from this same SPEC failed, and the SPEC is kept. `feedback.json` says why (`failures`: the failed part of external grading, or the checks that
rejected the design before grading) and, if ruled, what must change (`judgments`). The grading testbench is not shown. Build the design so that those failures
do not happen again.
"""


class BudgetExceeded(RuntimeError):
    pass


class Cancelled(RuntimeError):
    """Another candidate passed first, so this candidate's work is stopped (roles.first_pass)."""


class Run:
    def __init__(self, run_dir: Path, spec: Path, roles: roles_mod.Roles, cells: list[Path] | None = None,
                 isolate: bool = True, seeds: list[int] | None = None, seed: dict | None = None,
                 max_modules: int | None = None, external_tb=None, incdirs: list[Path] | None = None, directives: str = "",
                 tb_lang: str | None = None, co_verify: bool = True):
        """seed: a rerun that continues from a previous run (feedback). {"parent": run directory, "kind": "external_repair" | "spec_change",
        "failures": {module: classified external report items}, "old_spec": previous SPEC, "spec_diff": result of spec_diff.diff}.
        max_modules: upper bound on the Architect's submodules (P11 R6 regeneration). Kept in the state, so it also holds on resume.
        incdirs: header directories that cell RTL `includes. Passed as Verilator arguments to lint, simulation and the translator check (ChipVerilog or1200 timescale.v).
        directives: compiler directives (`define lines) given by the design header. Appended to the emitted Block Top file. The IR expands macros to values,
          so the definitions disappear, but an external testbench using the same header refers to those macro names (ChipVerilog cordic `XY_BITS).
        external_tb: external testbench callback `(sv_files, top, eval_dir) -> {"ok": bool, "stage": str, "log_tail": str}`.
        tb_lang: Verifier testbench language ("cocotb" or "sv"). Defaults to roles.tb_lang ("cocotb").
        co_verify: whether to run the external testbench together with the internal Verifiers in E2 (Co-Verification) (default: True)."""
        self.dir, self.spec_path, self.roles = Path(run_dir).resolve(), Path(spec).resolve(), roles
        self.cells, self.isolate, self.seeds = cells if cells is not None else STUB_CELLS, isolate, seeds or [1]
        self.external_tb = external_tb
        self.co_verify = co_verify
        self.tb_lang = tb_lang or getattr(roles, "tb_lang", "cocotb")
        self.inc_args = [f"-I{Path(d).resolve()}" for d in (incdirs or [])]
        self.provided = provided_files(self.cells, incdirs)
        self.directives = directives
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "modules").mkdir(exist_ok=True)
        (self.dir / "tasks").mkdir(exist_ok=True)
        self.lock = threading.Lock()
        self.judgment_lock = threading.Lock()
        self._tl = threading.local()   # per-thread cancel signal (race)
        self.state_path = self.dir / "state.json"
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.tb_lang = tb_lang or self.state.get("tb_lang") or self.tb_lang
            self.event("resume", "resuming from the saved state")
        else:
            self.state = {"spec": str(self.spec_path), "status": "running", "steps": {}, "review": [], "events": [],
                          "agent_runs": 0, "tb_lang": self.tb_lang}
            if seed:
                self.state["seed"] = seed
            if max_modules:
                self.state["max_modules"] = max_modules

    # -- records --
    @staticmethod
    def _write(path: Path, obj) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)  # the state file stays intact even if stopped midway

    def save(self) -> None:
        with self.lock:
            self._write(self.state_path, self.state)

    def event(self, kind: str, msg: str) -> None:
        with self.lock:
            self.state["events"].append({"t": time.strftime("%H:%M:%S"), "kind": kind, "msg": msg})

    def review(self, code: str, msg: str, where: str = "", source: str = "scheduler", pending: str | None = None) -> None:
        item = {"code": code, "severity": "review", "where": where, "message": msg, "source": source,
                **({"pending": pending} if pending else {})}
        with self.lock:
            if item not in self.state["review"]:
                self.state["review"].append(item)

    def roles_changed(self) -> bool:
        """True when this role configuration (model and family per role) is seen for the first time. To avoid raising the same-configuration warning (MODEL_FAMILY) on every run,
        seen configurations are recorded outside the repository (`roles_seen.json`) (P8 retrospective)."""
        seen_path = Path(os.environ.get("CHIPDEPT_ROLES_SEEN") or RUNS.parent / "roles_seen.json")
        fp = hashlib.sha256(json.dumps({r: [a.model, a.family] for r, a in sorted(self.roles.agents.items())},
                                       sort_keys=True).encode()).hexdigest()[:16]
        try:
            seen = json.loads(seen_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            seen = []
        if fp in seen:
            self.event("roles", f"role configuration {fp} has been seen before, so no MODEL_FAMILY review item is raised")
            return False
        seen_path.parent.mkdir(parents=True, exist_ok=True)
        seen_path.write_text(json.dumps(seen + [fp]), encoding="utf-8")
        return True

    def close_review(self, p: dict) -> None:
        """When a human decision is applied, write the result (decision, person, time) on the review item that was waiting (P8 retrospective: items stayed "waiting for approval")."""
        d = p.get("decision") or {}
        res = d.get("result") or d.get("decision")
        tag = f" → {res}{' ' + d['module'] if d.get('module') else ''} ({d.get('by') or '-'}, {d.get('at') or p.get('applied')})"
        with self.lock:
            for r in self.state["review"]:
                if r.get("pending") == p["id"] and "decided" not in r:
                    r["message"] = r["message"].replace(" (awaiting human approval)", "").replace(f" awaiting {p['id']}", f" {p['id']}") + tag
                    r["decided"] = {"decision": res, "by": d.get("by"), "at": d.get("at") or p.get("applied")}

    def mod_state(self, key: str) -> dict:
        p = self.dir / "modules" / f"{key.replace('/', '__')}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else \
            {"status": "author", "repairs": 0, "hashes": [], "history": []}

    def save_mod(self, key: str, st: dict) -> None:
        self._check_cancel()   # a cancelled candidate leaves no state (so an already chosen result is not changed)
        self._write(self.dir / "modules" / f"{key.replace('/', '__')}.json", st)

    def modules(self) -> dict[str, dict]:
        return {p.stem.replace("__", "/"): json.loads(p.read_text(encoding="utf-8"))
                for p in sorted((self.dir / "modules").glob("*.json"))}

    def arch_tag(self, sep: str = "/") -> str:
        """Name tag for agent tasks and verification directories after an Architect restructure (so they do not mix with finished tasks of the previous tree)."""
        rev = self.state.get("arch_rev", 0)
        return f"{sep}a{rev}" if rev else ""

    def done(self, step: str):
        return self.state["steps"].get(step)

    def finish_step(self, step: str, result) -> None:
        self.state["steps"][step] = result
        self.save()

    # -- agent tasks (finished tasks are not rerun) --
    def work_dir(self, task_name: str) -> Path:
        """Agent working directory. When isolated it is placed outside the repository (RUNS), distinguished by the full path of the run directory. With the name alone it would collide
        with directories of the same name in other runs (such as r6/regen_0 of P11 R6), and concurrent runs would overwrite each other's working directory
        (happened on 2026-10-19 when three golden blocks ran at once)."""
        if not self.isolate:
            return self.dir / "work" / task_name.replace("/", "__")
        key = hashlib.sha256(str(self.dir.resolve()).encode()).hexdigest()[:8]
        return RUNS / f"{self.dir.name}-{key}" / task_name.replace("/", "__")

    def _check_cancel(self) -> None:
        if (ev := getattr(self._tl, "cancel", None)) is not None and ev.is_set():
            raise Cancelled()

    def race(self, items: list, fn, won) -> dict:
        """Run fn(item) over items in parallel. With roles.first_pass, as soon as the first item satisfying won(item, result) appears,
        stop the other agents without waiting for them. Returns {item: result} for the finished items."""
        if not self.roles.first_pass or len(items) < 2:
            with ThreadPoolExecutor(max(1, len(items))) as ex:
                return dict(zip(items, ex.map(fn, items)))
        cancels = {i: threading.Event() for i in items}

        def job(i):
            self._tl.cancel = cancels[i]
            try:
                return fn(i)
            except Cancelled:
                return None

        ex = ThreadPoolExecutor(len(items))
        futs = {ex.submit(job, i): i for i in items}
        done: dict = {}
        try:
            for f in as_completed(futs):
                i = futs[f]
                done[i] = f.result()
                if done[i] is not None and won(i, done[i]):
                    rest = [j for j in items if j not in done]
                    if rest:
                        self.event("first_pass", f"{i} passed: stopping without waiting for the remaining {rest}")
                    break
        finally:
            for e in cancels.values():
                e.set()
            ex.shutdown(wait=False, cancel_futures=True)
        return {i: r for i, r in done.items() if r is not None}

    def in_thread(self, fn):
        """Pass the cancel signal on when starting a new thread inside a race."""
        ev = getattr(self._tl, "cancel", None)

        def wrapped(*a):
            self._tl.cancel = ev
            return fn(*a)
        return wrapped

    def agent(self, role: str, task, check) -> TaskResult:
        rec = self.dir / "tasks" / f"{task.name.replace('/', '__')}.json"
        if rec.exists():
            return TaskResult(**json.loads(rec.read_text(encoding="utf-8")))
        self._check_cancel()
        with self.lock:
            if self.state["agent_runs"] >= self.roles.limits.get("budget_agent_runs", 10**9):
                raise BudgetExceeded(f"the agent run budget of {self.roles.limits['budget_agent_runs']} runs is used up")
        task.isolate = self.isolate
        if self.provided and role in ("architect", "author", "repair", "arbiter"):
            task.inputs = {**self.provided, **task.inputs}
            task.text += PROVIDED_NOTE
        work = self.work_dir(task.name)
        res = run_task(self.roles.agents[role], task, work, check=check, retries=self.roles.limits.get("agent_retries", 1),
                       run_root=RUNS if self.isolate else None, cancel=getattr(self._tl, "cancel", None))
        with self.lock:
            self.state["agent_runs"] += res.attempts
        self._check_cancel()   # stopped tasks are not recorded (they run again on resume)
        self._write(rec, res.to_dict())
        self.event("agent", f"{task.name}: {'passed' if res.ok else 'failed'} ({res.duration_s}s, {res.attempts} attempt(s))")
        self.save()
        return res

    # -- human approval --
    def add_pending(self, item: dict) -> str:
        """Register an item that waits for a human decision and return its id. Decisions accumulate separately in `decisions.json` (approve CLI)."""
        with self.lock:
            pend = self.state.setdefault("pending", [])
            pid = f"E{len(pend) + 1}"
            pend.append({"id": pid, **item, "created": time.strftime("%Y-%m-%d %H:%M:%S")})
        self.save()
        return pid

    def join_pending(self, item: dict, key: str) -> str | None:
        """If the same test of the same Verifier failed for the same reason in another candidate, attach this candidate to that still undecided item
        (P8 retrospective: the same decision was asked twice, once per candidate). Returns that item's id if attached."""
        decided = {d["id"] for d in load_decisions(self.dir)}
        with self.lock:
            for p in self.state.get("pending", []):
                if p["kind"] == item["kind"] and p.get("group_key") == key and p["id"] not in decided and not p.get("applied"):
                    if p["c"] != item["c"] and all(x["c"] != item["c"] for x in p.get("also", [])):
                        p.setdefault("also", []).append({k: item.get(k) for k in ("c", "mods", "arbiter_dir", "first_failure")})
                    return p["id"]
        return None

    def apply_decisions(self, tree: dict, tbs: list[str]) -> list[str]:
        """Apply human decisions. Approved: the Verifier fixes the test as proposed and every candidate that waited for that Verifier reruns.
        Rejected: the candidate reruns, but failures of that Verifier go to Repair without the Arbiter."""
        decisions = {d["id"]: d for d in load_decisions(self.dir)}
        todo = [p for p in self.state.get("pending", []) if p["id"] in decisions and not p.get("applied")
                and p["kind"] == "expectation_change"]
        if not todo:
            return tbs
        for p in todo:
            p["decision"] = decisions[p["id"]]
        top = tree["top"]
        l1 = {k: top[k] for k in ("module", "role", "params", "domains", "ports") if k in top}
        approved: dict[int, list[dict]] = {}
        for p in todo:
            if p["decision"]["decision"] == "approved" and not isinstance(p["verifier"], int):
                # external TB expectation proposal (left by an earlier run): the official TB cannot be changed, so treat it as rejected
                p["decision"] = {**p["decision"], "decision": "rejected", "note": "the official external TB cannot be modified"}
            if p["decision"]["decision"] == "approved":
                v_idx = p["verifier"]
                if isinstance(v_idx, int) and 0 <= v_idx < len(tbs):
                    approved.setdefault(v_idx, []).append(p)
                else:
                    p["applied"] = True
        for k, items in sorted(approved.items()):
            rev = self.state.get("tb_rev", 0) + 1
            before = Path(tbs[k]).read_text(encoding="utf-8")
            res = self.agent("verifier", verifier.make_revise_task(
                f"verifier/v{k}/rev{rev}", l1, self.spec_path, Path(tbs[k]),
                [{x: p.get(x) for x in ("id", "reqs", "reason", "proposal", "first_failure")} | {"note": p["decision"].get("note")}
                 for p in items], tb_lang=self.tb_lang, cells=self.cells), verifier.check(l1, before, tb_lang=self.tb_lang, cells=self.cells))
            if not res.ok:
                self.review("VERIFIER_REVISE_FAILED", f"Verifier {k} could not apply the approved proposals ({[p['id'] for p in items]}): "
                                                      f"{res.errors[:3]}", "verifier")
                for p in items:
                    p["decision"] = {**p["decision"], "result": "revise_failed"}
                continue
            new = res.outputs[verifier.out_rel(l1["module"], self.tb_lang)]
            self.state.setdefault("tb_history", []).append({"verifier": k, "from": tbs[k], "to": new, "items": [p["id"] for p in items]})
            self.event("tb_revise", f"Verifier {k} revised its test ({[p['id'] for p in items]})")
            tbs[k] = new
            self.state["tb_rev"] = rev
            self.state["steps"]["verifiers"] = tbs
            # other items that waited for the same Verifier are rerun because the test changed
            for p in self.state.get("pending", []):
                if p.get("verifier") == k and not p.get("applied") and p not in todo:
                    p["decision"] = {"decision": "superseded", "by": f"Verifier {k} revision {[x['id'] for x in items]}"}
                    todo.append(p)
        if approved:
            self.verifier_diff_review(tbs, l1, "after revision: ")
            self.refund_repairs([p["id"] for ps in approved.values() for p in ps])
        for p in todo:
            if p["decision"].get("result") == "revise_failed":
                continue
            for m, c in [(m, p["c"]) for m in p["mods"]] + [(m, x["c"]) for x in p.get("also", []) for m in x["mods"]]:
                key = f"{m}/c{c}"
                st = self.mod_state(key)
                ids = st.get("pending_ids") or [st.get("pending")]
                if st["status"] == "waiting_approval" and p["id"] in ids:
                    if p["decision"]["decision"] == "rejected":
                        st.setdefault("skip_arbiter", []).append(p["verifier"])
                    decided = {q["id"] for q in self.state.get("pending", []) if q.get("decision")}
                    if all(i in decided for i in ids):   # rerun once every awaited item is decided
                        st["status"] = "running"
                        st.pop("pending_ids", None)
                    self.save_mod(key, st)
            p["applied"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self.close_review(p)
            self.event("decision", f"{p['id']} {p['decision']['decision']} ({p['decision'].get('by')})")
        self.save()
        return tbs

    def refund_repairs(self, ids: list[str]) -> None:
        """When an approved expectation change modifies a test, every candidate gets back the Repairs used since the last test change, because they may have been
        spent on matching a wrong test (P8a async_fifo: the SV candidate used up its limit before the test was fixed and never got another chance).
        Candidates stopped at the Repair limit rerun. The refund happens once per human approval, so it cannot loop forever."""
        revive = set()
        for f in sorted((self.dir / "modules").glob("*.json")):
            key = f.stem.replace("__", "/")
            st = self.mod_state(key)
            back = st.get("repairs_since_tb", 0)
            if back:
                st["repairs"] = max(0, st["repairs"] - back)
                st.setdefault("refunds", []).append({"items": ids, "repairs": back})
            st["repairs_since_tb"] = 0
            if st["status"] == "failed" and "Repair limit" in (st.get("reason") or ""):
                revive.add(key.rsplit("/c", 1)[1])
            self.save_mod(key, st)
        for f in sorted((self.dir / "modules").glob("*.json")):
            key = f.stem.replace("__", "/")
            st = self.mod_state(key)
            if key.rsplit("/c", 1)[1] in revive and st["status"] == "failed" and "Repair limit" in (st.get("reason") or ""):
                st["status"] = "running"
                st.pop("reason", None)
                self.save_mod(key, st)
        if revive:
            self.event("refund", f"test revision {ids}: returned the Repair count and reran candidates {sorted(revive)} that had stopped at the limit")

    def apply_lead_decisions(self, tree: dict) -> dict:
        """Apply the Design-lead decision on a Repair conflict (repair_conflict) and return the module tree (which may have changed).
        repair: rerun the candidate bundle, with Repair only on the named module (no sibling hand-over).
        architect: the Architect rebuilds the module tree from the conflict history. On success every candidate reruns from Author
        (previous candidate state is kept in modules_a<n>/), and other undecided conflict items are closed as superseded."""
        decisions = {d["id"]: d for d in load_decisions(self.dir)}
        todo = [p for p in self.state.get("pending", []) if p["kind"] == "repair_conflict" and p["id"] in decisions
                and not p.get("applied")]
        if not todo:
            return tree
        for p in todo:
            p["decision"] = decisions[p["id"]]
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        arch = [p for p in todo if p["decision"]["decision"] == "architect"]
        new = self.revise_architecture(tree, arch) if arch else None
        if new is not None:
            for p in self.state.get("pending", []):   # remaining conflict items (decided or not) are meaningless once the tree changes
                if p["kind"] == "repair_conflict" and not p.get("applied") and p not in arch:
                    p["decision"] = {**(p.get("decision") or {"decision": "superseded"}), "result": "superseded",
                                     "superseded_by": f"Architect restructuring {[x['id'] for x in arch]}"}
                    p["applied"] = now
                    self.close_review(p)
            tree = new
        else:
            for p in arch:
                p["decision"] = {**p["decision"], "result": "revise_failed"}
                for m in p["mods"]:
                    st = self.mod_state(f"{m}/c{p['c']}")
                    if st["status"] == "waiting_approval" and st.get("pending") == p["id"]:
                        st.update(status="failed", reason="Architect restructuring failed")
                        self.save_mod(f"{m}/c{p['c']}", st)
            for p in todo:
                d = p["decision"]
                if d["decision"] != "repair":
                    continue
                for m in p["mods"]:
                    key = f"{m}/c{p['c']}"
                    st = self.mod_state(key)
                    if st["status"] == "waiting_approval" and st.get("pending") == p["id"]:
                        st["status"] = "running"
                        st["lead_repair"] = {"id": p["id"], "module": d["module"], "note": d.get("note"), "by": d.get("by"),
                                             "chain": p["chain"], "claims": [{k: x[k] for k in ("module", "suspects", "reason")}
                                                                             for x in p["claims"]]}
                        self.save_mod(key, st)
        for p in todo:
            p["applied"] = now
            self.close_review(p)
            d = p["decision"]
            self.event("decision", f"{p['id']} {d['decision']}{' ' + d['module'] if d.get('module') else ''} ({d.get('by')})")
        self.save()
        return tree

    def revise_architecture(self, tree: dict, items: list[dict]) -> dict | None:
        """The Architect rebuilds the module tree on the lead's root-cause request. Block Top L1 stays (gate), so the Verifier tests are reused."""
        rev = self.state.get("arch_rev", 0) + 1
        top_l1, _ = block_top_l1(load_spec(self.spec_path))
        conflicts = [{k: p.get(k) for k in ("id", "group", "c", "reqs", "first_failure", "spec", "chain")}
                     | {"claims": [{k: x[k] for k in ("module", "suspects", "reason")} for x in p["claims"]],
                        "lead_note": p["decision"].get("note"), "by": p["decision"].get("by")} for p in items]
        mx = self.state.get("max_modules")
        res = self.agent("architect", architect.make_revise_task(f"architect/rev{rev}", top_l1, self.spec_path, tree, conflicts, mx, cells=self.cells),
                         architect.check(top_l1, mx, architect.spec_latency(self.spec_path), cells=self.cells))
        if not res.ok:
            self.review("ARCHITECT_REVISE_FAILED", f"the Architect could not decide the module tree again ({[p['id'] for p in items]}): "
                                                   f"{res.errors[:3]}", str(res.workdir), "architect")
            return None
        top_ir, children, assumptions = architect.read_tree(Path(res.workdir), top_l1["module"])
        self.reuse_cells(children)
        children = self.add_cells(top_ir, authored_children(top_ir, children))
        for a in assumptions:
            if architect.needs_review(a):
                self.review("ASSUMPTION", f"[restructure {rev}] {_assumption(a)}", "architect", "architect")
        lib = {n: Module(c) for n, c in children.items()} | {top_ir["module"]: Module(top_ir)}
        new = {"top": top_ir, "children": children, "frozen": frozen_scope(lib), "assumptions": assumptions,
               "contracts": architect.read_contracts(Path(res.workdir))}
        # keep the previous tree's candidate state and L1, then restart from Author with the new tree
        (self.dir / "modules").rename(self.dir / f"modules_a{rev - 1}")
        (self.dir / "modules").mkdir()
        old_l1 = self.dir / f"ir_a{rev - 1}"
        old_l1.mkdir(exist_ok=True)
        for f in (self.dir / "ir").glob("*.l1.json"):
            f.rename(old_l1 / f.name)
        for n, ir in [(top_ir["module"], top_ir), *children.items()]:
            (self.dir / "ir" / f"{n}.l1.json").write_text(json.dumps(ir, ensure_ascii=False, indent=1), encoding="utf-8")
        self.state.setdefault("arch_history", []).append({"rev": rev, "items": [p["id"] for p in items], "previous": tree,
                                                           "modules": sorted(children)})
        self.state["arch_rev"] = rev
        self.state["steps"]["architect"] = new
        self.state.pop("chosen", None)
        self.review("ARCHITECTURE_REVISED", f"the module tree was decided again on Design-lead request ({[p['id'] for p in items]}) (restructure {rev}): "
                                            f"{sorted(tree['children'])} → {sorted(children)}. All candidates rerun from the Author",
                    str(res.workdir), "architect")
        self.save()
        return new

    # -- steps --
    def step_spec(self) -> bool:
        if (s := self.done("spec")) is not None:
            return s["gate"] == "pass"
        res = spec_check.run(load_spec(self.spec_path))
        for i in res["review"]:
            self.review(i["code"], i["message"], i["where"], i["source"])
        self.finish_step("spec", {"gate": res["gate"], "errors": [i for i in res["issues"] if i["severity"] == "error"]})
        return res["gate"] == "pass"

    def parent_state(self) -> dict | None:
        seed = self.state.get("seed")
        return json.loads((Path(seed["parent"]) / "state.json").read_text(encoding="utf-8")) if seed else None

    def reuse_cells(self, children: dict[str, dict]) -> None:
        """A submodule with the same name as a provided cell becomes an external module that uses the cell as is. Writing a new one would define the module
        twice, in the cell and in the emitted RTL (ChipVerilog cross_module duplicate definition). A nonexistent relative path written by the Architect (rtl/cells/...) is also replaced with the real cell path."""
        for n, path in cell_modules(self.cells).items():
            rfiles = children.get(n, {}).get("rtl_files") or []
            if n in children and not (children[n].get("role") == "external" and rfiles and all(Path(f).is_file() for f in rfiles)):
                children[n] = {**{k: v for k, v in children[n].items() if k in ("module", "params", "domains", "ports")},
                               "role": "external", "rtl_files": [str(path)]}
                self.event("architect", f"{n}: has the same name as a provided cell ({path.name}), so changed to an external that uses the cell")

    def add_cells(self, top_ir: dict, children: dict[str, dict]) -> dict[str, dict]:
        """A submodule may instantiate a provided cell that the Block Top does not, so every provided module is kept in the tree as an external one
        (its interface is read from the RTL). The standard cells of the pipeline are used through blocks, not instances, and are left out."""
        if self.cells is STUB_CELLS:
            return children
        paths = cell_modules(self.cells)
        incdirs = [Path(a[2:]) for a in self.inc_args]
        for name, path in paths.items():
            if name in children or name == top_ir["module"]:
                continue
            try:
                found = Extractor(Design(Inputs(list(dict.fromkeys(paths.values())), name, {}, incdirs, {}))).run()["modules"][name].ir
            except Exception as exc:   # a cell the importer cannot read stays unavailable to instances
                self.event("architect", f"{name}: the interface of the provided cell cannot be read ({type(exc).__name__}: {exc})"[:300])
                continue
            children[name] = {**{k: v for k, v in found.items() if k in ("module", "params", "domains", "ports", "types")},
                              "role": "external", "rtl_files": [str(path)]}
        return children

    @staticmethod
    def externals(tree: dict) -> dict[str, dict]:
        return {n: c for n, c in tree["children"].items() if c.get("role") == "external"}

    def step_architect(self) -> dict | None:
        if (s := self.done("architect")) is not None:
            return s
        if (ps := self.parent_state()) is not None:
            # rerun: keep the previous module tree and freeze (a SPEC revision that changes L1 starts from scratch)
            tree = ps["steps"]["architect"]
            (self.dir / "ir").mkdir(exist_ok=True)
            for n, ir in [(tree["top"]["module"], tree["top"]), *tree["children"].items()]:
                (self.dir / "ir" / f"{n}.l1.json").write_text(json.dumps(ir, ensure_ascii=False, indent=1), encoding="utf-8")
            self.finish_step("architect", tree)
            return tree
        top_l1, _ = block_top_l1(load_spec(self.spec_path))
        mx = self.state.get("max_modules")
        res = self.agent("architect", self.add_feedback(architect.make_task("architect", top_l1, self.spec_path, mx, cells=self.cells)),
                         architect.check(top_l1, mx, architect.spec_latency(self.spec_path), cells=self.cells))
        if not res.ok:
            self.architect_errors = res.errors[:8]
            self.finish_step("architect", None)
            return None
        top_ir, children, assumptions = architect.read_tree(Path(res.workdir), top_l1["module"])
        self.reuse_cells(children)
        children = self.add_cells(top_ir, authored_children(top_ir, children))
        for a in assumptions:   # assumptions that only split work inside a module stay in the Architect record (tree)
            if architect.needs_review(a):
                self.review("ASSUMPTION", _assumption(a), "architect", "architect")
                if REVIEW_ALARM.lower() in _assumption(a).lower():
                    self.review("SPEC_REVIEW", _assumption(a), "architect", "architect")
        lib = {n: Module(c) for n, c in children.items()} | {top_ir["module"]: Module(top_ir)}
        tree = {"top": top_ir, "children": children, "frozen": frozen_scope(lib), "assumptions": assumptions,
                "contracts": architect.read_contracts(Path(res.workdir))}
        (self.dir / "ir").mkdir(exist_ok=True)
        for n, ir in [(top_ir["module"], top_ir), *children.items()]:
            (self.dir / "ir" / f"{n}.l1.json").write_text(json.dumps(ir, ensure_ascii=False, indent=1), encoding="utf-8")
        self.finish_step("architect", tree)
        return tree

    def step_verifiers(self, top_ir: dict) -> list[str]:
        """Test files of the Verifier candidates. Only the Block Top L1 is given (no L2, L3 or RTL)."""
        if (s := self.done("verifiers")) is not None:
            return s
        if self.external_tb is not None and not self.co_verify:
            if (ps := self.parent_state()) is not None:
                self.seed_modules(ps)
            self.event("verifiers", "the external testbench (external_tb) is used, so the Verifier agent is skipped")
            self.finish_step("verifiers", ["external_tb"])
            return ["external_tb"]
        l1 = {k: top_ir[k] for k in ("module", "role", "params", "domains", "ports") if k in top_ir}
        if (ps := self.parent_state()) is not None:
            tbs = list(ps["steps"]["verifiers"])
            seed = self.state["seed"]
            if seed["kind"] == "spec_change":
                for k in range(len(tbs)):
                    before = Path(tbs[k]).read_text(encoding="utf-8")
                    res = self.agent("verifier", verifier.make_spec_update_task(
                        f"verifier/v{k}/spec_update", l1, self.spec_path, seed["old_spec"], Path(tbs[k]), seed["spec_diff"],
                        tb_lang=self.tb_lang, cells=self.cells),
                        verifier.check_spec_update(l1, before, tb_lang=self.tb_lang, cells=self.cells))
                    if not res.ok:
                        self.review("VERIFIER_SPEC_UPDATE_FAILED", f"Verifier {k} could not adapt its test to the revised SPEC: {res.errors[:3]}",
                                    "verifier")
                        continue
                    if (why := verifier.no_change(Path(res.workdir))) is not None:
                        self.event("spec_update", f"Verifier {k}: nothing to change ({why[:200]})")
                        continue
                    new = res.outputs[verifier.out_rel(l1["module"], self.tb_lang)]
                    self.state.setdefault("tb_history", []).append({"verifier": k, "from": tbs[k], "to": new, "spec_update": True})
                    tbs[k] = new
                self.verifier_diff_review(tbs, l1, "after SPEC revision: ")
            self.seed_modules(ps)
            self.finish_step("verifiers", tbs)
            return tbs
        names = [f"verifier/v{k}" for k in range(self.roles.counts.get("verifier", 1))]
        done = self.race(names, lambda n: self.agent("verifier", verifier.make_task(n, l1, self.spec_path, tb_lang=self.tb_lang, cells=self.cells),
                                                     verifier.check(l1, tb_lang=self.tb_lang, cells=self.cells)), lambda n, r: r.ok)
        results = [done[n] for n in names if n in done]
        tbs = [r.outputs[verifier.out_rel(l1["module"], self.tb_lang)] for r in results if r.ok]
        if (ws := self.roles.warnings()) and self.roles_changed():
            for w in ws:
                self.review("MODEL_FAMILY", w, "roles")
        if len(tbs) >= 2:
            self.verifier_diff_review(tbs, l1)
        self.finish_step("verifiers", tbs)
        return tbs

    def seed_modules(self, ps: dict) -> None:
        """Bring in the module IR chosen by the previous run as one candidate (c0). It is verified first, not rewritten.
        If the parent chose none (internal test failure), bring in the module IR of the candidate number given by seed["candidate"]."""
        tree = ps["steps"]["architect"]
        seed = self.state["seed"]
        chosen = ps.get("chosen") or {}
        if not chosen and seed.get("candidate") is not None:
            chosen = {m: int(seed["candidate"]) for m, ch in tree["children"].items() if ch.get("role") != "external"}
        parent = Path(seed["parent"])
        for m, ch in tree["children"].items():
            if ch.get("role") == "external" or m not in chosen:
                continue
            src = json.loads((parent / "modules" / f"{m}__c{chosen[m]}.json").read_text(encoding="utf-8"))
            # a candidate that never passed is taken at its best revision, as it was graded
            ir = (ps.get("status") != "pass" and (ps.get("best") or {}).get("irs", {}).get(m)) or src["ir"]
            self.save_mod(f"{m}/c0", {"status": "running", "repairs": 0, "hashes": [ir_hash(ir)], "history": [],
                                      "ir": ir, "from_parent": f"{m}/c{chosen[m]}"})
        self.state["author_count"] = 1

    def step_external_repair(self, tree: dict) -> None:
        """Fix items of an external check report that are classified as inside a fragment with that module's Repair. Then follow the normal verification loop."""
        seed = self.state.get("seed") or {}
        if seed.get("kind") != "external_repair" or self.done("external_repair") is not None:
            return
        done = {}
        for m, items in sorted(seed.get("failures", {}).items()):
            key = f"{m}/c0"
            st = self.mod_state(key)
            if "ir" not in st:
                self.review("EXTERNAL_UNKNOWN_MODULE", f"module {m} of the external report is not in this run", m)
                continue
            failure = {"classified": items, "report": None,
                       "source": "external check report. The tests inside the pipeline passed but an external tool flagged this line"}
            cells = self.library_for(tree, m)
            res = self.agent("repair", with_lib(repair.make_task(f"repair/{m}/c0/external", st["ir"], self.spec_path, failure, []), cells),
                             repair.check(st["ir"], {n: Module(c) for n, c in cells.items()},
                                          spec_text=self.spec_path.read_text(encoding="utf-8")))
            st["repairs"] += 1
            if not res.ok:
                st.update(status="failed", reason=f"Repair for the external report failed: {res.errors[:3]}")
                self.save_mod(key, st)
                done[m] = "failed"
                continue
            patches = json.loads(Path(res.outputs[repair.OUT]).read_text())
            if (reason := repair.interface_change(patches)) is not None:
                self.review("INTERFACE_CHANGE", f"{m}: fixing the external report needs an L1 change: {reason}", res.workdir, "repair")
                st.update(status="interface_change")
                self.save_mod(key, st)
                done[m] = "interface_change"
                continue
            new = apply(st["ir"], patches)
            st["hashes"].append(ir_hash(new.ir))
            st["history"] += patches
            st["ir"] = new.ir
            self.save_mod(key, st)
            done[m] = "patched"
        self.finish_step("external_repair", done)

    def verifier_diff_review(self, tbs: list[str], l1: dict, when: str = "") -> None:
        if self.tb_lang == "sv" or any(Path(t).suffix == ".sv" for t in tbs):
            return
        hdir = self.dir / "harness"
        hdir.mkdir(exist_ok=True)
        (hdir / f"{l1['module']}_harness.py").write_text(harness_source(Module(l1)), encoding="utf-8")
        try:
            diff = verifier_diff(tbs, l1, harness_dir=hdir)
        except ImportError as e:
            diff = None
            self.review("VERIFIER_DIFF_SKIPPED", f"{when}cannot load a reference model, so the differential check between Verifiers was not run: {e}", "verifier")
        if diff:
            self.review("VERIFIER_DIFF", f"{when}the reference models give different outputs for the same input: {diff}. The SPEC is ambiguous or one model is wrong",
                        "verifier")

    # -- verification --
    def verify(self, lib: dict[str, dict], top: str, tbs: list[str], tag: str, py_check: bool = True) -> dict:
        """emit → E1 → (py modules) translator check → E2 (per Verifier test). Returns the result and failure report.
        With py_check=False the translator check is skipped (a run of augmented tests on IR that was already checked)."""
        out = self.dir / "verify" / tag
        rtl = out / "rtl"
        rtl.mkdir(parents=True, exist_ok=True)
        mods = {n: Module(r) for n, r in lib.items()}
        files, maps = list(self.cells), {}
        for n, m in mods.items():
            if m.role == "external":
                files += [f for f in external_files(m) if f not in files]
                continue
            e = emit(m, mods)
            (rtl / f"{n}.sv").write_text(with_directives(e.text, n == top, self.directives), encoding="utf-8")
            files.append(rtl / f"{n}.sv")
            maps[n] = e.sourcemap
        roles = {n: edit_role(m.role, m.instances, m.raw.get("has_logic", False)) for n, m in mods.items()}
        e1 = lint(files, top, extra_args=self.inc_args)
        # Icarus errors in files we did not emit (provided cells) are not the design's to fix
        e1c = classify_findings([f for f in e1.findings if f.tool != "iverilog" or Path(f.file).stem in maps], maps, roles)
        # Repair fixes fragment lint errors first. Warnings also stop the Verilator build, so running E2 and the translator check
        # would misclassify the build failure as a TB runtime error or a generator bug (RTLLM multi_16bit WIDTHTRUNC)
        frag_lint = any(c.type == "lint_fragment" for c in e1c)
        # translator check: do the Python-fragment module's design model and the emitted RTL give the same outputs for the same random stimulus (SPEC interpretation is not examined)
        py_equiv = [{"module": n, **pyequiv.check(n, mods, files, out / f"pyequiv_{n}", build_args=self.inc_args)}
                    for n, m in mods.items() if m.lang == "py" and py_check and not frag_lint]
        top_m = mods[top]
        hdir, tdir = out / "harness", out / "verify_only"
        hdir.mkdir(exist_ok=True)
        tdir.mkdir(exist_ok=True)
        (hdir / f"{top}_harness.py").write_text(harness_source(top_m), encoding="utf-8")
        (tdir / f"{top}_trace.json").write_text(json.dumps(trace_names(top_m, mods)), encoding="utf-8")
        e2 = []
        pads, sim_top = pad_top(top_m.raw, out / "pad")   # an inout Block Top uses a pad wrapper as top

        # 1. run the internal Verifiers
        if tbs and tbs != ["external_tb"]:
            for k, tb in enumerate([] if frag_lint else tbs):
                if self.tb_lang == "sv" or Path(tb).suffix == ".sv":
                    r = sim_sv(files, top, Path(tb), out / f"sim_v{k}", build_args=self.inc_args)
                    res_dir = out / f"sim_v{k}"
                else:
                    r = sim([*files, *pads], sim_top, Path(tb).stem, Path(tb).parent, out / f"sim_v{k}", seeds=self.seeds, harness_dir=hdir,
                            trace=tdir / f"{top}_trace.json", build_args=self.inc_args)
                    res_dir = out / f"sim_v{k}" / "tb_out" / str(self.seeds[0])
                e2.append({"verifier": k, "ok": r.ok, "findings": [{"test": f.test, "rule": f.rule, "message": f.message[:300]}
                                                                   for f in r.findings], "out": str(res_dir)})

        # 2. run the external TB (standalone, or with co_verify)
        if self.external_tb is not None:
            if not frag_lint:
                ext_dir = out / "sim_ext"
                ext_dir.mkdir(parents=True, exist_ok=True)
                ext_r = self.external_tb([*files, *pads], sim_top, ext_dir)
                ext_ok = bool(ext_r.get("ok"))
                findings = []
                if not ext_ok:
                    stage = ext_r.get("stage", "sim")
                    rule = "SIM_TIMEOUT" if stage == "sim_timeout" else "AssertionError"
                    msg = ext_r.get("log_tail") or ext_r.get("error") or "external testbench failed"
                    findings = [{"test": "external_tb", "rule": rule, "message": str(msg)[:800], **self.external_evidence(ext_r)}]
                score = sum(m.get("mismatches", 0) for m in ext_r.get("mismatches") or []) or len(ext_r.get("unproven_outputs") or [])
                e2.append({"verifier": "ext", "ok": ext_ok, "cause": ext_r.get("cause"), "findings": findings, "out": str(ext_dir), "score": score,
                           "is_external": True,
                           "grader_defect": "" if ext_ok else str(ext_r.get("grader_defect") or "")})
        ext_entry = next((x for x in e2 if x.get("verifier") == "ext"), None)
        e2_ok = bool(ext_entry.get("ok")) if (self.co_verify and ext_entry is not None) else all(x["ok"] for x in e2)
        return {"e1": [{"type": c.type, "node": c.node, "module": c.module, "message": c.message[:200],
                        "severity": c.source.get("severity")} for c in e1c],
                "e2": e2, "py_equiv": py_equiv,
                "ok": e2_ok and all(x["ok"] for x in py_equiv) and not any(c.type == "lint_fragment" for c in e1c)}

    @staticmethod
    def result_name(out: Path, tests: list[str]) -> str | None:
        """Result file name of a failed cocotb test. The file follows the harness name, so it may differ from the function name.
        If neither the function name nor the name without `test_` exists, the first result file with a recorded failure."""
        for t in tests:
            for n in (t, t.removeprefix("test_")):
                if (out / f"{n}.result.json").exists():
                    return n
        for res in sorted(out.glob("*.result.json")):
            r = json.loads(res.read_text())
            if r.get("scoreboard") or r.get("protocol") or r.get("properties"):
                return res.name.removesuffix(".result.json")
        return None

    def spec_gaps(self) -> list[str]:
        """Behaviors the SPEC does not define: UNDEFINED items of the SPEC check and assumptions the Architect marked as spec_gap.
        If an external TB failure comes from such inputs, this is attached to the failure so Repair follows the TB expectation."""
        gaps = [r["message"] for r in self.state.get("review", []) if r.get("code") == "UNDEFINED"]
        tree = self.state.get("steps", {}).get("architect") or {}
        for a in tree.get("assumptions") or []:
            if "spec_gap" in (a.get("affects") or []):
                gaps.append("Architect assumption: " + _assumption(a))
        return list(dict.fromkeys(gaps))

    def add_feedback(self, task):
        """In a rerun that keeps the SPEC, give the previous design's grading failure and rulings (feedback.json) to the agent."""
        path = self.dir / "feedback.json"
        if path.exists():
            task.inputs["feedback.json"] = path
            task.text += FEEDBACK
        return task

    def add_spec_changes(self, task):
        """In a rerun that starts from the previous code after a SPEC revision, tell Repair which requirements changed."""
        if changes := (self.state.get("seed") or {}).get("spec_changes"):
            task.inputs["spec_changes.json"] = json.dumps(changes, ensure_ascii=False, indent=1)
            task.text += ("\n`ir.json` was written for an earlier SPEC. `spec_changes.json` lists the requirements that changed since: make the code follow them, "
                          "and keep behavior that the changes and the failure report do not concern.\n")
        return task

    def external_evidence(self, ext_r: dict) -> dict:
        """Evidence attached to an external TB (grading) failure: undefined behaviors and which part failed. No testbench files."""
        out: dict = {"spec_gaps": self.spec_gaps(), "external_tb": {k: ext_r[k] for k in ("stage", "diagnosis", "trace") if ext_r.get(k)}}
        out["external_tb"]["note"] = ("The external testbench is the grading criterion and is not shown; diagnosis says which part failed. The SPEC decides the correct "
                                      "behavior. If the failing input falls under spec_gaps, or the SPEC and the expected value differ, do not patch: request a SPEC change")
        return out

    def judge(self, name: str, ir: dict, failure: dict, claim: str, workdir, block: dict | None = None) -> dict | None:
        """Ruling on Repair's SPEC change request under the external TB: spec_wrong, code_wrong, structure_wrong or undetermined.
        Each ruling is also kept in judgments.json. None if the agent failed."""
        res = self.agent("arbiter", arbiter.make_judge_task(name, self.spec_path, ir, failure, claim, block), arbiter.check_judge(self.spec_path))
        if not res.ok:
            return None
        v = json.loads(Path(res.outputs[arbiter.JUDGE_OUT]).read_text(encoding="utf-8"))
        detail = "; ".join(f"{k}: {v[k]}" for k in ("reqs", "reason", "prompt_quote", "fix", "assumptions") if v.get(k))
        self.review("JUDGMENT", f"{ir['module']}: {v['verdict']} ({detail[:800]})", str(res.workdir), "arbiter")
        path = self.dir / "judgments.json"
        with self.judgment_lock:
            kept = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
            path.write_text(json.dumps([*kept, {"module": ir["module"], **v}], ensure_ascii=False, indent=1), encoding="utf-8")
        return v

    def failure_report(self, lib: dict, top: str, v: dict) -> dict:
        out = Path(v["out"])
        test = self.result_name(out, [f["test"] for f in v["findings"] if f["test"]])
        if test is None:
            # failure without a harness result (an assert inside the test, etc.): no trace, but pass on the failed test and message
            # (otherwise Repair and the lead judge without knowing the first mismatch. P8a async_fifo E1)
            named = [f for f in v["findings"] if f["test"]]
            report = {"first_failure": {"check": "assertion", "test": named[0]["test"], "message": named[0]["message"]},
                      "note": "failure without a harness result file (assert inside the test). No trace"} if named else None
            return {"classified": [{"type": _sim_type(f["rule"]), **f} for f in v["findings"]], "report": report}
        mods = {n: Module(r) for n, r in lib.items()}
        rep = mismatch_report(mods[top], json.loads((out / f"{test}.result.json").read_text()),
                              json.loads((out / f"{test}.trace.json").read_text()),
                              self.spec_path.read_text(encoding="utf-8"), mods)
        sva = [f for f in v["findings"] if f["rule"].startswith("SVA_")]
        if rep is None and sva:   # harness checks passed but an SVA of the IR failed: pass on the failed property node and expression
            node, rest = sva[0]["message"].split(" ", 1)
            mod = rest.removeprefix("(").split(",", 1)[0]
            expr = next((a["expr"] for a in lib.get(mod, {}).get("assertions", []) if f'assertions/{a["id"]}' == node), None)
            rep = {"test": sva[0]["test"], "first_failure": {"check": "sva", "test": sva[0]["test"], "module": mod, "node": node,
                                                              "expr": expr, "message": sva[0]["message"]}}
        return {"classified": [{"type": _sim_type(f["rule"]),
                                "test": f["test"], "message": f["message"]} for f in v["findings"]], "report": rep}

    def author_step(self, mod: str, c: int, tree: dict) -> dict:
        """Author of one candidate. State is saved in modules[mod][c]."""
        key = f"{mod}/c{c}"
        st = self.mod_state(key)
        if "ir" in st or st["status"] != "author":
            return st
        l1 = tree["children"][mod]
        lang = self.roles.lang_of(c)
        st["lang"] = lang
        top_logic = mod == tree["top"]["module"] and tree["top"].get("has_logic")
        contracts = tree.get("contracts", []) if top_logic else architect.contracts_for(tree.get("contracts", []), tree["top"], mod)
        cells = self.library_for(tree, mod)
        res = self.agent("author", self.add_feedback(author.make_task(f"author/{mod}/c{c}{self.arch_tag()}", l1, self.spec_path, children=cells,
                                                                      lang=lang, contracts=contracts)),
                         author.check(l1, cells, lang=lang, spec_text=self.spec_path.read_text(encoding="utf-8")))
        if not res.ok:
            st.update(status="failed", reason=f"Author failed: {res.errors[:3]}")
        else:
            st["ir"] = json.loads(Path(res.outputs[author.out_rel(mod)]).read_text(encoding="utf-8"))
        self.save_mod(key, st)
        return st

    def library_for(self, tree: dict, mod: str) -> dict[str, dict]:
        """The modules whose L1 a task on `mod` needs: the provided cells, and for a Block Top with logic every module it instantiates."""
        if mod == tree["top"]["module"] and tree["top"].get("has_logic"):
            return {n: c for n, c in tree["children"].items() if n != mod}
        return self.externals(tree)

    @staticmethod
    def culprit(tree: dict, mods: list[str], failure: dict, e1: list[dict]) -> str:
        """Suspect module of a failure: the module of the instance driving the mismatched output, else the module with a lint fragment error."""
        inst = {i["name"]: i["module"] for i in tree["top"].get("instances", [])}
        for node in ((failure.get("report") or {}).get("fanin") or {}).get("nodes", []):
            if node.startswith("instances/") and inst.get(node.split("/", 1)[1]) in mods:
                return inst[node.split("/", 1)[1]]
            if node.startswith("blocks/") and tree["top"]["module"] in mods:
                return tree["top"]["module"]
        for x in e1:
            if x.get("type") == "lint_fragment" and x.get("module") in mods:
                return x["module"]
        return mods[0]

    def arbitrate(self, lib: dict, top: str, tbs: list[str], gname: str, mods: list[str], c: int, sts: dict,
                  v: dict, tag: str, claim: dict | None = None, repeated: dict | None = None,
                  other_passed: list[int] | None = None, external_tb_status: dict | None = None) -> str:
        """The Arbiter rules on the failure of Verifier v. test_wrong: wait for approval of a new expectation; spec_ambiguous: review item and wait.
        claim is Repair's L1 change request (a claim that the expectation cannot be met in RTL); repeated is the history of the same test failing despite Repairs.
        external_tb_status is the result of the official external TB (with Co-Verification the external TB verdict comes first)."""
        rep = self.failure_report(lib, top, v)
        mismatch = rep["report"] or rep
        if other_passed:
            mismatch = {**mismatch, "other_verifiers_passed": other_passed}
        if claim:
            mismatch = {**mismatch, "repair_claim": claim}
        if repeated:
            mismatch = {**mismatch, "repeated_failure": repeated}
        if external_tb_status:
            mismatch = {**mismatch, "external_tb": external_tb_status}
        rev = self.state.get("tb_rev", 0)   # once tests change, rule again even at the same Repair count
        name = f"arbiter/{gname}/c{c}/{tag}" + (f"/v{v['verifier']}" if claim or repeated else "") + (f"/t{rev}" if rev else "") + self.arch_tag()
        tb_idx = v.get("verifier")
        tb_file = Path(tbs[tb_idx]) if isinstance(tb_idx, int) and tb_idx < len(tbs) else self.spec_path
        ares = self.agent("arbiter", arbiter.make_task(name, self.spec_path, mismatch, tb_file),
                          arbiter.check(self.spec_path))
        vj = json.loads(Path(ares.outputs[arbiter.OUT]).read_text()) if ares.ok else {"verdict": "spec_ambiguous"}
        verdict = vj["verdict"]
        if verdict != "rtl_wrong" and (v.get("is_external") or v.get("verifier") == "ext"):
            # the official external TB cannot be changed: send to Repair instead of proposing a new expectation (SPEC correction belongs to the external revision round)
            self.review("EXTERNAL_TB_FIXED", f"{gname} candidate {c}: the Arbiter judged the external TB {verdict}, but the official grading criterion "
                        f"cannot be changed, so sent to Repair ({str(vj.get('reason', ''))[:200]})", str(ares.workdir), "arbiter")
            verdict = vj["verdict"] = "rtl_wrong"
        keys = {m: f"{m}/c{c}" for m in mods}

        def save_all(**upd):
            for m in mods:
                sts[m].update(**upd)
                self.save_mod(keys[m], sts[m])
        for st in sts.values():
            st.setdefault("arbiter", []).append(verdict)
            if ares.ok:
                st["last_arbiter"] = {
                    "verdict": verdict,
                    "reqs": vj.get("reqs"),
                    "reason": vj.get("reason"),
                    "proposal": vj.get("proposal"),
                    "verifier": v["verifier"],
                }
        if verdict == "test_wrong":
            ff = (rep["report"] or {}).get("first_failure") or {}
            # same failure: same Verifier, same test, same check (cycle and values may differ per candidate)
            key = json.dumps([v["verifier"], (rep["report"] or {}).get("test") or ff.get("test"), ff.get("check"),
                              ff.get("property") or ff.get("stream") or ff.get("bundle") or ff.get("message"),
                              ff.get("kind") or ff.get("rule")], ensure_ascii=False)
            item = {"kind": "expectation_change", "verifier": v["verifier"], "group": gname, "mods": mods,
                    "c": c, "reqs": vj.get("reqs"), "reason": vj.get("reason"), "proposal": vj.get("proposal"),
                    "first_failure": (rep["report"] or {}).get("first_failure"), "group_key": key,
                    "arbiter_dir": str(ares.workdir), **({"repair_claim": claim} if claim else {}),
                    **({"repeated_failure": repeated} if repeated else {})}
            joined = self.join_pending(item, key)
            if joined:
                ids = sts[mods[0]].get("pending_ids", []) if sts[mods[0]]["status"] == "waiting_approval" else []
                self.review("EXPECTATION_CHANGE", f"{gname} candidate {c}: same failure of Verifier {v['verifier']}, so added to expected-value change proposal "
                            f"{joined} (awaiting human approval)", str(ares.workdir), "arbiter", pending=joined)
                save_all(status="waiting_approval", pending=joined, pending_ids=ids + [joined])
                return verdict
            pid = self.add_pending(item)
            self.review("EXPECTATION_CHANGE", f"{gname} candidate {c}: expected-value change proposal {pid} for Verifier {v['verifier']} (awaiting human approval)"
                        + (" (the Arbiter judged Repair's L1 change request to be a test-side problem)" if claim else "")
                        + (f" (the same test still failed after {repeated['repairs']} Repair(s), so the Arbiter judged it)" if repeated else ""),
                        str(ares.workdir), "arbiter", pending=pid)
            # L1 change requests are ruled per failed Verifier, so one candidate may wait on several items
            ids = sts[mods[0]].get("pending_ids", []) if sts[mods[0]]["status"] == "waiting_approval" else []
            save_all(status="waiting_approval", pending=pid, pending_ids=ids + [pid])
        elif verdict == "spec_ambiguous":
            if ares.ok and vj.get("proposal"):
                ff = (rep["report"] or {}).get("first_failure") or {}
                key = json.dumps(["spec_ambiguous", v["verifier"], (rep["report"] or {}).get("test") or ff.get("test"), ff.get("check"),
                                  ff.get("property") or ff.get("stream") or ff.get("bundle") or ff.get("message")], ensure_ascii=False)
                amb_reason = f"[fix reason: SPEC ambiguity/conflict] {vj.get('reason')}"
                amb_prop = f"The SPEC is ambiguous or silent here, so relax/fix the reference model and test to also allow the behavior of this RTL candidate: {vj.get('proposal')}"
                item = {"kind": "expectation_change", "spec_ambiguous": True, "verifier": v["verifier"], "group": gname, "mods": mods,
                        "c": c, "reqs": vj.get("reqs"), "reason": amb_reason, "proposal": amb_prop,
                        "first_failure": (rep["report"] or {}).get("first_failure"), "group_key": key,
                        "arbiter_dir": str(ares.workdir), **({"repair_claim": claim} if claim else {}),
                        **({"repeated_failure": repeated} if repeated else {})}
                joined = self.join_pending(item, key)
                pid = joined or self.add_pending(item)
                self.review("SPEC_AMBIGUOUS", f"{gname} candidate {c}: judged SPEC ambiguity (reason: {str(vj.get('reason', ''))[:200]}) → test relaxation proposal {pid}",
                            str(ares.workdir), "arbiter", pending=pid)
                ids = sts[mods[0]].get("pending_ids", []) if sts[mods[0]]["status"] == "waiting_approval" else []
                save_all(status="waiting_approval", pending=pid, pending_ids=ids + ([pid] if pid not in ids else []))
            else:
                self.review("SPEC_AMBIGUOUS", f"{gname} candidate {c}: interpretations differ between Verifiers" if not claim else
                            f"{gname} candidate {c}: the SPEC is ambiguous on Repair's L1 change request", str(ares.workdir), "arbiter")
                save_all(status="waiting_approval")
        return verdict

    def candidate_loop(self, c: int, mods: list[str], tree: dict, tbs: list[str]) -> dict[str, dict]:
        """Candidate bundle c: Author candidate c of every module, verified together in the Block Top (with one submodule, just that candidate).
        On failure Arbiter/Repair. Repair goes to one suspect module, and if it points at a sibling module it moves to that module."""
        keys = {m: f"{m}/c{c}" for m in mods}
        sts = {m: self.mod_state(k) for m, k in keys.items()}

        def save_all(**upd):
            for m in mods:
                sts[m].update(**upd)
                self.save_mod(keys[m], sts[m])

        if all(st["status"] in ("pass", "failed", "waiting_approval", "interface_change") for st in sts.values()):
            return sts
        if bad := [m for m in mods if "ir" not in sts[m]]:
            for m in mods:
                if m not in bad:
                    sts[m].update(status="failed", reason=f"an Author of the same bundle failed: {bad}")
                self.save_mod(keys[m], sts[m])
            return sts
        top_ir, children = tree["top"], tree["children"]
        gname = mods[0] if len(mods) == 1 else top_ir["module"]
        limit = self.roles.limits.get("repair_per_candidate", 5)
        while True:
            total = sum(_seq(st) for st in sts.values())   # for task names and verification tags (only grows, regardless of reverted counts)
            lib = {top_ir["module"]: top_ir, **{n: (sts[n]["ir"] if n in sts else ch) for n, ch in children.items()}}
            v11 = v11_frozen({n: Module(r) for n, r in lib.items()}, tree["frozen"])
            if v11:
                save_all(status="failed", reason=f"frozen violation: {[str(i) for i in v11]}")
                break
            vtag = f"{gname}_c{c}_r{total}{self.arch_tag('_')}"
            vres = self.verify(lib, top_ir["module"], tbs, vtag)
            last = {"ok": vres["ok"], "e1": len(vres["e1"]), "e2": [{k: x[k] for k in ("verifier", "ok")} for x in vres["e2"]]}
            for st in sts.values():
                st["last_verify"] = last
            if bad := [x for x in vres.get("py_equiv", []) if not x["ok"]]:
                # design model and RTL differ: a bug in the translator or executor. Repair cannot fix it, so hand it to a person
                for x in bad:
                    self.review("PY_EQUIV", f'{x["module"]} candidate {c}: translator check failed (generator bug): '
                                f'{json.dumps(x.get("mismatch") or x.get("error"), ensure_ascii=False)[:300]}',
                                str(self.dir / "verify" / vtag / f'pyequiv_{x["module"]}'))
                save_all(status="failed", reason=f'translator check failed: {[x["module"] for x in bad]}')
                break
            # a signal with no driver or two drivers in the skeleton is a generator bug even as a warning (P8a async_fifo: m_pause_ack undriven because an instance output got a different net name)
            if skel := [x for x in vres["e1"] if x["type"] == "lint_skeleton" and (
                    x.get("severity") == "error" or any(f" {r}]" in x["message"] for r in ("UNDRIVEN", "MULTIDRIVEN")))]:
                # lint error in the emitter-made skeleton: a generator bug. Neither Repair nor the Verifier can fix it, so hand it to a person
                self.review("GENERATOR_BUG", f"{gname} candidate {c}: skeleton lint error (generator bug): "
                            f'{"; ".join(x["message"] for x in skel[:3])[:400]}', str(self.dir / "verify" / vtag / "rtl"))
                save_all(status="failed", reason=f'generator bug ({len(skel)} skeleton lint errors)')
                break
            if vres["ok"]:
                # if SPEC section 9 forbids an input-to-output combinational path, report the paths of the passing candidate as a review item (P8 retrospective: pi.lead found it by reading RTL)
                rule = feedthrough_rule(self.spec_path.read_text(encoding="utf-8"))
                if rule and (paths := feedthrough_paths(Module(top_ir), {n: Module(r) for n, r in lib.items()}, rule)):
                    self.review("COMB_PATH", f"{gname} candidate {c}: SPEC section 9 prohibits input→output combinational paths but paths exist "
                                f"({len(paths)}): {', '.join(f'{i}→{o}' for i, o in paths[:8])}",
                                str(self.dir / "verify" / vtag / "rtl"))
                save_all(status="pass", lint=len(vres["e1"]), outputs=[x["out"] for x in vres["e2"]],
                         comb_paths=len(paths) if rule else None)
                break

            # Co-Verification mismatch and gap analysis (external TB vs internal Verifiers)
            ext_entry = next((x for x in vres["e2"] if x.get("is_external") or x.get("verifier") == "ext"), None)
            internal_failed = [x for x in vres["e2"] if (not x.get("is_external") and x.get("verifier") != "ext") and not x["ok"]]
            ext_ok = ext_entry.get("ok") if ext_entry else None
            ext_status = {"ok": ext_ok, "stage": ext_entry.get("out"), "findings": ext_entry.get("findings", [])} if ext_entry else None

            # Case 2: the external TB passed and only internal Verifiers failed (a gap caused by a defective internal Verifier)
            # the official golden grading is already satisfied, so accept early and avoid useless Repair or approval-limit failures caused by the internal Verifier
            if ext_ok is True and internal_failed:
                self.review("CO_VERIFY_PASS", f"{gname} candidate {c}: the external TB (official grading criterion) passed, "
                            f"so the RTL is approved as passing despite {len(internal_failed)} internal Verifier defect(s)",
                            ext_entry.get("out", ""))
                rule = feedthrough_rule(self.spec_path.read_text(encoding="utf-8"))
                save_all(status="pass", lint=len(vres["e1"]), outputs=[x["out"] for x in vres["e2"]],
                         comb_paths=None, co_verify_ext_pass=True)
                break

            failed = [x for x in vres["e2"] if not x["ok"]]
            # if the external TB failed, put it first in the failure list
            if ext_entry and not ext_ok:
                failed = [ext_entry] + [x for x in failed if x != ext_entry]

            if failed and all(x.get("grader_defect") for x in failed):
                # external grading gave no verdict (grading tool error): there is no ground to change the candidate, so no Repair; leave it to a person
                why = failed[0]["grader_defect"]
                self.review("GRADER_DEFECT", f"{gname} candidate {c}: the external grader could not judge, so no Repair: {why[:300]}", failed[0].get("out", ""))
                save_all(status="failed", reason=f"grading environment defect: {why[:200]}", grader_defect=why)
                break
            nfail = sum(len({f["test"] for f in x["findings"] if f["test"]}) or 1 for x in failed)
            # revision with the fewest failed tests: if it never passes, leave it as the candidate for a person to review (Repair can break
            # a later revision. In RTLLM freq_divbyeven, r0 passed the external reference TB and r3 failed)
            best = sts[mods[0]].get("best")
            score = (ext_entry or {}).get("score", 0)   # mismatch count of the grading run; 0 when the grader reports none
            if vres["e2"] and (best is None or (nfail, score) < (best["fail"], best.get("score", 0))):
                save_all(best={"fail": nfail, "score": score, "verify": vtag, "irs": {m: sts[m]["ir"] for m in mods}})
            elif score and best and best.get("score") and best.get("irs") and (nfail, score) > (best["fail"], best["score"]) and not undo:
                for m in mods:
                    sts[m]["ir"] = best["irs"][m]
                    sts[m].pop("undo", None)
                self.review("REVERTED", f"{gname} candidate {c}: the last Repair raised the mismatches from {best['score']} to {score}, "
                                        "so the code went back to the best revision", str(self.dir / "verify" / vtag / "rtl"), "scheduler")
                save_all(ext_report=None)   # the rerun of the best revision is not a Repair that failed to move the failure
                continue
            passed_vs = [x["verifier"] for x in vres["e2"] if x["ok"] and isinstance(x["verifier"], int)]
            if passed_vs and not any(x["type"] == "lint_fragment" for x in vres["e1"]):
                cur_pp = sts[mods[0]].get("partial_pass")
                if cur_pp is None or len(passed_vs) > len(cur_pp.get("passed_verifiers", [])):
                    for m in mods:
                        sts[m]["partial_pass"] = {
                            "hash": ir_hash(sts[m]["ir"]),
                            "ir": sts[m]["ir"],
                            "verify": vtag,
                            "passed_verifiers": passed_vs,
                            "lint": len(vres["e1"]),
                            "outputs": [x["out"] for x in vres["e2"]],
                        }
                        self.save_mod(keys[m], sts[m])
            # if failed tests increased after a lead-named Repair, revert it and ask the lead again (P8a async_fifo)
            undo = next(((m, sts[m]["undo"]) for m in mods if sts[m].get("undo")), None)
            for m in mods:
                sts[m].pop("undo", None)
            if undo and nfail > undo[1]["fail_count"]:
                m, u = undo
                sts[m]["ir"], sts[m]["history"] = u["ir"], sts[m]["history"][:u["hist_len"]]
                for x in mods:
                    sts[x].pop("lead_repair", None)
                rp = (self.failure_report(lib, top_ir["module"], failed[0]).get("report") or {}) if failed else {}
                msg = f"after the Repair of {m} chosen by the lead, failed tests went from {u['fail_count']} to {nfail}, so that Repair was reverted"
                pid = self.add_pending({"kind": "repair_conflict", "group": gname, "mods": mods, "c": c, "chain": [m],
                                        "remaining": {x: max(0, limit - sts[x]["repairs"]) for x in mods},
                                        "claims": [{"module": m, "suspects": None, "reason": msg, "workdir": u["workdir"]}],
                                        "reqs": [r] if (r := (rp.get("first_failure") or {}).get("req")) else [],
                                        "first_failure": rp.get("first_failure"), "spec": rp.get("spec"), "verify": vtag,
                                        "regressed": True})
                self.review("LEAD_REPAIR_REGRESSED", f"{gname} candidate {c}: {msg}. Design-lead decision awaiting {pid} "
                            "(name another module or restructure with the Architect)", u["workdir"], "repair", pending=pid)
                save_all(status="waiting_approval", pending=pid)
                break
            skip = sts[mods[0]].get("skip_arbiter", [])   # Verifiers whose expectation change a person rejected: the test is right, so go to Repair
            single = bool(failed) and len(failed) < len(vres["e2"]) and failed[0]["verifier"] not in skip
            if single:
                # failure in one Verifier only: that Verifier may be wrong, so the Arbiter rules
                verdict = self.arbitrate(lib, top_ir["module"], tbs, gname, mods, c, sts, failed[0], f"r{total}",
                                         other_passed=passed_vs, external_tb_status=ext_status)
                if verdict in ("test_wrong", "spec_ambiguous"):
                    break
            # the same test keeps failing for the same reason despite Repairs: the test may be at fault, so the Arbiter rules before the limit (P8 retrospective)
            sig = json.dumps(sorted([[str(x["verifier"]), sorted({f["test"] for f in x["findings"] if f["test"]})] for x in failed]))
            first = sts[mods[0]]
            n = first.get("fail_sig_n", 0) + 1 if failed and first.get("fail_sig") == sig else 1
            save_all(fail_sig=sig, fail_sig_n=n)
            after = self.roles.limits.get("arbiter_after_repeats", 2)
            if failed and not single and n > after and sig not in first.get("repeat_arbitrated", []):
                save_all(repeat_arbitrated=first.get("repeat_arbitrated", []) + [sig])
                repeated = {"repairs": n - 1, "modules": mods,
                            "note": f"the same test still fails for the same reason after {n - 1} Repair(s)"}
                verdicts = [self.arbitrate(lib, top_ir["module"], tbs, gname, mods, c, sts, v, f"r{total}/repeat", repeated=repeated,
                                           other_passed=passed_vs, external_tb_status=ext_status)
                            for v in failed if v["verifier"] not in skip]
                if any(x in ("test_wrong", "spec_ambiguous") for x in verdicts):
                    break
            # the grading failure did not move at all after a Repair: patching the same way again is unlikely to help
            report = json.dumps([[f["message"] for f in (ext_entry or {}).get("findings", [])], score]) if ext_entry and not ext_ok else None
            stuck = report is not None and first.get("ext_report") == report
            save_all(ext_report=report)
            fail_v = failed[0] if failed else {"findings": [], "out": ""}
            failure = self.failure_report(lib, top_ir["module"], fail_v) if failed else {"classified": vres["e1"], "report": None}
            if any(x.get("type") == "tb_error" for x in failure["classified"]) and not any(
                    x.get("type") in ("sim_mismatch", "sim_hang") for x in failure["classified"]):
                tb_msg = fail_v["findings"][0]["message"] if fail_v.get("findings") else "TB execution error"
                self.review("TB_ERROR", f"{gname} candidate {c}: test execution error (the Verifier must fix it: {tb_msg[:200]})", fail_v.get("out", ""))
                if failed and fail_v.get("verifier") is not None and fail_v["verifier"] not in skip and self.state.get("tb_rev", 0) < 3:
                    key = json.dumps(["tb_error", fail_v["verifier"], tb_msg[:120]], ensure_ascii=False)
                    # a runtime error is not a SPEC interpretation issue, so there is no supporting requirement
                    item = {"kind": "expectation_change", "tb_error": True, "verifier": fail_v["verifier"], "group": gname,
                            "mods": mods, "c": c, "reqs": [],
                            "reason": f"[fix reason: TB execution error] an exception occurred while running the testbench: {tb_msg}",
                            "proposal": "Remove the execution error in the test code (test.py), such as direct references to internal signals not in the Block Top L1 or wrong handle/argument access, and use only the frozen L1 ports and the harness.",
                            "first_failure": (failure.get("report") or {}).get("first_failure") or {"check": "tb_error", "message": tb_msg},
                            "group_key": key}
                    joined = self.join_pending(item, key)
                    pid = joined or self.add_pending(item)
                    ids = sts[mods[0]].get("pending_ids", []) if sts[mods[0]]["status"] == "waiting_approval" else []
                    save_all(status="waiting_approval", pending=pid, pending_ids=ids + ([pid] if pid not in ids else []))
                    break
                save_all(status="failed", reason="TB execution error")
                break
            pin = sts[mods[0]].get("lead_repair")   # the lead named the module to fix: only its Repair, no sibling hand-over
            mod, tried, claims, stop = pin["module"] if pin else self.culprit(tree, mods, failure, vres["e1"]), [], [], None
            # a Repair made before any test ran (lint only) has its own limit, so it does not use up the Repair of a test failure
            used, cap = ("repairs", limit) if failed else ("lint_repairs", self.roles.limits.get("lint_repair_per_candidate", 2))
            while stop is None:
                st = sts[mod]
                tried.append(mod)
                if st.get(used, 0) >= cap:
                    stop = dict(status="failed", reason=f"{mod}: {'Repair' if failed else 'lint Repair'} limit of {cap} reached")
                    break
                if cause := env_cause(vres):   # an environment problem, not the design: no Repair count is used
                    self.review("ENV_FAILURE", f"{gname} candidate {c}: the external grading failure is caused by the {cause} environment (the design is not changed)", vres.get("dir", ""))
                    stop = dict(status="failed", reason=f"{mod}: {cause} environment problem")
                    break
                block = None if len(mods) == 1 and mod == top_ir["module"] else {
                    "top": top_ir["module"], "instances": top_ir.get("instances", []), "connections": top_ir.get("connections", []),
                    "siblings": {n: children[n] for n in mods if n != mod},
                    "contracts": architect.contracts_for(tree.get("contracts", []), top_ir, mod)}
                n = _seq(st)
                mod_failure = {**failure, "arbiter_verdict": st["last_arbiter"]} if st.get("last_arbiter") else failure
                if judgment := st.pop("judgment", None):
                    mod_failure = {**mod_failure, "judgment": judgment}
                elif stuck and not st.get("judged"):
                    st["judged"] = True
                    ruled = self.judge(f"arbiter/judge/{mod}/c{c}/r{n}{self.arch_tag()}", st["ir"], mod_failure,
                                       "Repair changed the code but the grading failure stayed exactly the same.", "", block)
                    self.save_mod(keys[mod], st)
                    if ruled and ruled["verdict"] in ("spec_wrong", "structure_wrong"):
                        self.review("INTERFACE_CHANGE", f"{mod} candidate {c}: the failure does not move and was ruled {ruled['verdict']}", "", "arbiter")
                        stop = dict(status="interface_change")
                        break
                    if ruled and ruled["verdict"] == "code_wrong":
                        mod_failure = {**mod_failure, "judgment": ruled}
                cells = self.library_for(tree, mod)
                rres = self.agent("repair", self.add_spec_changes(with_lib(repair.make_task(f"repair/{mod}/c{c}/r{n}{self.arch_tag()}", st["ir"],
                                                                      self.spec_path, mod_failure, st["history"], block, lead=pin), cells)),
                                  repair.check(st["ir"], {n: Module(c) for n, c in cells.items()},
                                               siblings=set(block["siblings"]) if block else None, pinned=bool(pin),
                                               spec_text=self.spec_path.read_text(encoding="utf-8")))
                st[used] = st.get(used, 0) + 1
                st["repair_seq"] = n + 1
                if failed:
                    st["repairs_since_tb"] = st.get("repairs_since_tb", 0) + 1
                self.save_mod(keys[mod], st)
                if not rres.ok:
                    stop = dict(status="failed", reason=f"{mod}: Repair failed: {rres.errors[:3]}")
                    break
                patches = json.loads(Path(rres.outputs[repair.OUT]).read_text())
                if (reason := repair.interface_change(patches)) is not None:
                    # an L1 change request may come from a wrong test expectation: the Arbiter rules on each failed Verifier first (P8 retrospective 1)
                    if self.external_tb is None:
                        claim = {"module": mod, "reason": reason}
                        verdicts = [self.arbitrate(lib, top_ir["module"], tbs, gname, mods, c, sts, v, f"r{total}/ic", claim)
                                    for v in failed if v["verifier"] not in skip]
                        if any(x in ("test_wrong", "spec_ambiguous") for x in verdicts):
                            stop = {}   # arbitrate already switched to waiting for approval
                            break
                    elif failed and not st.get("judged"):
                        # external TB run: before accepting the request, judge whether the SPEC or the code is wrong (once per module and run)
                        judgment = self.judge(f"arbiter/judge/{mod}/c{c}/r{n}{self.arch_tag()}", st["ir"], mod_failure, reason, rres.workdir, block)
                        st["judged"] = True
                        if judgment and judgment["verdict"] == "code_wrong":
                            st["judgment"] = judgment
                            st[used] -= 1   # the request changed nothing, so it does not count against the limit
                            self.save_mod(keys[mod], st)
                            tried.pop()
                            continue
                        self.save_mod(keys[mod], st)
                    elif not failed and not st.get("lint_ic_rejected"):
                        st["lint_ic_rejected"] = True
                        st["judgment"] = {
                            "verdict": "code_wrong",
                            "fix": "No testbench failed; this is an E1 lint-only failure. Fix the lint issue in the IR "
                                   "(e.g., replace casex with case/if, match bit widths, or sink unused inputs) without requesting an L1 interface change.",
                        }
                        st[used] -= 1
                        self.save_mod(keys[mod], st)
                        tried.pop()
                        continue
                    self.review("INTERFACE_CHANGE", f"{mod} candidate {c}: Repair requested an L1 change: {reason}", rres.workdir, "repair")
                    stop = dict(status="interface_change")
                    break
                if (sus := repair.suspect(patches)) is not None:
                    # a child module is suspected: hand over to the named sibling's Repair. A module already visited in this failure means a conflict, so the lead decides
                    self.event("suspect", f"{mod} → {sus[0]}: {sus[1][:200]}")
                    claims.append({"module": mod, "suspects": sus[0], "reason": sus[1], "workdir": str(rres.workdir)})
                    if sus[0] in tried:
                        # sibling Repairs keep handing over to each other: the test side may be at fault, so the Arbiter rules once before escalating to the lead
                        # (P8a async_fifo: a failure from the Verifier misreading set_ready escalated as a Repair conflict and the lead could not choose the test)
                        if self.external_tb is None and failed and sig not in sts[mods[0]].get("repeat_arbitrated", []):
                            save_all(repeat_arbitrated=sts[mods[0]].get("repeat_arbitrated", []) + [sig])
                            conflict = {"repairs": total, "modules": tried + [sus[0]],
                                        "note": f"the Repairs of sibling modules pass the cause to each other ({' → '.join(tried + [sus[0]])}). Each module says its side follows the SPEC"}
                            verdicts = [self.arbitrate(lib, top_ir["module"], tbs, gname, mods, c, sts, v, f"r{total}/conflict",
                                                       repeated=conflict) for v in failed if v["verifier"] not in skip]
                            if any(x in ("test_wrong", "spec_ambiguous") for x in verdicts):
                                stop = {}
                                break
                        rp = failure.get("report") or {}
                        pid = self.add_pending({"kind": "repair_conflict", "group": gname, "mods": mods, "c": c,
                                                "remaining": {x: max(0, limit - sts[x]["repairs"]) for x in mods},
                                                "chain": tried + [sus[0]], "claims": claims,
                                                "reqs": [r] if (r := (rp.get("first_failure") or {}).get("req")) else [],
                                                "first_failure": rp.get("first_failure"), "spec": rp.get("spec"), "verify": vtag})
                        self.review("REPAIR_CONFLICT", f"{gname} candidate {c}: the Repairs pass the cause to each other ({' → '.join(tried + [sus[0]])}). "
                                    f"Design-lead decision awaiting {pid} (name the module to fix or restructure with the Architect)", rres.workdir, "repair",
                                    pending=pid)
                        stop = dict(status="waiting_approval", pending=pid)
                        break
                    mod = sus[0]
                    continue
                new = apply(st["ir"], patches)
                h = ir_hash(new.ir)
                if h in st["hashes"]:
                    if self.external_tb is None and failed and sig not in sts[mods[0]].get("repeat_arbitrated", []):
                        save_all(repeat_arbitrated=sts[mods[0]].get("repeat_arbitrated", []) + [sig])
                        repeated = {"repairs": st["repairs"], "modules": mods,
                                    "note": f"Repair returned to the same IR (oscillation), so the Arbiter judges the test/SPEC before stopping"}
                        verdicts = [self.arbitrate(lib, top_ir["module"], tbs, gname, mods, c, sts, v, f"r{total}/osc", repeated=repeated,
                                                   other_passed=passed_vs)
                                    for v in failed if v["verifier"] not in skip]
                        if any(x in ("test_wrong", "spec_ambiguous") for x in verdicts):
                            stop = {}
                            break
                    pp = st.get("partial_pass")
                    if pp and h == pp.get("hash") and all(v["verifier"] not in skip for v in failed):
                        for m in mods:
                            mpp = sts[m].get("partial_pass") or pp
                            sts[m]["ir"] = mpp["ir"]
                            sts[m].update(status="pass", lint=mpp.get("lint", 0), outputs=mpp.get("outputs", []),
                                          passed_verifiers=mpp.get("passed_verifiers", []))
                            self.save_mod(keys[m], sts[m])
                        self.review("OSCILLATION_PARTIAL_PASS",
                                    f"{mod} candidate {c}: oscillated back to the original IR that passed independent Verifier {pp.get('passed_verifiers')}, treated as passing",
                                    rres.workdir)
                        stop = {}
                        break
                    self.review("OSCILLATION", f"{mod} candidate {c}: returned to the same IR (oscillation). Handed to a human", rres.workdir)
                    stop = dict(status="failed", reason=f"{mod}: oscillation")
                    break
                if pin:   # revert if failures increase at the next verification
                    st["undo"] = {"ir": st["ir"], "hist_len": len(st["history"]), "fail_count": nfail, "workdir": str(rres.workdir)}
                st["hashes"].append(h)
                st["history"] += patches
                st["ir"] = new.ir
                self.save_mod(keys[mod], st)
                break
            if stop is not None:
                if stop:
                    save_all(**stop)
                break
        return sts

    def step_modules(self, tree: dict, tbs: list[str]) -> dict[str, dict]:
        """Run the Author candidates of each module in parallel, bundle candidates with the same number, verify, then choose a bundle.
        Children first (here one level below the Block Top)."""
        mods = [n for n, c in tree["children"].items() if c.get("role") != "external"]
        n = self.state.get("author_count") or self.roles.counts.get("author", 1)
        if self.roles.first_pass:
            # run each bundle from Author through verification, and stop the other bundles once one passes completely
            def bundle(c):
                with ThreadPoolExecutor(max(1, len(mods))) as ex:
                    list(ex.map(self.in_thread(lambda m: self.author_step(m, c, tree)), mods))
                return self.candidate_loop(c, mods, tree, tbs)
            self.race(list(range(n)), bundle, lambda c, sts: all(st["status"] == "pass" for st in sts.values()))
        else:
            jobs = [(m, c) for m in mods for c in range(n)]
            with ThreadPoolExecutor(max(1, len(jobs))) as ex:
                list(ex.map(lambda mc: self.author_step(mc[0], mc[1], tree), jobs))
            with ThreadPoolExecutor(max(1, n)) as ex:
                list(ex.map(lambda c: self.candidate_loop(c, mods, tree, tbs), range(n)))
        allst = self.modules()
        with self.lock:   # results left by earlier runs (approval waits, etc.) are replaced with this verdict
            self.state["review"] = [r for r in self.state["review"] if r["code"] not in ("MODULE_FAILED", "BEST_REVISION")]
        # bundle c is usable only if candidate c of every module passed
        ok = sorted([(sum(allst[f"{m}/c{c}"]["repairs"] for m in mods), sum(allst[f"{m}/c{c}"].get("lint", 0) for m in mods), c)
                     for c in range(n) if all(allst.get(f"{m}/c{c}", {}).get("status") == "pass" for m in mods)])   # a stopped candidate may have no record
        chosen = {}
        if not ok:
            for m in mods:
                self.review("MODULE_FAILED", f"{m}: no candidate passed "
                                             f"({[allst[f'{m}/c{c}'].get('reason') or allst[f'{m}/c{c}']['status'] for c in range(n)]})", m)
            for c in range(n):
                if (b := allst[f"{mods[0]}/c{c}"].get("best")) and allst[f"{mods[0]}/c{c}"]["status"] != "waiting_approval":
                    self.review("BEST_REVISION", f"{', '.join(mods)} candidate {c}: revision with the fewest failed tests is {b['verify']} "
                                                 f"({b['fail']})", str(self.dir / "verify" / b["verify"] / "rtl"))
        else:
            chosen = {m: ok[0][2] for m in mods}
            passed = [c for _, _, c in ok]
            if len(passed) >= 2 and self.external_tb is None:
                diff = candidate_diff([allst[f"{mods[0]}/c{c}"]["outputs"] for c in passed])
                if diff:
                    self.review("CANDIDATE_DIFF", f"{', '.join(mods)}: passing candidates give different outputs on the same test ({diff}). "
                                                  "The test has a gap. Sent to the Verifier to strengthen", ", ".join(mods))
                elif self.diff_and_augment(tree, mods, passed, tbs):
                    return self.step_modules(tree, tbs)   # verify every bundle again with the augmented tests
        self.state["chosen"] = chosen
        self.save()
        return chosen

    def group_lib(self, tree: dict, mods: list[str], c: int) -> dict[str, dict]:
        allst = self.modules()
        return {tree["top"]["module"]: tree["top"],
                **{n: (allst[f"{n}/c{c}"]["ir"] if n in mods else ch) for n, ch in tree["children"].items()}}

    def diff_and_augment(self, tree: dict, mods: list[str], passed: list[int], tbs: list[str]) -> bool:
        """Differential simulation between candidates. On a difference the Verifier adds a test for that situation and the passing bundles rerun.
        True if a rerun is needed. Augmentation is limited to limits.candidate_diff_rounds (default 2)."""
        if self.tb_lang == "sv" or any(Path(t).suffix == ".sv" for t in tbs):
            return False
        rnd = self.state.get("diff_rounds", 0)
        limit = self.roles.limits.get("candidate_diff_rounds", 2)
        top = tree["top"]
        hdir = self.dir / "harness"   # the reference model (filtering inputs with legal) imports the harness
        hdir.mkdir(exist_ok=True)
        (hdir / f"{top['module']}_harness.py").write_text(harness_source(Module(top)), encoding="utf-8")
        recs: dict[tuple, dict | None] = {}
        found = None
        for mode, seed in DIFF_RUNS:
            for c in passed:
                files, _ = emit_lib(self.group_lib(tree, mods, c), self.dir / "diffsim" / f"r{rnd}" / f"c{c}" / "rtl", self.cells)
                recs[(c, mode, seed)] = run_diffsim(files, top, mode, seed, self.dir / "diffsim" / f"r{rnd}" / f"c{c}" / f"{mode}{seed}", build_args=self.inc_args,
                                                    model=tbs[0], harness_dir=hdir)
            base = recs[(passed[0], mode, seed)]
            for c in passed[1:]:
                other = recs[(c, mode, seed)]
                if base is None or other is None:
                    found = {"mode": mode, "seed": seed, "a": passed[0], "b": c,
                             "difference": {"kind": "sim_failed", "a_ok": base is not None, "b_ok": other is not None}}
                elif (d := compare(base, other)) is not None:
                    found = {"mode": mode, "seed": seed, "a": passed[0], "b": c, "difference": d,
                             "events": diff_window(base, d), "inputs_accepted": {"A": base["inputs"], "B": other["inputs"]}}
                if found:
                    break
            if found:
                break
        self.finish_step(f"candidate_diffsim_r{rnd}", {"groups": passed, "difference": found})
        if found is None:
            self.event("diffsim", f"differential simulation between candidates: no difference (bundle {passed})")
            return False
        msg = f"{', '.join(mods)}: bundles {found['a']} and {found['b']} give different outputs for the same stimulus ({found['mode']}, seed {found['seed']})"
        if rnd >= limit:
            self.review("CANDIDATE_DIFF", f"{msg}. Strengthening limit of {limit} reached", ", ".join(mods))
            return False
        k = rnd % len(tbs)
        l1 = {x: top[x] for x in ("module", "role", "params", "domains", "ports") if x in top}
        before = Path(tbs[k]).read_text(encoding="utf-8")
        diff_in = {x: found[x] for x in ("mode", "seed", "difference", "events", "inputs_accepted") if x in found}
        if found["difference"].get("kind") != "sim_failed":
            # find the smallest stimulus that keeps the difference and give it to the Verifier as a short scenario
            mdir = self.dir / "diffsim" / f"r{rnd}" / "min"
            files = {c: emit_lib(self.group_lib(tree, mods, c), mdir / f"c{c}" / "rtl", self.cells)[0] for c in (found["a"], found["b"])}
            mini = minimize_diff(files, top, found["mode"], found["seed"], mdir, tbs[0], hdir)
            if mini:
                h = diff_cfg(top, found["mode"], found["seed"])["harness"]
                ins = ", ".join(b["name"] for b in h["bundles"] if not b["dut_drives"])
                diff_in = {"mode": found["mode"], "difference": mini["difference"], "inputs_accepted": mini["inputs_accepted"],
                           "scenario": {"total_cycles": mini["total_cycles"],
                                        "background": f"after {INIT_RESET_CYCLES} initial reset cycles, random transactions are sent on the input bundles ({ins}) "
                                                      "in about 70% of the cycles (only values the SPEC allows). Apart from the events below, output ready=1, "
                                                      "lone inputs=0, no reset",
                                        "events": describe(mini["plan"], h)}}
                self.finish_step(f"candidate_diffsim_r{rnd}_min", {k2: mini[k2] for k2 in ("difference", "episodes", "total_cycles", "runs")}
                                 | {"events": describe(mini["plan"], h)})
                self.event("diffsim_min", f"stimulus reduced: {mini['episodes']} events, {mini['total_cycles']} cycles ({mini['runs']} runs)")
        attempts = self.roles.limits.get("augment_attempts", 2)
        feedback, new = None, None
        for a in range(attempts):
            res = self.agent("verifier", verifier.make_augment_task(
                f"verifier/v{k}/diff{rnd}" + (f"a{a}" if a else ""), l1, self.spec_path, Path(tbs[k]),
                diff_in | ({"previous_attempt": feedback} if feedback else {})), verifier.check_augment(l1, before))
            if not res.ok:
                self.state["diff_rounds"] = rnd + 1
                self.review("CANDIDATE_DIFF", f"{msg}. Verifier {k} could not strengthen the test: {res.errors[:3]}", ", ".join(mods))
                self.save()
                return False
            if (reason := verifier.spec_undefined(Path(res.workdir))) is not None:
                self.state["diff_rounds"] = rnd + 1
                self.review("CANDIDATE_DIFF_UNDEFINED", f"{msg}. Verifier {k}: behavior the SPEC does not define ({reason[:300]})",
                            ", ".join(mods), "verifier")
                self.save()
                return False
            cand = res.outputs[verifier.out_rel(l1["module"])]
            # an augmented test must separate the candidates. If all fail the test is probably defective; if all pass the situation was not reproduced
            runs = {c: self.verify(self.group_lib(tree, mods, c), top["module"], [cand], f"augment_r{rnd}a{a}_c{c}",
                                    py_check=False)["e2"][0]
                    for c in passed}
            ok = [c for c in passed if runs[c]["ok"]]
            self.event("augment_check", f"strengthened test attempt {a}: passing bundles {ok} / {passed}")
            if 0 < len(ok) < len(passed):
                new = cand
                break
            feedback = {"result": "every candidate that had passed fails. Suspect a defect of the test itself (expected value handling, scenario setup) first"
                        if not ok else "every candidate that had passed still passes. The differing situation was not reproduced",
                        "failures": {f"candidate {i}": [f["message"][:400] for f in runs[c]["findings"][:2]] for i, c in enumerate(passed)}}
            if not ok and a == attempts - 1:
                new = cand   # still all failing: all candidates may be wrong, so adopt it and let the Arbiter and a person judge
        self.state["diff_rounds"] = rnd + 1
        if new is None:
            self.review("CANDIDATE_DIFF", f"{msg}. The strengthened test of Verifier {k} did not separate the candidates", ", ".join(mods))
            self.save()
            return False
        self.state.setdefault("tb_history", []).append({"verifier": k, "from": tbs[k], "to": new, "diff_round": rnd})
        tbs[k] = new
        self.state["tb_rev"] = self.state.get("tb_rev", 0) + 1
        self.state["steps"]["verifiers"] = tbs
        self.event("tb_augment", f"{msg} → strengthening the test of Verifier {k}")
        for c in passed:
            for m in mods:
                key = f"{m}/c{c}"
                st = self.mod_state(key)
                st["status"] = "running"
                self.save_mod(key, st)
        self.save()
        return True

    def step_integrate(self, tree: dict, chosen: dict, tbs: list[str]) -> dict:
        lib = {tree["top"]["module"]: tree["top"]}
        allst = self.modules()
        for n, ch in tree["children"].items():
            lib[n] = allst[f"{n}/c{chosen[n]}"]["ir"] if n in chosen else ch
        active_tbs = list(tbs)
        passed_vs = [set(allst[f"{n}/c{chosen[n]}"].get("passed_verifiers", range(len(tbs)))) for n in chosen]
        if passed_vs and self.external_tb is None:
            common_vs = sorted(set.intersection(*passed_vs))
            if 0 < len(common_vs) < len(tbs):
                active_tbs = [tbs[i] for i in common_vs if i < len(tbs)]
        final = self.verify(lib, tree["top"]["module"], active_tbs, "integration")
        for n, r in lib.items():   # hand-written synchronization that checks cannot confirm (Gray code) is left as a review item
            for i in v8_domain(Module(r), {k: Module(v) for k, v in lib.items()}):
                if i.severity == "warning" and i.message.startswith("Gray code"):
                    self.review("CDC_REVIEW", i.message, f"{n}/{i.node}", "validator")
        rtl = self.dir / "rtl"
        rtl.mkdir(exist_ok=True)
        mods = {n: Module(r) for n, r in lib.items()}
        for n, m in mods.items():
            if m.role == "external":   # keep the registered RTL with the results
                (self.dir / "ir" / f"{n}.ir.json").write_text(json.dumps(lib[n], ensure_ascii=False, indent=1), encoding="utf-8")
                for f in external_files(m):
                    if f.exists():
                        shutil.copy(f, rtl / f.name)
                continue
            e = emit(m, mods)
            (rtl / f"{n}.sv").write_text(with_directives(e.text, n == tree["top"]["module"], self.directives), encoding="utf-8")
            # used to map external reports to IR nodes
            (rtl / f"{n}.srcmap.json").write_text(json.dumps(e.sourcemap, ensure_ascii=False), encoding="utf-8")
            (self.dir / "ir" / f"{n}.ir.json").write_text(json.dumps(lib[n], ensure_ascii=False, indent=1), encoding="utf-8")
            if m.role in ("top", "block_top"):   # SDC skeleton (input to PI STA and SDC checks)
                from pipeline.emitter.sdc import emit_sdc
                (rtl / f"{n}.sdc").write_text(emit_sdc(m, mods), encoding="utf-8")
        for cell in self.cells:   # keep standard cells (synchronizers, etc.) with the RTL
            if Path(cell).suffix == ".sv" and Path(cell).exists():
                (rtl / Path(cell).name).write_text(Path(cell).read_text(encoding="utf-8"), encoding="utf-8")
        self.finish_step("integration", {"ok": final["ok"], "e1": final["e1"], "e2": [{k: x[k] for k in ("verifier", "ok")} for x in final["e2"]],
                                         "py_equiv": final["py_equiv"]})
        return final

    def step_sim_model(self) -> None:
        """Simulation model path. Per candidate, the Author fixes until every testbench passes (limit repair_per_candidate)."""
        spec = load_spec(self.spec_path)
        top_l1, _ = block_top_l1(spec)
        top, l1_json = top_l1["module"], json.dumps(top_l1, ensure_ascii=False, indent=1)
        self.review("SIM_MODEL", f"{top} is a simulation model, so it is not a target of synthesis and PPA (not usable as synthesis RTL)", "9. Implementation constraints")
        tbs = []
        if self.external_tb is None:
            for v in range(self.roles.counts.get("verifier", 1)):
                name = f"sim_model/verifier/v{v}"
                res = self.agent("verifier", sim_model.verifier_task(name, top, self.spec_path, l1_json), sim_model.check_tb(top_l1))
                if res.ok:
                    tbs.append(Path(res.outputs[sim_model.tb_rel(top)]))
            if not tbs:
                self.state["status"] = "failed"
                self.review("VERIFIER_FAILED", "there is no usable testbench")
                return
        limit = self.roles.limits.get("repair_per_candidate", 3)
        for c in range(self.roles.counts.get("author", 1)):
            key, st = f"{top}/c{c}", self.mod_state(f"{top}/c{c}")
            model, log = None, ""
            for r in range(limit + 1):
                name = f"sim_model/author/c{c}/r{r}"
                task = sim_model.author_task(name, top, self.spec_path, l1_json, model, log) if r else \
                    sim_model.author_task(name, top, self.spec_path, l1_json)
                res = self.agent("author", task, sim_model.check_model(top_l1))
                if not res.ok:
                    st.update(status="author_failed", reason="; ".join(res.errors)[:500])
                    break
                model = Path(res.outputs[sim_model.model_rel(top)])
                if self.external_tb is not None:
                    ext_r = self.external_tb([model], top, self.dir / "verify" / f"c{c}_r{r}_ext")
                    out = {"ext": {"ok": bool(ext_r.get("ok")), "log": ext_r.get("log_tail") or ext_r.get("error") or ""}}
                else:
                    out = {f"tb{i}": sim_model.run_tb(model, tb, top, self.dir / "verify" / f"c{c}_r{r}_tb{i}") for i, tb in enumerate(tbs)}
                st.update(repairs=r)
                if all(x["ok"] for x in out.values()):
                    dst = self.dir / "sim_model" / f"c{c}"
                    dst.mkdir(parents=True, exist_ok=True)
                    shutil.copy(model, dst / f"{top}.sv")
                    st.update(status="pass", reason=None)
                    break
                log = json.dumps(out, ensure_ascii=False, indent=1)
                st.update(status="failed", reason=next(x["log"] for x in out.values() if not x["ok"])[-500:])
            self.save_mod(key, st)
        passed = sorted((v["repairs"], k) for k, v in self.modules().items() if v["status"] == "pass")
        if not passed:
            self.state["status"] = "failed"
            self.review("MODULE_FAILED", f"the {top} simulation model did not pass the testbench", "sim_model")
            return
        c = int(passed[0][1].rsplit("/c", 1)[1])
        (self.dir / "rtl").mkdir(exist_ok=True)
        shutil.copy(self.dir / "sim_model" / f"c{c}" / f"{top}.sv", self.dir / "rtl" / f"{top}.sv")
        self.state["chosen"], self.state["status"] = {top: c}, "pass"

    def execute(self) -> dict:
        try:
            if not self.step_spec():
                self.state["status"] = "spec_rejected"
                return self.report()
            if spec_check.is_sim_model(load_spec(self.spec_path)):
                self.state["sim_model"] = True
                self.step_sim_model()
                return self.report()
            tree = self.step_architect()
            if tree is None:
                self.state["status"] = "failed"
                why = "; ".join(getattr(self, "architect_errors", []))[:1500]
                self.review("ARCHITECT_FAILED", "the Architect could not build the module tree" + (f": {why}" if why else ""))
                return self.report()
            tbs = self.step_verifiers(tree["top"])
            if tbs:
                if self.external_tb is None or self.co_verify:
                    tbs = self.apply_decisions(tree, tbs)
                tree = self.apply_lead_decisions(tree)
            if not tbs:
                self.state["status"] = "failed"
                self.review("VERIFIER_FAILED", "there is no usable Verifier test")
                return self.report()
            self.step_external_repair(tree)
            chosen = self.step_modules(tree, tbs)
            mods = [n for n, c in tree["children"].items() if c.get("role") != "external"]
            if len(chosen) < len(mods):
                waiting = any(st["status"] == "waiting_approval" for st in self.modules().values())
                self.state["status"] = "waiting_approval" if waiting else "failed"
                return self.report()
            final = self.step_integrate(tree, chosen, tbs)
            self.state["status"] = "pass" if final["ok"] else "failed"
            if (self.state.get("seed") or {}).get("kind") == "external_repair" and final["ok"]:
                self.review("EXTERNAL_RECHECK", "external report items were fixed and pipeline verification passes. Recheck with the external tool", "integration")
        except BudgetExceeded as e:
            self.state["status"] = "budget_exceeded"
            self.review("BUDGET", str(e))
        except QuotaExceeded as e:
            # finished steps and tasks are saved. After the limit resets, continue with the same command.
            self.state["status"] = "paused_quota"
            self.event("quota", str(e))
        return self.report()

    def report(self) -> dict:
        st = self.state
        rep = {"status": st["status"], "spec": st["spec"], "agent_runs": st["agent_runs"], "chosen": st.get("chosen"),
               "sim_model": bool(st.get("sim_model")),
               "candidates": {k: {x: v.get(x) for x in ("status", "repairs", "lint", "reason", "arbiter")}
                              for k, v in self.modules().items()},
               "integration": st["steps"].get("integration"), "pending": st.get("pending", []),
               "review": st["review"], "events": st["events"]}
        self.save()
        (self.dir / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        return rep


INIT_RESET_CYCLES = 10
DIFF_RUNS = [("steady", 1), ("steady", 2), ("reset", 3), ("reset", 4)]


MODULE_DEF_RE = re.compile(r"^\s*module\s+([A-Za-z_]\w*)", re.M)


def with_lib(task, cells: dict[str, dict]):
    """Give the interfaces of the provided cells to a task that validates instances of them."""
    for name, l1 in cells.items():
        task.inputs[f"lib/{name}.ir.json"] = json.dumps(l1, ensure_ascii=False, indent=1)
    if cells:
        task.text += "\n`lib/` holds the interfaces of the provided modules; validate with `--lib lib`.\n"
    return task


def authored_children(top_ir: dict, children: dict[str, dict]) -> dict[str, dict]:
    """A single-module design (no submodules or instances) lets the Author write the Block Top itself (only the Block Top L1, role block_top).
    A Block Top marked has_logic is written by the Author next to its submodules, starting from the Architect's instances."""
    if top_ir.get("has_logic"):
        return {**children, top_ir["module"]: top_ir}
    if children or top_ir.get("instances"):
        return children
    return {top_ir["module"]: {k: top_ir[k] for k in ("module", "role", "params", "domains", "ports") if k in top_ir}}


def cell_modules(cells: list[Path]) -> dict[str, Path]:
    """Module name → file, for modules defined by the cell files."""
    out: dict[str, Path] = {}
    for c in cells:
        for n in MODULE_DEF_RE.findall(Path(c).read_text(encoding="utf-8", errors="replace")):
            out.setdefault(n, Path(c).resolve())
    return out


def external_files(m: Module) -> list[Path]:
    """Registered RTL files of an external module (absolute paths, or relative to the IR file). Only files that exist are returned."""
    base = m.path.parent if m.path else Path.cwd()
    return [p for f in m.raw.get("rtl_files", []) if (p := (Path(f) if Path(f).is_absolute() else base / f).resolve()).is_file()]


def env_cause(vres: dict) -> str | None:
    """If the only failure is the external TB and its cause is the environment, return that cause (submission, grading)."""
    failed = [x for x in vres.get("e2", []) if not x.get("ok")]
    causes = {x.get("cause") for x in failed}
    if failed and all(x.get("verifier") == "ext" for x in failed) and causes <= {"submission", "grading"} and not vres.get("e1"):
        return sorted(causes)[0]
    return None


def with_directives(text: str, is_top: bool, directives: str) -> str:
    """Append header directives to the emitted Block Top text. At the end, so source map line numbers do not move; the emitted RTL itself uses no macros
    (they are expanded to values). The testbench compiled afterwards sees the macros."""
    if not (is_top and directives.strip()):
        return text
    return text.rstrip("\n") + "\n\n// compiler directives given by the design header (the external testbench uses the same macros)\n" + directives.strip() + "\n"


def emit_lib(lib: dict[str, dict], rtl: Path, cells: list[Path], directives: str = "", top: str | None = None) -> tuple[list[Path], dict]:
    """Emit the IR bundle as SV → (file list, source map per module). directives are appended to the top file (Run.directives)."""
    rtl.mkdir(parents=True, exist_ok=True)
    mods = {n: Module(r) for n, r in lib.items()}
    files, maps = list(cells), {}
    for n, m in mods.items():
        if m.role == "external":
            files += [f for f in external_files(m) if f not in files]
            continue
        e = emit(m, mods)
        (rtl / f"{n}.sv").write_text(with_directives(e.text, n == top, directives), encoding="utf-8")
        files.append(rtl / f"{n}.sv")
        maps[n] = e.sourcemap
    return files, maps


def diff_cfg(top_ir: dict, mode: str, seed: int, model: str | None = None, harness_dir: Path | None = None,
             cycles: int = 3000, drain: int = 600) -> dict:
    from pipeline.tb.gen import harness_config, signal_widths

    return {"harness": harness_config(Module(top_ir)), "widths": signal_widths(top_ir), "mode": mode, "seed": seed,
            "cycles": cycles, "drain": drain, "model": model, "harness_dir": str(harness_dir) if harness_dir else None}


def run_diffsim(files: list[Path], top_ir: dict, mode: str, seed: int, build_dir: Path, model: str | None = None,
                harness_dir: Path | None = None, plan: dict | None = None, rebuild: bool = True,
                build_args: list[str] | None = None) -> dict | None:
    """Drive one candidate with differential stimulus and return the output record. None if the simulation does not finish or fails.
    With plan, use that stimulus plan (while shrinking). With rebuild=False, reuse the built simulator."""
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    cfg = diff_cfg(top_ir, mode, seed, model, harness_dir) | ({"plan": plan} if plan else {})
    (build_dir / "diff_cfg.json").write_text(json.dumps(cfg), encoding="utf-8")
    out = build_dir / "diff_out.json"
    out.unlink(missing_ok=True)
    pads, sim_top = pad_top(top_ir, build_dir / "pad")   # an inout Block Top uses a pad wrapper as top
    sim([*files, *pads], sim_top, "diffsim", ROOT / "pipeline" / "tb", build_dir,
        env={"DIFF_CFG": str((build_dir / "diff_cfg.json").resolve()), "DIFF_OUT": str(out.resolve())},
        harness_dir=harness_dir, rebuild=rebuild, timeout_s=300, build_args=build_args)
    return json.loads(out.read_text()) if out.exists() else None


def minimize_diff(files: dict[int, list[Path]], top_ir: dict, mode: str, seed: int, work: Path, model: str | None,
                  harness_dir: Path | None, budget: int = 150, sim_fn=None, plan_opts: dict | None = None) -> dict | None:
    """Find the smallest stimulus that keeps the output difference of two candidates (two keys of files) (simulation only, no agent).
    1) cut after the point of difference, 2) remove reset, backpressure and lone input events by delta debugging.
    sim_fn(candidate key, plan, rebuild) → record: for candidates built differently (the original RTL of P11 R6 needs -G and include).
    plan_opts are added to the stimulus plan settings (R6 `joint_reset`)."""
    ca, cb = sorted(files)
    cfg = diff_cfg(top_ir, mode, seed, model, harness_dir) | (plan_opts or {})
    plan = make_plan(cfg)
    built: set[int] = set()
    runs = 0
    last: dict = {}

    def differs(p: dict) -> dict | None:
        nonlocal runs
        runs += 1
        recs = []
        for c in (ca, cb):
            if sim_fn is not None:
                recs.append(sim_fn(c, p, c not in built))
            else:
                recs.append(run_diffsim(files[c], top_ir, mode, seed, work / f"c{c}", model, harness_dir, plan=p,
                                        rebuild=c not in built))
            built.add(c)
        if None in recs:
            d = {"kind": "sim_failed", "a_ok": recs[0] is not None, "b_ok": recs[1] is not None}
        else:
            d = compare(recs[0], recs[1])
        if d:
            last.update(diff=d, recs=recs)
        return d

    d = differs(plan)
    if not d:
        return None
    anchor = next((t[1] for t in (d.get("a"), d.get("b")) if t), None) or \
        max([t[1] for t in d.get("a_prev", []) + d.get("b_prev", [])], default=plan["total"])
    for margin in (50, 200, 800):
        tp = truncate(plan, anchor + margin)
        if differs(tp):
            plan = tp
            break
    eps, n = episodes(plan), 2
    while eps and runs < budget:
        n = min(n, len(eps))
        size = -(-len(eps) // n)
        for i in range(0, len(eps), size):
            chunk = eps[i:i + size]
            p2 = without(plan, chunk)
            if differs(p2):
                plan, eps = p2, eps[:i] + eps[i + size:]
                n = max(n - 1, 2)
                break
            if runs >= budget:
                break
        else:
            if n >= len(eps):
                break
            n = min(n * 2, len(eps))
    final = differs(plan) or last.get("diff")
    return {"plan": plan, "difference": final, "episodes": len(episodes(plan)), "total_cycles": plan["total"], "runs": runs,
            "inputs_accepted": {"A": last["recs"][0]["inputs"] if last.get("recs") and last["recs"][0] else None,
                                "B": last["recs"][1]["inputs"] if last.get("recs") and last["recs"][1] else None}}


def diff_window(rec: dict, diff: dict, limit: int = 300) -> list:
    """Stimulus events up to the point of difference (reset, ready, lone input changes)."""
    ev = rec["events"]
    if rec.get("probe_at") is not None:
        last = [max([c for c in r if c < rec["probe_at"]], default=0) for r in rec["resets"].values()]
        start = min(last) - 100
        ev = [e for e in ev if e[1] >= start and e[1] <= rec["probe_at"]]
    elif diff.get("kind") == "data":
        ev = [e for e in ev if diff["a"][1] - 300 <= e[1] <= diff["a"][1]]
    return ev[-limit:]


def load_decisions(run_dir: Path) -> list[dict]:
    p = Path(run_dir) / "decisions.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def _seq(st: dict) -> int:
    """Repair task number. Unlike the revertible count (repairs), it only grows, so task names (cache keys) never collide."""
    return st.get("repair_seq", st["repairs"])


def _assumption(a: dict) -> str:
    return (f"[{', '.join(a['affects'])}] " if a.get("affects") else "") + a["text"]


def _sim_type(rule: str) -> str:
    """Classify a sim failure. A timeout is treated as hanging RTL and goes to Repair. A failed IR SVA assert is the RTL side (Repair),
    a failed assume means the test input broke a design assumption (Verifier)."""
    if rule in ("AssertionError", "T1_INIT", "SVA_ASSERT"):
        return "sim_mismatch"
    return "sim_hang" if rule == "SIM_TIMEOUT" else "tb_error"


def _load_model(tb: str, harness_dir: Path | None = None):
    import importlib.util

    for p in (harness_dir, Path(tb).parent):
        if p and str(p) not in sys.path:
            sys.path.insert(0, str(p))
    spec = importlib.util.spec_from_file_location(f"vm_{abs(hash(tb))}", tb)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.Model()


def verifier_diff(tbs: list[str], l1: dict, n: int = 300, seed: int = 7, harness_dir: Path | None = None) -> str | None:
    """Feed the reference models the same random inputs and compare the expected outputs (differential check between Verifiers)."""
    from pipeline.tb.gen import harness_config, signal_widths

    cfg = harness_config(Module(l1))
    widths = signal_widths(l1)
    ins = [b for b in cfg["bundles"] if not b["dut_drives"]]
    if not ins:
        return None
    try:
        models = [_load_model(t, harness_dir) for t in tbs]
    except Exception as e:  # the differential check is impossible if the model cannot be read
        raise ImportError(str(e)) from e
    rng = random.Random(seed)
    for i in range(n):
        b = rng.choice(ins)
        txn = {d: rng.getrandbits(widths.get(d, 8)) for d in b["data"]}
        outs = []
        for m in models:
            if hasattr(m, "legal") and not m.legal(b["name"], dict(txn)):
                outs.append(None)
                continue
            try:
                outs.append([(o[0], o[1]) for o in (m.on_input(b["name"], dict(txn)) or [])])
            except Exception as e:
                outs.append(f"exception {type(e).__name__}")
        real = [o for o in outs if o is not None]
        if len({json.dumps(o, sort_keys=True, default=str) for o in real}) > 1:
            return f"input #{i} {b['name']} {txn}: {real}"
    return None


def candidate_diff(outputs: list[list[str]]) -> str | None:
    """Compare the actual output transactions each candidate produced in the same Verifier test."""
    base = outputs[0]
    for other in outputs[1:]:
        for a_dir, b_dir in zip(base, other):
            for res in sorted(Path(a_dir).glob("*.result.json")):
                b = Path(b_dir) / res.name
                if not b.exists():
                    continue
                oa, ob = json.loads(res.read_text()).get("outputs"), json.loads(b.read_text()).get("outputs")
                if oa != ob:
                    return f"{res.name.removesuffix('.result.json')}"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="run the pipeline (SPEC → RTL)")
    ap.add_argument("spec")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--roles", default=str(ROOT / "config" / "roles.json"))
    ap.add_argument("--cells", nargs="*")
    ap.add_argument("--seed", type=Path, help="rerun information (JSON). Read only on the first run")
    ap.add_argument("--tb-lang", choices=["cocotb", "sv"], help="internal Verifier testbench language (default: roles.json or cocotb)")
    ap.add_argument("--no-isolate", action="store_true", help="do not isolate (only for tests using fake agents)")
    args = ap.parse_args(argv)
    seed = json.loads(args.seed.read_text(encoding="utf-8")) if args.seed else None
    run = Run(Path(args.run_dir), Path(args.spec), roles_mod.load(args.roles), [Path(c) for c in args.cells] if args.cells else None,
              isolate=not args.no_isolate, seed=seed, tb_lang=args.tb_lang)
    rep = run.execute()
    print(json.dumps({k: rep[k] for k in ("status", "agent_runs", "chosen", "candidates")}, ensure_ascii=False, indent=1))
    return 0 if rep["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
