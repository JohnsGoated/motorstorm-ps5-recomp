// MotorStorm: job 49ecaa10290e, routine 0xA87C: particles against one box, 0x80 bytes apiece, last to first. The game's code tests one particle at a time;
// most are nowhere near. ms_pbox() walks past those that surely miss (their path and the box don't overlap on some axis, with a margin far above the
// rounding of either side) and leaves every other one to the translated code, so the outcome is the same. MS_PBOX=0 off; MS_PBOX=2 checks: nothing is
// skipped, and a particle it would have skipped that then hits is reported.
#pragma once
#include <immintrin.h>
#include <stdio.h>
#include <stdlib.h>
static int s_pbox = -1; static __thread int t_pbox_expect; static unsigned long long s_pbox_seen, s_pbox_skip, s_pbox_wrong, s_pbox_hits;
static inline uint32_t ms_be(const uint8_t* p) { uint32_t v; memcpy(&v, p, 4); return __builtin_bswap32(v); }
#define MS_ABS(x) _mm_andnot_ps(_mm_set1_ps(-0.0f), (x))
static __attribute__((noinline, target("avx2,fma"))) int ms_pbox(spu_context* ctx)   // 1: all particles done
{
    if (s_pbox < 0) { const char* e = getenv("MS_PBOX"); s_pbox = e ? atoi(e) : 1; fprintf(stderr, "[pbox] %d\n", s_pbox); }
    if (!s_pbox) return 0;
    const uint32_t M = 0x3FFFF, r80 = ctx->gpr[80]._u32[0], r81 = ctx->gpr[81]._u32[0], r82 = ctx->gpr[82]._u32[0], r83 = ctx->gpr[83]._u32[0], r84 = ctx->gpr[84]._u32[0];
    const uint8_t* ls = ctx->ls; if ((r80 | r81 | r82) & 15 || (r83 | r84) & 3) return 0;
    for (int k = 0; k < 4; k++) for (int i = 0; i < 4; i++) if (ctx->gpr[96 - k]._u32[i] != 0x00010203u + 0x04040404u * (unsigned)k) return 0;   // x, y, z, w
    if (ctx->gpr[97]._u32[0] != 0x10111213u || ctx->gpr[97]._u32[1] != 0x14151617u || ctx->gpr[97]._u32[2] != 0x18191A1Bu) return 0;
    const uint32_t wp = ctx->gpr[97]._u32[3]; if ((wp & 0xF0F0F0F0u) || wp != 0x00010203u + 0x04040404u * ((wp & 0xF) / 4)) return 0;   // w comes from the first operand
    const __m128 one = _mm_set1_ps(ctx->gpr[101]._f32[(wp & 0xF) / 4]);
    const uint32_t arr = ms_be(ls + ((r81 + r83) & M)); if (arr & 15) return 0;
    const __m128i sw = _mm_setr_epi8(3, 2, 1, 0, 7, 6, 5, 4, 11, 10, 9, 8, 15, 14, 13, 12);
    #define LDQ(a) _mm_castsi128_ps(_mm_shuffle_epi8(_mm_loadu_si128((const __m128i*)(ls + ((a) & 0x3FFF0))), sw))
    const __m128 c0 = _mm_loadu_ps(ctx->gpr[91]._f32), c1 = _mm_loadu_ps(ctx->gpr[90]._f32), c2 = _mm_loadu_ps(ctx->gpr[89]._f32), c3 = _mm_mul_ps(_mm_loadu_ps(ctx->gpr[88]._f32), one);
    const __m128 a0 = MS_ABS(c0), a1 = MS_ABS(c1), a2 = MS_ABS(c2), a3 = MS_ABS(c3), ext = LDQ(r82 + 0x50), bm = LDQ(r82 + 0x60);
    uint32_t sb = ms_be(ls + ((r81 + 1780) & M)); float step; memcpy(&step, &sb, 4); const __m128 st = _mm_set1_ps(step), ast = MS_ABS(st);
    const __m128 e0 = _mm_add_ps(_mm_mul_ps(MS_ABS(ext), _mm_set1_ps(1.001f)), _mm_set1_ps(0.002f)), rel = _mm_set1_ps(6e-6f), big = _mm_set1_ps(1e15f);
    const uint32_t left = ctx->gpr[86]._u32[0] - ctx->gpr[85]._u32[0]; uint32_t n = 0; int done = 0;
    if (!left || left > 4096) return 0;
    for (;;) {
        const uint32_t p = r80 - 128u * n + arr;
        if (ms_be(ls + ((p + r84) & M))) {
            const __m128 q = LDQ(p), v = _mm_sub_ps(LDQ(p + 0x30), bm);
            #define X(a, k) _mm_shuffle_ps(a, a, k * 0x55)
            const __m128 qx = X(q, 0), qy = X(q, 1), qz = X(q, 2), vx = X(v, 0), vy = X(v, 1), vz = X(v, 2);
            const __m128 at = _mm_fmadd_ps(c0, qx, _mm_fmadd_ps(c1, qy, _mm_fmadd_ps(c2, qz, c3)));
            const __m128 mo = _mm_mul_ps(st, _mm_fmadd_ps(c0, vx, _mm_fmadd_ps(c1, vy, _mm_mul_ps(c2, vz))));
            const __m128 sa = _mm_fmadd_ps(a0, MS_ABS(qx), _mm_fmadd_ps(a1, MS_ABS(qy), _mm_fmadd_ps(a2, MS_ABS(qz), a3)));
            const __m128 sm = _mm_mul_ps(ast, _mm_fmadd_ps(a0, MS_ABS(vx), _mm_fmadd_ps(a1, MS_ABS(vy), _mm_mul_ps(a2, MS_ABS(vz)))));
            const __m128 sum = _mm_add_ps(sa, sm), lim = _mm_fmadd_ps(sum, rel, e0), to = _mm_add_ps(at, mo);
            const __m128 out = _mm_or_ps(_mm_cmpgt_ps(_mm_min_ps(at, to), lim), _mm_cmplt_ps(_mm_max_ps(at, to), _mm_sub_ps(_mm_setzero_ps(), lim)));
            const int sane = (_mm_movemask_ps(_mm_cmplt_ps(sum, big)) & 7) == 7 && (_mm_movemask_ps(_mm_cmplt_ps(lim, big)) & 7) == 7;
            if (!sane || !(_mm_movemask_ps(out) & 7)) break;
            if (s_pbox == 2) { t_pbox_expect = 1; s_pbox_skip++; break; }
        }
        n++; if (n == left) { done = 1; break; }
    }
    if (n) { for (int i = 0; i < 4; i++) { ctx->gpr[85]._u32[i] += n; ctx->gpr[80]._u32[i] -= 128u * n; } }
    if (s_pbox == 2) { const unsigned long long k = ++s_pbox_seen; if (k % 200000ull == 0) fprintf(stderr, "[pbox] %llu particles tested by the game's code, %llu of them called sure misses, %llu real hits, %llu wrong\n", k, s_pbox_skip, s_pbox_hits, s_pbox_wrong); }
    return done;
}
static inline void ms_pbox_hit(void) { if (s_pbox == 2) s_pbox_hits++; if (s_pbox == 2 && t_pbox_expect) { s_pbox_wrong++; fprintf(stderr, "[pbox] WRONG: a sure miss hit\n"); } }

