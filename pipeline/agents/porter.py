"""Porter 에이전트 (P11 R3): 원본 RTL 모듈 하나의 동작을 IR의 L2, L3로 옮긴다. 모듈 구조는 원본과 1:1이다.

볼 수 있는 것: 확정한 이 모듈의 IR 초안(L1, L0), 원본 모듈 글자와 헤더, 이식을 마친 하위 모듈 IR, 마무리할 연결과 R1 검토 내용,
IR 안내서와 예시. SPEC은 없다 (원본이 기준).
쓸 수 있는 것: `out/<모듈>.ir.json` 하나.
도구: `pl.py validate`(Validator), `pl.py porteq`(원본 RTL과 방출 RTL의 사이클 비교, R4와 같은 판정).
종료 게이트: Validator V1~V10 통과, L1과 인스턴스(이름, 모듈, 파라미터, domain_map)와 R2 연결이 초안 그대로, 조각 언어.
고치기 과제(make_fix_task): R4가 원본과 다르다고 판정하면 첫 차이와 자극 정보를 받아 IR을 고친다.
"""
from __future__ import annotations

import json
from pathlib import Path

from pipeline.agents.author import EXAMPLES, GUIDE, LANG_NOTE, PY_EXAMPLES
from pipeline.agents.task import Task
from pipeline.ir.model import Module, frozen_l1
from pipeline.validator.checks import errors, validate

TASK = """\
# Task: port the original RTL module {module} to IR

You are the Porter agent of an RTL generation pipeline. You port the behavior of one original RTL module to IR (L2, L3).
The RTL emitted from the IR must produce **the same outputs, cycle for cycle,** as the original. The module structure is 1:1 with the original.

## Inputs
- `draft.json`: the IR draft of this module. L1 (params, domains, ports) and L0 (instances, connections, wire signals for connections) are fixed
- `source/{module}.sv`: the original module text. `source/headers/`: headers the original includes
- `notes.json`: what R1 left. `pending` (below), `renames` (names changed because they are SV reserved words: original → IR), `macro_params` (localparams moved from macros or package
  constants), `reviews` (review items for this module: reset style, initial values, removed parameters, etc.)
- `lib/`: IRs of submodules already ported{children}
- `guide.md`: the IR authoring guide. Read it first
- `examples/`: IR examples of other modules (for format reference)

## What to do
1. Read `guide.md`, then read the original module.
2. Write the full IR to `{out}`, containing the draft unchanged and filling in L2 (types, signals, output port kind/reset) and L3 (blocks, and functions and assertions if needed).
   - Port the original's `always @(posedge ...)` to `seq` blocks (the Emitter wraps the domain's clock and reset), combinational logic to `comb` blocks,
     and state machines to `fsm` or `seq`. Port the original's `function`/`task` (without delays) to `functions` (if the body reads or writes module signals,
     turn them into arguments). Port the original's concurrent assertions (`assert property`) to `assertions`.
     `always @(negedge clk ...)` becomes a `seq` block in the draft's falling-edge domain (`edge: neg`).
   - For `generate`, port only the branch selected by the already fixed parameters (logic in `generate for` becomes a `for` loop inside a fragment).
   - If one `always` mixes registers with and without reset, split it into two `seq` blocks (V7).
   - A register without reset that has only an initial value (`reg x = v`) gets reset value v, matching the other registers of the same block.
   - Make the original's width conversions explicit with casts or slices.
   - Make the `pending` connections in `notes.json` behave exactly like the original's connection expressions: build the expression with an internal wire signal and a `comb` block,
     and connect with a single name (`self.<signal>`). Inputs left unconnected in the original are tied to 0.
3. Fix until `python3 tools/pl.py validate {out} --l1 draft.json{lib_arg}` gives `"ok": true`.
4. Compare with the original using `python3 tools/pl.py porteq {out}{lib_arg} --ref ref`. Fix until `"status"` becomes `equal`.
   `reset_only` (differences only right after the reset interval) may be left as is if it comes from reset-less flops in the original (R1 rejects originals with mixed reset styles).

## Rules
{lang_note}- Do not create or modify files other than `{out}`.
- Do not change the draft's L1, instances or connections. Use names exactly as in the original (including renamed ones).
- Do not add behavior not in the original or "fix" the original behavior. Port it as-is even if the original looks odd.
- The original's tasks cannot be written in IR (synthesizable RTL rule). Write the same behavior out in a `comb` block or port it to a function that returns a value.
  Do not port system tasks such as `$display` or PLI calls (simulation only).
- For `generate if`, port only the branch selected by the fixed parameter values. Parameters R1 removed (unused_param in `notes.json` reviews, which records the fixed value) are
  selected by that fixed value (2026-10-22 axis_async_fifo: PAUSE_ENABLE=1, but the branch for the default 0 was ported).
"""

