"""cocotb harness library (the part a person verifies). Generated harness settings and the Verifier's reference model use it.

Order within one cycle (per domain, cycle 0 is the falling edge where reset is released):
  1. Falling edge: drivers change the inputs.
  2. ReadOnly: the sampler reads values in a fixed order (input monitors → output monitors → protocol checkers → properties → trace).
  3. The DUT takes those values at the next rising edge. A bundle that had valid && ready in step 2 transfers at that edge.
Samples are read in a fixed order in one coroutine, so expected and actual values arrive in the same order on every run.

Contract of the reference model (written by the Verifier):
    class Model:
        def on_input(self, stream: str, txn: dict) -> list[tuple[str, dict] | tuple[str, dict, str]]
Called for every transfer of an input bundle; returns a list of expected outputs (stream, txn[, requirement ID or list of IDs]).
If the model has `streams` (a set), only those outputs are compared by the scoreboard. Otherwise all output bundles and lone outputs are compared.
Outputs the model does not predict, such as status outputs, are left out of streams and checked by properties (T4).
An output stream is an output bundle name or a lone output name. A 1-bit lone output makes a transaction every cycle it is 1; a multi-bit lone output
makes one every time its value changes.

Clocks: the period of a divided domain (`clock_sync`) is the reference period (ps) × divide ratio, and all clocks rise together at time 0, so
rising edges are aligned. Domains that share a clock port start only one clock.
Falling-edge domains (`neg_edge`) read the falling and rising above swapped: inputs change on the rising edge and the DUT takes them on the falling edge.
Cycle 0 of such a domain is the rising edge where reset is released.

inout ports (`pads`, pad model ports P_pad_o/P_pad_oe/P_pad_val) are watched by the pad checker: if the outside device drives (P_pad_oe=1) and
the pad value differs from the outside device's value, the DUT drove the same pad with another value (drive conflict, T2). The outside device
drives weakly, so the DUT value shows even in a conflict and a 2-state simulator catches it too. When the outside device outputs 1 on an open-drain bus
it does not drive (P_pad_oe=0) and leaves it to the pull-up.
Extra synchronous resets (`extra_resets`) are released at start; when a test asserts one, that domain's input queues are emptied as with the main reset.

Helpers for blocks without bundles (lone ports only), so that comparison does not fix the latency in cycles
- valid flag streams (`flag_input`, `flag_output`): the data port value in each cycle where the lone valid port is 1 is one transaction.
  Inputs go to the model's `on_input` and outputs go to the scoreboard, so they are compared in order regardless of latency.
- input sequences (`drive`): queue one value per cycle for a lone input. The harness applies one at each input edge of the domain, so
  the first value queued right after `start()` is the cycle 0 value (a test that waits for edges itself easily overwrites the first bit).
- `__reset__` in property samples: 1 if that domain's reset is asserted at the sample or was asserted at any time since the previous sample. It also catches
  an asynchronous reset asserted mid-cycle, so a property that remembers the previous value restarts its baseline when this is 1.

The Verify tool gives result locations through environment variables.
  TB_OUT    result directory. The first mismatch (mismatch.json) and trace (trace.json) are written there.
  TB_TRACE  list of internal signals to trace (JSON). The Verifier cannot see this file.
"""
from __future__ import annotations

import inspect
import json
import os
from collections import deque
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, ValueChange


def _handle(dut, name: str):
    """Also finds signals under instances, such as `u_x.port`."""
    for part in name.split("."):
        dut = getattr(dut, part)
    return dut


def req_ids(*groups) -> list[str]:
    """A collection of requirement IDs. Each item is one ID (str) or a list (a Verifier passing a list could not be added to a set and caused a TB error)."""
    out: set[str] = set()
    for g in groups:
        out |= {g} if isinstance(g, str) else set(g)
    return sorted(out)


def _int(h) -> int | None:
    try:
        return int(h.value)
    except ValueError:  # X/Z (4-state simulator)
        return None


