/* Front end, back end and top-level composition of the Xtrig model.
 * See xtrig_model.h for the unit list and doc/cordic_model.md for the datapath. */
#include "xtrig_model.h"
#include "xtrig_tables.h"

#define SIGN_MASK 0x80000000u
#define ABS(a) ((a) & 0x7FFFFFFFu)
#define POS_INF 0x7F800000u
#define CANON_NAN 0x7FC00000u
#define ONE 0x3F800000u
#define SMALL_T 0x39800000u /* 2^-12: small-argument threshold T_f (doc/cordic_model.md) */

typedef unsigned __int128 u128;

xt_cfg_t xt_default_cfg(int engine) {
    xt_cfg_t c = {engine, 36, 30, 32, 36, 36};
    return c;
}

void xt_normalise(xt_val_t *v) {
    if (v->man == 0) return;
    int lz = __builtin_clzll(v->man);
    v->man <<= lz;
    v->exp -= lz;
}

static int is_nan(uint32_t a) { return ABS(a) > POS_INF; }
static int is_snan(uint32_t a) { return is_nan(a) && !(a & 0x00400000u); }
static int is_inf(uint32_t a) { return ABS(a) == POS_INF; }
static int is_zero(uint32_t a) { return ABS(a) == 0; }

/* Exact value of a finite non-zero binary32 as a normalised xt_val_t. */
static xt_val_t unpack(uint32_t a) {
    xt_val_t v;
    uint32_t e = (a >> 23) & 0xFF, frac = a & 0x7FFFFF;
    v.sign = (int)(a >> 31);
    if (e == 0) { v.man = frac; v.exp = -149; }
    else { v.man = frac | 0x800000u; v.exp = (int)e - 150; }
    xt_normalise(&v);
    return v;
}

static void set_final(xt_z_t *o, uint32_t bits, uint32_t flags) {
    o->kind = XT_FINAL; o->bits = bits; o->flags = flags; o->path = XT_PATH_SPECIAL;
}

/* A constant with 62 fraction bits as the value to round (always inexact). */
static void set_const(xt_z_t *o, uint64_t c62, int neg) {
    o->kind = XT_ROUND; o->path = XT_PATH_CONST;
    o->z.sign = neg; o->z.man = c62; o->z.exp = -62;
}

/* Small-argument rule (ISA spec 4.6): z = x -/+ a tiny amount, below every rounding boundary
 * between x and its neighbours, so rounding z gives the correctly rounded f(x). */
static void set_small(xt_z_t *o, uint32_t a, int towards_zero) {
    xt_val_t x = unpack(a);
    o->kind = XT_ROUND; o->path = XT_PATH_SMALL;
    o->z.sign = x.sign;
    o->z.man = towards_zero ? x.man - 1 : x.man + 1;  /* x.man has 40 trailing zero bits at least */
    o->z.exp = x.exp;
}

/* atan2 small-ratio rule (ISA spec 4.6): if y/x is exactly a binary32 value q,
 * store its bit pattern in *q and return 1. Operands are finite and non-zero.
 * In hardware this is fx_divsqrt's quotient with a zero remainder: the 24-bit
 * mantissas give a quotient of at most 25 significant bits, which the F-bit
 * divider resolves exactly. */
static int exact_ratio(uint32_t ya, uint32_t xa, uint32_t *q) {
    xt_val_t y = unpack(ya), x = unpack(xa);
    uint64_t my = y.man >> 40, mx = x.man >> 40;      /* 24-bit integer mantissas */
    int k = (y.exp + 40) - (x.exp + 40) - 24;         /* y/x = (my * 2^24 / mx) * 2^k */
    uint64_t n = my << 24;
    if (n % mx) return 0;                             /* not dyadic: never representable */
    uint64_t m = n / mx;                              /* < 2^25 */
    int tz = __builtin_ctzll(m);
    m >>= tz; k += tz;                                /* m odd, at most 24 bits */
    int msb = 63 - __builtin_clzll(m), e = msb + k;   /* y/x in [2^e, 2^(e+1)) */
    uint32_t bits;
    if (e >= -126) {
        if (e > 127) return 0;
        bits = ((uint32_t)(e + 127) << 23) | ((uint32_t)(m << (23 - msb)) & 0x7FFFFFu);
    } else {
        if (k < -149) return 0;                       /* below the subnormal quantum */
        bits = (uint32_t)(m << (k + 149));
    }
    *q = bits | ((ya ^ xa) & SIGN_MASK);
    return 1;
}

