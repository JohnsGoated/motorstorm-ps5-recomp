#!/usr/bin/env python3
"""Turns the user's own EBOOT.elf into C++ (the PS3's main processor) and C (its SPU programs).

usage: lift.py <toolkit> <EBOOT.elf> <PS3_GAME/USRDIR> <workdir>
Writes <workdir>/ppu and <workdir>/spu. They are translations of the game's own program: keep them to yourself, don't publish them.
"""
import hashlib, json, os, re, shutil, struct, subprocess, sys, time
A = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, A)
import disc, game_edits, spu_edits
SHA = '8e0abf4f611752f74f0f726f77f25e7bfef043c964451b96cffe5cf2089f3886'
T0 = time.time()
def say(*a): print('[%4.0f s]' % (time.time() - T0), *a, flush=True)
def run(log, *a, **env):
    with open(log, 'w') as f: r = subprocess.run([sys.executable, *a], stdout=f, stderr=subprocess.STDOUT, env={**os.environ, **env})
    if r.returncode: sys.exit('failed: %s\n%s' % (os.path.basename(a[0]), open(log, errors='replace').read()[-3000:]))

def spu_images(R, elf, out):
    """two SPU programs stand in the EBOOT as whole files, the SPURS job policy as bare code"""
    sys.path.insert(0, R + '/tools'); from wrap_spu_elf import wrap
    os.makedirs(out, exist_ok=True); e = open(elf, 'rb').read()
    for va, size, name in ((0xE4C180, 57200, 'spu_0000_at_00E4C180'), (0xE75380, 124150, 'spu_0001_at_00E75380')):
        b = e[va:][:size]
        if b[:4] != b'\x7fELF': sys.exit('no SPU program at %X' % va)
        open('%s/%s.elf' % (out, name), 'wb').write(b)
    code = e[0xF35180:][:0x2B80]
    open(out + '/spu_0002_policy_10135e00.elf', 'wb').write(wrap(code, base=0xA00, entry=0xA00, symbols=[]))

def jobs(R, elf, out, extra):
    """the physics and culling jobs, with the functions at the end of two of them that the toolkit misses"""
    sys.path.insert(0, R + '/tools'); import lift_jobmods as L
    X = {bytes.fromhex(k): v for k, v in extra.items()}
    def more(f):
        def g(raw, *a, **k):
            old = L.EXTRA_FUNCS; L.EXTRA_FUNCS = list(old) + X.get(bytes(raw[:16]), [])
            try: return f(raw, *a, **k)
            finally: L.EXTRA_FUNCS = old
        return g
    L.module_code_end = more(L.module_code_end); L.module_seeds = more(L.module_seeds)
    sys.argv = ['lift_jobmods.py', '--engine-elf', elf, '--out', out, '--register', out + '/jobmods_register.c']; L.main()

