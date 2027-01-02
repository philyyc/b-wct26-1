"""cocotb tests for the 5-stage pipeline core_pipeline (tasks P2.2-P2.6), and their pytest entry point.

The pipeline is tested on its own, with no CSR file, trap unit or real
multi-cycle unit: core_tb.Harness models the memories and the trap unit, a
CsrResponder answers the CSR port with plain registers, and an xu_port.XuStub
answers the xu port with random request back-pressure and random latency (1
to 6 cycles by default), computing M results in Python with random exception
flags, and Xtrig results as the stub coprocessor does (rv32_iss.xu_stub_result).
Every retirement is checked in lock-step with the ISS, every cycle of the xu
port against the protocol rules, and every retirement gap exactly
(core_tb.py lists the checks).

Directed tests cover forwarding, load-use, branches, traps, the trap vector,
and the xu port (P2.3): issue with forwarded operands, the operand hold while
the unit back-pressures, the result forwarded to every kind of consumer, an
xu instruction killed in its issue cycle by an older trap, and squashed by a
taken branch. CSR instructions (P2.4): serialisation, write operands and
read results through forwarding, a write squashed by a branch, an illegal
access, and the exception flags each commit reports. MRET and interrupts
(P2.5): MRET's redirect to mepc and the instructions it squashes, and random
programs with random interrupt pulses, which take the instruction in MEM or,
with MEM empty, the one in EX, killing an xu operation in flight. Xtrig
(P2.6): every hazard of an Xtrig instruction (xtrig_hazard_program), with
DYN resolved from the CSR responder's frm, every latency from 1 to 8, and
dependent Xtrig instructions back to back. Random programs mix every
instruction class, M, CSR, MRET and Xtrig included.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import random
from collections import Counter
from pathlib import Path

import cocotb

import rv32_ref as ref
from core_tb import (DATA_BASE, DATA_REG, TRAP_HANDLER, XTRIG, csr_hazard_program,
                     forwarding_distances, init_regs, random_program, run_program, xu_forwarding,
                     xtrig_hazard_program, xu_hazard_program, zero_regs)
from rv32_iss import EBREAK, ECALL, FENCE, MRET, WFI, Asm


# ---- Directed tests ----------------------------------------------------------------------


@cocotb.test()
async def forwarding(dut):
    """Results forwarded from MEM and WB, and through the register file, to both operands."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 16))
    for op in ("add", "sub", "xor", "sll", "sra", "slt", "sltu"):
        # distance 1, 2 and 3 on rs1, rs2 and both
        a.r(op, 5, 1, 2)
        a.r(op, 6, 5, 3)          # rs1 from MEM
        a.r(op, 7, 4, 5)          # rs2 from WB
        a.r(op, 8, 5, 5)          # both from the register file (distance 3)
        a.r(op, 9, 8, 7)          # rs1 from MEM, rs2 from WB
        a.i("addi", 10, 9, 0x7FF)
        a.r(op, 11, 10, 10)       # both from MEM
    # Two producers in flight: the newer (MEM) wins over the older (WB)
    a.addi(12, 0, 1)
    a.addi(12, 0, 2)
    a.r("add", 13, 12, 0)
    # x0 is never forwarded
    a.addi(0, 1, 123)
    a.r("add", 14, 0, 0)
    a.addi(0, 1, 5)
    a.nop()
    a.r("or", 15, 0, 1)
    # Store data and address forwarded
    a.li(DATA_REG, DATA_BASE)
    a.addi(5, 0, 0x55)
    a.store("sw", 5, DATA_REG, 0)
    a.addi(6, DATA_REG, 8)
    a.store("sw", 1, 6, 4)
    a.load("lw", 7, DATA_REG, 12)
    a.halt()
    h = await run_program(dut, a.assemble())
    assert h.stats["seq"] == len(h.retired) - 1, f"unexpected stalls: {h.stats}"
    dist = forwarding_distances(h.retired)
    assert dist[1] and dist[2] and dist[3], f"forwarding distances not all covered: {dist}"


