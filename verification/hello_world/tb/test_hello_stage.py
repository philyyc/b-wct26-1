"""cocotb tests for hello_stage (task P0.5), and their pytest entry point.

Run with `make sim` from this block or from the repository root.

Each test drives words in through the valid/ready input, applies random
back-pressure at the output, and checks:
  - every word comes out once, in order, with the correct parity bit;
  - a stalled output keeps valid high and its payload stable (handshake rule);
  - with no back-pressure the stage moves one word per cycle.

Random tests are reproducible. cocotb prints the regression seed at the start
of the log ("Seeding Python random module with N") and in every failure
message; COCOTB_RANDOM_SEED=N repeats the run. Each test's generator is seeded
from cocotb.RANDOM_SEED, which cocotb derives per test from that seed.
"""

from __future__ import annotations

import random
from collections import deque
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge

DATA_W = 8
CLK_PERIOD_NS = 10


# ---- Reference model ------------------------------------------------------------


def expected_payload(data: int) -> int:
    """{data, parity} as hello_stage packs it: data in [8:1], even parity in [0]."""
    parity = bin(data).count("1") & 1
    return (data << 1) | parity


# ---- Helpers --------------------------------------------------------------------


async def start_and_reset(dut) -> None:
    """Start the clock and hold reset for two cycles, with all inputs idle."""
    cocotb.start_soon(Clock(dut.clk_i, CLK_PERIOD_NS, unit="ns").start())
    dut.rst_i.value = 1
    dut.in_valid_i.value = 0
    dut.in_data_i.value = 0
    dut.out_ready_i.value = 0
    await ClockCycles(dut.clk_i, 2)
    dut.rst_i.value = 0


async def run_traffic(dut, words: list[int], p_valid: float, p_ready: float, rng: random.Random) -> tuple[list[int], int]:
    """Send `words` through the stage and collect the output payloads.

    Each cycle the source offers its next word with probability p_valid (and
    then holds it until accepted), and the sink is ready with probability
    p_ready. Handshakes are sampled in the ReadOnly phase just before the
    clock edge. Returns the received payloads and the number of cycles taken.
    """
    to_send = deque(words)
    received: list[int] = []
    offered: int | None = None  # word the source is presenting, held until accepted
    stalled_payload: int | None = None  # payload of an output stalled last cycle
    cycles = 0
    max_cycles = 20 * len(words) + 100

    while len(received) < len(words):
        if offered is None and to_send and rng.random() < p_valid:
            offered = to_send.popleft()
        dut.in_valid_i.value = int(offered is not None)
        dut.in_data_i.value = offered if offered is not None else rng.getrandbits(DATA_W)
        dut.out_ready_i.value = int(rng.random() < p_ready)

        await ReadOnly()
        out_valid = int(dut.out_valid_o.value)
        out_ready = int(dut.out_ready_i.value)
        payload = int(dut.out_payload_o.value) if out_valid else None

        if stalled_payload is not None:
            assert out_valid, "handshake rule broken: stalled output dropped valid"
            assert payload == stalled_payload, (
                f"handshake rule broken: stalled payload changed {stalled_payload:#05x} -> {payload:#05x}"
            )
        in_fire = offered is not None and int(dut.in_ready_o.value) == 1
        if out_valid and out_ready:
            received.append(payload)
            stalled_payload = None
        elif out_valid:
            stalled_payload = payload

        await RisingEdge(dut.clk_i)
        if in_fire:
            offered = None
        cycles += 1
        assert cycles < max_cycles, f"timeout: {len(received)} of {len(words)} words received"

    return received, cycles


def check_output(words: list[int], received: list[int]) -> None:
    expected = [expected_payload(w) for w in words]
    assert len(received) == len(expected), f"received {len(received)} words, expected {len(expected)}"
    for i, (got, exp) in enumerate(zip(received, expected)):
        assert got == exp, f"word {i}: got {got:#05x}, expected {exp:#05x} (data {words[i]:#04x})"


# ---- Tests ----------------------------------------------------------------------


@cocotb.test()
async def full_throughput(dut):
    """No back-pressure: all 256 data values pass in order at one word per cycle."""
    await start_and_reset(dut)
    words = list(range(1 << DATA_W))
    received, cycles = await run_traffic(dut, words, p_valid=1.0, p_ready=1.0, rng=random.Random(0))
    check_output(words, received)
    # One cycle of latency through the register, then one word per cycle.
    assert cycles == len(words) + 1, f"took {cycles} cycles for {len(words)} words"


@cocotb.test()
async def random_backpressure(dut):
    """Random valid and ready patterns, including long stalls, keep order and data."""
    rng = random.Random(cocotb.RANDOM_SEED)
    await start_and_reset(dut)
    for p_valid, p_ready in [(0.9, 0.3), (0.3, 0.9), (0.6, 0.6), (1.0, 0.1)]:
        words = [rng.getrandbits(DATA_W) for _ in range(300)]
        received, _ = await run_traffic(dut, words, p_valid, p_ready, rng)
        check_output(words, received)


@cocotb.test()
async def reset_clears_output(dut):
    """A word held in the stage is discarded by reset, and out_valid goes low."""
    await start_and_reset(dut)
    dut.in_valid_i.value = 1
    dut.in_data_i.value = 0xA5
    dut.out_ready_i.value = 0
    await RisingEdge(dut.clk_i)
    dut.in_valid_i.value = 0
    await ReadOnly()
    assert int(dut.out_valid_o.value) == 1, "word was not accepted"
    assert int(dut.out_payload_o.value) == expected_payload(0xA5)

    await RisingEdge(dut.clk_i)
    dut.rst_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.rst_i.value = 0
    await ReadOnly()
    assert int(dut.out_valid_o.value) == 0, "out_valid still high after reset"


# ---- pytest entry point -----------------------------------------------------------


def test_hello_stage():
    """Build hello_stage with Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="hello_stage",
        test_module="test_hello_stage",
    )
