# C bit-accurate model of the Xtrig coprocessor (doc/cordic_model.md, doc/poly_model.md).
#
#   make lib      shared library for the Python wrapper (xtrig_c.py) and cocotb
#   make tools    lib + the study and sweep programs (need MPFR and GMP)
#   make tables   regenerate xtrig_tables.h and xtrig_poly_tables.h (needs Sollya)
#
# Output goes to coprocessor/build/model/.

BUILD   := ../../build/model
CC      ?= cc
CFLAGS  ?= -O2 -g -Wall -Wextra -Wshadow -std=c11
PYTHON  ?= ../../../.venv/bin/python3

MODEL_SRCS := xtrig_top.c xtrig_rr.c xtrig_fx.c xtrig_cordic.c xtrig_poly.c
MODEL_HDRS := xtrig_model.h xtrig_tables.h xtrig_poly_tables.h

# MPFR and GMP: Homebrew on macOS, system packages (libmpfr-dev) on Linux.
BREW    := $(shell brew --prefix 2>/dev/null)
ifneq ($(BREW),)
  MP_CFLAGS := -I$(BREW)/opt/mpfr/include -I$(BREW)/opt/gmp/include
  MP_LIBS   := -L$(BREW)/opt/mpfr/lib -L$(BREW)/opt/gmp/lib -lmpfr -lgmp
else
  MP_LIBS   := -lmpfr -lgmp
endif

.PHONY: lib tools tables clean

lib: $(BUILD)/libxtrig.so

$(BUILD)/libxtrig.so: $(MODEL_SRCS) $(MODEL_HDRS)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) -fPIC -shared -o $@ $(MODEL_SRCS)

tools: lib $(BUILD)/ph_study $(BUILD)/sweep

$(BUILD)/ph_study: ph_study.c xtrig_tables.h
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) -o $@ ph_study.c -lpthread

$(BUILD)/sweep: sweep.c $(MODEL_SRCS) $(MODEL_HDRS)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(MP_CFLAGS) -o $@ sweep.c $(MODEL_SRCS) $(MP_LIBS) -lpthread

tables:
	$(PYTHON) ../gen_tables.py
	$(PYTHON) ../gen_poly.py

clean:
	rm -rf $(BUILD)