@cocotb.test()
async def load_use(dut):
    """Load data reaches readers through the register file (AD10): exact stalls for every case."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    for name in ("lw", "lh", "lhu", "lb", "lbu"):
        off = {"lw": 4, "lh": 6, "lhu": 2, "lb": 3, "lbu": 1}[name]
        a.load(name, 5, DATA_REG, off)
        a.r("add", 6, 5, 1)       # rs1 depends: 2 bubbles
        a.load(name, 5, DATA_REG, off)
        a.r("add", 6, 1, 5)       # rs2 depends: 2 bubbles
        a.load(name, 5, DATA_REG, off)
        a.nop()
        a.r("add", 6, 5, 5)       # one instruction between: 1 bubble
    a.load("lw", 5, DATA_REG, 0)
    a.store("sw", 5, DATA_REG, 16)   # store data depends: 2 bubbles
    a.li(21, DATA_BASE + 64)
    a.store("sw", 21, DATA_REG, 40)
    a.load("lw", 22, DATA_REG, 40)
    a.load("lw", 23, 22, 0)          # address depends on the load: 2 bubbles
    a.load("lw", 7, DATA_REG, 0)
    a.i("andi", 7, 7, 0x7FC)         # ALU depends: 2 bubbles
    a.r("add", 7, 7, DATA_REG)
    a.load("lw", 10, 7, 0)           # address from an ALU result: no stall
    a.load("lw", 0, DATA_REG, 0)     # load to x0: never stalls
    a.r("add", 13, 0, 0)
    a.load("lw", 14, DATA_REG, 0)
    a.lui(15, 14 << 15)              # LUI's immediate bits look like rs1 = x14: no stall
    a.load("lw", 17, DATA_REG, 24)
    a.branch("beq", 17, 17, "next")  # branch on a loaded value: 2 bubbles, then taken
    a.nop()
    a.label("next")
    a.load("lw", 18, DATA_REG, 28)
    a.load("lw", 19, DATA_REG, 32)   # back-to-back independent loads: no stall
    a.r("add", 20, 18, 19)           # x19 right before: 2 bubbles (x18 then from the register file)
    a.load("lw", 24, DATA_REG, 36)
    a.addi(24, 0, 5)                 # overwrites x24 ...
    a.r("add", 25, 24, 24)           # ... so its value is forwarded: no stall
    a.load("lw", 26, DATA_REG, 40)
    a.r("add", 27, 26, 26)           # 2 bubbles
    a.r("add", 28, 26, 27)           # the load is already in WB: no stall
    a.load("lw", 29, DATA_REG, 44)
    a.nop()
    a.nop()
    a.r("add", 30, 29, 29)           # two instructions between: no stall
    a.halt()
    h = await run_program(dut, a.assemble())
    assert (h.stats["load_use_1"], h.stats["load_use_2"]) == (16, 5), f"load-use stalls: {h.stats}"


@cocotb.test()
async def branches_and_jumps(dut):
    """Every branch condition taken and not taken, JAL, JALR, back-to-back transfers, a loop."""
    a = Asm()
    zero_regs(a)
    vals = [0, 1, 0x7FFF_FFFF, 0x8000_0000, 0xFFFF_FFFF, 5]
    for n, v in enumerate(vals, start=1):
        a.li(n, v)
    for name in ("beq", "bne", "blt", "bge", "bltu", "bgeu"):
        for x in range(1, 7):
            for y in (1, 3, 4, 5):
                lab = f"{name}_{x}_{y}"
                a.branch(name, x, y, lab)
                a.addi(10, 10, 1)        # skipped when taken
                a.addi(11, 11, 1)
                a.label(lab)
    # Back-to-back transfers: the second is squashed when the first is taken
    a.branch("beq", 0, 0, "b2b")
    a.branch("beq", 0, 0, "bad")
    a.label("b2b")
    a.branch("bne", 0, 0, "bad")         # not taken
    a.branch("beq", 0, 0, "b2b_2")       # taken right after a not-taken branch
    a.label("bad")
    a.addi(12, 12, 1)
    a.label("b2b_2")
    # JAL forward and backward, link register used immediately (forwarded)
    a.jal(1, "fwd")
    a.addi(12, 12, 1)
    a.label("back")
    a.jal(0, "after_back")
    a.label("fwd")
    a.r("add", 13, 1, 0)
    a.jal(2, "back")
    a.label("after_back")
    # JALR through a register computed just before (forwarded from MEM), with bit 0 set
    a.auipc(3, 0)
    a.jalr(4, 3, 17)                     # target = auipc pc + 16 (bit 0 cleared)
    a.addi(12, 12, 1)
    a.addi(12, 12, 1)
    a.r("add", 14, 4, 0)
    # Counted backward loop
    a.addi(5, 0, 10)
    a.label("loop")
    a.addi(5, 5, -1)
    a.addi(6, 6, 3)
    a.branch("bne", 5, 0, "loop")
    a.halt()
    h = await run_program(dut, a.assemble())
    assert h.iss.regs[12] == 0, "a squashed instruction executed"
    assert h.stats["taken"] >= 70, f"too few taken transfers: {h.stats}"


@cocotb.test()
async def traps(dut):
    """Every exception the pipeline raises, with cause, PC and mtval on the trap port."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    a.word(0xFFFF_FFFF)                       # illegal
    a.word(0x0000_0000)                       # illegal (compressed space)
    a.word(ECALL)
    a.word(EBREAK)
    a.r("add", 5, 1, 2)
    a.word(0x0220_8033)                       # mul x0, x1, x2: legal from P2.3, no write
    a.word(0x3420_2573)                       # csrrs a0, mcause, x0: legal from P2.4
    a.word(0x0000_850B)                       # trig.sin a0, ra: legal from P2.6
    a.word(0x0600_850B)                       # Xtrig, reserved op 3: illegal
    a.word(WFI)                               # no-op
    a.word(FENCE)                             # no-op
    for name, off in (("lh", 1), ("lhu", 3), ("lw", 1), ("lw", 2), ("lw", 3)):
        a.load(name, 6, DATA_REG, off)        # misaligned loads
        a.r("add", 7, 6, 6)                   # dependent: never sees the load's rd
    for name, off in (("sh", 1), ("sw", 2), ("sw", 3)):
        a.store(name, 1, DATA_REG, off)       # misaligned stores: no write
    a.addi(8, 0, 2)
    a.jalr(9, 8, 0)                           # target 2: misaligned, rd not written
    a.branch("beq", 0, 0, a.pc + 6)           # misaligned branch target (taken)
    a.branch("bne", 0, 0, a.pc + 6)           # not taken: no trap
    a.jal(10, a.pc + 2)                       # misaligned JAL target
    # A trap squashes the younger instructions, including a store and a branch
    a.word(ECALL)
    a.store("sw", 1, DATA_REG, 0)
    a.branch("beq", 0, 0, "end")
    a.addi(11, 0, 1)
    # Load-use stall coinciding with a trap in MEM
    a.load("lw", 12, DATA_REG, 1)
    a.r("add", 13, 12, 12)
    a.label("end")
    a.halt()
    h = await run_program(dut, a.assemble())
    causes = Counter(r.cause for r in h.retired if r.trap)
    assert set(causes) == {0, 2, 3, 4, 6, 11}, f"exception causes reached: {causes}"


