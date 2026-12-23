/* ms_regs_rt.cpp: beside the code written by ms_regs.py */
#include "ppu_recomp.h"
static void mr_go(ppu_context* ctx, uint64_t k);
#include <cstdio>
#include <cstdlib>
extern "C" { alignas(64) int32_t ms_itab[0x400000]; void ps3_indirect_call(ppu_context* ctx);
void ms_icall_slow(ppu_context* ctx, uint64_t to);
[[noreturn]] void ms_regs_lost(ppu_context* ctx, uint32_t to) { fprintf(stderr, "[regs] FATAL: a jump to %08X that no table has (lr %08X, r1 %08X)\n", to, (uint32_t)ctx->lr, (uint32_t)ctx->gpr[1]); fflush(stderr); abort(); } }
void ms_regs_gone(__attribute__((noescape)) ppu_context* __restrict__ ctx) { fprintf(stderr, "[regs] FATAL: a call to a merged piece, ctr %08X lr %08X\n", (uint32_t)ctx->ctr, (uint32_t)ctx->lr); fflush(stderr); abort(); }
static void mr_go(ppu_context* ctx, uint64_t k) { ((void (*)(ppu_context*))((char*)ms_itab + ms_itab[k]))(ctx); }
/* filled at the first call through a pointer: every thread that gets here meanwhile writes the same values */
static void fill(void)
{
    unsigned n = 0; for (uint64_t i = 0; i < function_table_count; i++) { const uint64_t k = (function_table[i].addr - 0x10000u) >> 2; const intptr_t o = (char*)function_table[i].func - (char*)ms_itab;
        if (function_table[i].func == (void (*)(ppu_context*))ms_regs_gone || k >= 0x400000u || o != (int32_t)o) continue; __atomic_store_n(&ms_itab[k], (int32_t)o, __ATOMIC_RELAXED); n++; }
    fprintf(stderr, "[regs] on: %u functions by address\n", n);
}
extern "C" void ms_icall_slow(ppu_context* ctx, uint64_t to)
{
    static int filled; if (!__atomic_load_n(&filled, __ATOMIC_ACQUIRE)) { fill(); __atomic_store_n(&filled, 1, __ATOMIC_RELEASE); const uint64_t k = (uint32_t)((uint32_t)to - 0x10000u); if (!(k & 3) && k >> 2 < 0x400000u && ms_itab[k >> 2]) { mr_go(ctx, k >> 2); return; } }
    ctx->ctr = to; ps3_indirect_call(ctx);
}