int xt_frontend(int op, uint32_t a, uint32_t b, xt_z_t *o) {
    int neg = (int)(a >> 31);
    if (op == XT_ATAN2) {
        uint32_t y = a, x = b;
        int yn = (int)(y >> 31), xn = (int)(x >> 31);
        if (is_nan(y) || is_nan(x)) { set_final(o, CANON_NAN, (is_snan(y) || is_snan(x)) ? XT_NV : 0); return 1; }
        if (is_inf(y)) {
            if (is_inf(x)) set_const(o, xn ? XT_3PI_4 : XT_PI_4, yn);
            else set_const(o, XT_PI_2, yn);
            return 1;
        }
        if (is_zero(y)) {
            if (xn) set_const(o, XT_PI, yn);
            else set_final(o, y & SIGN_MASK, 0);
            return 1;
        }
        if (is_zero(x)) { set_const(o, XT_PI_2, yn); return 1; }
        if (is_inf(x)) {
            if (xn) set_const(o, XT_PI, yn);
            else set_final(o, y & SIGN_MASK, 0);
            return 1;
        }
        return 0;
    }
    if (is_nan(a)) { set_final(o, CANON_NAN, is_snan(a) ? XT_NV : 0); return 1; }
    switch (op) {
    case XT_SIN: case XT_COS: case XT_TAN:
        if (is_inf(a)) { set_final(o, CANON_NAN, XT_NV); return 1; }
        if (is_zero(a)) { set_final(o, op == XT_COS ? ONE : a, 0); return 1; }
        if (ABS(a) < SMALL_T) {
            if (op == XT_COS) {  /* cos x = 1 - x^2/2 + ...: just below 1 */
                o->kind = XT_ROUND; o->path = XT_PATH_SMALL;
                o->z.sign = 0; o->z.man = (UINT64_C(1) << 62) - 1; o->z.exp = -62;
            } else {
                set_small(o, a, op == XT_SIN);
            }
            return 1;
        }
        return 0;
    case XT_ATAN:
        if (is_zero(a)) { set_final(o, a, 0); return 1; }
        if (is_inf(a)) { set_const(o, XT_PI_2, neg); return 1; }
        if (ABS(a) < SMALL_T) { set_small(o, a, 1); return 1; }
        return 0;
    case XT_ASIN: case XT_ACOS:
        if (ABS(a) > ONE) { set_final(o, CANON_NAN, XT_NV); return 1; }
        if (op == XT_ASIN) {
            if (is_zero(a)) { set_final(o, a, 0); return 1; }
            if (ABS(a) == ONE) { set_const(o, XT_PI_2, neg); return 1; }
            if (ABS(a) < SMALL_T) { set_small(o, a, 0); return 1; }
        } else {
            if (a == ONE) { set_final(o, 0, 0); return 1; }
            if (a == (ONE | SIGN_MASK)) { set_const(o, XT_PI, 0); return 1; }
            if (is_zero(a)) { set_const(o, XT_PI_2, 0); return 1; }
        }
        return 0;
    default:
        set_final(o, CANON_NAN, XT_NV);  /* unreachable: the core never issues reserved ops */
        return 1;
    }
}

/* ---- Back end -------------------------------------------------------------------- */

