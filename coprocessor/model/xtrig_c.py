"""Python wrapper (ctypes) around the C bit-accurate model in c/ (decision AD2).

The shared library is built by `make -C coprocessor/model/c` into
coprocessor/build/model/. This module builds it on first use if it is missing
or older than its sources, so tests and cocotb benches can simply import it.

    from xtrig_c import Model
    m = Model("CORDIC")                      # or "POLY"; default parameters
    bits, flags = m.eval(Op.SIN, 0x3F800000, rm=RoundingMode.RNE)
    z = m.z(Op.SIN, 0x3F800000)              # the internal value before rounding (an mpf), or None
"""

from __future__ import annotations

import ctypes
import subprocess
from pathlib import Path
from typing import Optional

import mpmath

from fp32 import Flags, RoundingMode

HERE = Path(__file__).resolve().parent
C_DIR = HERE / "c"
BUILD_DIR = HERE.parent / "build" / "model"
LIB = BUILD_DIR / "libxtrig.so"


class _Val(ctypes.Structure):
    _fields_ = [("sign", ctypes.c_int), ("man", ctypes.c_uint64), ("exp", ctypes.c_int)]


class _Cfg(ctypes.Structure):
    _fields_ = [
        ("engine", ctypes.c_int),
        ("cordic_w", ctypes.c_int),
        ("cordic_n", ctypes.c_int),
        ("cordic_nv", ctypes.c_int),
        ("fx_w", ctypes.c_int),
        ("poly_w", ctypes.c_int),
    ]


class _Z(ctypes.Structure):
    _fields_ = [
        ("kind", ctypes.c_int),
        ("bits", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("z", _Val),
        ("path", ctypes.c_int),
    ]


ENGINES = {"CORDIC": 0, "POLY": 1}
PATHS = {0: "special", 1: "small", 2: "constant", 3: "engine"}


def _build() -> None:
    sources = list(C_DIR.glob("*.c")) + list(C_DIR.glob("*.h"))
    if LIB.exists() and all(LIB.stat().st_mtime >= s.stat().st_mtime for s in sources):
        return
    subprocess.run(["make", "-C", str(C_DIR), "lib"], check=True, capture_output=True, text=True)


_lib = None


def _load():
    global _lib
    if _lib is None:
        _build()
        _lib = ctypes.CDLL(str(LIB))
        _lib.xt_default_cfg.restype = _Cfg
        _lib.xt_default_cfg.argtypes = [ctypes.c_int]
        _lib.xt_compute.argtypes = [ctypes.POINTER(_Cfg), ctypes.c_int, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(_Z)]
        _lib.xt_eval.argtypes = [ctypes.POINTER(_Cfg), ctypes.c_int, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int,
                                 ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)]
        _lib.xt_round.argtypes = [ctypes.POINTER(_Val), ctypes.c_int, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)]
        _lib.xt_rr.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(_Val)]
    return _lib


def _mpf(v: _Val) -> mpmath.mpf:
    """Exact value of an xt_val_t (64-bit mantissa: exact at 64 bits of precision)."""
    with mpmath.workprec(64):
        value = mpmath.ldexp(mpmath.mpf(v.man), v.exp)
    return -value if v.sign else value


class Model:
    """One configuration of the C model. Keyword arguments override default parameters."""

    def __init__(self, engine: str = "CORDIC", **params: int) -> None:
        lib = _load()
        self.cfg = lib.xt_default_cfg(ENGINES[engine])
        for name, value in params.items():
            if not hasattr(self.cfg, name):
                raise TypeError(f"unknown parameter {name}")
            setattr(self.cfg, name, value)
        self.engine = engine

    def eval(self, op: int, a: int, b: Optional[int] = None, rm: RoundingMode = RoundingMode.RNE) -> tuple[int, Flags]:
        bits, flags = ctypes.c_uint32(), ctypes.c_uint32()
        _load().xt_eval(ctypes.byref(self.cfg), int(op), a, b or 0, int(rm), ctypes.byref(bits), ctypes.byref(flags))
        return bits.value, Flags(flags.value)

    def compute(self, op: int, a: int, b: Optional[int] = None) -> _Z:
        out = _Z()
        _load().xt_compute(ctypes.byref(self.cfg), int(op), a, b or 0, ctypes.byref(out))
        return out

    def z(self, op: int, a: int, b: Optional[int] = None) -> Optional[mpmath.mpf]:
        """The internal approximation z before rounding, or None for a final (NaN or exact) result."""
        out = self.compute(op, a, b)
        return _mpf(out.z) if out.kind == 1 else None


def round_val(sign: int, man: int, exp: int, rm: RoundingMode) -> tuple[int, Flags]:
    """The C back end's rounder (xt_round) on (-1)^sign * man * 2^exp, man < 2^64."""
    v = _Val(sign, man, exp)
    bits, flags = ctypes.c_uint32(), ctypes.c_uint32()
    _load().xt_round(ctypes.byref(v), int(rm), ctypes.byref(bits), ctypes.byref(flags))
    return bits.value, Flags(flags.value)


def range_reduce(a_abs: int) -> tuple[int, mpmath.mpf]:
    """xt_rr: (n mod 4, f) with |x| = (n + f) * pi/2."""
    n, f = ctypes.c_int(), _Val()
    _load().xt_rr(a_abs, ctypes.byref(n), ctypes.byref(f))
    return n.value, _mpf(f)
