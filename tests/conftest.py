import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _roles_seen(tmp_path, monkeypatch):
    """The record of role settings the scheduler has seen (MODEL_FAMILY raised only the first time) starts fresh per test."""
    monkeypatch.setenv("CHIPDEPT_ROLES_SEEN", str(tmp_path / "roles_seen.json"))
