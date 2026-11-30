#!/usr/bin/env python3
"""Builds all arenas -> build/arenas.s, build/arenas.inc, build/arenas/*.bin, preview/arenas/*.png

Arena 0 is the original temple ring (its floor and panorama come from gen_assets.py);
the others are designed in arena_designs.py.  Compiled data is cached by source hash.
"""
import os, sys, hashlib, pickle, json
import numpy as np
from PIL import Image
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import arena_lib as L
from arena_lib import Arena

OUT = os.path.join(HERE, "..", "build")
BIN = os.path.join(OUT, "arenas")
PREV = os.path.join(HERE, "..", "preview", "arenas")
os.makedirs(BIN, exist_ok=True); os.makedirs(PREV, exist_ok=True)
BANK0 = 32                     # arena data lives in the second megabyte (banks 32..63)

def classic():
    ar = Arena("classic", "TEMPLE RING")
    ar.floor = np.load(os.path.join(OUT, "classic_floor.npy"))
    for c in [(24, 40, 72), (30, 52, 92), (40, 66, 112), (60, 96, 140), (110, 150, 190),
              (70, 64, 60), (92, 86, 78), (116, 108, 98), (140, 132, 120), (168, 160, 146),
              (52, 46, 42), (196, 188, 170), (150, 110, 60), (190, 150, 80), (230, 196, 110), (40, 34, 32)]:
        ar.fc(c)
    pan = np.load(os.path.join(OUT, "classic_pan.npy"))       # 48 x 512, values 0..5
    ar.pan[PAN_ROW0 * 8:PAN_ROW0 * 8 + pan.shape[0]] = pan
    for j, c in enumerate([(70, 50, 110), (56, 40, 92), (34, 26, 60), (120, 96, 120), (160, 128, 140)]):
        ar.pc(1, j + 1, c)
    # the original dusk sky: R = B = 4 + 20k (5-bit), G = 8
    ar.sky = [(0, (32, 0, 32)), (L.FLOOR0 - 1, (24 * 8, 0, 24 * 8))]
    return ar

PAN_ROW0 = 3                   # the original band sat in BG2 rows 3..8

def compile_arena(ar):
    mp, tiles, fpal, nft, lost = L.compile_floor(ar)
    pchunks, scr, ppal, npt = L.compile_pan(ar)
    fight, title = L.sky_tables(ar)
    # chunk list: (kind, dest, data)
    ch = [(2, 0x0000, mp), (3, 0x0000, tiles),
          (1, 0x4800, scr[0]), (1, 0x4C00, scr[1]),
          (1, 0x4BE0, bytes(64)), (1, 0x4FE0, bytes(64))]          # map row 31 (line 0): blank
    for addr, data in pchunks: ch.append((1, addr, data))
    cg = b"".join(bytes([c & 0xFF, c >> 8]) for c in ppal + fpal)  # CGRAM 16..127
    ch.append((4, 16, cg))
    # particles: OBJ tiles 480..511 + OBJ palette 3
    part = ar.particles or {}
    cells = []
    groups = []
    for g in part.get("groups", []):
        frames = L.particle_tiles(g["kind"])[:2]
        g = dict(g); g["cell"] = len(cells); g["frames"] = len(frames); cells += frames; groups.append(g)
    assert len(cells) <= 8, ar.key
    if cells:
        blk = bytearray(32 * 32)
        for c, im in enumerate(cells):
            t = L.obj_planar16(im)
            for (ty, tx), b in t.items():
                n = c * 2 + tx + ty * 16
                blk[n * 32:n * 32 + 32] = b
        ch.append((1, 0x6000 + L.PART_TILE * 16, bytes(blk)))
        pcol = [0] + [L.c5(c) for c in part["colours"]] + [0] * (15 - len(part["colours"]))
        ch.append((4, 0xB0, b"".join(bytes([c & 0xFF, c >> 8]) for c in pcol)))      # OBJ palette 3 (no colour math)
    # params
    pr = bytearray()
    bands = list(ar.bands)[:4]
    assert sum(b[0] for b in bands) <= L.PAN_H
    for spd in [b[1] for b in bands]: assert spd in (1, 2, 4), ar.key
    for b in bands: pr += bytes([b[0], b[1], b[2]])      # (lines, speed, drift)
    pr += bytes(12 - len(pr))
    pr += bytes([len(ar.anims)])
    for gi in range(2):
        if gi < len(groups):
            g = groups[gi]
            pr += bytes([g["n"], g["vx"] & 0xFF, g["vy"] & 0xFF, g["frames"], g["y0"], g["y1"], g["cell"], 1 if g.get("sway") else 0])
        else:
            pr += bytes(8)
    amp = part.get("sway", 0)
    import math
    pr += bytes([int(round(amp * math.sin(i / 16 * 2 * math.pi))) & 0xFF for i in range(16)])
    assert len(pr) == 45
    hdr = bytearray(); cols = bytearray()
    base = 45 + 6 * 6
    for cgi, step, cl in ar.anims:
        shift = {1: 0, 2: 1, 4: 2, 8: 3, 16: 4, 32: 5}[step]
        hdr += bytes([cgi, shift, len(cl) - 1, 0]) + (base + len(cols)).to_bytes(2, "little")
        for c in cl:
            w = L.c5(c); cols += bytes([w & 0xFF, w >> 8])
    hdr += bytes(36 - len(hdr))
    pr += hdr + cols
    info = dict(floor_tiles=nft, floor_lost=lost, pan_tiles=npt)
    return dict(chunks=ch, params=bytes(pr), sky=fight, skyT=title, info=info)

