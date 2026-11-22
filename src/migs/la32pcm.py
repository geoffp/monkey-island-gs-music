# SPDX-License-Identifier: GPL-3.0-or-later
"""The MT-32's PCM partials, played as the LA32 plays them, from the user's ROMs, and checked
sample for sample against Munt (`uv run la32pcm`, plans/midisynth-rom-pcm.md stage 0).

One PCM partial, after Munt's LA32WaveGenerator.cpp and Partial.cpp (munt_2_8_3):
- pitch per sample from the TVP (mt32tvp.py: base pitch, pitch envelope, LFO, the MCU timer);
- amp per sample from the TVA (mt32tva.tva_points): an amp a is an attenuation of
  (65544 - ceil(256 a)) / 4096 octaves (Partial::getAmpValue >> 10), with the part's level
  (CC7 100 is 78), the old MT-32's zero-level quirk (only a zero sustain level silences) and
  TVA::recalcSustain at each TVP pitch update (a sustain at phase 4's level comes back up the
  unit nextPhase ramps below it); a no-sustain timbre ignores note-off in both TVA and TVP;
- the position steps `interpolateExp(~pitch & 4095) << (pitch >> 12) >> 9` 256ths of a ROM
  sample a sample. **Munt's step has 8 fraction bits** (the comment: seen in the lengths of
  captured PCM waves), so a step is truncated to 1/256: a partial at step 0.115 (Trombone 2's
  attack at key 46: 29/256 instead of 29.43/256) plays 26 cents flat, at power-of-two steps
  it's exact. A sample of the render bakes this in; anything built from the ROM must do it too
  to match Munt (step());
- each of the two ROM samples around the position is a log value (sign + 15 bits:
  (32787 - |s|) * 2 in 1/4096 octave), the amp's attenuation is added in the log domain,
  clipped at 65535, then unlogged (interpolateExp >> octaves);
- linear interpolation between them with a 7-bit factor ((pos & 255) >> 1), in 16-bit
  integers. A ring-modulation slave isn't interpolated (first sample only);
- a looped wave wraps its whole length; a one-shot stops (that sample is already silent);
- pan: the sample times the pan factor >> 13 into each side (getPanFactor, panpot & 0x0E).

`check` renders a partial alone through Munt (the timbre with the other partials muted, on part
1, dry streams) and compares: SNR after the best lag and gain.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import mt32rom, mt32tva, mt32tvp

SR = 32000
EXP9 = np.array(mt32tva.EXP9, dtype=np.int64)
SILENCE = 65535
PAN_FACTORS = [0] + [int(0.5 + i * 8192.0 / 14) for i in range(1, 15)]


def interp_exp(fract: np.ndarray) -> np.ndarray:
    """LA32Utilites::interpolateExp (vectorised): 8191 - exp9, linearly interpolated in eighths."""
    fract = np.asarray(fract, dtype=np.int64)
    i = fract >> 3
    extra = (~fract) & 7
    e2 = 8191 - EXP9[i]
    e1 = np.where(i == 0, 8191, 8191 - EXP9[np.maximum(i - 1, 0)])
    return e2 + (((e1 - e2) * extra) >> 3)


def unlog(v: np.ndarray) -> np.ndarray:
    """A log value (0-65535, 1/4096 octave of attenuation) as a positive linear sample."""
    v = np.asarray(v, dtype=np.int64)
    return interp_exp(v & 4095) >> (v >> 12)


def step(pitch: np.ndarray | int) -> np.ndarray:
    """The PCM position's step per sample, in 256ths of a ROM sample, for a TVP pitch: Munt's
    `pcmSampleStep >>= 9` keeps 8 fraction bits. Pitch 20480 is 256 (one ROM sample a sample)."""
    p = np.asarray(pitch, dtype=np.int64)
    return (interp_exp(~p & 4095) << (p >> 12)) >> 9


def exact_step(pitch: float) -> float:
    """The step the pitch asks for, untruncated (in 256ths)."""
    return 256 * 2.0 ** (pitch / 4096 - 5)


def step_cents(pitch: int) -> float:
    """How far the truncated step plays from the pitch (cents, negative = flat)."""
    return 1200 * math.log2(int(step(pitch)) / exact_step(pitch))


def log_sample(word: np.ndarray, att: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """pcmSampleToLogSample: (log value clipped at 65535, negative?) of ROM words plus `att`."""
    w = np.asarray(word, dtype=np.int64)
    v = np.minimum(((32787 - (w & 32767)) << 1) + att, SILENCE)
    return v, w < 0


def _signed(v: np.ndarray, neg: np.ndarray) -> np.ndarray:
    u = unlog(v)
    return np.where(neg, -u, u)


def positions(steps: np.ndarray, length: int, loop: bool) -> tuple[np.ndarray, int]:
    """The position (256ths) each sample plays at, from the step each sample advances by; and
    for a one-shot the sample whose advance passes the end (that and later samples are silent:
    generateNextPCMWaveLogSamples deactivates the wave), else len(steps)."""
    n = len(steps)
    end = length << 8
    pos = np.concatenate([[0], np.cumsum(steps[:-1], dtype=np.int64)]) if n else np.zeros(0, np.int64)
    if loop:
        return pos % end, n
    over = np.nonzero(pos + steps >= end)[0]
    stop = int(over[0]) if len(over) else n
    return np.where(np.arange(n) < stop, pos, 0), stop


def wave_samples(rom: np.ndarray, w: mt32rom.PcmWave, pitch: np.ndarray, att: np.ndarray,
                 interpolate: bool = True) -> np.ndarray:
    """One PCM partial's output per sample (int, before pan): `rom` the PCM ROM's log words
    (mt32rom.read_pcm_log), `pitch` and `att` per sample (TVP pitch, amp >> 10)."""
    st = step(pitch)
    pos, stop = positions(st, w.length, w.loop)
    ix = pos >> 8
    src = np.asarray(rom[w.addr:w.addr + w.length], dtype=np.int64)
    first = _signed(*log_sample(src[ix], att))
    if not interpolate:
        out = first
    else:
        j = ix + 1
        if w.loop:
            second = _signed(*log_sample(src[j % w.length], att))
        else:
            inside = j < w.length
            second = np.where(inside, _signed(*log_sample(src[np.minimum(j, w.length - 1)], att)), unlog(SILENCE))
        f = (pos & 255) >> 1
        out = first + (((second - first) * f) >> 7)
        out = ((out + 32768) & 0xFFFF) - 32768                # Bit16s
    out[stop:] = 0
    return out


def tva_att(r: bytes, key: int, velocity: int, hold: float | None, sustain: bool, n: int,
            cc7: int = 100, ticks: list[int] | None = None) -> np.ndarray:
    """amp >> 10 per sample from mt32tva's TVA model (65544 - ceil(256 a)); 65544 once the
    TVA has ended (silent). `cc7`: the part's MIDI volume (munt.render's 100: level 78);
    `ticks`: the TVP's pitch updates (recalcSustain). The old MT-32's zero-level quirk on."""
    # tva_points' sample 0 is the reset's ramp start, before the partial's first sample (LA32Ramp
    # jumps to the reset's target in the first nextValue): Munt's sample i is its sample i + 1
    # (a startRamp before Munt's sample i, as note-off's, is at tva_points' sample i, and moves
    # the amp from its sample i + 1 on; a recalcSustain during sample t is a startRamp before t + 1)
    pts = mt32tva.tva_points(mt32tva.Tva.unpack(r), key, velocity, hold, sustain, (n + 1) / SR, cc7 * 100 // 127,
                             zero_levels_quirk=True, recalc_ticks=None if ticks is None else [t + 1 for t in ticks])
    amp = mt32tva.amp_curve(pts, n + 1)[1:]
    return (65544 - np.ceil(256 * amp - 1e-9)).astype(np.int64)


def tvp_pitch(r: bytes, key: int, velocity: int, w: mt32rom.PcmWave, hold: float | None, n: int,
              rand=None) -> tuple[np.ndarray, list[int]]:
    """The TVP's pitch per sample (mt32tvp.Tvp), released at `hold` s, and its update ticks."""
    off = None if hold is None else int(hold * SR)
    pitch, ticks = mt32tvp.pitch_curve(mt32tvp.TvpParams.unpack(r), key, velocity, w.pitch, n, off,
                                       unaffected_by_master_tune=w.no_master_tune, rand=rand)
    return np.array(pitch, dtype=np.int64), ticks


