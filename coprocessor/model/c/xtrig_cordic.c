/* CORDIC engine cordic_engine (task P1.5, doc/cordic_model.md).
 *
 * Exponent-scaled CORDIC. For an angle (rotation) or ratio (vectoring) of
 * size about 2^-k, the iterations start at i0 = max(k-1, 0) instead of 0, and
 * the small quantities are held scaled by 2^s (s = k):
 *     Y = y * 2^s,   Z = z * 2^s,   X = x (unscaled).
 * The iteration i is then
 *     X' = X -/+ (Y >> (i + s))
 *     Y' = Y +/- (X << (s - i))       (s - i is 1, 0, -1, ...; a negative value is a right shift)
 *     Z' = Z -/+ (A_i << (s - i))     (A_i = alpha_i * 2^i, from the ROM)
 * so every result keeps cordic_w bits of *relative* precision however small it
 * is, with the same iteration count cordic_n for every input. No Taylor
 * fallback is needed for small reduced arguments or tiny atan2 ratios.
 *
 * Registers are two's complement with cordic_w fraction bits; every right
 * shift is arithmetic (floor), and a shift by 63 or more gives 0 or -1.
 * Rotation works in quarter turns (A_i = atan(2^-i) * 2/pi * 2^i), vectoring
 * in radians (A_i = atan(2^-i) * 2^i).
 */
#include "xtrig_model.h"
#include "xtrig_tables.h"

static int64_t asr(int64_t v, int n) {
    if (n >= 63) return v < 0 ? -1 : 0;
    return v >> n;  /* arithmetic on every supported compiler */
}

/* v * 2^n for n >= -inf (left shift by n > 0, arithmetic right shift by -n otherwise) */
static int64_t sh(int64_t v, int n) { return n > 0 ? (int64_t)((uint64_t)v << n) : asr(v, -n); }

static int64_t table(const uint64_t *t, int i, int w) {
    if (i >= XT_CORDIC_TABLE_LEN) i = XT_CORDIC_TABLE_LEN - 1;  /* constant from here on */
    return (int64_t)(t[i] >> (XT_TABLE_FRAC_BITS - w));
}

static void to_val(int64_t v, int exp, xt_val_t *out) {
    out->sign = v < 0;
    out->man = (uint64_t)(v < 0 ? -v : v);
    out->exp = exp;
}

void xt_cordic_rotate(const xt_cfg_t *c, const xt_val_t *f, xt_val_t *sin_o, xt_val_t *cos_o) {
    const int w = c->cordic_w, n = c->cordic_n;
    xt_val_t fn = *f;
    xt_normalise(&fn);
    int k = -(fn.exp + 63);            /* f in [2^-k, 2^(1-k)), k >= 1 */
    int s = k, i0 = k > 1 ? k - 1 : 0;
    int64_t X = table(CORDIC_INV_K, i0, w);
    int64_t Y = 0;
    int64_t Z = (int64_t)(fn.man >> (63 - w));  /* f * 2^k in [1, 2) */
    for (int it = 0; it < n; it++) {
        int i = i0 + it;
        int64_t xs = sh(X, s - i), ys = asr(Y, i + s), as = sh(table(CORDIC_ROT_A, i, w), s - i);
        if (Z >= 0) { X -= ys; Y += xs; Z -= as; }
        else        { X += ys; Y -= xs; Z += as; }
    }
    to_val(Y, -w - s, sin_o);   /* sin(theta) = Y * 2^-s */
    to_val(X, -w, cos_o);
}

void xt_cordic_vector(const xt_cfg_t *c, const xt_val_t *y, const xt_val_t *x, xt_val_t *theta) {
    const int w = c->cordic_w, n = c->cordic_nv;
    xt_val_t yn = *y, xn = *x;
    xt_normalise(&yn);
    xt_normalise(&xn);
    int k = xn.exp - yn.exp;           /* y/x in (2^(-k-1), 2^(1-k)) */
    int s = k, i0 = k > 1 ? k - 1 : 0;
    int64_t X = (int64_t)(xn.man >> (63 - w));  /* x * 2^-Ex in [1, 2) */
    int64_t Y = (int64_t)(yn.man >> (63 - w));  /* y * 2^-Ex * 2^s in [1, 2) */
    int64_t Z = 0;
    for (int it = 0; it < n; it++) {
        int i = i0 + it;
        int64_t xs = sh(X, s - i), ys = asr(Y, i + s), bs = sh(table(CORDIC_VEC_A, i, w), s - i);
        if (Y >= 0) { X += ys; Y -= xs; Z += bs; }
        else        { X -= ys; Y += xs; Z -= bs; }
    }
    to_val(Z, -w - s, theta);   /* theta = Z * 2^-s radians */
}