/* Round m * 2^exp (m > 0, m < 2^65) to a multiple q of 2^qexp, qexp > exp. */
static uint64_t round_mag(u128 m, int exp, int qexp, int rm, int sign, int *inexact) {
    int sh = qexp - exp;
    u128 q, rem, half;
    if (sh >= 128) { q = 0; rem = m; half = 0; }      /* rem < half of the quantum */
    else {
        q = m >> sh;
        rem = m & (((u128)1 << sh) - 1);
        half = (u128)1 << (sh - 1);
    }
    *inexact = rem != 0;
    if (!rem) return (uint64_t)q;
    int up;
    int gt = sh < 128 && rem > half, eq = sh < 128 && rem == half;
    switch (rm) {
    case XT_RNE: up = gt || (eq && (q & 1)); break;
    case XT_RMM: up = gt || eq; break;
    case XT_RTZ: up = 0; break;
    case XT_RDN: up = sign; break;
    default: up = !sign; break;
    }
    return (uint64_t)q + (uint64_t)up;
}

/* fp_round. z is the engine's approximation of a result that is never exactly
 * representable (ISA spec 4.4), so the rounder sees it with a sticky 1 appended
 * below its last bit: the rounded value is never "exact", NX is always raised,
 * and an exact RNE/RMM tie cannot occur. */
void xt_round(const xt_val_t *zin, int rm, uint32_t *bits, uint32_t *flags) {
    xt_val_t z = *zin;
    uint32_t s = (uint32_t)z.sign << 31;
    if (z.man == 0) { *bits = s; *flags = 0; return; }   /* not produced by any datapath */
    xt_normalise(&z);
    u128 m = ((u128)z.man << 1) | 1;          /* sticky */
    int mexp = z.exp - 1;
    int e = z.exp + 63;                       /* floor(log2|z|) */
    int qexp = (e < -126 ? -126 : e) - 23;
    int inexact;
    uint64_t q = round_mag(m, mexp, qexp, rm, z.sign, &inexact);
    uint32_t f = XT_NX;
    if (e < -126) {
        int inex_u;
        uint64_t qu = round_mag(m, mexp, e - 23, rm, z.sign, &inex_u);
        /* tiny iff qu * 2^(e-23) < 2^-126, i.e. qu < 2^(-103-e) */
        int lim = -103 - e;
        if (lim >= 64 || qu < (UINT64_C(1) << lim)) f |= XT_UF;
    }
    if (q >= (UINT64_C(1) << 24)) { q >>= 1; qexp += 1; }  /* carry into the next binade */
    if (q != 0 && qexp + 23 > 127) {                      /* overflow */
        int to_inf = rm == XT_RNE || rm == XT_RMM || (rm == XT_RUP && !z.sign) || (rm == XT_RDN && z.sign);
        *bits = s | (to_inf ? POS_INF : 0x7F7FFFFFu);
        *flags = f | XT_OF;
        return;
    }
    if (q < (UINT64_C(1) << 23)) { *bits = s | (uint32_t)q; *flags = f; return; }  /* subnormal or zero */
    *bits = s | ((uint32_t)(qexp + 150) << 23) | ((uint32_t)q & 0x7FFFFFu);
    *flags = f;
}

/* atan2 reconstruction (xtrig_backend). theta = atan(min/max) in [0, pi/4], normalised.
 * Unless the result is theta itself, it is formed in fixed point with 62 fraction bits. */
void xt_reconstruct(const xt_val_t *theta, int swapped, int x_neg, int y_neg, xt_val_t *z) {
    if (!swapped && !x_neg) { *z = *theta; z->sign = y_neg; return; }
    /* theta as a 62-fraction-bit fixed-point value (truncated); theta < 1 */
    int sh = -theta->exp - 62;  /* theta = man * 2^exp = (man >> sh) * 2^-62 */
    uint64_t t = sh >= 64 ? 0 : sh >= 0 ? (theta->man >> sh) : (theta->man << -sh);  /* theta < 1: no overflow */
    uint64_t phi = swapped ? XT_PI_2 - t : t;  /* first-quadrant angle */
    uint64_t r = x_neg ? XT_PI - phi : phi;
    z->sign = y_neg; z->man = r; z->exp = -62;
}

/* ---- Top level --------------------------------------------------------------------- */

