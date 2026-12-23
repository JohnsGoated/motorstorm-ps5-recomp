"""ms_spumerge.py <in spu_recomp.c> <out .c>   joins the pieces of a lifted SPU module back into whole functions.
The lifter makes a function of every branch target; each jump between them stores all registers in the context, tests four things and tail-calls.
Here all pieces that jump to each other become one host function with labels: SPU registers are local variables (the compiler keeps them in host
registers), read from the context at the way in and after calls, written back (those that may have changed) before calls and on the way out.
Pending interrupts are looked for at backward jumps and at every way out instead of at every jump.  Every piece stays callable by its own name."""
import re,sys,os,collections
src=open(sys.argv[1],encoding='utf-8').read(); L=src.split('\n')
RG=re.compile(r'ctx->gpr\[(\d+)\]'); FN=re.compile(r'^void (\w+_spu_func_([0-9A-F]{8}))\(.*spu_context\*.*\) \{$'); LB=re.compile(r'^(loc_[0-9A-Fa-f]+):')
F={}; order=[]; i=0; first=None; last=None
while i<len(L):
    m=FN.match(L[i])
    if m:
        j=i+1; first=i if first is None else first
        while L[j]!='}': j+=1
        F[m[1]]=(int(m[2],16),L[i+1:j]); order.append(m[1]); last=j; i=j
    i+=1
DR=re.compile(r'SPU_DIRECT\(ctx, (0x[0-9A-Fa-f]+), (\w+)\);')
FP={'fm':2,'fma':3,'fms':3,'fnms':3,'fa':2,'fs':2}; sites=[0]
OLD=set(int(x) for x in open(sys.argv[3]).read().split()) if len(sys.argv)>3 else set()   # stretches that often need the slow way (from a replay): checked at every operation
def pure(s): return s.k=='op' and s.d and 'ctx' not in re.sub(r'ctx->gpr|spu_ls_read128\(ctx,','',s.t) and re.match(r'ctx->gpr\[\d+\] = spu_\w+\(',s.t) and not re.search(r'spu_(rdch|wrch|rchcnt|df)',s.t)
def fpop(s):
    m=re.fullmatch(r'ctx->gpr\[(\d+)\] = spu_(\w+)\((.*)\);',s.t)
    if not m or m[2] not in FP: return None
    a=re.findall(r'ctx->gpr\[(\d+)\](?:, |$)',m[3]); assert len(a)==FP[m[2]] and m[3]==', '.join('ctx->gpr[%s]'%x for x in a),s.t
    return m[2],[int(x) for x in a],int(m[1])
def chk(s):   # one float operation with its own check
    f=fpop(s); return 'r%d = ms_c%s(%s);'%(f[2],f[0],', '.join('r%d'%x for x in f[1])) if f else loc(s.t)
def stretch(ss):
    """straight-line operations with several float ones: all of them the quick way into temporaries, one look at the largest result, and only if a value
    left the ordinary float range (the SPU's goes one power of two further) the whole stretch again with every operation checked"""
    env={}; raw={}; o=[]; n=0; sites[0]+=1; me=sites[0]
    def R(x): return env.get(x,'r%d'%x)
    def N(x):   # as others may see it: no negative zero
        if x in raw: o.append('const __m128i %sn = MS_Z(%s);'%(raw[x],raw[x])); env[x]=raw.pop(x)+'n'
        return R(x)
    for s in ss:
        f=fpop(s); d=s.d.bit_length()-1; n+=1; v='t%d'%n
        if f:
            a=[raw.get(x) or R(x) for x in f[1]]; e='MS_F%s(%s)'%(f[0][1:].upper(),', '.join(a)); o.append('const __m128i %s = %s; m = MS_ACC(m, %s);'%(v,e,v)); raw[d]=v; env.pop(d,None)
        else:
            for x in regs(s.use): N(x)
            q=re.fullmatch(r'ctx->gpr\[\d+\] = (.*);',s.t)[1]
            q=re.sub(r'ctx->gpr\[(\d+)\]\._u32\[0\]',lambda m:'MS_W(%s)'%R(int(m[1])),q); q=RG.sub(lambda m:'MS_U(%s)'%R(int(m[1])),q); assert '].' not in q,q
            o.append('const __m128i %s = MS_V(%s);'%(v,q)); raw.pop(d,None); env[d]=v
    for x in list(raw): N(x)
    slow=[]
    for s in ss:
        f=fpop(s); slow.append('r%d = ms_x%s(%s);'%(f[2],f[0],', '.join('r%d'%x for x in f[1])) if f else loc(s.t))
    if me in OLD: return ['        '+chk(s) for s in ss]
    return ['        { __m128i m = _mm_setzero_si128(); MS_FPN(%d)'%me]+['          '+x for x in o]+['          if (__builtin_expect(!MS_BIG(m), 1)) { %s }'%' '.join('r%d = %s;'%(x,env[x]) for x in sorted(env)),'          else { MS_FPB(%d) %s } }'%(me,' '.join(slow))]
