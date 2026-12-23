"""Hand-written versions of the hottest loops in the converted SPU programs (sound mixer, physics particles). Used by lift.py."""
import os, shutil, sys
A = os.path.dirname(os.path.abspath(__file__))

def mixer(spu):
    f = spu + '/spu_0000_at_00E4C180/spu_recomp.c'; s = open(f, encoding='utf-8').read()
    i=s.index('\nvoid spu_0000'); i=s.index('\n',s.rindex('#include',0,s.index('loc_'))) if '#include' in s else i
    s=s[:i+1]+open(A + '/ms_mixfast.h', encoding='utf-8').read()+s[i+1:]
    for fn,call in (('00009D5C','ms_mix_resample'),):
        k=[m for m in range(len(s)) if s.startswith('spu_func_%s('%fn,m)]; done=0
        for m in k:
            e=s.index('\n',m); line=s[s.rindex('\n',0,m)+1:e]
            if line.startswith('void') and line.rstrip().endswith('{'): s=s[:e+1]+'        %s(ctx);\n'%call+s[e+1:]; done+=1; break
        assert done==1,fn
    open(f, 'w', encoding='utf-8', newline='\n').write(s)

def particles(spu):
    D = spu + '/jobmod_49ecaa10290e_e12E20/'; P = 'jobmod_49ecaa10290e_e12E20_spu_func_'; F = D + 'spu_recomp.c'; s = open(F, encoding='utf-8').read()
    a='loc_0000A87C:\n'; assert s.count(a)==1
    s=s.replace(a,a+'        t_pbox_expect = 0;\n        if (ms_pbox(ctx)) { SPU_DIRECT(ctx, 0xABEC, '+P+'0000ABEC); }\n')
    i=s.index(a); b='        ctx->gpr[3] = spu_il(684);\n'; j=s.index(b,i); assert j-i<14000; s=s[:j]+'        ms_pbox_hit();\n'+s[j:]
    k=s.index('\nvoid '+P); s=s[:k]+'\n#include "ms_pbox.h"\n'+s[k:]
    for x,y in (('00012338','        if (ms_ages(ctx)) { SPU_DIRECT(ctx, 0x12400, '+P+'00012400); }\n'),('00012400','        ms_ages_end(ctx);\n')):
        i=s.index('void '+P+x+'(__attribute__'); j=s.index('{\n',i)+2; s=s[:j]+y+s[j:]
    open(F, 'w', encoding='utf-8', newline='\n').write(s)
    shutil.copy(A + '/ms_pbox.h', D + 'ms_pbox.h')

def lock(spu):
    """Havok's lock (hkCriticalSection) counts to 1000 before it looks again: about 3 us here"""
    f = spu + '/spu_0001_at_00E75380/spu_recomp.c'; s = open(f, encoding='utf-8').read(); assert s.count('spu_il(1000)') == 1
    open(f, 'w', encoding='utf-8', newline='\n').write(s.replace('spu_il(1000)', 'spu_il(30) /* was 1000 */'))
