"""Layered sounds (`layers`: MI1's `inst-per-song` since 2026-11-22; docs/ninjatrackerplus.md "Layered sounds").

A timbre whose PCM partial glides under a pitch envelope (Ice Rain: a looped PCM wave falling
8 semitones over 2 s) can't be one NTP sample: a loop freezes the glide, and a one-shot long
enough to hold it costs 54-118 DOC pages. So it plays as two notes:

- the pad: the timbre with that partial muted, sampled and planned as the sound itself. The
  build's Munt renders the layered program as the pad (layered_munt), so its sample, its
  docsim2 references and its level responses are the pad's;
- the layer: the partial's ROM wave, stored whole as one loop starting at 0 (a 1-oscillator
  track), a second note on its own track. Its rows alternate a volume (Cxx: the layer as Munt
  plays that note, alone, velocity and release included) and a pitch slide (1xy/2xy: NTP's
  slide moves the period xy units a tick after the first, as ProTracker; docs/ntp-effects.md),
  aimed at the ROM's pitch curve (mt32tvp) where the next slide row starts. A cell holds one
  effect, so the two take turns: modelled on MI162's Ice Rain, alternating scored -1.8 dB
  (docsim2) against -1.9 for both every row and +2.5 for the 512 B loop it replaces.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.signal import resample

from . import audio, mt32rom, mt32tvp
from .munt import Munt
from .ntpsamples import PAL, SR, ModSample, cached_render

LAYER_ID = 0x4000           # the layer alone renders as custom timbre LAYER_ID + program
FRAME_S = 0.01              # envelope and pitch frames
FX_PORTA_UP, FX_PORTA_DOWN = 0x1, 0x2


@dataclass(frozen=True)
class Layer:
    program: int            # the preset (0-127) played as pad + layer
    partial: int            # the gliding PCM partial, 0-3
    nbytes: int             # the wave's stored size (bytes, a power of two)

    @classmethod
    def from_cfg(cls, d: dict) -> Layer:
        n = int(d.get("bytes", 1024))
        if n & (n - 1) or not 256 <= n <= 32768:
            raise SystemExit(f"layers: bytes must be a power of two, 256-32768, not {n}")
        return cls(int(d["program"]), int(d["partial"]), n)


def layers_of(cfg: dict) -> list[Layer]:
    return [Layer.from_cfg(d) for d in cfg.get("layers", ())]


def layered_munt(munt: Munt, ctrl: mt32rom.ControlRom, layers: list[Layer]) -> Munt:
    """`munt` with each layered program rendering as its pad, and the layer alone as LAYER_ID + program."""
    add = []
    for la in layers:
        tb = ctrl.timbre_bytes(la.program)
        add += [(la.program, mt32rom.with_partials(tb, 0b1111 & ~(1 << la.partial))),
                (LAYER_ID + la.program, mt32rom.with_partials(tb, 1 << la.partial))]
    return munt._replace(timbres=munt.timbres + tuple(add))


@dataclass
class Source:
    """What a layer plays: its ROM wave, pitch parameters and the stored sample."""
    layer: Layer
    sample: ModSample
    tvp: mt32tvp.TvpParams
    pcm_pitch: int
    wave_len: int           # ROM samples in the loop
    data_rms: float         # of the stored data (peak 1)


def source(la: Layer, ctrl: mt32rom.ControlRom, pcm: np.ndarray, name: str) -> Source:
    t = ctrl.timbre(la.program)
    p = t.partials[la.partial]
    if not p.pcm:
        raise SystemExit(f"layers: program {la.program} partial {la.partial + 1} is not a PCM partial")
    w = ctrl.pcm_table()[p.wave]
    if not w.loop:
        raise SystemExit(f"layers: program {la.program} partial {la.partial + 1}: PCM {p.wave + 1} doesn't loop")
    wave = mt32rom.pcm_wave(pcm, w).astype(np.float64)
    data = resample(wave, la.nbytes)         # the loop band-limited to its stored size (periodic: FFT)
    data /= float(np.max(np.abs(data))) or 1.0
    s = ModSample(name[:22], data, loop_start=0, loop_len=la.nbytes, kind="melodic", rate=0.0)
    off = mt32rom.COMMON_SIZE + la.partial * mt32rom.PARTIAL_SIZE
    tb = ctrl.timbre_bytes(la.program)
    return Source(la, s, mt32tvp.TvpParams.unpack(tb[off:off + mt32rom.PARTIAL_SIZE]), w.pitch, len(wave),
                  float(np.sqrt(np.mean(np.round(data * 127) ** 2))) / 127)


@dataclass
class NoteLayer:
    """One note's layer: per FRAME_S from its note-on, RMS (Munt units) and stored bytes a second."""
    env: np.ndarray
    rate: np.ndarray