mask=lambda s: sum({1<<int(x) for x in RG.findall(s)})
regs=lambda b:[k for k in range(128) if b>>k&1]
def loc(s):   # registers are vectors here; the operations take and give the union
    m=re.match(r'^ctx->gpr\[(\d+)\] = (.*);$',s)
    if m and ';' not in m[2]: return 'r%s = MS_V(%s);'%(m[1],loc(m[2]))
    s=re.sub(r'ctx->gpr\[(\d+)\]\._u32\[0\]',r'MS_W(r\1)',s); s=re.sub(r'ctx->gpr\[(\d+)\]\._u16\[0\]',r'(uint16_t)MS_W(r\1)',s)
    return RG.sub(r'MS_U(r\1)',s)
class S: ie=None; to=None; cond=None; use=0; d=0; src=0
def parse(name):
    a,body=F[name]; out=[]; text=[]; pend=''; todo=collections.deque(body)
    while todo:
        t=todo.popleft().strip()
        if not t: continue
        m=re.match(r'(ctx->gpr\[\d+\] = spu_link\(0x[0-9A-Fa-f]+\);) (\{ SPU_DIRECT.*)$',t)
        if m: todo.appendleft(m[2]); t=m[1]
        m=re.match(r'if \((ms_\w+)\(ctx\)\) (\{ SPU_DIRECT.*)$',t)   # a piece written by hand: works on the context
        if m: todo.appendleft('if (_t) '+m[2]); s=S(); s.k='call'; s.hand='_t = %s(ctx);'%m[1]; out.append(s); continue
        if pend: t=pend+' '+t; pend=''
        if t.startswith('/*') and '*/' not in t: pend=t; continue
        t=re.sub(r'/\*.*?\*/;?','',t).strip()
        if not t or t==';': continue
        m=LB.match(t)
        if m: s=S(); s.k='label'; s.l=m[1]; out.append(s); t=t[m.end():].strip(' ;')
        if not t: continue
        s=S(); s.t=t; s.use=0; s.d=0; s.to=None; s.cond=None
        m=re.match(r'if \((_t|ctx->gpr\[\d+\]\._u\d+\[\d+\] [!=]= 0|(?:\(u?int32_t\))?ctx->gpr\[\d+\]\._u32\[0\] (?:==|>|<) \(u?int32_t\)\((?:-?\d+|ctx->gpr\[\d+\]\._u32\[0\])\))\) (.*)$',t); r=t
        if m: s.cond=m[1]; r=m[2]; s.use|=mask(m[1])
        d=DR.search(r)
        if d and re.fullmatch(r'\{ SPU_DIRECT\(.*\); \}',r): s.k='jump'; s.f=d[2]; s.pc=d[1]
        elif re.fullmatch(r'goto loc_\w+;',r): s.k='goto'; s.l=r[5:-1]
        elif 'spu_drain_call(' in r:
            assert not s.cond,t; s.k='call'; s.ret=re.search(r'spu_drain_call\(ctx, (0x[0-9A-Fa-f]+)\)',r)[1]
            m=re.search(r'uint32_t _tg = (ctx->gpr\[\d+\]\._u32\[0\]);',r); m2=re.search(r'host_depth\+\+; (\w+)\(ctx\);',r); s.lk=re.search(r'ctx->gpr\[(\d+)\] = spu_link\((0x[0-9A-Fa-f]+)\)',r)
            assert m2 and s.lk and r.count('spu_link(')==1 and r.count('ctx->gpr[')==(2 if m else 1),t
            s.mid=re.search(r'ctx->drain_ret_pc = 0x[0-9A-Fa-f]+; (.*?)ctx->host_depth\+\+;',r)[1].replace('ctx->pc = _tg; ',''); assert s.mid in('','ctx->int_enable = 0; ','ctx->int_enable = 1; '),t
            s.tg=m[1] if m else None; s.fn=m2[1]; assert (s.fn=='spu_indirect_branch')==bool(m),t; s.use|=mask(m[1]) if m else 0; s.d=1<<int(s.lk[1])
        elif known(r,out):
            s.ie,s.pc=known(r,out); s.k='jump'; s.f=AT[int(s.pc,16)&0x3FFFF]
        elif 'return;' in r or 'SPU_RET' in r:
            assert not r.startswith('if '),t
            s.k='exit'; s.r=r; s.use|=mask(r); assert not re.search(r'ctx->gpr\[\d+\](\._u\d+\[\d+\])? = ',r),t
        else:
            assert 'spu_stop(' not in r and 'spu_halt(' not in r and 'goto' not in r and 'SPU_DIRECT' not in r,t
            s.k='op'; m=re.fullmatch(r'ctx->gpr\[(\d+)\] = (.*;)',t)
            if m: s.d=1<<int(m[1]); s.use|=mask(m[2]); assert not re.search(r'ctx->gpr\[\d+\](\._\w+\[\d+\])? = ',m[2]),t
            else: s.use|=mask(t); assert not re.search(r'ctx->gpr\[\d+\](\._\w+\[\d+\])? = ',t),t
        out.append(s)
    return out
