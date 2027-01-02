"""cocotb components for the execution-unit (xu) port (doc/coprocessor_interface.md §8.2).

The port connects the core's EX stage to every multi-cycle unit: the
multiplier and divider (P2.3), the FPU (Phase 3) and the Xtrig coprocessor
(P2.6). These components are shared by every testbench on it:

  XuSignals          the port's signal handles, for a unit (req_valid_i, ...)
                     or for the core side (xu_req_valid_o, ...)
  XuSample           the values of every port signal in one cycle
  XuProtocolChecker  checks rules C1-C9 and X1-X13 that are visible on the
                     port, every cycle, the same rules formal/xu_port_props.sv
                     encodes
  XuDriver           core-side model for unit testbenches: requests with
                     random gaps, random response back-pressure, random kills
                     (rule C7 respected), and a scoreboard
  XuStub             unit-side model for core testbenches: random request
                     back-pressure and latency, results from a Python function

Timing convention (doc/coding_style.md, cocotb): every component samples the
port in the ReadOnly phase before a rising edge and drives its inputs after
the edge. A test runs one loop per cycle and calls sample() and drive() on
each component, so the components see the same cycle boundaries.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

# ---- Signals ---------------------------------------------------------------------------------

FIELDS = ("req_valid", "req_ready", "req_op", "req_rm", "req_a", "req_b",
          "rsp_valid", "rsp_ready", "rsp_data", "rsp_flags", "kill")


class XuSignals:
    """Handles of one xu port. Missing signals (e.g. req_rm on an integer unit) are None."""

    def __init__(self, handles: dict) -> None:
        self.h = handles
        self.rst = handles["rst"]

    @classmethod
    def unit(cls, dut) -> "XuSignals":
        """A unit's own ports: req_valid_i, req_ready_o, ..."""
        names = {"req_valid": "req_valid_i", "req_ready": "req_ready_o", "req_op": "req_op_i",
                 "req_rm": "req_rm_i", "req_a": "req_a_i", "req_b": "req_b_i",
                 "rsp_valid": "rsp_valid_o", "rsp_ready": "rsp_ready_i",
                 "rsp_data": "rsp_data_o", "rsp_flags": "rsp_flags_o", "kill": "kill_i"}
        h = {k: getattr(dut, v, None) for k, v in names.items()}
        h["rst"] = dut.rst_i
        return cls(h)

    @classmethod
    def core(cls, dut, rst=None) -> "XuSignals":
        """The core side of core_pipeline: xu_req_valid_o, xu_req_ready_i, ..."""
        names = {"req_valid": "xu_req_valid_o", "req_ready": "xu_req_ready_i",
                 "req_op": "xu_req_op_o", "req_rm": "xu_req_rm_o", "req_a": "xu_req_a_o",
                 "req_b": "xu_req_b_o", "rsp_valid": "xu_rsp_valid_i",
                 "rsp_ready": "xu_rsp_ready_o", "rsp_data": "xu_rsp_data_i",
                 "rsp_flags": "xu_rsp_flags_i", "kill": "xu_kill_o", "unit": "xu_unit_o"}
        h = {k: getattr(dut, v, None) for k, v in names.items()}
        h["rst"] = rst if rst is not None else dut.rst_i
        return cls(h)

    def read(self) -> "XuSample":
        def val(name: str) -> int:
            handle = self.h.get(name)
            if handle is None:
                return 0
            v = handle.value
            return int(v) if v.is_resolvable else -1
        return XuSample(rst=int(self.rst.value), unit=val("unit"),
                        **{f: val(f) for f in FIELDS})


@dataclass(frozen=True)
class XuSample:
    rst: int
    unit: int
    req_valid: int
    req_ready: int
    req_op: int
    req_rm: int
    req_a: int
    req_b: int
    rsp_valid: int
    rsp_ready: int
    rsp_data: int
    rsp_flags: int
    kill: int

    @property
    def req_fire(self) -> bool:
        return bool(self.req_valid and self.req_ready)

    @property
    def rsp_fire(self) -> bool:
        return bool(self.rsp_valid and self.rsp_ready)


