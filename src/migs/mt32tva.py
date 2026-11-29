# SPDX-License-Identifier: GPL-3.0-or-later
"""The MT-32's amplitude envelopes (TVA) straight from the control ROM's timbre data, and a
MIDI Synth EnvelopeRec fitted to them (msbank `--rom-envelope`, every per-song profile).

The TVA model is Munt's (vendor/munt/src/mt32emu/src, munt_2_8_3), ported integer for integer:
- TVA.cpp: `calcBasicAmp` (the base amp a partial's envelope levels add to), the bias,
  velocity and key-follow subtractions, `reset`, `nextPhase` (phases attack, 2, 3, 4, sustain,
  release), `startDecay` (note-off);
- LA32Ramp.cpp: `startRamp` (the 7-bit increment -> step per sample, through Tables.cpp
  `exp9`), `nextValue` (a ramp moves its value linearly, then waits INTERRUPT_TIME samples
  before the next phase starts);
- Tables.cpp: `levelToAmpSubtraction`, `envLogarithmicTime`, `masterVolToAmpSubtraction`;
- Partial.cpp `getAmpValue` + LA32WaveGenerator.cpp: an amp of a is a log attenuation of
  (65544 - 256 a) / 4096 octaves, i.e. 16 amp units an octave (0.376 dB a unit).

So an MT-32 envelope is piecewise linear in dB: each segment's time is about 4 ms * 2^(T/8)
whatever its depth (the increment is log2(depth) - T/8), and the levels are dB above the base
amp (100 level units = 37.6 dB). A partial that plays a PCM sample also takes the sample's own
contour (the sample is one-shot unless its loop bit is set), read from the PCM ROM at the
partial's playback rate (LA32WaveGenerator `generateNextPCMWaveLogSamples`). The TVF (filter)
and the pitch envelope and LFO are left out: they shape the timbre, not the TVA.
docs/mt32-rom.md "TVA envelopes" has the semantics and the comparison with Munt's renders.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import midisynth_tuning as dt
from . import mt32rom
from .midisynth import envelope

SR = 32000                       # the MT-32's (and Munt's) sample rate
INTERRUPT_TIME = 7               # LA32Ramp.cpp: samples from a ramp's end to the next phase
TARGET_SHIFTS = 18
PHASE_BASIC, PHASE_ATTACK, PHASE_2, PHASE_3, PHASE_4, PHASE_SUSTAIN, PHASE_RELEASE, PHASE_DEAD = range(8)
SYNTH_RMS = 0.74                 # a synth partial's RMS on the PCM samples' linear scale (measured, docs/mt32-rom.md)

# Tables.cpp
LEVEL_TO_AMP_SUB = [min(255, int((2.0 - math.log10(lf + 1.0)) * 128.0 + 1.0)) for lf in range(101)]
ENV_LOG_TIME = [64] + [int(math.ceil(64.0 + math.log2(lf) * 8.0)) for lf in range(1, 256)]
MASTER_VOL_SUB = [255] + [int(106.31 - 16.0 * math.log2(v)) for v in range(1, 101)]
EXP9 = [int(8191.5 - 2.0 ** (13.0 + ~i / 512.0)) for i in range(512)]
BIAS_COEFF = (255, 187, 137, 100, 74, 54, 40, 29, 21, 15, 10, 5, 0)


@dataclass(frozen=True)
class Tva:
    """A partial's TVA parameters (Structures.h TVAParam, partial bytes 41-57)."""
    level: int
    velo_sens: int
    bias_point1: int
    bias_level1: int
    bias_point2: int
    bias_level2: int
    time_keyfollow: int
    time_velo_sens: int
    time: tuple[int, ...]        # 5: attack, 2, 3, 4 (to sustain), release
    env_level: tuple[int, ...]   # 4: the last is the sustain
    resonance: int               # TVF resonance (calcBasicAmp subtracts half of it)

    @classmethod
    def unpack(cls, r: bytes) -> Tva:
        return cls(r[41], r[42], r[43], r[44], r[45], r[46], r[47], r[48], tuple(r[49:54]), tuple(r[54:58]), r[24])


AMP_DB = 20 * math.log10(2) / 16      # dB per amp unit: 16 units an octave (module notes)


