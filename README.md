# RTL Factory

An IR-based harness that generates RTL from a SPEC and builds IR and SPEC from verified original RTL. It was split off from [chip-design-department](../chip-design-depart) to use its execution layer (pipeline) on its own, without the department layer (Seats, gateway, pipeline API) (2026-10-23, based on original commit `673bb08`).

| Flow | Input | Output |
| --- | --- | --- |
| RTL generation | SPEC (Markdown, 10 sections) | IR, SystemVerilog, source map, SDC skeleton, verification results, report |
| RTL → SPEC (porting) | original RTL (.v, .sv, headers, defines) | ported IR cycle-equivalent to the original, SPEC, generated harness |

The two flows are one bundle, because the last step of the porting flow (R6) is a SPEC fidelity check that runs RTL generation again from the SPEC alone and compares with the original.

| Document | Content |
| --- | --- |
| [docs/llm_rtl_pipeline_design.md](./docs/llm_rtl_pipeline_design.md) | SPEC format, pipeline, IR schema, Validator, verification, porting |
| [docs/spec_template.md](./docs/spec_template.md) | the 10 sections of an input SPEC |
| [docs/spec_reading_guide.md](./docs/spec_reading_guide.md) | guide telling agents that read a SPEC the purpose and binding force (contract, constraint, basis, reference) of each section. Given to every role task as `spec_guide.md` |
| [docs/rtl_coding_rules.md](./docs/rtl_coding_rules.md) | rules generated RTL follows and the checks that enforce them |
| [docs/glossary.md](./docs/glossary.md) | terms used in documents and code |

---

## 1. Architecture

### 1.1 Core principles

| Principle | Content |
| --- | --- |
| IR is the only source | RTL is always emitted from IR. There is no reverse parsing of RTL back into IR; every change goes into the SPEC or a patch. |
| Structure by tools, behavior by LLM | Hierarchy, interfaces and state declarations are JSON and guaranteed by tools. Behavior is fragments (SV or cycle-level Python) inside typed slots, so an error narrows to one fragment. |
| Deterministic control flow | Order, branching, repetition limits and gates are decided by the scheduler. Agents do not exchange messages; they communicate only through artifacts. |
| Isolation of generation and verification | Author and Verifier cannot see each other's artifacts. Isolation is enforced not by prompts but by work directories (macOS sandbox), the patch apply tool and Validator V11 (freeze hash). |
| Based on coding agents | All LLM use is headless coding agent sessions (Claude Code by default). No code calls a model API directly. |
| Human decisions | Changes of expected values (tests), Repair conflicts and the L1 confirmation of porting R2 are decided by a person. Gates during a run do not stop it; they are left as review items. |

### 1.2 RTL generation (SPEC → RTL)

```mermaid
flowchart LR
  SPEC[SPEC Markdown] --> CHK{SPEC check<br/>tool + LLM}
  CHK --> L1[Block Top L1<br/>from SPEC sections 2~4 tables]
  L1 --> ARCH[[Architect<br/>module tree · L1 frozen]]
  ARCH --> AUTH[[Author ×2<br/>SV · Python fragments]]
  ARCH --> VER[[Verifier ×2<br/>reference model · tests]]
  AUTH --> VAL[Validator V1~V11]
  VAL --> EMIT[Emitter<br/>SV · source map · SDC]
  EMIT --> VFY[Verify<br/>E1 lint · translator check · E2 sim]
  VER --> VFY
  VFY -- fail --> CLS[Classifier] --> REP[[Repair<br/>patch]] --> VAL
  CLS -. expected value suspected .-> ARB[[Arbiter]] -. human approval .-> VER
  VFY -- all modules pass --> INT[integration verification] --> OUT[RTL · source map · report]
```

Double brackets are LLM agents; the rest are deterministic tools.

- **Module loop.** Proceeds bottom-up in the tree, in parallel within a level. A parent is verified including the real children that passed.
- **Redundancy and selection.** An Author candidate must pass the tests of every Verifier; among those, the candidate with fewer Repairs and lint warnings is chosen. Differences between Verifiers find ambiguity in the SPEC; differences between Author candidates find holes in the tests.
- **Loop control.** Repetition limit, budget limit, IR hash oscillation detection. After a patch it always starts again from the Validator.

### 1.3 RTL → SPEC (porting flow)

