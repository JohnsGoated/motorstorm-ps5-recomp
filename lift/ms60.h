/* MS_FPS60=1: races at 60 frames a second, by the game's own setting (TimeMode "fixed step count" 1 instead of 2). Retail BCUS98137 v01.00.
 * GlobalVars: TimeMode A at +0 (u64 step us, +0x10 refresh, +0x14 rate, +0x18 step count, +0x1C step mode), main timer T1 at +0x50 (its mode at +0x18).
 *  - A frame that comes a whole refresh late stands for two steps, so the race keeps its speed when a frame is dropped.
 *  - A few parts of the game add a constant per frame, made for 30 (the constants sit in its table and are scaled by the steps this frame has).
 *  - The car physics runs two half steps of 1/60 s a frame; at one step a frame it runs one of them, half step 0 and half
 *    step 1 in turn (they differ: with only one of the two the cars crawl): the same calculations at the same rate as on the console. */
#pragma once
#include "ppu_recomp.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
extern "C" int ms_race60, ms_hold30;       /* the flip side: a race runs with one-step frames; it cannot hold them now */
#define MS60_GLOBALS 0xDF1364u      /* TOC 0xDF9068 - 32004: holds the address of g_pGlobalVars */
static inline int ms60_on(void) { static const int v = [] { const char* e = getenv("MS_FPS60"); return e && *e == '1'; }(); return v; }
static inline uint32_t ms60_race_mode(void)      /* the race's TimeMode when the main timer runs on it, else 0 */
{
    if (!ms60_on()) return 0;
    const uint32_t v = vm_read32(MS60_GLOBALS); if (v < 0x10000u) return 0;
    const uint32_t g = vm_read32(v); if (g < 0x10000u) return 0;
    return vm_read32(g + 0x68u) == g && vm_read32(g + 0x18u) == 1u && vm_read32(g + 0x1Cu) == 0u ? g : 0u;
}
static inline float ms60_f(uint32_t a) { const uint32_t b = vm_read32(a); float f; memcpy(&f, &b, 4); return f; }
/* HavokSystem::Update(dt): is this a one-step frame of a race? */
static inline int ms60_var(void);
static inline int ms60_single(double dt) { if (ms60_var() == 2) return 0; const uint32_t m = ms60_race_mode(); if (!m) return 0; const float r = ms60_f(m + 0x14u); return r > 0.01f && dt < 0.025 * r; }
static inline int ms60_var(void) { static const int v = [] { const char* e = getenv("MS60_VAR"); return e ? atoi(e) : 0; }(); return v; }   /* tests: 2 = both half steps in every frame */
struct ms60_state { uint32_t mode; uint64_t step; int n; };
static inline void ms60_words(int half)
{
    static int is = 0; if (half == is) return; is = half;
    static const uint32_t w60[] = { 0xDF7A24u, 0xDFA7C8u, 0xDFA7D0u }, w30[] = { 0xDF5D30u, 0xDFC930u, 0xDFB98Cu };   /* tickers, menu widgets | spray size, wheel blur, throttle */
    for (uint32_t a : w60) vm_write32(a, half ? 0x3C088889u : 0x3C888889u);
    for (uint32_t a : w30) vm_write32(a, half ? 0x3C888889u : 0x3D088889u);
}
static inline void ms60_begin(ms60_state* s)     /* before the main timer steps */
{
    s->mode = 0; if (!ms60_on()) return;
    static double last, acc, from; static unsigned c1, c2; static int was, fixed = -1; const double P = 1001.0 / 60.0;
    if (fixed < 0) { const char* e = getenv("MS_FPS60_FIXED"); fixed = e && *e == '1'; }
    const double now = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now().time_since_epoch()).count();
    const double el = now - last; last = now;
    const uint32_t m = ms60_race_mode();
    ms_race60 = m && !fixed;
    if (!m) { ms60_words(0); if (was) { was = 0; fprintf(stderr, "[60] the race's timing ends\n"); } return; }
    if (!was) { was = 1; acc = P; c1 = c2 = 0; from = now; fprintf(stderr, "[60] a race's timing starts: %llu us a frame\n", (unsigned long long)vm_read64(m)); } else acc += el;
    if (acc > 4.0 * P) acc = P;                  /* after a long stop: carry on as if nothing was missed */
    const int hold = !fixed && ms_hold30, n = hold || (!fixed && acc > 1.7 * P) ? 2 : 1;
    acc = hold ? 0 : (acc - n * P) * 0.95; if (acc < -P) acc = -P;
    ms60_words(n == 1);
    s->mode = m; s->n = n; s->step = vm_read64(m); if (n == 2) { vm_write64(m, s->step * 2u); c2++; } else c1++;
    if (now - from > 10000.0) { fprintf(stderr, "[60] %.1f s: %u frames of one step, %u of two; game time %.1f s\n", (now - from) / 1e3, c1, c2, (c1 + 2.0 * c2) / 60.0); from = now; c1 = c2 = 0; }
}
static inline void ms60_end(const ms60_state* s) { if (s->mode && s->n == 2) vm_write64(s->mode, s->step); }
