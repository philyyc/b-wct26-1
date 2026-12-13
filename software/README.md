# software

Bare-metal software for the SoC, built with a stock RISC-V GCC (`rv32im_zicsr_zfinx`).

- `include/`    – `xtrig.h` intrinsics (inline asm using `.insn`), SoC register map
- `lib/`        – crt0, linker script, UART/timer drivers, trap handler (software fallback)
- `benchmarks/` – accuracy/latency/energy benchmarks (HW trig vs software libm)
- `tests/`      – directed programs used by simulation and FPGA tests