class ValidReadyDriver:
    """Put transactions into a bundle where the DUT is the sink. Raise valid and hold it until ready is seen."""

    def __init__(self, dut, b: dict):
        self.valid, self.ready = getattr(dut, b["valid"]), getattr(dut, b["ready"])
        self.data = {n: getattr(dut, n) for n in b["data"]}
        self.queue: deque = deque()
        self.cur = None
        self.idle = 0

    def reset(self) -> None:
        self.valid.value = 0
        for h in self.data.values():
            h.value = 0

    def send(self, txn: dict, idle: int = 0) -> None:
        self.queue.append((idle, txn))

    def flush(self) -> None:
        """Domain reset: drop the transfer being sent and the remaining queue (the sender is considered reset too)."""
        self.queue.clear()
        self.cur, self.idle = None, 0

    @property
    def busy(self) -> bool:
        return bool(self.queue) or self.cur is not None or self.idle > 0

    def on_falling(self) -> None:
        if self.cur is None and self.idle == 0 and self.queue:
            self.idle, self.cur = self.queue.popleft()
        if self.idle > 0:
            self.idle -= 1
            self.valid.value = 0
            return
        if self.cur is None:
            self.valid.value = 0
            return
        self.valid.value = 1
        for n, v in self.cur.items():
            self.data[n].value = v

    def on_sample(self) -> None:
        if self.cur is not None and self.idle == 0 and _int(self.valid) == 1 and _int(self.ready) == 1:
            self.cur = None


class ReadyDriver:
    """Drive ready of a bundle where the DUT is the source. pattern is a list of ready values used cycle by cycle (repeats from the start when done).
    With then, pattern is used once and the then value is held afterwards."""

    def __init__(self, dut, b: dict, pattern=(1,)):
        self.ready, self.pattern, self.i = getattr(dut, b["ready"]), list(pattern), 0
        self.then: int | None = None

    def reset(self) -> None:
        self.ready.value = 0

    busy = False

    def on_falling(self) -> None:
        if self.then is not None and self.i >= len(self.pattern):
            self.ready.value = self.then
        else:
            self.ready.value = self.pattern[self.i % len(self.pattern)]
        self.i += 1

    def on_sample(self) -> None:
        pass


class ValidReadyMonitor:
    def __init__(self, dut, b: dict, sink):
        self.name, self.sink, self.domain = b["name"], sink, b["domain"]
        self.valid, self.ready = getattr(dut, b["valid"]), getattr(dut, b["ready"])
        self.data = {n: getattr(dut, n) for n in b["data"]}

    def sample(self, cycle: int) -> None:
        if _int(self.valid) == 1 and _int(self.ready) == 1:
            self.sink(self.name, {n: _int(h) for n, h in self.data.items()}, cycle, self.domain)


class OutputMonitor:
    """Lone output. 1 bit: a transaction every cycle it is 1; multiple bits: every time the value changes."""

    def __init__(self, dut, o: dict, sink):
        self.name, self.sink, self.h, self.pulse = o["name"], sink, getattr(dut, o["name"]), o["width"] == 1
        self.domain = o["domain"]
        self.last = None

    def sample(self, cycle: int) -> None:
        v = _int(self.h)
        if (self.pulse and v == 1) or (not self.pulse and v != self.last and self.last is not None):
            self.sink(self.name, {self.name: v}, cycle, self.domain)
        self.last = v


