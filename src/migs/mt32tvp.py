# SPDX-License-Identifier: GPL-3.0-or-later
"""The MT-32's pitch (TVP): a partial's base pitch, pitch envelope and pitch LFO, per sample.

Munt's TVP.cpp (vendor/munt/src/mt32emu/src, munt_2_8_3) ported integer for integer, as
mt32tva.py ports TVA.cpp:
- `calcBasePitch`: the key (times the pitch keyfollow), coarse and fine, the patch's key shift
  and fine tune, and the PCM wave's own pitch word (or 37133 / 33037 for a square / saw synth
  wave). 4096 units an octave; 20480 plays a PCM wave at one ROM sample per output sample.
- `calcVeloMult`, `calcTargetPitchOffsetWithoutLFO`: an envelope level's pitch offset,
  (level - 50) * velocity multiplier >> (16 - depth).
- `reset`, `nextPhase`, `setupPitchChange`, `targetPitchOffsetReached`, `process`,
  `startDecay`, `updatePitch`: the envelope's phases (levels 0-3, then the LFO swinging about
  level 3 until note-off, then the end level), each change a linear ramp in "big ticks" of the
  MCU timer.
- `nextPitch`: the MCU's software timer. It fires about every 8 samples (4 kHz), jittered by
  C `rand() & 3` samples; time advances 500 kHz / 32 kHz * the samples since the last firing.

Munt's jitter comes from the C library's rand(), unseeded, so a Munt render that plays one
partial draws rand()'s default sequence. `GlibcRand` reproduces glibc's (the Munt binary this
project builds on Linux); a macOS build of Munt draws another sequence, which moves each pitch
update by up to 3 samples (unmeasured; it matters only to the sample-exact check, la32pcm).

Quirks are those of the old MT-32 control ROMs (1.0x and BlueRidge: Synth.cpp OLD_MT32_*):
16-bit base pitch and pitch-envelope overflow, the key shift applied in the pitch. Master tune
is 0 after a reset (Synth.cpp resetMasterTunePitchDelta), as in every render here.
"""

from __future__ import annotations

from dataclasses import dataclass

SR = 32000
LOWER_DURATION_TO_DIVISOR = (34078, 37162, 40526, 44194, 48194, 52556, 57312, 62499)
PITCH_KEYFOLLOW_MULT = (-8192, -4096, -2048, 0, 1024, 2048, 3072, 4096, 5120, 6144, 7168, 8192, 10240, 12288,
                        16384, 8198, 8226)
NOMINAL_PROCESS_TIMER_PERIOD_SAMPLES = SR // 4000                  # 8
PROCESS_TIMER_TICKS_PER_SAMPLE_X16 = (500000 << 4) // SR           # 250: MT-32 / CM-32L (1st, 2nd gen)
MAX_PITCH = 59392


def _s16(v: int) -> int:
    """C's conversion to Bit16s (wraps)."""
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def _s32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v & 0x80000000 else v


class GlibcRand:
    """glibc's rand() from its default seed (1): the TYPE_3 additive feedback generator
    (random_r.c): r[i] = r[i-3] + r[i-31], output r >> 1, after 310 discarded values."""

    def __init__(self, seed: int = 1):
        r = [0] * 34
        r[0] = seed
        for i in range(1, 31):
            hi, lo = divmod(r[i - 1], 127773)
            word = 16807 * lo - 2836 * hi
            r[i] = word + 2147483647 if word < 0 else word
        for i in range(31, 34):
            r[i] = r[i - 31]
        self._r = r
        for _ in range(310):
            self._next()

    def _next(self) -> int:
        r = self._r
        v = (r[-3] + r[-31]) & 0xFFFFFFFF
        r.append(v)
        if len(r) > 64:
            del r[:-34]
        return v >> 1

    def __call__(self) -> int:
        return self._next()


def key_to_pitch(key: int) -> int:
    """(key - 60) * 4096 / 12, rounded half to even (Munt's keyToPitchTable)."""
    return round((key - 60) * 4096 / 12)


def _coarse_to_pitch(coarse: int) -> int:
    return int((coarse - 36) * 4096 / 12)          # C++ division truncates toward zero


def _fine_to_pitch(fine: int) -> int:
    return int((fine - 50) * 4096 / 1200)


