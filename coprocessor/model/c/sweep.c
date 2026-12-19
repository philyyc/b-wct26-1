/* Accuracy sweeps of the C model against MPFR (tasks P1.5, P1.8, P1.9).
 *
 * For each input the oracle computes v = f(x) with MPFR (correctly rounded to
 * 64 bits, recomputed at 320 bits when that is too close to a binary32
 * rounding boundary), and from it the correctly rounded binary32 result in all
 * five modes. The oracle shares no code with the model: special values come
 * from MPFR itself (NaN for invalid, exact results with ternary 0), and
 * rounding to binary32 is done with MPFR at the right precision.
 *
 * Each model configuration is checked against ISA spec 4:
 *   NaN / exact results           bits and flags equal the oracle
 *   small-argument and constants  correctly rounded in every mode
 *   everything else               RNE/RMM faithful; directed: correct, E1 or E2;
 *                                 NX set, NV/DZ/OF clear, UF by the tininess rule
 * and its internal error eps = |z - v| / ulp(v) is measured (ISA spec 4.2.1).
 *
 * Usage:
 *   sweep OP [options]
 *     --range LO HI       all bit patterns LO..HI-1 (hex); default: all 2^32 (unary ops)
 *     --random N          N random inputs instead (atan2: random pairs; see --mix)
 *     --vectors FILE      inputs from a file: one hex pattern per line (atan2: two)
 *     --seed S            random seed
 *     --threads T         default 10
 *     --cfg E,W,N,NV,F,P  add a model configuration (E = cordic|poly): CORDIC width, rotation
 *                         and vectoring iterations, div/sqrt width, poly width; default: both defaults
 *     --fail-max K        failures to print per configuration (default 10)
 *     --mix M             atan2 random mix: 0 = uniform bit patterns, 1 = exponent-difference
 *                         biased, 2 = both (default)
 */
#define _GNU_SOURCE
#include <inttypes.h>
#include <math.h>
#include <mpfr.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "xtrig_model.h"

#define MAX_CFG 16
#define N_RM 5
static const char *RM_NAME[N_RM] = {"RNE", "RTZ", "RDN", "RUP", "RMM"};

enum { V_CORRECT, V_FAITHFUL, V_E1, V_E2, V_FAIL, N_V };
static const char *V_NAME[N_V] = {"correct", "faithful", "E1", "E2", "FAIL"};

/* ---- Oracle ----------------------------------------------------------------------- */

static int is_nan32(uint32_t a) { return (a & 0x7FFFFFFFu) > 0x7F800000u; }
static int is_snan32(uint32_t a) { return is_nan32(a) && !(a & 0x00400000u); }

static void set_f32(mpfr_t r, uint32_t a) {
    float f;
    memcpy(&f, &a, 4);
    mpfr_set_d(r, (double)f, MPFR_RNDN);  /* exact: r has >= 53 bits */
}

static int mpfr_op(int op, mpfr_t r, mpfr_t a, mpfr_t b) {
    switch (op) {
    case XT_SIN: return mpfr_sin(r, a, MPFR_RNDN);
    case XT_COS: return mpfr_cos(r, a, MPFR_RNDN);
    case XT_TAN: return mpfr_tan(r, a, MPFR_RNDN);
    case XT_ATAN: return mpfr_atan(r, a, MPFR_RNDN);
    case XT_ATAN2: return mpfr_atan2(r, a, b, MPFR_RNDN);
    case XT_ASIN: return mpfr_asin(r, a, MPFR_RNDN);
    default: return mpfr_acos(r, a, MPFR_RNDN);
    }
}

/* RMM uses RNDN: no exact tie occurs (transcendental values, and ambiguous cases are recomputed). */
static const mpfr_rnd_t RND[N_RM] = {MPFR_RNDN, MPFR_RNDZ, MPFR_RNDD, MPFR_RNDU, MPFR_RNDN};

typedef struct {
    mpfr_t a, b, v, v_hi, t, z, diff, lo, hi, u;
    mpfr_t r[64];  /* r[p]: precision p (1..24) scratch for rounding to the binary32 grid */
} scratch_t;

static void scratch_init(scratch_t *s) {
    mpfr_inits2(64, s->a, s->b, s->v, s->z, NULL);
    mpfr_init2(s->v_hi, 320);
    mpfr_init2(s->t, 64);
    mpfr_init2(s->lo, 66);
    mpfr_init2(s->hi, 66);
    mpfr_init2(s->u, 2);
    mpfr_init2(s->diff, 400);
    for (int p = 1; p <= 24; p++) mpfr_init2(s->r[p], p);
}

