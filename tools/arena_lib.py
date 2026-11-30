#!/usr/bin/env python3
"""Arena building blocks: compile an arena description into SNES data.

An arena is drawn on the hardware layers the engine already has (the Super FX is
reserved for the fighters):
  * FLOOR  - Mode 7 BG1, 1024x1024 texels, <= 256 unique 8x8 tiles, 64 colours
             (CGRAM 64..127).  The fighting ring is the same octagon as the
             engine's ring-out test (half-width 168, corners cut at 232).
  * PANORAMA - BG2 above the horizon: 512x72 px (360 degrees of yaw), 3 x 15
             colours (BG palettes 1..3), <= 280 tiles (packed into the BG2 map's
             invisible rows), drawn in horizontal BANDS that each scroll at their
             own speed (HDMA line parallax).  A band that scrolls at s/4 of the
             camera repeats every 128*s px, so its art is drawn with that period.
  * SKY    - colour-math backdrop gradient, one HDMA entry per line (R+G on even
             lines, B+G on odd ones), also the haze in the fog band at the horizon.
  * ANIMS  - up to 4 palette slots cycled by the NMI (lava, neon, flicker,
             lightning, surf ...): CGRAM index, frames per step, 1..64 colours.
  * PARTICLES - screen-space sprite weather (snow, petals, embers, rain, bubbles,
             dust, ash, tumbleweed) in OBJ palette 3.
Everything bulky is LZ-compressed (see lz_compress; the 65816 side is lzDecomp).
"""
import math, os
import numpy as np
from PIL import Image

MAPW = 1024
CX = CY = 512
ARENA = 168                     # ring half-width (texels) = engine bounds 330/330/460 hu
HORIZON, FOG, FOCAL, CAMH = 72, 10, 256, 40
FLOOR0 = HORIZON + FOG
PAN_W, PAN_H = 512, 72          # BG2 rows 0..8 (line L shows pan row L-1)
# BG2 tile slots: 0..127 below the map, then the map's never-shown rows 9..30 of
# both screens, then the free words after the BG3 map
PAN_SLOTS = list(range(0, 128)) + list(range(146, 190)) + list(range(210, 254)) + list(range(448, 512))
PART_TILE = 480                # OBJ tiles 480..511 (rows 30-31 of the 2nd name table): 8 cells of 16x16

# ------------------------------------------------------------------ colour helpers
def c5(c):
    r, g, b = (max(0, min(255, int(v))) for v in c)
    return ((b >> 3) << 10) | ((g >> 3) << 5) | (r >> 3)

def mix(a, b, k):
    return tuple(a[i] + (b[i] - a[i]) * k for i in range(3))

def shade(c, k):
    return tuple(max(0, min(255, v * k)) for v in c)

def ramp(a, b, n):
    return [mix(a, b, i / max(1, n - 1)) for i in range(n)]

def hexc(h):
    h = h.lstrip("#"); return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

# ------------------------------------------------------------------ geometry on the floor
class Grid:
    """texel-centre coordinates relative to the arena centre (x right, y down)"""
    def __init__(self):
        ys, xs = np.mgrid[0:MAPW, 0:MAPW].astype(np.float32)
        self.x = xs + 0.5 - CX
        self.y = ys + 0.5 - CY
        self.ix = xs.astype(np.int32)
        self.iy = ys.astype(np.int32)
        self.d = np.hypot(self.x, self.y)
        self.a = np.arctan2(self.y, self.x)
G = None
def grid():
    global G
    if G is None: G = Grid()
    return G

def octagon(r):
    """same rule as the engine: |x|,|y| <= r and |x|+|y| <= r + 64"""
    g = grid(); ax, ay = np.abs(g.x), np.abs(g.y)
    return (ax <= r) & (ay <= r) & (ax + ay <= r + 64)

