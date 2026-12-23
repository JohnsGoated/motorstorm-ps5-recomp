"""Give the retail MotorStorm lift working setjmp/longjmp. usage: ms_nonlocal.py <lifted dir>
setjmp 0xBA7E58 / longjmp 0xBA7F7C, reached through the cross-TOC stubs 0xB696A4 / 0xB696B4.
The lifted routines still save/restore the guest registers; this adds the matching jump on the host stack."""
import sys,glob,re
H='''#pragma once
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unordered_map>
struct ms_jmp { void* b[8]; };
inline std::unordered_map<uint32_t, ms_jmp>& ms_jmps() { static thread_local std::unordered_map<uint32_t, ms_jmp> m; return m; }
[[noreturn]] __attribute__((noinline)) inline void ms_host_longjmp(uint32_t buf) {
    auto& m = ms_jmps(); auto it = m.find(buf);
    if (it == m.end()) { fprintf(stderr, "[ms] longjmp to unknown buffer %08X\\n", buf); fflush(stderr); abort(); }
    static int n; if (n < 20) { n++; fprintf(stderr, "[ms] longjmp buffer %08X\\n", buf); }
    __builtin_longjmp(it->second.b, 1);
}
'''
d=sys.argv[1]; S=L=0
for f in glob.glob(d+'/*.cpp'):
    s=open(f).read()
    if 'func_00B696A4(ctx); DRAIN' not in s and 'func_00B696B4(ctx); DRAIN' not in s: continue
    a='func_00B696A4(ctx); DRAIN_TRAMPOLINE(ctx);'; b='func_00B696B4(ctx); DRAIN_TRAMPOLINE(ctx);'
    S+=s.count(a); L+=s.count(b)
    s=s.replace(a,'if (__builtin_setjmp(ms_jmps()[(uint32_t)ctx->gpr[3]].b) == 0) { '+a+' } else { g_trampoline_fn = 0; }')
    s=s.replace(b,'{ const uint32_t _jb = (uint32_t)ctx->gpr[3]; '+b+' ms_host_longjmp(_jb); }')
    open(f,'w').write('#include "ms_setjmp.h"\n'+s)
open(d+'/ms_setjmp.h','w').write(H)
print(f'nonlocal jumps: {S} setjmp, {L} longjmp'); sys.exit(0 if (S,L)==(4,3) else 'unexpected call count')