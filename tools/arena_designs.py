"""The 20 new arenas.  Each function returns an arena_lib.Arena.

Floor coordinates: X, Y are integer texels relative to the ring centre (x right, y down);
patterns are aligned to the 8x8 Mode 7 tile grid where they can be, so the floor stays
inside 256 unique tiles.  The ring itself (octagon, half-width 168) never changes: it
is the engine's ring-out boundary.

Panorama: 512 x 72 px for 360 degrees; Pan.layer(period) draws with horizontal wrap
and is tiled to 512.  Bands: (lines, speed 1/2/4 quarters of the camera, drift).
The fight camera ORBITS the fighters, so distant scenery (sky, moons, mountains)
moves at the full camera rate (speed 4, unique art) and things nearer the ring move
less (speed 2 = 256-px repeating art, speed 1 = 128-px).  A band edge must fall on a
row that is all sky or solid across the width, or structures would shear.
"""
import math
import numpy as np
from PIL import Image, ImageDraw
import arena_lib as L
from arena_lib import Arena, grid, octagon, hash2, ramp, mix, shade

R = L.ARENA
W, H = L.PAN_W, L.PAN_H

# ------------------------------------------------------------------ floor toolkit
def base():
    g = grid()
    X = g.ix - L.CX; Y = g.iy - L.CY
    ring = octagon(R); inner = octagon(R - 8)
    return g, X, Y, inner, ring & ~inner, ring

def variant(X, Y, n, seed, cell=8):
    """per-cell variant 0..n-1 (cell aligned to the tile grid)"""
    return hash2(X // cell, Y // cell, seed) % n

def speckle(X, Y, cols, weights, nvar=4, seed=1):
    """pixel noise built from nvar 8x8 patterns: at most nvar tiles per material"""
    v = variant(X, Y, nvar, seed)
    h = hash2((X & 7) + v * 8, (Y & 7) + v * 64, seed + 7) % 1000
    out = np.full(X.shape, cols[0], np.uint8)
    acc = 0
    for c, w in zip(cols[1:], weights):
        lo = acc; acc += int(w * 1000)
        out[(h >= lo) & (h < acc)] = c
    return out

def put(fl, mask, val):
    if np.isscalar(val): fl[mask] = val
    else: fl[mask] = val[mask]

def disc(g, r):
    return g.d < r

def annulus(g, r0, r1):
    return (g.d >= r0) & (g.d < r1)

def boxm(X, Y, x0, y0, x1, y1):
    return (X >= x0) & (X < x1) & (Y >= y0) & (Y < y1)

def segment(g, x0, y0, x1, y1, w):
    """capsule mask around a segment"""
    px, py = g.x, g.y
    dx, dy = x1 - x0, y1 - y0
    t = np.clip(((px - x0) * dx + (py - y0) * dy) / (dx * dx + dy * dy + 1e-9), 0, 1)
    return np.hypot(px - (x0 + t * dx), py - (y0 + t * dy)) <= w / 2

def bayer(X, Y, level):
    """ordered dither: True on `level` (0..16) of 16 cells -> faded paint, tile friendly"""
    m = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]])
    return m[Y & 3, X & 3] < level

def cracks(fl, mask, n, col, seed, length=40):
    rng = np.random.RandomState(seed)
    ys, xs = np.where(mask)
    if len(xs) == 0: return
    for _ in range(n):
        k = rng.randint(len(xs)); x, y = float(xs[k]), float(ys[k])
        ang = rng.uniform(0, 2 * math.pi)
        for s in range(length):
            ang += rng.uniform(-0.5, 0.5)
            x += math.cos(ang); y += math.sin(ang)
            ix, iy = int(x), int(y)
            if not (0 <= ix < L.MAPW and 0 <= iy < L.MAPW) or not mask[iy, ix]: break
            fl[iy, ix] = col
            if rng.rand() < 0.04:                 # fork
                a2 = ang + rng.choice([-1, 1]) * 0.9
                x2, y2 = x, y
                for _ in range(rng.randint(4, 12)):
                    x2 += math.cos(a2); y2 += math.sin(a2)
                    jx, jy = int(x2), int(y2)
                    if 0 <= jx < L.MAPW and 0 <= jy < L.MAPW and mask[jy, jx]: fl[jy, jx] = col

