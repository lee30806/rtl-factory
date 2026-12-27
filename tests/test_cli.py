"""rtlf runner: finding commands, listing, passing to the target module."""
import importlib.util
import subprocess
import sys

from pipeline import cli
from test_pipeline import ROOT


def test_every_command_target_exists():
    for kind, target, _ in cli.COMMANDS.values():
        if kind == "module":
            assert importlib.util.find_spec(target) is not None, target
        else:
            assert (ROOT / target).is_file(), target


def test_resolve_group_command_and_single_commands():
    assert cli.resolve(["spec", "check", "a.md", "-o", "x"]) == (("spec", "check"), ["a.md", "-o", "x"])
    assert cli.resolve(["port", "status", "--run-dir", "d"]) == (("port", ""), ["status", "--run-dir", "d"])
    assert cli.resolve(["run", "s.md"]) == (("", "run"), ["s.md"])
    assert cli.resolve(["spec", "nope"])[0] is None
    assert cli.resolve(["nope"])[0] is None


def test_usage_and_unknown_command(capsys):
    assert cli.main([]) == 0
    out = capsys.readouterr().out
    assert "spec check" in out and "port" in out and "gateway" not in out
    assert cli.main(["spec"]) == 0
    out = capsys.readouterr().out
    assert "spec l1" in out and "approve" not in out
    assert cli.main(["spec", "nope"]) == 2
    assert "unknown command" in capsys.readouterr().err


def test_dispatch_passes_args_and_exit_code(tmp_path):
    """Call the real module in a subprocess (runpy changes sys.argv and __main__)."""
    spec = ROOT / "examples" / "i3c_basic_controller" / "spec.md"
    r = subprocess.run([sys.executable, "-m", "pipeline", "spec", "check", str(spec), "-o", str(tmp_path)],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "review.md").is_file()
    r = subprocess.run([sys.executable, "-m", "pipeline", "spec", "check"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 2 and "usage" in r.stderr   # the argparse error comes out as is
