#!/usr/bin/env python3
"""Adds the files of your own MotorStorm disc to the PS5 app. Runs on a PC with Python 3.8 or newer; nothing is downloaded and the disc image is only read.

  python setup.py <PPSA98137 folder> <MotorStorm.iso> <RPCS3 folder>

<MotorStorm.iso>   a decrypted image of the US disc, BCUS98137 (the one RPCS3 can start)
<RPCS3 folder>     an RPCS3 with the PS3 firmware installed: it decrypts the game's program (rpcs3 --decrypt) and has the sound codec file
                   Instead of it: --elf <EBOOT.elf> --flash <folder with flashATRAC.pic and flashMP3.pic>

When it's done, copy the whole PPSA98137 folder to /data/homebrew/ on the PS5. Your folder then holds the game's files: don't share it.
"""
import argparse, hashlib, os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE, os.path.join(HERE, 'lift')]
import disc, icon
ELF_SHA = '8e0abf4f611752f74f0f726f77f25e7bfef043c964451b96cffe5cf2089f3886'
VIDEOS = ('gui_a.m2v', 'gui_b.m2v', 'gui_c.m2v', 'gui_d.m2v', 'intro1.m2v')

def wanted(name):
    """the path the game asks for on the PS5 (its file system tells upper from lower case), or None for files that aren't needed.
    The disc writes "animal logic(lifi).mp3" as ANIMAL_LOGIC_LIFI_.MP3, one of them cut off to .MP"""
    n = name.lower().lstrip('/'); d, f = n.rsplit('/', 1) if '/' in n else ('', n)
    if n == 'ps3_game/param.sfo': return 'PS3_GAME/PARAM.SFO'
    if d == 'ps3_game/usrdir' and f in ('cache_ps3.bin', 'cache_ps3.cnk', 'cache_ps3.dat'): return 'PS3_GAME/USRDIR/' + f
    if d == 'ps3_game/usrdir/gui/video' and f in VIDEOS: return 'PS3_GAME/USRDIR/gui/video/' + f
    if d == 'ps3_game/usrdir/audio':
        f = f.rsplit('.', 1)[0]
        if f.startswith('intro') and f != 'introenglish': return None
        return 'PS3_GAME/USRDIR/audio/' + (f[:-6] + '(lifi)' if f.endswith('_lifi_') else f).replace('_', ' ') + '.mp3'
    return None

def decrypt(boot, rpcs3, tmp):
    exe = next((os.path.join(rpcs3, x) for x in ('rpcs3.exe', 'rpcs3') if os.path.isfile(os.path.join(rpcs3, x))), None)
    if not exe: sys.exit('no rpcs3 program in ' + rpcs3)
    p = os.path.join(tmp, 'EBOOT.BIN'); open(p, 'wb').write(boot); subprocess.run([exe, '--decrypt', p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    e = os.path.join(tmp, 'EBOOT.elf')
    if not os.path.isfile(e): sys.exit('RPCS3 did not decrypt the program. Start RPCS3 once and check that the PS3 firmware is installed (File > Install Firmware).')
    return e

def home_icon(app, im):
    """the home screen icon from the disc's own pictures, in place of the plain one of the release"""
    pics = {n.upper(): n for n in im.files}
    try:
        b = icon.make(im.read(pics['/PS3_GAME/PIC0.PNG']), im.read(pics['/PS3_GAME/PIC1.PNG'])); open(app + '/sce_sys/icon0.png', 'wb').write(b); print('home screen icon made')
    except Exception as e: print('the home screen icon could not be made from the disc (%s), the plain one stays' % e)

def add(app, iso, rpcs3, elf, flash):
    if not os.path.isfile(app + '/eboot.bin'): sys.exit('no eboot.bin in %s: this has to be the PPSA98137 folder of the release' % app)
    flash = flash or os.path.join(rpcs3, 'dev_flash', 'sys', 'external')
    for f in ('flashATRAC.pic', 'flashMP3.pic'):
        if not os.path.isfile(os.path.join(flash, f)): sys.exit('%s not found in %s: install the PS3 firmware in RPCS3 first' % (f, flash))
    print('checking the disc image'); im = disc.Image(iso)
    with tempfile.TemporaryDirectory() as tmp:
        elf = elf or decrypt(im.read(im.boot), rpcs3, tmp)
        if hashlib.sha256(open(elf, 'rb').read()).hexdigest() != ELF_SHA: sys.exit('the decrypted program is not the expected one (BCUS98137 v01.00)')
        shutil.copyfile(elf, app + '/EBOOT.elf')
    os.makedirs(app + '/dev_flash/sys/external', exist_ok=True)
    for f in ('flashATRAC.pic', 'flashMP3.pic'): shutil.copyfile(os.path.join(flash, f), '%s/dev_flash/sys/external/%s' % (app, f))
    home_icon(app, im)
    todo = [(n, wanted(n)) for n in im.files if wanted(n)]; size = sum(im.size(n) for n, _ in todo)
    if shutil.disk_usage(app).free < size: sys.exit('not enough room: %.1f GB needed' % (size / 1e9))
    for i, (n, w) in enumerate(todo): print('\r%d of %d files' % (i + 1, len(todo)), end='', flush=True); im.copy(n, app + '/game/' + w)
    print('\ndone, %.1f GB. Copy the whole folder to /data/homebrew/ on the PS5: %s' % (size / 1e9, app))

def package(work, libc, extra):
    """used by build.sh: the app without any game file"""
    app = work + '/dist/PPSA98137'; shutil.rmtree(work + '/dist', ignore_errors=True); shutil.copytree(HERE + '/package', app); os.makedirs(app + '/sce_module', exist_ok=True)
    shutil.copyfile(work + '/eboot.bin', app + '/eboot.bin'); shutil.copyfile(libc, app + '/sce_module/libc.prx')
    for d in ('spirv-cache', 'saves'): os.makedirs(app + '/' + d, exist_ok=True); open(app + '/' + d + '/readme.txt', 'w').write('keep this folder\n')
    for f in ('setup.py', 'lift/disc.py', 'lift/icon.py', 'README.md', 'LICENSE', 'THIRD_PARTY.md'): shutil.copyfile(HERE + '/' + f, work + '/dist/' + os.path.basename(f))
    # nothing of the game may be in here, whatever happened to the folder before
    known = {'eboot.bin', 'ms-env.txt', 'sce_module/libc.prx', 'sce_sys/param.json', 'sce_sys/icon0.png', 'spirv-cache/readme.txt', 'saves/readme.txt'}
    have = {os.path.relpath(os.path.join(r, f), app).replace(os.sep, '/') for r, _, fs in os.walk(app) for f in fs}
    if have != known: sys.exit('unexpected files in the package: %s' % sorted(have ^ known))
    shutil.make_archive(work + '/PPSA98137', 'zip', work + '/dist'); print('app:', app); print('release:', work + '/PPSA98137.zip', os.path.getsize(work + '/PPSA98137.zip') // 1000000, 'MB')

if __name__ == '__main__':
    if len(sys.argv) >= 4 and sys.argv[1] == 'package': package(sys.argv[2], sys.argv[3], ''); sys.exit()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); p.add_argument('app'); p.add_argument('iso'); p.add_argument('rpcs3', nargs='?'); p.add_argument('--elf'); p.add_argument('--flash')
    a = p.parse_args()
    if not a.rpcs3 and not (a.elf and a.flash): p.error('give the RPCS3 folder, or both --elf and --flash')
    add(os.path.abspath(a.app), a.iso, a.rpcs3, a.elf, a.flash)
