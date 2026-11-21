# SPDX-License-Identifier: GPL-3.0-or-later
"""One MIDI Synth note, rendered offline from a bank and its DOC RAM image, so instrument
designs can be scored against Munt (docsim2) before anyone listens.

The model, from docs/iigs-midisynth.md (ERS and measured):
- the key's zone is the first Gen-1 wavelist with TopKey > key (measured on the DOC; the ERS
  says >=); Gen 2 uses the same index;
- the key's pitch is taken as is: MIDI Synth moves keys outside 36-96 by octaves (and runs
  decays instantly below 36), so our sequences send only keys in that range, with the
  instrument retuned to match (mskeys.fit_keys), which this models;
- each oscillator steps through its wave at `midisynth_tuning.bytes_per_second` with the DOC's
  drop-sample stepping (no interpolation), at DOC_RATE; a byte of 0 halts it (the DOC's stop);
- OscConfig 0: A and B loop; 1: A once while B loops; 2: both once; 3: A once, then B loops
  (swap); 4: A once, then B once; 5 (alternating) is played as 3;
- each generator's envelope is 8 linear ramps (attack, decay 1-2, to the sustain level,
  held, then release 1-3 after note-off) at the ERS full-scale times per rate;
- the voice is gen 1 + gen 2, each oscillator scaled by its wavelist volume / 127 and the
  generator's envelope / 127. Velocity gain, decay gain and pitch bend aren't modelled
  (scores compare at one velocity).
"""

from __future__ import annotations

import numpy as np

from . import midisynth_tuning as dt
from .docram import DOC_RATE
from .midisynth import ENVELOPE_SIZE, INSTRUMENT_SIZE, WAVELIST_SIZE, WAVELISTS, top_key_zone

GEN_SIZE = INSTRUMENT_SIZE // 2


def envelope_curve(env: bytes, hold: float, seconds: float, fs: float = DOC_RATE) -> np.ndarray:
    """Level 0-127 per output sample for a note held `hold` s (EnvelopeRec, ERS 14-17)."""
    al, ar, d1l, d1r, d2l, d2r, sl, d3r, r1l, r1r, r2l, r2r, r3r = env[:13]
    ramp = lambda rate, a, b: dt.ENVELOPE_RATE_SECONDS[rate] * abs(b - a) / 127
    pts = [(0.0, 0.0)]
    for lvl, rate in ((al, ar), (d1l, d1r), (d2l, d2r), (sl, d3r)):
        t, v = pts[-1]
        pts.append((t + ramp(rate, v, lvl), float(lvl)))
    # held at the sustain level until note-off; a sustain of 0 means the note ends after decay 3
    times = np.array([p[0] for p in pts])
    levels = np.array([p[1] for p in pts])
    n = int(seconds * fs)
    t = np.arange(n) / fs
    held = np.interp(np.minimum(t, hold), times, levels, right=levels[-1])
    v_off = float(np.interp(hold, times, levels, right=levels[-1]))
    rel = [(hold, v_off)]
    for lvl, rate in ((r1l, r1r), (r2l, r2r), (0, r3r)):
        tt, v = rel[-1]
        rel.append((tt + ramp(rate, v, lvl), float(lvl)))
    after = np.interp(t, [p[0] for p in rel], [p[1] for p in rel], right=0.0)
    return np.where(t < hold, held, after)


def _osc(ram: bytes, page: int, size: int, tune: tuple[int, int, int], key: int, n: int,
         once: bool, start: int = 0) -> tuple[np.ndarray, int]:
    """One oscillator's output from sample `start`, and the sample where a one-shot ends."""
    length = 256 << size
    wave = np.frombuffer(ram[page * 256:page * 256 + length], dtype=np.uint8).astype(np.float64)
    octave, semi, fine = tune
    t = octave - 4 + (semi + fine / 64) / 12
    step = dt.bytes_per_second(key, t, size) / DOC_RATE
    out = np.zeros(n)
    m = n - start
    if m <= 0:
        return out, n
    pos = (np.arange(m) * step).astype(np.int64)
    stop = np.nonzero(wave == 0)[0]
    end = int(stop[0]) if len(stop) else length
    if once:
        ok = pos < end
        last = int(np.argmin(ok)) if not ok.all() else m
        out[start:start + last] = (wave[pos[:last]] - 128) / 128
        return out, start + last
    out[start:] = (wave[pos % end] - 128) / 128
    return out, n


def render_note(inst_raw: bytes, ram: bytes, key: int, hold: float, seconds: float) -> np.ndarray:
    """The note at DOC_RATE, -1..1 scale per oscillator (two generators can sum past 1)."""
    n = int(seconds * DOC_RATE)
    gen1 = inst_raw[:GEN_SIZE]
    wls = [gen1[ENVELOPE_SIZE + i * WAVELIST_SIZE:ENVELOPE_SIZE + (i + 1) * WAVELIST_SIZE] for i in range(WAVELISTS)]
    zone = top_key_zone([wl[0] for wl in wls], key)     # first TopKey > key
    if zone is None:
        return np.zeros(n)                              # above every TopKey: silent
    out = np.zeros(n)
    for g in range(2):
        gen = inst_raw[g * GEN_SIZE:(g + 1) * GEN_SIZE]
        wl = gen[ENVELOPE_SIZE + zone * WAVELIST_SIZE:ENVELOPE_SIZE + (zone + 1) * WAVELIST_SIZE]
        cfg = wl[1]
        a = (wl[4], wl[5], wl[6], tuple(wl[7:10]))
        b = (wl[10], wl[11], wl[12], tuple(wl[13:16]))
        if cfg in (3, 4, 5):
            ya, end = _osc(ram, a[0], a[1], a[3], key, n, True)
            yb, _ = _osc(ram, b[0], b[1], b[3], key, n, cfg == 4, start=end)
        else:
            ya, _ = _osc(ram, a[0], a[1], a[3], key, n, cfg in (1, 2))
            yb, _ = _osc(ram, b[0], b[1], b[3], key, n, cfg == 2)
        env = envelope_curve(gen[:ENVELOPE_SIZE], hold, seconds) / 127
        out += env * (ya * a[2] / 127 + yb * b[2] / 127)
    return out
