"""Code, prompts, documents and tests are written in English. Korean is accepted only as *input* wording."""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = ("pipeline/spec/ko_input.py", "tests/fixtures/korean_input/")   # the vocabulary for Korean input and its test data
HANGUL = re.compile("[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]")


def test_no_hangul_outside_the_korean_input_vocabulary():
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True, text=True)
    if listed.returncode:
        pytest.skip("not a git checkout")
    found = []
    for name in listed.stdout.split("\0"):
        path = ROOT / name
        if name.startswith(ALLOWED) or not path.is_file():
            continue
        if HANGUL.search(name):
            found.append(name)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        found += [f"{name}:{i}" for i, line in enumerate(lines, 1) if HANGUL.search(line)]
    assert not found, found[:30]