@cocotb.test()
async def trap_handler_vector(dut):
    """Fixed trap vector: the handler's first instruction reports rvfi_intr."""
    a = Asm()
    zero_regs(a)
    a.addi(1, 0, 7)
    a.word(ECALL)
    a.addi(1, 0, 9)                       # squashed
    a.halt()
    handler = Asm(base=TRAP_HANDLER)
    handler.r("add", 2, 1, 1)
    handler.halt()
    h = await run_program(dut, a.assemble(), trap_mode="fixed", handler=handler.assemble())
    base = 4 * 31  # after zero_regs
    got = [(r.pc_rdata, r.trap, r.intr) for r in h.retired[31:]]
    exp = [(base, 0, 0), (base + 4, 1, 0), (TRAP_HANDLER, 0, 1), (TRAP_HANDLER + 4, 0, 0)]
    assert got == exp, got


# ---- xu port (P2.3) ----------------------------------------------------------------------


@cocotb.test()
async def xu_hazards(dut):
    """M instructions with forwarding, load-use and dependent consumers (random stub latency)."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, xu_hazard_program(rng).assemble(), data_seed=rng.getrandbits(32))
    fwd = xu_forwarding(h.retired)
    dut._log.info(f"gaps: {dict(h.stats)}; xu forwarding: {dict(fwd)}; "
                  f"port: {h.xu_check.stats}")
    for k in ("result_d1", "result_d2", "result_d3", "operand_d1", "operand_d2"):
        assert fwd[k] >= 8, f"xu forwarding case {k} not covered: {fwd}"
    assert h.stats["xu_1"] >= 40 and h.stats["xu_2"] >= 40, h.stats


@cocotb.test()
async def xu_operand_hold(dut):
    """The unit holds req_ready low for 3 cycles every time: operands come from the hold register."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, xu_hazard_program(rng).assemble(), data_seed=rng.getrandbits(32),
                          stub_kw={"p_busy": 1.0, "max_req_wait": 3, "l_max": 2})
    n = h.stats["xu_1"] + h.stats["xu_2"]
    assert h.xu_check.stats["req_wait"] == 3 * n, (h.xu_check.stats, n)