def hash2(a, b, seed=0):
    """cheap deterministic integer hash of two int arrays (for per-cell variety)"""
    h = (a.astype(np.int64) * 73856093) ^ (b.astype(np.int64) * 19349663) ^ (seed * 83492791)
    h ^= (h >> 13); h *= 0x5bd1e995; h ^= (h >> 15)
    return (h & 0x7FFFFFFF).astype(np.int64)

# ------------------------------------------------------------------ the arena description
class Arena:
    def __init__(self, key, name):
        self.key, self.name = key, name
        self.fpal = []                       # floor colours (<= 64)
        self.floor = np.zeros((MAPW, MAPW), np.uint8)
        self.ppal = [[(0, 0, 0)] * 15 for _ in range(3)]   # panorama palettes 1..3 (index 1..15 each)
        self.pan = np.zeros((PAN_H, PAN_W), np.uint8)     # 0 = sky, 1..15 pal1, 17..31 pal2, 33..47 pal3
        self.bands = [(PAN_H, 4, 0)]          # (lines from the top, speed in quarters 1/2/4, drift px per 16 frames)
        self.sky = [(0, (0, 0, 0)), (FLOOR0, (0, 0, 0))]  # gradient keys (line, rgb)
        self.anims = []                       # (cgram index, frames per step (power of 2), [rgb ...])
        self.particles = None                 # dict(kind, n, colours, ...)
        self.ring_note = ""

    # --- floor palette
    def fc(self, rgb):
        """add a floor colour, return its index"""
        self.fpal.append(tuple(int(v) for v in rgb)); assert len(self.fpal) <= 64, self.key
        return len(self.fpal) - 1
    def framp(self, a, b, n):
        return [self.fc(c) for c in ramp(a, b, n)]
    # --- panorama palette: set colour j (1..15) of palette p (1..3); returns the pan index
    def pc(self, p, j, rgb):
        self.ppal[p - 1][j - 1] = tuple(int(v) for v in rgb)
        return (p - 1) * 16 + j
    def anim(self, cg, step, cols):
        n = len(cols); assert n in (1, 2, 4, 8, 16, 32, 64) and step in (1, 2, 4, 8, 16, 32), (self.key, n, step)
        self.anims.append((cg, step, cols)); assert len(self.anims) <= 6, self.key
    def fcg(self, i): return 64 + i                     # CGRAM index of floor colour i
    def pcg(self, idx): return 16 + idx                 # CGRAM index of panorama index (p-1)*16+j

# ------------------------------------------------------------------ sky -> HDMA (mode 3: CGADSUB x2, COLDATA x2)
def sky_lines(ar):
    keys = sorted(ar.sky)
    out = []
    for y in range(FLOOR0):
        for (y0, c0), (y1, c1) in zip(keys, keys[1:]):
            if y0 <= y <= y1:
                out.append(mix(c0, c1, (y - y0) / max(1, y1 - y0))); break
        else:
            out.append(keys[-1][1])
    return out

def sky_tables(ar):
    """-> (fight table, title table) as bytes: per line set two colour channels"""
    L = sky_lines(ar)
    def ent(n, r, g, b, odd):
        r5, g5, b5 = (min(31, int(v) >> 3) for v in (r, g, b))
        if odd: return bytes([n, 0x20, 0x20, 0x80 | b5, 0x40 | g5])
        return bytes([n, 0x20, 0x20, 0x20 | r5, 0x40 | g5])
    body = bytearray()
    for y, c in enumerate(L): body += ent(1, *c, y & 1)
    fight = body + bytes([1, 0x50, 0x50, 0xE0, 0xE0]) + bytes([0])
    BAND = 176
    title = body + bytes([BAND - FLOOR0, 0x50, 0x50, 0xE0, 0xE0, 2, 0x20, 0x20, 0x60 | 22, 0x60 | 22,
                          2, 0x20, 0x20, 0x60 | 9, 0x60 | 9, 1, 0x00, 0x00, 0xE0, 0xE0, 0])
    return bytes(fight), bytes(title)