def note_layer(src: Source, munt: Munt, key: int, velocity: int, hold: float) -> NoteLayer:
    hold = max(0.02, round(hold, 2))
    x = audio.onset_cut(cached_render(munt, LAYER_ID + src.layer.program, key, hold, velocity=velocity))
    f = int(FRAME_S * SR)
    n = len(x) // f
    env = np.sqrt(np.mean(x[:n * f].reshape(n, f) ** 2, axis=1))
    pitch, _ = mt32tvp.pitch_curve(src.tvp, key, velocity, src.pcm_pitch, n * f, off=int(hold * SR))
    step = 2.0 ** ((np.asarray(pitch[::f], dtype=np.float64) - 20480) / 4096)   # ROM samples per Munt sample
    return NoteLayer(env, step * SR * src.layer.nbytes / src.wave_len)


def _at(a: np.ndarray, t: float) -> float:
    return float(a[min(len(a) - 1, max(0, int(t / FRAME_S)))])


def _rms(a: np.ndarray, t0: float, t1: float) -> float:
    i0, i1 = max(0, int(t0 / FRAME_S)), int(np.ceil(t1 / FRAME_S))
    seg = a[i0:i1]
    return float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0


def row_plan(nl: NoteLayer, data_rms: float, gain: float, ref: float, row_s: float, speed: int, delay_ticks: int,
             periods: list[int]) -> tuple[int, list[tuple[int, int]]]:
    """(table note index, [(effect, parameter) or (-1, 0) for none] for the note's row and each
    row after, until the layer is silent). `gain`: the note's channel volume (CC7) gain; `ref`:
    the song's level reference (MOD volume 64). Row 0 carries the volume when the note isn't
    delayed (else its EDx, and row 1 the volume); then volume and slide rows take turns."""
    tick_s = row_s / speed
    t_at = lambda k: k * row_s - delay_ticks * tick_s          # row k's start, from the note-on
    target = lambda t: PAL / _at(nl.rate, t)                    # the period the ROM pitch wants
    note = min(range(len(periods)), key=lambda i: abs(np.log(periods[i] / target(0.0))))
    p = float(periods[note])
    end_s = len(nl.env) * FRAME_S
    first_vol = 1 if delay_ticks else 0
    cells: list[tuple[int, int]] = []
    prev_v = None
    k = 0
    while True:
        t0 = max(0.0, t_at(k))
        if t0 >= end_s:
            break
        if k >= first_vol and (k - first_vol) % 2 == 0:          # a volume row: holds for 2 rows
            v = max(0, min(64, round(64 * gain * _rms(nl.env, t0, t_at(k + 2)) / (data_rms * ref))))
            cells.append((0xC, v) if v != prev_v or k == 0 else (-1, 0))
            prev_v = v
            if v == 0 and k > first_vol:
                break
        elif k == 0:
            cells.append((-1, 0))                                # the EDx (written by the caller)
        else:                                                    # a slide row: ticks 1..speed-1
            x = round((target(max(0.0, t_at(k + 2))) - p) / max(1, speed - 1))   # k + 2: the next slide row
            x = max(-255, min(255, x))
            p += x * (speed - 1)
            cells.append((FX_PORTA_DOWN, x) if x > 0 else (FX_PORTA_UP, -x) if x < 0 else (-1, 0))
        k += 1
    if prev_v:                                                   # end silent
        cells.append((0xC, 0))
    return note, cells
