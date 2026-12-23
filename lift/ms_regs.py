"""usage: ms_regs.py <src ppu dir> <dst ppu dir> <EBOOT.elf>     the lifted PPU code with the console's registers as local variables

The lifter keeps all registers in a structure, so every function stores and reloads everything around each call, saves and restores the
registers its caller owns twice, and builds whole condition registers. Here:
  - pieces of one function the lifter cut apart (reached only by a jump) are put back together
  - which registers a call really needs, may change and hands back is worked out over the whole program; only those go through the structure
  - registers a function must hand back unchanged are plain locals: its saving and restoring of them goes away
  - condition fields are eight small locals; jumps to another function are direct
Nothing else about the calculations changes. Functions with setjmp/longjmp keep the structure form.
"""
import collections, os, pickle, re, struct, sys, time
S, D, ELF = sys.argv[1:4]; os.makedirs(D, exist_ok=True); T0 = time.time()
def say(*a): print('[%5.0fs]' % (time.time() - T0), *a, flush=True)

# ---- registers: g0-31, f0-31, v0-31, c0-7 (condition field at bit 4n: cr7 = c0 ... cr0 = c7), xer (only CA is ever set), ctr
def bit(k): return 1 << k
G = lambda n: 1 << n
F = lambda n: 1 << (32 + n)
V = lambda n: 1 << (64 + n)
C = lambda n: 1 << (96 + n)
XER, CTR = 1 << 104, 1 << 105
def rng(f, a, b): return sum(f(i) for i in range(a, b + 1))
NV = rng(G, 14, 31) | rng(F, 14, 31) | rng(V, 20, 31) | C(3) | C(4) | C(5)
FIX = G(1) | G(2) | G(13)
ALL = (1 << 106) - 1
VOL = ALL & ~NV & ~FIX
CRS = rng(C, 0, 7)
NOCR = ~CRS
ARGS = FIX | rng(G, 3, 12) | rng(F, 1, 13) | rng(V, 2, 13)
HLE_IN = FIX | rng(G, 3, 12) | rng(F, 1, 13)
RET = G(3) | G(4) | F(1) | F(2) | V(2)
NAMES = ['g%d' % i for i in range(32)] + ['f%d' % i for i in range(32)] + ['v%d' % i for i in range(32)] + ['c%d' % i for i in range(8)] + ['xer', 'ctr']
def bits(m):
    while m: l = m & -m; yield l.bit_length() - 1; m ^= l
def show(m): return ' '.join(NAMES[i] for i in bits(m))

# ---- one statement: text with locals, what it reads, what it surely writes
RG = re.compile(r'ctx->(gpr|fpr)\[(\d+)\]'); RV = re.compile(r'&ctx->vr\[(\d+)\]')
CMP = re.compile(r'ctx->cr = \(ctx->cr & ~\(0xFu << (\d+)\)\) \| \(cr_val << \1\);')
REC = 'ctx->cr = (ctx->cr & 0x0FFFFFFFu) | (_c << 28);'
C6 = 'ctx->cr = (ctx->cr & ~0xF0u) | (_c6 << 4);'
TST = re.compile(r'\(\(ctx->cr >> (\d+)\) & 1\)')
LOG = re.compile(r'^\{ uint32_t a = \(ctx->cr >> \(31 - (\d+)\)\) & 1; uint32_t b = \(ctx->cr >> \(31 - (\d+)\)\) & 1; ctx->cr = \(ctx->cr & ~\(1u << \(31 - (\d+)\)\)\) \| \((.*) << \(31 - \3\)\); \}$')
MCRF = re.compile(r'^\{ uint32_t field = \(ctx->cr >> (\d+)\) & 0xF; ctx->cr = \(ctx->cr & ~\(0xFu << (\d+)\)\) \| \(field << \2\); \}$')
MFOC = re.compile(r'^ctx->gpr\[(\d+)\] = ctx->cr & 0x([0-9A-F]{8})u;$'); MFCR = re.compile(r'^ctx->gpr\[(\d+)\] = ctx->cr;$')
MTCRF = re.compile(r'^ctx->cr = \(ctx->cr & 0x([0-9A-F]{8})u\) \| \(\(uint32_t\)ctx->gpr\[(\d+)\] & 0x([0-9A-F]{8})u\);$'); MTCR = re.compile(r'^ctx->cr = \(uint32_t\)ctx->gpr\[(\d+)\];$')
STCX = 'ctx->cr = (ctx->cr & ~(0xFu << 28)) | (_sc ? (2u << 28) : 0u) | ((ctx->xer >> 31) << 28);'
P = r'&ctx->vr\[(\d+)\]'
VEC = [
 (re.compile(r'^\{ uint32_t\* d = \(uint32_t\*\)' + P + r'; uint32_t val = \(\(uint32_t\*\)' + P + r'\)\[(\d)\]; d\[0\] = d\[1\] = d\[2\] = d\[3\] = val; \}$'), 'mv_splt', 2, 1),
 (re.compile(r'^\{ uint8_t tmp\[32\]; memcpy\(tmp, ' + P + r', 16\); memcpy\(tmp\+16, ' + P + r', 16\); memcpy\(' + P + r', tmp \+ (\d+), 16\); \}$'), 'mv_sldoi', 3, 1),
 (re.compile(r'^\{ uint8_t\* a = \(uint8_t\*\)' + P + r'; uint8_t\* b = \(uint8_t\*\)' + P + r'; uint8_t\* c = \(uint8_t\*\)' + P + r'; uint8_t\* d = \(uint8_t\*\)' + P + r'; uint8_t tmp\[16\]; for \(int i = 0; i < 16; i\+\+\) \{ uint8_t sel = c\[i\] & 0x1F; tmp\[i\] = \(sel < 16\) \? a\[sel\] : b\[sel - 16\]; \} memcpy\(d, tmp, 16\); \}$'), 'mv_perm', 4, 0),
 (re.compile(r'^\{ uint64_t\* d = \(uint64_t\*\)' + P + r'; uint64_t\* a = \(uint64_t\*\)' + P + r'; uint64_t\* b = \(uint64_t\*\)' + P + r'; d\[0\] = a\[0\] \^ b\[0\]; d\[1\] = a\[1\] \^ b\[1\]; \}$'), 'mv_xor', 3, 0),
 (re.compile(r'^\{ uint64_t\* d = \(uint64_t\*\)' + P + r'; uint64_t\* a = \(uint64_t\*\)' + P + r'; uint64_t\* b = \(uint64_t\*\)' + P + r'; d\[0\] = a\[0\] \| b\[0\]; d\[1\] = a\[1\] \| b\[1\]; \}$'), 'mv_or', 3, 0),
 (re.compile(r'^\{ uint64_t\* d=\(uint64_t\*\)' + P + r'; uint64_t\* a=\(uint64_t\*\)' + P + r'; uint64_t\* b=\(uint64_t\*\)' + P + r'; for\(int i=0;i<2;i\+\+\) d\[i\]=a\[i\]&b\[i\]; \}$'), 'mv_and', 3, 0),
 (re.compile(r'^\{ uint64_t\* d=\(uint64_t\*\)' + P + r'; uint64_t\* a=\(uint64_t\*\)' + P + r'; uint64_t\* b=\(uint64_t\*\)' + P + r'; d\[0\]=a\[0\]&~b\[0\]; d\[1\]=a\[1\]&~b\[1\]; \}$'), 'mv_andc', 3, 0),
 (re.compile(r'^\{ uint64_t\* d=\(uint64_t\*\)' + P + r'; uint64_t\* a=\(uint64_t\*\)' + P + r'; uint64_t\* b=\(uint64_t\*\)' + P + r'; uint64_t\* c=\(uint64_t\*\)' + P + r'; d\[0\]=\(a\[0\]&~c\[0\]\)\|\(b\[0\]&c\[0\]\); d\[1\]=\(a\[1\]&~c\[1\]\)\|\(b\[1\]&c\[1\]\); \}$'), 'mv_sel', 4, 0),
 (re.compile(r'^\{ uint32_t\* d=\(uint32_t\*\)' + P + r'; uint32_t\* a=\(uint32_t\*\)' + P + r'; uint32_t\* b=\(uint32_t\*\)' + P + r'; uint32_t t\[4\]; t\[0\]=a\[0\]; t\[1\]=b\[0\]; t\[2\]=a\[1\]; t\[3\]=b\[1\]; memcpy\(d, t, 16\); \}$'), 'mv_mrgh', 3, 0),
 (re.compile(r'^\{ uint32_t\* d=\(uint32_t\*\)' + P + r'; uint32_t\* a=\(uint32_t\*\)' + P + r'; uint32_t\* b=\(uint32_t\*\)' + P + r'; uint32_t t\[4\]; t\[0\]=a\[2\]; t\[1\]=b\[2\]; t\[2\]=a\[3\]; t\[3\]=b\[3\]; memcpy\(d, t, 16\); \}$'), 'mv_mrgl', 3, 0),
]
LVSL = re.compile(r'^\{ uint8_t b = \(uint8_t\)\(\((.*)\) & 0xF\); for \(int i = 0; i < 16; i\+\+\) \(\(uint8_t\*\)' + P + r'\)\[i\] = b \+ i; \}$')
FASTV = {n: 'mv_' + n[5:] for n in ('vmx_vmaddfp', 'vmx_vnmsubfp', 'vmx_vaddfp', 'vmx_vsubfp', 'vmx_vmaxfp', 'vmx_vminfp', 'vmx_vrefp', 'vmx_vrsqrtefp', 'vmx_vcmpeqfp', 'vmx_vcmpgefp', 'vmx_vcmpgtfp', 'vmx_vcmpequw')}
odd_lines = collections.Counter()
def vecs(s):
    """reads and writes of vector registers of a statement that was not one of the known forms"""
    ms = list(RV.finditer(s))
    if not ms: return 0, 0
    m = re.match(r'^(?:\(void\)|\{ uint32_t _c6 = )?(vmx_\w+)\(', s)
    if m:
        d = V(int(ms[0][1])); u = 0
        for x in ms[1:]: u |= V(int(x[1]))
        return u, d
    u = d = 0
    for x in ms:
        n = V(int(x[1])); pre = s[:x.start()]; post = s[x.end():]
        if pre.endswith('vm_raw_ld16(') or re.search(r'\* d ?= ?\((?:const )?uint\d+_t\*\)$', pre) or pre.endswith('memset(') or pre.endswith('ppu_vstu4(') or (pre.endswith('memcpy(') and re.match(r', (d|tmp)\b', post)) or (pre.endswith('((uint8_t*)') and post.startswith(')[i] = ')): d |= n
        else: u |= n
    return u, d
