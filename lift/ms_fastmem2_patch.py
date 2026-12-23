# usage: ms_fastmem2_patch.py <ppuD dir>   leaner memory accesses in the game's lifted code (after ms_fastmem_patch.py and ms_regs.py):
#   - 16-byte vector stores in one piece (two 8-byte halves could not be forwarded to a 16-byte load right after)
#   - writes to the game's own stack (based on r1) without the SPU-reservation test
#   - the tests for the two graphics registers (0x20002000 put, 0x20002008 reference) only in Sony's graphics library, 0x00BF0000-0x00C10000: the only code that touches them (logged over a whole run)
import sys,re,glob
D=sys.argv[1]; h=D+'/ppu_recomp.h'; s=open(h).read()
if 'vm_write32p' not in s:
    a='#define vm_read32(a) ms_r32p(a)\n#define vm_write32(a, v) ms_w32p(a, v)\n'; assert s.count(a)==1
    s=s.replace(a,'''#define vm_read32(a) ((uint32_t)__builtin_bswap32(MS_LD(uint32_t, a)))
#define vm_write32(a, v) ms_w32(a, v)
#define vm_read32p(a) ms_r32p(a)
#define vm_write32p(a, v) ms_w32p(a, v)
/* the stack: never reserved by an SPU */
#define vm_write8s(a, v)  MS_ST(uint8_t, a, v)
#define vm_write16s(a, v) MS_ST(uint16_t, a, __builtin_bswap16((uint16_t)(v)))
#define vm_write32s(a, v) MS_ST(uint32_t, a, __builtin_bswap32((uint32_t)(v)))
#define vm_write64s(a, v) MS_ST(uint64_t, a, __builtin_bswap64((uint64_t)(v)))
#include <immintrin.h>
static inline __attribute__((always_inline)) void ms_st16(uint64_t ea, const void* src) { _mm_storeu_si128((__m128i*)(ms_vmb + (uint32_t)ea), _mm_loadu_si128((const __m128i*)src)); }
#define vm_raw_st16(ea, src) ms_st16(ea, src)
''')
    open(h,'w').write(s); print('header done')
st=0; gc=0
for f in sorted(glob.glob(D+'/ppu_recomp.cpp_*.cpp')):
    s=open(f).read(); t,n=re.subn(r'\bvm_write(8|16|32|64)\(g1 \+ ',r'vm_write\1s(g1 + ',s); st+=n; o=[]; pos=0
    for m in re.finditer(r'\nvoid func_(00B[F]\w{4}|00C0\w{4})\(__attribute__\(\(noescape\)\) ppu_context\* __restrict__ ctx\) \{\n',t):
        e=t.index('\n}\n',m.end()); b=t[m.end():e]; b2,k1=re.subn(r'\bvm_read32\(','vm_read32p(',b); b2,k2=re.subn(r'\bvm_write32\(','vm_write32p(',b2); gc+=k1+k2; o.append(t[pos:m.end()]+b2); pos=e
    t=''.join(o)+t[pos:]
    if t!=s: open(f,'w').write(t)
print('stack writes',st,'graphics-library accesses kept checked',gc)