class ValidReadyChecker:
    """T2. A bundle where the DUT is the source: once valid rises, valid and data must be held until ready is seen.
    Reset is an exception: in the sample with reset asserted and the next one (the cycle where a synchronous reset takes effect) nothing is checked and the pending transfer is dropped."""

    def __init__(self, dut, b: dict, reset: tuple[str, int] | None = None, extra: list | tuple = ()):
        """extra: additional synchronous resets of the domain [(port, active value)]. Treated like the main reset."""
        self.name, self.domain = b["name"], b["domain"]
        self.rst, self.rst_active = (getattr(dut, reset[0]), reset[1]) if reset else (None, 1)
        self.extra = [(getattr(dut, p), a) for p, a in extra]
        self.prev_rst = False
        self.valid, self.ready = getattr(dut, b["valid"]), getattr(dut, b["ready"])
        self.data = {n: getattr(dut, n) for n in b["data"]}
        self.pending = None
        self.violations: list[dict] = []
        self.handshakes = 0
        self.overwrite_ok = False   # bundle for which the SPEC allows overwriting: data changes before ready are ignored (valid holding is still checked)

    def sample(self, cycle: int) -> None:
        v, r = _int(self.valid), _int(self.ready)
        d = {n: _int(h) for n, h in self.data.items()}
        rst = (self.rst is not None and _int(self.rst) == self.rst_active) or any(_int(h) == a for h, a in self.extra)
        if self.pending is not None and not (rst or self.prev_rst):
            if v != 1:
                self.violations.append({"cycle": cycle, "domain": self.domain, "bundle": self.name,
                                        "rule": "valid dropped before ready"})
            elif d != self.pending and not self.overwrite_ok:
                self.violations.append({"cycle": cycle, "domain": self.domain, "bundle": self.name,
                                        "rule": "data changed before ready",
                                        "before": self.pending, "after": d})
        self.pending = d if v == 1 and r != 1 and not rst else None
        self.prev_rst = rst
        self.handshakes += int(v == 1 and r == 1)


class PadChecker:
    """T2. Drive conflict on an inout pad: bits where the pad value differs from the outside device's value in cycles where it drives."""

    def __init__(self, dut, pad: str, domain: str):
        self.name, self.domain = pad, domain
        self.o, self.oe, self.val = (getattr(dut, f"{pad}{s}") for s in ("_pad_o", "_pad_oe", "_pad_val"))
        self.violations: list[dict] = []
        self.handshakes = 0   # kept so it can use the same place as the protocol requirement count (cover_protocol)

    def sample(self, cycle: int) -> None:
        if _int(self.oe) != 1:
            return
        o, v = _int(self.o), _int(self.val)
        if None not in (o, v) and o != v:
            self.violations.append({"cycle": cycle, "domain": self.domain, "bundle": self.name,
                                    "rule": f"pad drive contention (external device {o:#x}, pad {v:#x}, differing bits {o ^ v:#x})"})


class Scoreboard:
    """T3. Compare expected and actual values per stream in order and keep the first mismatch.

    Whichever of expected and actual arrives first waits. A reference model may need more input before it knows the output
    (values decided at the end of a frame, etc.), so the actual output can come before the expected one. Items still unpaired at the end are reported by finish
    as missing (expected only) or unexpected (actual only).
    """

    def __init__(self):
        self.expected: dict[str, deque] = {}
        self.actual: dict[str, deque] = {}
        self.seen: dict[str, list] = {}   # all actual outputs per stream (for differential checks between candidates)
        self.matched = 0
        self.reqs: set[str] = set()   # requirement IDs whose expectations matched (T5)
        self.first: dict | None = None

    def expect(self, stream: str, txn: dict, req: str | None = None, cycle: int | None = None,
               domain: str | None = None) -> None:
        e = (txn, req, cycle, domain)
        if self.actual.get(stream):
            self._compare(stream, e, self.actual[stream].popleft())
        else:
            self.expected.setdefault(stream, deque()).append(e)

    @property
    def pending(self) -> bool:
        """There are expectations waiting for actual outputs."""
        return any(self.expected.values())

    def got(self, stream: str, txn: dict, cycle: int, domain: str | None = None) -> None:
        self.seen.setdefault(stream, []).append(txn)
        a = (txn, cycle, domain)
        if self.expected.get(stream):
            self._compare(stream, self.expected[stream].popleft(), a)
        else:
            self.actual.setdefault(stream, deque()).append(a)

    def _compare(self, stream: str, e: tuple, a: tuple) -> None:
        exp, req, ecycle, edom = e
        txn, cycle, dom = a
        if exp != txn:
            self._fail({"kind": "mismatch", "stream": stream, "expected": exp, "got": txn, "cycle": cycle,
                        "domain": dom, "req": req, "expected_since": ecycle, "expected_domain": edom})
        else:
            self.matched += 1
            if req:
                self.reqs.update([req] if isinstance(req, str) else req)

    def leftover(self) -> None:
        """Unpaired expected (missing) and actual (unexpected) values. The earlier cycle is looked at first."""
        recs = []
        for stream, q in self.expected.items():
            if q:
                exp, req, ecycle, edom = q[0]
                recs.append({"kind": "missing", "stream": stream, "expected": exp, "got": None, "cycle": ecycle,
                             "domain": edom, "req": req, "expected_since": ecycle, "expected_domain": edom})
        for stream, q in self.actual.items():
            if q:
                txn, cycle, dom = q[0]
                recs.append({"kind": "unexpected", "stream": stream, "expected": None, "got": txn, "cycle": cycle,
                             "domain": dom})
        for r in sorted(recs, key=lambda r: (r["cycle"] if r["cycle"] is not None else 0, r["stream"])):
            self._fail(r)

    def _fail(self, rec: dict) -> None:
        if self.first is None:
            self.first = rec