// routines 0x12338/0x12388 of the same job: is any of a run of floats not below r11 (8 a turn until r6 reaches r84)? The answer goes to word 0 of r8, the
// only word of it that is used; the other registers it leaves are set again before they are read. 1: done, on to 0x12400.
static __thread int t_ages; static unsigned long long s_ages_n, s_ages_bad;
static __attribute__((noinline, target("avx2,fma"))) int ms_ages(spu_context* ctx)
{
    if (s_pbox < 0) { const char* e = getenv("MS_PBOX"); s_pbox = e ? atoi(e) : 1; }
    if (!s_pbox) return 0;
    const uint32_t r6 = ctx->gpr[6]._u32[0], end = ctx->gpr[84]._u32[0], left = end - r6, at = r6 + ctx->gpr[10]._u32[0];
    if (!left || (left & 31) || left > 0x8000 || (at & 3) || (at & 0x3FFFF) + left > 0x40000) return 0;
    if (t_ages > 0) return 0;                       // checking: the game's code is in the middle of this run
    const __m128i sw = _mm_setr_epi8(3, 2, 1, 0, 7, 6, 5, 4, 11, 10, 9, 8, 15, 14, 13, 12); u128 lim; for (int i = 0; i < 4; i++) lim._u32[i] = ctx->gpr[11]._u32[0];
    __m128i all = _mm_set1_epi32(-1); const uint8_t* p = ctx->ls + (at & 0x3FFFF);
    for (uint32_t i = 0; i < left; i += 16) { u128 v; _mm_storeu_si128((__m128i*)v._u32, _mm_shuffle_epi8(_mm_loadu_si128((const __m128i*)(p + i)), sw)); v = spu_fcgt(lim, v); all = _mm_and_si128(all, _mm_loadu_si128((const __m128i*)v._u32)); }
    const uint32_t r = _mm_movemask_epi8(all) == 0xFFFF ? ctx->gpr[8]._u32[0] : 1u;
    if (s_pbox == 2) { t_ages = (int)r + 1; return 0; }
    for (int i = 0; i < 4; i++) { ctx->gpr[8]._u32[i] = r; ctx->gpr[6]._u32[i] = end; ctx->gpr[15]._u32[i] = 1u; }
    return 1;
}
static inline void ms_ages_end(spu_context* ctx) { if (s_pbox != 2 || t_ages <= 0) return; s_ages_n++; if (ctx->gpr[8]._u32[0] != (uint32_t)(t_ages - 1)) { if (s_ages_bad++ < 5) fprintf(stderr, "[ages] WRONG: %u, not %d\n", ctx->gpr[8]._u32[0], t_ages - 1); } t_ages = 0; if (s_ages_n % 50000ull == 0) fprintf(stderr, "[ages] %llu runs compared, %llu wrong\n", s_ages_n, s_ages_bad); }