AT={F[n][0]&0x3FFFF:n for n in order}
def known(r,out):   # bid/bie to an address the piece itself put in the register: interrupts off/on, and on to a known piece
    m=re.fullmatch(r'\{? ?ctx->int_enable = ([01]); ctx->pc = ctx->gpr\[(\d+)\]\._u32\[0\]; ctx->ms_tramp = spu_indirect_branch; return; ?\}?',r)
    if not m: return None
    for s in reversed(out):
        if s.k in('label','call'): return None
        if s.k=='op' and s.d==1<<int(m[2]):
            q=re.fullmatch(r'ctx->gpr\[\d+\] = spu_ila\((0x[0-9A-Fa-f]+)\);',s.t); return (int(m[1]),q[1]) if q and int(q[1],16)&0x3FFFF in AT and int(q[1],16) else None
    return None
P={n:parse(n) for n in order}; par={n:n for n in order}
def root(x):
    while par[x]!=x: par[x]=par[par[x]]; x=par[x]
    return x
for n in order:
    for s in P[n]:
        if s.k=='jump' and s.f in F and F[s.f][0]&0x3FFFF: par[root(s.f)]=root(n)
G=collections.OrderedDict()
for n in order: G.setdefault(root(n),[]).append(n)
gid={}; idx={}
for g,(r,ns) in enumerate(G.items()):
    ns.sort(key=lambda n:F[n][0])
    for k,n in enumerate(ns): gid[n]=g; idx[n]=k
