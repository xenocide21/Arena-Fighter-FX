# Changelog

Versions follow [semantic versioning](https://semver.org): major for changes that break saves or
controls, minor for new content and features, patch for fixes. The ROM header's version byte
($FFDB) holds the minor number.

## 1.2.1 - 2026-12-10

- **Fixed crackly sound from the S-DSP Gaussian overflow bug** (reported on itch.io). Nine of the
  13 BRR samples (saw, square, tri, kick, snare, hit, hithv, thud, gong) contained three or more
  consecutive -32768 values, which wrap the hardware's Gaussian interpolator and make the voice
  crackle. The encoder now keeps range-12 nibbles at -7..7, so loud samples clip symmetrically
  and no sample decodes below -28672. Loudness is unchanged.
- New `tools/brrcheck.py` decodes the BRR data like the S-DSP and fails the build if any sample
  (loop points included) has a run of three -32768 samples.

## 1.2.0 - 2026-11-29

- **20 new arenas (21 in total):** The Foundry, Underground Station, Rooftop Showdown, Parking
  Structure, The Colosseum, Sacred Courtyard, Castle Ruins, Temple of the Sun, Orbital Hangar,
  Neon District, Alien Wasteland, Containment Facility, Sky Temple, The Inferno, Sunken City,
  Haunted Carnival, Underground Fight Club, Tropical Beach, Mountain Dojo and Last Stop. Each has
  its own Mode 7 floor, a 360-degree parallax skyline, a sky gradient, palette animation and
  weather. The ring, boundaries, camera and fighter scale are unchanged.
- **Arena select:** on the fighter select screen Left/Right changes the fighter and Up/Down (or
  L/R) the arena, in Practice and 2 Player. Tournament bouts and the attract demo use a random arena.
- **Display fixes:** no HDMA on DMA channel 0 (it cut the fighter tile upload short: missing
  sprite strips on accurate emulators such as snes9x 1.42); the fighter upload is split over two
  vblanks so no VRAM/OAM/CGRAM write runs into the picture (the top scanlines flickered); the
  skyline scrolls with the floor on the frame that is shown.
- ROM is now 2 MB (arena data in the second megabyte).
- Manual: arena pages with thumbnails, now 24 pages. New screenshots; `test/make_previews.py`.

## 1.1.1 - 2026-11-29

- Each attack can be used at most 3 times per combo on every route into it (strings, cancels
  and buffered inputs); before, only some routes enforced the cap and combos could loop forever.

## 1.1.0 - 2026-11-29

- All six fighters rebuilt anatomy-first: a body layer (proportions, muscles, joints) with a
  costume layer on top (gi, wraps, trunks, armour, hair). Same skeleton and moves.

## 1.0.0 - 2026-11-24

- First release: six fighters, Mode 7 arena with a rotating camera, Super FX polygon fighters,
  Killer Instinct style combos, finishing moves, Tournament / Practice / 2 Player modes, records
  in battery RAM, manual and print art.
