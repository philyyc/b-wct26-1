# Bare-metal software. See README.md and doc/build_system.md.
#   sw      build every program in tests/ for Spike (one folder per program)
#   sw-run  run each program on Spike; a non-zero exit status fails the target
#
# Programs are built with crt0 and the linker script in lib/spike/. The SoC
# versions (Phase 5) will sit beside them in lib/.

include ../mk/config.mk

CC      := $(RISCV_PREFIX)gcc
OBJDUMP := $(RISCV_PREFIX)objdump

CFLAGS  := -march=$(MARCH) -mabi=$(MABI) -O2 -g -std=c11 -Wall -Wextra -Werror \
           -ffreestanding -fno-builtin
LDFLAGS := -nostartfiles -nostdlib -T lib/spike/link.ld -Wl,--gc-sections \
           -Wl,--no-warn-rwx-segments   # one RAM region holds code and data by design
LDLIBS  := -lgcc

BUILD_DIR := build
PROGRAMS  := $(notdir $(patsubst %/,%,$(dir $(wildcard tests/*/main.c))))
ELFS      := $(addprefix $(BUILD_DIR)/,$(addsuffix .elf,$(PROGRAMS)))

.PHONY: sw sw-run clean

sw: $(ELFS)

$(BUILD_DIR)/%.elf: tests/%/*.c lib/spike/crt0.S lib/spike/link.ld
	@mkdir -p $(BUILD_DIR)
	$(CC) $(CFLAGS) $(LDFLAGS) lib/spike/crt0.S $(filter %.c,$^) $(LDLIBS) -o $@
	$(OBJDUMP) -d $@ > $(BUILD_DIR)/$*.dump

sw-run: sw
	@for elf in $(ELFS); do \
	  echo "[software] spike --isa=$(SPIKE_ISA) $$elf"; \
	  $(SPIKE) --isa=$(SPIKE_ISA) $$elf; rc=$$?; \
	  if [ $$rc -ne 0 ]; then echo "[software] $$elf: FAIL (exit $$rc)"; exit 1; fi; \
	  echo "[software] $$elf: PASS"; \
	done

clean:
	rm -rf $(BUILD_DIR)
