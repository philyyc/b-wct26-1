/* Payne-Hanek range-reduction study (task P1.4).
 *
 * For every positive binary32 x >= pi/4 this computes, exactly,
 *     f(x) = x * 2/pi - n,   n = the nearest integer,   |f| <= 1/2,
 * so that x = (n + f) * pi/2 and the reduced argument is r = f * pi/2.
 * It records, per binade, how close f gets to 0 (the cancellation that range
 * reduction must survive), separately for even n (sin x small) and odd n
 * (cos x small, tan x large), and keeps the overall worst inputs.
 *
 * Method: x = m * 2^q with m a 24-bit integer. Bits of 2/pi at weights
 * 2^-(q-1) and above only add multiples of 4 to x*2/pi, so they are dropped.
 * The product m * (192 bits of 2/pi starting at weight 2^-(q-1)) gives f
 * with 190 fraction bits and an error below 2^-166, far below any
 * cancellation found (the program checks that margin).
 *
 * Usage: ph_study [threads]     (prints a Markdown report to stdout)
 */
#include <inttypes.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "xtrig_tables.h"

typedef unsigned __int128 u128;

#define WIN_LIMBS 3       /* 192-bit window of 2/pi */
#define FRAC_BITS 190     /* fraction bits of the product (window length - 2) */

/* Bit i (i >= 1) of 2/pi after the binary point; 0 for i <= 0. */
static int bit_2pi(int i) {
    if (i <= 0) return 0;
    int w = (i - 1) / 32, b = 31 - (i - 1) % 32;
    if (w >= XT_TWO_OVER_PI_WORDS) { fprintf(stderr, "2/pi table too short\n"); exit(1); }
    return (TWO_OVER_PI[w] >> b) & 1;
}

/* 192-bit window of 2/pi starting at bit `start` (MSB first), as limbs, limb 0 least significant. */
static void window(int start, uint64_t win[WIN_LIMBS]) {
    memset(win, 0, sizeof(uint64_t) * WIN_LIMBS);
    for (int j = 0; j < 64 * WIN_LIMBS; j++) {
        if (bit_2pi(start + j)) {
            int pos = 64 * WIN_LIMBS - 1 - j;
            win[pos / 64] |= UINT64_C(1) << (pos % 64);
        }
    }
}

typedef struct {
    int lz;             /* |f| < 2^-lz, i.e. leading zero bits of |f| after the point */
    uint32_t bits;      /* the input */
    int odd;            /* n odd */
} worst_t;

#define TOP_N 40
typedef struct {
    int e_lo, e_hi;                 /* binades handled: x in [2^e, 2^(e+1)) */
    int max_lz[2][256];             /* per binade (e + 1), per parity */
    uint32_t arg[2][256];
    worst_t top[TOP_N];
    int n_top;
} job_t;

static void insert_top(job_t *j, worst_t w) {
    if (j->n_top < TOP_N) { j->top[j->n_top++] = w; }
    else {
        int min_i = 0;
        for (int i = 1; i < TOP_N; i++) if (j->top[i].lz < j->top[min_i].lz) min_i = i;
        if (w.lz <= j->top[min_i].lz) return;
        j->top[min_i] = w;
    }
}

/* Leading zeros of a 190-bit fraction held in limbs (bits 189..0). */
static int frac_lz(const uint64_t f[WIN_LIMBS]) {
    int lz = 0;
    for (int pos = FRAC_BITS - 1; pos >= 0; pos--, lz++)
        if ((f[pos / 64] >> (pos % 64)) & 1) return lz;
    return lz;
}