out=[]; stat=[]; GN=[min(ns,key=lambda n:F[n][0])+'_g' for ns in G.values()]
def store(b): return ' '.join('MS_ST(%d);'%k for k in regs(b))
def load(b): return ' '.join('MS_LD(%d);'%k for k in regs(b))
for g,(r,ns) in enumerate(G.items()):
    code=[]; at={}
    for n in ns:
        s=S(); s.k='label'; s.l=n; code.append(s)
        for s in P[n]:
            if s.k in('label','goto'): s.l='%s_%s'%(s.l,n[-8:])
            if s.k!='label': s.src=F[n][0]
            code.append(s)
        s=S(); s.k='exit'; s.r='return;'; s.t='return;'; s.cond=None; s.use=0; s.d=0; s.src=F[n][0]; code.append(s)
    for k,s in enumerate(code):
        if s.k=='label': assert s.l not in at,s.l; at[s.l]=k
    N=len(code); suc=[None]*N
    for k,s in enumerate(code):
        if s.k=='jump' and gid.get(s.f)==g and F[s.f][0]&0x3FFFF: s.to=at[s.f]
        elif s.k=='jump': assert s.ie is None; s.k='out'
        elif s.k=='goto': s.to=at[s.l]
        q=[]
        if s.k in('label','op','call') or s.k in('jump','goto','exit','out') and s.cond: q.append(k+1)
        if s.to is not None: q.append(s.to)
        suc[k]=q
    entries=[at[n] for n in ns]
    def back(s): return s.k=='jump' and (s.ie==1 or s.ie is None and F[s.f][0]<=s.src) or s.k=='goto' and s.back
    for k,s in enumerate(code):
        if s.k=='goto': s.back=s.to<=k
    ALL=(1<<128)-1
    seen=[False]*N; work=[at[n] for n in ns]
    for e in work: seen[e]=True
    while work:
        for q in suc[work.pop()]:
            if not seen[q]: seen[q]=True; work.append(q)
    pre=[[] for _ in range(N)]
    for k in range(N):
        if seen[k]:
            for q in suc[k]: pre[q].append(k)
    ent=set(at[n] for n in ns); live=[k for k in range(N) if seen[k]]
    # U: read further on before it is written again.  A: read on every way on.  O: some way on lets the outside see the context before it is written again.
    U=[0]*N; O=[0]*N; A=[ALL]*N; work=collections.deque(reversed(live)); inq=[seen[k] for k in range(N)]
    def out3(k):
        u=o=0; a=ALL
        for q in suc[k]: u|=U[q]; o|=O[q]; a&=A[q]
        return u,o,(a if suc[k] else 0)
    while work:
        k=work.popleft(); inq[k]=False; s=code[k]; u,o,a=out3(k)
        if s.k=='op': u=u&~s.d|s.use; o&=~s.d; a=a&~s.d|s.use
        elif s.k=='call': u=a=s.use; o=ALL&~s.d
        elif s.k in('exit','out'): o=ALL; u|=s.use; a|=s.use
        elif s.k!='label':
            u|=s.use; a|=s.use
            if back(s): o=ALL
        if (u,o,a)!=(U[k],O[k],A[k]):
            U[k],O[k],A[k]=u,o,a
            for q in pre[k]:
                if not inq[q]: inq[q]=True; work.append(q)
    need=[U[k]|O[k] for k in range(N)]
    # V: the local variable holds the register here.  D: ... and the context does not.
    V=[0 if k in ent else ALL for k in range(N)]; D=[0 if k in ent else ALL for k in range(N)]
    head=set(q for q in live if any(p>=q for p in pre[q]))
    def after(k):
        s=code[k]
        if s.k=='call': return 0,0
        v=V[k]|s.use; d=D[k]
        if s.k=='op': v|=s.d; d|=s.d
        return v,d
    work=collections.deque(live); inq=[seen[k] for k in range(N)]
    while work:
        k=work.popleft(); inq[k]=False
        if k in ent or not pre[k]: continue
        va=ALL; vs=0; d=ALL
        for p in pre[k]: v,dd=after(p); va&=v; vs|=v; d&=dd
        v=va|(vs&(A[k]|(U[k] if k in head else 0))); d&=need[k]&va
        if (v,d)!=(V[k],D[k]):
            v&=V[k]; d&=D[k]
            if (v,d)!=(V[k],D[k]):
                V[k],D[k]=v,d
                for q in suc[k]:
                    if not inq[q]: inq[q]=True; work.append(q)
    def edge(k,q):   # stores and loads on the way from statement k to q
        v,d=after(k); return d&~D[q]&need[q], V[q]&~v&U[q]
    # a register said to be valid that nobody will read needs no load, but then it isn't valid: only matters if read later, and then U has it
    allr=0
    for k in live: allr|=code[k].use|code[k].d
    used={code[k].to for k in live if code[k].to is not None}
    o=['static void %s(__attribute__((noescape)) spu_context* __restrict__ ctx, unsigned e) {'%GN[g]]
    if any(hasattr(s,'hand') for s in code): o.append('        int _t;')
    if allr: o.append('        __m128i '+', '.join('r%d'%k for k in regs(allr))+';')
    if len(ns)>1:
        o.append('        switch (e) {')
        for n in ns: o.append('        case %d: goto P_%s;'%(idx[n],n[-8:]))
        o.append('        default: __builtin_unreachable(); }')
    else: o.append('        (void)e;')
    lab=lambda x: 'P_'+x[-8:] if x in F else x; skip=-1
    for k,s in enumerate(code):
        if not seen[k] or k<=skip: continue
        if pure(s):   # a stretch of plain operations
            e=k
            while e+1<N and seen[e+1] and pure(code[e+1]) and e-k<80: e+=1
            fp=[x for x in range(k,e+1) if fpop(code[x])]
            if len(fp)>1:
                k0=fp[0]; e=fp[-1]
                while e+1<N and e+1<=k0+90 and seen[e+1] and pure(code[e+1]) and code[e+1].t.find('spu_ls_read')<0 and False: e+=1
                if k==k0:
                    miss=0; own=0
                    for x in range(k,e+1): miss|=code[x].use&~V[x]&~own; own|=code[x].d
                    if miss: o.append('        '+load(miss))
                    o+=stretch(code[k:e+1]); skip=e
                    if e+1 in suc[e] and seen[e+1]:
                        st,ld=edge(e,e+1)
                        if st or ld: o.append('        '+store(st)+' '+load(ld))
                    continue
        if s.k=='label':
            if (k in used) or s.l in F: o.append('%s:;'%lab(s.l))
        else:
            miss=s.use&~V[k]
            if miss: o.append('        '+load(miss))
            c='if (%s) '%loc(s.cond) if s.cond else ''; ie='' if s.ie is None else 'ctx->int_enable = %d; '%s.ie
            if s.k=='op': o.append('        '+chk(s))
            elif s.k in('goto','jump'):
                st,ld=edge(k,s.to); tgt=s.l if s.k=='goto' else lab(s.f)
                if s.k=='jump' and back(s): o.append('        %s{ %s%s if (MS_INT(ctx)) { %s ctx->pc = %s; ctx->ms_tramp = %s; return; } %s goto %s; }'%(c,store(st),ie,store(D[k]&~st),s.pc,s.f,load(ld),tgt))
                else: o.append('        %s{ %s%s%s goto %s; }'%(c,ie,store(st),load(ld),tgt))
            elif s.k=='out': o.append('        %s{ %s SPU_DIRECT(ctx, %s, %s); }'%(c,store(D[k]),s.pc,s.f))
            elif s.k=='exit': o.append('        %s{ %s%s %s }'%(c,'ctx->pc = 0x%Xu; '%s.src if 'spu_stop(' in s.r or 'spu_halt(' in s.r else '',store(D[k]),loc(s.r)))
            elif s.k=='call' and hasattr(s,'hand'): o.append('        { %s %s }'%(store(D[k]),s.hand))
            elif s.k=='call':
                tgt='spu_indirect_branch(ctx)' if s.tg else ('%s(ctx, %d)'%(GN[gid[s.fn]],idx[s.fn]) if s.fn in F else s.fn+'(ctx)')
                o.append('        { %s%s ctx->gpr[%s] = spu_link(%s); MS_CALL(ctx, %s, %s%s); }'%('const uint32_t _tg = %s; '%loc(s.tg) if s.tg else '',store(D[k]&~s.d),s.lk[1],s.lk[2],s.ret,s.mid+('ctx->pc = _tg; ' if s.tg else ''),tgt))
        if k+1 in suc[k] and seen[k+1] and (s.k in('label','op','call') or s.cond):
            st,ld=edge(k,k+1)
            if st or ld: o.append('        '+store(st)+' '+load(ld))
    o.append('}'); out.append('\n'.join(o)); stat.append((len(code),len(ns)))