def main(R, elf, usr, W):
    R, elf, usr, W = map(os.path.abspath, (R, elf, usr, W)); Q = R + '/tools/'; logs = W + '/logs'; os.makedirs(logs, exist_ok=True)
    if hashlib.sha256(open(elf, 'rb').read()).hexdigest() != SHA: sys.exit('This EBOOT.elf is not the decrypted program of BCUS98137 v01.00.')
    for d in ('out', 'ppu0', 'ppu1', 'ppu', 'spu0', 'spu1', 'spu', 'plug', 'pic', 'images'): shutil.rmtree(W + '/' + d, ignore_errors=True)
    J = str(os.cpu_count() or 8)
    say('finding functions'); run(logs + '/loader.log', Q + 'ppu_loader.py', elf, '-o', W + '/out')
    name = os.path.basename(elf).rsplit('.', 1)[0]; run(logs + '/find.log', Q + 'find_functions.py', elf, '-o', W + '/found.json')
    say('translating the main program'); os.makedirs(W + '/ppu0')
    run(logs + '/ppu.log', Q + 'ppu_lifter.py', elf, '--functions', W + '/found.json', '--hle-stubs', '%s/out/%s.imports.json' % (W, name), '--source-name', 'ppu_recomp.cpp',
        '--chunk-lines', '60000', '-j', J, '-o', W + '/ppu0', MS_INLINE_JT='0x00C55DE4:25', MS_TOC_JSON='%s/out/%s.functions.json' % (W, name))
    run(logs + '/nonlocal.log', A + '/ms_nonlocal.py', W + '/ppu0')
    run(logs + '/fastmem.log', A + '/ms_fastmem_patch.py', W + '/ppu0', W + '/ppu1'); game_edits.first(W + '/ppu1')
    say('putting its registers into local variables'); run(logs + '/regs.log', A + '/ms_regs.py', W + '/ppu1', W + '/ppu', elf); game_edits.second(W + '/ppu')
    run(logs + '/fastmem2.log', A + '/ms_fastmem2_patch.py', W + '/ppu')
    say('translating the SPU programs'); seeds = json.load(open(A + '/seeds.json')); spu_images(R, elf, W + '/images'); os.makedirs(W + '/spu0')
    x = []
    for k, v in seeds['images'].items(): x += ['--extra-funcs', k + '=' + ','.join(v)]
    run(logs + '/spu.log', Q + 'build_spu_workloads.py', '--images', W + '/images', '--lifted', W + '/spu0', '--out', W + '/spu0/spu_workloads.c', '--title', 'MotorStorm', '--constructor', *x)
    run(logs + '/jobs.log', A + '/lift.py', '--jobs', R, elf, W + '/spu0')
    disc.plugins(usr, W + '/pic'); os.makedirs(W + '/plug')
    run(logs + '/plug.log', A + '/ms_pluglift.py', R, W + '/plug', *['%s/pic/mstream_dsp_%s.pic:%s' % (W, a, b) for a, b in (('compressor', '0x10080:40:msplug_comp'), ('reverb', '0x14080:41:msplug_rev'), ('filter', '0x18080:42:msplug_filt'))])
    run(logs + '/fastspu.log', A + '/ms_fastspu.py', W + '/spu0', W + '/spu1'); run(logs + '/fastspu2.log', A + '/ms_fastspu.py', W + '/plug', W + '/spu1')
    for f in os.listdir(W + '/spu1'):
        if f.endswith('.elf'): os.remove(W + '/spu1/' + f)
    spu_edits.mixer(W + '/spu1'); spu_edits.particles(W + '/spu1')
    say('joining the pieces of the SPU programs'); shutil.copytree(W + '/spu1', W + '/spu'); sites = json.load(open(A + '/fpsites.json'))['modules']
    for d in sorted(os.listdir(W + '/spu1')):
        if not d.startswith(('jobmod_', 'spu_000')) or not os.path.isdir(W + '/spu1/' + d): continue
        x = []
        if d in sites: open(W + '/sites.txt', 'w').write(' '.join(map(str, sites[d]))); x = [W + '/sites.txt']
        run(logs + '/merge_%s.log' % d, A + '/ms_spumerge.py', '%s/spu1/%s/spu_recomp.c' % (W, d), '%s/spu/%s/spu_recomp.c' % (W, d), *x)
    spu_edits.lock(W + '/spu')
    left = sum(open(p + '/spu_recomp.h').read().count('/* external */') for p in (W + '/spu/' + d for d in os.listdir(W + '/spu')) if os.path.isdir(p) and 'plug' not in p)
    say('done: %d functions of the main program, %d SPU jumps without a target' % (len(json.load(open(W + '/found.json'))), left))

if __name__ == '__main__':
    if len(sys.argv) == 5 and sys.argv[1] == '--jobs': jobs(sys.argv[2], sys.argv[3], sys.argv[4], json.load(open(A + '/seeds.json'))['jobs'])
    elif len(sys.argv) == 5: main(*sys.argv[1:])
    else: sys.exit(__doc__)
