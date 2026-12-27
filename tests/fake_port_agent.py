"""Fake coding agent for testing the P11 runner. Determines the role from the input files of the work directory.

- Porter(draft.json): write FAKE_PORTED/<module>.ir.json to out/. With FAKE_BAD_FIRST="old=>new" the first attempt (no prev.ir.json) writes
  an IR with the body text changed (so R4 judges it differs from the original).
- SpecWriter(tables.md): replace sections 2-4 of FAKE_SPEC_BASE with tables.md and write out/spec.md. A fix (spec_prev.md) adds one requirement to section 5.
- Arbiter(r6.json): spec_gap verdict.
"""
import json
import os
import re
from pathlib import Path

cwd = Path.cwd()
assert (cwd / "TASK.md").exists()
out = cwd / "out"
out.mkdir(exist_ok=True)

if (cwd / "draft.json").exists():
    draft = json.loads((cwd / "draft.json").read_text())
    name = draft["module"]
    text = (Path(os.environ["FAKE_PORTED"]) / f"{name}.ir.json").read_text()
    bad = os.environ.get("FAKE_BAD_FIRST")
    if bad and not (cwd / "prev.ir.json").exists():
        old, new = bad.split("=>")
        assert old in text, old
        text = text.replace(old, new, 1)
    ir = json.loads(text)
    ir["domains"] = draft["domains"]   # frequencies and relations confirmed in R2 (the real Porter also keeps the draft L1)
    (out / f"{name}.ir.json").write_text(json.dumps(ir))
elif (cwd / "tables.md").exists():
    assert (cwd / "ref" / "ref.json").exists()   # original bundle for refsim
    base = Path(os.environ["FAKE_SPEC_BASE"]).read_text()
    tables = (cwd / "tables.md").read_text()
    head, rest = base.split("\n## 2.", 1)
    tail = rest[rest.index("\n## 5."):]
    spec = head + "\n" + tables + tail
    if (cwd / "spec_prev.md").exists():
        spec = (cwd / "spec_prev.md").read_text()
        spec = re.sub(r"(\n## 6\.)", "\n- FAKE-99 (required) A requirement added from the R6 difference.\n\\1", spec, count=1)
    (out / "spec.md").write_text(spec)
elif (cwd / "r6.json").exists():
    (out / "verdict.json").write_text(json.dumps({"verdict": "spec_gap", "reqs": [], "reason": "the SPEC does not define it",
                                                  "proposal": "add a requirement"}))
else:
    raise SystemExit("unknown task")
