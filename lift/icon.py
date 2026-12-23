"""The PS5 home screen icon (512x512), made from the pictures on the player's own disc: the race scene of PIC0.PNG with the logo of PIC1.PNG.
Used by setup.py. Only Python's own library, so there is nothing to install."""
import math, struct, zlib

def read_png(b):
    """8-bit RGB or RGBA -> width, height, rows of (r, g, b) triples in one flat list each"""
    if b[:8] != b'\x89PNG\r\n\x1a\n': raise ValueError('not a PNG')
    w, h, depth, kind, _, _, lace = struct.unpack('>IIBBBBB', b[16:29]); p = 8; z = b''
    if depth != 8 or kind not in (2, 6) or lace: raise ValueError('unexpected kind of PNG')
    while p < len(b):
        n = struct.unpack('>I', b[p:p + 4])[0]
        if b[p + 4:p + 8] == b'IDAT': z += b[p + 8:p + 8 + n]
        p += n + 12
    d = zlib.decompress(z); c = 3 if kind == 2 else 4; l = w * c; up = bytearray(l); rows = []
    for y in range(h):
        f = d[y * (l + 1)]; r = bytearray(d[y * (l + 1) + 1:(y + 1) * (l + 1)])
        if f == 1:
            for i in range(c, l): r[i] = (r[i] + r[i - c]) & 255
        elif f == 2:
            for i in range(l): r[i] = (r[i] + up[i]) & 255
        elif f == 3:
            for i in range(l): r[i] = (r[i] + ((r[i - c] if i >= c else 0) + up[i] >> 1)) & 255
        elif f == 4:
            for i in range(l):
                a = r[i - c] if i >= c else 0; u = up[i]; q = up[i - c] if i >= c else 0; e = a + u - q; pa, pu, pq = abs(e - a), abs(e - u), abs(e - q)
                r[i] = (r[i] + (a if pa <= pu and pa <= pq else u if pu <= pq else q)) & 255
        up = r
        if c == 4: r = bytearray(v for i in range(0, l, 4) for v in r[i:i + 3])
        rows.append(r)
    return w, h, rows

def write_png(w, h, rows):
    def part(k, d): return struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d))
    return b'\x89PNG\r\n\x1a\n' + part(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + part(b'IDAT', zlib.compress(b''.join(b'\0' + bytes(r) for r in rows), 9)) + part(b'IEND', b'')

def crop(rows, x0, y0, x1, y1): return [r[x0 * 3:x1 * 3] for r in rows[y0:y1]]

def weights(n, m):
    """Lanczos: which of the n old points make each of the m new ones"""
    s = n / m; k = max(s, 1.0); out = []
    for i in range(m):
        c = (i + .5) * s - .5; W = []
        for j in range(math.ceil(c - 3 * k), math.floor(c + 3 * k) + 1):
            t = (j - c) / k; v = 1.0 if abs(t) < 1e-9 else 0.0 if abs(t) >= 3 else 3 * math.sin(math.pi * t) * math.sin(math.pi * t / 3) / (math.pi * t) ** 2
            if v: W.append((min(max(j, 0), n - 1), v))
        q = sum(v for _, v in W); out.append([(j, v / q) for j, v in W])
    return out

def resize(rows, ch, W, H):
    w, h = len(rows[0]) // ch, len(rows); wx = weights(w, W); wy = weights(h, H)
    a = [[sum(r[j * ch + c] * v for j, v in q) for q in wx for c in range(ch)] for r in rows]
    return [[sum(v * a[j][i] for j, v in q) for i in range(W * ch)] for q in wy]

def outline(rows):
    """which points belong to the logo: everything its white outline encloses, without the small TM beside it"""
    w, h = len(rows[0]) // 3, len(rows); inside = [[True] * w for _ in range(h)]
    q = [(y, x) for y in range(h) for x in (0, w - 1)] + [(y, x) for x in range(w) for y in (0, h - 1)]
    while q:
        y, x = q.pop()
        if 0 <= y < h and 0 <= x < w and inside[y][x] and min(rows[y][x * 3:x * 3 + 3]) <= 150: inside[y][x] = False; q += ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1))
    best = set(); seen = set()
    for y in range(h):
        for x in range(w):
            if inside[y][x] and (y, x) not in seen:
                piece = set(); q = [(y, x)]
                while q:
                    i, j = q.pop()
                    if 0 <= i < h and 0 <= j < w and inside[i][j] and (i, j) not in piece: piece.add((i, j)); q += ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1))
                seen |= piece; best = max(best, piece, key=len)
    return best

def blur(a, r):
    """three box blurs, close to a Gaussian one"""
    for _ in range(3):
        for _ in range(2):
            o = []
            for row in a:
                n = len(row); s = sum(row[:r]); t = []
                for i in range(n): s += (row[i + r] if i + r < n else 0) - (row[i - r - 1] if i > r else 0); t.append(s / (2 * r + 1))
                o.append(t)
            a = [list(c) for c in zip(*o)]
    return a

def make(pic0, pic1):
    N = 512
    _, _, P = read_png(pic0); s = 549; x0 = 12 + min(976 - s, 563 - s // 2); S = resize(crop(P, x0, 9, x0 + s, 9 + s), 3, N, N)
    _, _, Q = read_png(pic1); L = crop(Q, 724, 150, 1196, 228); M = outline(L); ys = [y for y, _ in M]; xs = [x for _, x in M]; t, l, b, r = min(ys), min(xs), max(ys) + 1, max(xs) + 1
    W = 470; H = round((b - t) * W / (r - l)); logo = resize(crop(L, l, t, r, b), 3, W, H); al = resize([[255 if (y, x) in M else 0 for x in range(l, r)] for y in range(t, b)], 1, W, H)
    al = [[0 if v < 96 else 1 if v > 200 else (v - 96) / 104 for v in q] for q in al]; X, Y = 256 - W // 2, int(446 - H / 2)
    sh = [[0.0] * N for _ in range(N)]
    for y in range(H): sh[Y + y + 4][X:X + W] = [v * .92 for v in al[y]]
    sh = blur(sh, 10); out = []
    for y in range(N):
        dark = 1 - min(max((y - 330) / 182, 0), 1) * .75; row = bytearray()
        for x in range(N):
            p = S[y][x * 3:x * 3 + 3]; g = p[0] * .299 + p[1] * .587 + p[2] * .114; k = dark * (1 - sh[y][x]) ** 2; p = [(g + (v - g) * 1.08) * k for v in p]
            if Y <= y < Y + H and X <= x < X + W: a = al[y - Y][x - X]; c = logo[y - Y][(x - X) * 3:(x - X) * 3 + 3]; p = [u * (1 - a) + v * a for u, v in zip(p, c)]
            row += bytes(min(max(int(v + .5), 0), 255) for v in p)
        out.append(row)
    return write_png(N, N, out)