```mermaid
flowchart LR
  SRC[original RTL] --> R1[R1 structure extraction<br/>pyslang elaborate] --> R2{R2 user answers}
  R2 --> R3[[R3 Porter<br/>1:1 port per module]] --> R4[R4 cycle comparison with original]
  R4 -- differ --> R3
  R4 -- same --> R5[[R5 SpecWriter<br/>sections 2~4 from L1]] --> R6[R6 regenerate from SPEC only<br/>transaction comparison with original]
  R6 -- differ --> JUD[[Arbiter judgment]]
  JUD -- spec_gap --> R5
  R6 -- same --> PKG[bundle<br/>ported IR · SPEC · harness]
  JUD -- regen_defect --> PKG
```

| Step | What it does | Pass condition |
| --- | --- | --- |
| R1 structure extraction | elaborate with fixed parameters and defines to extract module tree, ports, domain and bundle candidates, and produce L1·L0 drafts | draft L1 passes V1~V3. Inexpressible constructs go to a rejection list |
| R2 L1 confirmation | ask about what tools cannot know (frequency, domain relations, protocols) and review items, then stop | every item answered |
| R3 behavior porting | Porter moves the behavior of the original module into L2/L3. Module structure 1:1 with the original | passes Validator |
| R4 porting equivalence | apply the same stimulus to original and emitted RTL and compare all outputs cycle by cycle | every module `equal` |
| R5 SPEC writing | sections 2~4 from L1; the rest SpecWriter writes reading the original and ported IR, with `refsim` (values confirmed on the original) | SPEC check gate, L1 of SPEC = L1 of IR |
| R6 SPEC fidelity | run RTL generation again from the SPEC only and compare transactions with the original; run the regenerated Verifier tests on the original | no difference, tests pass on the original |

If the R6 judgment is `spec_gap`, SpecWriter fixes the SPEC (limit `spec_revise`); if `regen_defect`, it reports a defect on the RTL generation side and ends. The result bundle can be used directly as input of RTL generation.

### 1.4 IR

IR is one JSON file per module (schema: `schema/ir.schema.json`).

| Layer | Fields | Content |
| --- | --- | --- |
| L0 | `instances`, `connections` | instances and connections |
| L1 | `params`, `domains`, `ports` | parameters, clock/reset domains, ports and protocol bundles |
| L2 | `types`, `signals` | types, signals |
| L3 | `blocks`, `functions`, `assertions` | `comb`, `seq`, `fsm`, `cdc_sync`, `cdc_fifo`, `memory`, `tristate`, functions, SVA |

The L1 and instance lists of all modules and the connections of `top`/`block_top` are frozen after Architect (R2 in porting); Author, Repair and Porter write only L2 and L3.

### 1.5 Code layout

| Path | Content |
| --- | --- |
| `pipeline/spec/` | SPEC conversion (PDF, WaveJSON, register map), SPEC check, SPEC tables → L1 |
| `pipeline/agents/` | agents (Architect, Author, Verifier, Repair, Arbiter, Porter, SpecWriter), runner and isolation (`task.py`, `runner.py`), agent tools (`pl.py`), task guides (`prompts/`) |
| `pipeline/ir/` | IR model, Python fragment → SV translator (`pyfrag.py`), design model executor (`pysim.py`) |
| `pipeline/validator/` | V1~V11 |
| `pipeline/emitter/` | IR → SV, source map, SDC. Standard cell stubs (`stubs/`) |
| `pipeline/verify/` | E1 lint, E2 sim, translator check |
| `pipeline/tb/` | cocotb harness generation and library, differential simulation, mismatch report |
| `pipeline/classifier/`, `pipeline/patch/` | failure classification, patch application |
| `pipeline/importer/` | porting R1, R2, R4, R6 |
| `pipeline/scheduler/` | RTL generation scheduler (`run.py`), porting runner (`port.py`), human decisions (`approve.py`) |
| `pipeline/feedback/` | external check report parser (`config/report_formats/`), SPEC change diff |
| `pipeline/cli.py` | `rtlf` launcher |
| `schema/` | IR JSON Schema |
| `config/` | role settings (`roles*.json`), agent settings (`agents/`), report formats |
| `blocks/`, `examples/` | example SPECs |
| `tests/` | tests. `tests/golden/` are golden blocks with original RTL and hand ported IR; the example IR in `tests/fixtures/` is also given to Author and Architect tasks |

## 2. Installation

| Component | Version | Used by |
| --- | --- | --- |
| Python | 3.11 or later | everything |
| Verilator | checked with 5.052 | E1 lint, E2 sim, original simulation of porting R4/R6 |
| Icarus Verilog | checked with 13.0 | verdict of the simulation model path, grading with external benchmark TBs |
| coding agent CLI | Claude Code (default). agy etc. by settings | agent execution |
| macOS `sandbox-exec` | | isolation of agent work directories (without it, an error that isolation is impossible; only test-only `--no-isolate` is an exception) |