def pan_values(panpot: int) -> tuple[int, int]:
    """Partial::startPartial: (left, right) pan factors of a panpot 0-14 (old MT-32: & 0x0E)."""
    left = panpot & 0x0E
    return PAN_FACTORS[left], PAN_FACTORS[14 - left]


def midi_pan(cc10: int) -> int:
    """Part::setPan on the old MT-32: panpot = CC10 / 9."""
    return cc10 // 9


@dataclass
class Rendered:
    mono: np.ndarray        # the partial's samples (int, before pan)
    left: np.ndarray
    right: np.ndarray
    pitch: np.ndarray       # TVP pitch per sample
    steps: np.ndarray       # the truncated step per sample (256ths)


def partial_bytes(tb: bytes, index: int) -> bytes:
    at = mt32rom.COMMON_SIZE + index * mt32rom.PARTIAL_SIZE
    return tb[at:at + mt32rom.PARTIAL_SIZE]


def render(tb: bytes, index: int, key: int, rom: np.ndarray, table: list[mt32rom.PcmWave], *, velocity: int = 100,
           hold: float | None = 1.0, seconds: float = 2.0, cc7: int = 100, cc10: int = 64, rand=None,
           interpolate: bool = True) -> Rendered:
    """Partial `index` (a PCM partial) of timbre `tb` at `key`, released after `hold` s."""
    t = mt32rom.Timbre.unpack(tb)
    q = next(p for p in t.partials if p.index == index)
    if not q.pcm:
        raise ValueError(f"partial {index + 1} of {t.name} is not PCM")
    r = partial_bytes(tb, index)
    w = table[q.wave]
    n = int(seconds * SR)
    # a no-sustain timbre ignores note-off (Part::stopNote): neither its TVA nor its TVP decays
    pitch, ticks = tvp_pitch(r, key, velocity, w, None if t.no_sustain else hold, n, rand)
    att = tva_att(r, key, velocity, hold, not t.no_sustain, n, cc7, ticks)
    mono = wave_samples(rom, w, pitch, att, interpolate)
    lp, rp = pan_values(midi_pan(cc10))
    return Rendered(mono, (mono * lp) >> 13, (mono * rp) >> 13, pitch, step(pitch))


