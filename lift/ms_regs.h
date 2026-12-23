/* ms_regs.h: what the code written by ms_regs.py uses. Vector registers hold the console's bytes in memory order. */
#pragma once
#include <immintrin.h>
#define MV static inline __attribute__((always_inline))
#define MV_L(p) _mm_loadu_si128((const __m128i*)(p))
#define MV_S(p, x) _mm_storeu_si128((__m128i*)(p), (x))
MV __m128i mv_bs(__m128i x) { return _mm_shuffle_epi8(x, _mm_setr_epi8(3, 2, 1, 0, 7, 6, 5, 4, 11, 10, 9, 8, 15, 14, 13, 12)); }
MV __m128 mv_lf(const void* p) { return _mm_castsi128_ps(mv_bs(MV_L(p))); }
MV void mv_sf(void* p, __m128 x) { MV_S(p, mv_bs(_mm_castps_si128(x))); }
/* integer and byte moves */
#define mv_splt(d, b, n) MV_S(d, _mm_shuffle_epi32(MV_L(b), (n) * 0x55))
#define mv_sldoi(d, a, b, n) MV_S(d, _mm_alignr_epi8(MV_L(b), MV_L(a), n))
MV void mv_perm(void* d, const void* a, const void* b, const void* c)
{
    const __m128i s = _mm_and_si128(MV_L(c), _mm_set1_epi8(0x1F)), x = _mm_shuffle_epi8(MV_L(a), s), y = _mm_shuffle_epi8(MV_L(b), s);
    MV_S(d, _mm_blendv_epi8(x, y, _mm_cmpgt_epi8(s, _mm_set1_epi8(15))));
}
MV void mv_xor(void* d, const void* a, const void* b) { MV_S(d, _mm_xor_si128(MV_L(a), MV_L(b))); }
MV void mv_or(void* d, const void* a, const void* b) { MV_S(d, _mm_or_si128(MV_L(a), MV_L(b))); }
MV void mv_and(void* d, const void* a, const void* b) { MV_S(d, _mm_and_si128(MV_L(a), MV_L(b))); }
MV void mv_andc(void* d, const void* a, const void* b) { MV_S(d, _mm_andnot_si128(MV_L(b), MV_L(a))); }
MV void mv_sel(void* d, const void* a, const void* b, const void* c) { const __m128i m = MV_L(c); MV_S(d, _mm_or_si128(_mm_andnot_si128(m, MV_L(a)), _mm_and_si128(MV_L(b), m))); }
MV void mv_mrgh(void* d, const void* a, const void* b) { MV_S(d, _mm_unpacklo_epi32(MV_L(a), MV_L(b))); }
MV void mv_mrgl(void* d, const void* a, const void* b) { MV_S(d, _mm_unpackhi_epi32(MV_L(a), MV_L(b))); }
MV void mv_lvsl(void* d, uint64_t ea) { MV_S(d, _mm_add_epi8(_mm_set1_epi8((char)(ea & 15)), _mm_setr_epi8(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15))); }
/* floats: VSCR[NJ] is never set in this program (nothing writes it), so nothing is flushed; a result that is not a number takes ppu_vmx.h's way */
#define MV_NAN(x) __builtin_expect(_mm_movemask_ps(_mm_cmpunord_ps(x, x)), 0)
MV __m128 mv_fix(__m128 r) { return _mm_blendv_ps(r, _mm_castsi128_ps(_mm_set1_epi32(0x7FC00000)), _mm_cmpunord_ps(r, r)); }
MV void mv_maddfp(void* d, const void* a, const void* b, const void* c) { mv_sf(d, mv_fix(_mm_fmadd_ps(mv_lf(a), mv_lf(c), mv_lf(b)))); }
MV void mv_nmsubfp(void* d, const void* a, const void* b, const void* c) { mv_sf(d, mv_fix(_mm_xor_ps(_mm_fmsub_ps(mv_lf(a), mv_lf(c), mv_lf(b)), _mm_set1_ps(-0.0f)))); }
static __attribute__((noinline, cold)) void mv_slow2(void* d, const void* a, const void* b, int op)
{ switch (op) { case 0: vmx_vaddfp(d, a, b, 0); break; case 1: vmx_vsubfp(d, a, b, 0); break; case 2: vmx_vmaxfp(d, a, b, 0); break; case 3: vmx_vminfp(d, a, b, 0); break; case 4: vmx_vrefp(d, b, 0); break; default: vmx_vrsqrtefp(d, b, 0); } }
MV void mv_addfp(void* d, const void* a, const void* b) { const __m128 r = _mm_add_ps(mv_lf(a), mv_lf(b)); if (MV_NAN(r)) { ppu_vr x, y, z; memcpy(&x, a, 16); memcpy(&y, b, 16); mv_slow2(&z, &x, &y, 0); memcpy(d, &z, 16); return; } mv_sf(d, r); }
MV void mv_subfp(void* d, const void* a, const void* b) { const __m128 r = _mm_sub_ps(mv_lf(a), mv_lf(b)); if (MV_NAN(r)) { ppu_vr x, y, z; memcpy(&x, a, 16); memcpy(&y, b, 16); mv_slow2(&z, &x, &y, 1); memcpy(d, &z, 16); return; } mv_sf(d, r); }
MV void mv_maxfp(void* d, const void* a, const void* b)
{ const __m128 p = mv_lf(a), q = mv_lf(b); if (__builtin_expect(_mm_movemask_ps(_mm_cmpunord_ps(p, q)), 0)) { ppu_vr x, y, z; memcpy(&x, a, 16); memcpy(&y, b, 16); mv_slow2(&z, &x, &y, 2); memcpy(d, &z, 16); return; } mv_sf(d, _mm_and_ps(_mm_max_ps(p, q), _mm_max_ps(q, p))); }
MV void mv_minfp(void* d, const void* a, const void* b)
{ const __m128 p = mv_lf(a), q = mv_lf(b); if (__builtin_expect(_mm_movemask_ps(_mm_cmpunord_ps(p, q)), 0)) { ppu_vr x, y, z; memcpy(&x, a, 16); memcpy(&y, b, 16); mv_slow2(&z, &x, &y, 3); memcpy(d, &z, 16); return; } mv_sf(d, _mm_or_ps(_mm_min_ps(p, q), _mm_min_ps(q, p))); }
MV void mv_refp(void* d, const void* b) { const __m128 r = _mm_div_ps(_mm_set1_ps(1.0f), mv_lf(b)); if (MV_NAN(r)) { ppu_vr y, z; memcpy(&y, b, 16); mv_slow2(&z, &y, &y, 4); memcpy(d, &z, 16); return; } mv_sf(d, r); }
MV void mv_rsqrtefp(void* d, const void* b) { const __m128 r = _mm_div_ps(_mm_set1_ps(1.0f), _mm_sqrt_ps(mv_lf(b))); if (MV_NAN(r)) { ppu_vr y, z; memcpy(&y, b, 16); mv_slow2(&z, &y, &y, 5); memcpy(d, &z, 16); return; } mv_sf(d, r); }
MV uint32_t mv_cr6(__m128i m) { const int k = _mm_movemask_epi8(m); return (k == 0xFFFF ? 8u : 0u) | (k == 0 ? 2u : 0u); }
MV uint32_t mv_cmpeqfp(void* d, const void* a, const void* b) { const __m128i m = _mm_castps_si128(_mm_cmpeq_ps(mv_lf(a), mv_lf(b))); MV_S(d, m); return mv_cr6(m); }
MV uint32_t mv_cmpgefp(void* d, const void* a, const void* b) { const __m128i m = _mm_castps_si128(_mm_cmpge_ps(mv_lf(a), mv_lf(b))); MV_S(d, m); return mv_cr6(m); }
MV uint32_t mv_cmpgtfp(void* d, const void* a, const void* b) { const __m128i m = _mm_castps_si128(_mm_cmpgt_ps(mv_lf(a), mv_lf(b))); MV_S(d, m); return mv_cr6(m); }
MV uint32_t mv_cmpequw(void* d, const void* a, const void* b) { const __m128i m = _mm_cmpeq_epi32(MV_L(a), MV_L(b)); MV_S(d, m); return mv_cr6(m); }
/* shifts: only the carry bit of XER is kept */
MV int64_t mr_sraw(uint32_t* xer, int32_t rs, int n) { uint32_t x = 0; const int64_t r = ppc_sraw(&x, rs, n); *xer = x; return r; }
MV int64_t mr_srad(uint32_t* xer, int64_t rs, int n) { uint32_t x = 0; const int64_t r = (int64_t)ppc_srad(&x, rs, n); *xer = x; return r; }
/* scalar floats: a NaN going in always comes out, so one test on the result is enough */
#define MR_NAN(r) __builtin_expect((r) != (r), 0)
MV double mr_add(double a, double b) { const double r = a + b; return MR_NAN(r) ? ppu_fp_bin(a, b, r) : r; }
MV double mr_sub(double a, double b) { const double r = a - b; return MR_NAN(r) ? ppu_fp_bin(a, b, r) : r; }
MV double mr_mul(double a, double b) { const double r = a * b; return MR_NAN(r) ? ppu_fp_bin(a, b, r) : r; }
MV double mr_div(double a, double b) { const double r = a / b; return MR_NAN(r) ? ppu_fp_bin(a, b, r) : r; }
static __attribute__((noinline, cold)) double mr_slow3(double a, double c, double b, int nb, int nr) { return ppu_fmadd_core(a, c, b, nb, nr); }
MV double mr_madd(double a, double c, double b, int nb, int nr) { const double r = __builtin_fma(a, c, nb ? -b : b); return MR_NAN(r) ? mr_slow3(a, c, b, nb, nr) : nr ? -r : r; }
#define ppu_fadd mr_add
#define ppu_fsub mr_sub
#define ppu_fmul mr_mul
#define ppu_fdiv mr_div
#define ppu_fmadd_core mr_madd
/* calls through a pointer: a table of the lifted functions by address, filled before main() */
extern "C" int32_t ms_itab[];
#define MS_ITAB_LO 0x10000u
#define MS_ITAB_N 0x400000u
extern "C" [[noreturn]] void ms_regs_lost(ppu_context* ctx, uint32_t to);
extern "C" __attribute__((cold, noinline)) void ms_icall_slow(__attribute__((noescape)) ppu_context* ctx, uint64_t to);
MV void mr_icall(__attribute__((noescape)) ppu_context* ctx, uint64_t to)
{
    const uint32_t a = (uint32_t)to - MS_ITAB_LO, i = a >> 2 | a << 30;
    if (__builtin_expect(i < MS_ITAB_N, 1)) { const int32_t o = ms_itab[i]; if (__builtin_expect(o != 0, 1)) { ((void (*)(__attribute__((noescape)) ppu_context*))((char*)ms_itab + o))(ctx); return; } }
    ms_icall_slow(ctx, to);
}
