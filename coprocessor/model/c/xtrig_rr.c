/* Range reduction unit xtrig_rr (task P1.4, doc/range_reduction.md).
 *
 * |x| = (n + f) * pi/2 with n the nearest integer to |x| * 2/pi, |f| <= 1/2.
 * The result is in quarter turns, so neither engine needs a multiply by pi/2.
 *
 *   fast path, |x| < pi/4:  f = m * (2/pi to 64 bits) * 2^(q-64), n = 0
 *                            (two 32-bit words of 2/pi, two multiply steps)
 *   Payne-Hanek, otherwise:  the 96-bit window of 2/pi starting at weight 2^-(q-1)
 *                            (three 32-bit words from a ROM indexed by the exponent);
 *                            p = m * window has 94 fraction bits: n = p[95:94] rounded
 *                            to nearest, f = the signed fraction.
 * x = m * 2^q with m the 24-bit significand. The RTL multiplies one 32-bit word per
 * cycle and accumulates; the full product here is the same integer.
 */
#include "xtrig_model.h"
#include "xtrig_tables.h"

typedef unsigned __int128 u128;

#define PH_WINDOW_BITS 96
#define PH_FRAC_BITS (PH_WINDOW_BITS - 2)
#define PI_4_UP 0x3F490FDBu /* the binary32 value just above pi/4 */

/* 32 bits of 2/pi starting at bit `start` (bit 1 is the first after the binary point,
 * bits at start <= 0 are zero), MSB first. Word-level, as the ROM delivers it. */
#define PAD_WORDS 4
static uint32_t bits32_2pi(int start) {
    int p = start - 1 + 32 * PAD_WORDS;              /* 0-based index into the padded table */
    int w = p / 32, off = p % 32;
    uint32_t w0 = w < PAD_WORDS ? 0 : TWO_OVER_PI[w - PAD_WORDS];
    uint32_t w1 = w + 1 < PAD_WORDS ? 0 : TWO_OVER_PI[w + 1 - PAD_WORDS];
    uint64_t pair = ((uint64_t)w0 << 32) | w1;
    return (uint32_t)((pair << off) >> 32);
}

/* `words` x 32 bits of 2/pi starting at bit `start`, as an integer. */
static u128 window_2pi(int start, int words) {
    u128 w = 0;
    for (int j = 0; j < words; j++) w = (w << 32) | bits32_2pi(start + 32 * j);
    return w;
}

/* Normalise a 128-bit magnitude into a 64-bit mantissa (truncating) with exponent. */
static void from_u128(u128 v, int exp, int sign, xt_val_t *out) {
    out->sign = sign;
    if (v == 0) { out->man = 0; out->exp = 0; return; }
    uint64_t top = (uint64_t)(v >> 64);
    int hi = top ? 127 - __builtin_clzll(top) : 63 - __builtin_clzll((uint64_t)v);
    if (hi > 63) { out->man = (uint64_t)(v >> (hi - 63)); out->exp = exp + hi - 63; }
    else { out->man = (uint64_t)v << (63 - hi); out->exp = exp - (63 - hi); }
}

void xt_rr(uint32_t a_abs, int *n, xt_val_t *f) {
    int e = (int)(a_abs >> 23) - 127;
    uint64_t m = (a_abs & 0x7FFFFFu) | 0x800000u;
    int q = e - 23;
    if (a_abs < PI_4_UP) {
        u128 p = (u128)m * (uint64_t)window_2pi(1, 2);
        *n = 0;
        from_u128(p, q - 64, 0, f);
        return;
    }
    u128 p = (u128)m * window_2pi(q - 1, PH_WINDOW_BITS / 32);   /* < 2^120 */
    u128 frac_mask = ((u128)1 << PH_FRAC_BITS) - 1;
    int nn = (int)((p >> PH_FRAC_BITS) & 3);
    u128 frac = p & frac_mask;
    int sign = 0;
    if ((frac >> (PH_FRAC_BITS - 1)) & 1) {  /* fraction >= 1/2: round n up, f = frac - 1 */
        nn = (nn + 1) & 3;
        frac = ((u128)1 << PH_FRAC_BITS) - frac;
        sign = 1;
    }
    *n = nn;
    from_u128(frac, -PH_FRAC_BITS, sign, f);
}