def ramp_step(increment: int) -> int:
    """LA32Ramp::startRamp: the per-sample step (in 2^-18 amp units) of a 7-bit increment."""
    if increment == 0:
        return 0
    e = increment & 0x7F
    step = 8191 - EXP9[~(e << 6) & 511]
    step = ((step << (e >> 3)) + 64) >> 9
    return step + 1 if increment & 0x80 else step


def _bias(point: int, level: int, key: int) -> int:
    b = point + 33 - key if not point & 0x40 else -(point - 31 - key)
    return (b * BIAS_COEFF[level]) >> 5 if b > 0 else 0


def basic_amp(t: Tva, key: int, velocity: int, part_volume: int = 100, expression: int = 100,
              master: int = 100) -> int:
    """TVA.cpp calcBasicAmp, without the ring-modulation special case."""
    bias = min(255, _bias(t.bias_point1, t.bias_level1, key) + _bias(t.bias_point2, t.bias_level2, key))
    vm = t.velo_sens - 50
    velo = abs(vm) - (((vm * (velocity - 64)) << 2) >> 8)
    amp = 155
    for sub in (MASTER_VOL_SUB[master], LEVEL_TO_AMP_SUB[part_volume], LEVEL_TO_AMP_SUB[expression],
                bias, LEVEL_TO_AMP_SUB[t.level], velo):
        amp -= sub
        if amp < 0:
            return 0
    amp = min(amp, 155) - (t.resonance >> 1)
    return max(amp, 0)