head='''/* MS: joined by ms_spumerge.py */
#ifndef MS_MERGE_RT
#define MS_MERGE_RT
#define MS_U(x) ms_u(x)
#define MS_V(x) ms_v(x)
#define MS_W(x) ((uint32_t)_mm_cvtsi128_si32(x))
#define MS_LD(n) r##n = _mm_loadu_si128((const __m128i*)&ctx->gpr[n])
#define MS_ST(n) _mm_storeu_si128((__m128i*)&ctx->gpr[n], r##n)
static inline __attribute__((always_inline)) u128 ms_u(__m128i x) { u128 r; memcpy(&r, &x, 16); return r; }
static inline __attribute__((always_inline)) __m128i ms_v(u128 x) { __m128i r; memcpy(&r, &x, 16); return r; }
#define MS_PS(x) _mm_castsi128_ps(x)
#define MS_PI(x) _mm_castps_si128(x)
#define MS_Z(x) MS_PI(_mm_add_ps(MS_PS(x), _mm_setzero_ps()))
#define MS_FM(a, b) MS_PI(_mm_mul_ps(MS_PS(a), MS_PS(b)))
#define MS_FA(a, b) MS_PI(_mm_add_ps(MS_PS(a), MS_PS(b)))
#define MS_FS(a, b) MS_PI(_mm_sub_ps(MS_PS(a), MS_PS(b)))
#define MS_FMA(a, b, c) MS_PI(_mm_fmadd_ps(MS_PS(a), MS_PS(b), MS_PS(c)))
#define MS_FMS(a, b, c) MS_PI(_mm_fmsub_ps(MS_PS(a), MS_PS(b), MS_PS(c)))
#define MS_FNMS(a, b, c) MS_PI(_mm_fnmadd_ps(MS_PS(a), MS_PS(b), MS_PS(c)))
#define MS_ACC(m, x) _mm_max_epi32(m, _mm_and_si128(x, _mm_set1_epi32(0x7FFFFFFF)))
#define MS_BIG(m) (!_mm_testz_si128(_mm_cmpgt_epi32(m, _mm_set1_epi32(0x7F7FFFFE)), _mm_set1_epi32(-1)))
#ifndef MS_FPN
#define MS_FPN(n)
#define MS_FPB(n)
#endif
#define MSX __attribute__((noinline, cold, unused)) static __m128i
#define MSC __attribute__((always_inline, unused)) static inline __m128i
MSX ms_yfm(__m128i s, int bad, __m128i a, __m128i b) { return ms_v(spu__rz_fm_fix(ms_u(s), bad, ms_u(a), ms_u(b))); }
MSC ms_cfm(__m128i a, __m128i b) { const __m128i s = MS_Z(MS_FM(a, b)); return __builtin_expect(!MS_BIG(_mm_and_si128(s, _mm_set1_epi32(0x7FFFFFFF))), 1) ? s : ms_yfm(s, spu__rz_big(MS_PS(s)), a, b); }
MSX ms_xfm(__m128i a, __m128i b) { return ms_cfm(a, b); }
MSX ms_yfa(__m128i s, int bad, __m128i a, __m128i b) { return ms_v(spu__rz_fa_fix(ms_u(s), bad, ms_u(a), ms_u(b), 0)); }
MSC ms_cfa(__m128i a, __m128i b) { const __m128i s = MS_Z(MS_FA(a, b)); return __builtin_expect(!MS_BIG(_mm_and_si128(s, _mm_set1_epi32(0x7FFFFFFF))), 1) ? s : ms_yfa(s, spu__rz_big(MS_PS(s)), a, b); }
MSX ms_xfa(__m128i a, __m128i b) { return ms_cfa(a, b); }
MSX ms_yfs(__m128i s, int bad, __m128i a, __m128i b) { return ms_v(spu__rz_fa_fix(ms_u(s), bad, ms_u(a), ms_u(b), 0x80000000u)); }
MSC ms_cfs(__m128i a, __m128i b) { const __m128i s = MS_Z(MS_FS(a, b)); return __builtin_expect(!MS_BIG(_mm_and_si128(s, _mm_set1_epi32(0x7FFFFFFF))), 1) ? s : ms_yfs(s, spu__rz_big(MS_PS(s)), a, b); }
MSX ms_xfs(__m128i a, __m128i b) { return ms_cfs(a, b); }
MSX ms_yfma(__m128i s, int bad, __m128i a, __m128i b, __m128i c) { return ms_v(spu__rz_fma_fix(ms_u(s), bad, ms_u(a), ms_u(b), ms_u(c), 0, 0)); }
MSC ms_cfma(__m128i a, __m128i b, __m128i c) { const __m128i s = MS_Z(MS_FMA(a, b, c)); return __builtin_expect(!MS_BIG(_mm_and_si128(s, _mm_set1_epi32(0x7FFFFFFF))), 1) ? s : ms_yfma(s, spu__rz_big(MS_PS(s)), a, b, c); }
MSX ms_xfma(__m128i a, __m128i b, __m128i c) { return ms_cfma(a, b, c); }
MSX ms_yfms(__m128i s, int bad, __m128i a, __m128i b, __m128i c) { return ms_v(spu__rz_fma_fix(ms_u(s), bad, ms_u(a), ms_u(b), ms_u(c), 0, 0x80000000u)); }
MSC ms_cfms(__m128i a, __m128i b, __m128i c) { const __m128i s = MS_Z(MS_FMS(a, b, c)); return __builtin_expect(!MS_BIG(_mm_and_si128(s, _mm_set1_epi32(0x7FFFFFFF))), 1) ? s : ms_yfms(s, spu__rz_big(MS_PS(s)), a, b, c); }
MSX ms_xfms(__m128i a, __m128i b, __m128i c) { return ms_cfms(a, b, c); }
MSX ms_yfnms(__m128i s, int bad, __m128i a, __m128i b, __m128i c) { return ms_v(spu__rz_fma_fix(ms_u(s), bad, ms_u(a), ms_u(b), ms_u(c), 0x80000000u, 0)); }
MSC ms_cfnms(__m128i a, __m128i b, __m128i c) { const __m128i s = MS_Z(MS_FNMS(a, b, c)); return __builtin_expect(!MS_BIG(_mm_and_si128(s, _mm_set1_epi32(0x7FFFFFFF))), 1) ? s : ms_yfnms(s, spu__rz_big(MS_PS(s)), a, b, c); }
MSX ms_xfnms(__m128i a, __m128i b, __m128i c) { return ms_cfnms(a, b, c); }
#define MS_INT(c) __builtin_expect((c)->int_enable && ((c)->event_status & (c)->event_mask), 0)
#ifdef MS_MERGE_TEST
#define MS_BACK(c, RET) 0
#define MS_IMG(c, i) spu_img_restore(c, i)
#else
#define MS_IMG(c, i) (c)->image_id = (c)->module_img_a00 ? (c)->module_img_a00 : (i)
#define MS_BACK(c, RET) __builtin_expect((((c)->pc ^ (RET)) & SPU_LS_MASK) == 0 && (!(c)->ms_tramp || (c)->ms_tramp == spu_indirect_branch) && (c)->host_depth < 200u, 1)
#endif
#define MS_CALL(c, RET, ...) do { const int32_t _si = (int32_t)(c)->image_id; const uint32_t _dr = (c)->drain_ret_pc; (c)->drain_ret_pc = (RET); (c)->host_depth++; __VA_ARGS__; \\
        if (MS_BACK(c, RET)) (c)->ms_tramp = 0; else spu_drain_call(c, RET); \\
        (c)->host_depth--; (c)->drain_ret_pc = _dr; MS_IMG(c, _si); } while (0)
#endif
'''
decl='\n'.join('static void %s(__attribute__((noescape)) spu_context* __restrict__ ctx, unsigned e);'%GN[g] for g in range(len(G)))
wrap='\n'.join('void %s(__attribute__((noescape)) spu_context* __restrict__ ctx) { if (__builtin_expect(!ctx->steps, 0)) ctx->steps = 1; %s(ctx, %d); }'%(n,GN[gid[n]],idx[n]) for n in order)
tail='\n'.join(L[last+1:])
# functions that only return ('bi $r0'), reached through a pointer: the lifter never saw them, and each call went through a one-instruction interpreter
stubs=[]; reg=os.path.join(os.path.dirname(os.path.dirname(sys.argv[1])),'jobmods_register.c'); mod=re.match(r'(\w+)_spu_func_',order[0])[1]
if os.path.exists(reg):
    R=open(reg).read(); m=re.search(r'seg = \{(0x[0-9A-Fa-f]+)u, sizeof (code_\d+), \2\};\s*spu_begin_image\(\d+\); %s_spu_recomp_register'%mod,R)
    if m:
        c=re.search(r'%s\[\d+\] = \{(.*?)\};'%m[2],R,re.S)[1]; B=bytes(int(x,0) for x in re.findall(r'0x[0-9A-Fa-f]+|\d+',c)); base=int(m[1],16); have=set(a for a,_ in F.values())
        stubs=[base+x for x in range(0,len(B)-3,4) if B[x:x+4]==b'\x35\0\0\0' and base+x not in have]
if stubs:
    wrap+='\nstatic void %s_ms_return(__attribute__((noescape)) spu_context* __restrict__ ctx) { SPU_RET(ctx); }'%mod
    a='    { 0, NULL, NULL }'; assert tail.count(a)==1; tail=tail.replace(a,''.join('    { 0x%08Xu, %s_ms_return, "return" },\n'%(x,mod) for x in stubs)+a)
mid=L[first:last+1]; keep=[]; inside=False   # anything between the functions (comments) goes
open(sys.argv[2],'w',encoding='utf-8',newline='\n').write('\n'.join(L[:first])+'\n'+head+decl+'\n'+'\n\n'.join(out)+'\n\n'+wrap+'\n'+tail)
stat.sort(reverse=True); print('%d pieces -> %d functions, %d empty ones added; largest (statements, pieces): %s'%(len(order),len(G),len(stubs),stat[:6]))