static uint32_t mpfr_to_bits(mpfr_t r) {
    float f = mpfr_get_flt(r, MPFR_RNDN);  /* exact: r is a binary32 value */
    uint32_t u;
    memcpy(&u, &f, 4);
    return u;
}

/* Correctly round v (non-zero, finite, |v| < 2^128) to binary32 in mode rm.
 * Returns 0 if v is too close to a rounding boundary for its precision (v64 case),
 * judged by `guard`: rounding v - ulp_v*guard and v + ulp_v*guard must agree. */
static uint32_t round32(scratch_t *s, mpfr_t v, int rm) {
    long e = mpfr_get_exp(v) - 1;          /* |v| in [2^e, 2^(e+1)) */
    int p = e >= -126 ? 24 : (int)(24 - (-126 - e));
    uint32_t sign = mpfr_signbit(v) ? 0x80000000u : 0;
    if (p <= 0) {  /* |v| < 2^-149: below the smallest subnormal */
        int half = (p == 0);  /* |v| in [2^-150, 2^-149): compare with 2^-150 */
        int above_half = half && mpfr_cmp_ui_2exp(v, 1, -150) * (sign ? -1 : 1) > 0;
        int eq_half = half && mpfr_cmp_ui_2exp(v, 1, -150) * (sign ? -1 : 1) == 0;
        int up;
        switch (rm) {
        case 0: up = above_half; break;
        case 4: up = above_half || eq_half; break;
        case 1: up = 0; break;
        case 2: up = sign != 0; break;
        default: up = sign == 0; break;
        }
        return sign | (uint32_t)up;
    }
    mpfr_set(s->r[p], v, RND[rm]);
    return mpfr_to_bits(s->r[p]);
}

/* Is the 64-bit v safely away from every binary32 rounding boundary? v64 is
 * within half an ulp (2^-64 relative) of the true value, so rounding v64 -/+ one
 * 64-bit ulp must give the same result in every mode. */
static int unambiguous(scratch_t *s, mpfr_t v) {
    mpfr_set_ui_2exp(s->u, 1, mpfr_get_exp(v) - 64, MPFR_RNDN);
    mpfr_sub(s->lo, v, s->u, MPFR_RNDN);   /* exact: 66-bit targets */
    mpfr_add(s->hi, v, s->u, MPFR_RNDN);
    for (int rm = 0; rm < N_RM; rm++)
        if (round32(s, s->lo, rm) != round32(s, s->hi, rm)) return 0;
    return 1;
}

typedef struct {
    int special;               /* 1: NaN or exact result */
    uint32_t bits, flags;      /* special */
    uint32_t cr[N_RM];         /* correctly rounded results */
    mpfr_ptr v;                /* the value (64 or 320 bits) */
} oracle_t;

static void oracle(scratch_t *s, int op, uint32_t a, uint32_t b, oracle_t *o) {
    o->special = 0;
    if (is_nan32(a) || (op == XT_ATAN2 && is_nan32(b))) {
        o->special = 1; o->bits = 0x7FC00000u;
        o->flags = (is_snan32(a) || (op == XT_ATAN2 && is_snan32(b))) ? XT_NV : 0;
        return;
    }
    set_f32(s->a, a);
    if (op == XT_ATAN2) set_f32(s->b, b);
    int tern = mpfr_op(op, s->v, s->a, s->b);
    if (mpfr_nan_p(s->v)) { o->special = 1; o->bits = 0x7FC00000u; o->flags = XT_NV; return; }
    if (tern == 0) { o->special = 1; o->bits = mpfr_to_bits(s->v); o->flags = 0; return; }
    o->v = s->v;
    if (!unambiguous(s, s->v)) {
        /* recompute exactly enough: 320 bits is far beyond the hardest binary32 cases */
        mpfr_t a2, b2;
        mpfr_init2(a2, 64); mpfr_init2(b2, 64);
        set_f32(a2, a);
        if (op == XT_ATAN2) set_f32(b2, b);
        mpfr_op(op, s->v_hi, a2, b2);
        mpfr_clears(a2, b2, NULL);
        o->v = s->v_hi;
    }
    for (int rm = 0; rm < N_RM; rm++) o->cr[rm] = round32(s, o->v, rm);
}