```bash
uv venv --python 3.11 .venv                 # or python3.11 -m venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/rtlf                              # command list
```

`rtlf` finds `schema/`, `config/` and the example IR in the repository, so use an editable install (`-e`). Without installing, call the same commands as `python3 -m pipeline` from the repository root.

Optional dependencies: `spec` (PDF and Excel SPEC input), `golden` (original testbenches of golden blocks), `dev` (both + pytest).

### 2.1 Agent settings

The role settings define the agent, candidate count and limits per role and point to an agent settings file.

| File | Content |
| --- | --- |
| `config/roles.json` | default (Claude Code, Sonnet) |
| `config/roles.port-haiku*.json` | settings used for porting runs (Haiku, effort low/medium/high) |
| `config/agents/agents.*.json` | per agent launch command (`{prompt}`, `{model}` placeholders), model, family, time limit |
| `config/agents/agents.example.json` | example using a local model endpoint |

```json
{
  "agents": "config/agents/agents.claude.json",
  "roles": {
    "architect": {"agent": "cc-verifier", "count": 1},
    "author":    {"agent": "cc-author",   "count": 2, "langs": ["sv", "py"]},
    "verifier":  {"agent": "cc-verifier", "count": 2},
    "repair":    {"agent": "cc-author",   "count": 1},
    "arbiter":   {"agent": "cc-verifier", "count": 1},
    "porter":    {"agent": "cc-author",   "count": 1},
    "spec_writer": {"agent": "cc-verifier", "count": 1}
  },
  "limits": {"repair_per_candidate": 3, "budget_agent_runs": 60, "porter_fix": 3, "spec_revise": 3}
}
```

- If Author and Verifier are of the same family, a `MODEL_FAMILY` warning is left in the review items.
- Agent work directories are made outside the repository (`CHIPDEPT_RUNS`, default `~/.cache/rtl-factory/runs`) and isolated from each other. Inside the repository is refused.

## 3. Using rtlf

```text
rtlf                             command list
rtlf <group>                     commands of a group
rtlf <group> <command> [args...] run
rtlf ... <command> --help        arguments of a command
```

| Command | Module | What it does |
| --- | --- | --- |
| `spec pdf` | `pipeline.spec.pdf` | PDF SPEC → Markdown |
| `spec waveform` | `pipeline.spec.waveform` | timing diagram → WaveJSON (vision coding agent) |
| `spec regmap` | `pipeline.spec.regmap` | parse and check register maps (xlsx, CSV) |
| `spec check` | `pipeline.spec.check` | SPEC check gate |
| `spec llm-check` | `pipeline.spec.llm_check` | SPEC LLM check |
| `spec l1` | `pipeline.spec.l1` | SPEC sections 2~4 tables → Block Top L1 |
| `run` | `pipeline.scheduler.run` | RTL generation (SPEC → RTL) |
| `approve` | `pipeline.scheduler.approve` | view and make the human decisions a run waits for |
| `port` | `pipeline.scheduler.port` | porting flow: `start`, `answer`, `resume`, `status` |
| `ir r1` | `pipeline.importer.r1` | original RTL → per-module L1·L0 drafts |
| `ir patch` | `pipeline.patch.apply` | apply a patch to IR |
| `ir emit` | `pipeline.emitter.sv` | IR → SystemVerilog, source map |
| `ir pyequiv` | `pipeline.verify.pyequiv` | translator check (design model vs RTL) |
| `tb gen` | `pipeline.tb.gen` | L1 → cocotb harness |
| `tb report` | `pipeline.tb.report` | sim mismatch report, FSM transition coverage |
| `verify` | `pipeline.verify.run` | `lint` (E1), `sim` (E2) |
| `report` | `pipeline.feedback.reports` | external check report parser |
| `tool` | `pipeline/agents/pl.py` | agent tools: `validate`, `emit`, `fanin`, `trace`, `spec`, `harness`, `model`, `pysim`, `porteq`, `refsim`, `spec_gate` |

Arguments and exit codes are passed to the module as they are. When a person calls `rtlf tool`, no agent tool usage record (`.tools.log`) is left.

## 4. Workflows

### 4.1 SPEC check

A SPEC follows the 10 sections of the [SPEC template](./docs/spec_template.md).

```bash
rtlf spec pdf vendor_spec.pdf --pages 37-80 -o build/spec      # if the source is a PDF, first to Markdown
rtlf spec check blocks/axis_crc_append/block_spec.md -o build/spec_check
rtlf spec l1 blocks/axis_crc_append/block_spec.md -o build/axis_crc_append.l1.json
```

