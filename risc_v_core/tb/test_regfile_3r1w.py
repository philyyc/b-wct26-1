"""cocotb tests for the 3-read, 1-write register file (task P2.1), and their pytest entry point.

A Python list models the 32 registers. Every cycle the test drives a random
write and three random reads, samples the read data in the ReadOnly phase
before the clock edge, and checks:
  - x0 reads 0, also in the cycle it is written, and stays 0;
  - a read returns the latest value written to that register;
  - write-first bypass: a read of the register written in the same cycle
    returns the new value;
  - a cycle with rd_we_i low writes nothing.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

CLK_PERIOD_NS = 10
PORTS = ("rs1", "rs2", "rs3")


class RegfileModel:
    def __init__(self) -> None:
        self.regs: list[int | None] = [0] + [None] * 31  # None: never written

    def read(self, addr: int, we: int, waddr: int, wdata: int) -> int | None:
        if addr == 0:
            return 0
        if we and waddr == addr:
            return wdata
        return self.regs[addr]

    def write(self, we: int, waddr: int, wdata: int) -> None:
        if we and waddr != 0:
            self.regs[waddr] = wdata


async def cycle(dut, model: RegfileModel, we: int, waddr: int, wdata: int, raddrs: list[int]) -> None:
    """Drive one cycle, check the three read ports before the edge, update the model after."""
    dut.rd_we_i.value = we
    dut.rd_addr_i.value = waddr
    dut.rd_data_i.value = wdata
    for port, addr in zip(PORTS, raddrs):
        getattr(dut, f"{port}_addr_i").value = addr
    await ReadOnly()
    for port, addr in zip(PORTS, raddrs):
        exp = model.read(addr, we, waddr, wdata)
        if exp is None:
            continue  # never written: undefined
        got = int(getattr(dut, f"{port}_data_o").value)
        assert got == exp, (
            f"{port} reads x{addr}: got {got:#010x}, expected {exp:#010x} "
            f"(write: we={we} x{waddr} <= {wdata:#010x})"
        )
    await RisingEdge(dut.clk_i)
    model.write(we, waddr, wdata)


async def start(dut) -> RegfileModel:
    cocotb.start_soon(Clock(dut.clk_i, CLK_PERIOD_NS, unit="ns").start())
    dut.rd_we_i.value = 0
    await RisingEdge(dut.clk_i)
    return RegfileModel()


@cocotb.test()
async def write_then_read_all(dut):
    """Write a distinct value to every register, then read each back on every port."""
    model = await start(dut)
    for r in range(32):
        await cycle(dut, model, 1, r, 0xA5A5_0000 | (r * 0x0101), [0, 0, 0])
    for r in range(32):
        await cycle(dut, model, 0, 0, 0, [r, (r + 1) % 32, (r + 2) % 32])


@cocotb.test()
async def x0_is_zero(dut):
    """Writes to x0 are ignored, and x0 reads 0 on all ports, including in the write cycle."""
    model = await start(dut)
    for value in (0xFFFF_FFFF, 0x1234_5678, 0x8000_0000):
        await cycle(dut, model, 1, 0, value, [0, 0, 0])
        await cycle(dut, model, 0, 0, 0, [0, 0, 0])


@cocotb.test()
async def write_first_bypass(dut):
    """A read of the register written in the same cycle returns the new value on every port."""
    rng = random.Random(cocotb.RANDOM_SEED)
    model = await start(dut)
    for r in range(1, 32):
        await cycle(dut, model, 1, r, 0, [0, 0, 0])
    for _ in range(500):
        r = rng.randint(1, 31)
        others = [rng.randint(0, 31) for _ in range(2)]
        ports = [r] + others
        rng.shuffle(ports)
        await cycle(dut, model, 1, r, rng.getrandbits(32), ports)


@cocotb.test()
async def random_traffic(dut):
    """20 000 cycles of random writes (rd_we random, x0 included) and random reads on all ports."""
    rng = random.Random(cocotb.RANDOM_SEED)
    model = await start(dut)
    for _ in range(20_000):
        we = int(rng.random() < 0.6)
        await cycle(dut, model, we, rng.randint(0, 31), rng.getrandbits(32),
                    [rng.randint(0, 31) for _ in PORTS])


def test_regfile_3r1w():
    """Build the register file with Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="regfile_3r1w",
        test_module="test_regfile_3r1w",
    )