/* ---- Checks ----------------------------------------------------------------------- */

typedef struct {
    xt_cfg_t cfg;
    char name[64];
} config_t;

typedef struct {
    uint64_t count, special, small, constant, engine;
    uint64_t verdict[N_RM][N_V];
    double max_err[N_RM];       /* |res - v| / ulp(v) */
    double max_eps;             /* |z - v| / ulp(v) */
    uint32_t eps_arg_a, eps_arg_b;
    uint64_t eps_hist[16];      /* bucket j: eps in [2^-(j+1), 2^-j); 15: below 2^-15 */
    int n_fail_printed;
    char fails[10][200];
    uint64_t fail_total;
} stats_t;

static double ulp_ratio(scratch_t *s, mpfr_t x, mpfr_t v) {
    /* |x - v| / ulp(v), ulp(v) = 2^(max(e, -126) - 23) */
    long e = mpfr_get_exp(v) - 1;
    long ue = (e < -126 ? -126 : e) - 23;
    mpfr_sub(s->diff, x, v, MPFR_RNDN);
    mpfr_abs(s->diff, s->diff, MPFR_RNDN);
    mpfr_mul_2si(s->diff, s->diff, -ue, MPFR_RNDN);
    return mpfr_get_d(s->diff, MPFR_RNDU);
}

static void bits_to_mpfr(mpfr_t r, uint32_t bits) { set_f32(r, bits); }

static uint32_t step_dir(uint32_t c, int rm) {
    /* one binary32 value further in the mode's rounding direction */
    int neg = (int)(c >> 31);
    int towards_plus = rm == 3 || (rm == 1 && neg);  /* RUP, or RTZ on negatives */
    uint32_t mag = c & 0x7FFFFFFFu;
    if (towards_plus) return neg ? (mag == 0 ? 0x00000001u : c - 1) : c + 1;
    return neg ? c + 1 : (mag == 0 ? 0x80000001u : c - 1);
}

static void record_fail(stats_t *st, int fail_max, const char *msg, int op, uint32_t a, uint32_t b, int rm, uint32_t res, uint32_t fl) {
    st->fail_total++;
    if (st->n_fail_printed < fail_max && st->n_fail_printed < 10) {
        snprintf(st->fails[st->n_fail_printed++], 200, "op %d a=0x%08" PRIX32 " b=0x%08" PRIX32 " rm=%s res=0x%08" PRIX32 " fl=%u: %s",
                 op, a, b, rm >= 0 ? RM_NAME[rm] : "-", res, fl, msg);
    }
}

