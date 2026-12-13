# software

Bare-metal software for the SoC, built with a stock RISC-V GCC (`rv32im_zicsr_zfinx`).

- `include/`    – `xtrig.h` intrinsics (inline asm using `.insn`), SoC register map
- `lib/`        – crt0, linker script, UART/timer drivers, trap handler (software fallback)
  - `lib/spike/` – crt0 and linker script for programs run on the Spike ISA simulator (exit status through `tohost`)
- `benchmarks/` – accuracy/latency/energy benchmarks (HW trig vs software libm)
- `tests/`      – directed programs used by simulation and FPGA tests, one folder per program
  - `tests/zfinx_smoke/` – FP32 arithmetic on integer registers; checks the toolchain and Spike

`make sw` builds every program in `tests/`, and `make sw-run` runs each on Spike. See `doc/build_system.md`.