def snr(ref: np.ndarray, ours: np.ndarray, max_lag: int = 4000) -> tuple[float, int, float]:
    """(SNR dB of ref against gain * ours shifted by lag, lag, gain), best over lags within
    max_lag (cross-correlation, refined +-2) and the least-squares gain."""
    n = max(len(ref), len(ours))
    a = np.pad(np.asarray(ref, float), (0, n - len(ref)))
    b = np.pad(np.asarray(ours, float), (0, n - len(ours)))
    m = 1 << int(math.ceil(math.log2(2 * n)))
    xc = np.fft.irfft(np.fft.rfft(a, m) * np.conj(np.fft.rfft(b, m)), m)
    lags = np.r_[0:max_lag + 1, -max_lag:0]
    lag0 = int(lags[np.argmax(np.abs(xc[lags % m]))])
    best = None
    for lag in range(lag0 - 2, lag0 + 3):
        o = np.roll(b, lag)
        if lag > 0:
            o[:lag] = 0
        elif lag < 0:
            o[lag:] = 0
        g = float(np.dot(a, o) / (np.dot(o, o) or 1.0))
        e = float(np.sum((a - g * o) ** 2))
        if best is None or e < best[0]:
            best = (e, lag, g)
    e, lag, g = best
    return 10 * math.log10(float(np.sum(a * a)) / (e or 1e-30)), lag, g


# ---------------------------------------------------------------------------
# The check against Munt

@dataclass(frozen=True)
class Case:
    name: str
    tb: bytes
    index: int
    key: int
    hold: float = 1.0