@cocotb.test()
async def xu_back_to_back(dut):
    """Latency 1 with no back-pressure: an M instruction costs exactly one bubble."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 9))
    for _ in range(20):
        a.r("mul", 5, 1, 2)
        a.r("mul", 6, 5, 5)
        a.r("divu", 7, 6, 3)
        a.r("add", 8, 7, 6)
    a.halt()
    h = await run_program(dut, a.assemble(), stub_kw={"p_busy": 0.0, "l_max": 1})
    gaps = [g for g, r in zip(h.gaps, h.retired) if r.xu is not None]
    assert set(gaps) == {2}, f"gaps of M instructions: {sorted(set(gaps))}"


@cocotb.test()
async def xu_squashed(dut):
    """An M instruction behind a trap is killed in its issue cycle; behind a taken branch, squashed.

    In skip mode the trap vector is the trapping PC + 4, so each killed M
    instruction is fetched again and then completes.
    """
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    for op in ("mul", "div"):
        a.load("lw", 5, DATA_REG, 2)        # misaligned: traps in MEM ...
        a.r(op, 6, 1, 2)                    # ... while this is in its issue cycle: killed
        a.r(op, 7, 6, 2)
        a.word(ECALL)
        a.r(op, 8, 3, 4)                    # killed
        a.word(0xFFFF_FFFF)                 # illegal
        a.r(op, 9, 8, 4)                    # killed
        a.branch("beq", 0, 0, a.pc + 12)    # taken: the next two are squashed in IF/ID
        a.r(op, 10, 1, 2)
        a.r(op, 11, 1, 2)
        a.r(op, 12, 1, 2)                   # branch target
        a.jal(0, a.pc + 8)
        a.r(op, 13, 1, 2)                   # squashed
        a.r(op, 14, 12, 12)
    a.halt()
    h = await run_program(dut, a.assemble())
    assert h.xu_check.stats["kill"] == 6, h.xu_check.stats
    names = Counter(r.name for r in h.retired)
    assert names["mul"] == 6 and names["div"] == 6, names
    assert not {10, 11, 13} & {r.rd_addr for r in h.retired if r.xu is not None}, \
        "a squashed M instruction retired"


@cocotb.test()
async def csr_plumbing(dut):
    """CSR reads in EX and writes at commit, serialised, with forwarding both ways."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, csr_hazard_program(rng, ("mscratch", "mepc", "fcsr"))
                          .assemble(), data_seed=rng.getrandbits(32))
    assert h.stats["after_csr_write_all"] >= 30 and h.stats["seq+csr"] >= 10, h.stats
    assert any(r.trap and r.is_csr for r in h.retired), "no illegal CSR access"


