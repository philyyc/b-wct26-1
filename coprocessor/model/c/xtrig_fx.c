/* Fixed-point helpers shared by both engines: fx_divsqrt and the multiply for
 * (1-x)(1+x) (tasks P1.6, P1.7). Inputs are truncated to fx_w significant bits,
 * results are truncated (floor), as a radix-2 digit recurrence produces them. */
#include "xtrig_model.h"

typedef unsigned __int128 u128;

/* Top w bits of a normalised mantissa (truncated). */
static uint64_t top_bits(uint64_t man, int w) { return man >> (64 - w); }

static void from_u128(u128 v, int exp, int sign, xt_val_t *out) {
    out->sign = sign;
    if (v == 0) { out->man = 0; out->exp = 0; return; }
    uint64_t hi = (uint64_t)(v >> 64);
    int top = hi ? 127 - __builtin_clzll(hi) : 63 - __builtin_clzll((uint64_t)v);
    if (top > 63) { out->man = (uint64_t)(v >> (top - 63)); out->exp = exp + top - 63; }
    else { out->man = (uint64_t)v << (63 - top); out->exp = exp - (63 - top); }
}

void xt_fx_div(const xt_cfg_t *c, const xt_val_t *a, const xt_val_t *b, xt_val_t *q) {
    int w = c->fx_w;
    xt_val_t an = *a, bn = *b;
    xt_normalise(&an);
    xt_normalise(&bn);
    uint64_t A = top_bits(an.man, w), B = top_bits(bn.man, w);
    u128 Q = ((u128)A << w) / B;     /* w or w+1 bits */
    /* a/b = (A * 2^(an.exp+64-w)) / (B * 2^(bn.exp+64-w)) = (Q * 2^-w) * 2^(an.exp-bn.exp) */
    from_u128(Q, an.exp - bn.exp - w, a->sign ^ b->sign, q);
}

static uint64_t isqrt128(u128 v) {
    /* floor(sqrt(v)) by the bit-by-bit method (as the hardware recurrence). */
    u128 res = 0, bit = (u128)1 << 126;
    while (bit > v) bit >>= 2;
    while (bit) {
        if (v >= res + bit) { v -= res + bit; res = (res >> 1) + bit; }
        else res >>= 1;
        bit >>= 2;
    }
    return (uint64_t)res;
}

void xt_fx_sqrt(const xt_cfg_t *c, const xt_val_t *a, xt_val_t *r) {
    int w = c->fx_w;
    xt_val_t an = *a;
    xt_normalise(&an);
    uint64_t A = top_bits(an.man, w);
    int e = an.exp + 64 - w;              /* a = A * 2^e */
    if ((e - w) & 1) { A <<= 1; e -= 1; } /* make (e - w) even */
    uint64_t R = isqrt128((u128)A << w);  /* sqrt(a) = R * 2^((e - w) / 2) */
    from_u128(R, (e - w) / 2, 0, r);
}

void xt_fx_one_minus_sq(const xt_cfg_t *c, uint32_t a_abs, xt_val_t *p) {
    int w = c->fx_w;
    /* |x| < 1 as a fixed-point value with 62 fraction bits (exact unless |x| < 2^-38) */
    uint32_t ef = (a_abs >> 23) & 0xFF;
    uint64_t m = ef ? ((a_abs & 0x7FFFFFu) | 0x800000u) : (a_abs & 0x7FFFFFu);
    int q = ef ? (int)ef - 150 : -149;
    int sh = q + 62;
    uint64_t x62 = sh >= 0 ? (m << sh) : (-sh >= 64 ? 0 : m >> -sh);
    xt_val_t u = {0, (UINT64_C(1) << 62) - x62, -62}, v = {0, (UINT64_C(1) << 62) + x62, -62};
    xt_normalise(&u);
    xt_normalise(&v);
    u128 P = (u128)top_bits(u.man, w) * top_bits(v.man, w);
    from_u128(P, u.exp + v.exp + 2 * (64 - w), 0, p);
    /* the multiplier output is kept to w bits */
    p->man = top_bits(p->man, w) << (64 - w);
}