# ------------------------------------------------------------------ floor -> Mode 7 data
def _tile_rgb(tiles, pal):
    P = np.array(pal + [(0, 0, 0)] * (64 - len(pal)), np.float32)
    return P[tiles]                          # (n, 64, 3)

def compile_floor(ar, budget=256):
    """-> (map 16384 B, tiles bytes, palette words, n tiles, lost) with tile 0 = map corner"""
    f = ar.floor
    assert f.max() < len(ar.fpal), (ar.key, int(f.max()), len(ar.fpal))
    t = f.reshape(128, 8, 128, 8).transpose(0, 2, 1, 3).reshape(128 * 128, 64)
    uniq, inv, cnt = np.unique(t, axis=0, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    n = len(uniq)
    lost = 0
    if n > budget:
        # k-medoids-ish reduction in colour space: keep the most used / most distinct tiles
        rgb = _tile_rgb(uniq, ar.fpal).reshape(n, -1)
        order = np.argsort(-cnt)
        centres = [order[0]]
        dmin = ((rgb - rgb[order[0]]) ** 2).sum(1)
        # farthest-point seeding weighted by usage
        while len(centres) < budget:
            score = dmin * np.sqrt(cnt)
            c = int(np.argmax(score)); centres.append(c)
            dmin = np.minimum(dmin, ((rgb - rgb[c]) ** 2).sum(1))
        C = np.array(centres)
        for _ in range(3):
            d = np.stack([((rgb - rgb[c]) ** 2).sum(1) for c in C], 1)
            asg = d.argmin(1)
            newC = []
            for k in range(len(C)):
                m = np.where(asg == k)[0]
                if len(m) == 0: newC.append(C[k]); continue
                # medoid = the member used most (keeps real tiles, no blurring)
                newC.append(m[np.argmax(cnt[m])])
            C = np.array(newC)
        d = np.stack([((rgb - rgb[c]) ** 2).sum(1) for c in C], 1)
        asg = d.argmin(1)
        isC = np.zeros(n, bool); isC[C] = True
        lost = int(cnt[~isC].sum())          # map cells whose tile was replaced by a near match
        uniq = uniq[C]; inv = asg[inv]; n = len(uniq)
    # tile 0 must be the map corner (Mode 7 draws tile 0 outside the map)
    corner = inv[0]
    perm = np.arange(n); perm[0], perm[corner] = corner, 0
    rev = np.argsort(perm)
    uniq = uniq[perm]; inv = rev[inv]
    mp = inv.astype(np.uint8).tobytes()
    tiles = (uniq.astype(np.uint8) + 64).tobytes()
    pal = [c5(c) for c in ar.fpal] + [0] * (64 - len(ar.fpal))
    return mp, tiles, pal, n, lost

# ------------------------------------------------------------------ panorama -> BG2 data
def compile_pan(ar):
    """-> (tile bytes per slot range, map screens, palette words, n tiles)"""
    img = ar.pan.copy()
    H, Wd = img.shape
    assert H == PAN_H and Wd == PAN_W
    # every tile uses one palette: move stray pixels to the tile's majority palette
    P = [np.array(p, np.float32) for p in ar.ppal]
    for ty in range(H // 8):
        for tx in range(Wd // 8):
            blk = img[ty * 8:ty * 8 + 8, tx * 8:tx * 8 + 8]
            pals = blk[blk > 0] // 16
            if len(pals) == 0: continue
            main = np.bincount(pals, minlength=3).argmax()
            bad = (blk > 0) & (blk // 16 != main)
            if bad.any():
                for (yy, xx) in zip(*np.where(bad)):
                    v = blk[yy, xx]; src = np.array(ar.ppal[v // 16][(v % 16) - 1], np.float32)
                    j = int(((P[main] - src) ** 2).sum(1).argmin())
                    blk[yy, xx] = main * 16 + j + 1
    tiles = [bytes(64)]                         # logical tile 0 = blank (sky shows through)
    index = {bytes(64): (0, 0)}
    entries = np.zeros((H // 8, Wd // 8), np.uint16)
    for ty in range(H // 8):
        for tx in range(Wd // 8):
            blk = img[ty * 8:ty * 8 + 8, tx * 8:tx * 8 + 8]
            pal = int(blk[blk > 0][0] // 16) if (blk > 0).any() else 0
            low = np.where(blk > 0, blk % 16, 0).astype(np.uint8)
            found = None
            for fl, b in ((0, low), (1, low[:, ::-1]), (2, low[::-1, :]), (3, low[::-1, ::-1])):
                k = b.tobytes()
                if k in index: found = (index[k][0], fl); break
            if found is None:
                index[low.tobytes()] = (len(tiles), 0); found = (len(tiles), 0); tiles.append(low.tobytes())
            li, fl = found
            entries[ty, tx] = (li << 0) | ((pal + 1) << 10) | ((fl & 1) << 14) | ((fl >> 1) << 15)
    n = len(tiles)
    merged = 0
    if n > len(PAN_SLOTS):
        # too many: fold the least used tiles into their closest kept tile (in colour,
        # through the palette they are drawn with; transparency mismatches cost a lot)
        use = np.zeros(n, np.int64); tpal = np.zeros(n, np.int64)
        for e in entries.reshape(-1):
            li = int(e) & 0x3FF; use[li] += 1; tpal[li] = ((int(e) >> 10) & 7) - 1
        def rgbt(li):
            a = np.frombuffer(tiles[li], np.uint8).reshape(64)
            pal = np.array([(0, 0, 0)] + list(ar.ppal[max(0, tpal[li])]), np.float32)
            c = pal[a]; c[a == 0] = (-400, -400, -400)
            return c.reshape(-1)
        V = np.stack([rgbt(i) for i in range(n)])
        order = list(np.argsort(use)); keep = np.ones(n, bool); keep[0] = True
        remap = np.arange(n)
        drop = [i for i in order if i != 0][:n - len(PAN_SLOTS)]
        for i in drop: keep[i] = False
        K = np.where(keep)[0]
        for i in drop:
            d = ((V[K] - V[i]) ** 2).sum(1)
            remap[i] = K[int(np.argmin(d))]; merged += int(use[i])
        newidx = -np.ones(n, np.int64); newidx[K] = np.arange(len(K))
        tiles = [tiles[k] for k in K]
        ent = entries.astype(np.int64)
        li = ent & 0x3FF
        ent = (ent & 0xFC00) | newidx[remap[li]]
        entries = ent.astype(np.uint16)
        n = len(tiles)
    ar.pan_merged = merged
    # logical -> physical tile numbers
    phys = PAN_SLOTS[:n]
    def planar(t):
        a = np.frombuffer(t, np.uint8).reshape(8, 8)
        b = bytearray(32)
        for y in range(8):
            for x in range(8):
                v = a[y, x]
                for p in range(4):
                    if v >> p & 1: b[(p // 2) * 16 + y * 2 + (p & 1)] |= 0x80 >> x
        return bytes(b)
    chunks = []          # (vram word addr, bytes)
    runs = [(0, 128, 0x4000), (128, 172, 0x4000 + 146 * 16), (172, 216, 0x4000 + 210 * 16), (216, 280, 0x4000 + 448 * 16)]
    for a, b, addr in runs:
        if a >= n: break
        chunks.append((addr, b"".join(planar(t) for t in tiles[a:min(b, n)])))
    # map: rows 0..8 of the two 32x32 screens; blank tile entries elsewhere stay 0
    scr = []
    for s in range(2):
        m = bytearray()
        for ty in range(H // 8):
            for tx in range(32):
                e = int(entries[ty, s * 32 + tx])
                li = e & 0x3FF; e = ((e & 0xFC00) | phys[li]) if li else 0
                m += bytes([e & 0xFF, e >> 8])
        scr.append(bytes(m))
    pal = []
    for p in ar.ppal: pal += [0] + [c5(c) for c in p]
    return chunks, scr, pal, n

# ------------------------------------------------------------------ particles (OBJ palette 3)
def particle_tiles(kind):
    """-> list of 16x16 index images (values 0..15) for the particle frames"""
    ims = []
    def new(): return np.zeros((16, 16), np.uint8)
    if kind == "snow":
        for r in (1, 2):
            a = new(); a[7:9, 7:9] = 1
            if r == 2: a[6:10, 7:9] = 1; a[7:9, 6:10] = 1; a[7:9, 7:9] = 2
            ims.append(a)
    elif kind == "petal":
        for f in range(2):
            a = new()
            if f == 0: a[7, 6:9] = 1; a[8, 7:10] = 2
            else: a[6:9, 8] = 1; a[7:10, 7] = 2
            ims.append(a)
    elif kind in ("ember", "ash"):
        a = new(); a[7:9, 7:9] = 1; a[7, 7] = 2; ims.append(a)
        b = new(); b[8, 8] = 1; ims.append(b)
    elif kind == "rain":
        a = new(); a[3:11, 8] = 1; a[3:6, 8] = 2; ims.append(a)
        b = new(); b[5:12, 7] = 1; ims.append(b)
    elif kind == "bubble":
        a = new(); a[6:10, 6:10] = 1; a[7:9, 7:9] = 0; a[6, 7] = 2; ims.append(a)
        b = new(); b[7:9, 7:9] = 1; b[7, 7] = 2; ims.append(b)
    elif kind == "dust":
        a = new(); a[8, 7:9] = 1; ims.append(a)
        b = new(); b[7:9, 8] = 2; ims.append(b)
    elif kind == "tumble":                     # a ball of twigs, two rotation frames
        for f in range(2):
            a = new()
            for k in range(7):                   # crossing twigs through the ball
                ang = k * math.pi / 7 + f * math.pi / 14
                for t in range(-6, 7):
                    x, y = int(round(8 + t * math.cos(ang))), int(round(8 + t * math.sin(ang) * 0.9))
                    if (x - 8) ** 2 + ((y - 8) / 0.9) ** 2 <= 36: a[y, x] = 2 if (t + k) % 3 else 1
            for t in range(48):                  # the rim
                ang = t * 2 * math.pi / 48 + f * 0.2
                x, y = int(round(8 + 6 * math.cos(ang))), int(round(8 + 5.4 * math.sin(ang)))
                a[y, x] = 1 if t % 4 else 3
            ims.append(a)
    return ims

def obj_planar16(a):
    """16x16 index image -> 4 OBJ tiles laid out for a 16x16 sprite (tl, tr at +0/+1, bl, br at +16/+17)"""
    out = {}
    for ty in range(2):
        for tx in range(2):
            b = bytearray(32)
            for y in range(8):
                for x in range(8):
                    v = int(a[ty * 8 + y, tx * 8 + x])
                    for p in range(4):
                        if v >> p & 1: b[(p // 2) * 16 + y * 2 + (p & 1)] |= 0x80 >> x
            out[(ty, tx)] = bytes(b)
    return out

# ------------------------------------------------------------------ LZ (matches lzDecomp in src/arena.s)
#   .word length, then tokens:  0nnnnnnn: n+1 literal bytes follow
#                               1nnnnnnn, .word dist: copy n+3 bytes from (out - dist)
def lz_compress(data):
    data = bytes(data); n = len(data)
    out = bytearray([n & 0xFF, n >> 8])
    heads = {}
    i = 0; lit = bytearray()
    def flush():
        nonlocal lit
        while lit:
            k = lit[:128]; out.append(len(k) - 1); out.extend(k); lit = lit[128:]
    while i < n:
        best_len, best_d = 0, 0
        if i + 3 <= n:
            key = data[i:i + 3]
            cands = heads.get(key, [])
            for j in reversed(cands[-48:]):
                d = i - j
                if d > 32767: continue
                L = 3
                while L < 130 and i + L < n and data[j + L] == data[i + L]: L += 1
                if L > best_len: best_len, best_d = L, d
                if L == 130: break
        if best_len >= 4 or (best_len == 3 and not lit):
            flush()
            out.append(0x80 | (best_len - 3)); out += bytes([best_d & 0xFF, best_d >> 8])
            for k in range(i, i + best_len):
                if k + 3 <= n: heads.setdefault(data[k:k + 3], []).append(k)
            i += best_len
        else:
            if i + 3 <= n: heads.setdefault(data[i:i + 3], []).append(i)
            lit.append(data[i]); i += 1
    flush()
    return bytes(out)

def lz_decompress(blob):
    n = blob[0] | blob[1] << 8; i = 2; out = bytearray()
    while len(out) < n:
        c = blob[i]; i += 1
        if c < 0x80:
            out += blob[i:i + c + 1]; i += c + 1
        else:
            L = (c & 0x7F) + 3; d = blob[i] | blob[i + 1] << 8; i += 2
            for _ in range(L): out.append(out[-d])
    return bytes(out)

# ------------------------------------------------------------------ preview (approximates the SNES view)
def preview(ar, yaw=0.0, fighters=None, dist=130.0, out_scale=2, pan_frame=0):
    """Mode 7 floor + panorama + sky as the game would show them (camera looking at the centre)"""
    W, H = 256, 224
    img = np.zeros((H, W, 3), np.uint8)
    L = sky_lines(ar)
    for y in range(FLOOR0): img[y, :] = [int(v) for v in L[y]]
    # panorama bands
    PP = {0: None}
    rows = 0; speeds = []
    for nrows, spd, drift in ar.bands:
        speeds += [(spd, drift)] * nrows
    while len(speeds) < PAN_H: speeds.append(speeds[-1])
    panX = int(yaw / (2 * math.pi) * 512) % 512
    for y in range(1, HORIZON + 1):
        py = y - 1
        if py >= PAN_H: break
        spd, drift = speeds[py]
        off = (panX * spd // 4 + drift * pan_frame // 16) % 512
        row = ar.pan[py]
        for x in range(W):
            v = row[(x + off) % 512]
            if v: img[y, x] = ar.ppal[v // 16][(v % 16) - 1]
    # floor
    fp = np.array(ar.fpal + [(0, 0, 0)] * (64 - len(ar.fpal)), np.uint8)
    fwd = (math.sin(yaw), -math.cos(yaw)); right = (math.cos(yaw), math.sin(yaw))
    cam = (CX - fwd[0] * dist, CY - fwd[1] * dist)
    xs = np.arange(W) - 128 + 0.5
    corner = int(ar.floor[0, 0])
    for y in range(FLOOR0, H):
        k = y - HORIZON + 0.5
        f = CAMH * FOCAL / k
        lat = xs * f / FOCAL
        wx = cam[0] + fwd[0] * f + right[0] * lat
        wy = cam[1] + fwd[1] * f + right[1] * lat
        ix, iy = np.floor(wx).astype(int), np.floor(wy).astype(int)
        inside = (ix >= 0) & (ix < MAPW) & (iy >= 0) & (iy < MAPW)
        v = np.full(W, corner, np.int32)
        # outside the map: tile 0 (the corner tile) repeats
        cx, cy = ix % 8, iy % 8
        v[~inside] = ar.floor[cy[~inside], cx[~inside]]
        v[inside] = ar.floor[iy[inside], ix[inside]]
        img[y] = fp[v]
    im = Image.fromarray(img, "RGB")
    if fighters:
        for fn in fighters: fn(im)
    return im.resize((W * out_scale, H * out_scale), Image.NEAREST)