`spec check` produces `review.md` (errors, warnings, review items) and the L1 made from the SPEC. The exit code is non-zero if there are errors.

### 4.2 RTL generation

```bash
rtlf run blocks/axis_crc_append/block_spec.md --run-dir build/runs/crc --roles config/roles.json
```

- If stopped and run again with the same command, finished steps and finished agent tasks are skipped and it continues.
- Run directory: `state.json` (state), `scheduler.log`, `ir/` (final IR), `rtl/` (SV, source map, SDC), `harness/`, `verify/`, `diffsim/`, `tasks/` (task and output per agent job), `report.json` (final report).
- When an expected value change or Repair conflict arises, only that module stops and waits for a human decision.

```bash
rtlf approve build/runs/crc list
rtlf approve build/runs/crc show E1
rtlf approve build/runs/crc approve E1 --by kim --note "from the cycle after reset, as SPEC CRC-E01 says"
rtlf approve build/runs/crc reject E1 --by kim --note "the test is right"
rtlf approve build/runs/crc resolve E2 --repair axis_crc_core --by lead --note "..."   # Repair conflict
rtlf run blocks/axis_crc_append/block_spec.md --run-dir build/runs/crc --roles config/roles.json   # apply decisions
```

Decisions remain in `<run_dir>/decisions.json` and are not undone.

### 4.3 RTL → SPEC (porting)

```bash
rtlf port start tests/golden/axis_adapter/upstream/rtl/axis_adapter.v --top axis_adapter \
    -G S_DATA_WIDTH=8 -G M_DATA_WIDTH=32 -G M_KEEP_ENABLE=1 --run-dir build/port/adapter
rtlf port status --run-dir build/port/adapter          # stops at R2 after R1 and shows the items to ask (questions)
rtlf port answer --run-dir build/port/adapter freq.sys=100 \
    proto.axis_adapter.s_axis=valid_ready proto.axis_adapter.m_axis=valid_ready review.1=ok review.2=ok
rtlf port resume --run-dir build/port/adapter --roles config/roles.port-haiku-medium.json
```

- Original input: file list, `-f` (filelist), `-I` (include path), `-D` (define), `-G` (fixed parameter), `--lang verilog|sv`.
- Item IDs appear in `questions` of `status`: frequency (`freq.<domain>`, MHz), domain relation (`rel.<a>.<b>`), bundle protocol (`proto.<module>.<bundle>`), R1 review items (`review.<number>`, `ok` or `stop`). To give answers as a JSON file use `--file answers.json`.
- `resume --until r4|r5|r6` runs only up to an intermediate step. To get only the SPEC without the fidelity check, use `--until r5`.
- If the R6 regeneration run stops for a human decision, the state becomes `waiting_regen`. Decide with `rtlf approve` in the regeneration run directory (`<run_dir>/r6/regen_<round>`) and continue with `port resume`.
- Result bundle: `<run_dir>/package/` (`ir/`, `spec.md`, `harness/`, `golden.json`).

### 4.4 Individual tools

```bash
rtlf tool validate tests/fixtures/pkt_parser.ir.json     # Validator (JSON result)
rtlf ir emit tests/fixtures/pkt_parser.ir.json -o build/emit
rtlf verify lint --top pkt_parser build/emit/pkt_parser.sv   # -Wall warnings also count as failure ("ok": false)
rtlf tb gen build/axis_crc_append.l1.json -o build/harness --trace-out build/trace
```

## 5. Tests

```bash
.venv/bin/python -m pytest -q --ignore=tests/sim     # fast tests (seconds)
.venv/bin/python -m pytest -q tests/sim              # simulation tests (Verilator, more than ten minutes)
```

Pipeline tests run with fake agents (`tests/fake_agent.py`, `tests/fake_port_agent.py`), so no coding agent is needed. The original testbenches of golden blocks are run with `tests/golden/run_golden.py` ([tests/golden/README.md](./tests/golden/README.md)).

## 6. What was removed from the original

| Removed | Reason |
| --- | --- |
| `pipeline/api/` (pipeline API server, store) | the interface where the department layer and gateway submit and query runs |
| `gateway/`, `department/` | gateway and Web UI, Seats, OpenRig, Seat tools (`deptctl`, `eda`) |
| `experiments/` | per-step experiments. Only the agent settings were moved to `config/agents/` |
| department, gateway and P0 experiment tests | `test_department`, `test_x1`, `test_x6`, `test_eda_comb`, `test_wavejson`, `tests/sim/test_api`, `tests/sim/test_gateway*` |
| ARCHITECTURE, IMPLEMENTATION, PROGRESS | plans and records of the original including the department layer. See the original repository |
