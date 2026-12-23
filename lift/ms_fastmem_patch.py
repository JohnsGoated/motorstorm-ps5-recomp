# usage: ms_fastmem_patch.py <src ppu dir> <dst ppu dir>   writes a faster copy of the lifted PPU code (the source is left alone)
#  - memory: the whole 4 GB guest space is mapped here (ppu_vm_size 0), there are no raw SPUs and no diagnostics in this build, so a load
#    needs no range test. The null page and everything from 0xE0000000 are marked in the SPU line bitmap, which a store tests anyway.
#  - ctx is __restrict__ and noescape: nothing but ctx reaches the registers, so they can live in host registers between calls.
#    reserve_addr is the exception (other threads break reservations through it): volatile.
#  - MS_POLL_FUNCS / MS_PUT_FUNCS: functions seen touching the gcm ref / put words keep the test for them.
import os, re, sys
S, D = sys.argv[1], sys.argv[2]; os.makedirs(D, exist_ok=True)
A = os.path.dirname(os.path.abspath(__file__))
def names(f):
    p = os.path.join(A, f); return set(open(p).read().split()) if os.path.exists(p) else None
POLL, PUT = names('ms_poll_funcs.txt'), names('ms_put_funcs.txt')
h = open(S + '/ppu_recomp.h', encoding='utf-8').read()
def one(s, a, b):
    if s.count(a) != 1: sys.exit('fastmem: %d of 1: %s' % (s.count(a), a[:90]))
    return s.replace(a, b)
