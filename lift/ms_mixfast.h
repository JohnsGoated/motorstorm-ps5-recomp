/* ms_mixfast.h: hand-written versions of the sound mixer's hottest loops (ms_mixfast_patch.py) */
#ifdef MS_MIX_DUMP
#include <stdio.h>
#include <stdlib.h>
static void ms_mix_dump(spu_context* ctx, int id)
{
    static FILE* f; static unsigned n, k; static int off = -1; if (off < 0) { const char* p = getenv("MS_MIX_DUMPTO"); off = !p; if (p) f = fopen(p, "wb"); }
    if (off || !f || k >= 96u || (++n % 1511u)) return;
    fwrite(&id, 4, 1, f); fwrite(ctx->gpr, 1, 2048, f); fwrite(ctx->ls, 1, 262144, f); fflush(f); k++;
}
static void ms_mix_resample(spu_context* ctx) { ms_mix_dump(ctx, 1); }
#else
#include <string.h>
#include <immintrin.h>
/* 00009D5C: a voice's 16-bit samples at any pitch, 4-point cubic, 16 output samples a round, 64 rounds. The rounding mode is the SPU thread's (to zero).
 * Zeros can carry a sign in between; adding +0 at the end takes it off, as every converted operation does. */
static __attribute__((always_inline)) inline __m256 ms_mix_cubic(const uint8_t* b, const int32_t* P, __m256 f)
{
#define MS_Q(a,c) _mm_castps_si128(_mm_loadh_pi(_mm_castsi128_ps(_mm_loadl_epi64((const __m128i*)(b + 2 * (intptr_t)P[a]))), (const __m64*)(b + 2 * (intptr_t)P[c])))
    const __m256i m = _mm256_setr_epi8(1,0,9,8,3,2,11,10,5,4,13,12,7,6,15,14, 1,0,9,8,3,2,11,10,5,4,13,12,7,6,15,14);
    const __m256i x = _mm256_shuffle_epi8(_mm256_inserti128_si256(_mm256_castsi128_si256(MS_Q(0, 1)), MS_Q(4, 5), 1), m), y = _mm256_shuffle_epi8(_mm256_inserti128_si256(_mm256_castsi128_si256(MS_Q(2, 3)), MS_Q(6, 7), 1), m);
    const __m256i lo = _mm256_permute4x64_epi64(_mm256_unpacklo_epi32(x, y), 0xD8), hi = _mm256_permute4x64_epi64(_mm256_unpackhi_epi32(x, y), 0xD8); const __m256 k = _mm256_set1_ps(0x1p-15f), half = _mm256_set1_ps(0.5f);
#undef MS_Q
    const __m256 j0 = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi16_epi32(_mm256_castsi256_si128(lo))), k), j1 = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi16_epi32(_mm256_extracti128_si256(lo, 1))), k);
    const __m256 j2 = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi16_epi32(_mm256_castsi256_si128(hi))), k), j3 = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi16_epi32(_mm256_extracti128_si256(hi, 1))), k);
    const __m256 h = _mm256_mul_ps(_mm256_sub_ps(j2, j0), half), d = _mm256_sub_ps(j1, j2), u = _mm256_add_ps(h, d), v = _mm256_fmadd_ps(_mm256_sub_ps(j3, j1), half, _mm256_add_ps(d, u));
    return _mm256_add_ps(_mm256_fmadd_ps(f, _mm256_fmadd_ps(f, _mm256_fmsub_ps(f, v, _mm256_add_ps(u, v)), h), j1), _mm256_setzero_ps());
}
static void ms_mix_resample(spu_context* ctx)
{
    static const uint8_t T[8] = { 0, 2, 4, 6, 8, 10, 12, 14 };
    static const uint32_t K[5][4] = { {0x08090A0B,0x0C0D0E0F,0x18191A1B,0x1C1D1E1F}, {0x3F000000,0x3F000000,0x3F000000,0x3F000000}, {0x00010203,0x04050607,0x10111213,0x14151617}, {0x08090A0B,0x18191A1B,0x0C0D0E0F,0x1C1D1E1F}, {0x00010203,0x10111213,0x04050607,0x14151617} };
    u128* g = ctx->gpr; uint8_t* ls = ctx->ls; const uint32_t base = g[80]._u32[0], t = g[81]._u32[0] & 0x3FFF0u; uint32_t o = g[69]._u32[0]; const int n = 63 - (int)g[74]._u32[0];
    if (n <= 0 || n > 63 || (base & 15u) || base >= 0x40000u || (o & 15u) || o >= 0x40000u - 4096u || t > 0x40000u - 128u) return;
    if (memcmp(&g[63], K[0], 32) || memcmp(&g[66], K[2], 48)) return;
    for (int i = 0; i < 8; i++) { const uint8_t* q = ls + t + 16 * i; for (int j = 0; j < 4; j++) if (q[4*j] != T[i] + 2*j || q[4*j+1] != T[i] + 2*j + 1 || q[4*j+2] != 0x80 || q[4*j+3] != 0x80) return; }
    __m128 p0 = _mm_load_ps((const float*)&g[73]), p1 = _mm_load_ps((const float*)&g[72]), p2 = _mm_load_ps((const float*)&g[71]), p3 = _mm_load_ps((const float*)&g[70]); const __m128 inc = _mm_load_ps((const float*)&g[65]), z = _mm_setzero_ps();
    /* only forward, and every sample inside the local store */
    const __m128 lim = _mm_set1_ps((float)((0x40000u - base) / 2u) - 64.0f), last = _mm_add_ps(p3, _mm_mul_ps(inc, _mm_set1_ps(260.0f)));
    if (_mm_movemask_ps(_mm_and_ps(_mm_and_ps(_mm_cmpge_ps(p0, z), _mm_cmpge_ps(inc, z)), _mm_and_ps(_mm_cmplt_ps(last, lim), _mm_and_ps(_mm_cmple_ps(p0, p1), _mm_and_ps(_mm_cmple_ps(p1, p2), _mm_cmple_ps(p2, p3)))))) != 15) return;
    const uint8_t* b = ls + base; float* w;
    for (int r = 0; r < n; r++) {
        const __m256 a = _mm256_insertf128_ps(_mm256_castps128_ps256(p0), p1, 1), c = _mm256_insertf128_ps(_mm256_castps128_ps256(p2), p3, 1); const __m256i ai = _mm256_cvttps_epi32(a), ci = _mm256_cvttps_epi32(c); _Alignas(32) int32_t P[16];
        _mm256_store_si256((__m256i*)P, ai); _mm256_store_si256((__m256i*)(P + 8), ci);
        const __m256 x = ms_mix_cubic(b, P, _mm256_sub_ps(a, _mm256_cvtepi32_ps(ai))), y = ms_mix_cubic(b, P + 8, _mm256_sub_ps(c, _mm256_cvtepi32_ps(ci)));
        const __m256i sw = _mm256_setr_epi8(3,2,1,0,7,6,5,4,11,10,9,8,15,14,13,12, 3,2,1,0,7,6,5,4,11,10,9,8,15,14,13,12); w = (float*)(void*)(ls + o);
        _mm256_storeu_si256((__m256i*)w, _mm256_shuffle_epi8(_mm256_castps_si256(x), sw)); _mm256_storeu_si256((__m256i*)(w + 8), _mm256_shuffle_epi8(_mm256_castps_si256(y), sw)); o += 64;
        p0 = _mm_add_ps(_mm_add_ps(p3, inc), z); p1 = _mm_add_ps(_mm_add_ps(p0, inc), z); p2 = _mm_add_ps(_mm_add_ps(p1, inc), z); p3 = _mm_add_ps(_mm_add_ps(p2, inc), z);
    }
    _mm_store_ps((float*)&g[73], p0); _mm_store_ps((float*)&g[72], p1); _mm_store_ps((float*)&g[71], p2); _mm_store_ps((float*)&g[70], p3);
    for (int k = 0; k < 4; k++) { g[74]._u32[k] += (uint32_t)n; g[69]._u32[k] += 64u * (uint32_t)n; }
}
#endif