# ---- Protocol checker ------------------------------------------------------------------------


class XuProtocolError(AssertionError):
    pass


@dataclass
class XuProtocolChecker:
    """Checks the port rules visible on the signals, one sample per cycle.

    Rules that are structural (C2, C5, X3's "no combinational path", X12) are
    checked by review and by the formal harness's use of registers, not here.

    Args:
        l_max:       latency bound X6, in cycles from the request handshake.
        latency:     if set, the exact latency: rsp_valid rises exactly this
                     many cycles after the request handshake (fixed-latency units).
        check_x7:    also check X7: ready whenever no operation is outstanding.
        int_unit:    the unit is an integer unit: rsp_flags is always 0.
        check_c9:    check C9 on the operand bus (core side): req_a/req_b change
                     only in a cycle where req_valid or kill is high.
        op_ok:       predicate on req_op for C4 (None: any value).
        per_unit:    core side, several units behind one port: unit (the
                     sample's `unit`) -> (op_ok, int_unit), used in place of
                     op_ok and int_unit for that unit's requests and responses.
    """

    l_max: int
    latency: int | None = None
    check_x7: bool = False
    int_unit: bool = False
    check_c9: bool = False
    op_ok: Callable[[int], bool] | None = None
    per_unit: dict | None = None
    name: str = "xu"

    prev: XuSample | None = None
    prev_rst: int = 1
    outstanding: bool = False
    age: int = 0                  # cycles since the request handshake
    cycle: int = 0
    stats: dict = field(default_factory=lambda: {"req": 0, "rsp": 0, "kill": 0,
                                                 "kill_in_flight": 0, "req_wait": 0,
                                                 "rsp_wait": 0})

    def rules(self, unit: int) -> tuple[Callable[[int], bool] | None, bool]:
        """(op_ok, int_unit) for a request to or response from `unit`."""
        if self.per_unit is None:
            return self.op_ok, self.int_unit
        return self.per_unit.get(unit, (lambda op: False, True))

    def fail(self, rule: str, msg: str) -> None:
        raise XuProtocolError(f"{self.name} cycle {self.cycle}: rule {rule}: {msg}")

    def check(self, s: XuSample) -> None:
        p = self.prev
        # Reset is synchronous: its first cycle clears the registers, so C6
        # and X9 apply from the cycle after rst is first seen high.
        if self.prev_rst and s.rsp_valid:
            self.fail("X9", "rsp_valid high after a reset cycle")
        if s.rst:
            if self.prev_rst and s.req_valid:
                self.fail("C6", "req_valid high during reset")
            self.outstanding = False
            self.prev, self.prev_rst = s, 1
            self.cycle += 1
            return

        # Kill (C7, X10)
        if s.kill:
            if s.req_valid or s.rsp_ready:
                self.fail("C7", "req_valid or rsp_ready high in a kill cycle")
        if p is not None and p.kill and s.rsp_valid:
            self.fail("X10", "rsp_valid high in the cycle after a kill")

        # Request channel
        if s.req_valid:
            if self.outstanding:
                self.fail("C3", "req_valid raised while an operation is outstanding")
            if not 0 <= s.req_rm <= 4:
                self.fail("C4", f"req_rm = {s.req_rm}")
            op_ok, _ = self.rules(s.unit)
            if op_ok is not None and not op_ok(s.req_op):
                self.fail("C4", f"req_op = {s.req_op} is not an operation of this unit")
        if p is not None and not p.rst and p.req_valid and not p.req_ready and not p.kill \
                and not s.kill:
            if not s.req_valid:
                self.fail("C1", "req_valid dropped before its handshake")
            for f in ("req_op", "req_rm", "req_a", "req_b"):
                if getattr(s, f) != getattr(p, f):
                    self.fail("C1", f"{f} changed before the handshake")
        if self.outstanding and s.req_ready:
            self.fail("X1", "req_ready high while an operation is outstanding")
        if self.check_x7 and not self.outstanding and not s.req_ready:
            self.fail("X7", "req_ready low while idle")
        if self.check_c9 and p is not None and not p.rst:
            if (s.req_a, s.req_b) != (p.req_a, p.req_b) and not (s.req_valid or s.kill):
                self.fail("C9", "operand bus changed outside an issue cycle")

        # Response channel
        if s.rsp_valid:
            if not self.outstanding:
                self.fail("X3/X5", "rsp_valid with no operation outstanding")
            _, int_unit = self.rules(s.unit)
            if int_unit and s.rsp_flags != 0:
                self.fail("X8", f"integer unit returned flags {s.rsp_flags:#x}")
        if p is not None and not p.rst and p.rsp_valid and not p.rsp_ready and not p.kill \
                and not s.kill:
            if not s.rsp_valid:
                self.fail("X4", "rsp_valid dropped before its handshake")
            if (s.rsp_data, s.rsp_flags) != (p.rsp_data, p.rsp_flags):
                self.fail("X4", "response changed before its handshake")
        if self.outstanding:
            rose = s.rsp_valid and not (p is not None and p.rsp_valid)
            if self.latency is not None and rose and self.age != self.latency:
                self.fail("X6", f"response after {self.age} cycles, expected {self.latency}")
            if self.age >= self.l_max and not s.rsp_valid:
                self.fail("X6", f"no response {self.age} cycles after the request")

        # Bookkeeping (state after this cycle's edge)
        if s.req_valid and not s.req_ready:
            self.stats["req_wait"] += 1
        if s.rsp_valid and not s.rsp_ready:
            self.stats["rsp_wait"] += 1
        if s.kill:
            self.stats["kill"] += 1
            if self.outstanding:
                self.stats["kill_in_flight"] += 1
            self.outstanding = False
        elif s.req_fire:
            self.outstanding, self.age = True, 0
            self.stats["req"] += 1
        elif s.rsp_fire:
            self.outstanding = False
            self.stats["rsp"] += 1
        if self.outstanding:
            self.age += 1
        self.prev, self.prev_rst = s, 0
        self.cycle += 1