cache = {}
def stmt(s):
    """text, uses, sure writes, writes; keeps ctx-> forms for registers that stay in the structure"""
    r = cache.get(s)
    if r is None: r = cache[s] = stmt_(s)
    return r
def stmt_(s):
    u = d = 0; t = s
    for rx, name, nv, imm in VEC:
        m = rx.match(s)
        if m:
            r = [int(x) for x in m.groups()]
            if name == 'mv_sldoi': r = [r[2], r[0], r[1], r[3]]
            if name == 'mv_perm': r = [r[3], r[0], r[1], r[2]]
            d = V(r[0])
            for x in r[1:nv]: u |= V(x)
            if name == 'mv_xor' and r[0] == r[1] == r[2] or name == 'mv_xor' and r[1] == r[2]: return 'v%d = {};' % r[0], 0, d, d
            if name == 'mv_or' and r[1] == r[2]: return ('v%d = v%d;' % (r[0], r[1])) if r[0] != r[1] else ';', u, d, d
            return '%s(%s%s);' % (name, ', '.join('&v%d' % x for x in r[:nv]), ', %d' % r[nv] if imm else ''), u, d, d
    m = LVSL.match(s)
    if m:
        e = m[1]; u = sum(set(G(int(x[2])) for x in RG.finditer(e))); return 'mv_lvsl(&v%s, %s);' % (m[2], RG.sub(lambda x: 'g' + x[2], e)), u, V(int(m[2])), V(int(m[2]))
    # condition register
    m = MCRF.match(s)
    if m: a, b = int(m[1]) // 4, int(m[2]) // 4; return 'c%d = c%d;' % (b, a), C(a), C(b), C(b)
    m = LOG.match(s)
    if m:
        a, b, o = (31 - int(m[k]) for k in (1, 2, 3)); e = m[4]
        return '{ uint32_t a = (c%d >> %d) & 1; uint32_t b = (c%d >> %d) & 1; c%d = (c%d & ~%du) | (%s << %d); }' % (a // 4, a % 4, b // 4, b % 4, o // 4, o // 4, 1 << (o % 4), e, o % 4), C(a // 4) | C(b // 4) | C(o // 4), C(o // 4), C(o // 4)
    m = MFOC.match(s)
    if m:
        k = [n for n in range(8) if int(m[2], 16) >> (4 * n) & 15]; assert sum(15 << (4 * n) for n in k) == int(m[2], 16)
        return 'g%s = %s;' % (m[1], ' | '.join('((uint32_t)c%d << %d)' % (n, 4 * n) for n in k)), sum(C(n) for n in k), G(int(m[1])), G(int(m[1]))
    m = MFCR.match(s)
    if m: return 'g%s = %s;' % (m[1], ' | '.join('((uint32_t)c%d << %d)' % (n, 4 * n) for n in range(8))), CRS, G(int(m[1])), G(int(m[1]))
    m = MTCRF.match(s)
    if m:
        k = [n for n in range(8) if int(m[3], 16) >> (4 * n) & 15]; assert int(m[1], 16) ^ int(m[3], 16) == 0xFFFFFFFF and sum(15 << (4 * n) for n in k) == int(m[3], 16)
        x = sum(C(n) for n in k); return ' '.join('c%d = ((uint32_t)g%s >> %d) & 15;' % (n, m[2], 4 * n) for n in k), G(int(m[2])), x, x
    m = MTCR.match(s)
    if m: return ' '.join('c%d = ((uint32_t)g%s >> %d) & 15;' % (n, m[1], 4 * n) for n in range(8)), G(int(m[1])), CRS, CRS
    m = CMP.search(t)
    if m: n = int(m[1]) // 4; assert int(m[1]) % 4 == 0; t = t.replace(m[0], 'c%d = cr_val;' % n); d |= C(n)
    if REC in t: t = t.replace(REC, 'c7 = _c;'); d |= C(7)
    if C6 in t: t = t.replace(C6, 'c1 = _c6;'); d |= C(1)
    if STCX in t: t = t.replace(STCX, 'c7 = _sc ? 2u : 0u;'); d |= C(7)
    def tst(m):
        nonlocal u; n = int(m[1]); u |= C(n // 4); return '((c%d >> %d) & 1)' % (n // 4, n % 4)
    t = TST.sub(tst, t)
    if 'ctx->cr' in t: raise SystemExit('unknown condition form: ' + s)
    t = t.replace('((ctx->xer >> 31) & 1u)', '0u')
    if 'ctx->xer' in t:
        first = re.search(r'ctx->xer = \(ctx->xer & ~\(1u << 29\)\) \| ', t)
        if '&ctx->xer' in t or first:
            d |= XER; k = t.replace(first[0], '') if first else t.replace('&ctx->xer', '')
            if first: t = t.replace(first[0], 'xer = ')
            if 'ctx->xer' in k: u |= XER
            t = t.replace('ppc_sraw(&ctx->xer', 'mr_sraw(&xer').replace('ppc_srad(&ctx->xer', 'mr_srad(&xer')
        else: raise SystemExit('unknown xer form: ' + s)
        t = t.replace('ctx->xer', 'xer')
    vu, vd = vecs(s); u |= vu; d |= vd
    cond = s.startswith('if (')
    for m in RG.finditer(s):
        r = (G if m[1] == 'gpr' else F)(int(m[2])); post = s[m.end():]; pre = s[:m.start()]
        if re.match(r' = (?!=)', post): d |= r; u |= r if cond else 0
        elif re.match(r' [+|]= ', post): d |= r; u |= r
        elif pre.endswith('memcpy(&'): d |= r
        else: u |= r
    if '--ctx->ctr' in s or '--ctr' in s: u |= CTR; d |= CTR
    elif re.search(r'ctx->ctr = ', s): d |= CTR
    elif 'ctx->ctr' in s: u |= CTR
    t = RG.sub(lambda m: m[1][0] + m[2], t); t = RV.sub(r'&v\1', t); t = t.replace('ctx->ctr', 'ctr')
    m = re.match(r'^(\(void\)|\{ uint32_t _c6 = )?(vmx_\w+)\((.*)$', t)
    if m and m[2] in FASTV: t = (m[1] or '') + FASTV[m[2]] + '(' + m[3].replace(', ctx->vscr)', ')', 1)
    if re.search(r'ctx->(?!lr\b|reserve_|fpscr|vscr|vrsave)', t) or re.search(r'ctx->(gpr|fpr|vr)\[', t): raise SystemExit('unknown form: ' + s + '\n -> ' + t)
    if re.search(r'\bctx\b(?!->)', t) and not t.startswith('{ uint64_t _v; memcpy(&_v, &f'): odd_lines[t[:90]] += 1
    return t, u, d, d

# ---- read the lifted files
FN = re.compile(r'^(__attribute__\(\(optnone, noinline\)\) )?void func_([0-9A-F]{8})\(__attribute__\(\(noescape\)\) ppu_context\* __restrict__ ctx\) \{$')
files, body, home = {}, {}, {}; opaque = set()
for f in sorted(os.listdir(S)):
    if not re.match(r'ppu_recomp\.cpp_\d+\.cpp$', f): continue
    out = []; cur = None
    for l in open(S + '/' + f, encoding='utf-8'):
        l = l.rstrip('\n')
        if cur is None:
            m = FN.match(l)
            if m: a = int(m[2], 16); cur = body[a] = []; home[a] = f; out.append(a); opaque.add(a) if m[1] else 0
            else: out.append(l)
        elif l == '}': cur = None
        else:
            s = l.strip()
            if s and s != 'PPU_MM_SNAP' and not re.match(r'^/\*.*\*/;?$', s): cur.append(s)
            if 'ms_host_longjmp' in s: opaque.add(a)
    files[f] = out
say(len(body), 'functions,', sum(map(len, body.values())), 'statements')

# ---- parse
TR = re.compile(r'^\{ g_trampoline_fn = \(void\(\*\)\(void\*\)\)func_([0-9A-F]{8}); return; \}$'.replace(')func', r')func'))
CTR_ = re.compile(r'^if \((.*)\) \{ g_trampoline_fn = \(void\(\*\)\(void\*\)\)func_([0-9A-F]{8}); return; \}$'); CGO = re.compile(r'^if \((.*)\) goto loc_([0-9A-F]{8});$'); CRET = re.compile(r'^if \((.*)\) return;$')
CALL = re.compile(r'^(\{ ms60_state m6; ms60_begin\(&m6\); )?ctx->lr = 0x([0-9A-F]{8}); (func_([0-9A-F]{8})|ps3_indirect_call)\(ctx\); DRAIN_TRAMPOLINE\(ctx\);( ms60_end\(&m6\); \})?$')
LAB = re.compile(r'^loc_([0-9A-F]{8}):$'); CASE = re.compile(r'case 0x([0-9A-F]{8})u: (?:goto loc_([0-9A-F]{8});|\{ g_trampoline_fn = \(void\(\*\)\(void\*\)\)func_([0-9A-F]{8}); return; \})')
RECS = re.compile(r'^(ctx->gpr\[\d+\] = .*?;) (\{ int64_t _r = .*\})$'); STDU = re.compile(r'^vm_write64\(ctx->gpr\[1\] \+ -0x([0-9A-F]+), ctx->gpr\[1\]\); ctx->gpr\[1\] \+= -0x\1;$')
parsed = {}; blcalled = set()
for a, b in body.items():
    ops = []
    for s in b:
        m = LAB.match(s)
        if m: ops.append(('L', int(m[1], 16))); continue
        if s == 'return;': ops.append(('X',)); continue
        m = TR.match(s)
        if m: ops.append(('T', int(m[1], 16))); continue
        if s.startswith('goto loc_'): ops.append(('J', int(s[9:17], 16))); continue
        if s.startswith('if ('):
            m = CGO.match(s)
            if m: ops.append(('B', m[1], int(m[2], 16))); continue
            m = CTR_.match(s)
            if m: ops.append(('BT', m[1], int(m[2], 16))); continue
            m = CRET.match(s)
            if m: ops.append(('BX', m[1])); continue
        m = CALL.match(s)
        if m:
            t = int(m[4], 16) if m[4] else 'IND'; ops.append(('C', t, m[2], m[1] or '', m[5] or '')); blcalled.add(t); continue
        if s.startswith('switch ('):
            cs = [(int(x[1], 16), int(x[2], 16) if x[2] else None, int(x[3], 16) if x[3] else None) for x in CASE.finditer(s)]
            assert re.sub(CASE, '', s).replace(' ', '') in ('switch((uint32_t)ctx->ctr){default:ps3_indirect_call(ctx);return;}return;', 'switch((uint32_t)ctx->ctr){default:ps3_indirect_call(ctx);return;}'), s[-200:]
            ops.append(('SW', cs)); continue
        if s.startswith('ps3_hle_call('): ops.append(('H', s[:s.index(';') + 1])); continue
        if s == 'lv2_syscall(ctx);': ops.append(('C', 'SYS', None, '', '')); continue
        if 'setjmp' in s or 'longjmp' in s:
            for x in re.findall(r'func_([0-9A-F]{8})\(', s): blcalled.add(int(x, 16))
            ops.append(('O', s)); assert a in opaque; continue
        assert 'g_trampoline_fn' not in s and 'DRAIN' not in s and 'return' not in s and 'ps3_indirect' not in s, s
        m = RECS.match(s)
        if m: ops.append(('S', m[1])); ops.append(('S', m[2])); continue
        ops.append(('S', s))
    if not ops or ops[-1][0] not in 'XTJHSW': ops.append(('X',))
    parsed[a] = ops
del body
# ---- entries: called with bl, or named by a function descriptor in the data
e = open(ELF, 'rb').read(); phoff = struct.unpack_from('>Q', e, 32)[0]; phn = struct.unpack_from('>H', e, 56)[0]; entry = {x for x in blcalled if isinstance(x, int)}; opd = set()
for i in range(phn):
    pt, fl, off, va, pa, fsz, msz, al = struct.unpack_from('>IIQQQQQQ', e, phoff + 56 * i)
    if pt != 1: continue
    w = struct.unpack_from('>%dI' % (fsz // 4), e, off)
    for k in range(len(w) - 1):
        if w[k] in parsed and w[k + 1] in (0xDF9068, 0xE08F7C): opd.add(w[k])
ent = struct.unpack_from('>Q', e, 24)[0]; opd.add(ent if ent in parsed else min(parsed)); entry |= opd
ep = struct.unpack_from('>I', e, [o + ent - v for (pt, fl, o, v, p, fs, ms, al) in [struct.unpack_from('>IIQQQQQQ', e, phoff + 56 * i) for i in range(phn)] if pt == 1 and v <= ent < v + fs][0])[0]
if ep in parsed: opd.add(ep); entry.add(ep)
say('entries', len(entry), 'of them by descriptor', len(opd), 'pieces', len(parsed) - len(entry), 'bl targets missing', len([x for x in entry if x not in parsed]))

# ---- put functions back together
def tails(ops):
    for o in ops:
        if o[0] == 'T': yield o[1]
        elif o[0] == 'BT': yield o[2]
        elif o[0] == 'SW':
            for c in o[1]:
                if c[2] is not None: yield c[2]
forced = set()     # entries that must be copied into whoever jumps to them (found below)
class Fn: pass
def build(a):
    """flat list of blocks: [label, ops, successors]; labels are (body, address)"""
    order = [a]; seen = {a}; i = 0
    while i < len(order):
        for t in tails(parsed[order[i]]):
            if t not in seen and t in parsed and (t not in entry or t in forced): seen.add(t); order.append(t)
        i += 1
    blocks = {}; cur = None
    def new(l): nonlocal cur; cur = blocks[l] = [l, [], []]
    n = 0
    def go(k, t):    # where a jump to function t leads
        return (t, 0) if t in seen else None
    for k in order:
        prev = None; new((k, 0))
        for o in parsed[k]:
            if cur is None and o[0] != 'L': continue              # nothing reaches it
            op = o[0]
            if op == 'L':
                l = (k, o[1]); p = cur; new(l)
                if p is not None: p[1].append(('J', l)); p[2] = [l]
            elif op == 'J': l = (k, o[1]); cur[1].append(('J', l)); cur[2] = [l]; cur = None
            elif op in ('B', 'BT'):
                t = (k, o[2]) if op == 'B' else go(k, o[2]); n += 1; nx = (k, -n)
                if t: cur[1].append(('B', o[1], t, nx)); cur[2] = [t, nx]
                else: cur[1].append(('BXT', o[1], o[2], nx)); cur[2] = [nx]
                new(nx)
            elif op == 'BX': n += 1; nx = (k, -n); cur[1].append(('BX', o[1], nx)); cur[2] = [nx]; new(nx)
            elif op == 'T':
                t = go(k, o[1])
                if t: cur[1].append(('J', t)); cur[2] = [t]
                else: cur[1].append(('T', o[1]))
                cur = None
            elif op == 'SW':
                cs = [(c[0], (k, c[1]) if c[1] is not None else go(k, c[2]), c[2]) for c in o[1]]; cur[1].append(('SW', cs)); cur[2] = [c[1] for c in cs if c[1]]; cur = None
            elif op in ('X', 'H'): cur[1].append(o); cur = None
            else: cur[1].append(o)
    # reachable only
    st = [(a, 0)]; r = set(st)
    while st:
        for s in blocks[st.pop()][2]:
            if s not in r:
                if s not in blocks: raise SystemExit('no label %s in %08X' % (s, a))
                r.add(s); st.append(s)
    x = Fn(); x.a = a; x.b = {l: v for l, v in blocks.items() if l in r}; x.opaque = any(k in opaque for k in order); x.order = [l for l in blocks if l in r]; return x

SAVEG = re.compile(r'^vm_write64\(ctx->gpr\[1\] \+ (-?0x[0-9A-F]+), ctx->gpr\[(\d+)\]\);$'); SAVEF = re.compile(r'^\{ uint64_t tmp; memcpy\(&tmp, &ctx->fpr\[(\d+)\], 8\); vm_write64\(ctx->gpr\[1\] \+ (-?0x[0-9A-F]+), tmp\); \}$')
SAVEV = re.compile(r'^\{ uint64_t ea = \(\(ctx->gpr\[1\] \+ ctx->gpr\[(\d+)\]\)\) & ~0xFULL; vm_raw_st16\(ea, &ctx->vr\[(\d+)\]\); \}$'); LOADV = re.compile(r'^\{ uint64_t ea = \(\(ctx->gpr\[1\] \+ ctx->gpr\[(\d+)\]\)\) & ~0xFULL; vm_raw_ld16\(&ctx->vr\[(\d+)\], ea\); \}$')
LOADG = re.compile(r'^ctx->gpr\[(\d+)\] = vm_read64\(ctx->gpr\[1\] \+ (-?0x[0-9A-F]+)\);$'); LOADF = re.compile(r'^\{ uint64_t tmp = vm_read64\(ctx->gpr\[1\] \+ (-?0x[0-9A-F]+)\); memcpy\(&ctx->fpr\[(\d+)\], &tmp, 8\); \}$')
CSI = re.compile(r'^uint64_t _cs_(\d+) = (.*);$'); CSR = re.compile(r'^ctx->gpr\[(\d+)\] = _cs_(\d+);$'); LI_ = re.compile(r'^ctx->gpr\[(\d+)\] = \(int64_t\)\(int32_t\)\((-?0x[0-9A-F]+|-?\d+)\);$'); ADDSP = re.compile(r'^ctx->gpr\[1\] = ctx->gpr\[1\] \+ \(int64_t\)\((-?0x[0-9A-F]+)\);$')
SPREF = re.compile(r'vm_(read|write)\d+\(ctx->gpr\[1\] \+ (-?0x[0-9A-F]+)')
# op forms after this: ['S', text, use, def, tag]  tag: None | ('save', reg bit, slot) | ('back', reg bit, slot or None) | ('csi', reg bit) | 'lrget' | 'lrset' | 'load'
def lower(x):
    for l in x.order:
        ops = x.b[l][1]; out = []
        for o in ops:
            if o[0] == 'S':
                s = o[1]; m = CSI.match(s)
                if m:
                    n = int(m[1]); t, u, d, _ = stmt(m[2] + ';'); k = '_cs_%d_%X' % (n, l[0]); out.append(['S', '%s = %s' % (k, t), u, 0, ('csi', G(n), k)]); continue
                m = CSR.match(s)
                if m and m[1] == m[2]: n = int(m[1]); k = '_cs_%d_%X' % (n, l[0]); out.append(['S', 'g%d = %s;' % (n, k), 0, G(n), ('back', G(n), 'cs')]); continue
                m = re.match(r'^ctx->gpr\[(\d+)\] = ctx->lr;$', s)
                if m: out.append(['S', 'g%s = ctx->lr;' % m[1], 0, G(int(m[1])), 'lrget']); continue
                m = re.match(r'^ctx->lr = ctx->gpr\[(\d+)\];$', s)
                if m: out.append(['S', 'ctx->lr = g%s;' % m[1], G(int(m[1])), 0, 'lrset']); continue
                m = re.match(r'^\{ uint64_t ea = ctx->gpr\[(\d+)\]; uint32_t n = (\d+), rt = (\d+); for ', s)
                if m:        # lswi / stswi: a run of registers by number
                    regs = [(int(m[3]) + k) & 31 for k in range((int(m[2]) + 3) // 4)]; mask = sum(G(r) for r in set(regs)); ld = 'vm_read8' in s
                    t = s.replace('ctx->gpr[%s];' % m[1], 'g%s;' % m[1], 1)
                    if ld: out.append(['S', t + ' ' + ' '.join('g%d = ctx->gpr[%d];' % (r, r) for r in regs), G(int(m[1])), mask, None])
                    else: out.append(['S', ' '.join('ctx->gpr[%d] = g%d;' % (r, r) for r in regs) + ' ' + t, G(int(m[1])) | mask, 0, None])
                    assert not mask & (NV | FIX), s; continue
                t, u, d, _ = stmt(s); tag = None
                if t == ';': continue
                if re.match(r'^(g\d+ = (\(int64_t\)\(int32_t\))?vm_read\d+\([^()]*(\([^()]*\))?[^()]*\);|\{ uint(32|64)_t tmp = vm_read(32|64)\([^;]*; (float ftmp; memcpy\(&ftmp, &tmp, 4\); f\d+ = ftmp;|memcpy\(&f\d+, &tmp, 8\);) \})$', t): tag = 'load'
                out.append(['S', t, u, d, tag, s])
            elif o[0] in ('B', 'BX', 'BXT'):
                t, u, d, _ = stmt('if (' + o[1] + ')'); out.append([o[0], t[4:-1], u, d] + list(o[2:]))
            else: out.append(list(o))
        x.b[l][1] = out
    x.preds = collections.defaultdict(list)
    for l in x.order:
        for s in x.b[l][2]: x.preds[s].append(l)

def saves(x):
    """marks the saving and restoring of registers that belong to the caller; decides which of them this function can keep to itself"""
    # stack pointer against its value on entry, registers written so far, registers that still hold the return address
    st = {x.order[0]: (0, 0, 0)}; work = [x.order[0]]
    x.odd = False
    def step(l, mark):
        off, wr, lr = st[l]; const = {}
        for o in x.b[l][1]:
            k = o[0]
            if k == 'S':
                raw = o[5] if len(o) > 5 else None
                if mark and raw:
                    m = SAVEG.match(raw)
                    if m:
                        r = G(int(m[2]))
                        if r & NV and not wr & r and off is not None: o[4] = ('save', r, off + int(m[1], 16))
                        elif r & lr: o[4] = 'lrsave'
                    m = SAVEF.match(raw)
                    if m and F(int(m[1])) & NV and not wr & F(int(m[1])) and off is not None: o[4] = ('save', F(int(m[1])), off + int(m[2], 16))
                    m = SAVEV.match(raw)
                    if m and V(int(m[2])) & NV and not wr & V(int(m[2])) and off is not None and int(m[1]) in const: o[4] = ('save', V(int(m[2])), off + const[int(m[1])])
                    m = LOADG.match(raw)
                    if m and G(int(m[1])) & NV and off is not None: o[4] = ('back', G(int(m[1])), off + int(m[2], 16))
                    m = LOADF.match(raw)
                    if m and F(int(m[2])) & NV and off is not None: o[4] = ('back', F(int(m[2])), off + int(m[1], 16))
                    m = LOADV.match(raw)
                    if m and V(int(m[2])) & NV and off is not None and int(m[1]) in const: o[4] = ('back', V(int(m[2])), off + const[int(m[1])])
                    if o[4] is None or o[4] == 'load' or o[4] == 'lrsave':
                        m = SPREF.search(raw)
                        if m and off is not None: x.touch[off + int(m[2], 16)] += 1
                        elif m: x.touch['?'] += 1
                if raw:
                    m = STDU.match(raw)
                    if m: off = None if off is None else off - int(m[1], 16)
                    elif o[3] & G(1):
                        m = ADDSP.match(raw); off = off + int(m[1], 16) if m and off is not None else None
                    m = LI_.match(raw)
                    for r in list(const):
                        if o[3] & G(r): del const[r]
                    if m: const[int(m[1])] = int(m[2], 0)
                lr = (lr & ~o[3]) | (o[3] if o[4] == 'lrget' else 0)
                if o[4] == 'lrget' or not (isinstance(o[4], tuple) and o[4][0] == 'csi'): wr |= o[3]
            elif k == 'C': wr |= VOL; lr = 0; const = {}
            elif k in ('B', 'BX', 'BXT'): wr |= o[3]
        return off, wr, lr
    while work:
        l = work.pop(); o = step(l, False)
        for s in x.b[l][2]:
            p = st.get(s); q = o if p is None else (o[0] if o[0] == p[0] else None, o[1] | p[1], o[2] & p[2])
            if q != p: st[s] = q; work.append(s)
    x.touch = collections.Counter()
    for l in x.order: step(l, True)
    slots = collections.defaultdict(set)
    for l in x.order:
        for o in x.b[l][1]:
            if o[0] == 'S' and isinstance(o[4], tuple) and o[4][0] == 'save': slots[o[4][1]].add(o[4][2])
    # a load counts as a restore only from the register's own slot
    for l in x.order:
        for o in x.b[l][1]:
            if o[0] == 'S' and isinstance(o[4], tuple) and o[4][0] == 'back' and o[4][2] != 'cs' and o[4][2] not in slots[o[4][1]]: x.touch[o[4][2]] += 1; o[4] = 'load' if o[4][1] < (1 << 64) else None
    # still changed at an exit?
    din = {x.order[0]: 0}; work = [x.order[0]]; atexit = 0
    while work:
        l = work.pop(); d = din[l]
        for o in x.b[l][1]:
            if o[0] == 'S':
                if isinstance(o[4], tuple) and o[4][0] == 'back': d &= ~o[4][1]
                else: d |= o[3] & NV
            elif o[0] in ('X', 'T', 'BX', 'BXT', 'H') or (o[0] == 'SW' and (not o[1] or any(c[1] is None for c in o[1]))): atexit |= d
        for s in x.b[l][2]:
            p = din.get(s); q = d if p is None else p | d
            if q != p: din[s] = q; work.append(s)
    x.dirtyexit = atexit
    # the link register as a spare register (mtlr ... mflr): then everything about it stays
    din = {x.order[0]: 0}; work = [x.order[0]]; x.keeplr = x.opaque
    while work:
        l = work.pop(); d = din[l]
        for o in x.b[l][1]:
            if o[0] == 'S' and o[4] == 'lrset': d = 1
            elif o[0] == 'S' and o[4] == 'lrget' and d: x.keeplr = True
            elif o[0] == 'C': d = 0
        for q in x.b[l][2]:
            if q not in din or d > din[q]: din[q] = d; work.append(q)
    # still on the stack when jumping to another function: that one is going to take them back
    din = {x.order[0]: 0}; work = [x.order[0]]; x.pend = 0; x.pieces = set()
    while work:
        l = work.pop(); d = din[l]
        for o in x.b[l][1]:
            if o[0] == 'S' and isinstance(o[4], tuple): d = d | o[4][1] if o[4][0] == 'save' else d & ~o[4][1] if o[4][0] == 'back' else d
            elif o[0] in ('T', 'BXT') and d: x.pend |= d; x.pieces.add(o[1] if o[0] == 'T' else o[4])
            elif o[0] == 'SW' and d and (not o[1] or any(c[1] is None for c in o[1])): x.pend |= d; x.pieces |= {c[2] for c in o[1] if c[1] is None}
        for q in x.b[l][2]:
            p = din.get(q); n = d if p is None else p | d
            if n != p: din[q] = n; work.append(q)
    x.slots = slots
    # used before written (saving does not count)
    live = entrylive(x, lambda o: 0 if o[0] == 'S' and isinstance(o[4], tuple) and o[4][0] in ('save', 'csi') else o[2], None)
    x.nvin = live & NV & ~(C(3) | C(4) | C(5))
    bad = atexit | live | x.pend
    for r, s in slots.items():
        if any(k in x.touch for k in s) or '?' in x.touch: bad |= r
    wrote = 0
    for l in x.order:
        for o in x.b[l][1]:
            if o[0] == 'S': wrote |= o[3]
            if o[0] == 'S' and isinstance(o[4], tuple): wrote |= o[4][1]
    x.closed = 0 if x.opaque else (wrote & NV & ~bad & ~CRS)

def items(x, use):
    """per block: list of ('s', use, def) and ('c', callee)"""
    r = {}
    for l in x.order:
        it = []; u = d = 0
        for o in x.b[l][1]:
            k = o[0]
            if k in ('S', 'B', 'BX', 'BXT'):
                q = use(o); u |= q & ~d
                if k in ('BX', 'BXT'):
                    it.append(('s', u, d)); it.append(('x',) if k == 'BX' else ('t', o[4])); u = 0; d = o[3]; it.append(('s', 0, o[3])); d = 0; continue
                d |= o[3]
            elif k == 'C': it.append(('s', u, d)); u = d = 0; it.append(('c', o[1], o))
            elif k == 'O': it.append(('s', u, d)); u = d = 0; it.append(('o', o))
            elif k == 'SW':
                u |= CTR & ~d
                if not o[1]: it.append(('s', u, d)); u = d = 0; it.append(('i',))
                for c in o[1]:
                    if c[1] is None: it.append(('s', u, d)); u = d = 0; it.append(('t', c[2]))
            elif k in ('X', 'T', 'H'): it.append(('s', u, d)); u = d = 0; it.append(('x',) if k == 'X' else ('t', o[1]) if k == 'T' else ('h',))
        if u or d: it.append(('s', u, d))
        r[l] = it[::-1]
    return r
def entrylive(x, use, env):
    """live registers at the entry. env = (LI, MD, lo, note) or None: calls count as nothing"""
    it = items(x, use) if env is None else x.items; lin = {l: 0 for l in x.order}; work = list(x.order); inw = set(work)
    LI, MD, lo, note = env or (None, None, 0, None)
    while work:
        l = work.pop(); inw.discard(l); v = 0
        for s in x.b[l][2]: v |= lin[s]
        for i in it[l]:
            k = i[0]
            if k == 's': v = i[1] | (v & ~i[2])
            elif env is None:
                if k == 'c': v &= ~VOL
            elif k == 'c':
                g = i[1]; md = MD(g); note(g, v & md); v = LI(g) | (v & ~md) | (CTR if g == 'IND' else 0)
            elif k == 'x': v |= lo
            elif k == 't': note(i[1], lo); v |= LI(i[1]) | lo
            elif k == 'i': note('IND', lo); v |= LI('IND') | lo
            elif k == 'h': v |= HLE_IN | lo
            elif k == 'o': v = ARGS
        if v != lin[l]:
            lin[l] = v
            for p in x.preds[l]:
                if p not in inw: inw.add(p); work.append(p)
    return lin[x.order[0]]

sys.setrecursionlimit(10000)
while True:
    fns = {}
    for a in sorted(entry):
        if a in parsed: x = build(a); lower(x); saves(x); fns[a] = x
    # an entry that takes back registers its neighbour saved is a piece of it: copy it into whoever jumps there, unless that grows too much
    par = collections.Counter(p for x in fns.values() for p in x.pieces); size = lambda a: sum(len(v[1]) for v in fns[a].b.values())
    more = {a for a in par if a in fns and a not in forced and not fns[a].opaque and size(a) * par[a] < 4000}
    say('built', len(fns), 'blocks', sum(len(x.order) for x in fns.values()), 'entries that are pieces:', len(par), 'to copy:', len(more))
    if not more: break
    forced |= more
oddc = set(); readers = {a for a, x in fns.items() if x.nvin and not x.opaque}
for x in fns.values():        # whoever calls one of those hands its registers over for real
    for l in x.order:
        for o in x.b[l][1]:
            if o[0] == 'C' and o[1] in oddc and x.closed: x.closed &= ~(fns[o[1]].nvin | fns[o[1]].dirtyexit)
st = collections.Counter()
for x in fns.values():
    st['functions'] += 1; w = 0
    for l in x.order:
        for o in x.b[l][1]:
            if o[0] == 'S': w |= o[3]
    st['owned registers kept local'] += bin(x.closed).count('1'); st['owned registers not'] += bin(w & NV & ~x.closed & ~CRS).count('1'); st['opaque'] += x.opaque
say(dict(st), 'link register as a spare:', sum(x.keeplr and not x.opaque for x in fns.values())); called = {o[1] for x in fns.values() for l in x.order for o in x.b[l][1] if o[0] == 'C'}
r = sorted(readers & called, key=lambda a: sum(len(v[1]) for v in fns[a].b.values())); say('called functions that read registers their caller owns:', len(r), ['%08X(%s)' % (a, show(fns[a].nvin)) for a in r[:40]])

def firstreads(x):
    """statements that read a register of the caller before anything wrote it"""
    st = {x.order[0]: 0}; work = [x.order[0]]; r = []
    while work:
        l = work.pop(); w = st[l]
        for o in x.b[l][1]:
            if o[0] in ('S', 'B', 'BX', 'BXT'):
                w |= o[3]
        for q in x.b[l][2]:
            n = w if q not in st else st[q] & w
            if st.get(q) != n: st[q] = n; work.append(q)
    for l in x.order:
        w = st.get(l, 0)
        for o in x.b[l][1]:
            if o[0] in ('S', 'B', 'BX', 'BXT'):
                if not (o[0] == 'S' and isinstance(o[4], tuple) and o[4][0] in ('save', 'csi')) and o[2] & x.nvin & ~w: r.append(o[1])
                w |= o[3]
    return r
if os.environ.get('MS_READERS'):
    for a in r: q = firstreads(fns[a]); print('READER %08X %s: %d: %s' % (a, show(fns[a].nvin), len(q), ' || '.join(t[:110] for t in q[:4])))
    sys.exit()
# ---- whole program: what calls may write, need, and hand back
md = {}; callers = collections.defaultdict(set)
for a, x in fns.items():
    m = 0; x.calls = set()
    for l in x.order:
        for o in x.b[l][1]:
            k = o[0]
            if k in ('S', 'B', 'BX', 'BXT'): m |= o[3]
            if k == 'C': x.calls.add(o[1])
            elif k == 'T': x.calls.add(o[1])
            elif k == 'BXT': x.calls.add(o[4])
            elif k == 'SW':
                if not o[1]: x.calls.add('IND')
                for c in o[1]:
                    if c[1] is None: x.calls.add(c[2])
            elif k in ('H', 'O'): m |= VOL
    for c in x.calls:
        if c in ('IND', 'SYS') or c not in fns: m |= VOL
        else: callers[c].add(a)
    md[a] = m & (VOL | (NV if a in oddc else 0))
# what plain statements read straight after a call without having written it: has to be what a call may hand back
seen = {}
for a, x in fns.items():
    it = items(x, lambda o: 0 if o[0] == 'S' and isinstance(o[4], tuple) and o[4][0] in ('save', 'csi') else 0 if o[0] == 'S' and o[4] in ('lrset', 'lrsave') and not x.keeplr else o[2]); lin = {l: 0 for l in x.order}; work = list(x.order)
    def back(l, rec):
        v = 0
        for s in x.b[l][2]: v |= lin[s]
        for i in it[l]:
            if i[0] == 's': v = i[1] | (v & ~i[2])
            elif i[0] == 'c':
                if rec:
                    for r in bits(v & VOL & ~RET & NOCR): seen.setdefault((NAMES[r], 'IND' if i[1] == 'IND' else 'direct'), []).append((a, i[1]))
                v &= ~VOL
            elif i[0] in ('x', 't', 'i', 'h', 'o'): pass
        return v
    while work:
        l = work.pop(); v = back(l, 0)
        if v != lin[l]: lin[l] = v; work += x.preds[l]
    for l in x.order: back(l, 1)
who = collections.defaultdict(lambda: [set(), set()])
for (r, k), v in seen.items():
    for p, q in v: who[q][0].add(r); who[q][1].add(p)
if os.environ.get('MS_AFTER'):
    for q, (r, p) in sorted(who.items(), key=lambda t: -len(t[1][1])): print('AFTER', q if isinstance(q, str) else '%08X' % q, 'read:', *sorted(r), '| by', len(p), 'e.g.', *('%08X' % z for z in sorted(p)[:3]))
    sys.exit()
say('read after a call, not a normal result:', {k: (len(v), ['%08X>%s' % (p, q if isinstance(q, str) else '%08X' % q) for p, q in v[:4]]) for k, v in sorted(seen.items())})
work = list(md)
while work:
    c = work.pop()
    for a in callers[c]:
        n = md[a] | (md[c] & (VOL | (NV if a in oddc else 0)))
        if n != md[a]: md[a] = n; work.append(a)
SYS_IN = FIX | rng(G, 3, 12)
MD = lambda g: md[g] | (NV if g in oddc else 0) if g in md else VOL
li = {a: 0 for a in fns}; lo = {a: 0 for a in fns}; lo_ind = G(3)
for x in fns.values():
    for l in x.order:
        for o in x.b[l][1]:
            if o[0] == 'O':
                for t in re.findall(r'func_([0-9A-F]{8})\(', o[1]): lo[int(t, 16)] = VOL
for x in fns.values(): x.items = items(x, lambda o: 0 if o[0] == 'S' and isinstance(o[4], tuple) and (o[4][0] in ('save', 'csi') and o[4][1] & x.closed) else 0 if o[0] == 'S' and o[4] in ('lrset', 'lrsave') and not x.keeplr else o[2])
def LI(g):
    if g == 'IND': return ARGS
    if g == 'SYS': return SYS_IN
    if g in oddc: return ALL & NOCR | C(3) | C(4) | C(5)
    return (li[g] & NOCR & ~NV) | FIX if g in li else ARGS
from collections import deque
work = deque(sorted(fns)); inw = set(work); n = 0; indusers = False
def note(g, v):
    global lo_ind
    v &= RET | FIX if g == "IND" else NOCR & ~CTR
    if g == 'IND':
        if v & ~lo_ind & ~FIX: say('handed back by an indirect call:', show(v & ~lo_ind & ~FIX), 'in %08X' % cur); lo_ind |= v & ~FIX
    elif g in lo and v & ~lo[g]:
        lo[g] |= v
        if g not in inw: inw.add(g); work.append(g)
while work:
    a = work.popleft(); inw.discard(a); cur = a; x = fns[a]; n += 1
    v = entrylive(x, None, (LI, MD, (lo[a] | (lo_ind if a in opd else 0)) & NOCR | FIX, note)) & NOCR
    if v & ~li[a]:
        li[a] |= v
        for c in callers[a]:
            if c not in inw: inw.add(c); work.append(c)
    if not work and lo_ind != getattr(MD, 'seen', G(3)): MD.seen = lo_ind; work = deque(sorted(opd & set(fns))); inw = set(work)
say('solved in', n, 'steps; indirect calls hand back', show(lo_ind))
sp = collections.Counter(); ex = {}
for a in opd:
    if a in li and a not in oddc:
        for r in bits(li[a] & ~ARGS & NOCR & ~NV): sp[NAMES[r]] += 1; ex.setdefault(NAMES[r], '%08X' % a)
say('indirect targets that read more than arguments:', dict(sp), ex)
tot = collections.Counter()
for a in fns: tot[bin(li[a] & ~FIX & ~NV).count('1')] += 1
say('registers taken per function', sorted(tot.items())[:20])

# ---- write
FL = {}
def flush(m):
    r = []
    c = [i - 96 for i in bits(m) if 96 <= i < 104]
    for i in bits(m):
        if i < 32: r.append('ctx->gpr[%d] = g%d;' % (i, i))
        elif i < 64: r.append('ctx->fpr[%d] = f%d;' % (i - 32, i - 32))
        elif i < 96: r.append('ctx->vr[%d] = v%d;' % (i - 64, i - 64))
        elif i == 104: r.append('ctx->xer = xer;')
        elif i == 105: r.append('ctx->ctr = ctr;')
    if c: r.append('ctx->cr = (ctx->cr & 0x%08Xu) | %s;' % (0xFFFFFFFF ^ sum(15 << 4 * n for n in c), ' | '.join('(c%d << %d)' % (n, 4 * n) for n in c)))
    return ' '.join(r)
def load(m):
    r = []
    for i in bits(m):
        if i < 32: r.append('g%d = ctx->gpr[%d];' % (i, i))
        elif i < 64: r.append('f%d = ctx->fpr[%d];' % (i - 32, i - 32))
        elif i < 96: r.append('v%d = ctx->vr[%d];' % (i - 64, i - 64))
        elif i < 104: r.append('c%d = (ctx->cr >> %d) & 15;' % (i - 96, 4 * (i - 96)))
        elif i == 104: r.append('xer = ctx->xer;')
        else: r.append('ctr = ctx->ctr;')
    return ' '.join(r)
HEAD = '__attribute__((noescape)) ppu_context* __restrict__ ctx'
stat = collections.Counter(); undo = re.compile(r'\b([gf])(\d+)\b')
def emit(x):
    a = x.a; myo = (lo[a] | (lo_ind if a in opd else 0)) & NOCR | FIX; closed = x.closed
    if x.opaque: return emit_opaque(x)
    # drop what is no longer needed
    for l in x.order:
        ops = []
        for o in x.b[l][1]:
            if o[0] == 'S':
                t = o[4]
                if t in ('lrset', 'lrsave') and not x.keeplr: stat['return address'] += 1; continue
                if isinstance(t, tuple) and t[1] & closed: stat[t[0]] += 1; continue
                if isinstance(t, tuple) and t[0] == 'csi' : o[2] = o[2]
            ops.append(o)
        x.b[l][1] = ops
    # registers whose value differs from the structure's (may), forwards
    din = {x.order[0]: 0}; work = [x.order[0]]
    def walk(l, d, rec):
        for k, o in enumerate(x.b[l][1]):
            if rec is not None: rec[(l, k)] = d
            if o[0] in ('S', 'B', 'BX', 'BXT'): d |= o[3]
            elif o[0] == 'C': d &= ~LI(o[1]); d &= ~MD(o[1]) | 0
        return d
    while work:
        l = work.pop(); d = walk(l, din[l], None)
        for s in x.b[l][2]:
            p = din.get(s); q = d if p is None else p | d
            if q != p: din[s] = q; work.append(s)
    dirty = {}
    for l in x.order: walk(l, din[l], dirty)
    # final reads and writes per op with the traffic made explicit; backwards
    keepnv = NV & ~closed
    def final(l, k, o, v, lout):
        """live before op (v = live after); returns (v, traffic)"""
        t = o[0]; dt = dirty[(l, k)] & ~closed
        if t == 'S':
            if o[4] == 'load' and not o[3] & v or (o[4] == 'lrget' and not o[3] & v) or (isinstance(o[4], tuple) and o[4][0] == 'back' and not o[3] & v and o[4][2] != 'cs'): return v, 'dead'
            return o[2] | (v & ~o[3]), None
        if t == 'B': return o[2] | (v & ~o[3]), None
        if t == 'C':
            g = o[1]; mdg = MD(g); fl = LI(g) & dt & ~closed; rl = v & mdg & ~closed; return (v & ~rl) | fl | (CTR if g == 'IND' else 0), (fl, rl)
        if t == 'O': raise SystemExit('setjmp in %08X' % a)
        need = (myo | keepnv | C(3) | C(4) | C(5)) & ~closed
        if t == 'X': return need & dt, (need & dt, 0)
        if t == 'T': fl = (need | LI(o[1])) & dt; return fl, (fl, 0)
        if t == 'H': fl = (need | HLE_IN) & dt; return fl, (fl, 0)
        if t == 'BX': dd = (dt | o[3]) & ~closed; return o[2] | (v & ~o[3]) | (need & dd & ~o[3]), (need & dd, 0)
        if t == 'BXT': dd = (dt | o[3]) & ~closed; fl = (need | LI(o[4])) & dd; return o[2] | (v & ~o[3]) | (fl & ~o[3]), (fl, 0)
        if t == 'SW':
            u = CTR
            if not o[1]: fl = dt; return fl | u, (fl, 0)
            fl = 0
            if any(c[1] is None for c in o[1]): fl = dt
            return v | u | fl, (fl, 0)
        if t == 'J': return v, None
        raise SystemExit('op ' + t)
    lin = {l: 0 for l in x.order}; work = list(x.order); inw = set(work); tr = {}
    while work:
        l = work.pop(); inw.discard(l); v = 0
        for s in x.b[l][2]: v |= lin[s]
        ops = x.b[l][1]
        for k in range(len(ops) - 1, -1, -1): v, tr[(l, k)] = final(l, k, ops[k], v, None)
        if v != lin[l]:
            lin[l] = v
            for p in x.preds[l]:
                if p not in inw: inw.add(p); work.append(p)
    names = {l: 'L%d' % i for i, l in enumerate(x.order)}; out = []; want = needed(x); cs = set()
    for i, l in enumerate(x.order):
        nxt = x.order[i + 1] if i + 1 < len(x.order) else None; ops = x.b[l][1]; tail = None
        body = []
        for k, o in enumerate(ops):
            t = o[0]; f = tr[(l, k)]
            if t == 'S':
                if f == 'dead': stat['dead load'] += 1; continue
                if isinstance(o[4], tuple) and o[4][0] == 'csi': cs.add(o[4][2])
                elif isinstance(o[4], tuple) and o[4][0] == 'back' and o[4][2] == 'cs': cs.add(o[1].split(' = ')[1][:-1])
                body.append(o[1])
            elif t == 'B': body.append('if (%s) goto %s;' % (o[1], names[o[4]])); tail = o[5]
            elif t == 'J': tail = o[1]
            elif t == 'C':
                g = o[1]; stat['call'] += 1; stat['stored for calls'] += bin(f[0]).count('1'); stat['loaded after calls'] += bin(f[1]).count('1')
                lr = 'ctx->lr = 0x%s; ' % o[2] if o[2] else ''; c = 'mr_icall(ctx, ctr);' if g == 'IND' else 'lv2_syscall(ctx);' if g == 'SYS' else 'func_%08X(ctx);' % g
                body.append((o[3] + flush(f[0]) + ' ' + lr + c + ' ' + load(f[1]) + o[4]).strip())
            elif t == 'X': stat['stored at returns'] += bin(f[0]).count('1'); stat['return'] += 1; body.append((flush(f[0]) + ' return;').strip())
            elif t == 'T': body.append('{ %s [[clang::musttail]] return func_%08X(ctx); }' % (flush(f[0]), o[1]))
            elif t == 'H': body.append((flush(f[0]) + ' ' + o[1] + ' return;').strip())
            elif t == 'BX': body.append('if (%s) { %s return; }' % (o[1], flush(f[0]))); tail = o[4]
            elif t == 'BXT': body.append('if (%s) { %s [[clang::musttail]] return func_%08X(ctx); }' % (o[1], flush(f[0]), o[4])); tail = o[5]
            elif t == 'SW':
                if not o[1]: body.append('{ %s mr_icall(ctx, ctr); return; }' % flush(f[0]))
                else:
                    if f[0]: body.append(flush(f[0]))
                    body.append('switch ((uint32_t)ctr) { %s default: ms_regs_lost(ctx, (uint32_t)ctr); }' % ' '.join('case 0x%08Xu: ' % c[0] + ('goto %s;' % names[c[1]] if c[1] else '{ [[clang::musttail]] return func_%08X(ctx); }' % c[2]) for c in o[1]))
        if l in want: out.append(names[l] + ':;')
        out += ['    ' + s for s in body]
        if tail is not None and tail != nxt: out.append('    goto %s;' % names[tail])
    return finish(x, '\n'.join(out), lin, cs)
REGT = re.compile(r'\b([gfvc]\d+|xer|ctr)\b(?!\()')
def finish(x, txt, lin, cs):
    regs = set(REGT.findall(re.sub(r'ctx->\w+', '', txt))) & NSET; e = lin[x.order[0]]; dec = []; stat['read at entry'] += bin(e).count('1')
    for ty, p in (('uint64_t', 'g'), ('double', 'f'), ('ppu_vr', 'v'), ('uint32_t', 'c')):
        r = sorted((n for n in regs if n[0] == p and n[1:].isdigit()), key=lambda n: int(n[1:]))
        if r: dec.append('    %s %s;' % (ty, ', '.join(r)))
    if 'xer' in regs: dec.append('    uint32_t xer;')
    if 'ctr' in regs: dec.append('    uint64_t ctr;')
    if cs: dec.append('    uint64_t %s;' % ', '.join(sorted(cs)))
    ini = load(sum(1 << i for i in bits(e) if NAMES[i] in regs))
    if ini: dec.append('    ' + ini)
    return 'void func_%08X(%s) {\n%s\n%s\n}' % (x.a, HEAD, '\n'.join(dec), txt)
NSET = set(NAMES)
def emit_opaque(x):
    names = {l: 'L%d' % i for i, l in enumerate(x.order)}; out = []; cs = set()
    st = lambda t: re.sub(r'\bctr\b', 'ctx->ctr', re.sub(r'\bxer\b', 'ctx->xer', re.sub(r'(?<![\w>])v(\d+)\b', r'ctx->vr[\1]', re.sub(r'(?<![\w>])f(\d+)\b', r'ctx->fpr[\1]', re.sub(r'(?<![\w>])g(\d+)\b', r'ctx->gpr[\1]', t)))))
    crs = set()
    for i, l in enumerate(x.order):
        nxt = x.order[i + 1] if i + 1 < len(x.order) else None; out.append(names[l] + ':;'); tail = None
        for o in x.b[l][1]:
            t = o[0]
            if t == 'S':
                u, d = (o[2] | o[3]) & CRS, o[3] & CRS; pre = ' '.join('c%d = (ctx->cr >> %d) & 15;' % (n - 96, 4 * (n - 96)) for n in bits(u)); post = flush(d)
                if isinstance(o[4], tuple) and o[4][0] == 'csi': cs.add(o[4][2])
                out.append('    ' + (pre + ' ' + st(o[1]) + ' ' + post).strip())
            elif t in ('B', 'BX', 'BXT'):
                pre = ' '.join('c%d = (ctx->cr >> %d) & 15;' % (n - 96, 4 * (n - 96)) for n in bits(o[2] & CRS)); e = st(o[1])
                if t == 'B': out.append('    %s if (%s) goto %s;' % (pre, e, names[o[4]])); tail = o[5]
                elif t == 'BX': out.append('    %s if (%s) return;' % (pre, e)); tail = o[4]
                else: out.append('    %s if (%s) { func_%08X(ctx); return; }' % (pre, e, o[4])); tail = o[5]
            elif t == 'J': tail = o[1]
            elif t == 'C':
                g = o[1]; c = 'mr_icall(ctx, ctx->ctr);' if g == 'IND' else 'lv2_syscall(ctx);' if g == 'SYS' else 'func_%08X(ctx);' % g; out.append('    ' + ('ctx->lr = 0x%s; ' % o[2] if o[2] else '') + c)
            elif t == 'O': out.append('    ' + o[1].replace('DRAIN_TRAMPOLINE(ctx);', '').replace('g_trampoline_fn = 0;', ''))
            elif t == 'X': out.append('    return;')
            elif t == 'T': out.append('    { func_%08X(ctx); return; }' % o[1])
            elif t == 'H': out.append('    ' + o[1] + ' return;')
            elif t == 'SW':
                if not o[1]: out.append('    { mr_icall(ctx, ctx->ctr); return; }')
                else: out.append('    switch ((uint32_t)ctx->ctr) { %s default: ms_regs_lost(ctx, (uint32_t)ctx->ctr); }' % ' '.join('case 0x%08Xu: ' % c[0] + ('goto %s;' % names[c[1]] if c[1] else '{ func_%08X(ctx); return; }' % c[2]) for c in o[1]))
        if tail is not None and tail != nxt: out.append('    goto %s;' % names[tail])
    dec = ['    uint32_t c0, c1, c2, c3, c4, c5, c6, c7;'] + (['    uint64_t %s;' % ', '.join(sorted(cs))] if cs else [])
    return '__attribute__((optnone, noinline)) void func_%08X(%s) {\n%s\n%s\n}' % (x.a, HEAD, '\n'.join(dec), '\n'.join(out))
# labels: decide them before writing (a goto is also written when the next block is not the one that follows)
def needed(x):
    r = set()
    for i, l in enumerate(x.order):
        nxt = x.order[i + 1] if i + 1 < len(x.order) else None
        for o in x.b[l][1]:
            if o[0] == 'B': r.add(o[4]); r.add(o[5]) if o[5] != nxt else 0
            elif o[0] == 'J': r.add(o[1])
            elif o[0] == 'BX': r.add(o[4]) if o[4] != nxt else 0
            elif o[0] == 'BXT': r.add(o[5]) if o[5] != nxt else 0
            elif o[0] == 'SW': r |= {c[1] for c in o[1] if c[1]}
    return r
done = {}
for a, x in fns.items(): done[a] = emit(x)
say('written:', dict(stat))
EXTRA = '#include "ms_regs.h"\n'
for f, parts in files.items():
    out = []; first = True
    for p in parts:
        if isinstance(p, int):
            if first: out.append(EXTRA); first = False
            if p in done: out.append(done[p] + '\n')
        else: out.append(p)
    s = '\n'.join(out) + '\n'
    if 'const func_entry function_table[]' in s:
        gone = set()
        def fix(m):
            if int(m[1], 16) in done: return m[0]
            gone.add(m[1]); return m[0].replace('func_' + m[1] + ', "', 'ms_regs_gone, "')
        s = s.replace('const func_entry function_table[]', 'void ms_regs_gone(__attribute__((noescape)) ppu_context* __restrict__ ctx);\nconst func_entry function_table[]', 1)
        s = re.sub(r'\{ 0x[0-9A-Fa-f]+(?:ULL)?, func_([0-9A-F]{8}), "func_[0-9A-F]{8}" \}', fix, s); say('table entries of merged pieces:', len(gone))
    p = D + '/' + f
    if not os.path.exists(p) or open(p, encoding='utf-8').read() != s: open(p, 'w', encoding='utf-8', newline='\n').write(s)
h = open(S + '/ppu_recomp.h', encoding='utf-8').read(); open(D + '/ppu_recomp.h', 'w', encoding='utf-8', newline='\n').write(h)
A = os.path.dirname(os.path.abspath(__file__))
for f in ('ms_regs.h', 'ms_regs_rt.cpp'): open(D + '/' + f, 'wb').write(open(A + '/' + f, 'rb').read())
for f in os.listdir(S):
    if f.endswith('.h') and f != 'ppu_recomp.h': open(D + '/' + f, 'wb').write(open(S + '/' + f, 'rb').read())
pickle.dump((li, lo, lo_ind, sorted(opd), sorted(oddc), {a: x.closed for a, x in fns.items()}, md, sorted(forced)), open(D + '/regs.pickle', 'wb'))
if odd_lines: say('ctx passed on in:', odd_lines.most_common(10))
say('done')
