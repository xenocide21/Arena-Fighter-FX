#!/usr/bin/env python3
"""Scan the SPC image's BRR samples for the S-DSP Gaussian overflow bug.

The S-DSP interpolates between decoded samples with a 4-tap Gaussian filter.  The sum of the
first three taps is held in 16 bits and wraps; when the three oldest samples in the window are
all -32768 (the most negative decoded value) the rounding of that sum can push it below -32768,
it wraps to a large positive value and the voice crackles.  Any run of three or more consecutive
-32768 samples in a BRR stream can trigger it, at any pitch.  Looped samples are checked across
the loop point as well.

Usage: brrcheck.py [build/spc.bin]       exit status 1 if any sample can trigger the bug
"""
import os, struct, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ORG, DIRADDR = 0x0200, 0x0800          # must match tools/spc.py build()
BAD = -32768


def decode_brr(data, start, loop_hint=None):
    """Decode BRR blocks from data[start:] exactly as the S-DSP does.

    Returns (samples, loops): samples are the 16-bit decoded outputs; loops is True when the
    final block has the loop flag set.  Decoded value = clamp16(filtered) * 2 wrapped to 16 bits.
    """
    out = []
    p1 = p2 = 0
    pos = start
    while True:
        hdr = data[pos]
        rng, filt, end, loop = hdr >> 4, (hdr >> 2) & 3, hdr & 1, (hdr >> 1) & 1
        for i in range(16):
            byte = data[pos + 1 + i // 2]
            n = (byte >> 4) if i % 2 == 0 else (byte & 15)
            if n >= 8: n -= 16
            if rng <= 12:
                s = (n << rng) >> 1
            else:
                s = -2048 if n < 0 else 0
            if filt == 1:
                s += p1 + ((-p1) >> 4)
            elif filt == 2:
                s += (p1 << 1) + ((-(p1 * 3)) >> 5) - p2 + (p2 >> 4)
            elif filt == 3:
                s += (p1 << 1) + ((-(p1 * 13)) >> 6) - p2 + ((p2 * 3) >> 4)
            s = max(-32768, min(32767, s))
            s = ((s * 2 + 32768) & 0xFFFF) - 32768       # 15-bit wrap, as on hardware
            out.append(s)
            p2, p1 = p1, s >> 1
        pos += 9
        if end:
            return out, bool(loop)


def runs(samples, cyclic):
    """Return (start, length) of every run of -32768 with length >= 3 (cyclic: across the loop)."""
    n = len(samples)
    if all(v == BAD for v in samples):
        return [(0, n)] if n >= 3 else []
    shift = 0
    if cyclic:                              # start at a good sample so no run straddles the end
        while samples[shift] == BAD: shift += 1
    arr = samples[shift:] + samples[:shift]
    found = []
    i = 0
    while i < n:
        if arr[i] != BAD:
            i += 1
            continue
        j = i
        while j < n and arr[j] == BAD: j += 1
        if j - i >= 3: found.append(((i + shift) % n, j - i))
        i = j
    return sorted(found)


def scan(image):
    """image: the bytes of spc.bin (loaded at ORG).  Returns a list of report dicts."""
    data = bytes(ORG) + image
    first = struct.unpack_from("<H", data, DIRADDR)[0]
    count = (first - DIRADDR) // 4
    reports = []
    for k in range(count):
        addr, _ = struct.unpack_from("<HH", data, DIRADDR + 4 * k)
        smp, loops = decode_brr(data, addr)
        found = runs(smp, loops)
        reports.append(dict(index=k, addr=addr, blocks=len(smp) // 16, loops=loops,
                            min=min(smp), runs=found, bad=sum(1 for v in smp if v == BAD)))
    return reports


def selftest():
    # block: range 12, filter 0, nibbles -8 -8 -8 0 ... -> three -32768 in a row
    blk = bytes([(12 << 4) | 1, 0x88, 0x80] + [0] * 7)
    smp, _ = decode_brr(blk, 0)
    assert smp[:4] == [-32768, -32768, -32768, 0], smp[:4]
    assert runs(smp, False) == [(0, 3)]
    # two in a row is fine
    blk = bytes([(12 << 4) | 1, 0x88, 0x00] + [0] * 7)
    assert runs(decode_brr(blk, 0)[0], False) == []
    # run split across the loop point counts when the sample loops
    arr = [-32768, -32768] + [0] * 12 + [-32768, -32768]
    assert runs(arr, True) == [(14, 4)], runs(arr, True)
    assert runs(arr, False) == []


def main():
    selftest()
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "build", "spc.bin")
    reports = scan(open(path, "rb").read())
    try:
        sys.path.insert(0, HERE)
        names = [s[0] for s in __import__("spc").SAMPLES]
    except Exception:
        names = []
    bad = 0
    for r in reports:
        name = names[r["index"]] if r["index"] < len(names) else "sample%d" % r["index"]
        status = "OK  " if not r["runs"] else "BAD "
        extra = ""
        if r["runs"]:
            bad += 1
            extra = "  %d samples at -32768, %d run(s), longest %d" % (
                r["bad"], len(r["runs"]), max(l for _, l in r["runs"]))
        print("%s %-7s %3d blocks  %s  min %6d%s" % (
            status, name, r["blocks"], "loop " if r["loops"] else "once ", r["min"], extra))
    print("brrcheck: %d of %d samples can trigger the Gaussian overflow" % (bad, len(reports)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
