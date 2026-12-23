"""Hand-made edits of the converted game code. Every edit names the exact text it replaces and stops if that text isn't there exactly once.
Used by lift.py; first() runs before ms_regs.py, second() after it."""
import os, re, shutil, sys
A = os.path.dirname(os.path.abspath(__file__))

def rd(p): return open(p, encoding='utf-8').read()
def wr(p, s): open(p, 'w', encoding='utf-8', newline='\n').write(s)

def first(ppu):
    """60 frames a second in races, and the 3D picture always at full size"""
    D = ppu + '/'
    def do(p, edits, mark):
        s = rd(p)
        for a, c in edits:
            if s.count(a) != 1: sys.exit('60: %d of 1 in %s: %s' % (s.count(a), p, a[:100]))
            s = s.replace(a, c)
        wr(p, s)
    shutil.copy(A + '/ms60.h', D + 'ms60.h')
    I='#include "ppu_recomp.h"\n'
    do(D+'ppu_recomp.cpp_000.cpp',[(I,I+'#include "ms60.h"\n'),
 ('''        ctx->gpr[8] = (int64_t)(int32_t)(2);
        ctx->gpr[9] = (int64_t)(int32_t)(1);
        ctx->gpr[30] = ppc_rldicl(ctx->gpr[0], 0, 32);
        ctx->lr = 0x00013044;''','''        ctx->gpr[8] = (int64_t)(int32_t)(ms60_on() ? 1 : 2);
        ctx->gpr[9] = (int64_t)(int32_t)(1);
        ctx->gpr[30] = ppc_rldicl(ctx->gpr[0], 0, 32);
        ctx->lr = 0x00013044;'''),
 ('        ctx->lr = 0x000112C0; func_00606450(ctx); DRAIN_TRAMPOLINE(ctx);','        { ms60_state m6; ms60_begin(&m6); ctx->lr = 0x000112C0; func_00606450(ctx); DRAIN_TRAMPOLINE(ctx); ms60_end(&m6); }')],'ms60.h')
    do(D+'ppu_recomp.cpp_020.cpp',[(I,I+'#include "ms60.h"\n'),
 ('''        ctx->fpr[31] = ppu_fp_single(ppu_fmul(ctx->fpr[30], ctx->fpr[0]));
        ctx->gpr[5] = (int64_t)(int32_t)(0);
        ctx->fpr[1] = ctx->fpr[31];
        ctx->lr = 0x00482004; func_005DEF68(ctx); DRAIN_TRAMPOLINE(ctx);
''','''        int ms60_one; ms60_one = ms60_single(ctx->fpr[30]);
        ctx->fpr[31] = ms60_one ? ctx->fpr[30] : ppu_fp_single(ppu_fmul(ctx->fpr[30], ctx->fpr[0]));
        { static int turn; ctx->gpr[5] = (int64_t)(int32_t)(ms60_one ? turn : 0); turn = ms60_one ? turn ^ 1 : 0; }
        ctx->fpr[1] = ctx->fpr[31];
        ctx->lr = 0x00482004; func_005DEF68(ctx); DRAIN_TRAMPOLINE(ctx);
        if (ms60_one) goto loc_00481C94;
''')],'ms60.h')

    hits = [D + f for f in sorted(os.listdir(ppu)) if f.endswith('.cpp') and re.search(r'\nvoid func_002650A0\([^;{]*\{', rd(D + f))]
    assert len(hits) == 1, hits
    for p in hits:
        s = rd(p)
        m=re.search(r'\nvoid func_002650A0\([^;{]*?(\w+)\)\s*\{',s)
        s=s[:m.start()]+'\nstatic int ms_full_res(void) { static int on = -1; if (on < 0) { const char* e = getenv("MS_FULL_RES"); on = !(e && *e == \'0\'); } return on; }'+s[m.start():m.end()]+'\n    if (ms_full_res()) %s->gpr[4] = 0;   /* MS: 0 = full size; the game shrinks its 3D picture 3%% per frame over 32 ms, and our 30 a second are 33 */'%m[1]+s[m.end():]
        if '<cstdlib>' not in s and '<stdlib.h>' not in s: s = '#include <stdlib.h>\n' + s
        wr(p, s)

