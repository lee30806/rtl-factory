"""Common data structures of the benchmark evaluation framework (BENCHMARK_PLAN sections 4.1, 6)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class EvalSpec:
    kind: str = "iverilog"                              # iverilog | chipverilog | realbench | cvdp | yosys_lec
    tb_files: list[str] = field(default_factory=list)   # external TB files used for grading; never shown to agents
    pass_pattern: str = "Your Design Passed|PASS"
    top_tb: str | None = None
    lec_resets: list[dict[str, str]] = field(default_factory=list)   # yosys_lec: resets applied in the first cycle [{"port", "active"}]
    lec_depth: int = 30                                               # yosys_lec: BMC depth when there are flops
    extra: dict[str, Any] = field(default_factory=dict)               # per-grader values (realbench: harness_dir, tb_top / cvdp: harness_dir, env)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> EvalSpec:
        return cls(
            kind=d.get("kind", "iverilog"),
            tb_files=list(d.get("tb_files", [])),
            pass_pattern=d.get("pass_pattern", "Your Design Passed|PASS"),
            top_tb=d.get("top_tb"),
            lec_resets=list(d.get("lec_resets", [])),
            lec_depth=int(d.get("lec_depth", 30)),
            extra=dict(d.get("extra", {})),
        )


@dataclass
class BenchItem:
    benchmark: str                                      # rtllm | chipverilog | realbench | cvdp | rtl_benchls
    id: str
    category: str                                       # sequential | standalone | multi_module | cross_module | cid003 | cid005 | round_trip
    top: str
    prompt_text: str
    header_sv: str                                      # text of an empty module declaring only ports and parameters, or a header file path
    params: dict[str, str] = field(default_factory=dict)
    header_from_rtl: bool = False                       # the header was cut from existing RTL the task changes, not fixed by the specification
    incdirs: list[str] = field(default_factory=list)
    defines: dict[str, str] = field(default_factory=dict)
    cells: list[str] = field(default_factory=list)
    reference_rtl: list[str] = field(default_factory=list)   # in B1~B4 never exposed to the agent work directory
    attachments: list[str] = field(default_factory=list)     # figure files the specification refers to (copied to figures/<name> in the SPEC writing work directory)
    eval: EvalSpec = field(default_factory=EvalSpec)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BenchItem:
        ev = d.get("eval", {})
        return cls(
            benchmark=d["benchmark"],
            id=d["id"],
            category=d.get("category", "sequential"),
            top=d["top"],
            prompt_text=d["prompt_text"],
            header_sv=d["header_sv"],
            header_from_rtl=d.get("header_from_rtl", False),
            params=dict(d.get("params", {})),
            incdirs=list(d.get("incdirs", [])),
            defines=dict(d.get("defines", {})),
            cells=list(d.get("cells", [])),
            reference_rtl=list(d.get("reference_rtl", [])),
            attachments=list(d.get("attachments", [])),
            eval=ev if isinstance(ev, EvalSpec) else EvalSpec.from_dict(ev),
        )


@dataclass
class BenchResult:
    benchmark: str
    id: str
    category: str
    top: str
    spec_gate_ok: bool
    spec_errors: list[str] = field(default_factory=list)
    pipeline_status: str = "not_run"
    chosen: dict[str, int] | None = None
    agent_runs: int = 0
    minutes: float = 0.0
    auto_approvals: list[dict[str, Any]] = field(default_factory=list)
    review_codes: list[str] = field(default_factory=list)
    candidates: dict[str, dict[str, Any]] = field(default_factory=dict)
    bench_pass_chosen: bool = False
    bench_pass_any: bool = False
    ppa_chosen: dict[str, Any] | None = None
    # external TB correction (fields above keep the first run result): trigger, reasons and rerun result per round
    ext_fix: list[dict[str, Any]] = field(default_factory=list)
    bench_pass_chosen_final: bool = False                # external TB pass of the candidate chosen in the last run
    bench_pass_any_final: bool = False                   # some candidate of some run passed the external TB
    golden: dict[str, Any] | None = None                 # final candidate {"chosen", "by": pipeline|external_tb, "candidate", "round"}:
                                                         # even if the pipeline could not choose, a candidate passing the external TB is chosen
    sim_model: bool = False                              # handled by the simulation model path (no synthesis or PPA)
    round_trip: list[dict[str, Any]] = field(default_factory=list)   # B5: per R6 round regeneration state, original comparison, verdict, equivalence grading
    lessons: list[str] = field(default_factory=list)     # defects found by header extraction for a person to check (header directives, reset verdict conflicts)
    tokens: dict[str, Any] = field(default_factory=dict)  # total agent token usage (only when the CLI produces a JSON result. runner.parse_usage)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
