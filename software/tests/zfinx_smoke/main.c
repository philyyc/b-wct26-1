/* Toolchain smoke test: FP32 arithmetic on integer registers (Zfinx).
 *
 * Built with -march=rv32im_zicsr_zfinx and run on Spike by `make sw-run`.
 * Returns 0 if every result is exact, or the number of the first failing check.
 * All values are exactly representable, so the results do not depend on rounding.
 */

static volatile float a = 1.5f;
static volatile float b = 2.25f;

int main(void)
{
    float sum  = a + b;   /* fadd.s */
    float prod = a * b;   /* fmul.s */
    float quot = b / a;   /* fdiv.s */
    float fma  = a * b + a;

    if (sum != 3.75f)   return 1;
    if (prod != 3.375f) return 2;
    if (quot != 1.5f)   return 3;
    if (fma != 4.875f)  return 4;
    if ((int)(prod * 4.0f) != 13) return 5;   /* fcvt.w.s truncates 13.5 to 13 */
    if (-a >= 0.0f)     return 6;             /* fsgnjn.s and flt.s */
    return 0;
}
