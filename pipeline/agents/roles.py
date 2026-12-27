"""Per-role settings (config/roles.json): role → coding agent, candidate count, limits, fragment language of Author candidates.

The fragment language of Author candidate c is `roles.author.langs[c % len(langs)]` (sv or py, default ["sv"]).

If Author and Verifier are of the same model family the run is not blocked but warned. The warning is kept in the run record and in the review items of final approval.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from pipeline.agents.runner import AgentConfig, load_agents

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Roles:
    agents: dict[str, AgentConfig]       # role → settings
    counts: dict[str, int]
    limits: dict[str, int]
    author_langs: tuple[str, ...] = ("sv",)
    tb_lang: str = "cocotb"              # Verifier testbench language: cocotb (default) or sv
    first_pass: bool = False             # if one of the Author candidate / Verifier set passes, stop without waiting for the rest

    def lang_of(self, c: int) -> str:
        """Fragment language of Author candidate c."""
        return self.author_langs[c % len(self.author_langs)]

    def warnings(self) -> list[str]:
        a, v = self.agents.get("author"), self.agents.get("verifier")
        if a and v and a.family == v.family:
            return [f"Author ({a.model}) and Verifier ({v.model}) are of the same family ({a.family}). This weakens the reduction of common misreadings, "
                    "so look at this point when a human reviews the reference model"]
        return []


def load(path: str | Path = ROOT / "config" / "roles.json") -> Roles:
    path = Path(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    ap = Path(raw["agents"])
    agents = {a.name: a for a in load_agents(ap if ap.is_absolute() else ROOT / ap)}
    roles = {r: agents[c["agent"]] for r, c in raw["roles"].items()}
    tb_lang = raw.get("tb_lang") or raw["roles"].get("verifier", {}).get("lang") or "cocotb"
    return Roles(roles, {r: c.get("count", 1) for r, c in raw["roles"].items()}, raw.get("limits", {}),
                 tuple(raw["roles"].get("author", {}).get("langs") or ("sv",)), str(tb_lang), bool(raw.get("first_pass", False)))