h = one(h, '    uint64_t reserve_addr;', '    volatile uint64_t reserve_addr;')
h = one(h, '    uint32_t vrsave;        /* VRSAVE (SPR 256): plain state      */\n} ppu_context;', '    uint32_t vrsave;        /* VRSAVE (SPR 256): plain state      */\n    void   (*ms_tramp)(void*); /* MS: the pending cross-fragment branch (was a thread-local) */\n} ppu_context;')
h, n0 = re.subn(r'(?m)^static inline void vm_raw_ld16\(void\* dst, uint64_t ea\) \{[^\n]*\n[^\n]*\n[^\n]*\}\n', 'static inline void vm_raw_ld16(void* dst, uint64_t ea) { memcpy(dst, vm_base + (uint32_t)ea, 16); }\n', h); assert n0 == 1
FAST = r'''
/* ===== MS fast memory (ms_fastmem_patch.py) ===== */
#ifdef MS_LIFTED   /* only the lifted files: the runtime sets vm_base and keeps the checked accessors */
extern "C" uint8_t* const ms_vmb __asm__("vm_base");            /* set before any guest code and never changed: the compiler may keep it */
extern "C" const unsigned char ms_coh_bitmap[];                 /* SPU-reserved lines, the null page and 0xE0000000 up */
#define MS_GCM_PUT 0x20002000u   /* ppu_hle_inject_base + 0x2000: checked at start-up */
#define MS_GCM_REF 0x20002008u
#define MS_LD(T, a) __atomic_load_n((const T*)(ms_vmb + (uint32_t)(a)), __ATOMIC_RELAXED)
#define MS_ST(T, a, v) __atomic_store_n((T*)(ms_vmb + (uint32_t)(a)), (T)(v), __ATOMIC_RELAXED)
extern "C" { __attribute__((cold)) uint32_t ms_slow_r32(uint64_t) __asm__("vm_read32");
__attribute__((cold)) void ms_slow_w8(uint64_t, uint8_t) __asm__("vm_write8"); __attribute__((cold)) void ms_slow_w16(uint64_t, uint16_t) __asm__("vm_write16");
__attribute__((cold)) void ms_slow_w32(uint64_t, uint32_t) __asm__("vm_write32"); __attribute__((cold)) void ms_slow_w64(uint64_t, uint64_t) __asm__("vm_write64"); }
#define vm_base ms_vmb
#define MS_HELD(ea) __builtin_expect((ms_coh_bitmap[(ea) >> 10] >> (((ea) >> 7) & 7)) & 1, 0)
static inline __attribute__((always_inline)) uint32_t ms_r32p(uint64_t a) { const uint32_t ea = (uint32_t)a; if (__builtin_expect(ea == MS_GCM_REF, 0)) return ms_slow_r32(a); return __builtin_bswap32(MS_LD(uint32_t, ea)); }
static inline __attribute__((always_inline)) void ms_w8 (uint64_t a, uint8_t  v) { const uint32_t ea = (uint32_t)a; if (MS_HELD(ea)) { ms_slow_w8(a, v); return; } MS_ST(uint8_t, ea, v); }
static inline __attribute__((always_inline)) void ms_w16(uint64_t a, uint16_t v) { const uint32_t ea = (uint32_t)a; if (MS_HELD(ea)) { ms_slow_w16(a, v); return; } MS_ST(uint16_t, ea, __builtin_bswap16(v)); }
static inline __attribute__((always_inline)) void ms_w32(uint64_t a, uint32_t v) { const uint32_t ea = (uint32_t)a; if (MS_HELD(ea)) { ms_slow_w32(a, v); return; } MS_ST(uint32_t, ea, __builtin_bswap32(v)); }
static inline __attribute__((always_inline)) void ms_w64(uint64_t a, uint64_t v) { const uint32_t ea = (uint32_t)a; if (MS_HELD(ea)) { ms_slow_w64(a, v); return; } MS_ST(uint64_t, ea, __builtin_bswap64(v)); }
static inline __attribute__((always_inline)) void ms_w32p(uint64_t a, uint32_t v) { if (__builtin_expect((uint32_t)a == MS_GCM_PUT, 0)) { ms_slow_w32(a, v); return; } ms_w32(a, v); }
#undef vm_read8
#undef vm_read16
#undef vm_read32
#undef vm_read64
#undef vm_write8
#undef vm_write16
#undef vm_write32
#undef vm_write64
#define vm_read8(a)  ((uint8_t)MS_LD(uint8_t, a))
#define vm_read16(a) ((uint16_t)__builtin_bswap16(MS_LD(uint16_t, a)))
#define vm_read64(a) ((uint64_t)__builtin_bswap64(MS_LD(uint64_t, a)))
#define vm_write8(a, v)  ms_w8(a, v)
#define vm_write16(a, v) ms_w16(a, v)
#define vm_write64(a, v) ms_w64(a, v)
#define vm_read32(a) %s
#define vm_write32(a, v) %s
#endif
''' % ('((uint32_t)__builtin_bswap32(MS_LD(uint32_t, a)))' if POLL is not None else 'ms_r32p(a)', 'ms_w32(a, v)' if PUT is not None else 'ms_w32p(a, v)')
h = one(h, '/* Syscall handler */', FAST + '\n/* Syscall handler */')
PC = '(__attribute__((noescape)) ppu_context* __restrict__ ctx)'
h = one(h, 'void lv2_syscall(ppu_context* ctx);', '#ifdef MS_LIFTED\nvoid lv2_syscall(__attribute__((noescape)) ppu_context* ctx);\n#else\nvoid lv2_syscall(ppu_context* ctx);\n#endif')
h, n1 = re.subn(r'^((?:extern "C" )?void func_[0-9A-F]+)\(ppu_context\*(?: ?ctx)?\)', lambda m: m[1] + PC, h, flags=re.M)
open(D + '/ppu_recomp.h', 'w', encoding='utf-8', newline='\n').write(h)
tot = kept = slow = 0
for f in sorted(os.listdir(S)):
    if f == 'ppu_recomp.h' or os.path.isdir(S + '/' + f): continue
    raw = open(S + '/' + f, 'rb').read()
    if f.endswith('.cpp'):
        s = raw.decode('utf-8')
        s = one(s, '\nextern "C" uint8_t* vm_base;\n', '\n')
        s = one(s, '#include "ppu_recomp.h"\n', '#define MS_LIFTED 1\n#include "ppu_recomp.h"\n')
        s = one(s, 'extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);', '#define g_trampoline_fn (ctx->ms_tramp)')
        a, b = s.index('#define DRAIN_TRAMPOLINE(ctx)'), s.index('/* Each lifted function opens with PPU_MM_SNAP')
        s = s[:a] + '#define DRAIN_TRAMPOLINE(ctx) do { while (__builtin_expect(ctx->ms_tramp != 0, 0)) { void (*_tf)(__attribute__((noescape)) void*) = (void (*)(__attribute__((noescape)) void*))ctx->ms_tramp; ctx->ms_tramp = 0; _tf((void*)ctx); } } while (0)\n\n' + s[b:]
        a = s.index('#define PPU_MM_SNAP const'); b = s.index('/* Rotate helpers */', a); s = s[:a] + '#define PPU_MM_SNAP\n\n' + s[b:]
        s = s.replace('extern "C" void ps3_indirect_call(ppu_context* ctx);', 'extern "C" void ps3_indirect_call(__attribute__((noescape)) ppu_context* ctx);').replace('extern "C" void ps3_indirect_call_to(ppu_context* ctx, uint32_t target);', 'extern "C" void ps3_indirect_call_to(__attribute__((noescape)) ppu_context* ctx, uint32_t target);').replace('extern "C" void ps3_hle_call(unsigned int nid, ppu_context* ctx);', 'extern "C" void ps3_hle_call(unsigned int nid, __attribute__((noescape)) ppu_context* ctx);')
        parts = re.split(r'(?m)^(void func_[0-9A-F]+\(ppu_context\* ctx\) \{)', s); out = [parts[0]]
        for i in range(1, len(parts), 2):
            name = parts[i][5:].split('(')[0]; body = parts[i + 1]; tot += 1
            if POLL and name in POLL: body = re.sub(r'\bvm_read32\(', 'ms_r32p(', body); kept += 1
            if PUT and name in PUT: body = re.sub(r'\bvm_write32\(', 'ms_w32p(', body); kept += 1
            sj = 'setjmp' in body or 'ms_jmps' in body; slow += sj   # a longjmp changes the registers behind the compiler's back
            out.append(('__attribute__((optnone, noinline)) ' if sj else '') + 'void ' + name + PC + ' {' + body)
        raw = ''.join(out).encode('utf-8')
    p = D + '/' + f
    if not os.path.exists(p) or open(p, 'rb').read() != raw: open(p, 'wb').write(raw)
print('fastmem: %d functions, %d declarations, %d keep a gcm test, %d left plain for setjmp' % (tot, n1, kept, slow))