class FlagMonitor:
    """One transaction from the data port value for each cycle where the lone valid port is 1."""

    def __init__(self, dut, stream: str, valid: str, data: list[str], sink):
        self.stream, self.sink, self.v = stream, sink, getattr(dut, valid)
        self.data = {n: getattr(dut, n) for n in data}

    def sample(self, cycle: int) -> None:
        if _int(self.v) == 1:
            self.sink(self.stream, {n: _int(h) for n, h in self.data.items()}, cycle, None)


class Harness:
    def __init__(self, dut, cfg: dict, model=None, *, name: str):
        self.dut, self.cfg, self.model, self.name = dut, cfg, model, name
        self.sb = Scoreboard()
        self.cycle = {d: 0 for d in cfg["clocks"]}
        self.drivers: dict[str, object] = {}
        self.samplers: dict[str, list] = {d: [] for d in cfg["clocks"]}  # per domain, fixed order
        self.checkers: list[ValidReadyChecker] = []
        self.properties: list[tuple[str, str, object, str | None]] = []
        self.prop_fail: list[dict] = []
        self.prop_evals = 0
        self.protocol_reqs: dict[str, str] = {}
        self.trace: list[dict] = []
        self._trace_names = self._load_trace_names()
        # keep the stimulus this test applied in `pl.py refsim` format (the SpecWriter replays a test that failed on the original against the original)
        self.stim: dict = {"inputs": {}, "valid": {}, "ready": {}, "single": {}, "reset": {}}
        self._waiting: dict[str, list[int]] = {}   # per input bundle, cycles with only valid=1 since the last transfer
        self.seqs: dict[str, deque] = {}   # lone input → values to apply cycle by cycle (drive)
        self._rst_seen: dict[str, bool] = {d: False for d in cfg["clocks"]}   # whether reset was asserted since the previous sample (__reset__)
        ins = [b for b in cfg["bundles"] if not b["dut_drives"]]
        outs = [b for b in cfg["bundles"] if b["dut_drives"]]
        for b in ins:
            self.drivers[b["name"]] = ValidReadyDriver(dut, b)
            self.samplers[b["domain"]].append(ValidReadyMonitor(dut, b, self._on_input))
        # without a reference model (tests that only look at properties and protocol) outputs are not sent to the scoreboard.
        streams = getattr(model, "streams", None)
        if model is not None:
            for b in outs:
                if streams is None or b["name"] in streams:
                    self.samplers[b["domain"]].append(ValidReadyMonitor(dut, b, self._on_output))
            for o in cfg["outputs"]:
                if o["domain"] in self.samplers and (streams is None or o["name"] in streams):
                    self.samplers[o["domain"]].append(OutputMonitor(dut, o, self._on_output))
        for b in outs:
            self.drivers[b["name"]] = ReadyDriver(dut, b)
        for b in outs:
            c = ValidReadyChecker(dut, b, cfg["resets"].get(b["domain"]), cfg.get("extra_resets", {}).get(b["domain"], ()))
            self.checkers.append(c)
            self.samplers[b["domain"]].append(c)
        for pad in cfg.get("pads", []):
            c = PadChecker(dut, pad, cfg["port_domains"][f"{pad}_pad_val"])
            self.checkers.append(c)
            self.samplers[c.domain].append(c)

    @staticmethod
    def _load_trace_names() -> dict:
        p = os.environ.get("TB_TRACE")
        return json.loads(Path(p).read_text())["names"] if p and Path(p).exists() else {}

    # -- API used by tests --
    def periods_ps(self) -> dict[str, int]:
        """Clock period per domain (ps). Made even so the half period is an integer (cocotb Clock); a divided domain is the reference period × divide ratio."""
        out = {d: max(2, round(period * 1000 / 2) * 2) for d, (_, period) in self.cfg["clocks"].items()}
        for d, (root, div) in self.cfg.get("clock_sync", {}).items():
            out[d] = out[root] * div
        return out

    async def start(self, reset_cycles: int = 3) -> None:
        started = set()
        for d, ps in self.periods_ps().items():
            port = self.cfg["clocks"][d][0]
            if port not in started:   # domains sharing a clock port (the same clock)
                started.add(port)
                cocotb.start_soon(Clock(getattr(self.dut, port), ps, unit="ps").start())
        for drv in self.drivers.values():
            drv.reset()
        for name in self.cfg["inputs"]:
            getattr(self.dut, name).value = 0
        for xs in self.cfg.get("extra_resets", {}).values():
            for port, active in xs:
                getattr(self.dut, port).value = 1 - active
        for d, (port, active) in self.cfg["resets"].items():
            getattr(self.dut, port).value = active
        watch: dict[tuple[str, int], list[str]] = {}
        for d in self.cfg["clocks"]:
            for port, active in [*([self.cfg["resets"][d]] if d in self.cfg["resets"] else []),
                                 *self.cfg.get("extra_resets", {}).get(d, [])]:
                watch.setdefault((port, active), []).append(d)
        for (port, active), doms in watch.items():
            cocotb.start_soon(self._watch_reset(port, active, doms))
        for d, (clk, _) in self.cfg["clocks"].items():
            await ClockCycles(getattr(self.dut, clk), reset_cycles)
        # a single clock domain finishes reset release and the falling-edge wait (_release) before start() returns,
        # so a test that drives dut.<port>.value and await FallingEdge(clk) right after start() does not lose its first input.
        # multiple clock domains are released afterwards so that a send right after start is queued before cycle 0 of every domain (P11 R6 axis_async_fifo).
        if len(self.cfg["clocks"]) <= 1:
            await self._release()
        else:
            cocotb.start_soon(self._release())

    async def _release(self) -> None:
        for d in self.cfg["clocks"]:
            await self._drive_edge(d)
            if d in self.cfg["resets"]:   # domains without reset have no reset to release
                getattr(self.dut, self.cfg["resets"][d][0]).value = 1 - self.cfg["resets"][d][1]
            self._rst_seen[d] = False   # the initial reset is not counted in __reset__ (only resets asserted during the test)
            # sample from the very cycle where reset is released. Initial values of registers missing a reset show up here (T1).
            cocotb.start_soon(self._loop(d))

    def _driver(self, bundle: str, dut_drives: bool, api: str):
        """Driver for a bundle name. An unknown name raises an error saying how to fix it (using the bundle API on a lone port is a common mistake)."""
        names = [b["name"] for b in self.cfg["bundles"] if b["dut_drives"] == dut_drives]
        if bundle not in names:
            kind = "output" if dut_drives else "input"
            raise KeyError(f"h.{api}({bundle!r}): not an {kind} valid_ready bundle ({kind} bundles: {', '.join(names) or 'none'}). "
                           "Handle lone ports with h.drive (input sequence), h.flag_input/h.flag_output (valid flag stream), dut.<port>.value")
        return self.drivers[bundle]

    def send(self, bundle: str, txn: dict, idle: int = 0) -> None:
        self._driver(bundle, False, "send").send(txn, idle)

    def set_ready(self, bundle: str, pattern, then: int | None = None) -> None:
        """ready of an output bundle. pattern repeats from the start when done. With then, pattern is used once and the then value is held
        (for example, block for 1500 cycles and then accept: `set_ready(b, [0] * 1500, then=1)`). P8a async_fifo: two Verifiers wrote
        `[0] * 1500 + [1]` meaning "block, then keep accepting", which made a test that accepts only once every 1501 cycles."""
        d = self._driver(bundle, True, "set_ready")
        d.pattern, d.then, d.i = list(pattern), then, 0

    def allow_overwrite(self, bundle: str) -> None:
        """T2: for this output bundle, data changing before ready while valid is 1 is not a violation (valid dropping before ready is
        still checked). Use only for bundles where the SPEC says a value not yet accepted is overwritten (for example UART receive overrun, P11 uart R6)."""
        c = next((c for c in self.checkers if isinstance(c, ValidReadyChecker) and c.name == bundle), None)
        if c is None:
            self._driver(bundle, True, "allow_overwrite")
        c.overwrite_ok = True

    def cover_protocol(self, bundle: str, req: str | list[str]) -> None:
        """If the T2 checker checked a transfer of this bundle at least once, count req (one ID or a list) as an exercised requirement (T5)."""
        self.protocol_reqs[bundle] = req

    def flag_input(self, stream: str, valid: str, data: list[str]) -> None:
        """Call the model's on_input(stream, txn) with the data value every cycle where the lone input valid is 1. Call before start()."""
        self.samplers[self.cfg["port_domains"][valid]].insert(0, FlagMonitor(self.dut, stream, valid, data, self._on_input))

    def flag_output(self, stream: str, valid: str, data: list[str]) -> None:
        """Put the data value into the scoreboard as an actual output of stream every cycle where the lone output valid is 1 (compared in order regardless of latency).
        Call before start(). Lone outputs in the model's streams are compared separately, so do not put the data port in streams."""
        mon = FlagMonitor(self.dut, stream, valid, data, self._on_output)
        self.samplers[self.cfg["port_domains"][valid]].append(mon)

    def drive(self, port: str, values) -> None:
        """Append values to apply cycle by cycle to the lone input port. The harness applies one at each input edge of the domain and, when all are applied,
        holds the last value. Called right after start(), the first value is the cycle 0 value. drain() also waits until the queue is empty."""
        self.seqs.setdefault(port, deque()).extend(int(v) for v in values)

    def add_property(self, name: str, domain: str, fn, req: str | list[str] | None = None) -> None:
        """T4. fn(sample: dict[str, int], cycle) -> None or a failure reason string. sample holds the L1 port values (including reset ports of all domains, excluding clocks) and
        `__reset__` (1 if this domain's reset is asserted now or was asserted since the previous sample). Ports of other domains are included too
        (their values at this domain's sample time). fn is usually a plain function (an async function cannot be awaited in the sample loop)."""
        if domain not in self.cfg["clocks"]:
            raise ValueError(f"add_property({name!r}): no such domain {domain!r} (domains: {', '.join(self.cfg['clocks'])})")
        if inspect.iscoroutinefunction(fn):
            raise TypeError(f"add_property({name!r}): an async function cannot be used. Write an ordinary function that looks only at sampled values and returns None or a failure reason string")
        self.properties.append((name, domain, fn, req))

    async def drain(self, extra: int = 5, timeout: int = 10000) -> None:
        """Wait until the input drivers are empty and all awaited outputs have arrived (at most timeout cycles), then run
        extra more cycles in all domains. Outputs that never arrive are reported as missing by finish()."""
        clk = getattr(self.dut, next(iter(self.cfg["clocks"].values()))[0])
        for _ in range(timeout):
            if not any(d.busy for d in self.drivers.values()) and not any(self.seqs.values()) and not self.sb.pending:
                break
            await FallingEdge(clk)
        for d in self.cfg["clocks"]:
            start = self.cycle[d]
            while self.cycle[d] < start + extra:
                await self._drive_edge(d)
        await FallingEdge(clk)

    def finish(self) -> None:
        """Write the results to TB_OUT and raise AssertionError if there is any failure."""
        self.sb.leftover()
        out = os.environ.get("TB_OUT")
        problems = []
        if self.sb.first:
            f = self.sb.first
            problems.append(f'T3 {f["kind"]} on {f["stream"]} at cycle {f["cycle"]}: expected={f["expected"]} got={f["got"]}')
        for c in self.checkers:
            problems += [f'T2 {v["bundle"]} at cycle {v["cycle"]}: {v["rule"]}' for v in c.violations[:1]]
        problems += [f'T4 {p["property"]} at cycle {p["cycle"]}: {p["reason"]}' for p in self.prop_fail[:1]]
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
            # exercised requirements: those whose expectations matched and those of properties evaluated at least once (T5)
            reqs = req_ids(self.sb.reqs, *[req for _, _, _, req in self.properties if req and self.prop_evals],
                           *[r for c in self.checkers if (r := self.protocol_reqs.get(c.name)) and c.handshakes])
            rec = {"test": self.name, "scoreboard": self.sb.first, "matched": self.sb.matched, "reqs": reqs,
                   "outputs": self.sb.seen, "stimulus": {**self.stim, "cycles": max(self.cycle.values(), default=0)},
                   "protocol": [v for c in self.checkers for v in c.violations], "properties": self.prop_fail}
            name = _safe(self.name)
            (Path(out) / f"{name}.result.json").write_text(json.dumps(rec, indent=1))
            (Path(out) / f"{name}.trace.json").write_text(json.dumps(self.trace))
        assert not problems, "; ".join(problems)

    # -- internals --
    async def _watch_reset(self, port: str, active: int, domains: list[str]) -> None:
        h = getattr(self.dut, port)
        while True:
            await ValueChange(h)
            if _int(h) == active:
                for d in domains:
                    self._rst_seen[d] = True

    def _on_input(self, stream: str, txn: dict, cycle: int, domain: str) -> None:
        self.stim["inputs"].setdefault(stream, []).append(txn)
        if self.model is None:
            return
        for e in self.model.on_input(stream, txn) or []:
            self.sb.expect(e[0], e[1], e[2] if len(e) > 2 else None, cycle, domain)

    def _on_output(self, stream: str, txn: dict, cycle: int, domain: str) -> None:
        self.sb.got(stream, txn, cycle, domain)

    def _drive_edge(self, domain: str):
        """Edge on which inputs change: the falling edge for rising-edge domains, the rising edge for falling-edge domains."""
        clk = getattr(self.dut, self.cfg["clocks"][domain][0])
        return RisingEdge(clk) if domain in self.cfg.get("neg_edge", ()) else FallingEdge(clk)

    async def _loop(self, domain: str) -> None:
        drivers = [d for n, d in self.drivers.items() if self._domain_of(n) == domain]
        # reset ports are included in property samples too (a checker must know if a test asserts reset midway). Reset ports of other domains are included:
        # properties of a multi-clock SPEC that resets together look at both resets (P11 R6). Clocks are not included.
        extra = self.cfg.get("extra_resets", {}).get(domain, [])
        rst = self.cfg["resets"].get(domain)
        rports = list(dict.fromkeys(p for p, _ in self.cfg["resets"].values()))
        # ports of other domains are included too: a property of a block whose output and input are in different domains raised KeyError when reading them in this domain's sample
        clocks = {port for port, _ in self.cfg["clocks"].values()}
        ports = list(dict.fromkeys([n for n, dom in self.cfg["port_domains"].items() if dom == domain]
                                   + [n for n in self.cfg["port_domains"] if n not in clocks] + rports + [p for p, _ in extra]))
        traced = [n for n, dom in self._trace_names.items() if dom in (domain, None)]
        seq_ports = [n for n in self.cfg["inputs"] if self.cfg["port_domains"].get(n) == domain]
        first = True
        while True:
            if not first:
                await self._drive_edge(domain)
            first = False
            for d in drivers:
                d.on_falling()
            for n in seq_ports:
                if self.seqs.get(n):
                    getattr(self.dut, n).value = self.seqs[n].popleft()
            await ReadOnly()
            c = self.cycle[domain]
            for d in drivers:
                d.on_sample()
            # when a test asserts reset midway, empty that domain's input queues. If transfers left over go in after reset,
            # the test mistakes the rest of the pre-reset frame for post-reset output (P8a async_fifo sc02, twice)
            flushed = any(_int(getattr(self.dut, p)) == a for p, a in [*([rst] if rst else []), *extra])
            if flushed:
                for d in drivers:
                    if hasattr(d, "flush"):
                        d.flush()
            for s in self.samplers[domain]:
                s.sample(c)
            self._record_stim(domain, rst, flushed)
            if self.properties:
                sample = {n: _int(getattr(self.dut, n)) for n in ports}
                sample["__reset__"] = int(flushed or self._rst_seen[domain])
                for name, dom, fn, req in self.properties:
                    if dom == domain:
                        self.prop_evals += 1
                        r = fn(sample, c)
                        if inspect.iscoroutine(r):
                            r.close()
                            raise TypeError(f"property {name!r}: the function returned a coroutine (async). Write an ordinary function")
                        if r:
                            self.prop_fail.append({"property": name, "cycle": c, "domain": domain, "reason": r, "req": req})
            if traced:
                self.trace.append({"domain": domain, "cycle": c,
                                   "values": {n: _int(_handle(self.dut, n)) for n in traced}})
            self._rst_seen[domain] = False
            self.cycle[domain] = c + 1

    def _record_stim(self, domain: str, rst, flushed: bool) -> None:
        """Record, every cycle, valid of input bundles, ready of output bundles, lone inputs and reset (asserted = 1). Valid of transfers dropped by reset
        and never accepted is changed to 0 (refsim applies only accepted transfers in order, so leaving them would pull the next transfer earlier)."""
        clocks = {port for port, _ in self.cfg["clocks"].values()}
        resets = {port for port, _ in self.cfg["resets"].values()}
        for b in self.cfg["bundles"]:
            if b["domain"] != domain:
                continue
            if b["dut_drives"]:
                self.stim["ready"].setdefault(b["name"], []).append(_int(getattr(self.dut, b["ready"])))
                continue
            v, r = _int(getattr(self.dut, b["valid"])), _int(getattr(self.dut, b["ready"]))
            vs, waiting = self.stim["valid"].setdefault(b["name"], []), self._waiting.setdefault(b["name"], [])
            vs.append(v)
            if v and r:
                waiting.clear()
            elif v:
                waiting.append(len(vs) - 1)
            if flushed:
                for i in waiting:
                    vs[i] = 0
                waiting.clear()
        for x in self.cfg["inputs"]:
            if self.cfg["port_domains"].get(x) == domain and x not in clocks and x not in resets:
                self.stim["single"].setdefault(x, []).append(_int(getattr(self.dut, x)))
        if rst:
            self.stim["reset"].setdefault(domain, []).append(int(_int(getattr(self.dut, rst[0])) == rst[1]))

    def _domain_of(self, bundle: str) -> str:
        return next(b["domain"] for b in self.cfg["bundles"] if b["name"] == bundle)


def _safe(s: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in s)