def game_cases(ctrl: mt32rom.ControlRom, spec: dict, extra_keys: dict[int, list[int]] | None = None) -> list[Case]:
    """Every PCM partial of the game's sounds (mt32sounds.toml): each melodic program at its
    slot's key (plus `extra_keys`), and each rhythm key's drum timbre at its key."""
    from . import mt32
    keys: dict[int, list[int]] = {}
    for m in spec.get("melodic", []):
        for p in m.get("covers", [m["program"]]):
            if p < 128:
                keys.setdefault(p, [])
                if m["key"] not in keys[p]:
                    keys[p].append(m["key"])
    for p, ks in (extra_keys or {}).items():
        keys.setdefault(p, [])
        keys[p] += [k for k in ks if k not in keys[p]]
    out = []
    for p in sorted(keys):
        tb = ctrl.timbre_bytes(p)
        t = mt32rom.Timbre.unpack(tb)
        for q in t.partials:
            if q.pcm:
                for k in keys[p]:
                    out.append(Case(f"{mt32.MT32_PRESET_NAMES[p]} p{q.index + 1}", tb, q.index, k))
    drums = sorted({c for d in spec.get("drum", []) for c in d.get("covers", [d["key"]])})
    for k in drums:
        tnum = ctrl.rhythm_key(k)[0]
        if not 64 <= tnum < 94:
            continue
        tb = ctrl._timbre_bytes(ctrl.map.timbre_r, 0, tnum - 64, True)
        t = mt32rom.Timbre.unpack(tb)
        for q in t.partials:
            if q.pcm:
                out.append(Case(f"key {k} R{tnum - 63} p{q.index + 1}", tb, q.index, k, 0.3))
    return out


# The cases plans/midisynth-rom-pcm.md measured (and the three that failed without the TVP)
PLAN_KEYS = {103: [76, 89], 91: [46], 32: [69], 13: [73], 71: [36]}


def check(cases: list[Case], ctrl: mt32rom.ControlRom, rom: np.ndarray, smf2wav: Path, roms: Path, cache: Path,
          log=print) -> list[tuple[Case, float, int, float, int, float]]:
    """Each case rendered by la32pcm and by Munt (dry, the partial alone): (case, SNR dB, lag,
    gain, pitch at note-on, cents the truncated step plays from it)."""
    from .munt import render as munt_render
    table = ctrl.pcm_table()
    mt32tva.use_rom(ctrl)
    rows = []
    for c in cases:
        seconds = c.hold + 1.0
        ref = munt_render(smf2wav, roms, cache, program=0, key=c.key, hold=c.hold,
                          timbre=mt32rom.with_partials(c.tb, 1 << c.index), stereo=True, dry=True)
        ref = np.round(ref * 32768).sum(axis=1)[:int(seconds * SR)]
        ours = render(c.tb, c.index, c.key, rom, table, hold=c.hold, seconds=seconds)
        mono = ours.left + ours.right
        nz = np.nonzero(mono)[0]                 # smf2wav drops the silence before the first sample
        mono = mono[nz[0]:] if len(nz) else mono
        s, lag, g = snr(ref, mono)
        p0 = int(ours.pitch[0])
        rows.append((c, s, lag, g, p0, step_cents(p0)))
        log(f"{c.name:<22} key {c.key:3d}: pitch {p0:5d} step {int(step(p0)):5d}/256 ({step_cents(p0):+5.1f} c)  "
            f"SNR {s:5.1f} dB (lag {lag:+d}, gain {g:.3f})")
    return rows


def main(argv: list[str] | None = None) -> int:
    """Check the LA32 PCM emulation against Munt: every PCM partial of a game's sounds, alone,
    at its slot's key (and the plan's extra keys), as SNR after the best lag and gain."""
    from . import games, sounds
    ap = argparse.ArgumentParser(description=main.__doc__)
    games.add_argument(ap)
    ap.add_argument("--roms", type=Path, default=Path("original files/mt-32 roms"))
    ap.add_argument("--smf2wav", type=Path, default=Path("vendor/munt/bin/mt32emu-smf2wav"))
    ap.add_argument("--cache", type=Path, default=Path("build/cache/mt32samples"))
    ap.add_argument("--gate", type=float, default=35.0, help="lowest SNR (dB) that passes (default 35)")
    args = ap.parse_args(argv)
    ctrl = mt32rom.read_control(args.roms / "MT32_Control.ROM")
    rom = mt32rom.read_pcm_log(args.roms / "mt32_pcm.rom")
    spec = sounds.load(games.load(args.game).config("mt32sounds.toml"))
    rows = check(game_cases(ctrl, spec, PLAN_KEYS), ctrl, rom, args.smf2wav, args.roms, args.cache)
    worst = min(r[1] for r in rows)
    bad = [r for r in rows if r[1] < args.gate]
    print(f"{len(rows)} PCM partials: SNR {worst:.1f} to {max(r[1] for r in rows):.1f} dB, median "
          f"{float(np.median([r[1] for r in rows])):.1f}; {len(bad)} below {args.gate:g} dB")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