@dataclass(frozen=True)
class TvpParams:
    """A partial's pitch parameters (Structures.h PartialParam wg, pitchEnv, pitchLFO: bytes 0-22)."""
    coarse: int
    fine: int
    keyfollow: int
    bender: int
    waveform: int
    depth: int
    velo_sens: int
    time_keyfollow: int
    time: tuple[int, ...]          # 4
    level: tuple[int, ...]         # 5: [3] sustain, [4] end
    lfo_rate: int
    lfo_depth: int
    lfo_mod_sens: int

    @classmethod
    def unpack(cls, r: bytes) -> TvpParams:
        return cls(r[0], r[1], r[2], r[3], r[4], r[8], r[9], r[10], tuple(r[11:15]), tuple(r[15:20]),
                   r[20], r[21], r[22])


def base_pitch(p: TvpParams, key: int, pcm_pitch: int | None, key_shift: int = 24, fine_tune: int = 50,
               quirk_key_shift: bool = True, quirk_overflow: bool = True) -> int:
    """TVP.cpp calcBasePitch. `pcm_pitch`: the PCM wave's pitch word (None for a synth wave);
    `key_shift`, `fine_tune`: the patch's (24 and 50 are none)."""
    bp = key_to_pitch(key)
    bp = (bp * PITCH_KEYFOLLOW_MULT[p.keyfollow]) >> 13
    bp += _coarse_to_pitch(p.coarse) + _fine_to_pitch(p.fine)
    if quirk_key_shift:
        bp += _coarse_to_pitch(key_shift + 12)
    bp += _fine_to_pitch(fine_tune)
    if pcm_pitch is not None:
        bp += pcm_pitch
    else:
        bp += 37133 if (p.waveform & 1) == 0 else 33037
    if quirk_overflow:
        return bp & 0xFFFF
    return max(0, min(bp, MAX_PITCH))


def velo_mult(sens: int, velocity: int) -> int:
    """TVP.cpp calcVeloMult (unsigned arithmetic, as in C)."""
    if sens == 0:
        return 21845
    rv = (127 - velocity) & 0xFFFFFFFF
    if sens > 3:
        srv = ((rv << 8) & 0xFFFFFFFF) >> ((3 - sens) & 0x1F)
    else:
        srv = (rv << (5 + sens)) & 0xFFFFFFFF
    return (((32768 - srv) & 0xFFFFFFFF) * 21845 & 0xFFFFFFFF) >> 15


def target_offset(p: TvpParams, level_index: int, velocity: int) -> int:
    """TVP.cpp calcTargetPitchOffsetWithoutLFO."""
    vm = _s32(velo_mult(p.velo_sens, velocity))
    return ((p.level[level_index] - 50) * vm) >> (16 - p.depth)


def _normalise(v: int) -> tuple[int, int]:
    """(val shifted left until bit 31 is set, the shifts), at most 31."""
    n = 0
    while n < 31 and not v & 0x80000000:
        v = (v << 1) & 0xFFFFFFFF
        n += 1
    return v, n