def preview(ar, idx):
    im = L.preview(ar, yaw=0.0)
    im.save(os.path.join(PREV, "%02d_%s.png" % (idx, ar.key)))
    return im

def main():
    import arena_designs as D
    designs = [classic] + D.ALL
    src = b"".join(open(os.path.join(HERE, f), "rb").read() for f in ("arena_lib.py", "arena_designs.py", "arenas.py"))
    cache_f = os.path.join(BIN, "cache.pkl")
    cache = {}
    if os.path.exists(cache_f):
        try: cache = pickle.load(open(cache_f, "rb"))
        except Exception: cache = {}
    cl = open(os.path.join(OUT, "classic_floor.npy"), "rb").read()
    out = []
    names = []
    for i, fn in enumerate(designs):
        key = hashlib.sha1(src + fn.__name__.encode() + (cl if i == 0 else b"")).hexdigest()
        if key in cache:
            out.append(cache[key]["data"]); names.append(cache[key]["name"]); continue
        ar = fn()
        c = compile_arena(ar)
        c["lz"] = [(k, d, L.lz_compress(data)) for k, d, data in c["chunks"]]
        for (k, d, z), (_, _, raw) in zip(c["lz"], c["chunks"]):
            assert L.lz_decompress(z) == bytes(raw), (ar.key, k, hex(d))
        del c["chunks"]
        preview(ar, i)
        cache[key] = dict(data=c, name=ar.name)
        out.append(c); names.append(ar.name)
        print("arena %2d %-24s floor %3d tiles (merged %d cells), panorama %3d tiles, %5d bytes" % (
            i, ar.name, c["info"]["floor_tiles"], c["info"]["floor_lost"], c["info"]["pan_tiles"],
            sum(len(z) for _, _, z in c["lz"])))
    pickle.dump({k: v for k, v in cache.items()}, open(cache_f, "wb"))
    emit(out, names)

def emit(out, names):
    # pack: tables in the first arena bank, blobs after, never across a bank end
    banks = [bytearray() for _ in range(32)]
    asm = ['; generated by tools/arenas.py', '.export arenaTab', '.segment "RODATA"']
    for i, n in enumerate(names):
        asm.append('arName%d: .byte "%s", 0' % (i, n))
    items = []          # (label, bytes)
    for i, c in enumerate(out):
        for j, (k, d, z) in enumerate(c["lz"]): items.append(("arZ%d_%d" % (i, j), z))
        items.append(("arSky%d" % i, c["sky"])); items.append(("arSkyT%d" % i, c["skyT"]))
    # tables first (bank 32)
    tab = ['.segment "BANK%d"' % BANK0, 'arenaTab:']
    for i, c in enumerate(out):
        tab.append('  .faraddr arCh%d, arSky%d, arSkyT%d, arPar%d' % (i, i, i, i))
        tab.append('  .addr arName%d' % i); tab.append('  .word 0')
    for i, c in enumerate(out):
        tab.append('arCh%d:' % i)
        for j, (k, d, z) in enumerate(c["lz"]):
            tab.append('  .byte %d' % k); tab.append('  .word $%04X' % d); tab.append('  .faraddr arZ%d_%d' % (i, j))
        tab.append('  .byte 0')
        tab.append('arPar%d: .incbin "arenas/par%d.bin"' % (i, i))
        open(os.path.join(BIN, "par%d.bin" % i), "wb").write(c["params"])
    tabsize = 16 * len(out) + sum(6 * len(c["lz"]) + 1 + len(c["params"]) for c in out)
    used = {BANK0: tabsize}
    seg = {}
    for lab, data in sorted(items, key=lambda t: -len(t[1])):
        for b in range(BANK0, BANK0 + 32):
            if used.get(b, 0) + len(data) <= 0x8000:
                seg.setdefault(b, []).append((lab, data)); used[b] = used.get(b, 0) + len(data); break
        else:
            raise Exception("arena data does not fit")
    asm += tab
    for b in sorted(seg):
        asm.append('.segment "BANK%d"' % b)
        for lab, data in seg[b]:
            fn = "%s.bin" % lab
            open(os.path.join(BIN, fn), "wb").write(data)
            asm.append('%s: .incbin "arenas/%s"' % (lab, fn))
    open(os.path.join(OUT, "arenas.s"), "w").write("\n".join(asm) + "\n")
    open(os.path.join(OUT, "arenas.inc"), "w").write("NARENAS = %d\nPART_TILE = %d\n" % (len(out), L.PART_TILE))
    tot = sum(used.values())
    print("arenas: %d, %d bytes in banks %d..%d" % (len(out), tot, BANK0, max(used)))
    json.dump(dict(names=names, bytes=tot, banks=sorted(used)), open(os.path.join(OUT, "arenas.json"), "w"))

if __name__ == "__main__":
    main()