FIX = """\

## Differs from the original (R4 verdict)
The RTL emitted from your IR (`prev.ir.json`) produced outputs different from the original. `mismatch.json` has the first difference (domain, cycle, port, original value,
IR value) and the stimulus (mode, seed). Starting from `prev.ir.json`, write the whole fixed IR to `{out}`, and redo checks 3 and 4 above.
"""


def out_rel(module: str) -> str:
    return f"out/{module}.ir.json"


def make_task(name: str, draft: dict, source: Path, headers: list[Path], notes: dict, lib: dict[str, dict],
              ref_dir: Path, lang: str = "sv", prev: dict | None = None, mismatch: dict | None = None) -> Task:
    module = draft["module"]
    inputs: dict = {"draft.json": json.dumps(draft, ensure_ascii=False, indent=1), f"source/{module}.sv": source,
                    "notes.json": json.dumps(notes, ensure_ascii=False, indent=1), "guide.md": GUIDE, "ref": ref_dir}
    for h in headers:
        inputs[f"source/headers/{h.name}"] = h
    for e in EXAMPLES:
        inputs[f"examples/{e.name}"] = e
    for e in PY_EXAMPLES if lang == "py" else []:
        inputs[f"examples/py/{e.name}"] = e
    for cname, cir in lib.items():
        inputs[f"lib/{cname}.ir.json"] = json.dumps(cir, ensure_ascii=False, indent=1)
    out = out_rel(module)
    text = TASK.format(module=module, out=out, children=" (empty if there are no sub-instances)" if not lib else "",
                       lib_arg=" --lib lib" if lib else "", lang_note=LANG_NOTE[lang])
    if prev is not None:
        inputs["prev.ir.json"] = json.dumps(prev, ensure_ascii=False, indent=1)
        inputs["mismatch.json"] = json.dumps(mismatch or {}, ensure_ascii=False, indent=1)
        text += FIX.format(out=out)
    return Task("porter", name, text, inputs=inputs, outputs=[out], write_scope=["out/", ".porteq/"])


def frozen_l0(raw: dict) -> dict:
    """R2에서 확정한 구조: 인스턴스 전체와 연결 (Porter가 연결을 더할 수는 있지만 지우거나 바꾸지 않음)."""
    return {"instances": raw.get("instances", []), "connections": raw.get("connections", [])}


def check(draft: dict, lib: dict[str, dict], lang: str = "sv"):
    """종료 게이트: Validator, L1 동결, 인스턴스 동결, 초안 연결이 모두 남아 있음, 조각 언어."""
    def _check(work: Path) -> list[str]:
        try:
            raw = json.loads((work / out_rel(draft["module"])).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            return [f"IR을 읽을 수 없음: {e}"]
        mods = {n: Module(c) for n, c in lib.items()}
        errs = [str(i) for i in errors(validate(Module(raw), mods))]
        mine, frozen = frozen_l1(raw), frozen_l1(draft)
        errs += [f"[동결] {k}: 초안 L1과 다름" for k in frozen if mine.get(k) != frozen.get(k)]
        if raw.get("instances", []) != draft.get("instances", []):
            errs.append("[동결] instances: 초안과 다름 (인스턴스 이름, 모듈, 파라미터, domain_map은 원본 그대로)")
        have = {(c["from"], c["to"]) for c in raw.get("connections", [])}
        lost = [c["id"] for c in draft.get("connections", []) if (c["from"], c["to"]) not in have]
        if lost:
            errs.append(f"[동결] 초안의 연결이 빠지거나 바뀜: {', '.join(lost[:10])}")
        if raw.get("lang", "sv") != lang:
            errs.append(f'[lang] 조각 언어는 "{lang}"임 (IR의 lang: "{raw.get("lang", "sv")}")')
        return errs
    return _check


def make_ref_dir(r1: dict, dest: Path) -> Path:
    """에이전트 작업 디렉터리에 둘 원본 묶음 (`pl.py porteq`가 읽음): 원본 파일과 상대 경로로 쓴 r1 요약."""
    import shutil

    dest.mkdir(parents=True, exist_ok=True)
    src = dest / "src"
    src.mkdir(exist_ok=True)
    units, headers, wrapped = [], [], []
    for k, u in enumerate(r1["units"]):
        name = f"{k:02d}_{Path(u).name}"
        shutil.copy(r1.get("sim_units", {}).get(u, u), src / name)   # 시뮬레이션 사본이 있으면 그것
        units.append(f"src/{name}")
        if u in r1.get("wrapped", []):
            wrapped.append(f"src/{name}")
    for h in r1.get("headers", []):
        shutil.copy(h, src / Path(h).name)
        headers.append(f"src/{Path(h).name}")
    summary = {"inputs": {**r1["inputs"], "incdirs": [], "files": []}, "units": units, "headers": headers, "wrapped": wrapped,
               "modules": {n: {k: m[k] for k in ("renames", "removed_params") if k in m} for n, m in r1["modules"].items()},
               "top": r1["top"],
               "order": r1["order"]}
    (dest / "ref.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return dest
