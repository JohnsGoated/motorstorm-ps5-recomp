# usage: ms_fastspu.py <src spu dir> <dst spu dir>   a faster copy of the lifted SPU code (its runtime side is in toolkit/ps3recomp.patch)
import os, re, sys
S, D = sys.argv[1], sys.argv[2]
tot = 0
for dp, _, fs in os.walk(S):
    o = D + dp[len(S):]; os.makedirs(o, exist_ok=True)
    for f in fs:
        raw = open(dp + '/' + f, 'rb').read()
        if f in ('spu_recomp.c', 'spu_recomp.h'):
            s = raw.decode('utf-8')
            s, n = re.subn(r'(?m)^(void \w*spu_func_[0-9A-F]+)\(spu_context ?\* ?(?:ctx)?\)', r'\1(__attribute__((noescape)) spu_context* __restrict__ ctx)', s); tot += n if f.endswith('.c') else 0
            s = re.sub(r'(?m)^void (spu_indirect_branch(?:_mt)?)\(spu_context\* ctx\);', r'void \1(MS_NOESC spu_context* ctx);', s)
            if f.endswith('.c'): s = '#define MS_LIFTED 1\n' + s.replace('g_spu_trampoline_fn', 'ctx->ms_tramp')
            else: s = s.replace('g_spu_trampoline_fn', 'ctx->ms_tramp')
            raw = s.encode('utf-8')
        p = o + '/' + f
        if not os.path.exists(p) or open(p, 'rb').read() != raw: open(p, 'wb').write(raw)
print('fastspu: %d functions' % tot)
