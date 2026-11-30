#!/usr/bin/env python3
"""Regenerates the in-game screenshots from arena.sfc with the snes9x harness (snesrun.py):
  preview/screens.png      splash, title, main menu, pause, move list, records
  preview/arenas_rom.png   all arenas in a 2 player fight (3 columns)
  manual/art/arenas/NN.png one 256x224 shot per arena, for the manual
usage: python3 test/make_previews.py   (from the repo root, after ./build.sh)"""
import os, subprocess, tempfile
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN = os.path.join(ROOT, "test", "snesrun.py")
ROM = os.path.join(ROOT, "arena.sfc")
TMP = tempfile.mkdtemp(prefix="afx_prev_")
# boot -> splash -> home -> main menu -> 2 PLAYER -> select screen (as test/arena_cycle.txt)
TO_SELECT = "220 232 S\n480 492 S\n560 570 D\n620 630 D\n680 692 a\n"

def run(name, script, frames):
    p = os.path.join(TMP, name + ".txt")
    open(p, "w").write(script)
    subprocess.run(["python3", RUN, ROM, p, os.path.join(TMP, name), str(frames)], check=True, capture_output=True)
    return lambda f: Image.open(os.path.join(TMP, "%s_%d.png" % (name, f))).convert("RGB")

def white(im):  # hit-flash pixels: pick frames without them
    return int((np.array(im)[:170].min(2) > 225).sum())

def grid(ims, cols, scale, gap, out):
    w, h = ims[0].size[0] * scale, ims[0].size[1] * scale
    rows = (len(ims) + cols - 1) // cols
    o = Image.new("RGB", (cols * w + (cols - 1) * gap, rows * h + (rows - 1) * gap), (12, 10, 24))
    for i, im in enumerate(ims):
        o.paste(im.resize((w, h), Image.NEAREST), ((i % cols) * (w + gap), (i // cols) * (h + gap)))
    o.save(out, optimize=True)
    print(out, o.size)

def narenas():
    for l in open(os.path.join(ROOT, "build", "arenas.inc")):
        if l.startswith("NARENAS"):
            return int(l.split("=")[1])

def arenas():
    out = os.path.join(ROOT, "manual", "art", "arenas")
    os.makedirs(out, exist_ok=True)
    shots = []
    for k in range(narenas()):
        s, f = TO_SELECT, 980
        for _ in range(k):
            s += "%d %d D\n" % (f, f + 6); f += 70           # next arena
        for _ in range(k % 6):
            s += "%d %d R\n" % (f, f + 6); f += 30           # P1 fighter
        for _ in range((k * 5 + 1) % 6):
            s += "%d %d 2:L\n" % (f, f + 6); f += 30         # P2 fighter
        s += "%d %d a\n%d %d 2:a\n" % (f, f + 8, f, f + 8)
        g = f + 250                                          # after the FIGHT! banner
        s += "%d %d 2:rU\n" % (g, g + 90)                   # P2 sidesteps: the camera turns
        fr = list(range(g + 52, g + 72, 4))                  # after the arena name has gone
        s += "".join("shot %d\n" % t for t in fr)
        get = run("arena%02d" % k, s, g + 73)
        im = min((get(t) for t in fr), key=white)
        im.save(os.path.join(out, "%02d.png" % k))
        shots.append(im)
    grid(shots, 3, 1, 4, os.path.join(ROOT, "preview", "arenas_rom.png"))

def screens():
    get = run("splash", "shot 700\n", 701)
    splash = get(700)
    get = run("menus", "220 232 S\n" + "".join("shot %d\n" % f for f in range(330, 380, 6)) +
              "480 492 S\n540 548 D\n570 578 D\nshot 600\n610 618 D\n640 648 D\n700 708 a\nshot 760\n", 770)
    title = min((get(f) for f in range(330, 380, 6)), key=white)
    menu, records = get(600), get(760)
    # practice on the 7th arena: pause menu and move list
    s = "220 232 S\n480 492 S\n560 568 D\n600 608 a\n"
    f = 760
    for _ in range(6):
        s += "%d %d D\n" % (f, f + 6); f += 70
    s += "%d %d R\n%d %d R\n%d %d a\n%d %d a\n" % (f, f + 6, f + 30, f + 36, f + 60, f + 68, f + 120, f + 128)
    g = f + 500
    s += "%d %d S\nshot %d\n%d %d D\n%d %d a\nshot %d\n" % (g, g + 8, g + 40, g + 60, g + 66, g + 90, g + 98, g + 150)
    get = run("pause", s, g + 160)
    grid([splash, title, menu, get(g + 40), get(g + 150), records], 3, 2, 8, os.path.join(ROOT, "preview", "screens.png"))

if __name__ == "__main__":
    screens()
    arenas()