def second(ppu):
    """waiting for physics jobs and the drawing side, loading, memmove"""
    F = ppu + '/ppu_recomp.cpp_054.cpp'; s = rd(F)
    i=s.index('void func_00BD910C(__attribute__'); j=s.index('\nvoid func_00BD9160(',i); b=s[i:j]
    b=b.replace('L1:;\n','unsigned ms_n = 0; unsigned long long ms_t = 0;\nL1:;\n',1)
    old='    if (((c0 >> 2) & 1)) goto L1;\n'; assert b.count(old)==1
    b=b.replace(old,'    if (((c0 >> 2) & 1)) { if (!ms_n++) ms_t = __builtin_ia32_rdtsc(); if (ms_n > 4) __builtin_ia32_pause(); goto L1; }\n    if (ms_n) { ms_jobwait_tsc += __builtin_ia32_rdtsc() - ms_t; ms_jobwait_n++; }\n')
    s=s[:i]+'extern "C" { volatile unsigned long long ms_jobwait_tsc; volatile unsigned ms_jobwait_n; }\n'+b+s[j:]
    for a, b in [
('extern "C" { volatile unsigned long long ms_jobwait_tsc;','extern "C" { extern volatile int ms_ev_on; void ms_evt(int, unsigned); volatile unsigned long long ms_jobwait_tsc;'),
('if (!ms_n++) ms_t = __builtin_ia32_rdtsc();','if (!ms_n++) { ms_t = __builtin_ia32_rdtsc(); if (ms_ev_on) ms_evt(1, (unsigned)ctx->lr); }'),
('    if (ms_n) { ms_jobwait_tsc +=','    if (ms_n && ms_ev_on) ms_evt(2, (unsigned)ctx->lr);\n    if (ms_n) { ms_jobwait_tsc +='),
]:
        assert s.count(a) == 1, a
        s = s.replace(a, b)
    wr(F, s)
    F = ppu + '/ppu_recomp.cpp_027.cpp'; s = rd(F)
    a='void func_0060C0FC(__attribute__((noescape)) ppu_context* __restrict__ ctx) {\n    uint64_t g11;\n'; assert s.count(a)==1
    s=s.replace(a,'extern "C" uint64_t ms_loadnap(uint64_t us);\n'+a+'    ctx->gpr[3] = ms_loadnap(ctx->gpr[3]);\n')
    wr(F, s)
    F = ppu + '/ppu_recomp.cpp_026.cpp'; s = rd(F)
    a='void func_005D6E48(__attribute__((noescape)) ppu_context* __restrict__ ctx) {\n'
    assert s.count(a) == 1
    s=s.replace(a,'''static void ms_read_slow(ppu_context* ctx);
static unsigned long long s_rd_fast, s_rd_slow, s_rd_bad;
void func_005D6E48(__attribute__((noescape)) ppu_context* __restrict__ ctx) {
    static int mode = -1; if (mode < 0) { const char* e = getenv("MS_READFAST"); mode = e ? atoi(e) : 1; }
    const uint32_t to = (uint32_t)ctx->gpr[3], n = (uint32_t)ctx->gpr[4], st = (uint32_t)ctx->gpr[5]; const uint64_t g2 = 0x00DF9068ULL;
    if (mode == 2) { static unsigned long long k; if (++k % 20000ull == 0) fprintf(stderr, "[read] call %llu: %u bytes from %08X, direct %u pos %llu size %llu at %llu block %d lock %X from %08X first %u\\n", k, n, st, vm_read8(st + 0x31), (unsigned long long)vm_read64(st + 0x18), (unsigned long long)vm_read64(st + 0x28), (unsigned long long)vm_read64(st + 0x20), (int)vm_read32(st + 0x440), vm_read32(vm_read32(g2 + 0x263C)), (uint32_t)ctx->lr, vm_read8(vm_read32(g2 + 0x2634))); }
    if (mode && n && n <= 256u && vm_read8(st + 0x31)) {
        const uint64_t pos = vm_read64(st + 0x18), size = vm_read64(st + 0x28); const uint32_t at = (uint32_t)pos & 0x7FFFu;
        if (pos + n <= size && pos >> 15 == (uint64_t)vm_read32(st + 0x440) && at + n < 0x8000u && !vm_read8(vm_read32(g2 + 0x2634)) && vm_read32(vm_read32(g2 + 0x263C)) == 0u) {   /* the lock is free: nobody is in the middle of a read */
            const uint8_t* from = (const uint8_t*)(vm_base + (uint32_t)vm_read32(st + 0x434) + at);
            if (mode == 2) {
                uint8_t want[256]; memcpy(want, from, n); ms_read_slow(ctx); s_rd_fast++;
                if (memcmp(want, (vm_base + (uint32_t)to), n) || (uint32_t)ctx->gpr[3] != n || vm_read64(st + 0x18) != pos + n || vm_read32(st + 0x43C) != at + n || vm_read32(st + 0x440) != (uint32_t)(pos >> 15)) { if (s_rd_bad++ < 5) fprintf(stderr, "[read] WRONG: %u bytes at %llu\\n", n, (unsigned long long)pos); }
                if (s_rd_fast % 50000ull == 0) fprintf(stderr, "[read] %llu short reads compared, %llu wrong\\n", s_rd_fast, s_rd_bad);
                return;
            }
            memcpy((vm_base + (uint32_t)to), from, n);
            vm_write32(st + 0x43C, at + n); vm_write64(st + 0x18, pos + n);
            vm_write64(vm_read32(g2 + 0x2754), pos + n);
            { const uint32_t c = vm_read32(g2 + 0x275C); vm_write64(c, vm_read64(c) + n); }
            ctx->gpr[2] = g2; ctx->gpr[3] = n; return;
        }
    }
    ms_read_slow(ctx);
}
static void ms_read_slow(ppu_context* ctx) {
''')
    wr(F, s)
    F = ppu + '/ppu_recomp.cpp_053.cpp'; s = rd(F)   # the game's memmove by the console's library
    a='void func_00B9C5E0(__attribute__((noescape)) ppu_context* __restrict__ ctx) {\n'; assert s.count(a)==1
    s=s.replace(a,'extern "C" int ms_guest_memmove(uint32_t d, uint32_t s, uint64_t n);\n'+a+'''    if (ms_guest_memmove((uint32_t)ctx->gpr[3], (uint32_t)ctx->gpr[4], ctx->gpr[5])) { ctx->gpr[3] = (uint32_t)ctx->gpr[3]; return; }   /* ms_memmove */
''')
    wr(F, s)
    def inside(F, fn, a, b):
        s = rd(F); i = s.index('\nvoid %s(__attribute__((noescape)) ppu_context* __restrict__ ctx) {' % fn); j = s.index('\n}\n', i); t = s[i:j]
        assert t.count(a) == 1, (fn, t.count(a)); wr(F, s[:i] + t.replace(a, b) + s[j:])
    # the wait for the drawing side slept 30 us between looks, more like 100 on the console
    a = '    ctx->gpr[3] = g3; ctx->gpr[11] = g11; ctx->gpr[12] = g12; lv2_syscall(ctx);\n'
    inside(ppu + '/ppu_recomp.cpp_055.cpp', 'func_00BFBC30', a, '    { static unsigned ms_gw; if (++ms_gw & 63) { for (int i = 0; i < 100; i++) __builtin_ia32_pause(); } else {\n' + a + '    } }\n')
    inside(ppu + '/ppu_recomp.cpp_047.cpp', 'func_00A925FC', '(0x3E8);', '(0x1E); /* was 0x3E8 */')   # Havok's lock counts to 1000 before it looks again