# ---- Xtrig on the coprocessor port (P2.6) -------------------------------------------------


def xtrig_forwarding(retired) -> Counter:
    """Uses of an Xtrig result at distance 1, 2, 3 by the next retirements, and
    by an Xtrig instruction right behind it (the interlock)."""
    def is_xtrig(r) -> bool:
        return r.xu is not None and r.xu[0] == XTRIG

    c: Counter = Counter()
    last: dict[int, int] = {}          # rd -> index of the Xtrig instruction that wrote it last
    for n, r in enumerate(retired):
        for rs in {r.rs1_addr, r.rs2_addr} - {0}:
            if rs in last and n - last[rs] <= 3:
                c[f"d{n - last[rs]}"] += 1
                if n - last[rs] == 1 and is_xtrig(r):
                    c["xtrig_to_xtrig_d1"] += 1
        if r.rd_addr:
            if is_xtrig(r):
                last[r.rd_addr] = n
            else:
                last.pop(r.rd_addr, None)
        if r.trap or r.redirect:
            last = {k: v - 10 for k, v in last.items()}
    return c


@cocotb.test()
async def xtrig_hazards(dut):
    """Xtrig with forwarding, interlock, load-use, DYN after frm writes, illegal forms."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, xtrig_hazard_program(rng).assemble(),
                          data_seed=rng.getrandbits(32))
    fwd = xtrig_forwarding(h.retired)
    dut._log.info(f"gaps: {dict(h.stats)}; xtrig forwarding: {dict(fwd)}")
    n_ops = len(ref.XTRIG_OPS)
    assert h.stats[f"xu_{XTRIG}"] == 11 * n_ops, h.stats
    assert fwd["d1"] >= 5 * n_ops and fwd["d2"] >= n_ops, fwd
    assert fwd["xtrig_to_xtrig_d1"] >= 2 * n_ops, fwd
    illegal = sum(1 for r in h.retired if r.trap and r.insn & 0x7F == 0x0B)
    assert illegal == 3 * n_ops, f"{illegal} illegal Xtrig words trapped"   # see the program
    rms = Counter(r.xu_rm for r in h.retired if r.xu is not None and r.xu[0] == XTRIG)
    assert set(rms) == {0, 1, 2, 3, 4}, f"rounding modes on the port: {rms}"
    assert h.stats["after_csr_write"] + h.stats["after_csr_write+csr"] >= 5 * n_ops, h.stats


@cocotb.test()
async def xtrig_latency(dut):
    """Every latency 1-8 with back-pressure; at latency 1 without, one bubble per Xtrig."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, xtrig_hazard_program(rng).assemble(),
                          data_seed=rng.getrandbits(32), stub_kw={"l_max": 8, "p_busy": 0.4})
    assert all(h.stats[f"xtrig_lat_{k}"] > 0 for k in range(1, 9)), h.stats
    assert h.stats["xu_req_wait"] > 20, h.stats
    a = Asm()
    init_regs(a, rng, range(1, 9))
    for _ in range(20):
        a.xtrig(0, 5, 1)
        a.xtrig(1, 6, 5)                  # dependent, back to back
        a.xtrig(5, 7, 6, 5)
        a.r("add", 8, 7, 6)
    a.halt()
    h = await run_program(dut, a.assemble(), stub_kw={"p_busy": 0.0, "l_max": 1})
    gaps = [g for g, r in zip(h.gaps, h.retired) if r.xu is not None]
    assert set(gaps) == {2}, f"gaps of Xtrig instructions: {sorted(set(gaps))}"


# ---- MRET and interrupts (P2.5) -----------------------------------------------------------


