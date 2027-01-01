"""A structure the original specification states may cross clock domains, if the IR quotes the sentence."""
from pipeline.ir.model import Module
from pipeline.validator.cdc import stated_quote_errors
from pipeline.validator.checks import errors, validate

SENTENCE = "The flag compares the two pointers directly, without synchronizers."
SPEC = f"# SPEC\n\n## Appendix A. Original specification\n\n{SENTENCE}\n"


def _ir(crossing):
    block = {"id": "k_full", "kind": "comb", "reads": ["wp", "rp"], "writes": ["full"], "body": "full = wp == rp;"}
    if crossing:
        block["crossing"] = crossing
    return {"module": "m", "role": "block_top", "lang": "sv", "params": [],
            "domains": [{"name": "w", "clock": "wclk", "edge": "pos", "async_to": ["r"]}, {"name": "r", "clock": "rclk", "edge": "pos", "async_to": ["w"]}],
            "ports": [{"name": "d", "dir": "input", "type": "logic", "domain": "w"}, {"name": "e", "dir": "input", "type": "logic", "domain": "r"},
                      {"name": "full", "dir": "output", "type": "logic", "domain": "w"}],
            "blocks": [{"id": "s_w", "kind": "seq", "domain": "w", "reads": ["d"], "writes": ["wp"], "body": "wp <= d;"},
                       {"id": "s_r", "kind": "seq", "domain": "r", "reads": ["e"], "writes": ["rp"], "body": "rp <= e;"}, block],
            "signals": [{"name": "wp", "kind": "reg", "type": "logic", "domain": "w"}, {"name": "rp", "kind": "reg", "type": "logic", "domain": "r"}]}


def _v8(ir):
    return [i for i in errors(validate(Module(ir), {})) if i.stage == "V8"]


def test_mixing_is_rejected_without_a_mark_and_accepted_with_a_quote():
    marked = _ir([{"signal": "wp", "method": "stated", "quote": SENTENCE}])
    assert _v8(_ir(None))
    assert not errors(validate(Module(marked), {}))
    assert not stated_quote_errors(marked, SPEC)


def test_quote_must_be_in_the_original():
    assert stated_quote_errors(_ir([{"signal": "wp", "method": "stated", "quote": "Synchronizers are not needed here at all."}]), SPEC)
    assert stated_quote_errors(_ir([{"signal": "wp", "method": "stated"}]), SPEC)


def test_a_clock_is_readable_only_with_a_stated_mark():
    ir = _ir(None)
    ir["ports"].append({"name": "y", "dir": "output", "type": "logic", "domain": "w"})
    ir["blocks"].append({"id": "k_mux", "kind": "comb", "reads": ["wclk", "rclk"], "writes": ["y"], "body": "y = wclk | rclk;"})
    assert any("wclk" in str(i) for i in errors(validate(Module(ir), {})))
    ir["blocks"][-1]["crossing"] = [{"signal": c, "method": "stated", "quote": SENTENCE} for c in ("wclk", "rclk")]
    ir["blocks"][2]["crossing"] = [{"signal": "wp", "method": "stated", "quote": SENTENCE}]
    assert not errors(validate(Module(ir), {}))
