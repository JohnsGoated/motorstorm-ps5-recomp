"""Reads the user's own MotorStorm disc image (BCUS98137, US, decrypted). Nothing from the game is included here.

usage: disc.py unpack <game.iso> <outdir>     copy the game's files out (the image is only read)
       disc.py plugins <PS3_GAME/USRDIR> <outdir>   the three sound plugins the port converts, out of the packed cache_ps3 archive

The archive decoder (BitReader ... unpack_chunk) is from LumoZitrix/motorstorm-archive-tools, ra_lzh.py:
MIT License, Copyright (c) 2026 LumoZitrix; see THIRD_PARTY.md for the licence text.
"""
import hashlib, os, struct, sys

EBOOT_SHA256 = 'c468f959'   # start of the sum of the launch US disc's EBOOT.BIN
MAGIC = b"RA\x00\x05"
ESC = 0xFF


class BitReader:
    """LSB-first bit reader; raw bytes are taken from the next unconsumed
    byte position while the partially consumed bit byte stays active."""
    __slots__ = ("data", "pos", "buf", "cnt")

    def __init__(self, data, pos=0):
        self.data = data
        self.pos = pos
        self.buf = 0
        self.cnt = 1  # first bit() refills from data[pos]

    def bit(self):
        self.cnt -= 1
        self.buf >>= 1
        if self.cnt == 0:
            self.buf = self.data[self.pos]
            self.pos += 1
            self.cnt = 8
        return self.buf & 1

    def bits_msb(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | self.bit()
        return v

    def raw_byte(self):
        b = self.data[self.pos]
        self.pos += 1
        return b


def build_tree(entries):
    """entries: [(symbol, code, length)] -> (tab, sym) binary trie.
    tab[node*2+bit] = child node (0 = leaf); sym[..] = symbol at leaf."""
    tab = [0xFF] * 1024
    sym = [0] * 1024
    free = 1
    for s, code, length in entries:
        node = 0
        for b in range(length - 1, -1, -1):
            bit = (code >> b) & 1
            idx = node * 2 + bit
            if b == 0:
                tab[idx] = 0
                sym[idx] = s
            else:
                if tab[idx] == 0xFF:
                    tab[idx] = free
                    free += 1
                node = tab[idx]
    return tab, sym


def read_table(bs, nsym):
    """Read one table definition from the bitstream (decoder side)."""
    w_sym = bs.bits_msb(3) + 1
    w_len = bs.bits_msb(3) + 1
    syms, lens = [], []
    for _ in range(nsym):
        syms.append(bs.bits_msb(w_sym))
        lens.append(bs.bits_msb(w_len) + 1)
    codes = []
    cur = lens[0] if lens else 0
    nxt = 0
    for l in lens:
        if l != cur:
            nxt >>= (cur - l)
            cur = l
        codes.append(nxt)
        nxt += 1
    return list(zip(syms, codes, lens))


def walk(bs, tab, sym):
    node = 0
    while True:
        idx = node * 2 + bs.bit()
        node = tab[idx]
        if node == 0:
            return sym[idx]


def parse_header(chunk):
    if chunk[0:4] != MAGIC:
        raise ValueError("bad RA magic")
    unpacked = struct.unpack(">I", chunk[4:8])[0]
    paylen = struct.unpack(">I", chunk[8:12])[0]
    stored = chunk[0xD] != 0
    return unpacked, paylen, stored


def unpack_chunk(chunk):
    """Decode one full chunk (header+payload) -> (bytes, info)."""
    unpacked, paylen, stored = parse_header(chunk)
    payload = chunk[0x10:]
    info = {"unpacked_size": unpacked, "paylen": paylen, "stored": stored,
            "blocks": []}
    if stored:
        return bytes(payload[:unpacked]), info

    bs = BitReader(payload)
    out = bytearray()
    while True:
        if bs.bit() == 0:
            break
        count = (bs.raw_byte() << 8) | bs.raw_byte()
        nsym1 = bs.raw_byte()
        tab1, sym1 = build_tree(read_table(bs, nsym1))   # match length
        nsym2 = bs.raw_byte()
        tab2, sym2 = build_tree(read_table(bs, nsym2))   # literal run length
        nsym3 = bs.raw_byte()
        tab3, sym3 = build_tree(read_table(bs, nsym3))   # distance slot
        info["blocks"].append({"count": count, "nsym": [nsym1, nsym2, nsym3],
                               "start_out": len(out)})
        for _ in range(count):
            L = walk(bs, tab2, sym2)
            if L:
                out += payload[bs.pos:bs.pos + L]
                bs.pos += L
            M = walk(bs, tab1, sym1)
            if M == ESC:
                b1 = bs.bit()
                b2 = bs.bit()
                M = ((((b1 << 1) | b2) << 8) | bs.raw_byte()) + 0xFF
            if M:
                nb = walk(bs, tab3, sym3)
                if nb <= 1:
                    val = nb
                else:
                    val = 2 + bs.bit()
                    for _ in range(nb - 2):
                        val = (val << 1) | bs.bit()
                dist = val + 1
                if dist >= M:
                    p = len(out) - dist
                    out += out[p:p + M]
                else:
                    for _ in range(M):
                        out.append(out[-dist])
    if len(out) != unpacked:
        raise ValueError(f"decode size mismatch: got {len(out)}, want {unpacked}")
    return bytes(out), info


def find(d, name):
    """a file in any upper or lower case"""
    for f in os.listdir(d):
        if f.lower() == name: return os.path.join(d, f)
    sys.exit('not found: %s in %s' % (name, d))


class Image:
    """the files of a disc image: files[name] = [(first sector, bytes), ...]; big files come in several pieces"""
    def __init__(self, iso):
        self.f = open(iso, 'rb'); vd = self.sectors(16, 2048); self.files = {}
        if vd[1:6] != b'CD001': sys.exit('not a disc image: ' + iso)
        self._walk(struct.unpack('<I', vd[158:162])[0], struct.unpack('<I', vd[166:170])[0], '')
        self.boot = next((n for n in self.files if n.upper() == '/PS3_GAME/USRDIR/EBOOT.BIN'), None)
        if not self.boot: sys.exit('no PS3 game on this disc image')
        h = hashlib.sha256(self.read(self.boot)).hexdigest()
        if not h.startswith(EBOOT_SHA256): sys.exit('This is not the US launch disc, BCUS98137 v01.00, or the image is still encrypted (its EBOOT.BIN is %s...).' % h[:16])

    def sectors(self, s, n): self.f.seek(s * 2048); return self.f.read(n)

    def _walk(self, lba, size, p):
        d = self.sectors(lba, size); o = 0
        while o < size:
            n = d[o]
            if n == 0: o = (o // 2048 + 1) * 2048; continue
            r = d[o:o + n]; o += n; at = struct.unpack('<I', r[2:6])[0]; z = struct.unpack('<I', r[10:14])[0]; nm = r[33:33 + r[32]]
            if nm in (b'\0', b'\1'): continue
            nm = p + '/' + nm.decode('latin1').split(';')[0]
            if '..' in nm or '\\' in nm or ':' in nm: sys.exit('odd name on the disc: ' + nm)
            if r[25] & 2: self._walk(at, z, nm)
            else: self.files.setdefault(nm, []).append((at, z))

    def size(self, name): return sum(z for _, z in self.files[name])
    def read(self, name): return b''.join(self.sectors(at, z) for at, z in self.files[name])

    def copy(self, name, to):
        os.makedirs(os.path.dirname(to), exist_ok=True)
        with open(to, 'wb') as o:
            for at, z in self.files[name]:
                self.f.seek(at * 2048)
                while z:
                    b = self.f.read(min(z, 1 << 24))
                    if not b: sys.exit('the disc image ends in the middle of ' + name)
                    o.write(b); z -= len(b)


def unpack(iso, out):
    if os.path.exists(out) and os.listdir(out): sys.exit('the output folder is not empty: ' + out)
    im = Image(iso); names = [n for n in im.files if not n.startswith('/PS3_UPDATE')]
    for n in names: im.copy(n, out + n)
    print('%d files, %.1f GB' % (len(names), sum(im.size(n) for n in names) / 1e9))


PLUGINS = {'compressor': 'ee0ad809', 'reverb': 'ddf6c843', 'filter': '2d53a2f4'}

def plugins(usr, out):
    os.makedirs(out, exist_ok=True); cnk = open(find(usr, 'cache_ps3.cnk'), 'rb').read(); dat = open(find(usr, 'cache_ps3.dat'), 'rb'); rows = {}
    for l in open(find(usr, 'cache_ps3.txt'), encoding='latin1'):
        p = l.rstrip('\r\n').split('\t')
        if len(p) >= 4 and '/110/pic/mstream_dsp_' in p[3]: rows[p[3].split('_dsp_')[1][:-4]] = (int(p[0]), int(p[1]))
    n = struct.unpack('>I', cnk[:4])[0]; size = struct.unpack('>%dI' % n, cnk[4:4 + 4 * n]); at = [0]
    for z in size: at.append(at[-1] + z)
    for name, want in PLUGINS.items():
        o, s = rows[name]; b = b''
        for i in range(o >> 15, (o + s + 0x7FFF) >> 15): dat.seek(at[i]); b += unpack_chunk(dat.read(size[i]))[0]
        b = b[o & 0x7FFF:][:s]
        if len(b) != s or not hashlib.sha256(b).hexdigest().startswith(want): sys.exit('the sound plugin "%s" is not the expected one' % name)
        open('%s/mstream_dsp_%s.pic' % (out, name), 'wb').write(b)
    print('3 sound plugins')


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] not in ('unpack', 'plugins'): sys.exit(__doc__)
    globals()[sys.argv[1]](sys.argv[2], sys.argv[3])
