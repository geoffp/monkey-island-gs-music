# SPDX-License-Identifier: GPL-3.0-or-later
"""ROM PCM loops for MIDI Synth (`rom_loops`, trial profile `pairs-rom-loops`; plans/midisynth-rom-pcm.md
stage 1).

A `pairs` generator whose MT-32 partials are PCM waves that loop plays its loop from the PCM ROM
itself instead of one cycle cut out of a Munt render. The ROM loop is the whole wave (a power of
two, 2048 samples for wave 50) holding k periods, so one exact period is the average of the k:
the wave's spectrum at bins k, 2k, 3k, ... (`exact_cycle`). It is stored in the loop's 256 bytes,
band-limited to the song's upper-quartile key for the sound (the DOC has no interpolation: harmonics
above its Nyquist alias; to the top key, wave 50 kept 8 harmonics at key 74), level-matched to the sampled loop it replaces (the attack's handover is
unchanged), and tuned from the pitch Munt plays it at: the TVP's pitch at the end of the held
note (la32pcm.tvp_pitch, the step truncated as the LA32 does: low partials play flat, open
question 1 of the plan, here answered as everywhere else: match Munt).

Partials of the generator more than QUIET_DB below the loudest (rendered alone through Munt) are
left out (Pipe Org 2's wave 54 layer); if two loud ones remain, the generator keeps its sampled
loop. The attack stays the sampled one.
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from . import la32pcm, mt32rom
from .docram import DOC_RATE, Wave, to_doc
from .munt import SR

QUIET_DB = 20.0
EXACT = 0.98                # a loop repeats one period on to within this correlation
LOOP_BYTES = 256


def exact_cycle(wave: np.ndarray, k: int, out: int = LOOP_BYTES, harmonics: int | None = None) -> np.ndarray:
    """One period of a looped `wave` holding `k` periods: its harmonics h at bins h*k, at most
    `harmonics` of them (and below out/2), as `out` samples starting at the wave's phase 0."""
    spec = np.fft.rfft(np.asarray(wave, dtype=np.float64))
    n_h = min(out // 2 - 1, (len(spec) - 1) // k, harmonics if harmonics is not None else out)
    c = np.zeros(out // 2 + 1, dtype=complex)
    c[1:n_h + 1] = spec[k:k * (n_h + 1):k] / len(wave) * out
    return np.fft.irfft(c, out)


def periods_in(wave: np.ndarray, length: int, f_hz: float, step: float) -> int:
    """How many periods a loop of `length` ROM samples holds, played at `step` ROM samples per
    32 kHz sample and sounding at about `f_hz`."""
    return max(1, round(f_hz * length / (step * SR)))


def self_match(wave: np.ndarray, k: int) -> float:
    """The looped wave's correlation with itself one period (len/k samples) on: 1 = exactly k periods."""
    n = len(wave)
    x = wave - wave.mean()
    i = np.arange(n)
    y = np.interp((i + n / k) % n, i, x, period=n)
    return float(np.dot(x, y) / max(float(np.dot(x, x)), 1e-12))


def best_periods(wave: np.ndarray, k_nom: int, exact: float = EXACT) -> tuple[int, float]:
    """(periods the loop holds, their self-match): the most periods, k_nom/4 to 2 x k_nom, that repeat
    to within `exact`; else (0, the best match found). A PCM wave's period need not be its
    nominal pitch's: wave 50 holds 4 periods of 512 (nominally 8), wave 51 76 (nominally 114)."""
    scored = [(k, self_match(wave, k)) for k in range(max(1, k_nom // 4), 2 * k_nom + 1)]   # within 2 octaves below
    good = [kc for kc in scored if kc[1] >= exact]
    return max(good) if good else (0, max(c for _, c in scored))


def rom_loop(m: dict, tb: bytes, mask: int, s, ctrl: mt32rom.ControlRom, pcm: np.ndarray, render_note,
             hold: float, top_key: int, log=print):
    """`s` (an msbank part's Melodic) with its loop from the ROM, or None when the part isn't
    one looped PCM wave (see the module docstring)."""
    t = mt32rom.Timbre.unpack(tb)
    ps = [q for q in t.partials if (mask >> q.index) & 1]
    if not ps or not all(q.pcm for q in ps):
        return None
    table = ctrl.pcm_table()
    if not all(table[q.wave].loop for q in ps):
        return None
    if len(ps) > 1:                                     # which are audible, alone through Munt
        lv = {q.index: float(np.sqrt(np.mean(render_note(program=0, key=m["key"], hold=hold,
                                                          timbre=mt32rom.with_partials(tb, 1 << q.index)) ** 2)))
              for q in ps}
        top = max(lv.values()) or 1.0
        loud = [q for q in ps if lv[q.index] >= top * 10 ** (-QUIET_DB / 20)]
        dropped = [q for q in ps if q not in loud]
        if len(loud) != 1:
            return None
        if dropped:
            log(f"    {s.spec['name']:<15} rom loop: partial {', '.join(str(q.index + 1) for q in dropped)} left out "
                f"({', '.join(f'{20 * math.log10(max(lv[q.index], 1e-12) / top):.0f} dB' for q in dropped)})")
        ps = loud
    q = ps[0]
    w = table[q.wave]
    r = la32pcm.partial_bytes(tb, q.index)
    n = int(hold * SR)
    pitch, _ = la32pcm.tvp_pitch(r, m["key"], 100, w, None, n)
    step = float(la32pcm.step(int(pitch[-1]))) / 256           # ROM samples per sample, as the LA32 steps
    f_nom = 440 * 2 ** ((m["key"] - 69 + q.coarse + q.fine / 100) / 12)
    wave = mt32rom.pcm_wave(pcm, w).astype(np.float64)
    k_nom = periods_in(wave, w.length, f_nom, step)
    k, corr = best_periods(wave, k_nom)
    if not k:
        log(f"    {s.spec['name']:<15} rom loop: PCM {q.wave + 1} repeats nowhere near {k_nom} periods "
            f"(best self-match {corr:.3f}): sampled loop kept")
        return None
    f_true = step * SR * k / w.length
    f_top = f_true * 2 ** ((top_key - m["key"]) / 12)
    harmonics = max(1, int(DOC_RATE / 2 / f_top))
    cycle = exact_cycle(wave, k, harmonics=harmonics)
    lag = w.length / k
    old = (np.frombuffer(s.loop.data, dtype=np.uint8).astype(np.float64) - 128) / 126
    gain = (np.sqrt(np.mean(old ** 2)) or 1.0) / (np.sqrt(np.mean(cycle ** 2)) or 1.0)
    data = cycle * gain
    peak = max(1.0, float(np.max(np.abs(data))))                # never louder than full scale
    if peak > 1.0:
        log(f"    {s.spec['name']:<15} rom loop clipped: scaled by {1 / peak:.2f}")
    cycles = 440 * 2 ** ((m["key"] - 69) / 12) / f_true          # nominal cycles the loop holds (msbank)
    log(f"    {s.spec['name']:<15} rom loop: PCM {q.wave + 1}, {k} periods of {lag:.2f} in {w.length} "
        f"(self-match {corr:.3f}; {k_nom} at the nominal pitch), {f_true:.2f} Hz at key {m['key']} ({1200 * math.log2(f_true / f_nom):+.1f} c), "
        f"{min(LOOP_BYTES // 2 - 1, harmonics)} harmonics (to key {top_key}); "
        f"was {s.loop_cycles:.4f} cycles, now {cycles:.4f} ({1200 * math.log2(s.loop_cycles / cycles):+.1f} c)")
    return replace(s, loop=Wave(s.loop.name, to_doc(data / peak, 1.0)), loop_cycles=cycles)