static void check_one(scratch_t *s, const config_t *cf, stats_t *st, int op, uint32_t a, uint32_t b, const oracle_t *o, int fail_max) {
    xt_z_t m;
    xt_compute(&cf->cfg, op, a, b, &m);
    st->count++;
    if (o->special) {
        st->special++;
        if (m.kind != XT_FINAL || m.bits != o->bits || m.flags != o->flags)
            record_fail(st, fail_max, "special result differs", op, a, b, -1, m.kind == XT_FINAL ? m.bits : 0, m.flags);
        return;
    }
    if (m.kind == XT_FINAL) { record_fail(st, fail_max, "model gave a final result for an inexact case", op, a, b, -1, m.bits, m.flags); return; }
    int cr_required = m.path == XT_PATH_SMALL || m.path == XT_PATH_CONST;
    if (m.path == XT_PATH_SMALL) st->small++;
    else if (m.path == XT_PATH_CONST) st->constant++;
    else st->engine++;

    /* eps: engine results only (small-argument and constant results are checked for
     * correct rounding instead; their z is exact by construction up to a sticky) */
    if (cr_required) goto modes;
    mpfr_set_uj_2exp(s->z, m.z.man, m.z.exp, MPFR_RNDN);  /* exact */
    if (m.z.sign) mpfr_neg(s->z, s->z, MPFR_RNDN);
    double eps;
    eps = ulp_ratio(s, s->z, o->v);
    if (eps > st->max_eps) { st->max_eps = eps; st->eps_arg_a = a; st->eps_arg_b = b; }
    int bucket = eps <= 0 ? 15 : (int)floor(-log2(eps));
    if (bucket < 0) bucket = 0;
    if (bucket > 15) bucket = 15;
    st->eps_hist[bucket]++;
modes:

    for (int rm = 0; rm < N_RM; rm++) {
        uint32_t res, fl;
        xt_round(&m.z, rm, &res, &fl);
        uint32_t cr = o->cr[rm];
        /* flags */
        if (!(fl & XT_NX) || (fl & (XT_NV | XT_DZ | XT_OF))) { record_fail(st, fail_max, "flags NX/NV/DZ/OF wrong", op, a, b, rm, res, fl); st->verdict[rm][V_FAIL]++; continue; }
        uint32_t mag = res & 0x7FFFFFFFu;
        int uf = (fl & XT_UF) != 0;
        if ((mag < 0x00800000u && !uf) || (mag > 0x00800000u && uf)) { record_fail(st, fail_max, "UF wrong", op, a, b, rm, res, fl); st->verdict[rm][V_FAIL]++; continue; }
        /* error of the result */
        bits_to_mpfr(s->t, res);
        double err = ulp_ratio(s, s->t, o->v);
        if (err > st->max_err[rm]) st->max_err[rm] = err;
        int v;
        if (res == cr) v = V_CORRECT;
        else if (cr_required) v = V_FAIL;
        else {
            uint32_t down = o->cr[2], up = o->cr[3];
            if (rm == 0 || rm == 4) v = (res == down || res == up) ? V_FAITHFUL : V_FAIL;
            else {
                uint32_t other = cr == down ? up : down;
                if (res == other) v = V_E1;
                else if (res == step_dir(cr, rm)) v = V_E2;
                else v = V_FAIL;
            }
        }
        st->verdict[rm][v]++;
        if (v == V_FAIL) record_fail(st, fail_max, cr_required ? "must be correctly rounded" : "not faithful / not E1-E2", op, a, b, rm, res, fl);
    }
}

/* ---- Input generation and threads ----------------------------------------------- */

typedef struct {
    int op, n_cfg, fail_max, mode, mix;
    config_t *cfg;
    uint64_t lo, hi;           /* range mode: [lo, hi), shared by all threads */
    _Atomic uint64_t *next;    /* range mode: next unclaimed offset (dynamic chunks) */
    uint64_t n_random, seed;   /* random mode */
    uint32_t *vec_a, *vec_b;   /* vector mode */
    uint64_t n_vec;
    stats_t st[MAX_CFG];
} job_t;