static void *run(void *arg) {
    job_t *j = arg;
    uint64_t win[WIN_LIMBS];
    for (int e = j->e_lo; e <= j->e_hi; e++) {
        int q = e - 23;
        window(q - 1, win);
        uint32_t m_lo = 0x800000, m_hi = 0xFFFFFF;
        for (uint32_t m = m_lo; m <= m_hi; m++) {
            uint32_t bits = (uint32_t)((e + 127) << 23) | (m & 0x7FFFFF);
            if (bits < 0x3F490FDBu) continue;           /* below pi/4 (pi/4 rounds up to this) */
            /* p = m * win, 4 limbs */
            uint64_t p[WIN_LIMBS + 1];
            u128 carry = 0;
            for (int i = 0; i < WIN_LIMBS; i++) {
                u128 t = (u128)win[i] * m + carry;
                p[i] = (uint64_t)t;
                carry = t >> 64;
            }
            p[WIN_LIMBS] = (uint64_t)carry;
            /* Integer part starts at bit FRAC_BITS = 190 = 2*64 + 62. */
            uint64_t n = (p[2] >> 62) | (p[3] << 2);
            uint64_t f[WIN_LIMBS] = {p[0], p[1], p[2] & ((UINT64_C(1) << 62) - 1)};
            int half = (f[2] >> 61) & 1;                /* fraction >= 1/2: round n up, f = frac - 1 */
            if (half) {
                n += 1;
                /* |f| = 1 - frac = two's complement of the 190-bit fraction */
                uint64_t c = 1;
                for (int i = 0; i < WIN_LIMBS; i++) {
                    uint64_t v = ~f[i] + c;
                    c = (c && v == 0);
                    f[i] = v;
                }
                f[2] &= (UINT64_C(1) << 62) - 1;
            }
            int lz = frac_lz(f);
            int odd = (int)(n & 1);
            if (lz > j->max_lz[odd][e + 1]) { j->max_lz[odd][e + 1] = lz; j->arg[odd][e + 1] = bits; }
            if (lz >= 20) insert_top(j, (worst_t){lz, bits, odd});
        }
    }
    return NULL;
}

static int cmp_worst(const void *a, const void *b) {
    const worst_t *x = a, *y = b;
    return y->lz - x->lz;
}

int main(int argc, char **argv) {
    int nthreads = argc > 1 ? atoi(argv[1]) : 10;
    /* Binades e = -1 .. 127: split into chunks, more threads than binades is not useful. */
    int n_e = 129;
    job_t *jobs = calloc((size_t)n_e, sizeof(job_t));
    pthread_t *th = calloc((size_t)nthreads, sizeof(pthread_t));
    /* Simple scheduler: one binade per job, nthreads at a time. */
    for (int start = 0; start < n_e; start += nthreads) {
        int cnt = 0;
        for (int t = 0; t < nthreads && start + t < n_e; t++, cnt++) {
            jobs[start + t].e_lo = jobs[start + t].e_hi = -1 + start + t;
            pthread_create(&th[t], NULL, run, &jobs[start + t]);
        }
        for (int t = 0; t < cnt; t++) pthread_join(th[t], NULL);
    }

    /* Merge. */
    int max_lz[2][256] = {{0}};
    uint32_t arg[2][256] = {{0}};
    worst_t all[TOP_N * 129];
    int n_all = 0;
    for (int i = 0; i < n_e; i++) {
        for (int p = 0; p < 2; p++)
            for (int k = 0; k < 256; k++)
                if (jobs[i].max_lz[p][k] > max_lz[p][k]) { max_lz[p][k] = jobs[i].max_lz[p][k]; arg[p][k] = jobs[i].arg[p][k]; }
        for (int t = 0; t < jobs[i].n_top; t++) all[n_all++] = jobs[i].top[t];
    }
    qsort(all, (size_t)n_all, sizeof(worst_t), cmp_worst);

    printf("binade_e,max_lz_even,arg_even,max_lz_odd,arg_odd\n");
    int global = 0;
    for (int e = -1; e <= 127; e++) {
        printf("%d,%d,0x%08" PRIX32 ",%d,0x%08" PRIX32 "\n", e, max_lz[0][e + 1], arg[0][e + 1], max_lz[1][e + 1], arg[1][e + 1]);
        if (max_lz[0][e + 1] > global) global = max_lz[0][e + 1];
        if (max_lz[1][e + 1] > global) global = max_lz[1][e + 1];
    }
    printf("#worst lz=%d (|f| < 2^-%d); computed with 2^-166 error, margin %d bits\n", global, global, 166 - global);
    printf("#top inputs (lz, bits, parity)\n");
    for (int i = 0; i < n_all && i < 64; i++)
        printf("#top %d 0x%08" PRIX32 " %s\n", all[i].lz, all[i].bits, all[i].odd ? "odd" : "even");
    return 0;
}