def tva_points(t: Tva, key: int, velocity: int, hold: float | None, sustain: bool = True,
               seconds: float = 6.0, part_volume: int = 100, zero_levels_quirk: bool = False,
               recalc_ticks: list[int] | None = None) -> list[tuple[int, float]]:
    """(sample, amp) breakpoints of one partial's TVA amp for a note held `hold` s (None: never
    released), linear between them; amp 0 is silence, 255 the loudest. Munt's phase machine:
    TVA::reset, nextPhase, startDecay (ignored by a no-sustain timbre, as Part.cpp does), with
    LA32Ramp's stepping and its interrupt delay. `part_volume`: the part's output level 0-100
    (Part::setVolume: CC7 * 100 // 127).

    Two details of Munt's that la32pcm needs for a sample-exact partial, off by default (the
    envelope fits were made without them; docs/mt32-rom.md "LA32 PCM emulation"):
    - `zero_levels_quirk`: the old MT-32 ROMs' quirkTVAZeroEnvLevels (Synth.cpp OLD_MT32_*):
      only a zero sustain level makes phase 4 go to 0; a zero level 3 or 2 before it is a ramp to
      the base amp, not to silence;
    - `recalc_ticks`: the samples at which the TVP updates the pitch (mt32tvp), each of which
      calls TVA::recalcSustain. In sustain that ramps (increment 62, about 150 samples a unit)
      to the true sustain target, so a sustain at the same level as phase 4 (which nextPhase
      ramps to one unit below, to get an interrupt) comes back up the unit."""
    end = int(seconds * SR)
    off = end if hold is None or not sustain else int(hold * SR)
    key_sub = 0 if t.time_keyfollow == 0 else (key - 60) >> (5 - t.time_keyfollow)
    base = basic_amp(t, key, velocity, part_volume)
    lv = t.env_level
    one = 1 << TARGET_SHIFTS
    pts: list[tuple[int, float]] = []
    cur = 0

    def run(now: int, target: int, increment: int, until: int) -> tuple[int, bool]:
        """A ramp from `now`: -> (the sample the next phase starts at, True), or (until, False)
        if it is still going (or holding) then."""
        nonlocal cur
        step, big, down = ramp_step(increment), target << TARGET_SHIFTS, bool(increment & 0x80)
        pts.append((now, cur / one))
        if step == 0:
            return until, False
        if (down and cur <= big) or (not down and cur >= big):
            n = 1
        else:
            n = -(-abs(big - cur) // step)
        if now + n > until:
            k = until - now
            cur = cur - k * step if down else cur + k * step
            pts.append((until, cur / one))
            return until, False
        cur = big
        pts.append((now + n, cur / one))
        return now + n + INTERRUPT_TIME, True

    # reset(): "go downward as quickly as possible" from 0, i.e. jump to the first target
    if t.time[0] == 0:
        phase, target = PHASE_ATTACK, min(base + lv[0], 255)
    else:
        phase, target = PHASE_BASIC, base
    now, _ = run(0, target, 0x80 | 127, end)
    while now < end:
        if now >= off:                               # note-off: startDecay
            now = off
            inc = 1 if t.time[4] == 0 else -t.time[4] & 0xFF
            now, done = run(now, 0, inc, end)
            phase = PHASE_DEAD
            break
        new = phase + 1
        if new == PHASE_DEAD:
            break
        if zero_levels_quirk:
            zero = lv[3] == 0 and new == PHASE_4
        else:
            zero = lv[3] == 0 and (new == PHASE_4 or (lv[2] == 0 and (new == PHASE_3 or (lv[1] == 0 and (
                new == PHASE_2 or (lv[0] == 0 and new == PHASE_ATTACK))))))
        idx = phase
        if zero:
            nt = 0
        elif new in (PHASE_SUSTAIN, PHASE_RELEASE):
            if lv[3] == 0:                           # end(): the partial stops
                phase = PHASE_DEAD
                break
            if not sustain:
                new, nt = PHASE_RELEASE, 0
                inc = -t.time[4] & 0xFF if t.time[4] else 1
            else:
                nt, inc = base + lv[3], 0
        else:
            nt = base + lv[idx]
        if new not in (PHASE_SUSTAIN, PHASE_RELEASE) or zero:
            ts = t.time[idx]
            if new == PHASE_ATTACK:
                ts -= (velocity - 64) >> (6 - t.time_velo_sens)
                if ts <= 0 and t.time[idx] != 0:
                    ts = 1
            else:
                ts -= key_sub
            if ts > 0:
                delta = nt - target
                if delta <= 0:
                    if delta == 0:
                        delta, nt = -1, nt - 1
                        if nt < 0:
                            delta, nt = 1, -nt
                    inc = max(ENV_LOG_TIME[-delta & 0xFF] - ts, 1) | 0x80
                else:
                    inc = max(ENV_LOG_TIME[delta & 0xFF] - ts, 1)
            else:
                inc = (0x80 | 127) if nt >= target else 127
        phase, target = new, nt & 0xFF
        if phase == PHASE_SUSTAIN and recalc_ticks is not None and cur != target << TARGET_SHIFTS:
            # recalcSustain at the TVP's next pitch update: up at increment 62 (or straight down,
            # as an ascending ramp from above its target jumps to it), then sustain again
            k = next((tk for tk in recalc_ticks if tk >= now), None)
            if k is not None and k < off:
                pts.append((now, cur / one))
                now, done = run(k, target, 62, off)
                if now >= off:
                    continue
        now, done = run(now, target, inc, off if phase < PHASE_RELEASE else end)
    pts.append((now, cur / one if phase != PHASE_DEAD or now == end else 0.0))
    if phase == PHASE_DEAD:
        pts.append((now + 1, 0.0))
    return pts


def amp_curve(pts: list[tuple[int, float]], n: int) -> np.ndarray:
    """The amp per sample (0-255) from tva_points' breakpoints, 0 after the last."""
    x = np.array([p[0] for p in pts], dtype=float)
    y = np.array([p[1] for p in pts], dtype=float)
    order = np.argsort(x, kind="stable")
    out = np.interp(np.arange(n), x[order], y[order], right=0.0)
    return out


def amp_to_linear(a: np.ndarray) -> np.ndarray:
    """An amp as a linear gain (1 at 255): (65544 - 256 a) / 4096 octaves of attenuation,
    silent once that reaches 16 octaves."""
    att = 65544 - 256 * a
    return np.where(att >= 65536, 0.0, np.exp2(-(att - (65544 - 256 * 255)) / 4096))


def pcm_contour(pcm: np.ndarray, w: mt32rom.PcmWave, pitch: int, n: int, win: float = 0.01) -> np.ndarray:
    """A PCM sample's RMS contour as the partial plays it (n output samples at SR): the ROM
    position steps 2^(pitch/4096 - 5) a sample (LA32WaveGenerator), wrapping if it loops."""
    step = 2.0 ** (pitch / 4096 - 5)
    pos = np.arange(n) * step
    if w.loop:
        pos = pos % w.length
    src = mt32rom.pcm_wave(pcm, w)
    idx = pos.astype(np.int64)
    ok = idx < w.length
    x = np.zeros(n)
    x[ok] = src[idx[ok]]
    k = max(1, int(win * SR))
    c = np.concatenate([[0.0], np.cumsum(x * x)])
    i = np.arange(n)
    lo, hi = np.maximum(i - k // 2, 0), np.minimum(i + (k - 1) // 2, n - 1) + 1
    return np.sqrt(np.maximum(c[hi] - c[lo], 0.0) / k)


_KEYFOLLOW = (-8192, -4096, -2048, 0, 1024, 2048, 3072, 4096, 5120, 6144, 7168, 8192, 10240, 12288, 16384, 8198, 8226)


def partial_pitch(r: bytes, key: int, w: mt32rom.PcmWave) -> int:
    """TVP.cpp calcBasePitch for a PCM partial (preset patch: no key shift or fine tune)."""
    kp = round((key - 60) * 4096 / 12)
    p = (kp * _KEYFOLLOW[r[2]]) >> 13
    p += int((r[0] - 36) * 4096 / 12) + int((r[1] - 50) * 4096 / 1200) + w.pitch   # C++ division truncates
    return max(0, min(p, 59392))


def partial_curve(tb: bytes, index: int, key: int, hold: float, seconds: float,
                  pcm: np.ndarray | None, velocity: int = 100) -> np.ndarray:
    """One partial's linear amplitude per sample at SR: its TVA, times its PCM sample's own
    contour if it plays one (SYNTH_RMS for a synth wave)."""
    t = mt32rom.Timbre.unpack(tb)
    q = next(p for p in t.partials if p.index == index)
    r = tb[mt32rom.COMMON_SIZE + index * mt32rom.PARTIAL_SIZE:mt32rom.COMMON_SIZE + (index + 1) * mt32rom.PARTIAL_SIZE]
    n = int(seconds * SR)
    lin = amp_to_linear(amp_curve(tva_points(Tva.unpack(r), key, velocity, hold, not t.no_sustain, seconds), n))
    if q.pcm and pcm is not None:
        w = _pcm_table(tb, pcm)[q.wave]
        return lin * pcm_contour(pcm, w, partial_pitch(r, key, w), n)
    return lin * SYNTH_RMS


_PCM_TABLES: dict[int, list[mt32rom.PcmWave]] = {}


def _pcm_table(_tb: bytes, _pcm: np.ndarray) -> list[mt32rom.PcmWave]:
    if not _PCM_TABLES:
        raise RuntimeError("call use_rom(ctrl) first")
    return _PCM_TABLES[0]


def use_rom(ctrl: mt32rom.ControlRom) -> None:
    """Make the control ROM's PCM table known (partial_curve)."""
    _PCM_TABLES[0] = ctrl.pcm_table()


def part_curve(tb: bytes, mask: int, key: int, hold: float, seconds: float, pcm: np.ndarray | None,
               velocity: int = 100) -> np.ndarray:
    """A generator's loudness contour: the power sum of its partials' curves (a ring-modulated
    pair counts as the product of its two, plus the first in mix '+ring')."""
    t = mt32rom.Timbre.unpack(tb)
    n = int(seconds * SR)
    power = np.zeros(n)
    for st, ps in t.pairs():
        ps = [p for p in ps if (mask >> p.index) & 1]
        if not ps:
            continue
        mix = mt32rom.PARTIAL_MIX[st - 1]
        curves = [partial_curve(tb, p.index, key, hold, seconds, pcm, velocity) for p in ps]
        if len(ps) == 2 and mix in (1, 2):
            ring = curves[0] * curves[1] / max(float(np.max(curves[1])), 1e-12)
            power += ring ** 2 + (curves[0] ** 2 if mix == 1 else 0)
        else:
            power += sum(c ** 2 for c in curves)
    return np.sqrt(power)


# ---------------------------------------------------------------------------
# Fitting a MIDI Synth envelope

GRID = 0.005                       # s: breakpoint grid
ATTACK_TOP = 0.95                  # the attack ends at -0.45 dB of the held peak
MIN_RELEASE_RATE = 20              # as mt32bank's (kept: voices free promptly)


def _seg_cost(c: np.ndarray) -> np.ndarray:
    """cost[i, j]: squared error of the straight line from (i, c[i]) to (j, c[j]) against c
    between them (i < j), from prefix sums."""
    n = len(c)
    k = np.arange(n, dtype=float)
    S1, S2 = np.concatenate([[0], np.cumsum(k)]), np.concatenate([[0], np.cumsum(k * k)])
    C1, C2 = np.concatenate([[0], np.cumsum(c)]), np.concatenate([[0], np.cumsum(c * c)])
    CK = np.concatenate([[0], np.cumsum(c * k)])
    i, j = np.meshgrid(k, k, indexing="ij")
    ii, jj = i.astype(int), j.astype(int)
    span = np.where(j > i, j - i, 1.0)
    b = (c[jj] - c[ii]) / span                     # line: v = c[i] + b (k - i) = a0 + b k
    a0 = c[ii] - b * i
    lo, hi = ii, jj + 1
    s0 = (hi - lo).astype(float)
    s1, s2 = S1[hi] - S1[lo], S2[hi] - S2[lo]
    c1, c2, ck = C1[hi] - C1[lo], C2[hi] - C2[lo], CK[hi] - CK[lo]
    cost = c2 - 2 * (a0 * c1 + b * ck) + a0 * a0 * s0 + 2 * a0 * b * s1 + b * b * s2
    return np.where(j > i, np.maximum(cost, 0.0), np.inf)


def _ramp_curve(start: float, segs: list[tuple[int, int]], t: np.ndarray) -> np.ndarray:
    """Envelope level at times `t` (s from note-off) through (level, rate) segments from `start`
    (as midisynth_render.envelope_curve: linear ramps, a rate's time per full scale)."""
    pts = [(0.0, float(start))]
    for lvl, rate in segs:
        tt, v = pts[-1]
        pts.append((tt + dt.ENVELOPE_RATE_SECONDS[rate] * abs(lvl - v) / 127, float(lvl)))
    return np.interp(t, [p[0] for p in pts], [p[1] for p in pts], right=0.0)


RELEASE_TAIL_MAX_S = 0.3           # release_tail: a fade slower than this ends where it is by then
END_S = 0.05                       # ... and reaches 0 within this of its last point
TAIL_EXTRA_S = 0.06                # fit_rom_envelope: a tail lasts at most this past the one-segment release's


def _release_end(start: float, segs: list[tuple[int, int]]) -> float:
    """Seconds from note-off until (level, rate) segments from `start` reach 0."""
    t, v = 0.0, float(start)
    for lvl, rate in segs:
        t += dt.ENVELOPE_RATE_SECONDS[rate] * abs(lvl - v) / 127
        v = lvl
    return t


def release_tail(rc: np.ndarray, level_off: int, floor_db: float, fs: int = SR, max_s: float = RELEASE_TAIL_MAX_S
                 ) -> tuple[tuple[int, int], tuple[int, int], int]:
    """The three release segments (release1, release2, release3's rate) that follow the
    contour `rc` after note-off (linear, rc[0] at note-off sounding at `level_off`) down to
    `floor_db` below it, or for at most `max_s` (a slow fade, such as Marimba's ring, ends where it
    has got to by then, so voices free about as soon as before): the breakpoints' levels where the contour crosses two thresholds,
    chosen for the least mean dB error over the fade (floored 6 dB under `floor_db`).
    Trial `rom_release_tails` (docs/iigs-midisynth.md "Release tails")."""
    g = max(1, int(GRID * fs))
    c = rc[::g] / (float(rc[0]) or 1.0)
    db = 20 * np.log10(np.maximum(c, 1e-9))
    gone = np.nonzero(db < floor_db)[0]
    n = min(int(gone[0]) if len(gone) else len(c) - 1, int(max_s / GRID))
    floor_db = max(floor_db, float(db[n]))
    if n < 2:
        return (0, 31), (0, 31), 31
    t = np.arange(n + 20) * g / fs
    want = np.maximum(db[:n + 20] if len(db) >= n + 20 else np.pad(db, (0, n + 20 - len(db)), constant_values=-120),
                      floor_db - 6)
    cross = lambda d: int(np.argmax(db[:n + 1] < d)) if np.any(db[:n + 1] < d) else n
    best = None
    for d1 in range(-2, int(floor_db), -2):
        for d2 in range(d1 - 2, int(floor_db), -2):
            i1, i2 = cross(d1), cross(d2)
            l1, l2 = round(level_off * 10 ** (d1 / 20)), round(level_off * 10 ** (d2 / 20))
            if not (level_off > l1 > l2 >= 1) or not (0 < i1 < i2 < n):
                continue
            # the last segment passes the floor at t[n] (to 0 no later than END_S after it)
            last = (t[n] - t[i2]) * l2 / max(l2 - level_off * 10 ** (floor_db / 20), 1e-3)
            segs = [(l1, dt.segment_rate(level_off, l1, t[i1])),
                    (l2, dt.segment_rate(l1, l2, t[i2] - t[i1])),
                    (0, dt.segment_rate(l2, 0, min(last, t[n] + END_S - t[i2])))]
            if max(_release_end(level_off, segs), _release_end(127, segs)) > t[n] + 2 * END_S:
                continue                    # too long, from its level or from a note released at its peak
            got = 20 * np.log10(np.maximum(_ramp_curve(level_off, segs, t) / level_off, 1e-9))
            err = float(np.mean(np.abs(np.maximum(got, floor_db - 6) - want)))
            if best is None or err < best[0]:
                best = (err, segs)
    if best is None:
        return (0, max(MIN_RELEASE_RATE, dt.segment_rate(level_off, 0, t[n]))), (0, 31), 31
    (a, b, (_, c3)) = best[1]
    return a, b, c3


def fit_rom_envelope(curve: np.ndarray, hold: float, fs: int = SR, sustain_floor: int = 12,
                     audible: float = 0.1, min_release_rate: int = MIN_RELEASE_RATE,
                     velocity_gain: int = 4, release: tuple[np.ndarray, float] | None = None,
                     release_db: float | None = None) -> bytes:
    """A MIDI Synth EnvelopeRec for a linear loudness contour (curve at fs; note-off at `hold`):
    attack to within ATTACK_TOP of the peak, then the three decay segments whose breakpoints (on a 5 ms grid)
    follow the contour with the least squared error, ending at the sustain level. As
    mt32bank.fit_envelope: a sustain below `sustain_floor` makes the sound end (level 0) where
    it falls below `audible` of its peak, and the release is a single segment to 0 timed to the
    -20 dB point after note-off, no slower than `min_release_rate`. `release`: (contour, its
    note-off in s) to time the release on instead, for a sound already silent at `hold`.
    `release_db` (trial `rom_release_tails`): the release in three segments following the
    contour down to that many dB under its note-off level (release_tail), not one to 0, for a
    sound with a sustain level (a release starting under its breakpoints would rise to them), and
    lasting at most TAIL_EXTRA_S longer than the one segment would (a voice held for a quiet ring,
    such as Marimba's, costs other notes: MIDI Synth can't cut a release short)."""
    g = max(1, int(GRID * fs))
    off = int(hold * fs)
    top = float(np.max(curve[:off:g])) or 1.0       # the grid's own peak: a sharp one may fall between
    c = curve[:off:g] / top * 127
    # the attack ends where the contour first comes within ATTACK_TOP of its peak (a plateau
    # that creeps up later is left to the decay segments, which may rise)
    pk = int(np.argmax(c >= ATTACK_TOP * 127))
    t = lambda i: i * g / fs
    sus = float(c[-1])
    end = len(c) - 1
    if round(sus) < sustain_floor:
        quiet = np.nonzero(c[pk:] < audible * 127)[0]
        end = pk + int(quiet[0]) if len(quiet) else end
        c = c.copy()
        c[end:] = 0.0
        sus = 0.0
    else:
        # the sustain is reached where the contour stops moving (within 1 level of its end)
        moving = np.nonzero(np.abs(c[pk:] - sus) > 1.0)[0]
        end = pk + (int(moving[-1]) + 1 if len(moving) else 0)
        end = min(end, len(c) - 1)
    seg = c[pk:end + 1]
    m = len(seg)
    if m <= 3:
        bps = [pk, end, end, end]
    else:
        cost = _seg_cost(seg)
        # three segments pk = b0 <= b1 <= b2 <= b3 = end (a zero-length segment is allowed)
        diag = np.where(np.eye(m, dtype=bool), 0.0, cost)
        one = diag[0]                               # cost of reaching b1 with one segment
        two = np.min(one[:, None] + diag, axis=0)   # b2 with two
        arg2 = np.argmin(one[:, None] + diag, axis=0)
        last = two + diag[:, m - 1]
        b2 = int(np.argmin(last))
        b1 = int(arg2[b2])
        bps = [pk, pk + b1, pk + b2, pk + m - 1]
    lv = lambda i: int(round(float(c[min(i, len(c) - 1)])))
    l1, l2, ls = lv(bps[1]), lv(bps[2]), (0 if sus == 0 else lv(bps[3]))
    # release: the contour after note-off to -20 dB of its level at note-off
    rc, roff = (curve, off) if release is None else (release[0], int(release[1] * fs))
    at_off = float(rc[min(roff, len(rc) - 1)])
    level_off = max(int(round(127 * at_off / top)), 1)
    below = np.nonzero(rc[roff:] < 0.1 * at_off + 1e-12)[0]
    rel = (below[0] if len(below) else int(0.3 * fs)) / fs
    la = lv(pk)
    r1, r2, r3 = (0, max(min_release_rate, dt.segment_rate(level_off, 0, rel))), (0, 31), 31
    if release_db is not None and ls > 0:
        # the breakpoints are absolute levels: a note released early in its decay, below
        # them, would rise to them, so a fade of three segments only for a sound that holds,
        # from its sustain level (a decaying sound keeps the one segment)
        r1, r2, r3 = release_tail(rc[roff:], min(level_off, ls), release_db, fs,
                                  max_s=min(RELEASE_TAIL_MAX_S, rel + TAIL_EXTRA_S))
    return envelope(
        attack=(la, dt.segment_rate(0, la, t(pk))),
        decay1=(l1, dt.segment_rate(la, l1, t(bps[1] - pk))),
        decay2=(l2, dt.segment_rate(l1, l2, t(bps[2] - bps[1]))),
        sustain=ls,
        decay3_rate=dt.segment_rate(l2, ls, t(bps[3] - bps[2])),
        release1=r1, release2=r2, release3_rate=r3, velocity_gain=velocity_gain)


def rom_envelope(tb: bytes, mask: int, key: int, hold: float, pcm: np.ndarray | None,
                 velocity: int = 100, audible: float = 0.1, release_db: float | None = None) -> bytes:
    """The EnvelopeRec of a generator playing partials `mask` of timbre `tb` at `key`, from the
    ROM alone (part_curve, fit_rom_envelope; `audible` as there)."""
    curve = part_curve(tb, mask, key, hold, hold + 2.5, pcm, velocity)
    off = int(hold * SR)
    release = None
    if curve[off] < 0.1 * float(np.max(curve[:off])):
        # silent by note-off (a decaying sound): time the release on a note-off at its peak,
        # where the MT-32's release (time 5) still has something to end
        pk = int(np.argmax(curve[:off])) / SR
        release = (part_curve(tb, mask, key, pk, pk + 2.5, pcm, velocity), pk)
    return fit_rom_envelope(curve, hold, release=release, audible=audible, release_db=release_db)


# ---------------------------------------------------------------------------
# Comparison with Munt (docs/mt32-rom.md "TVA envelopes")

def _db(y: np.ndarray, top: float, floor: float) -> np.ndarray:
    return np.maximum(20 * np.log10(np.maximum(y / (top or 1.0), 1e-9)), floor)


def contour_error(a: np.ndarray, b: np.ndarray, n: int, floor: float, ta: float | None = None,
                  tb: float | None = None) -> float:
    """Mean |dB difference| of two loudness contours over their first n samples, each against
    its own peak (or `ta`/`tb`), floored at `floor` dB."""
    a, b = a[:n], b[:n]
    return float(np.mean(np.abs(_db(a, ta or float(np.max(a)), floor) - _db(b, tb or float(np.max(b)), floor))))


def features(c: np.ndarray, hold: float, fs: int) -> dict[str, float]:
    """A contour's attack (s to 90% of its held peak), level 0-127 of that peak 0.3 s later and
    at note-off, and release (s from note-off to below 1/127 of the peak, i.e. -42 dB)."""
    off = int(hold * fs)
    top = float(np.max(c[:off])) or 1.0
    lv = c / top * 127
    att = int(np.argmax(lv[:off] >= 0.9 * 127))
    gone = np.nonzero(lv[off:] < 1.0)[0]
    return {"attack": att / fs, "l300": float(lv[min(att + int(0.3 * fs), off - 1)]),
            "sustain": float(lv[off - int(0.02 * fs)]), "release": (gone[0] / fs) if len(gone) else (len(c) - off) / fs}


def main(argv: list[str] | None = None) -> int:
    """Compare ROM-derived contours and envelopes with Munt's renders, part by part (as msbank's
    `pairs` design splits each timbre), for a game's sounds."""
    from . import games, msbank, mt32, sounds
    from .audio import onset, rms_envelope
    from .midisynth_render import envelope_curve
    from .mt32bank import fit_envelope
    from .munt import render
    ap = argparse.ArgumentParser(description=main.__doc__)
    games.add_argument(ap)
    ap.add_argument("--roms", type=Path, default=Path("original files/mt-32 roms"))
    ap.add_argument("--smf2wav", type=Path, default=Path("vendor/munt/bin/mt32emu-smf2wav"))
    ap.add_argument("--cache", type=Path, default=Path("build/cache/mt32samples"))
    ap.add_argument("--hold", type=float, default=2.0)
    ap.add_argument("--programs", type=int, nargs="*", help="MT-32 programs (default the game's mt32sounds.toml)")
    args = ap.parse_args(argv)
    ctrl = mt32rom.read_control(args.roms / "MT32_Control.ROM")
    pcm = mt32rom.read_pcm(args.roms / "mt32_pcm.rom")
    use_rom(ctrl)
    spec = sounds.load(games.load(args.game).config("mt32sounds.toml"))
    keys = {p: m["key"] for m in spec.get("melodic", []) for p in m.get("covers", [m["program"]])}
    progs = args.programs or sorted(p for p in keys if p < 128)
    hold, seconds = args.hold, args.hold + 2.5
    n, cmp_n = int(seconds * SR), int((hold + 1.0) * SR)
    print("contour: ROM model vs Munt, mean |dB|, floored at -30 dB; envelope: MIDI Synth envelope vs Munt,")
    print("floored at -20 dB (rom = fitted to the ROM model, fit = fitted to the render, mt32bank)")
    print(f"{'sound':<12}{'part':>5} key | contour | env rom  fit | attack s munt/rom/fit | +0.3 s munt/rom/fit | "
          f"sustain munt/rom/fit | release s munt/rom/fit")
    rows = []
    for p in progs:
        key = keys.get(p, 60)
        tb = ctrl.timbre_bytes(p)
        for mask in msbank.parts_of(mt32rom.Timbre.unpack(tb)):
            x = render(args.smf2wav, args.roms, args.cache, program=0, key=key, hold=hold,
                       timbre=mt32rom.with_partials(tb, mask))
            x = np.pad(x, (0, n))
            a = onset(x)
            env = rms_envelope(x)
            munt = env[a:a + n]
            rom = part_curve(tb, mask, key, hold, seconds, pcm)
            e_rom, e_fit = rom_envelope(tb, mask, key, hold, pcm), fit_envelope(env, a, a + int(hold * SR))
            top = float(np.max(munt[:int(hold * SR)]))
            curves = [envelope_curve(e, hold, seconds, SR) for e in (e_rom, e_fit)]
            row = (contour_error(rom, munt, cmp_n, -30.0),
                   *(contour_error(c, munt, cmp_n, -20.0, 127.0, top) for c in curves))
            f = [features(c, hold, SR) for c in (munt, *curves)]
            rows.append((p, mask, row, f))
            col = lambda k, fmt: "/".join(format(d[k], fmt) for d in f)
            print(f"{mt32.MT32_PRESET_NAMES[p]:<12}{mask:>5b} {key:3d} | {row[0]:5.1f}   | {row[1]:5.1f} {row[2]:5.1f} | "
                  f"{col('attack', '.3f'):<21} | {col('l300', '3.0f'):<19} | {col('sustain', '3.0f'):<20} | {col('release', '.2f')}")
    r = np.array([x[2] for x in rows])
    print(f"mean over {len(rows)} parts: contour {r[:, 0].mean():.1f} dB, envelope rom {r[:, 1].mean():.1f} dB, "
          f"fit {r[:, 2].mean():.1f} dB; rom closer in {int(np.sum(r[:, 1] < r[:, 2]))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