# ---- Core-side driver (unit testbenches) -------------------------------------------------------


@dataclass
class XuRequest:
    op: int
    a: int
    b: int
    rm: int = 0


@dataclass
class XuResult:
    req: XuRequest
    data: int
    flags: int
    latency: int                  # request handshake to rsp_valid, in cycles


class XuDriver:
    """Drives a unit's request side and response ready, as the core would.

    Each cycle: with no request pending, the next one is offered with
    probability p_issue (and held until its handshake, C1); rsp_ready is high
    with probability p_ready, independently of rsp_valid (C5); with
    probability p_kill, a kill cycle is inserted (req_valid and rsp_ready low,
    C7), which drops the outstanding operation and the offered request.
    The driver never offers a request while one is outstanding (C3).
    """

    def __init__(self, sig: XuSignals, rng: random.Random, *, p_issue: float = 1.0,
                 p_ready: float = 1.0, p_kill: float = 0.0) -> None:
        self.sig = sig
        self.rng = rng
        self.p_issue, self.p_ready, self.p_kill = p_issue, p_ready, p_kill
        self.queue: list[XuRequest] = []
        self.offered: XuRequest | None = None
        self.in_flight: XuRequest | None = None
        self.age = 0
        self.rise_age: int | None = None
        self.results: list[XuResult] = []
        self.killed: list[XuRequest] = []
        self.kill_now = False

    @property
    def done(self) -> bool:
        return not self.queue and self.offered is None and self.in_flight is None

    def idle_inputs(self) -> None:
        h = self.sig.h
        h["req_valid"].value = 0
        h["rsp_ready"].value = 0
        h["kill"].value = 0
        h["req_op"].value = 0
        h["req_a"].value = 0
        h["req_b"].value = 0
        if h.get("req_rm") is not None:
            h["req_rm"].value = 0

    def drive(self) -> None:
        """After a clock edge: set the inputs for the coming cycle."""
        h = self.sig.h
        self.kill_now = self.rng.random() < self.p_kill
        if self.kill_now:
            h["kill"].value = 1
            h["req_valid"].value = 0
            h["rsp_ready"].value = 0
            return
        h["kill"].value = 0
        if self.offered is None and self.in_flight is None and self.queue \
                and self.rng.random() < self.p_issue:
            self.offered = self.queue.pop(0)
        if self.offered is not None:
            r = self.offered
            h["req_valid"].value = 1
            h["req_op"].value = r.op
            h["req_a"].value = r.a
            h["req_b"].value = r.b
            if h.get("req_rm") is not None:
                h["req_rm"].value = r.rm
        else:
            h["req_valid"].value = 0
            # Not driving the bus while idle (C9) keeps the old values.
        h["rsp_ready"].value = int(self.rng.random() < self.p_ready)

    def sample(self, s: XuSample) -> None:
        """In ReadOnly before the edge: record this cycle's handshakes."""
        if self.kill_now:
            if self.offered is not None:
                self.killed.append(self.offered)
            if self.in_flight is not None:
                self.killed.append(self.in_flight)
            self.offered = self.in_flight = None
            return
        if self.in_flight is not None:
            if s.rsp_valid and self.rise_age is None:
                self.rise_age = self.age
            if s.rsp_fire:
                self.results.append(XuResult(self.in_flight, s.rsp_data, s.rsp_flags,
                                             self.rise_age))
                self.in_flight = None
            else:
                self.age += 1
        if s.req_fire:
            self.in_flight, self.offered = self.offered, None
            self.age, self.rise_age = 1, None


