# Start-up code for bare-metal programs run on Spike (no proxy kernel).
#
# Sets up the stack, clears .bss, calls main() and reports its return value to
# Spike through the HTIF tohost word: writing (code << 1) | 1 ends the
# simulation with exit status `code`. The SoC's own crt0 (Phase 5) replaces
# this for programs that run on the hardware.

  .section .text.init, "ax", @progbits
  .globl _start
_start:
  la    sp, __stack_top

  la    t0, __bss_start
  la    t1, __bss_end
1:
  bgeu  t0, t1, 2f
  sw    zero, 0(t0)
  addi  t0, t0, 4
  j     1b
2:
  call  main

  slli  a0, a0, 1
  ori   a0, a0, 1
  la    t0, tohost
  sw    a0, 0(t0)
3:
  j     3b

# Spike's HTIF finds these symbols by name. They must be 64-byte aligned.
  .section .tohost, "aw", @progbits
  .align 6
  .globl tohost
tohost:
  .dword 0
  .align 6
  .globl fromhost
fromhost:
  .dword 0