class Tvp:
    """One partial's TVP, sample by sample: `next_pitch()` once per output sample (as
    Partial::generateNextSample calls TVP::nextPitch), `start_decay()` at note-off."""

    def __init__(self, p: TvpParams, key: int, velocity: int, pcm_pitch: int | None,
                 unaffected_by_master_tune: bool = False, master_tune_delta: int = 0, pitch_bend: int = 0,
                 modulation: int = 0, rand=None, key_shift: int = 24, fine_tune: int = 50,
                 quirk_key_shift: bool = True, quirk_overflow: bool = True, quirk_env_overflow: bool = True):
        self.p, self.velocity = p, velocity
        self.rand = rand or GlibcRand()
        self.master_tune = 0 if unaffected_by_master_tune else master_tune_delta
        self.bend, self.modulation, self.quirk_env_overflow = pitch_bend, modulation, quirk_env_overflow
        # reset()
        self.time_elapsed = 0
        self.process_timer_increment = 0
        self.base = base_pitch(p, key, pcm_pitch, key_shift, fine_tune, quirk_key_shift, quirk_overflow)
        self.current = target_offset(p, 0, velocity)
        self.target = self.current
        self.phase = 0
        if p.time_keyfollow:
            tks = (key - 60) >> (5 - p.time_keyfollow)
            self.tks = ((tks + 128) & 0xFF) - 128           # Bit8s
        else:
            self.tks = 0
        self.lfo = 0
        self.counter = 0
        self.pitch = self.base
        self.change_per_big_tick = 0
        self.reached_big_tick = 0
        self.shifts = 0
        self.sample = 0                 # samples generated so far
        self.updates: list[int] = []    # the samples whose pitch update called TVA::recalcSustain

    def _update_pitch(self) -> None:
        np_ = _s32(self.base + self.current)
        np_ += self.master_tune
        if self.p.bender & 1:
            np_ += self.bend
        if self.quirk_env_overflow:
            np_ &= 0xFFFF
        elif np_ < 0:
            np_ = 0
        if np_ > MAX_PITCH:
            np_ = MAX_PITCH
        self.pitch = np_ & 0xFFFF
        self.updates.append(self.sample)      # updatePitch pings the TVA (recalcSustain)

    def _target_reached(self) -> None:
        self.current = self.target + self.lfo
        if self.phase in (3, 4):
            new = (self.modulation * self.p.lfo_mod_sens) >> 7
            new = (new + self.p.lfo_depth) << 1
            if self.change_per_big_tick > 0:
                new = -new
            self.lfo = _s16(new)
            self._setup_change(self.target + self.lfo, (101 - self.p.lfo_rate) & 0xFF)
            self._update_pitch()
        elif self.phase == 6:
            self._update_pitch()
        else:
            self._next_phase()

    def _next_phase(self) -> None:
        self.phase += 1
        env = 4 if self.phase == 6 else self.phase
        self.target = target_offset(self.p, env, self.velocity)
        dur = self.p.time[env - 1] - self.tks
        if dur > 0:
            self._setup_change(self.target, dur & 0xFF)
            self._update_pitch()
        else:
            self._target_reached()

    def _setup_change(self, target: int, duration: int) -> None:
        negative = target < self.current
        delta = target - self.current
        if delta > 32767 or delta < -32768:
            delta = 32767
        if negative:
            delta = -delta
        absd = ((delta & 0xFFFF) << 16) & 0xFFFFFFFF
        absd, norm = _normalise(absd)
        absd >>= 1
        duration = (duration - 1) & 0xFF
        upper = duration >> 3
        self.shifts = norm + upper + 2
        divisor = LOWER_DURATION_TO_DIVISOR[duration & 7]
        per = _s16(((absd & 0xFFFF0000) // divisor) >> 1)
        if negative:
            per = _s16(-per)
        self.change_per_big_tick = per
        current_big_tick = self.time_elapsed >> 8
        dur_big = min(divisor >> (12 - upper), 32767)
        self.reached_big_tick = (current_big_tick + dur_big) & 0xFFFF

    def start_decay(self) -> None:
        self.phase = 5
        self.lfo = 0
        self.reached_big_tick = (self.time_elapsed >> 8) & 0xFFFF

    def _process(self) -> None:
        if self.phase == 0:
            self._target_reached()
            return
        if self.phase == 5:
            self._next_phase()
            return
        if self.phase > 7:
            self._update_pitch()
            return
        remaining = _s16((self.time_elapsed >> 8) - self.reached_big_tick)
        if remaining >= 0:
            self._target_reached()
            return
        rs = self.shifts
        if rs > 13:
            rs -= 13
            remaining = remaining >> (rs & 0x1F)
            rs = 13
        res = (remaining * self.change_per_big_tick) >> (rs & 0x1F)
        res += self.target + self.lfo
        self.current = res
        self._update_pitch()

    def next_pitch(self) -> int:
        if self.counter == 0:
            self.time_elapsed = (self.time_elapsed + self.process_timer_increment) & 0x00FFFFFF
            self.counter = NOMINAL_PROCESS_TIMER_PERIOD_SAMPLES + (self.rand() & 3)
            self.process_timer_increment = (PROCESS_TIMER_TICKS_PER_SAMPLE_X16 * self.counter) >> 4
            self._process()
        self.counter -= 1
        self.sample += 1
        return self.pitch


def pitch_curve(p: TvpParams, key: int, velocity: int, pcm_pitch: int | None, n: int, off: int | None = None,
                **kw) -> tuple[list[int], list[int]]:
    """(the pitch at each of n samples of a note released at sample `off` (None: held), the
    samples at which the pitch was updated: TVA::recalcSustain runs then)."""
    t = Tvp(p, key, velocity, pcm_pitch, **kw)
    out = []
    for i in range(n):
        if i == off:
            t.start_decay()
        out.append(t.next_pitch())
    return out, t.updates