def plates(X, Y, size, cols, seam, seed, offx=0, offy=0):
    """square plates with a seam colour on their edges and per-plate tone"""
    xx, yy = X + offx, Y + offy
    v = hash2(xx // size, yy // size, seed) % len(cols)
    out = np.array(cols, np.uint8)[v]
    edge = ((xx % size) == 0) | ((yy % size) == 0)
    out[edge] = seam
    return out

def planks(X, Y, width, length, cols, seam, seed, vertical=False, grain=None):
    a, b = (Y, X) if vertical else (X, Y)       # a runs along the plank
    row = b // width
    off = (hash2(row, row * 0 + 3, seed) % 4) * (length // 4)
    pa = (a + off)
    v = hash2(pa // length, row, seed + 1) % len(cols)
    out = np.array(cols, np.uint8)[v]
    if grain is not None:
        gl = (b % width == (hash2(pa // length, row, seed + 2) % (width - 2) + 1)) & (hash2(pa // 8, row, seed + 3) % 3 > 0)
        out[gl] = grain
    out[(b % width) == 0] = seam
    out[(pa % length) == 0] = seam
    return out

def bricks(X, Y, w, h, cols, mortar, seed, round_=True):
    row = Y // h
    xx = X + (row % 2) * (w // 2)
    v = hash2(xx // w, row, seed) % len(cols)
    out = np.array(cols, np.uint8)[v]
    lx, ly = xx % w, Y % h
    m = (lx == 0) | (ly == 0)
    if round_:
        m |= ((lx == 1) | (lx == w - 1)) & ((ly == 1) | (ly == h - 1))
    out[m] = mortar
    return out

# ------------------------------------------------------------------ panorama toolkit
class Pan:
    def __init__(self, ar):
        self.ar = ar
    def layer(self, period=512):
        return Layer(self.ar, period)

class Layer:
    """draw with horizontal wrap on a period-wide strip, then commit (tiled to 512)"""
    def __init__(self, ar, period):
        assert 512 % period == 0
        self.ar, self.p = ar, period
        self.im = Image.new("L", (period, H), 0)
        self.d = ImageDraw.Draw(self.im)
    def _xs(self, x):
        return (x - self.p, x, x + self.p)
    def rect(self, x, y, w, h, c):
        for o in self._xs(x): self.d.rectangle([o, y, o + w - 1, y + h - 1], fill=c)
    def poly(self, pts, c):
        for o in (-self.p, 0, self.p): self.d.polygon([(px + o, py) for px, py in pts], fill=c)
    def ellipse(self, x, y, rx, ry, c, outline=None, width=1):
        for o in self._xs(x):
            self.d.ellipse([o - rx, y - ry, o + rx, y + ry], fill=c, outline=outline, width=width)
    def line(self, x0, y0, x1, y1, c, w=1):
        for o in (-self.p, 0, self.p): self.d.line([(x0 + o, y0), (x1 + o, y1)], fill=c, width=w)
    def pix(self, x, y, c):
        if 0 <= y < H: self.im.putpixel((int(x) % self.p, int(y)), c)
    def ridge(self, ybase, amp, harm, c, seed=0, top=0):
        """filled skyline below y = ybase - amp * periodic noise"""
        rng = np.random.RandomState(seed)
        ph = rng.uniform(0, 2 * math.pi, len(harm))
        xs = np.arange(self.p)
        h = np.zeros(self.p)
        for (k, a), f in zip(harm, ph):
            h += a * np.sin(2 * math.pi * k * xs / self.p + f)
        h = ybase - amp * h / max(1e-6, sum(a for _, a in harm))
        arr = np.array(self.im)
        for x in xs:
            y0 = int(max(top, h[x]))
            arr[y0:, x] = np.where(arr[y0:, x] == 0, c, arr[y0:, x]) if False else c
        self.im = Image.fromarray(arr); self.d = ImageDraw.Draw(self.im)
        return h
    def commit(self, y0=0, y1=H, under=False):
        """paste nonzero pixels into the panorama rows y0..y1 (under: only where still empty)"""
        a = np.array(self.im)
        full = np.tile(a, (1, 512 // self.p))
        dst = self.ar.pan
        m = full[y0:y1] > 0
        if under: m &= dst[y0:y1] == 0
        dst[y0:y1][m] = full[y0:y1][m]

def P(p, j): return (p - 1) * 16 + j

def windows(ly, x, y, w, h, lit, dark, seed, sx=3, sy=3, frac=0.45):
    rng = np.random.RandomState(seed)
    for yy in range(y + 1, y + h - 1, sy):
        for xx in range(x + 1, x + w - 1, sx):
            ly.pix(xx, yy, lit if rng.rand() < frac else dark)

def stars(ly, n, cols, seed, y0=0, y1=40):
    rng = np.random.RandomState(seed)
    for _ in range(n):
        ly.pix(rng.randint(ly.p), rng.randint(y0, y1), cols[rng.randint(len(cols))])

def clouds(ly, n, c, c2, seed, y0, y1, rx=(10, 24), ry=(3, 6)):
    rng = np.random.RandomState(seed)
    for _ in range(n):
        x, y = rng.randint(ly.p), rng.randint(y0, y1)
        a, b = rng.randint(*rx), rng.randint(*ry)
        ly.ellipse(x, y, a, b, c)
        ly.ellipse(x - a // 3, y - b // 2, a // 2, b, c2)
        ly.ellipse(x + a // 3, y - b // 3, a // 2, b - 1, c2)

# ================================================================== 1. THE FOUNDRY
def foundry():
    ar = Arena("foundry", "THE FOUNDRY")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    steel = [ar.fc(c) for c in [(46, 42, 42), (54, 50, 48), (62, 56, 52), (40, 36, 36)]]
    rivet = ar.fc((112, 100, 90)); shadow = ar.fc((26, 22, 22))
    seam = ar.fc((255, 120, 30))           # glowing seams (animated)
    seam2 = ar.fc((150, 60, 20))
    lip = [ar.fc(c) for c in [(92, 84, 78), (70, 64, 60), (120, 108, 96)]]
    lava = [ar.fc(c) for c in [(255, 200, 60), (255, 140, 30), (230, 90, 20), (180, 50, 16)]]   # flow (animated)
    crust = ar.fc((70, 30, 14))
    grate = [ar.fc(c) for c in [(30, 28, 28), (48, 44, 42), (18, 16, 16)]]
    rail = ar.fc((84, 66, 50))
    # ring: 32-texel steel plates, glowing seams, rivets in the corners
    pl = plates(X, Y, 32, steel, seam, 3)
    lx, ly = X % 32, Y % 32
    pl[((lx == 1) | (lx == 31)) & ((Y % 32) > 0)] = seam2          # seam glow falloff
    pl[((ly == 1) | (ly == 31)) & ((X % 32) > 0)] = seam2
    for rx, ry in ((4, 4), (27, 4), (4, 27), (27, 27)):
        pl[(lx == rx) & (ly == ry)] = rivet
        pl[(lx == rx + 1) & (ly == ry + 1)] = shadow
    # tread pattern on alternate plates
    tread = (hash2(X // 32, Y // 32, 9) % 3 == 0) & (((lx + ly) % 8) == 0) & (lx > 3) & (lx < 29) & (ly > 3) & (ly < 29)
    pl[tread] = shadow
    put(fl, inner, pl)
    # rim: a heavy steel lip with hazard notches
    rimv = np.full(X.shape, lip[0], np.uint8)
    rimv[(octagon(R - 2)) & ~octagon(R - 6)] = lip[2]
    rimv[~octagon(R - 2)] = lip[1]
    put(fl, rim, rimv)
    # molten channel around the ring (flows: 4 animated colours in diagonal bands)
    chan = octagon(R + 30) & ~octagon(R + 6)
    bank = (octagon(R + 6) & ~ring) | (octagon(R + 34) & ~octagon(R + 30))
    flow = ((X + Y * 2) // 4) % 4
    lv = np.array(lava, np.uint8)[flow]
    lv[speckle(X, Y, [0, 1], [0.10], 4, 21) == 1] = crust
    put(fl, chan, lv)
    put(fl, bank, crust)
    # beyond: iron grating with rail tracks for the ladle carts
    gr = np.full(X.shape, grate[0], np.uint8)
    gr[(X % 8 == 0) | (Y % 8 == 0)] = grate[1]
    gr[(X % 8 == 4) & (Y % 8 == 4)] = grate[2]
    tracks = (np.abs(X) % 96 >= 40) & (np.abs(X) % 96 < 56)
    gr[tracks & ((np.abs(X) % 96 == 42) | (np.abs(X) % 96 == 53))] = rail
    gr[tracks & (Y % 16 < 3)] = rail
    put(fl, ~octagon(R + 34), gr)
    # the far ground (outside the map) is grating too: map corner = plain grating cell
    # animations: seams pulse, lava flows
    ar.anim(ar.fcg(seam), 4, [mix((255, 120, 30), (255, 220, 120), 0.5 + 0.5 * math.sin(i / 16 * 2 * math.pi)) for i in range(16)])
    for k in range(4):
        cyc = [(255, 200, 60), (255, 140, 30), (230, 90, 20), (180, 50, 16)]
        ar.anim(ar.fcg(lava[k]), 8, [cyc[(k + i) % 4] for i in range(4)])
    # --- panorama: furnaces, stacks, gantry; smoky ceiling above
    char = [ar.pc(1, j, c) for j, c in enumerate([(22, 18, 18), (34, 28, 26), (48, 40, 36), (64, 54, 48), (86, 72, 62), (14, 12, 12)], 1)]
    glow = [ar.pc(2, j, c) for j, c in enumerate([(255, 230, 140), (255, 170, 60), (240, 110, 30), (170, 60, 20), (100, 36, 16), (60, 24, 14)], 1)]
    pn = Pan(ar)
    # far wall: dark brick wall with gantry beams (slow band)
    far = pn.layer(256)
    far.rect(0, 30, 256, 42, char[1])
    for x in range(0, 256, 32):
        far.rect(x, 30, 3, 42, char[0])
        far.line(x, 30, x + 32, 46, char[0]); far.line(x + 32, 30, x, 46, char[0])
    far.rect(0, 28, 256, 3, char[2])
    far.rect(0, 46, 256, 2, char[2])
    far.commit(24, 48)
    near = pn.layer(512)
    near.rect(0, 52, 512, 20, char[2])                      # floor-level machinery base
    for i, x in enumerate((20, 150, 300, 420)):
        # furnace: brick body, domed top, glowing mouth, chimney
        near.rect(x, 26, 54, 46, char[3])
        near.ellipse(x + 27, 26, 27, 10, char[3])
        near.rect(x + 4, 30, 46, 3, char[4])
        near.rect(x + 12, 46, 30, 18, glow[3])
        near.rect(x + 15, 49, 24, 12, glow[1])
        near.rect(x + 19, 52, 16, 6, glow[0])
        near.rect(x + 20, 0, 12, 22, char[1])
        near.rect(x + 18, 0, 2, 22, char[0])
        for yy in range(2, 22, 6): near.rect(x + 18, yy, 16, 1, char[2])
    # big pipes and a ladle between the furnaces
    for x in (90, 240, 370, 490):
        near.rect(x, 36, 34, 6, char[2]); near.rect(x, 36, 34, 1, char[4])
        near.ellipse(x + 17, 56, 15, 9, char[1]); near.ellipse(x + 17, 52, 13, 3, glow[2])
        near.rect(x + 15, 20, 4, 30, char[0])
    # molten spill glow along the bottom
    for x in range(0, 512, 4):
        near.pix(x, 70, glow[2]); near.pix(x + 2, 71, glow[3])
    near.commit(0, 72)
    ar.bands = [(72, 4, 0)]               # indoors: one band (furnaces span every row)
    ar.anim(ar.pcg(glow[1]), 4, [mix((255, 170, 60), (255, 230, 150), abs(math.sin(i / 8 * math.pi))) for i in range(8)])
    ar.sky = [(0, (16, 10, 10)), (40, (40, 18, 12)), (72, (130, 50, 20)), (81, (190, 80, 28))]
    ar.particles = dict(colours=[(255, 170, 60), (255, 230, 140)], sway=3,
                        groups=[dict(kind="ember", n=10, vx=2, vy=-10, y0=70, y1=210, sway=True)])
    return ar

# ================================================================== 2. UNDERGROUND STATION
def station():
    ar = Arena("station", "UNDERGROUND STATION")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    tile = [ar.fc(c) for c in [(150, 150, 144), (140, 140, 134), (158, 156, 148), (128, 128, 124)]]
    grout = ar.fc((86, 86, 84)); grime = ar.fc((112, 110, 104))
    yel = ar.fc((200, 170, 60)); yel2 = ar.fc((150, 128, 50))
    conc = [ar.fc(c) for c in [(96, 96, 94), (84, 84, 82), (104, 102, 98)]]
    bed = [ar.fc(c) for c in [(40, 38, 36), (52, 48, 44), (30, 28, 28)]]
    sleeper = ar.fc((64, 52, 42)); railc = ar.fc((150, 150, 156)); rail2 = ar.fc((90, 90, 96))
    light = ar.fc((176, 174, 160))       # light pools under the tubes (flicker)
    # platform tiles 16x16 with grout + grime
    pt = plates(X, Y, 16, tile, grout, 5)
    gm = speckle(X, Y, [0, 1], [0.12], 4, 8) == 1
    pt[gm & (pt != grout)] = grime
    # light pools: rows of lit tiles under the ceiling tubes (z every 96)
    pool = (np.abs(((Y + 48) % 96) - 48) < 18) & (pt != grout)
    pt[pool & (hash2(X // 16, Y // 16, 2) % 2 == 0)] = light
    put(fl, inner, pt)
    # yellow tactile safety strip along both platform edges (x = +-150) inside the ring
    strip = (np.abs(np.abs(X) - 146) < 6) & inner
    ss = np.where(((X % 4) == 0) & ((Y % 4) == 0), yel2, yel)
    put(fl, strip, ss)
    put(fl, rim, np.where(Y % 8 == 0, conc[1], conc[2]))
    # outside: the platform continues along y; tracks run along y on both sides (|x| 200..330)
    outside = ~ring
    plat = plates(X, Y, 16, tile, grout, 6)
    plat[gm & (plat != grout)] = grime
    put(fl, outside, plat)
    ax = np.abs(X)
    edge = outside & (ax >= 176) & (ax < 190)
    put(fl, edge, np.where(((X % 4) == 0) & ((Y % 4) == 0), yel2, yel))
    pit = outside & (ax >= 190) & (ax < 330)
    bv = speckle(X, Y, bed, [0.3, 0.2], 4, 12)
    put(fl, pit, bv)
    for c0 in (214, 260, 284, 306):          # two tracks: rails at +-(214..238), (284..306)
        pass
    for tc in (226, 296):
        sl = pit & (np.abs(ax - tc) < 20) & ((Y % 16) < 4)
        put(fl, sl, sleeper)
        for rx in (tc - 11, tc + 11):
            put(fl, pit & (np.abs(ax - rx) < 1.5), railc)
            put(fl, pit & (ax == rx + 2), rail2)
    put(fl, outside & (ax >= 330) & (ax < 346), conc[0])
    far = outside & (ax >= 346)
    put(fl, far, plates(X, Y, 16, [conc[0], conc[2]], grout, 7))
    ar.anim(ar.fcg(light), 2, [(176, 174, 160)] * 9 + [(120, 120, 112), (176, 174, 160), (110, 110, 104), (176, 174, 160)] + [(176, 174, 160)] * 3)
    # --- panorama: tiled wall, pillars, tunnel mouths, signs; ceiling with tubes
    wall = [ar.pc(1, j, c) for j, c in enumerate([(120, 120, 114), (96, 96, 92), (70, 70, 68), (48, 48, 48), (28, 28, 30), (16, 16, 18), (150, 148, 140)], 1)]
    yl = [ar.pc(2, j, c) for j, c in enumerate([(200, 170, 60), (140, 118, 44), (230, 230, 214), (180, 180, 170), (60, 60, 70), (36, 40, 56)], 1)]
    pn = Pan(ar)
    ly = pn.layer(128)
    ly.rect(0, 0, 128, 14, wall[4])                     # ceiling slab
    for x in range(0, 128, 32): ly.rect(x, 0, 4, 14, wall[5])
    ly.rect(10, 9, 22, 2, yl[2]); ly.rect(74, 9, 22, 2, yl[2])   # fluorescent tubes
    ly.rect(0, 14, 128, 58, wall[1])                    # tiled wall
    for yy in range(16, 72, 4): ly.rect(0, yy, 128, 1, wall[2])
    for xx in range(0, 128, 6): ly.rect(xx, 14, 1, 58, wall[2])
    ly.rect(0, 40, 128, 4, yl[0]); ly.rect(0, 44, 128, 1, yl[1])     # yellow band
    ly.commit(0, 72)
    near = pn.layer(512)
    for i, x in enumerate(range(0, 512, 128)):
        # tunnel mouth: dark arch with a distant signal light
        near.rect(x + 40, 34, 48, 38, wall[5]); near.ellipse(x + 64, 34, 24, 12, wall[5])
        near.rect(x + 44, 38, 40, 34, wall[4]); near.ellipse(x + 64, 38, 20, 9, wall[4])
        near.rect(x + 62, 50, 3, 3, yl[0] if i % 2 else P(2, 7))
        # pillars
        for px in (x + 6, x + 104):
            near.rect(px, 12, 14, 60, wall[0]); near.rect(px, 12, 2, 60, wall[6]); near.rect(px + 12, 12, 2, 60, wall[2])
            near.rect(px - 2, 12, 18, 3, wall[2])
        # station sign
        near.rect(x + 22, 24, 18, 8, yl[5]); near.rect(x + 24, 26, 14, 1, yl[2]); near.rect(x + 24, 29, 10, 1, yl[3])
    near.commit(0, 72)
    ar.ppal[1][6] = (255, 60, 50)
    ar.bands = [(72, 4, 0)]
    ar.anim(ar.pcg(yl[2]), 2, [(230, 230, 214)] * 11 + [(90, 90, 84), (230, 230, 214), (120, 120, 110)] + [(230, 230, 214)] * 2)
    ar.sky = [(0, (20, 20, 22)), (60, (36, 36, 38)), (81, (24, 24, 26))]
    ar.particles = dict(colours=[(150, 150, 140), (110, 110, 104)], sway=4,
                        groups=[dict(kind="dust", n=8, vx=1, vy=1, y0=40, y1=210, sway=True)])
    return ar

# ================================================================== 3. ROOFTOP SHOWDOWN
def rooftop():
    ar = Arena("rooftop", "ROOFTOP SHOWDOWN")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    conc = [ar.fc(c) for c in [(70, 74, 92), (62, 66, 84), (78, 82, 100), (56, 58, 76)]]
    joint = ar.fc((44, 46, 62)); paint = ar.fc((196, 196, 206)); paint2 = ar.fc((120, 122, 140))
    yel = ar.fc((206, 180, 70)); yel2 = ar.fc((130, 114, 60))
    redl = ar.fc((255, 50, 50)); whitel = ar.fc((255, 255, 255))       # perimeter lights (blink)
    grav = [ar.fc(c) for c in [(46, 44, 62), (56, 54, 72), (38, 36, 52)]]
    par = ar.fc((84, 84, 104)); par2 = ar.fc((110, 110, 130))
    city = [ar.fc(c) for c in [(10, 8, 26), (16, 12, 36), (255, 220, 140), (140, 180, 255), (255, 120, 200)]]
    # helipad: concrete squares, a painted circle and the H
    cp = plates(X, Y, 32, conc, joint, 4)
    put(fl, inner, cp)
    circ = annulus(g, 108, 116) & inner
    put(fl, circ & bayer(X, Y, 12), paint)
    put(fl, circ & ~bayer(X, Y, 12), paint2)
    hm = (boxm(X, Y, -40, -48, -24, 48) | boxm(X, Y, 24, -48, 40, 48) | boxm(X, Y, -24, -8, 24, 8))
    put(fl, hm & bayer(X, Y, 13), paint); put(fl, hm & ~bayer(X, Y, 13), paint2)
    # landing marks: yellow chevrons at the four sides
    for s in (-1, 1):
        chev = (np.abs(X) < 24) & (np.abs(s * Y - 140 + np.abs(X) * 0.5) < 3)
        put(fl, chev & inner, yel)
    put(fl, rim, np.where(bayer(X, Y, 8), yel, yel2))
    # perimeter lights: every 24 texels along the rim (alternating red / white)
    lights = rim & ~octagon(R - 3) & octagon(R - 1) & ((((X + Y) // 3) % 8) == 0)
    put(fl, lights & ((((X - Y) // 24) % 2) == 0), redl)
    put(fl, lights & ((((X - Y) // 24) % 2) == 1), whitel)
    # gravel roof to the parapet, then the city far below
    roof = octagon(R + 110) & ~ring
    put(fl, roof, speckle(X, Y, grav, [0.3, 0.25], 4, 31))
    para = octagon(R + 118) & ~octagon(R + 110)
    put(fl, para, np.where(octagon(R + 114), par2, par))
    below = ~octagon(R + 118)
    cv = speckle(X, Y, [city[0], city[1], city[2], city[3], city[4]], [0.25, 0.03, 0.02, 0.01], 4, 77)
    put(fl, below, cv)
    ar.anim(ar.fcg(redl), 8, [(255, 50, 50), (255, 50, 50), (90, 16, 20), (40, 10, 14)])
    ar.anim(ar.fcg(whitel), 4, [(255, 255, 255)] + [(60, 60, 80)] * 7)
    # --- panorama: stars + moon (slow), far skyline (half speed), the parapet + nearby roofs (full)
    far = [ar.pc(1, j, c) for j, c in enumerate([(30, 22, 64), (40, 30, 80), (52, 40, 100), (255, 220, 140), (150, 190, 255), (255, 140, 210), (24, 18, 50), (255, 60, 60)], 1)]
    near = [ar.pc(2, j, c) for j, c in enumerate([(14, 10, 30), (22, 18, 42), (34, 28, 58), (255, 60, 60), (200, 200, 230), (90, 80, 140), (255, 210, 120), (48, 42, 70)], 1)]
    sky = [ar.pc(3, j, c) for j, c in enumerate([(230, 230, 255), (150, 150, 200), (240, 236, 210), (200, 196, 170)], 1)]
    pn = Pan(ar)
    st = pn.layer(512); stars(st, 40, [sky[0], sky[1]], 5, 0, 22)
    st.ellipse(330, 11, 7, 7, sky[2]); st.ellipse(333, 9, 2, 2, sky[3]); st.ellipse(328, 14, 1, 1, sky[3])
    st.commit(0, 22)
    fs = pn.layer(512)
    rng = np.random.RandomState(4)
    fs.rect(0, 50, 256, 8, far[6])                       # the city mass (solid at the band edge)
    x = 0
    while x < 512:
        w = rng.randint(10, 26); h = rng.randint(10, 32)
        c = far[rng.randint(3)]
        fs.rect(x, 54 - h, w, h + 4, c)
        if rng.rand() < 0.3:
            fs.rect(x + w // 2 - 1, 54 - h - 7, 2, 7, c); fs.pix(x + w // 2, 54 - h - 8, far[7])
        windows(fs, x, 54 - h, w, h, [far[3], far[4], far[5]][rng.randint(3)], c, rng.randint(1000), 3, 3, 0.35)
        x += w + rng.randint(0, 4)
    for xx in range(0, 512, 3): fs.pix(xx, 52 + (xx % 2) * 2, far[3 + (xx // 3) % 3])
    fs.commit(22, 58)
    nr = pn.layer(256)
    nr.rect(0, 58, 256, 14, near[1])                     # nearby rooftops, solid from the band edge
    nr.rect(0, 58, 256, 1, near[7])
    for x0, w in ((20, 70), (130, 50), (200, 50)):
        windows(nr, x0, 60, w, 12, near[6], near[0], x0, 4, 3, 0.3)
    for x0 in range(0, 256, 64):
        nr.rect(x0 + 30, 58, 3, 3, near[2]); nr.pix(x0 + 31, 58, near[3])
    nr.rect(0, 70, 256, 2, near[0])
    nr.commit(58, 72)
    ar.bands = [(58, 4, 0), (14, 2, 0)]
    ar.anim(ar.pcg(near[3]), 8, [(255, 60, 60), (255, 60, 60), (80, 16, 20), (40, 10, 16)])
    ar.sky = [(0, (6, 6, 26)), (36, (20, 14, 56)), (64, (60, 30, 90)), (81, (110, 50, 120))]
    return ar

# ================================================================== 4. PARKING STRUCTURE
def parking():
    ar = Arena("parking", "PARKING STRUCTURE")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    conc = [ar.fc(c) for c in [(112, 112, 108), (104, 104, 100), (120, 118, 112), (96, 96, 94)]]
    joint = ar.fc((78, 78, 76)); crack = ar.fc((70, 70, 70)); oil = ar.fc((72, 72, 74))
    line = ar.fc((178, 176, 164)); line2 = ar.fc((140, 138, 130))
    yel = ar.fc((170, 150, 70)); yel2 = ar.fc((120, 108, 60))
    lit = ar.fc((136, 134, 126))          # fluorescent pools (flicker)
    pil = [ar.fc(c) for c in [(140, 140, 136), (80, 80, 80), (60, 60, 60)]]
    base_ = speckle(X, Y, conc, [0.10, 0.08, 0.05], 3, 41)
    base_[(X % 64 == 0) | (Y % 64 == 0)] = joint
    pool = (np.abs(((X + 64) % 128) - 64) < 28) & (np.abs(((Y + 64) % 128) - 64) < 28)
    base_[pool & ((X + Y) % 2 == 0) & (base_ == conc[0])] = lit
    fl[:] = base_
    # faded stall lines: rows of stalls along x, every 40 texels, both outside and through the ring
    stall = ((X % 40) < 2) & (np.abs((Y % 160) - 80) > 24)
    put(fl, stall & bayer(X, Y, 9), line); put(fl, stall & ~bayer(X, Y, 9) & bayer(X, Y, 14), line2)
    lane = (np.abs((Y % 160) - 80) <= 24)
    arrow = lane & (np.abs((Y % 160) - 80) < 8) & ((X % 160) < 24) & (np.abs((X % 160) - 12 - np.abs((Y % 160) - 80)) < 3)
    put(fl, arrow & bayer(X, Y, 10), line)
    # oil stains in the stalls
    st = (hash2(X // 40, Y // 80, 5) % 5 == 0) & (np.hypot((X % 40) - 20, (Y % 80) - 40) < 9) & ~lane
    put(fl, st & speckle(X, Y, [0, 1], [0.6], 4, 2).astype(bool), oil)
    # pillar footprints (yellow-black banded bases) on a 160 grid outside the ring
    pb = (np.abs(((X + 80) % 160) - 80) < 10) & (np.abs(((Y) % 160) - 80) < 10)
    pb &= ~octagon(R + 20)
    put(fl, pb, np.where((((X + Y) // 4) % 2) == 0, yel, pil[2]))
    cracks(fl, inner, 6, crack, 7, 40)
    cracks(fl, ~ring, 8, crack, 8, 40)
    # the ring: painted yellow curb line, faded
    put(fl, rim, np.where(bayer(X, Y, 10), yel, yel2))
    ar.anim(ar.fcg(lit), 2, [(136, 134, 126)] * 12 + [(104, 104, 100), (136, 134, 126), (100, 100, 96), (136, 134, 126)])
    # --- panorama: ceiling slab with tube lights, pillars, distant ramp and openings
    gr = [ar.pc(1, j, c) for j, c in enumerate([(124, 124, 120), (104, 104, 100), (86, 86, 84), (68, 68, 66), (50, 50, 50), (34, 34, 36), (150, 150, 144)], 1)]
    lt = [ar.pc(2, j, c) for j, c in enumerate([(236, 236, 220), (180, 186, 196), (130, 140, 160), (90, 100, 120), (170, 150, 70), (60, 60, 62)], 1)]
    pn = Pan(ar)
    far = pn.layer(256)
    far.rect(0, 20, 256, 52, gr[4])
    # openings to the outside (pale sky) and a ramp slope
    for x in (16, 144):
        far.rect(x, 30, 80, 12, lt[2]); far.rect(x, 30, 80, 2, lt[1])
        far.poly([(x, 60), (x + 80, 44), (x + 80, 50), (x, 66)], gr[2])
        far.rect(x, 42, 80, 2, gr[3])
    far.rect(0, 62, 256, 10, gr[3])
    far.commit(16, 72)
    nr = pn.layer(128)
    nr.rect(0, 0, 128, 18, gr[3])
    nr.rect(0, 16, 128, 4, gr[2])
    for x in (12, 76): nr.rect(x, 12, 30, 3, lt[0]); nr.rect(x, 15, 30, 1, lt[1])
    for px in (0, 64):
        nr.rect(px + 50, 18, 16, 54, gr[1]); nr.rect(px + 50, 18, 3, 54, gr[6]); nr.rect(px + 63, 18, 3, 54, gr[3])
        for yy in range(60, 72, 4): nr.rect(px + 50, yy, 16, 2, lt[4] if (yy // 4) % 2 else gr[5])
    nr.commit(0, 72)
    ar.bands = [(72, 4, 0)]               # indoors: pillars span every row
    ar.anim(ar.pcg(lt[0]), 2, [(236, 236, 220)] * 13 + [(120, 120, 110), (236, 236, 220), (90, 90, 84)])
    ar.sky = [(0, (40, 40, 40)), (81, (70, 70, 68))]
    return ar

# ================================================================== 5. THE COLOSSEUM
def colosseum():
    ar = Arena("colosseum", "THE COLOSSEUM")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    sand = [ar.fc(c) for c in [(206, 172, 116), (194, 160, 106), (214, 182, 128), (180, 146, 96)]]
    rake = ar.fc((184, 150, 100))
    stone = [ar.fc(c) for c in [(176, 160, 132), (160, 144, 118), (190, 176, 148), (140, 124, 100)]]
    mort = ar.fc((112, 98, 78)); gold = ar.fc((222, 180, 70)); gold2 = ar.fc((170, 130, 50))
    wallb = [ar.fc(c) for c in [(150, 128, 96), (120, 100, 76), (98, 82, 62)]]
    blood = ar.fc((140, 60, 40))
    sv = speckle(X, Y, sand, [0.3, 0.2, 0.15], 4, 51)
    fl[:] = sv
    # raked arcs in the sand
    rk = ((g.d.astype(np.int32) % 12) == 0) & speckle(X, Y, [0, 1], [0.7], 4, 52).astype(bool)
    put(fl, rk & ~annulus(g, 0, 40), rake)
    # circular stone boundary markings: block rings at r 150..160 and 56..64, centre emblem
    def stone_ring(r0, r1, nb):
        m = annulus(g, r0, r1)
        seg = ((g.a + math.pi) / (2 * math.pi) * nb).astype(np.int32)
        v = np.array(stone, np.uint8)[hash2(seg, seg * 0 + r0, 3) % 4]
        edge = (((g.a + math.pi) / (2 * math.pi) * nb) % 1.0) < (1.2 / (r0 * 2 * math.pi / nb))
        v[edge] = mort
        put(fl, m, v)
        put(fl, annulus(g, r0 - 1, r0) | annulus(g, r1, r1 + 1), mort)
    stone_ring(150, 160, 48)
    stone_ring(58, 66, 24)
    put(fl, annulus(g, 66, 68), gold2); put(fl, annulus(g, 148, 150), gold2)
    # emblem: gold laurel ring + star
    put(fl, annulus(g, 20, 24), gold)
    star = (g.d < 18) & (np.cos(5 * g.a) * 8 + 10 > g.d)
    put(fl, star, gold); put(fl, star & (g.d < 6), gold2)
    # the octagon edge itself: sand-coloured stone curb
    put(fl, rim, np.where(octagon(R - 3), stone[1], stone[3]))
    # outer arena wall footing far out
    wall = ~octagon(R + 200)
    put(fl, wall, bricks(X, Y, 16, 8, wallb, wallb[2], 9))
    put(fl, octagon(R + 200) & ~octagon(R + 192), wallb[2])
    # a few dark stains
    st = (hash2(X // 24, Y // 24, 11) % 37 == 0) & (np.hypot((X % 24) - 12, (Y % 24) - 12) < 4) & ~ring
    put(fl, st, blood)
    # --- panorama: tiered arches with crowd, banners, statues; afternoon sky with clouds
    sw = [ar.pc(1, j, c) for j, c in enumerate([(226, 200, 156), (204, 178, 134), (176, 150, 110), (140, 116, 84), (100, 80, 58), (64, 50, 36), (248, 228, 186)], 1)]
    cr = [ar.pc(2, j, c) for j, c in enumerate([(180, 60, 50), (220, 180, 80), (90, 110, 170), (230, 220, 200), (120, 80, 60), (190, 40, 40), (240, 200, 70), (150, 30, 30)], 1)]
    sk = [ar.pc(3, j, c) for j, c in enumerate([(255, 255, 250), (230, 236, 244)], 1)]
    pn = Pan(ar)
    cl = pn.layer(512); clouds(cl, 9, sk[1], sk[0], 3, 6, 22); cl.commit(0, 26)
    ly = pn.layer(64)
    # top tier: crowd on the rim, awning poles
    ly.rect(0, 26, 64, 46, sw[2])
    rng = np.random.RandomState(8)
    for yy in range(27, 33):
        for xx in range(0, 64, 2): ly.pix(xx + (yy % 2), yy, cr[rng.randint(5)])
    ly.rect(0, 33, 64, 2, sw[6])
    # three tiers of arches
    for ty, (ah, aw) in enumerate(((10, 10), (12, 12), (14, 12))):
        y0 = 35 + ty * 12
        ly.rect(0, y0, 64, 12, sw[1] if ty % 2 == 0 else sw[0])
        ly.rect(0, y0, 64, 1, sw[6])
        for ax in range(4, 64, 16):
            ly.rect(ax, y0 + 4, aw, 8, sw[4]); ly.ellipse(ax + aw // 2, y0 + 4, aw // 2, 3, sw[4])
            ly.rect(ax + 2, y0 + 6, aw - 4, 6, sw[5])
    ly.commit(0, 72)
    st = pn.layer(256)
    for x in (24, 152):   # banners
        st.rect(x, 33, 10, 22, cr[5]); st.rect(x + 2, 36, 6, 3, cr[6]); st.poly([(x, 55), (x + 5, 50), (x + 10, 55)], 0)
        st.rect(x - 2, 31, 14, 2, sw[4])
    for x in (88, 216):   # statues on pedestals
        st.rect(x, 52, 14, 20, sw[3]); st.rect(x + 4, 34, 6, 18, sw[0]); st.ellipse(x + 7, 31, 3, 3, sw[0])
        st.rect(x + 1, 38, 3, 8, sw[0]); st.rect(x + 10, 36, 3, 10, sw[0])
    st.commit(26, 72)
    ar.bands = [(26, 4, 1), (46, 2, 0)]      # sky far (drifting clouds), the stands nearer
    ar.anim(ar.pcg(cr[5]), 8, [(190, 40, 40), (170, 34, 34), (150, 30, 30), (170, 34, 34)])
    ar.anim(ar.pcg(cr[1]), 4, [(220, 180, 80), (180, 60, 50), (230, 220, 200), (90, 110, 170)])
    ar.sky = [(0, (90, 150, 220)), (50, (150, 190, 230)), (81, (240, 220, 180))]
    ar.particles = dict(colours=[(230, 200, 150), (200, 170, 120)], sway=6,
                        groups=[dict(kind="dust", n=6, vx=4, vy=1, y0=60, y1=200, sway=True)])
    return ar


# ================================================================== 6. SACRED COURTYARD
def courtyard():
    ar = Arena("courtyard", "SACRED COURTYARD")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    slab = [ar.fc(c) for c in [(150, 144, 132), (138, 132, 120), (160, 154, 142), (128, 122, 112)]]
    joint = ar.fc((96, 90, 82)); moss = ar.fc((92, 110, 70))
    wood = [ar.fc(c) for c in [(110, 62, 40), (86, 46, 30)]]
    grav = [ar.fc(c) for c in [(196, 192, 178), (180, 176, 162), (210, 206, 194)]]
    rakel = ar.fc((160, 156, 142))
    petal = [ar.fc(c) for c in [(240, 170, 190), (220, 130, 160)]]
    step = [ar.fc(c) for c in [(120, 116, 108), (100, 96, 90)]]
    grass = [ar.fc(c) for c in [(70, 96, 58), (58, 82, 48)]]
    # large rectangular slabs 32 x 16, staggered rows
    sl = bricks(X, Y, 32, 16, slab, joint, 61, round_=False)
    mz = speckle(X, Y, [0, 1], [0.05], 4, 62) == 1
    sl[mz & (np.abs(((X % 32) - 16)) > 12)] = moss
    put(fl, inner, sl)
    put(fl, rim, np.where(octagon(R - 4), wood[0], wood[1]))      # wooden border beam
    # raked gravel all around: concentric rake lines about the centre
    gv = speckle(X, Y, grav, [0.25, 0.2], 4, 63)
    gv[(g.d.astype(np.int32) % 6) == 0] = rakel
    put(fl, ~ring, gv)
    # stepping stones and moss islands
    for k in range(10):
        a = k * 2 * math.pi / 10 + 0.3; rr = 240 + (k % 3) * 40
        cx, cy = rr * math.cos(a), rr * math.sin(a)
        m = (np.hypot(g.x - cx, g.y - cy) < 14) & ~ring
        put(fl, m, step[0]); put(fl, m & (np.hypot(g.x - cx + 3, g.y - cy - 3) < 10), step[1])
    for k in range(6):
        a = k * 2 * math.pi / 6 + 0.9; cx, cy = 300 * math.cos(a), 300 * math.sin(a)
        m = (np.hypot(g.x - cx, (g.y - cy) * 1.4) < 40) & ~ring
        put(fl, m, np.where(speckle(X, Y, [0, 1], [0.3], 4, 64) == 1, grass[1], grass[0]))
    # fallen petals
    pm = (speckle(X, Y, [0, 1, 2], [0.012, 0.008], 4, 65))
    put(fl, pm == 1, petal[0]); put(fl, pm == 2, petal[1])
    # --- panorama: torii, temple halls, cherry trees, green hills
    rd = [ar.pc(1, j, c) for j, c in enumerate([(200, 40, 30), (150, 28, 22), (90, 50, 36), (64, 34, 26), (46, 26, 20), (120, 70, 50), (230, 220, 200), (30, 22, 20)], 1)]
    pk = [ar.pc(2, j, c) for j, c in enumerate([(250, 200, 214), (236, 160, 186), (210, 120, 150), (110, 70, 60), (80, 50, 44)], 1)]
    gn = [ar.pc(3, j, c) for j, c in enumerate([(120, 160, 110), (96, 136, 90), (74, 110, 72), (150, 180, 150), (180, 200, 190)], 1)]
    pn = Pan(ar)
    hills = pn.layer(512)
    hills.ridge(44, 18, [(2, 1.0), (5, 0.5), (9, 0.25)], gn[3], seed=1, top=14)
    hills.ridge(54, 12, [(3, 1.0), (7, 0.5)], gn[1], seed=2, top=30)
    hills.commit(0, 60)
    mid = pn.layer(256)
    mid.rect(0, 60, 256, 12, gn[2])
    # temple hall with a curved double roof
    for x in (30, 160):
        mid.rect(x + 6, 46, 50, 16, rd[2]); mid.rect(x + 10, 50, 42, 10, rd[3])
        for c in range(x + 12, x + 52, 8): mid.rect(c, 50, 2, 12, rd[1])
        mid.poly([(x - 4, 47), (x + 31, 36), (x + 66, 47), (x + 58, 44), (x + 31, 39), (x + 4, 44)], rd[7])
        mid.poly([(x + 8, 38), (x + 31, 28), (x + 54, 38), (x + 46, 36), (x + 31, 31), (x + 16, 36)], rd[7])
        mid.rect(x + 22, 38, 18, 6, rd[2])
    # cherry trees
    rng = np.random.RandomState(6)
    for x in (100, 120, 225, 244, 8):
        mid.rect(x - 1, 50, 3, 12, pk[3]); mid.line(x, 54, x - 6, 46, pk[4]); mid.line(x, 54, x + 6, 47, pk[4])
        for _ in range(14):
            mid.ellipse(x + rng.randint(-11, 12), 44 + rng.randint(-6, 5), rng.randint(3, 6), rng.randint(2, 4), pk[rng.randint(3)])
    # torii gate in front
    for x in (92,):
        mid.rect(x - 16, 40, 4, 22, rd[0]); mid.rect(x + 12, 40, 4, 22, rd[0])
        mid.rect(x - 22, 36, 44, 3, rd[0]); mid.rect(x - 24, 34, 48, 2, rd[7]); mid.rect(x - 16, 43, 32, 2, rd[1])
    mid.commit(26, 72)
    ar.bands = [(72, 4, 0)]                # the hills run behind the halls: one band
    ar.sky = [(0, (110, 160, 220)), (50, (190, 210, 230)), (81, (250, 214, 220))]
    ar.particles = dict(colours=[(250, 190, 210), (230, 140, 170)], sway=7,
                        groups=[dict(kind="petal", n=12, vx=3, vy=5, y0=20, y1=220, sway=True)])
    return ar

# ================================================================== 7. CASTLE RUINS
def castle():
    ar = Arena("castle", "CASTLE RUINS")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    cob = [ar.fc(c) for c in [(84, 84, 96), (74, 74, 86), (94, 94, 106), (66, 66, 78), (100, 98, 108)]]
    gap = ar.fc((40, 40, 50)); wet = ar.fc((110, 114, 134)); weed = ar.fc((62, 78, 60))
    wall = [ar.fc(c) for c in [(70, 68, 80), (56, 54, 66), (90, 88, 100)]]
    mud = [ar.fc(c) for c in [(40, 44, 40), (48, 54, 46), (34, 36, 34)]]
    puddle = ar.fc((70, 76, 104)); pud2 = ar.fc((120, 126, 156))
    # cobblestones: staggered rounded stones of 8 x 8, varied
    cb = bricks(X, Y, 8, 8, cob, gap, 71)
    hl = ((X % 8) == 2) & ((Y % 8) == 2) & (hash2(X // 8, Y // 8, 72) % 3 == 0)
    cb[hl] = wet
    cb[(speckle(X, Y, [0, 1], [0.03], 4, 73) == 1) & (cb == gap)] = weed
    put(fl, inner, cb)
    cracks(fl, inner, 8, gap, 74, 30)
    put(fl, rim, bricks(X, Y, 16, 8, wall, wall[1], 75))
    # outside: mud and dark grass with puddles, broken wall stubs
    mv = speckle(X, Y, mud, [0.3, 0.2], 4, 76)
    put(fl, ~ring, mv)
    pd = ((np.hypot(((X + 40) % 120) - 60, (((Y + 10) % 140) - 70) * 1.6) < 18) & (hash2((X + 40) // 120, (Y + 10) // 140, 77) % 3 == 0)) & ~octagon(R + 10)
    put(fl, pd, puddle); put(fl, pd & bayer(X, Y, 3), pud2)
    stubs = ~octagon(R + 60) & octagon(R + 76) & (((g.a * 8 / math.pi) % 2) < 1.1)
    put(fl, stubs, bricks(X, Y, 16, 8, wall, wall[1], 78))
    # --- panorama: storm clouds (drifting), mountains, broken towers and walls
    st = [ar.pc(1, j, c) for j, c in enumerate([(70, 66, 96), (56, 52, 80), (44, 40, 64), (34, 30, 50), (24, 22, 36), (96, 92, 120), (140, 136, 170)], 1)]
    mt = [ar.pc(2, j, c) for j, c in enumerate([(52, 58, 86), (40, 46, 70), (30, 34, 54)], 1)]
    cl = [ar.pc(3, j, c) for j, c in enumerate([(60, 58, 84), (48, 46, 70), (80, 78, 104), (36, 34, 54)], 1)]
    pn = Pan(ar)
    cs = pn.layer(512)
    rng = np.random.RandomState(9)
    for _ in range(26):
        x, y = rng.randint(512), rng.randint(2, 20)
        cs.ellipse(x, y, rng.randint(14, 34), rng.randint(4, 8), cl[rng.randint(4)])
    cs.commit(0, 20)
    mts = pn.layer(512)
    mts.ridge(40, 16, [(3, 1.0), (7, 0.6), (13, 0.3)], mt[0], seed=3, top=26)
    mts.ridge(50, 10, [(4, 1.0), (11, 0.5)], mt[1], seed=4, top=34)
    mts.commit(26, 56)
    ru = pn.layer(256)
    ru.rect(0, 56, 256, 16, st[3])
    # ruined curtain wall with gaps and arched windows
    for x0, w, h in ((0, 50, 12), (60, 40, 8), (150, 70, 14), (230, 26, 10)):
        ru.rect(x0, 56 - h, w, h + 16, st[2])
        for cx in range(x0 + 2, x0 + w - 2, 6): ru.rect(cx, 56 - h - 2, 3, 2, st[2])
        for cx in range(x0 + 6, x0 + w - 6, 14): ru.rect(cx, 60 - h, 4, 6, st[4]); ru.ellipse(cx + 2, 60 - h, 2, 2, st[4])
    # broken towers
    for x0, h, brk in ((100, 34, 1), (200, 28, -1)):
        ru.rect(x0, 56 - h, 18, h + 16, st[1]); ru.rect(x0, 56 - h, 3, h + 16, st[5])
        ru.poly([(x0, 56 - h), (x0 + 18, 56 - h + brk * 6 + 6), (x0 + 18, 56 - h + 12), (x0, 56 - h + 8)], 0)
        for yy in range(60 - h, 56, 9): ru.rect(x0 + 7, yy, 4, 5, st[4])
    ru.commit(56 - 36, 72, under=False)
    ar.bands = [(20, 4, 1), (52, 4, 0)]    # storm clouds drift; mountains + ruins below
    # lightning: backdrop + clouds flash briefly now and then
    flash = [(0, 0, 0)] * 64
    for i in (12, 14, 40): flash[i] = (230, 230, 255)
    flash[13] = (90, 90, 120)
    ar.anim(0, 4, flash)
    cf = [(60, 58, 84)] * 64
    for i in (12, 14, 40): cf[i] = (220, 220, 250)
    ar.anim(ar.pcg(cl[0]), 4, cf)
    ar.sky = [(0, (20, 18, 40)), (40, (40, 40, 70)), (81, (70, 72, 100))]
    ar.particles = dict(colours=[(150, 160, 200), (110, 120, 160)], sway=0,
                        groups=[dict(kind="rain", n=16, vx=-6, vy=60, y0=0, y1=222)])
    return ar

# ================================================================== 8. TEMPLE OF THE SUN
def sun_temple():
    ar = Arena("suntemple", "TEMPLE OF THE SUN")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    ss = [ar.fc(c) for c in [(208, 170, 110), (196, 158, 100), (218, 182, 122), (184, 146, 92)]]
    joint = ar.fc((140, 104, 64)); gold = ar.fc((240, 190, 60)); gold2 = ar.fc((200, 140, 40))
    orange = ar.fc((220, 110, 40)); dark = ar.fc((120, 80, 46)); tq = ar.fc((70, 150, 150))
    sand = [ar.fc(c) for c in [(222, 186, 124), (210, 172, 110), (230, 198, 140)]]
    ripple = ar.fc((196, 158, 100))
    st = plates(X, Y, 32, ss, joint, 81)
    lx, ly = X % 32, Y % 32
    # geometric inlay in every other slab: nested squares / step pattern
    inlay = (hash2(X // 32, Y // 32, 82) % 2 == 0)
    sq = np.maximum(np.abs(lx - 16), np.abs(ly - 16))
    st[inlay & (sq == 10)] = dark
    st[inlay & (sq == 6)] = gold2
    st[inlay & (sq < 3)] = orange
    st[~inlay & ((lx + ly) % 16 == 0) & (sq < 12)] = dark
    put(fl, inner, st)
    # sun disc in the centre with rays
    sd = disc(g, 30)
    put(fl, sd, gold); put(fl, annulus(g, 22, 25), gold2); put(fl, disc(g, 10), orange)
    rays = annulus(g, 32, 78) & (np.cos(16 * g.a) > 0.6)
    put(fl, rays & inner, np.where(g.d < 55, gold, gold2))
    # carved border: zig-zag band on the rim
    zz = ((np.abs(((X + Y) % 8) - 4) + np.abs(((X - Y) % 8) - 4)) < 4)
    put(fl, rim, np.where(zz, tq, dark))
    # desert sand with dune ripples outside
    sv = speckle(X, Y, sand, [0.25, 0.2], 4, 83)
    rp = ((g.y + 14 * np.sin(g.x / 50.0)).astype(np.int32) % 14) == 0
    sv[rp] = ripple
    put(fl, ~ring, sv)
    # --- panorama: sun, pyramids (far), obelisks and columns (near)
    sk = [ar.pc(3, j, c) for j, c in enumerate([(255, 244, 200), (255, 220, 140), (250, 196, 110)], 1)]
    py = [ar.pc(2, j, c) for j, c in enumerate([(230, 180, 110), (196, 146, 86), (170, 120, 70), (220, 190, 140), (200, 160, 100)], 1)]
    cl = [ar.pc(1, j, c) for j, c in enumerate([(232, 196, 132), (210, 170, 110), (180, 140, 86), (146, 108, 64), (110, 78, 46), (240, 190, 60), (250, 230, 180)], 1)]
    pn = Pan(ar)
    far = pn.layer(512)
    far.ellipse(140, 14, 10, 10, sk[1]); far.ellipse(140, 14, 7, 7, sk[0])
    far.ridge(58, 4, [(4, 1.0), (9, 0.5)], py[3], seed=5, top=40)
    for x, h in ((60, 30), (100, 22), (330, 34), (380, 20)):
        far.poly([(x - h, 58), (x, 58 - h), (x + h, 58)], py[1])
        far.poly([(x, 58 - h), (x + h, 58), (x + h // 3, 58)], py[2])
    far.commit(0, 58)
    nr = pn.layer(256)
    nr.rect(0, 58, 256, 14, cl[1]); nr.rect(0, 58, 256, 2, cl[6])
    for x in range(0, 256, 128):
        # colonnade
        for c in range(x + 8, x + 90, 14):
            nr.rect(c, 34, 8, 24, cl[0]); nr.rect(c, 34, 2, 24, cl[6]); nr.rect(c + 6, 34, 2, 24, cl[2])
            nr.rect(c - 2, 31, 12, 3, cl[5]); nr.rect(c - 1, 56, 10, 2, cl[2])
        nr.rect(x + 4, 28, 90, 3, cl[1]); nr.rect(x + 4, 27, 90, 1, cl[6])
        # obelisk
        ox = x + 108
        nr.poly([(ox, 58), (ox + 2, 20), (ox + 6, 14), (ox + 10, 20), (ox + 12, 58)], cl[0])
        nr.poly([(ox + 6, 14), (ox + 10, 20), (ox + 12, 58), (ox + 7, 58)], cl[2])
        nr.poly([(ox + 2, 20), (ox + 6, 14), (ox + 10, 20)], cl[5])
        for yy in range(26, 54, 6): nr.rect(ox + 4, yy, 3, 2, cl[3])
    nr.commit(14, 72)
    ar.bands = [(72, 4, 0)]
    ar.sky = [(0, (60, 110, 190)), (40, (150, 170, 190)), (70, (240, 200, 140)), (81, (250, 180, 110))]
    ar.particles = dict(colours=[(240, 210, 150), (220, 190, 130)], sway=2,
                        groups=[dict(kind="dust", n=10, vx=24, vy=2, y0=70, y1=220, sway=True)])
    return ar

# ================================================================== 9. ORBITAL HANGAR
def hangar():
    ar = Arena("hangar", "ORBITAL HANGAR")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    pnl = [ar.fc(c) for c in [(106, 112, 124), (96, 102, 114), (116, 122, 134), (88, 94, 106)]]
    grid_ = ar.fc((80, 170, 255))            # illuminated grid (pulse)
    gd2 = ar.fc((50, 90, 150)); bolt = ar.fc((150, 156, 170)); vent = ar.fc((60, 64, 74))
    white = ar.fc((220, 226, 236)); white2 = ar.fc((170, 176, 190))
    deck = [ar.fc(c) for c in [(64, 68, 80), (56, 60, 72), (72, 76, 88)]]
    pit = ar.fc((20, 22, 30)); pitl = ar.fc((60, 120, 220))
    pv = plates(X, Y, 32, pnl, grid_, 91)
    lx, ly = X % 32, Y % 32
    pv[((lx == 1) | (lx == 31) | (ly == 1) | (ly == 31)) & (pv != grid_)] = gd2
    pv[(lx == 6) & (ly == 6) | (lx == 25) & (ly == 6) | (lx == 6) & (ly == 25) | (lx == 25) & (ly == 25)] = bolt
    vents = (hash2(X // 32, Y // 32, 92) % 4 == 0) & (np.abs(lx - 16) < 8) & (np.abs(ly - 16) < 6) & (ly % 3 == 0)
    pv[vents] = vent
    put(fl, inner, pv)
    # landing circle and chevrons in white
    put(fl, annulus(g, 96, 100) & bayer(X, Y, 14), white)
    put(fl, annulus(g, 100, 102), white2)
    for a in range(4):
        ang = a * math.pi / 2
        cx, cy = 130 * math.cos(ang), 130 * math.sin(ang)
        m = segment(g, cx - 10 * math.cos(ang + 0.8), cy - 10 * math.sin(ang + 0.8), cx, cy, 4) | segment(g, cx - 10 * math.cos(ang - 0.8), cy - 10 * math.sin(ang - 0.8), cx, cy, 4)
        put(fl, m & inner, white)
    put(fl, rim, np.where(octagon(R - 3) & ~octagon(R - 5), grid_, gd2))
    # deck plating outside, a lit service pit lane along x
    dv = plates(X, Y, 64, deck, deck[1], 93)
    dv[(X % 64 == 32) & (Y % 4 < 2)] = gd2
    put(fl, ~ring, dv)
    lane = ~octagon(R + 24) & (np.abs(Y) < 24)
    put(fl, lane, pit); put(fl, lane & (np.abs(Y) > 20) & (X % 16 < 6), pitl)
    ar.anim(ar.fcg(grid_), 4, [mix((40, 110, 200), (140, 210, 255), 0.5 + 0.5 * math.sin(i / 16 * 2 * math.pi)) for i in range(16)])
    ar.anim(ar.fcg(pitl), 2, [(60, 120, 220) if i < 2 else (20, 40, 80) for i in range(8)])
    # --- panorama: hangar door open to space (stars, planet), spacecraft, gantries
    hl = [ar.pc(1, j, c) for j, c in enumerate([(150, 156, 170), (120, 126, 140), (92, 98, 112), (66, 70, 84), (44, 48, 60), (28, 30, 40), (200, 206, 220), (80, 170, 255)], 1)]
    sp = [ar.pc(2, j, c) for j, c in enumerate([(230, 236, 255), (140, 150, 190), (60, 110, 200), (40, 70, 140), (110, 180, 240), (12, 14, 30)], 1)]
    pn = Pan(ar)
    ly = pn.layer(512)
    ly.rect(0, 0, 512, 72, hl[4])                         # hangar back wall
    for x in range(0, 512, 16): ly.rect(x, 0, 1, 72, hl[5])
    ly.rect(160, 2, 200, 40, sp[5])                       # the open door: space
    stars(ly, 40, [sp[0], sp[1]], 3, 3, 40)
    for o in range(160, 361, 1): pass
    ly.ellipse(300, 44, 34, 30, sp[3]); ly.ellipse(296, 40, 30, 26, sp[2]); ly.ellipse(288, 34, 10, 7, sp[4])
    ly.rect(160, 42, 200, 30, hl[4])
    ly.rect(156, 0, 4, 44, hl[2]); ly.rect(360, 0, 4, 44, hl[2])
    for yy in range(0, 44, 6): ly.rect(152, yy, 4, 3, hl[1]); ly.rect(364, yy, 4, 3, hl[1])
    # the spacecraft: long hull with engines glowing
    hull = [(20, 50), (60, 34), (140, 30), (150, 44), (140, 58), (40, 60)]
    ly.poly(hull, hl[1]); ly.poly([(60, 34), (140, 30), (130, 36), (64, 40)], hl[6])
    ly.poly([(90, 30), (110, 18), (124, 18), (120, 30)], hl[2])
    ly.rect(10, 46, 12, 10, hl[3]); ly.rect(4, 48, 6, 6, hl[7]); ly.rect(4, 49, 3, 4, sp[0])
    for x in range(64, 136, 8): ly.rect(x, 44, 5, 2, hl[7])
    # gantries
    for x0 in (400, 450):
        ly.rect(x0, 10, 4, 62, hl[2]); ly.rect(x0 + 24, 10, 4, 62, hl[2])
        for yy in range(12, 70, 10): ly.line(x0, yy, x0 + 27, yy + 10, hl[3]); ly.rect(x0, yy, 28, 1, hl[3])
    ly.rect(0, 64, 512, 8, hl[3]); ly.rect(0, 64, 512, 1, hl[6])
    for x in range(8, 512, 32): ly.rect(x, 4, 10, 2, hl[6])          # ceiling lights
    ly.commit(0, 72)
    ar.bands = [(72, 4, 0)]
    ar.anim(ar.pcg(hl[7]), 4, [mix((40, 110, 200), (140, 210, 255), 0.5 + 0.5 * math.sin(i / 16 * 2 * math.pi)) for i in range(16)])
    ar.sky = [(0, (14, 16, 26)), (81, (46, 52, 66))]
    return ar

# ================================================================== 10. NEON DISTRICT
def neon():
    ar = Arena("neon", "NEON DISTRICT")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    blk = [ar.fc(c) for c in [(14, 12, 22), (20, 16, 30), (10, 8, 16)]]
    pink = ar.fc((255, 60, 180)); cyan = ar.fc((40, 230, 255))          # neon (animated)
    pink2 = ar.fc((120, 30, 90)); cyan2 = ar.fc((20, 100, 130))
    refl = [ar.fc(c) for c in [(60, 30, 90), (30, 40, 90), (90, 40, 110)]]    # shimmering reflections
    asph = [ar.fc(c) for c in [(26, 24, 36), (32, 30, 44), (20, 18, 30)]]
    lanec = ar.fc((150, 140, 90))
    # black reflective tiles 32 with faint seams, neon hexagon motif
    tv = plates(X, Y, 32, blk, blk[2], 101)
    put(fl, inner, tv)
    # neon pattern: concentric hexagon lines + triangles
    hx = np.maximum(np.abs(g.x) * 0.866 + np.abs(g.y) * 0.5, np.abs(g.y))
    put(fl, inner & (np.abs(hx - 120) < 1.5), pink)
    put(fl, inner & (np.abs(hx - 116) < 1.0), pink2)
    put(fl, inner & (np.abs(hx - 60) < 1.5), cyan)
    put(fl, inner & (np.abs(hx - 64) < 1.0), cyan2)
    for k in range(6):
        a = k * math.pi / 3
        put(fl, inner & segment(g, 60 * math.cos(a + math.pi / 6) * 1.155, 60 * math.sin(a + math.pi / 6) * 1.155,
                                 120 * math.cos(a + math.pi / 6) * 1.155, 120 * math.sin(a + math.pi / 6) * 1.155, 2), cyan2)
    # reflections: soft streaks of colour pooled on the floor
    rf = speckle(X, Y, [0, 1, 2, 3], [0.05, 0.04, 0.03], 4, 102)
    m = inner & (tv != blk[2]) & (fl == tv)
    put(fl, m & (rf == 1), refl[0]); put(fl, m & (rf == 2), refl[1]); put(fl, m & (rf == 3), refl[2])
    put(fl, rim, np.where(octagon(R - 3) & ~octagon(R - 5), pink, blk[1]))
    # wet asphalt street outside with lane markings and neon reflections
    av = speckle(X, Y, asph, [0.3, 0.2], 4, 103)
    av[(np.abs(X % 64 - 32) < 1) & (Y % 24 < 12)] = lanec
    str_ = (hash2(X // 8, Y // 64, 104) % 6 == 0) & ((Y % 64) < 40) & ((X % 8) < 2)
    av[str_ & (hash2(X // 8, Y, 105) % 3 > 0)] = refl[0]
    put(fl, ~ring, av)
    ar.anim(ar.fcg(pink), 2, [(255, 60, 180)] * 13 + [(120, 30, 90), (255, 60, 180), (80, 20, 60)])
    ar.anim(ar.fcg(cyan), 4, [mix((20, 140, 200), (80, 255, 255), 0.5 + 0.5 * math.sin(i / 8 * 2 * math.pi)) for i in range(8)])
    ar.anim(ar.fcg(refl[0]), 8, [(60, 30, 90), (80, 36, 110), (100, 40, 120), (80, 36, 110)])
    ar.anim(ar.fcg(refl[1]), 8, [(30, 40, 90), (36, 60, 110), (40, 80, 130), (36, 60, 110)])
    # --- panorama: far towers (light dots), near buildings with neon signs and a hologram
    tw = [ar.pc(1, j, c) for j, c in enumerate([(40, 20, 70), (52, 28, 90), (30, 16, 54), (255, 220, 140), (150, 200, 255), (255, 120, 220)], 1)]
    nb = [ar.pc(2, j, c) for j, c in enumerate([(20, 12, 36), (28, 18, 48), (38, 26, 62), (255, 60, 180), (40, 230, 255), (255, 230, 90), (140, 100, 255), (14, 8, 24)], 1)]
    hg = [ar.pc(3, j, c) for j, c in enumerate([(120, 200, 255), (80, 140, 220), (180, 230, 255)], 1)]
    pn = Pan(ar)
    far = pn.layer(512)
    rng = np.random.RandomState(12)
    far.rect(0, 44, 512, 10, tw[2])
    x = 0
    while x < 512:
        w = rng.randint(8, 20); h = rng.randint(14, 40)
        far.rect(x, 50 - h, w, h + 4, tw[rng.randint(2)])
        windows(far, x, 50 - h, w, h, tw[3 + rng.randint(3)], tw[0], rng.randint(999), 3, 4, 0.4)
        if rng.rand() < 0.25: far.rect(x + w // 2, 50 - h - 8, 1, 8, tw[1])
        x += w + rng.randint(0, 3)
    far.commit(0, 54)
    nr = pn.layer(256)
    nr.rect(0, 54, 256, 18, nb[1])
    for x0, w in ((0, 40), (44, 56), (104, 36), (144, 64), (212, 44)):
        nr.rect(x0, 54, w, 18, nb[0] if x0 % 3 else nb[7])
        windows(nr, x0, 56, w, 16, nb[6], nb[1], x0, 4, 4, 0.25)
    for x0, c in ((10, nb[3]), (60, nb[4]), (112, nb[5]), (160, nb[3]), (222, nb[4])):
        nr.rect(x0, 56, 18, 6, c); nr.rect(x0 + 2, 58, 14, 2, nb[7])
        for k in range(0, 14, 4): nr.rect(x0 + 2 + k, 58, 2, 2, c)
    nr.commit(54, 72)
    holo = pn.layer(512)
    holo.ellipse(400, 30, 16, 14, hg[1]); holo.ellipse(400, 30, 12, 10, hg[0]); holo.rect(392, 26, 16, 2, hg[2]); holo.rect(394, 32, 12, 2, hg[2])
    holo.commit(0, 54)
    ar.bands = [(54, 4, 0), (18, 2, 0)]
    ar.anim(ar.pcg(nb[3]), 2, [(255, 60, 180)] * 12 + [(90, 20, 60), (255, 60, 180), (60, 14, 40), (255, 60, 180)])
    ar.anim(ar.pcg(hg[0]), 4, [mix((60, 120, 200), (170, 230, 255), 0.5 + 0.5 * math.sin(i / 16 * 2 * math.pi)) for i in range(16)])
    ar.sky = [(0, (20, 6, 40)), (40, (60, 16, 90)), (81, (170, 50, 150))]
    ar.particles = dict(colours=[(140, 160, 255), (200, 210, 255)], sway=0,
                        groups=[dict(kind="rain", n=16, vx=-4, vy=64, y0=0, y1=222)])
    return ar


# ================================================================== 11. ALIEN WASTELAND
def alien():
    ar = Arena("alien", "ALIEN WASTELAND")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    rock = [ar.fc(c) for c in [(64, 40, 84), (54, 32, 72), (74, 48, 96), (44, 26, 60)]]
    vein = ar.fc((120, 255, 170)); vein2 = ar.fc((50, 140, 110))        # glowing veins (pulse)
    crater = ar.fc((36, 20, 50)); crim = ar.fc((96, 66, 120))
    crys = ar.fc((180, 255, 120)); crys2 = ar.fc((90, 170, 70))
    plain = [ar.fc(c) for c in [(80, 52, 96), (70, 44, 86), (90, 60, 108)]]
    rv = speckle(X, Y, rock, [0.3, 0.25, 0.15], 4, 111)
    put(fl, inner, rv)
    cracks(fl, inner, 14, vein, 112, 60)
    # glow halo next to veins
    vm = fl == vein
    halo = (np.roll(vm, 1, 0) | np.roll(vm, -1, 0) | np.roll(vm, 1, 1) | np.roll(vm, -1, 1)) & ~vm & inner
    put(fl, halo, vein2)
    put(fl, rim, np.where(speckle(X, Y, [0, 1], [0.5], 4, 113) == 1, rock[3], crater))
    pv = speckle(X, Y, plain, [0.3, 0.2], 4, 114)
    put(fl, ~ring, pv)
    rng = np.random.RandomState(15)
    for _ in range(22):
        a = rng.uniform(0, 2 * math.pi); rr = rng.uniform(200, 480)
        cx, cy = rr * math.cos(a), rr * math.sin(a); r0 = rng.uniform(10, 28)
        d = np.hypot(g.x - cx, g.y - cy)
        put(fl, (d < r0) & ~octagon(R + 8), crater); put(fl, (d >= r0) & (d < r0 + 3) & ~octagon(R + 8), crim)
    cm = (hash2(X // 16, Y // 16, 116) % 29 == 0) & (np.abs(X % 16 - 8) + np.abs(Y % 16 - 8) < 4) & ~octagon(R + 8)
    put(fl, cm, crys); put(fl, cm & ((X + Y) % 3 == 0), crys2)
    ar.anim(ar.fcg(vein), 4, [mix((60, 180, 120), (170, 255, 200), 0.5 + 0.5 * math.sin(i / 16 * 2 * math.pi)) for i in range(16)])
    ar.anim(ar.fcg(crys), 8, [(180, 255, 120), (140, 220, 100), (110, 190, 90), (140, 220, 100)])
    # --- panorama: two enormous moons, spires and arches, glowing alien towers
    mn = [ar.pc(3, j, c) for j, c in enumerate([(250, 210, 170), (220, 170, 140), (190, 140, 120), (150, 220, 210), (110, 180, 180), (80, 140, 150)], 1)]
    rk = [ar.pc(1, j, c) for j, c in enumerate([(110, 60, 120), (86, 46, 100), (66, 34, 80), (46, 24, 60), (140, 80, 140)], 1)]
    at = [ar.pc(2, j, c) for j, c in enumerate([(40, 30, 60), (60, 44, 84), (170, 255, 140), (255, 120, 200)], 1)]
    pn = Pan(ar)
    sk = pn.layer(512)
    sk.ellipse(120, 30, 34, 34, mn[1]); sk.ellipse(112, 24, 30, 30, mn[0])
    for cx, cy, r in ((100, 20, 5), (124, 34, 4), (108, 40, 3), (130, 16, 3)): sk.ellipse(cx, cy, r, r, mn[2])
    sk.ellipse(360, 18, 14, 14, mn[4]); sk.ellipse(356, 15, 12, 12, mn[3]); sk.ellipse(352, 20, 3, 3, mn[5])
    sk.ridge(52, 10, [(3, 1.0), (8, 0.6)], rk[3], seed=7, top=30)
    # distant alien structures: thin towers with lit tips
    for x in (40, 200, 260, 430):
        sk.rect(x, 26, 3, 26, at[1]); sk.rect(x - 2, 30, 7, 2, at[1]); sk.rect(x, 24, 3, 2, at[2])
    sk.commit(0, 52)
    nr = pn.layer(256)
    nr.rect(0, 52, 256, 20, rk[2])
    # rock formations: arch, mushroom spires
    nr.ellipse(60, 52, 30, 18, rk[1]); nr.ellipse(60, 56, 20, 12, 0) if False else None
    nr.rect(36, 40, 8, 20, rk[1]); nr.rect(76, 40, 8, 20, rk[1]); nr.ellipse(60, 40, 26, 8, rk[0]); nr.ellipse(60, 44, 16, 4, rk[2])
    for x, h in ((140, 18), (170, 12), (220, 16)):
        nr.rect(x - 3, 52 - h, 6, h, rk[1]); nr.ellipse(x, 52 - h, 10, 4, rk[4]); nr.ellipse(x, 52 - h + 1, 8, 2, rk[0])
    nr.ridge(60, 6, [(4, 1.0), (9, 0.5)], rk[3], seed=8, top=52)
    nr.commit(36, 72)
    # the near band starts where the far ridge is solid (row 52)
    ar.bands = [(72, 4, 0)]
    ar.anim(ar.pcg(at[2]), 8, [(170, 255, 140), (90, 160, 80), (170, 255, 140), (255, 255, 200)])
    ar.sky = [(0, (20, 70, 80)), (40, (60, 120, 110)), (70, (200, 120, 120)), (81, (230, 150, 110))]
    ar.particles = dict(colours=[(170, 255, 170), (120, 200, 140)], sway=8,
                        groups=[dict(kind="ember", n=8, vx=2, vy=-3, y0=40, y1=220, sway=True)])
    return ar

# ================================================================== 12. CONTAINMENT FACILITY
def lab():
    ar = Arena("lab", "CONTAINMENT FACILITY")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    wp = [ar.fc(c) for c in [(220, 224, 228), (206, 210, 216), (230, 232, 236)]]
    gp = [ar.fc(c) for c in [(176, 182, 190), (164, 170, 178)]]
    seam = ar.fc((140, 146, 156)); cy_ = ar.fc((60, 230, 240)); cy2 = ar.fc((120, 200, 210))
    warn = ar.fc((255, 120, 40)); warn2 = ar.fc((120, 70, 40))
    grate = [ar.fc(c) for c in [(60, 66, 74), (40, 44, 52), (84, 90, 100)]]
    flight = ar.fc((60, 200, 220))
    # composite panels: 32 x 16 white / gray alternating, seams
    row = Y // 16
    v = np.where(((X // 32) + row) % 3 == 0, gp[0], wp[0])
    v = np.where(hash2(X // 32, row, 121) % 4 == 0, wp[1], v)
    v[((X % 32) == 0) | ((Y % 16) == 0)] = seam
    put(fl, inner, v)
    # cyan light strips in a cross + ring
    put(fl, inner & ((np.abs(X) < 2) | (np.abs(Y) < 2)) & (g.d > 40), cy_)
    put(fl, inner & annulus(g, 38, 42), cy2)
    put(fl, inner & annulus(g, 130, 133), cy_)
    # warning chevrons near the rim
    chev = inner & ~octagon(R - 24) & ((((X + Y) // 6) % 2) == 0)
    put(fl, chev, warn2)
    put(fl, rim, np.where(octagon(R - 3) & ~octagon(R - 5), cy_, gp[1]))
    # dark grating pit outside with floor lights
    gv = np.full(X.shape, grate[0], np.uint8)
    gv[(X % 4 == 0) | (Y % 4 == 0)] = grate[1]
    gv[(X % 32 == 16) & (Y % 32 == 16)] = flight
    gv[(np.abs(X % 64 - 32) < 2)] = grate[2]
    put(fl, ~ring, gv)
    lamp = (np.abs(np.abs(X) - 186) < 3) & (np.abs(Y % 48 - 24) < 3) | (np.abs(np.abs(Y) - 186) < 3) & (np.abs(X % 48 - 24) < 3)
    put(fl, lamp & ~ring, warn)
    ar.anim(ar.fcg(warn), 4, [(255, 120, 40), (255, 120, 40), (255, 60, 30), (90, 30, 20)] * 2 + [(60, 20, 16)] * 8)
    ar.anim(ar.fcg(cy_), 4, [mix((40, 170, 190), (140, 255, 255), 0.5 + 0.5 * math.sin(i / 16 * 2 * math.pi)) for i in range(16)])
    # --- panorama: glass labs, containment pods, machinery, ceiling
    wh = [ar.pc(1, j, c) for j, c in enumerate([(230, 234, 238), (200, 206, 214), (170, 176, 186), (136, 142, 152), (100, 106, 116), (70, 76, 86)], 1)]
    gl = [ar.pc(2, j, c) for j, c in enumerate([(150, 220, 230), (110, 190, 210), (60, 230, 240), (40, 160, 180), (20, 80, 100), (255, 120, 40), (200, 255, 255)], 1)]
    pn = Pan(ar)
    ly = pn.layer(256)
    ly.rect(0, 0, 256, 72, wh[1])
    ly.rect(0, 0, 256, 10, wh[3]); for_ = None
    for x in range(0, 256, 32): ly.rect(x + 4, 7, 24, 2, gl[6])
    ly.rect(0, 62, 256, 10, wh[2]); ly.rect(0, 62, 256, 1, wh[4])
    # glass lab windows with frames
    for x in (6, 134):
        ly.rect(x, 18, 56, 34, wh[4]); ly.rect(x + 2, 20, 52, 30, gl[0]); ly.rect(x + 2, 20, 52, 10, gl[1])
        for xx in range(x + 2, x + 56, 13): ly.rect(xx, 20, 1, 30, wh[3])
        ly.rect(x + 10, 36, 10, 14, wh[2]); ly.rect(x + 34, 40, 14, 10, wh[3])         # equipment inside
    # containment pods: glass cylinders with glowing liquid and a dark silhouette
    for x in (76, 106, 204, 234):
        ly.rect(x - 8, 14, 16, 4, wh[4]); ly.rect(x - 8, 56, 16, 6, wh[4])
        ly.rect(x - 7, 18, 14, 38, gl[3]); ly.rect(x - 6, 18, 12, 38, gl[2]); ly.rect(x - 6, 18, 2, 38, gl[6])
        ly.ellipse(x, 30, 3, 3, gl[4]); ly.rect(x - 2, 33, 4, 12, gl[4]); ly.rect(x - 1, 45, 2, 8, gl[4])
        ly.rect(x - 1, 10, 2, 4, gl[5])                  # warning light
    ly.commit(0, 72)
    ar.bands = [(72, 2, 0)]
    ar.anim(ar.pcg(gl[5]), 4, [(255, 120, 40), (255, 120, 40), (90, 30, 20), (60, 20, 16)])
    ar.anim(ar.pcg(gl[2]), 4, [mix((40, 180, 200), (120, 255, 255), 0.5 + 0.5 * math.sin(i / 8 * 2 * math.pi)) for i in range(8)])
    ar.sky = [(0, (180, 186, 196)), (81, (220, 226, 232))]
    return ar

# ================================================================== 13. SKY TEMPLE
def sky_temple():
    ar = Arena("skytemple", "SKY TEMPLE")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    mar = [ar.fc(c) for c in [(226, 228, 236), (214, 216, 228), (236, 238, 244), (200, 204, 218)]]
    vein = ar.fc((180, 186, 206)); gold = ar.fc((230, 190, 80)); gold2 = ar.fc((180, 140, 60))
    blue = ar.fc((90, 130, 210)); stoneb = ar.fc((150, 156, 176))
    cl = [ar.fc(c) for c in [(240, 244, 252), (210, 222, 244), (180, 200, 236), (150, 178, 226)]]   # clouds (animated)
    # circular stone platform: marble rings of blocks, gold circles and an eight-point star
    seg = ((g.a + math.pi) / (2 * math.pi) * 32).astype(np.int32)
    rr = (g.d // 24).astype(np.int32)
    mv = np.array(mar, np.uint8)[hash2(seg + rr * 7, rr, 131) % 4]
    mv[(g.d % 24) < 1] = vein
    mv[((((g.a + math.pi) / (2 * math.pi) * 32) % 1.0) * (g.d * 2 * math.pi / 32) < 1.0)] = vein
    put(fl, inner, mv)
    for r0 in (46, 98, 146):
        put(fl, annulus(g, r0, r0 + 3) & inner, gold)
    st = inner & (g.d < 44) & (np.abs(np.cos(4 * g.a)) * 30 + 10 > g.d)
    put(fl, st, gold); put(fl, inner & (g.d < 12), blue); put(fl, inner & annulus(g, 12, 14), gold2)
    put(fl, rim, np.where(octagon(R - 3), gold2, stoneb))
    # clouds below the platform: soft bands in 4 animated tones
    cx_ = g.x + 30 * np.sin(g.y / 70.0); cy__ = g.y + 30 * np.sin(g.x / 90.0)
    puff = (np.sin(cx_ / 23.0) + np.sin(cy__ / 31.0) + np.sin((cx_ + cy__) / 47.0))
    lvl = np.clip(((puff + 3) / 6 * 4).astype(np.int32), 0, 3)
    cv = np.array(cl, np.uint8)[lvl]
    put(fl, ~ring, cv)
    put(fl, octagon(R + 6) & ~ring, stoneb)
    for k in range(4):
        cyc = [(240, 244, 252), (210, 222, 244), (180, 200, 236), (150, 178, 226), (180, 200, 236), (210, 222, 244)]
        cyc = cyc[:4]
        ar.anim(ar.fcg(cl[k]), 16, [cyc[(k + i) % 4] for i in range(4)])
    # --- panorama: drifting clouds (far), mountain silhouettes, floating islands with waterfalls
    ck = [ar.pc(3, j, c) for j, c in enumerate([(255, 255, 255), (230, 238, 250), (200, 214, 240)], 1)]
    mt = [ar.pc(2, j, c) for j, c in enumerate([(150, 176, 220), (126, 156, 206), (180, 200, 236)], 1)]
    il = [ar.pc(1, j, c) for j, c in enumerate([(130, 120, 110), (100, 92, 86), (76, 70, 66), (120, 170, 90), (90, 140, 70), (230, 240, 255), (180, 210, 250), (230, 190, 80), (250, 250, 240)], 1)]
    pn = Pan(ar)
    cc = pn.layer(512); clouds(cc, 12, ck[1], ck[0], 13, 4, 20, rx=(16, 34)); cc.commit(0, 24)
    mts = pn.layer(512)
    mts.ridge(56, 18, [(3, 1.0), (7, 0.6), (11, 0.3)], mt[0], seed=11, top=26)
    mts.ridge(60, 8, [(5, 1.0), (9, 0.4)], mt[1], seed=12, top=40)
    for x, w, h in ((60, 40, 14), (210, 56, 18), (380, 36, 12)):
        # floating island: grassy top, rocky underside, a waterfall and a small spire
        mts.ellipse(x + w // 2, 40, w // 2, 4, il[3]); mts.rect(x + 2, 40, w - 4, 3, il[4])
        mts.poly([(x, 42), (x + w, 42), (x + w // 2 + 6, 42 + h), (x + w // 2 - 4, 42 + h + 3)], il[1])
        mts.poly([(x + w // 2, 42), (x + w, 42), (x + w // 2 + 6, 42 + h)], il[2])
        mts.rect(x + w - 10, 42, 3, 18, il[5]); mts.rect(x + w - 10, 42, 1, 18, il[6])
        mts.rect(x + w // 2 - 2, 30, 4, 10, il[8]); mts.poly([(x + w // 2 - 4, 30), (x + w // 2, 25), (x + w // 2 + 4, 30)], il[7])
    mts.rect(0, 62, 512, 10, ck[2])
    clouds(mts, 10, ck[1], ck[0], 14, 60, 70, rx=(20, 40), ry=(3, 5))
    mts.commit(24, 72)
    ar.bands = [(24, 4, 1), (48, 4, 0)]
    ar.anim(ar.pcg(il[5]), 2, [(230, 240, 255), (200, 220, 250), (180, 210, 250), (200, 220, 250)])
    ar.sky = [(0, (60, 120, 220)), (50, (140, 180, 240)), (81, (220, 234, 252))]
    return ar

# ================================================================== 14. THE INFERNO
def inferno():
    ar = Arena("inferno", "THE INFERNO")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    bs = [ar.fc(c) for c in [(34, 26, 26), (28, 22, 22), (42, 32, 30), (22, 18, 18)]]
    crack = ar.fc((255, 140, 30)); crack2 = ar.fc((150, 50, 16))        # glowing cracks (pulse)
    lava = [ar.fc(c) for c in [(255, 220, 80), (255, 150, 40), (230, 80, 20), (170, 40, 16)]]  # flow (animated)
    crust = [ar.fc(c) for c in [(60, 30, 20), (44, 24, 18)]]
    hot = ar.fc((120, 40, 20))
    # black stone slabs: jittered cells with glowing seams between them
    cx = (X + (hash2(Y // 24, Y * 0, 141) % 12)) // 24; cy = Y // 24
    v = np.array(bs, np.uint8)[hash2(cx, cy, 142) % 4]
    edge = (((X + (hash2(Y // 24, Y * 0, 141) % 12)) % 24) == 0) | ((Y % 24) == 0)
    v[edge] = crack
    near_edge = ((((X + (hash2(Y // 24, Y * 0, 141) % 12)) % 24) == 1) | ((Y % 24) == 1)) & ~edge
    v[near_edge & (hash2(X // 8, Y // 8, 143) % 2 == 0)] = crack2
    put(fl, inner, v)
    cracks(fl, inner, 10, crack, 144, 30)
    put(fl, rim, np.where(octagon(R - 3), hot, crust[0]))
    # lava sea: flowing bands with crust islands
    flow = ((X * 2 + Y + (8 * np.sin(Y / 20.0)).astype(np.int32)) // 5) % 4
    lv = np.array(lava, np.uint8)[flow]
    isl = (np.sin(g.x / 37.0) * np.sin(g.y / 29.0) > 0.55)
    lv[isl] = crust[1]; lv[isl & (speckle(X, Y, [0, 1], [0.2], 4, 145) == 1)] = crust[0]
    put(fl, ~ring, lv)
    put(fl, octagon(R + 8) & ~ring, crust[0])
    for k in range(4):
        cyc = [(255, 220, 80), (255, 150, 40), (230, 80, 20), (170, 40, 16)]
        ar.anim(ar.fcg(lava[k]), 8, [cyc[(i - k) % 4] for i in range(4)])
    ar.anim(ar.fcg(crack), 4, [mix((200, 70, 20), (255, 200, 80), 0.5 + 0.5 * math.sin(i / 16 * 2 * math.pi)) for i in range(16)])
    # --- panorama: smoke plumes (drift), the volcano with lava streams, jagged rocks
    sm = [ar.pc(3, j, c) for j, c in enumerate([(70, 40, 40), (54, 30, 30), (90, 54, 46)], 1)]
    vo = [ar.pc(1, j, c) for j, c in enumerate([(50, 26, 22), (38, 20, 18), (28, 14, 14), (18, 10, 10), (66, 34, 28)], 1)]
    lv2 = [ar.pc(2, j, c) for j, c in enumerate([(255, 220, 90), (255, 150, 40), (220, 70, 20), (150, 40, 16)], 1)]
    pn = Pan(ar)
    smk = pn.layer(512)
    rng = np.random.RandomState(16)
    for _ in range(30):
        x = rng.randint(512); y = rng.randint(2, 24)
        smk.ellipse(x, y, rng.randint(12, 28), rng.randint(4, 8), sm[rng.randint(3)])
    smk.commit(0, 12)
    vl = pn.layer(512)
    vl.ridge(60, 8, [(5, 1.0), (13, 0.5)], vo[2], seed=17, top=40)
    # the volcano
    vx = 300
    vl.poly([(vx - 90, 64), (vx - 18, 18), (vx + 18, 18), (vx + 90, 64)], vo[1])
    vl.poly([(vx, 18), (vx + 18, 18), (vx + 90, 64), (vx + 30, 64)], vo[2])
    vl.rect(vx - 16, 16, 32, 3, lv2[1]); vl.rect(vx - 12, 15, 24, 1, lv2[0])
    for k, (dx, sl) in enumerate(((-10, -1.4), (6, 0.6), (14, 1.6))):
        x0 = vx + dx
        for yy in range(19, 62):
            xx = int(x0 + (yy - 19) * sl * 0.5 + 2 * math.sin(yy / 4.0 + k))
            vl.pix(xx, yy, lv2[(yy // 3 + k) % 3]); vl.pix(xx + 1, yy, lv2[2])
    # smoke column out of the crater
    for i in range(6): vl.ellipse(vx + i * 3 - 4, 14 - i * 3, 6 + i * 2, 3 + i, sm[i % 3])
    vl.commit(12, 64)
    nr = pn.layer(512)
    nr.rect(0, 62, 512, 10, vo[3])
    for x, h in ((20, 16), (50, 10), (110, 20), (160, 12), (210, 18), (400, 14), (460, 10)):
        nr.poly([(x - 10, 64), (x - 2, 64 - h), (x + 4, 64 - h + 4), (x + 12, 64)], vo[3])
        nr.poly([(x - 2, 64 - h), (x + 4, 64 - h + 4), (x + 12, 64), (x + 4, 64)], vo[4])
    for x in range(0, 512, 3): nr.pix(x, 70, lv2[(x // 3) % 3]); nr.pix(x + 1, 71, lv2[3])
    nr.commit(12, 72, under=True)
    ar.bands = [(12, 4, 1), (60, 4, 0)]
    ar.anim(ar.pcg(lv2[0]), 4, [(255, 220, 90), (255, 150, 40), (255, 220, 90), (255, 255, 160)])
    ar.sky = [(0, (20, 6, 6)), (36, (70, 16, 10)), (64, (180, 60, 20)), (81, (240, 110, 30))]
    ar.particles = dict(colours=[(255, 170, 50), (255, 230, 120), (90, 80, 80), (60, 54, 54)], sway=4,
                        groups=[dict(kind="ember", n=10, vx=3, vy=-12, y0=60, y1=222, sway=True),
                                dict(kind="ash", n=5, vx=-2, vy=5, y0=0, y1=222, sway=True)])
    return ar

# ================================================================== 15. SUNKEN CITY
def sunken():
    ar = Arena("sunken", "SUNKEN CITY")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    st = [ar.fc(c) for c in [(76, 104, 110), (66, 94, 100), (86, 114, 118), (58, 84, 92)]]
    joint = ar.fc((40, 62, 70)); alg = ar.fc((60, 120, 80)); alg2 = ar.fc((40, 96, 66))
    carve = ar.fc((100, 140, 140)); gold = ar.fc((170, 170, 110))
    sand = [ar.fc(c) for c in [(90, 120, 120), (80, 110, 112), (100, 130, 126)]]
    caus = [ar.fc(c) for c in [(140, 190, 190), (110, 160, 166), (90, 136, 140)]]     # caustics (animated)
    weed = ar.fc((40, 110, 70)); rub = ar.fc((70, 90, 96))
    sv = plates(X, Y, 32, st, joint, 151)
    am = (np.sin(g.x / 13.0 + np.sin(g.y / 17.0)) * np.sin(g.y / 11.0) > 0.5) & (speckle(X, Y, [0, 1], [0.6], 4, 152) == 1)
    sv[am] = alg
    sv[am & ((X + Y) % 4 == 0)] = alg2
    put(fl, inner, sv)
    put(fl, inner & (annulus(g, 70, 73) | annulus(g, 110, 112)), carve)
    tri = inner & (g.d < 66) & (np.abs(np.cos(3 * g.a)) * 26 + 20 > g.d) & (g.d > 18)
    put(fl, tri & ((X + Y) % 2 == 0), carve)
    put(fl, inner & (g.d < 16), gold)
    cracks(fl, inner, 10, joint, 153, 30)
    put(fl, rim, np.where(speckle(X, Y, [0, 1], [0.4], 4, 154) == 1, st[3], joint))
    # seabed with caustic light ripples
    cv = speckle(X, Y, sand, [0.25, 0.2], 4, 155)
    c1 = (np.sin(g.x / 9.0 + np.sin(g.y / 13.0) * 2) + np.sin(g.y / 8.0 + np.sin(g.x / 11.0) * 2))
    cl = np.clip(((c1 + 2) / 4 * 6).astype(np.int32) - 3, -1, 2)
    for k in range(3): cv[cl == k] = caus[k]
    put(fl, ~ring, cv)
    wm = (hash2(X // 16, Y // 16, 156) % 17 == 0) & (np.abs(X % 16 - 8) < 2) & ~octagon(R + 8)
    put(fl, wm, weed)
    rb = (hash2(X // 24, Y // 24, 157) % 23 == 0) & (np.hypot(X % 24 - 12, Y % 24 - 12) < 6) & ~octagon(R + 8)
    put(fl, rb, rub)
    cy_ = [(140, 190, 190), (110, 160, 166), (90, 136, 140)]
    for k in range(3):
        ar.anim(ar.fcg(caus[k]), 8, [cy_[(k + i) % 3] for i in range(3)] + [cy_[(k + 1) % 3]])
    # --- panorama: light rays, a drifting manta, sunken temple, columns and coral
    wa = [ar.pc(3, j, c) for j, c in enumerate([(120, 200, 210), (90, 170, 190), (60, 130, 160)], 1)]
    ru = [ar.pc(1, j, c) for j, c in enumerate([(70, 110, 120), (56, 92, 104), (44, 74, 88), (34, 58, 72), (90, 130, 136), (26, 46, 60)], 1)]
    co = [ar.pc(2, j, c) for j, c in enumerate([(60, 160, 120), (40, 120, 96), (120, 200, 150), (30, 90, 80), (20, 50, 70)], 1)]
    pn = Pan(ar)
    rays = pn.layer(512)
    for x in range(20, 512, 70):
        rays.poly([(x, 0), (x + 10, 0), (x + 30, 40), (x + 18, 40)], wa[2])
    rays.ellipse(200, 20, 18, 4, co[4]); rays.poly([(186, 20), (176, 14), (182, 22)], co[4]); rays.line(214, 20, 226, 22, co[4])
    rays.commit(0, 40)
    far = pn.layer(512)
    far.ridge(56, 10, [(3, 1.0), (8, 0.5)], ru[5], seed=19, top=30)
    # sunken domed temple
    far.rect(330, 36, 60, 22, ru[2]); far.ellipse(360, 36, 22, 12, ru[1]); far.rect(356, 18, 8, 8, ru[1])
    for xx in range(334, 390, 10): far.rect(xx, 40, 4, 18, ru[3])
    far.commit(16, 58)
    nr = pn.layer(256)
    nr.rect(0, 58, 256, 14, ru[3])
    for x in (20, 70, 150, 200):
        h = 30 if x % 100 else 18
        nr.rect(x, 58 - h, 10, h, ru[0]); nr.rect(x, 58 - h, 2, h, ru[4]); nr.rect(x - 2, 58 - h, 14, 3, ru[1])
        if x == 70: nr.poly([(x - 2, 58 - h), (x + 12, 58 - h), (x + 12, 58 - h + 6)], 0)
    nr.rect(90, 40, 40, 4, ru[1]); nr.rect(92, 44, 4, 14, ru[0]); nr.rect(124, 44, 4, 14, ru[0])
    rng = np.random.RandomState(20)
    for x in (8, 46, 112, 176, 236):
        for _ in range(6): nr.ellipse(x + rng.randint(-6, 7), 56 + rng.randint(-6, 3), rng.randint(2, 4), rng.randint(2, 5), co[rng.randint(4)])
    nr.commit(24, 72)
    ar.bands = [(72, 4, 0)]
    ar.anim(ar.pcg(wa[2]), 8, [(60, 130, 160), (70, 145, 170), (80, 160, 180), (70, 145, 170)])
    ar.sky = [(0, (60, 160, 170)), (40, (30, 100, 130)), (81, (14, 50, 80))]
    ar.particles = dict(colours=[(180, 230, 240), (120, 190, 210)], sway=6,
                        groups=[dict(kind="bubble", n=12, vx=0, vy=-8, y0=20, y1=222, sway=True)])
    return ar

# ================================================================== 16. HAUNTED CARNIVAL
def carnival():
    ar = Arena("carnival", "HAUNTED CARNIVAL")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    wd = [ar.fc(c) for c in [(98, 72, 60), (86, 62, 52), (110, 82, 68), (76, 54, 46)]]
    seam = ar.fc((48, 34, 32)); grain = ar.fc((70, 50, 44))
    red = ar.fc((170, 40, 50)); red2 = ar.fc((120, 30, 40)); yel = ar.fc((220, 180, 60)); yel2 = ar.fc((150, 120, 50))
    dirt = [ar.fc(c) for c in [(52, 40, 56), (44, 34, 48), (60, 48, 64)]]
    fog = ar.fc((96, 86, 110)); confetti = [ar.fc(c) for c in [(220, 180, 60), (170, 40, 50), (120, 90, 170)]]
    pv = planks(X, Y, 8, 48, wd, seam, 161, grain=grain)
    put(fl, inner, pv)
    # circus markings, faded: big star, rings, radial wedges
    star = inner & (g.d < 64) & ((np.cos(5 * g.a) * 0.5 + 0.5) * 40 + 24 > g.d)
    put(fl, star & bayer(X, Y, 11), yel); put(fl, star & ~bayer(X, Y, 11), yel2)
    put(fl, inner & annulus(g, 70, 78) & bayer(X, Y, 11), red)
    put(fl, inner & annulus(g, 70, 78) & ~bayer(X, Y, 11), red2)
    wedge = inner & annulus(g, 120, 152) & ((((g.a + math.pi) / (2 * math.pi) * 16).astype(np.int32) % 2) == 0)
    put(fl, wedge & bayer(X, Y, 9), red); put(fl, wedge & ~bayer(X, Y, 9), red2)
    # the stage edge: red / yellow stripes
    stripe = ((((g.a + math.pi) / (2 * math.pi) * 48).astype(np.int32) % 2) == 0)
    put(fl, rim, np.where(stripe, red, yel2))
    # trampled dirt with fog patches and confetti
    dv = speckle(X, Y, dirt, [0.3, 0.2], 4, 162)
    fg = (np.sin(g.x / 41.0) + np.sin(g.y / 53.0 + 1.0) + np.sin((g.x - g.y) / 67.0)) > 1.4
    dv[fg & bayer(X, Y, 8)] = fog
    cf = speckle(X, Y, [0, 1, 2, 3], [0.006, 0.006, 0.006], 4, 163)
    for k in range(3): dv[cf == k + 1] = confetti[k]
    put(fl, ~ring, dv)
    ar.anim(ar.fcg(fog), 16, [(96, 86, 110), (104, 94, 120), (110, 100, 126), (104, 94, 120)])
    # --- panorama: Ferris wheel with chasing lights, coaster lattice, striped tents, fog
    wl = [ar.pc(1, j, c) for j, c in enumerate([(60, 44, 80), (44, 32, 62), (30, 22, 46), (80, 60, 100), (255, 220, 90), (255, 120, 80), (20, 14, 32)], 1)]
    tn = [ar.pc(2, j, c) for j, c in enumerate([(170, 40, 50), (220, 180, 60), (120, 30, 40), (150, 120, 50), (40, 26, 40)], 1)]
    fgp = [ar.pc(3, j, c) for j, c in enumerate([(120, 100, 140), (100, 84, 124)], 1)]
    pn = Pan(ar)
    ly = pn.layer(512)
    # Ferris wheel
    wx, wy, wr = 120, 30, 26
    ly.ellipse(wx, wy, wr, wr, 0, outline=wl[0], width=2)
    ly.ellipse(wx, wy, wr - 6, wr - 6, 0, outline=wl[1], width=1)
    for k in range(12):
        a = k * math.pi / 6
        ly.line(wx, wy, wx + wr * math.cos(a), wy + wr * math.sin(a), wl[1])
        gx, gy = wx + wr * math.cos(a), wy + wr * math.sin(a)
        ly.rect(int(gx) - 2, int(gy), 5, 4, tn[0] if k % 2 else tn[1])
        ly.pix(gx, gy - 1, wl[4] if k % 2 else wl[5])
    ly.line(wx, wy, wx - 16, 64, wl[0], 2); ly.line(wx, wy, wx + 16, 64, wl[0], 2)
    # roller coaster: a track curve over a lattice of supports
    pts = [(300 + i * 3, 40 - 18 * math.sin(i / 10.0) ** 2 - 8 * math.sin(i / 4.0) * (i > 20)) for i in range(60)]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]): ly.line(x0, y0, x1, y1, wl[3], 2)
    for x0, y0 in pts[::5]:
        ly.line(x0, y0, x0, 64, wl[1]); ly.line(x0, y0 + 6, x0 + 15, 64, wl[2])
    # tents
    for x in (200, 250, 420, 470):
        ly.poly([(x - 20, 64), (x, 40), (x + 20, 64)], tn[2])
        for k in range(-20, 20, 8): ly.poly([(x + k, 64), (x, 40), (x + k + 4, 64)], tn[1])
        ly.rect(x - 1, 34, 2, 6, tn[4]); ly.poly([(x + 1, 34), (x + 7, 36), (x + 1, 38)], tn[0])
    ly.rect(0, 62, 512, 10, wl[6])
    # fog bank along the bottom
    rng = np.random.RandomState(21)
    for _ in range(24): ly.ellipse(rng.randint(512), 63 + rng.randint(-2, 4), rng.randint(10, 26), 3, fgp[rng.randint(2)])
    ly.commit(0, 72)
    ar.bands = [(72, 4, 0)]
    ar.anim(ar.pcg(wl[4]), 4, [(255, 220, 90), (90, 60, 40), (255, 220, 90), (255, 255, 180)])
    ar.anim(ar.pcg(wl[5]), 4, [(90, 40, 30), (255, 120, 80), (90, 40, 30), (255, 160, 120)])
    ar.sky = [(0, (20, 10, 34)), (40, (50, 24, 64)), (81, (110, 50, 80))]
    ar.particles = dict(colours=[(140, 120, 160), (110, 96, 130)], sway=10,
                        groups=[dict(kind="dust", n=8, vx=3, vy=0, y0=120, y1=220, sway=True)])
    return ar

# ================================================================== 17. UNDERGROUND FIGHT CLUB
def fight_club():
    ar = Arena("fightclub", "UNDERGROUND FIGHT CLUB")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    can = [ar.fc(c) for c in [(176, 172, 164), (166, 162, 154), (184, 180, 172)]]
    weave = ar.fc((150, 146, 140)); red = ar.fc((170, 30, 30)); red2 = ar.fc((110, 20, 24))
    blk = ar.fc((30, 28, 30)); post = ar.fc((70, 70, 76)); post2 = ar.fc((110, 110, 118))
    conc = [ar.fc(c) for c in [(52, 50, 52), (44, 42, 44), (60, 58, 60)]]
    spot = ar.fc((96, 92, 90)); splat = ar.fc((90, 24, 24))
    cv = speckle(X, Y, can, [0.3, 0.2], 4, 171)
    cv[((X + Y) % 4 == 0) & ((X % 2) == 0)] = weave
    put(fl, inner, cv)
    # red logo circle with a black fist-star, corner marks
    put(fl, inner & annulus(g, 40, 48), red); put(fl, inner & annulus(g, 48, 50), red2)
    put(fl, inner & (g.d < 30) & ((np.cos(4 * g.a + math.pi / 4) * 0.5 + 0.5) * 16 + 12 > g.d), blk)
    for sx in (-1, 1):
        for sy in (-1, 1):
            put(fl, inner & (np.abs(g.x - sx * 110) < 10) & (np.abs(g.y - sy * 110) < 10) & (np.abs(np.abs(g.x - sx * 110) - np.abs(g.y - sy * 110)) < 2), red)
    # the cage: dark padded rim with fence posts
    put(fl, rim, blk)
    posts = rim & ~octagon(R - 4) & (((((g.a + math.pi) / (2 * math.pi)) * 32) % 1.0) < 0.12)
    put(fl, posts, post); put(fl, posts & octagon(R - 2), post2)
    # concrete warehouse floor with spotlight pools and stains
    cc = speckle(X, Y, conc, [0.3, 0.2], 4, 172)
    pools = (np.hypot(((X + 128) % 256) - 128, ((Y + 128) % 256) - 128) < 40) & ~octagon(R + 30)
    cc[pools & bayer(X, Y, 7)] = spot
    stn = (hash2(X // 32, Y // 32, 173) % 9 == 0) & (np.hypot(X % 32 - 16, Y % 32 - 16) < 5)
    cc[stn] = splat
    put(fl, ~ring, cc)
    put(fl, ~ring & octagon(R + 6), blk)
    # --- panorama: corrugated walls, hanging spotlights, crowd behind chain-link
    wa = [ar.pc(1, j, c) for j, c in enumerate([(60, 58, 62), (48, 46, 50), (36, 34, 38), (24, 22, 26), (80, 78, 84), (110, 30, 30)], 1)]
    cr = [ar.pc(2, j, c) for j, c in enumerate([(30, 24, 26), (44, 34, 36), (70, 30, 30), (120, 40, 40), (255, 255, 255)], 1)]
    lt = [ar.pc(3, j, c) for j, c in enumerate([(255, 250, 220), (200, 190, 160), (120, 110, 100), (140, 140, 150)], 1)]
    pn = Pan(ar)
    wl = pn.layer(256)
    wl.rect(0, 0, 256, 40, wa[2])
    for x in range(0, 256, 4): wl.rect(x, 0, 1, 40, wa[1])
    wl.rect(0, 0, 256, 6, wa[3])
    for x in (30, 110, 190):
        wl.rect(x + 6, 0, 2, 12, wa[0]); wl.poly([(x, 12), (x + 14, 12), (x + 11, 18), (x + 3, 18)], wa[4]); wl.rect(x + 4, 18, 6, 1, lt[0])
    wl.rect(60, 14, 30, 12, wa[1]); wl.rect(62, 16, 26, 2, wa[5])             # shutter / sign
    wl.commit(0, 40)
    cw = pn.layer(128)
    cw.rect(0, 40, 128, 32, cr[0])
    rng = np.random.RandomState(22)
    for row, y in enumerate((44, 52, 60)):
        for x in range(0, 128, 6):
            xx = x + (row % 2) * 3 + rng.randint(-1, 2)
            cw.ellipse(xx, y, 2, 2, cr[1 + (row + x // 6) % 2]); cw.rect(xx - 3, y + 2, 7, 5, cr[1 + (x // 6) % 3])
    for x in range(0, 128, 6): cw.line(x, 40, x + 6, 72, lt[3]); cw.line(x + 6, 40, x, 72, lt[3])     # chain-link
    cw.rect(0, 40, 128, 1, lt[3]); cw.rect(0, 70, 128, 2, wa[3])
    for x in (20, 70, 110): cw.pix(x, 47, cr[4])                                # camera flashes
    cw.commit(40, 72)
    ar.bands = [(40, 4, 0), (32, 1, 0)]
    ar.anim(ar.pcg(cr[4]), 4, [(255, 255, 255)] + [(44, 34, 36)] * 7 + [(255, 255, 255), (44, 34, 36)] + [(44, 34, 36)] * 6)
    ar.anim(ar.pcg(lt[0]), 2, [(255, 250, 220)] * 14 + [(160, 150, 130), (255, 250, 220)])
    ar.sky = [(0, (10, 8, 10)), (50, (30, 14, 14)), (81, (60, 20, 20))]
    ar.particles = dict(colours=[(170, 160, 140), (120, 110, 100)], sway=5,
                        groups=[dict(kind="dust", n=8, vx=1, vy=2, y0=20, y1=200, sway=True)])
    return ar

# ================================================================== 18. TROPICAL BEACH
def beach():
    ar = Arena("beach", "TROPICAL BEACH")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    sand = [ar.fc(c) for c in [(238, 222, 180), (228, 210, 166), (246, 232, 194), (218, 200, 156)]]
    wet = [ar.fc(c) for c in [(200, 180, 140), (186, 166, 128)]]
    shell = ar.fc((250, 240, 230)); rip = ar.fc((222, 204, 160))
    sea = [ar.fc(c) for c in [(60, 170, 200), (40, 140, 190), (30, 110, 170), (20, 80, 150)]]     # waves (animated)
    foam = [ar.fc(c) for c in [(240, 250, 255), (180, 230, 240)]]
    sv = speckle(X, Y, sand, [0.3, 0.2, 0.15], 4, 181)
    sv[((g.x + 10 * np.sin(g.y / 33.0)).astype(np.int32) % 16 == 0) & (speckle(X, Y, [0, 1], [0.6], 4, 182) == 1)] = rip
    sv[speckle(X, Y, [0, 1], [0.004], 4, 183) == 1] = shell
    fl[:] = sv
    put(fl, rim, np.where(octagon(R - 3), wet[0], wet[1]))
    # the sea: north of the shoreline (y < -230), surf bands rolling in (4 colours cycle)
    shore = -230 + 18 * np.sin(g.x / 60.0)
    water = g.y < shore
    depth = shore - g.y
    band = ((depth / 10).astype(np.int32)) % 4
    wv = np.array(sea, np.uint8)[np.clip(band, 0, 3)]
    deep = depth > 160
    wv[deep] = sea[3]
    put(fl, water, wv)
    put(fl, water & (depth < 4), foam[0]); put(fl, water & (depth >= 4) & (depth < 8) & bayer(X, Y, 8), foam[1])
    put(fl, ~water & (g.y < shore + 24) & ~ring, wet[0])
    put(fl, ~water & (g.y < shore + 10) & ~ring, wet[1])
    for k in range(4):
        cyc = [(70, 180, 210), (40, 140, 190), (30, 110, 170), (40, 140, 190)]
        ar.anim(ar.fcg(sea[k]), 8, [cyc[(k + i) % 4] for i in range(4)])
    ar.anim(ar.fcg(foam[1]), 8, [(180, 230, 240), (240, 250, 255), (180, 230, 240), (120, 190, 220)])
    # --- panorama: clouds (drift), the ocean horizon, islands, palm trees
    sk = [ar.pc(3, j, c) for j, c in enumerate([(255, 255, 255), (230, 240, 250)], 1)]
    oc = [ar.pc(2, j, c) for j, c in enumerate([(40, 140, 190), (30, 110, 170), (100, 190, 220), (240, 250, 255), (90, 150, 90), (60, 120, 70)], 1)]
    pl = [ar.pc(1, j, c) for j, c in enumerate([(40, 110, 50), (30, 86, 40), (60, 140, 60), (120, 90, 60), (90, 66, 44), (230, 214, 170)], 1)]
    pn = Pan(ar)
    cc = pn.layer(512); clouds(cc, 9, sk[1], sk[0], 23, 4, 24, rx=(14, 30)); cc.commit(0, 30)
    sea_ = pn.layer(512)
    sea_.rect(0, 58, 512, 14, oc[0]); sea_.rect(0, 58, 512, 1, oc[2])
    for x in range(0, 512, 9): sea_.rect(x, 62 + (x // 9) % 3 * 3, 4, 1, oc[2])
    for x, w, h in ((80, 50, 8), (300, 30, 5), (420, 70, 10)):
        sea_.ellipse(x, 58, w // 2, h, oc[4]); sea_.ellipse(x + 4, 58, w // 3, h - 3, oc[5]); sea_.rect(x - w // 2, 58, w, 1, oc[3])
    sea_.commit(30, 72)
    pm = pn.layer(256)
    pm.rect(0, 66, 256, 6, pl[5])
    for x, lean in ((30, 6), (44, -4), (170, 8), (210, -5)):
        for k in range(30):
            yy = 66 - k; xx = x + lean * (k / 30.0) ** 2
            pm.rect(int(xx), yy, 3, 1, pl[3] if (k // 3) % 2 else pl[4])
        tx, ty = x + lean, 36
        for a in (-2.6, -2.0, -1.3, -0.6, 0.0, 0.6):
            ex, ey = tx + 16 * math.cos(a), ty + 10 * math.sin(a) + 8
            pm.line(tx, ty, ex, ey, pl[0], 3); pm.line(tx, ty - 1, ex, ey - 1, pl[2], 1)
        pm.ellipse(tx, ty + 2, 3, 2, pl[4])
    pm.commit(30, 72, under=False)
    ar.bands = [(30, 4, 1), (42, 4, 0)]
    ar.anim(ar.pcg(oc[2]), 8, [(100, 190, 220), (140, 210, 235), (240, 250, 255), (140, 210, 235)])
    ar.sky = [(0, (40, 130, 230)), (50, (110, 190, 240)), (81, (200, 236, 250))]
    return ar

# ================================================================== 19. MOUNTAIN DOJO
def dojo():
    ar = Arena("dojo", "MOUNTAIN DOJO")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    wd = [ar.fc(c) for c in [(140, 108, 76), (128, 98, 68), (150, 118, 84), (116, 88, 62)]]
    seam = ar.fc((84, 62, 44)); grain = ar.fc((108, 82, 58)); knot = ar.fc((90, 66, 46))
    beam = ar.fc((70, 50, 36)); beam2 = ar.fc((100, 76, 54))
    snow = [ar.fc(c) for c in [(236, 240, 246), (222, 228, 238), (244, 246, 250)]]
    shad = ar.fc((190, 200, 220)); stone = [ar.fc(c) for c in [(130, 132, 140), (110, 112, 120)]]
    pine = ar.fc((50, 70, 60))
    pv = planks(X, Y, 8, 64, wd, seam, 191, vertical=True, grain=grain)
    pv[(hash2(X // 8, Y // 16, 192) % 23 == 0) & ((Y % 16) == 8) & ((X % 8) == 4)] = knot
    put(fl, inner, pv)
    # dojo square border marking (dark painted lines)
    sq = np.maximum(np.abs(X), np.abs(Y))
    put(fl, inner & (np.abs(sq - 120) < 2), beam)
    put(fl, inner & (np.abs(sq - 40) < 1.5), beam)
    put(fl, rim, np.where(octagon(R - 4), beam2, beam))
    # snow around, stone path running out, blue shadows
    sv = speckle(X, Y, snow, [0.25, 0.15], 4, 193)
    sh_ = (np.sin(g.x / 23.0 + np.sin(g.y / 31.0)) * np.sin(g.y / 19.0) > 0.6)
    sv[sh_ & bayer(X, Y, 9)] = shad
    path = (np.abs(X) < 20) & (Y > 0)
    pathv = bricks(X, Y, 16, 12, stone, shad, 194)
    sv[path] = pathv[path]
    tr = (hash2(X // 40, Y // 40, 195) % 7 == 0) & (np.hypot(X % 40 - 20, Y % 40 - 20) < 6) & ~octagon(R + 30) & ~path
    sv[tr] = pine
    put(fl, ~ring, sv)
    put(fl, octagon(R + 8) & ~ring, beam2)
    # --- panorama: snowy peaks (far), monastery buildings and pines, prayer flags
    pk = [ar.pc(3, j, c) for j, c in enumerate([(250, 252, 255), (200, 210, 226), (150, 164, 186), (120, 134, 160)], 1)]
    bd = [ar.pc(1, j, c) for j, c in enumerate([(120, 80, 54), (90, 60, 42), (60, 40, 30), (240, 244, 250), (200, 206, 220), (140, 40, 30), (40, 30, 26)], 1)]
    tr_ = [ar.pc(2, j, c) for j, c in enumerate([(50, 74, 62), (36, 56, 48), (220, 60, 50), (60, 120, 200), (230, 200, 60), (240, 244, 250)], 1)]
    pn = Pan(ar)
    mt = pn.layer(512)
    h = mt.ridge(40, 26, [(2, 1.0), (5, 0.7), (11, 0.35)], pk[2], seed=24, top=4)
    arr = np.array(mt.im)
    for x in range(512):
        y0 = int(max(4, h[x]))
        arr[y0:min(72, y0 + 6), x] = pk[0]
        if x % 7 < 3: arr[y0 + 6:min(72, y0 + 9), x] = pk[1]
    mt.im = Image.fromarray(arr); mt.d = ImageDraw.Draw(mt.im)
    mt.ridge(52, 10, [(3, 1.0), (8, 0.5)], pk[3], seed=25, top=36)
    mt.rect(0, 56, 512, 16, pk[1])
    mt.commit(0, 56)
    nr = pn.layer(256)
    nr.rect(0, 56, 256, 16, tr_[5])
    for x in (40, 160):
        nr.rect(x, 46, 46, 18, bd[1]); nr.rect(x + 4, 50, 38, 12, bd[2])
        for c in range(x + 6, x + 44, 8): nr.rect(c, 50, 2, 14, bd[0])
        nr.poly([(x - 8, 47), (x + 23, 34), (x + 54, 47), (x + 46, 44), (x + 23, 37), (x, 44)], bd[6])
        nr.poly([(x - 6, 45), (x + 23, 33), (x + 52, 45)], bd[3])
        nr.poly([(x + 23, 33), (x + 52, 45), (x + 40, 44)], bd[4])
    for x in (10, 100, 120, 220, 240):
        for k in range(4): nr.poly([(x - 8 + k, 64 - k * 7), (x, 50 - k * 7), (x + 8 - k, 64 - k * 7)], tr_[k % 2])
        nr.poly([(x - 5, 46), (x, 38), (x + 5, 46)], tr_[5])
    for x in range(88, 152, 6): nr.rect(x, 40 + (x - 120) ** 2 // 256, 4, 4, tr_[2 + (x // 6) % 3])
    nr.line(88, 40, 152, 40, bd[2])
    nr.commit(30, 72, under=False)
    ar.bands = [(72, 4, 0)]
    ar.sky = [(0, (150, 170, 200)), (50, (200, 210, 226)), (81, (236, 240, 246))]
    ar.particles = dict(colours=[(255, 255, 255), (220, 230, 245)], sway=6,
                        groups=[dict(kind="snow", n=16, vx=2, vy=6, y0=0, y1=222, sway=True)])
    return ar

# ================================================================== 20. LAST STOP
def last_stop():
    ar = Arena("laststop", "LAST STOP")
    g, X, Y, inner, rim, ring = base()
    fl = ar.floor
    asp = [ar.fc(c) for c in [(80, 74, 70), (72, 66, 62), (88, 82, 76), (64, 58, 56)]]
    crk = ar.fc((48, 44, 42)); patch = ar.fc((58, 54, 52))
    yel = ar.fc((200, 170, 80)); yel2 = ar.fc((140, 120, 70)); wht = ar.fc((200, 194, 180)); wht2 = ar.fc((140, 136, 126))
    conc = [ar.fc(c) for c in [(150, 140, 122), (138, 128, 110)]]
    joint = ar.fc((110, 100, 86)); oil = ar.fc((90, 82, 74))
    dsr = [ar.fc(c) for c in [(196, 164, 116), (184, 150, 104), (206, 176, 130), (170, 138, 94)]]
    scrub = ar.fc((120, 110, 70)); stone = ar.fc((150, 120, 90))
    # desert all around
    dv = speckle(X, Y, dsr, [0.3, 0.2, 0.1], 4, 201)
    dv[speckle(X, Y, [0, 1], [0.01], 4, 202) == 1] = scrub
    dv[speckle(X, Y, [0, 1], [0.006], 4, 203) == 1] = stone
    fl[:] = dv
    # the highway: runs along x through the ring and on to the horizon
    road = np.abs(Y) < 64
    av = speckle(X, Y, asp, [0.3, 0.2, 0.1], 4, 204)
    put(fl, road, av)
    cen = road & (np.abs(Y) < 2) & ((X % 48) < 24)
    put(fl, cen & bayer(X, Y, 10), yel); put(fl, cen & ~bayer(X, Y, 10), yel2)
    edg = road & (np.abs(np.abs(Y) - 58) < 1.5)
    put(fl, edg & bayer(X, Y, 9), wht); put(fl, edg & ~bayer(X, Y, 9), wht2)
    put(fl, road & (speckle(X, Y, [0, 1], [0.02], 4, 205) == 1), patch)
    # gas station forecourt: concrete slabs south of the road
    fc = (Y >= 64) & (Y < 260) & (np.abs(X) < 220)
    put(fl, fc, plates(X, Y, 32, conc, joint, 206))
    put(fl, fc & (np.hypot((X % 64) - 32, (Y % 64) - 32) < 8) & (hash2(X // 64, Y // 64, 207) % 2 == 0), oil)
    isl = fc & (np.abs(Y - 150) < 8) & (np.abs(X % 96 - 48) < 20)
    put(fl, isl, asp[3])
    # the ring: the asphalt itself, a faded painted edge
    put(fl, inner & ~road, plates(X, Y, 32, conc, joint, 208))
    cracks(fl, inner, 14, crk, 209, 50)
    cracks(fl, road & ~ring, 18, crk, 210, 50)
    put(fl, rim, np.where(bayer(X, Y, 8), yel2, asp[1]))
    # --- panorama: low sun, mesas (far), gas station canopy, sign, shacks, telephone poles
    sk = [ar.pc(3, j, c) for j, c in enumerate([(255, 220, 160), (250, 190, 120)], 1)]
    ms = [ar.pc(2, j, c) for j, c in enumerate([(170, 110, 80), (140, 90, 66), (190, 130, 90), (120, 80, 60)], 1)]
    gs = [ar.pc(1, j, c) for j, c in enumerate([(200, 190, 170), (150, 140, 124), (100, 90, 80), (60, 54, 50), (180, 60, 40), (230, 200, 120), (40, 34, 32), (140, 100, 70)], 1)]
    pn = Pan(ar)
    far = pn.layer(512)
    far.ellipse(260, 36, 12, 12, sk[1]); far.ellipse(260, 36, 9, 9, sk[0])
    for x, w, h in ((40, 70, 14), (150, 40, 20), (330, 90, 12), (450, 50, 18)):
        far.poly([(x, 58), (x + 6, 58 - h), (x + w - 6, 58 - h), (x + w, 58)], ms[1])
        far.rect(x + 6, 58 - h, w - 12, 2, ms[2])
    far.ridge(60, 4, [(5, 1.0), (11, 0.5)], ms[3], seed=27, top=50)
    far.commit(0, 60)
    nr = pn.layer(512)
    nr.rect(0, 60, 512, 12, ms[3])
    # gas station: canopy on posts, two pumps, kiosk
    nr.rect(60, 40, 90, 5, gs[0]); nr.rect(60, 44, 90, 2, gs[4])
    for px in (66, 140): nr.rect(px, 46, 3, 18, gs[1])
    for px in (88, 116): nr.rect(px, 54, 6, 10, gs[4]); nr.rect(px + 1, 55, 4, 3, gs[5])
    nr.rect(160, 48, 34, 16, gs[1]); nr.rect(164, 52, 10, 6, gs[5]); nr.rect(180, 52, 8, 12, gs[3]); nr.rect(158, 46, 38, 2, gs[2])
    # tall sign
    nr.rect(214, 20, 3, 44, gs[2]); nr.rect(204, 12, 24, 12, gs[4]); nr.rect(206, 14, 20, 8, gs[5]); nr.rect(208, 17, 16, 2, gs[4])
    # old shack / motel
    nr.rect(300, 50, 60, 14, gs[7]); nr.poly([(296, 50), (330, 42), (364, 50)], gs[2])
    for wx in range(306, 356, 12): nr.rect(wx, 54, 5, 4, gs[6])
    # telephone poles and sagging wires
    for px in range(0, 512, 72):
        nr.rect(px, 30, 2, 34, gs[2]); nr.rect(px - 5, 32, 12, 1, gs[2])
        for k in range(36): nr.pix(px + 2 + k * 2, 33 + int(6 * math.sin(k / 36 * math.pi)), gs[6])
    nr.commit(60 - 48, 72, under=False)
    ar.bands = [(72, 4, 0)]
    ar.anim(ar.pcg(gs[5]), 2, [(230, 200, 120)] * 12 + [(120, 100, 70), (230, 200, 120), (100, 80, 60), (230, 200, 120)])
    ar.sky = [(0, (90, 110, 140)), (40, (180, 150, 130)), (70, (240, 160, 100)), (81, (240, 180, 120))]
    ar.particles = dict(colours=[(170, 136, 90), (110, 84, 52), (70, 52, 34)], sway=3,
                        groups=[dict(kind="tumble", n=2, vx=40, vy=0, y0=176, y1=196),
                                dict(kind="dust", n=8, vx=16, vy=1, y0=80, y1=220, sway=True)])
    return ar

ALL = [foundry, station, rooftop, parking, colosseum, courtyard, castle, sun_temple, hangar, neon,
       alien, lab, sky_temple, inferno, sunken, carnival, fight_club, beach, dojo, last_stop]