static void negate(xt_val_t *v) { v->sign ^= 1; }

/* atan(min/max) for positive y, x, with the octant fold; returns theta and whether swapped. */
static void atan_core(const xt_cfg_t *c, xt_val_t y, xt_val_t x, xt_val_t *theta, int *swapped) {
    y.sign = x.sign = 0;
    xt_normalise(&y);
    xt_normalise(&x);
    int sw = (y.exp > x.exp) || (y.exp == x.exp && y.man > x.man);
    xt_val_t num = sw ? x : y, den = sw ? y : x;
    *swapped = sw;
    if (c->engine == XT_ENGINE_CORDIC) {
        xt_cordic_vector(c, &num, &den, theta);
    } else {
        xt_val_t t;
        xt_fx_div(c, &num, &den, &t);
        xt_poly_atan(c, &t, theta);
    }
}

static void sincos_engine(const xt_cfg_t *c, const xt_val_t *f, xt_val_t *s, xt_val_t *co) {
    xt_val_t fa = *f;
    fa.sign = 0;
    if (c->engine == XT_ENGINE_CORDIC) xt_cordic_rotate(c, &fa, s, co);
    else xt_poly_sincos(c, &fa, s, co);
    s->sign = f->sign;
    co->sign = 0;
}

void xt_compute(const xt_cfg_t *c, int op, uint32_t a, uint32_t b, xt_z_t *o) {
    if (xt_frontend(op, a, b, o)) return;
    o->kind = XT_ROUND;
    o->path = XT_PATH_ENGINE;
    int neg = (int)(a >> 31);

    if (op == XT_SIN || op == XT_COS || op == XT_TAN) {
        int n;
        xt_val_t f, s, co;
        xt_rr(ABS(a), &n, &f);
        sincos_engine(c, &f, &s, &co);
        if (op == XT_TAN) {
            if (n & 1) { xt_fx_div(c, &co, &s, &o->z); negate(&o->z); }
            else xt_fx_div(c, &s, &co, &o->z);
            if (neg) negate(&o->z);
        } else {
            int k = (n + (op == XT_COS)) & 3;   /* cos x = sin(x + pi/2) */
            o->z = (k & 1) ? co : s;
            if (k & 2) negate(&o->z);
            if (op == XT_SIN && neg) negate(&o->z);
        }
        return;
    }

    xt_val_t y, x, theta;
    int sw, x_neg, y_neg;
    if (op == XT_ATAN) {
        y = unpack(a); x = (xt_val_t){0, UINT64_C(1) << 63, -63};
        x_neg = 0; y_neg = neg;
    } else if (op == XT_ATAN2) {
        uint32_t q;
        if (!(b >> 31) && exact_ratio(a, b, &q) && ABS(q) < SMALL_T) {
            set_small(o, q, 1);   /* atan2 = q - q^3/3 + ...: just below q in magnitude */
            return;
        }
        y = unpack(a); x = unpack(b);
        y_neg = (int)(a >> 31); x_neg = (int)(b >> 31);
    } else {  /* asin, acos: s = sqrt((1-|x|)(1+|x|)) */
        xt_val_t p, s;
        xt_fx_one_minus_sq(c, ABS(a), &p);
        xt_fx_sqrt(c, &p, &s);
        xt_val_t xa = unpack(a);
        if (op == XT_ASIN) { y = xa; x = s; x_neg = 0; y_neg = neg; }
        else { y = s; x = xa; x_neg = neg; y_neg = 0; }
    }
    atan_core(c, y, x, &theta, &sw);
    xt_reconstruct(&theta, sw, x_neg, y_neg, &o->z);
}

void xt_eval(const xt_cfg_t *c, int op, uint32_t a, uint32_t b, int rm, uint32_t *bits, uint32_t *flags) {
    xt_z_t o;
    xt_compute(c, op, a, b, &o);
    if (o.kind == XT_FINAL) { *bits = o.bits; *flags = o.flags; return; }
    xt_round(&o.z, rm, bits, flags);
}