# ---- Unit-side stub (core testbenches) ------------------------------------------------------------


@dataclass
class XuStubOp:
    unit: int
    op: int
    a: int
    b: int
    rm: int
    data: int
    req_wait: int                 # cycles req_valid was high with req_ready low
    latency: int                  # chosen latency L (request handshake to rsp_valid)
    flags: int = 0                # rsp_flags returned with the data
    rsp_wait: int = 0             # cycles rsp_valid was high with rsp_ready low


class XuStub:
    """A unit on the core's xu port with random back-pressure and latency.

    It obeys the unit rules: req_ready low while an operation is outstanding
    (X1), response from "registers" (driven after the edge, X3), held until its
    handshake (X4), one response per request (X5), latency in [1, l_max] (X6),
    idle after a kill (X10). While idle it holds req_ready low with probability
    p_busy, for at most max_req_wait cycles in a row (so X7 is not assumed of
    the core's environment), which exercises the core's operand hold.

    `compute(unit, op, a, b, rm) -> (data, flags)` gives the result.
    Completed operations are appended to `done`, in order.
    """

    def __init__(self, sig: XuSignals, rng: random.Random,
                 compute: Callable[[int, int, int, int, int], tuple[int, int]], *,
                 l_max: int = 6, p_busy: float = 0.3, max_req_wait: int = 3) -> None:
        self.sig = sig
        self.rng = rng
        self.compute = compute
        self.l_max, self.p_busy, self.max_req_wait = l_max, p_busy, max_req_wait
        self.op: XuStubOp | None = None
        self.countdown = 0
        self.rsp_valid = 0
        self.req_ready = 0
        self.req_wait = 0
        self.done: list[XuStubOp] = []
        self.killed = 0

    def reset(self) -> None:
        h = self.sig.h
        h["req_ready"].value = 0
        h["rsp_valid"].value = 0
        h["rsp_data"].value = 0
        if h.get("rsp_flags") is not None:
            h["rsp_flags"].value = 0
        self.op, self.rsp_valid, self.req_ready, self.req_wait = None, 0, 0, 0

    def pick_latency(self) -> int:
        # Favour the extremes: 1 (back-to-back) and l_max.
        k = self.rng.random()
        if k < 0.3:
            return 1
        if k < 0.45:
            return self.l_max
        return self.rng.randint(1, self.l_max)

    def sample(self, s: XuSample) -> None:
        """In ReadOnly before the edge: react to this cycle's handshakes."""
        if s.rst:
            self.op, self.rsp_valid, self.req_wait = None, 0, 0
            return
        if s.kill:
            if self.op is not None:
                self.killed += 1
            self.op, self.rsp_valid, self.req_wait = None, 0, 0
            return
        if self.op is not None:
            if self.rsp_valid:
                if s.rsp_ready:
                    self.done.append(self.op)
                    self.op, self.rsp_valid = None, 0
                else:
                    self.op.rsp_wait += 1
            else:
                self.countdown -= 1
                self.rsp_valid = int(self.countdown == 0)
            return
        if s.req_valid and not s.req_ready:
            self.req_wait += 1
        if s.req_fire:
            data, flags = self.compute(s.unit, s.req_op, s.req_a, s.req_b, s.req_rm)
            self.op = XuStubOp(s.unit, s.req_op, s.req_a, s.req_b, s.req_rm, data,
                               self.req_wait, self.pick_latency(), flags)
            # rsp_valid is driven after the edge, so it is seen L cycles after
            # the handshake when raised L - 1 samples later.
            self.countdown = self.op.latency - 1
            self.rsp_valid = int(self.countdown == 0)
            self.req_wait = 0

    def drive(self) -> None:
        """After the edge: drive the unit outputs for the coming cycle."""
        h = self.sig.h
        if self.op is None:
            busy = self.req_wait < self.max_req_wait and self.rng.random() < self.p_busy
            self.req_ready = int(not busy)
        else:
            self.req_ready = 0
        h["req_ready"].value = self.req_ready
        h["rsp_valid"].value = self.rsp_valid
        if self.rsp_valid:
            h["rsp_data"].value = self.op.data
            if h.get("rsp_flags") is not None:
                h["rsp_flags"].value = self.op.flags
        else:
            # The response is don't-care while rsp_valid is low.
            h["rsp_data"].value = self.rng.getrandbits(32)
            if h.get("rsp_flags") is not None:
                h["rsp_flags"].value = self.rng.getrandbits(5)


# ---- Unit testbench loop ------------------------------------------------------------------------


async def run_unit(dut, driver: XuDriver, checker: XuProtocolChecker, *,
                   clk_period_ns: int = 10, max_cycles: int = 1_000_000) -> int:
    """Reset a unit, run `driver`'s requests through it with `checker` on, and
    return the number of cycles taken. The unit's clock is dut.clk_i."""
    import cocotb
    from cocotb.clock import Clock
    from cocotb.triggers import ReadOnly, RisingEdge, Timer

    clock_task = cocotb.start_soon(Clock(dut.clk_i, clk_period_ns, unit="ns").start())
    dut.rst_i.value = 1
    driver.idle_inputs()
    for _ in range(2):
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        checker.check(driver.sig.read())
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    dut.rst_i.value = 0
    cycles = 0
    try:
        while not driver.done:
            driver.drive()
            await ReadOnly()
            s = driver.sig.read()
            checker.check(s)
            driver.sample(s)
            await RisingEdge(dut.clk_i)
            await Timer(1, unit="ns")
            cycles += 1
            if cycles >= max_cycles:
                raise AssertionError(f"unit did not finish after {max_cycles} cycles")
    finally:
        clock_task.cancel()
    return cycles