static uint64_t splitmix(uint64_t *x) {
    uint64_t z = (*x += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
}

/* atan2 operand pairs that stress the exponent difference, octant boundaries and tiny results. */
static void random_pair(uint64_t *rng, int mix, uint32_t *y, uint32_t *x) {
    uint64_t r = splitmix(rng);
    int kind = mix == 2 ? (int)(r & 1) : mix;
    uint32_t a = (uint32_t)splitmix(rng), b = (uint32_t)splitmix(rng);
    if (kind == 0) { *y = a; *x = b; return; }
    /* finite, with |exponent difference| in 0..40 mostly, sometimes anything */
    int ex = (int)(splitmix(rng) % 254) + 1;
    int d = (int)(splitmix(rng) % 41) - 20;
    if ((splitmix(rng) & 7) == 0) d = (int)(splitmix(rng) % 300) - 150;
    int ey = ex + d;
    uint32_t sy = (uint32_t)(splitmix(rng) & 1) << 31, sx = (uint32_t)(splitmix(rng) & 1) << 31;
    uint32_t my = a & 0x7FFFFF, mx = b & 0x7FFFFF;
    if ((splitmix(rng) & 3) == 0) my = mx;                        /* |y| = |x| * 2^d: the diagonal */
    if ((splitmix(rng) & 3) == 0) my = (mx + (uint32_t)(splitmix(rng) % 5) - 2) & 0x7FFFFF;
    if (ey <= 0) { *y = sy | (my >> (1 - ey > 23 ? 23 : 1 - ey)); }  /* subnormal */
    else if (ey >= 255) { *y = sy | 0x7F7FFFFFu; }
    else *y = sy | ((uint32_t)ey << 23) | my;
    *x = sx | ((uint32_t)ex << 23) | mx;
}

static void *worker(void *arg) {
    job_t *j = arg;
    scratch_t s;
    scratch_init(&s);
    oracle_t o;
    uint64_t rng = j->seed;
    if (j->mode == 0) {
        /* Ranges take very different times (huge sin arguments, hard-to-round
         * results), and cores differ in speed: claim chunks dynamically. */
        const uint64_t chunk = UINT64_C(1) << 16, span = j->hi - j->lo;
        for (;;) {
            uint64_t k0 = atomic_fetch_add(j->next, chunk);
            if (k0 >= span) break;
            uint64_t k1 = k0 + chunk < span ? k0 + chunk : span;
            for (uint64_t k = k0; k < k1; k++) {
                uint32_t a = (uint32_t)(j->lo + k);
                oracle(&s, j->op, a, 0, &o);
                for (int c = 0; c < j->n_cfg; c++) check_one(&s, &j->cfg[c], &j->st[c], j->op, a, 0, &o, j->fail_max);
            }
        }
        return NULL;
    }
    uint64_t n = j->mode == 1 ? j->n_random : j->n_vec;
    for (uint64_t k = 0; k < n; k++) {
        uint32_t a, b = 0;
        if (j->mode == 1) {
            if (j->op == XT_ATAN2) random_pair(&rng, j->mix, &a, &b);
            else a = (uint32_t)splitmix(&rng);
        } else { a = j->vec_a[k]; b = j->vec_b ? j->vec_b[k] : 0; }
        oracle(&s, j->op, a, b, &o);
        for (int c = 0; c < j->n_cfg; c++) check_one(&s, &j->cfg[c], &j->st[c], j->op, a, b, &o, j->fail_max);
    }
    return NULL;
}

static int op_from_name(const char *n) {
    const char *names[] = {"sin", "cos", "tan", "", "atan", "atan2", "asin", "acos"};
    for (int i = 0; i < 8; i++) if (names[i][0] && !strcmp(n, names[i])) return i;
    fprintf(stderr, "unknown op %s\n", n);
    exit(2);
}

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: sweep OP [options]\n"); return 2; }
    int op = op_from_name(argv[1]);
    int threads = 10, n_cfg = 0, fail_max = 10, mode = 0, mix = 2;
    uint64_t lo = 0, hi = UINT64_C(1) << 32, n_random = 0, seed = 1;
    const char *vec_file = NULL;
    config_t cfg[MAX_CFG];
    for (int i = 2; i < argc; i++) {
        if (!strcmp(argv[i], "--range")) { lo = strtoull(argv[++i], NULL, 16); hi = strtoull(argv[++i], NULL, 16); }
        else if (!strcmp(argv[i], "--random")) { mode = 1; n_random = strtoull(argv[++i], NULL, 10); }
        else if (!strcmp(argv[i], "--vectors")) { mode = 2; vec_file = argv[++i]; }
        else if (!strcmp(argv[i], "--seed")) seed = strtoull(argv[++i], NULL, 10);
        else if (!strcmp(argv[i], "--threads")) threads = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--fail-max")) fail_max = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--mix")) mix = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--cfg")) {
            char e[16]; int w, n, nv, f, p;
            if (sscanf(argv[++i], "%15[a-z],%d,%d,%d,%d,%d", e, &w, &n, &nv, &f, &p) != 6) { fprintf(stderr, "bad --cfg\n"); return 2; }
            int eng = !strcmp(e, "poly") ? XT_ENGINE_POLY : XT_ENGINE_CORDIC;
            cfg[n_cfg].cfg = (xt_cfg_t){eng, w, n, nv, f, p};
            snprintf(cfg[n_cfg].name, 64, "%s W=%d N=%d NV=%d F=%d P=%d", e, w, n, nv, f, p);
            n_cfg++;
        } else { fprintf(stderr, "unknown option %s\n", argv[i]); return 2; }
    }
    if (n_cfg == 0) {
        for (int e = 0; e < 2; e++) {
            cfg[n_cfg].cfg = xt_default_cfg(e);
            xt_cfg_t *c = &cfg[n_cfg].cfg;
            snprintf(cfg[n_cfg].name, 64, "%s(default) W=%d N=%d NV=%d F=%d P=%d", e ? "poly" : "cordic", c->cordic_w, c->cordic_n, c->cordic_nv, c->fx_w, c->poly_w);
            n_cfg++;
        }
    }
    uint32_t *va = NULL, *vb = NULL;
    uint64_t n_vec = 0;
    if (mode == 2) {
        FILE *fp = fopen(vec_file, "r");
        if (!fp) { perror(vec_file); return 2; }
        size_t cap = 1024;
        va = malloc(cap * 4); vb = op == XT_ATAN2 ? malloc(cap * 4) : NULL;
        char line[256];
        while (fgets(line, sizeof line, fp)) {
            if (line[0] == '#' || line[0] == '\n') continue;
            if (n_vec == cap) { cap *= 2; va = realloc(va, cap * 4); if (vb) vb = realloc(vb, cap * 4); }
            unsigned x, y = 0;
            if (sscanf(line, "%x %x", &x, &y) < 1) continue;
            va[n_vec] = x; if (vb) vb[n_vec] = y;
            n_vec++;
        }
        fclose(fp);
    }

    static _Atomic uint64_t next = 0;
    job_t *jobs = calloc((size_t)threads, sizeof(job_t));
    pthread_t *th = calloc((size_t)threads, sizeof(pthread_t));
    for (int t = 0; t < threads; t++) {
        job_t *j = &jobs[t];
        j->op = op; j->n_cfg = n_cfg; j->cfg = cfg; j->fail_max = fail_max; j->mode = mode; j->mix = mix;
        if (mode == 0) { j->lo = lo; j->hi = hi; j->next = &next; }
        else if (mode == 1) { j->n_random = n_random / (uint64_t)threads + ((uint64_t)t < n_random % (uint64_t)threads); j->seed = seed * 1000003u + (uint64_t)t; }
        else { uint64_t s0 = n_vec * (uint64_t)t / (uint64_t)threads, s1 = n_vec * (uint64_t)(t + 1) / (uint64_t)threads; j->vec_a = va + s0; j->vec_b = vb ? vb + s0 : NULL; j->n_vec = s1 - s0; }
        pthread_create(&th[t], NULL, worker, j);
    }
    for (int t = 0; t < threads; t++) pthread_join(th[t], NULL);

    int any_fail = 0;
    for (int c = 0; c < n_cfg; c++) {
        stats_t tot = {0};
        for (int t = 0; t < threads; t++) {
            stats_t *s = &jobs[t].st[c];
            tot.count += s->count; tot.special += s->special; tot.small += s->small; tot.constant += s->constant; tot.engine += s->engine;
            for (int r = 0; r < N_RM; r++) {
                for (int v = 0; v < N_V; v++) tot.verdict[r][v] += s->verdict[r][v];
                if (s->max_err[r] > tot.max_err[r]) tot.max_err[r] = s->max_err[r];
            }
            if (s->max_eps > tot.max_eps) { tot.max_eps = s->max_eps; tot.eps_arg_a = s->eps_arg_a; tot.eps_arg_b = s->eps_arg_b; }
            for (int h = 0; h < 16; h++) tot.eps_hist[h] += s->eps_hist[h];
            tot.fail_total += s->fail_total;
        }
        printf("== %s, op %s\n", cfg[c].name, argv[1]);
        printf("inputs %" PRIu64 ": special %" PRIu64 ", small-argument %" PRIu64 ", constant %" PRIu64 ", engine %" PRIu64 "\n",
               tot.count, tot.special, tot.small, tot.constant, tot.engine);
        printf("eps max %.6g ulp (log2 %.2f) at a=0x%08" PRIX32 " b=0x%08" PRIX32 "\n", tot.max_eps, tot.max_eps > 0 ? log2(tot.max_eps) : -999.0, tot.eps_arg_a, tot.eps_arg_b);
        printf("eps histogram (bucket j: [2^-(j+1), 2^-j)):");
        for (int h = 0; h < 16; h++) if (tot.eps_hist[h]) printf(" %d:%" PRIu64, h, tot.eps_hist[h]);
        printf("\n");
        for (int r = 0; r < N_RM; r++) {
            printf("  %s max err %.6f ulp |", RM_NAME[r], tot.max_err[r]);
            for (int v = 0; v < N_V; v++) printf(" %s %" PRIu64, V_NAME[v], tot.verdict[r][v]);
            printf("\n");
        }
        printf("failures %" PRIu64 "\n", tot.fail_total);
        if (tot.fail_total) any_fail = 1;
        int printed = 0;
        for (int t = 0; t < threads && printed < fail_max; t++)
            for (int k = 0; k < jobs[t].st[c].n_fail_printed && printed < fail_max; k++, printed++)
                printf("  %s\n", jobs[t].st[c].fails[k]);
    }
    return any_fail;
}