@cocotb.test()
async def mret_redirect(dut):
    """MRET returns to mepc at the commit point and squashes the three younger instructions."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    skipped: set[int] = set()
    for skip in (0, 1, 3):
        a.auipc(5, 0)
        a.addi(5, 5, 16 + 4 * skip)               # the instruction after the MRET, + skip
        a.csr("csrrw", 0, "mepc", 5)              # MRET waits in ID for this write
        a.word(MRET)
        for _ in range(skip):
            skipped.add(a.pc)
            a.addi(11, 11, 1)                     # squashed, never executed
        a.r("add", 12, 5, 1)                      # the target: mepc forwarded, then used
    a.auipc(5, 0)
    a.addi(5, 5, 24)                              # the load below
    a.csr("csrrw", 0, "mepc", 5)
    a.word(MRET)
    a.store("sw", 1, DATA_REG, 0)                 # squashed: no write
    a.branch("beq", 0, 0, a.pc + 8)               # squashed: no redirect
    a.load("lw", 13, DATA_REG, 4)                 # the target
    a.r("add", 14, 13, 13)
    a.halt()
    h = await run_program(dut, a.assemble())
    assert h.stats["mret"] == 4, h.stats
    assert not any(r.pc_rdata in skipped for r in h.retired), "an instruction after MRET executed"


@cocotb.test()
async def interrupts(dut):
    """Random programs with random interrupt pulses on an M-heavy mix with long latencies."""
    rng = random.Random(cocotb.RANDOM_SEED)
    totals: Counter = Counter()
    port: Counter = Counter()
    for _ in range(30):
        h = await run_program(dut, random_program(rng, 300, p_mul=0.08, p_div=0.06, p_csr=0.04,
                                                  p_xtrig=0.06),
                              data_seed=rng.getrandbits(32), p_irq=0.04,
                              stub_kw={"l_max": rng.choice([3, 6, 12])})
        totals.update(h.stats)
        port.update(h.xu_check.stats)
    dut._log.info(f"stats: {dict(totals)}; port: {dict(port)}")
    assert totals["intr"] > 300 and totals["intr_gap"] == totals["intr"], totals
    assert port["kill_in_flight"] > 30, port      # interrupts taken on an xu instruction in EX
    assert totals["mret_all"] > 30, totals


# ---- Random programs -----------------------------------------------------------------------


@cocotb.test()
async def random_programs(dut):
    """60 random programs of 400 instructions: every hazard mixed, lock-step with the ISS."""
    rng = random.Random(cocotb.RANDOM_SEED)
    totals: Counter = Counter()
    dist: Counter = Counter()
    causes: Counter = Counter()
    xu_fwd: Counter = Counter()
    port: Counter = Counter()
    for n in range(60):
        h = await run_program(dut, random_program(rng, 400, p_mul=0.05, p_div=0.03, p_csr=0.04,
                                                  p_xtrig=0.04),
                              data_seed=rng.getrandbits(32),
                              stub_kw={"l_max": rng.choice([1, 3, 6, 12])})
        totals.update(h.stats)
        dist.update(forwarding_distances(h.retired))
        causes.update(r.cause for r in h.retired if r.trap)
        xu_fwd.update(xu_forwarding(h.retired))
        port.update(h.xu_check.stats)
    dut._log.info(f"gaps: {dict(totals)}; forwarding distances: {dict(dist)}; "
                  f"traps: {dict(causes)}; xu forwarding: {dict(xu_fwd)}; port: {dict(port)}")
    for kind in ("seq_all", "taken_all", "load_use_1_all", "trap_all", "xu_wait",
                 "after_csr_write_all", "seq+csr"):
        assert totals[kind] > 100, f"too few '{kind}' cases: {totals}"
    assert totals["load_use_2_all"] > 80, totals
    assert totals["mret_all"] > 50, totals
    assert all(dist[d] > 250 for d in (1, 2, 3)), f"forwarding distances: {dist}"
    assert set(causes) >= {0, 2, 3, 4, 6, 11}, f"exception causes: {causes}"
    assert all(xu_fwd[k] > 50 for k in ("result_d1", "result_d2", "result_d3",
                                        "operand_d1", "operand_d2")), xu_fwd
    assert port["kill"] > 10 and port["req_wait"] > 100, port
    assert totals[f"xu_{XTRIG}"] > 450, totals


def test_core_pipeline():
    """Build core_pipeline with RVFI on Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="core_pipeline",
        test_module="test_core_pipeline",
        defines={"RISCV_FORMAL": 1},
    )
