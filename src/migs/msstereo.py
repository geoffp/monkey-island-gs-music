# SPDX-License-Identifier: GPL-3.0-or-later
"""The MT-32's stereo image for a MIDI Synth bank, through the wavelists' Stereo fields.

MIDI Synth ignores pan (CC10). Each wavelist (a generator's key zone) has a 3-bit Stereo
value instead, which becomes its oscillators' DOC channel; a stereo card decodes channel bit
0, odd channels on the left (docs/es5503.md, docs/iigs-midisynth.md). A stock IIgs sums
everything to mono. So a sound's side is fixed per instrument and zone, which suits MI1: no
song moves a channel's pan.

The MT-32 pans each partial `panpot / 14` left and `(14 - panpot) / 14` right (Munt
`Partial.cpp`; panpot = CC10 / 9, even steps only; CC10 is high on the left in MT-32 sense).
Here:
- An instrument whose generator 2 is silent (the `single` design, drum kits) gets generator 1's
  sound on generator 2 as well: generator 1 on the left at `left` x its volume, generator 2 on
  the right at the rest. Both share the envelope, so the voice frees when it did, and the
  mono sum is unchanged. A part panned all the way keeps one side only.
- An instrument whose two generators play different partials (`pairs`) can't be split that
  way: it goes all left, all right, or one generator per side (generator 1 left), whichever is
  nearest its pan, at unchanged volumes. Except when the two generators' partials are detuned
  against each other by under 50 cents (organs: a few cents; `together`, msbank.beating_slots):
  on separate channels they don't sum, so the beating would be lost (heard, 2026-11-21: "not
  hearing the beating anymore on the organs"), and they stay on the nearer side (left from 0.5).
  Trial `pairs_together` (2026-11-22, user: "sometimes having generators split across channels
  sounds deeply weird", MI162's Marimba): every pairs instrument keeps both generators on one
  side, the nearer one; one panned to the centre takes the side `centre_side` gives (msbank
  alternates them by slot, so the mix stays balanced).
- Kit zones take the pan of the rhythm keys they play, weighted by hits (the rhythm setup's
  panpot per key, from the control ROM).
"""

from __future__ import annotations

from .midisynth import ENVELOPE_SIZE, INSTRUMENT_SIZE, WAVELIST_SIZE, WAVELISTS, Instrument

LEFT, RIGHT = 1, 0              # Stereo values: odd channels play on the left
_STEREO, _VOL_A, _VOL_B = 2, 6, 12
GEN2 = INSTRUMENT_SIZE // 2


def left_share(panpot: int) -> float:
    """The MT-32's left share for a panpot (0-14, high = left), in its even steps."""
    return (min(max(panpot, 0), 14) & 0x0E) / 14


def cc10_left(cc10: int) -> float:
    """Left share for an MT-32 part's CC10 (MT-32 sense: 127 is left; Munt Part::setPan)."""
    return left_share(cc10 // 9)


def _wl(raw: bytes | bytearray, gen: int, i: int) -> slice:
    at = gen * GEN2 + ENVELOPE_SIZE + i * WAVELIST_SIZE
    return slice(at, at + WAVELIST_SIZE)


def _used(raw: bytes, gen: int) -> list[int]:
    return [i for i in range(WAVELISTS) if any(raw[_wl(raw, gen, i)])]


def gen2_silent(raw: bytes) -> bool:
    """Generator 2 plays nothing: every used wavelist has both volumes at 0."""
    return all(raw[_wl(raw, 1, i)][_VOL_A] == 0 and raw[_wl(raw, 1, i)][_VOL_B] == 0 for i in _used(raw, 1))


def place(inst: Instrument, left: float | list[float], together: bool = False, centre_side: int = LEFT) -> Instrument:
    """`inst` with its sound placed `left` (share 0-1 on the left; per generator-1 zone, in
    wavelist order, for a kit). A `pairs` instrument is split across the two sides only when
    its generators don't beat; `together` (they do) keeps both on the nearer side."""
    raw = bytearray(inst.raw)
    zones = _used(inst.raw, 0)
    shares = left if isinstance(left, list) else [left] * len(zones)
    if len(shares) != len(zones):
        raise ValueError(f"{len(shares)} pan shares for {len(zones)} zones")
    if gen2_silent(inst.raw):
        raw[GEN2:GEN2 + ENVELOPE_SIZE] = inst.raw[:ENVELOPE_SIZE]       # the same envelope
        for i, l in zip(zones, shares):
            w1, w2 = bytearray(inst.raw[_wl(raw, 0, i)]), bytearray(inst.raw[_wl(raw, 0, i)])
            w1[_STEREO], w2[_STEREO] = LEFT, RIGHT
            for v in (_VOL_A, _VOL_B):
                w1[v], w2[v] = round(inst.raw[_wl(raw, 0, i)][v] * l), round(inst.raw[_wl(raw, 0, i)][v] * (1 - l))
            if l in (0.0, 1.0):                     # one side only: that side's generator at full
                w1[_STEREO] = w2[_STEREO] = LEFT if l else RIGHT
            raw[_wl(raw, 0, i)], raw[_wl(raw, 1, i)] = bytes(w1), bytes(w2)
    else:
        l = sum(shares) / len(shares)
        if together:                    # detuned partials beat only when they sum: one side
            side = centre_side if l == 0.5 else LEFT if l > 0.5 else RIGHT
            sides = (side, side)
        else:
            sides = (LEFT, LEFT) if l > 2 / 3 else (RIGHT, RIGHT) if l < 1 / 3 else (LEFT, RIGHT)
        for gen in (0, 1):
            for i in _used(inst.raw, gen):
                raw[_wl(raw, gen, i).start + _STEREO] = sides[gen]
    return Instrument(inst.name, bytes(raw))
