/* Bit-accurate C model of the Xtrig coprocessor (tasks P1.4-P1.8, decision AD2).
 *
 * One function per RTL unit (architecture_spec.md principle P5):
 *   xt_frontend      xtrig_frontend   special values, small-argument rule
 *   xt_rr            xtrig_rr         Payne-Hanek range reduction (quarter turns)
 *   xt_cordic_*      cordic_engine    exponent-scaled rotation and vectoring
 *   xt_poly_*        poly_engine      segmented polynomial, Estrin evaluation
 *   xt_fx_*          fx_divsqrt, mul  fixed-point divide, square root, multiply
 *   xt_reconstruct   xtrig_backend    quadrant/octant reconstruction
 *   xt_round         xtrig_backend    rounding to binary32 with flags (fp_round)
 * and xt_compute / xt_eval compose them as xtrig_top does.
 *
 * Values between units are xt_val_t: (-1)^sign * man * 2^exp, exactly. The
 * value handed to xt_round is the internal approximation z of ISA spec 4.2.1.
 */
#ifndef XTRIG_MODEL_H
#define XTRIG_MODEL_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Operations: funct7 encodings (ISA spec 2). */
enum { XT_SIN = 0, XT_COS = 1, XT_TAN = 2, XT_ATAN = 4, XT_ATAN2 = 5, XT_ASIN = 6, XT_ACOS = 7 };
/* Rounding modes: rm encodings. */
enum { XT_RNE = 0, XT_RTZ = 1, XT_RDN = 2, XT_RUP = 3, XT_RMM = 4 };
/* fflags bits. */
enum { XT_NX = 1, XT_UF = 2, XT_OF = 4, XT_DZ = 8, XT_NV = 16 };
/* Engines. */
enum { XT_ENGINE_CORDIC = 0, XT_ENGINE_POLY = 1 };

typedef struct {
    int sign;       /* 0 or 1 */
    uint64_t man;   /* magnitude mantissa; 0 means zero */
    int exp;        /* value = man * 2^exp */
} xt_val_t;

typedef struct {
    int engine;     /* XT_ENGINE_CORDIC or XT_ENGINE_POLY */
    int cordic_w;   /* fraction bits of the CORDIC X, Y, Z registers */
    int cordic_n;   /* CORDIC iterations in rotation mode (sin, cos, tan) */
    int cordic_nv;  /* CORDIC iterations in vectoring mode (atan, atan2, asin, acos) */
    int fx_w;       /* mantissa bits of the divide, square-root and multiply helpers */
    int poly_w;     /* fraction bits of the polynomial datapath */
} xt_cfg_t;

/* The configuration chosen in P1.5/P1.8 (doc/cordic_model.md, doc/poly_model.md). */
xt_cfg_t xt_default_cfg(int engine);

/* Result of xt_compute: either final (NaN, exact) or a value z to round. */
enum { XT_FINAL = 0, XT_ROUND = 1 };
typedef struct {
    int kind;
    uint32_t bits, flags;  /* XT_FINAL */
    xt_val_t z;            /* XT_ROUND */
    int path;              /* which datapath produced it (XT_PATH_*), for coverage and reports */
} xt_z_t;
enum { XT_PATH_SPECIAL = 0, XT_PATH_SMALL = 1, XT_PATH_CONST = 2, XT_PATH_ENGINE = 3 };

/* ---- Units ---------------------------------------------------------------------- */

/* Front end: resolves ISA spec 4.3-4.6 cases. Returns 1 if it produced the result. */
int xt_frontend(int op, uint32_t a, uint32_t b, xt_z_t *out);

/* Range reduction of |x| (x normal, |x| >= 2^-12): x = (n + f) * pi/2, |f| <= 1/2.
 * f is returned normalised (man in [2^63, 2^64)) with its sign. n is mod 4. */
void xt_rr(uint32_t a_abs, int *n, xt_val_t *f);

/* CORDIC rotation: sin and cos of theta = f * pi/2 (quarter turns), 0 < f <= 1/2. */
void xt_cordic_rotate(const xt_cfg_t *c, const xt_val_t *f, xt_val_t *sin_o, xt_val_t *cos_o);
/* CORDIC vectoring: theta = atan(y/x) in radians, 0 < y <= x, both normalised. */
void xt_cordic_vector(const xt_cfg_t *c, const xt_val_t *y, const xt_val_t *x, xt_val_t *theta);

/* Polynomial engine: sin and cos of f * pi/2 (0 < f <= 1/2); atan(t) for 0 < t <= 1. */
void xt_poly_sincos(const xt_cfg_t *c, const xt_val_t *f, xt_val_t *sin_o, xt_val_t *cos_o);
void xt_poly_atan(const xt_cfg_t *c, const xt_val_t *t, xt_val_t *theta);

/* Fixed-point helpers on normalised mantissas, fx_w bits, results truncated. */
void xt_fx_div(const xt_cfg_t *c, const xt_val_t *a, const xt_val_t *b, xt_val_t *q);
void xt_fx_sqrt(const xt_cfg_t *c, const xt_val_t *a, xt_val_t *r);
void xt_fx_one_minus_sq(const xt_cfg_t *c, uint32_t a_abs, xt_val_t *p);  /* (1-|x|)(1+|x|) */

/* atan2 reconstruction: theta = atan(min/max) in [0, pi/4] -> atan2 result. */
void xt_reconstruct(const xt_val_t *theta, int swapped, int x_neg, int y_neg, xt_val_t *z);

/* Round z to binary32 (fp_round): bits and {NX, UF, OF}, tininess after rounding. */
void xt_round(const xt_val_t *z, int rm, uint32_t *bits, uint32_t *flags);

/* ---- Top level ------------------------------------------------------------------- */

void xt_compute(const xt_cfg_t *c, int op, uint32_t a, uint32_t b, xt_z_t *out);
void xt_eval(const xt_cfg_t *c, int op, uint32_t a, uint32_t b, int rm, uint32_t *bits, uint32_t *flags);

/* Normalise v so that man is in [2^63, 2^64) (no change for zero). */
void xt_normalise(xt_val_t *v);

#ifdef __cplusplus
}
#endif
#endif
