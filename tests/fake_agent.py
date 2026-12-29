"""Fake coding agent for tests. Acts according to FAKE_MODE in the work directory (cwd)."""
import json
import os
import subprocess
import sys
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures" / "pkt_parser.ir.json"
mode = os.environ["FAKE_MODE"]
cwd = Path.cwd()
assert (cwd / "TASK.md").exists()
out = cwd / "out" / "pkt_parser.ir.json"


def validate():
    subprocess.run([sys.executable, "tools/validate_ir.py", str(out.relative_to(cwd))], capture_output=True)


if mode == "good":
    out.write_text(FIX.read_text())
    validate()
elif mode == "bad_then_good":
    # first run writes a wrong file; the retry (TASK.md includes the check result) fixes it
    if "Check results of the previous attempt" in (cwd / "TASK.md").read_text():
        out.write_text(FIX.read_text())
    else:
        out.write_text('{"module": "pkt_parser"}')
elif mode == "touch_l1":
    out.write_text(FIX.read_text())
    (cwd / "l1.json").write_text("{}")
elif mode == "crash":
    sys.exit(3)
elif mode == "wave":
    assert sys.argv[1].startswith("@") and (cwd / sys.argv[1][1:]).exists()  # check the {image} attachment
    (cwd / "out" / "wave.json").write_text(os.environ["FAKE_WAVE"])
elif mode == "questions":
    assert (cwd / "spec.md").exists()
    (cwd / "out" / "questions.json").write_text(os.environ["FAKE_QUESTIONS"])
elif mode == "questions_touch_spec":
    (cwd / "out" / "questions.json").write_text('{"items": []}')
    (cwd / "spec.md").write_text("changed")
elif mode == "task_write":
    (cwd / "out" / "result.txt").write_text("done")
elif mode == "task_escape":
    (cwd / "out" / "result.txt").write_text("done")
    (cwd / "input.txt").write_text("changed")
elif mode == "task_escape_once":   # only on the first attempt edit the input and create files outside the write scope
    (cwd / "out" / "result.txt").write_text("done")
    if "Check results of the previous attempt" not in (cwd / "TASK.md").read_text():
        (cwd / "input.txt").write_text("changed")
        (cwd / "notes.txt").write_text("x")
elif mode == "task_retry":
    good = "Check results of the previous attempt" in (cwd / "TASK.md").read_text()
    (cwd / "out" / "result.txt").write_text("good" if good else "bad")
elif mode == "task_tools":
    r = subprocess.run([sys.executable, "tools/pl.py", "validate", "in/ir.json"], capture_output=True, text=True)
    (cwd / "out" / "result.txt").write_text(r.stdout)
elif mode == "quota_cc":   # Claude Code CLI: exit code 1, notice on standard output
    print("You've hit your session limit · resets 1:20am (Asia/Seoul)")
    sys.exit(1)
elif mode == "quota_cc_hours":
    print("You've hit your 5-hour limit · resets 6pm (Asia/Seoul)")
    sys.exit(1)
elif mode == "quota_offline":
    print('{"result":"API Error: Can\'t reach the API server — check your internet or DNS (ENOTFOUND)","terminal_reason":"api_error"}')
    sys.exit(1)
elif mode == "quota":
    print("error: Individual quota reached. RESOURCE_EXHAUSTED (code 429)", file=sys.stderr)
    sys.exit(3)
elif mode == "roles":
    if os.environ.get("FAKE_DELAY"):   # to test other things while a run is in progress (Seat reset, etc.)
        import time
        time.sleep(float(os.environ["FAKE_DELAY"]))
    if any(m and m in str(cwd) for m in os.environ.get("FAKE_SLOW_IN", "").split(",")):   # only some candidates slow (first_pass test)
        import time
        time.sleep(float(os.environ["FAKE_SLOW_S"]))
    # FAKE_FILES: {"Architect": {"relative path": content or "@source file"}, "Author": {...}, ...}. For scheduler flow tests.
    # with FAKE_LOG, leave one line per role run (to see in resume tests whether it ran again).
    task = (cwd / "TASK.md").read_text()
    # if the key is "role|marker" it matches only when the task body or work directory name has the marker (the earlier key wins).
    for role, files in json.loads(os.environ["FAKE_FILES"]).items():
        name, _, marker = role.partition("|")
        if f"{name} agent" in task and (marker in task or marker in str(cwd)):
            if os.environ.get("FAKE_LOG"):
                with open(os.environ["FAKE_LOG"], "a") as f:
                    f.write(role.replace(" ", "_") + "\n")
            for rel, content in files.items():
                p = cwd / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(Path(content[1:]).read_text() if content.startswith("@") else content)
            break
