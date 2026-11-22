# SPDX-License-Identifier: GPL-3.0-or-later
"""MIDI Synth instruments sampled from Munt's *stereo* render (`stereo_render = true`, msbank
`--stereo-render`; trial profile `pairs-stereo-render`).

The MT-32 sends every partial to both channels, `panpot/14` left and the rest right (Munt
`Partial.cpp`), so a sound near the centre sits near the centre and its detuned partials beat
in each channel. A MIDI Synth voice has two generators and a wavelist one Stereo field (one
side: msstereo.py), so the `pairs` design (generator 1 = partial pair 1-2, generator 2 = pair
3-4) can only split the pairs across the sides (the beating is lost: separate channels don't
sum) or put both on one side. Here instead generator 1 carries the LEFT channel of the whole
timbre and generator 2 the RIGHT, each with its own attack, loop, envelope (fitted to its
channel's loudness) and volume (its channel's share), so level and pan match the MT-32 and the
beating is baked into the samples. It lasts as long as the loop does, so a sound whose sustain
swings (`BEAT_MIN_DB`) gets a long loop holding whole cycles of its movement where the song's
DOC RAM allows (`plan_loops`); the rest keep the one-cycle loop of the `single` design.

Measured (2026-11-21, docs/iigs-midisynth.md "Stereo from Munt's render"): Munt's LA32 output
is one signal at two levels, L/R = panpot/(14 - panpot) with a residual of -58 dB (16-bit
quantisation), for every structure but the mix-3 ones (8 and 9: their two partials take
different pans). The WAV smf2wav writes adds the reverb's output, which even at reverb level 0
leaks at about -26 dB, decorrelated between the channels (-23 dB residual). So when the
channels agree within `PROPORTIONAL_DB` both generators play one set of waves (sampled from
the channels' mean, as every other render is) at their channels' volumes, which halves the DOC
RAM; otherwise each channel gets its own waves.

Hard-panned sounds (left share 0 or 1) and drum kits keep msstereo's placement. Each voice
still plays its two generators (four oscillators), so the IIgs does the same work per note.
"""

from __future__ import annotations

import collections
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import fftconvolve, resample

from . import midisynth_tuning as dt
from . import mt32rom
from .audio import one_cycle, onset, refine_period, rising_zero, rms, rms_envelope, smooth
from .docram import DOC_RATE, PAGE, Wave, fits, to_doc
from .docsim import key_hz
from .midisynth import ENVELOPE_SIZE, WAVELIST_SIZE, Instrument, wavelist
from .msstereo import LEFT, RIGHT, cc10_left
from .mt32 import RHYTHM_CHANNEL
from .mt32bank import LOOP_BYTES, OSC_SWAP, _volume, fit_envelope
from .munt import SR
from .ntpsong import program_of

PROPORTIONAL_DB = -15.0     # channels' residual (L - gR) under this: one sound at two levels
BEAT_MIN_DB = 2.0           # sustain level swing (p95 - p5) from which a long loop pays (docsim2.MOVE_MIN_DB)
LONG_HOLD = 6.0             # s: the render a long loop is cut from
LOOP_FROM = (0.45, 0.9)     # s after the onset: where a long loop may start
LOOP_SPAN = (0.25, 2.5)     # s: how long it may be
SEAM_MIN = 0.95             # the audio around the loop's end must match its start this well (correlation)
SEAM_LEVEL_POWER = 0.25     # the seam score: correlation x (level ratio of the windows) ** this (1 dB: x 0.97)
SEAM_SLACK = 0.003          # of the spans this close to the best seam, the shortest
LOOP_RATES = (8000, DOC_RATE)   # a long loop's sample rate
LOOP_SIZES = tuple(1 << n for n in range(15, 10, -1))   # 32 KB .. 2 KB, largest first
XFADE_S = 0.04              # a long loop's seam crossfade


def swing_db(x: np.ndarray, a: int, t0: float, t1: float) -> float:
    """The level swing of `x` (onset at sample `a`) between `t0` and `t1` s after it: p95 - p5 of
    its 10 ms loudness in dB, a straight-line drift taken out (a decay isn't movement)."""
    env = rms_envelope(x, 0.01)[a + int(t0 * SR):a + int(t1 * SR):80]
    if len(env) < 8 or not env.max() > 0:
        return 0.0
    e = 20 * np.log10(np.maximum(env, 1e-6 * env.max()))
    i = np.arange(len(e))
    e = e - np.polyval(np.polyfit(i, e, 1), i)
    return float(np.percentile(e, 95) - np.percentile(e, 5))


def proportional(left: np.ndarray, right: np.ndarray) -> tuple[float, float]:
    """(residual dB, gain): how far `left` is from `gain` x `right`."""
    rr = float(np.dot(right, right))
    if rr == 0 or not np.any(left):
        return (0.0, 0.0) if rr or np.any(left) else (-200.0, 1.0)
    g = float(np.dot(left, right)) / rr
    res = rms(left - g * right) / (rms(left) or 1.0)
    return 20 * float(np.log10(max(res, 1e-10))), g


@dataclass(frozen=True)
class Seam:
    """A long loop's source span: from `start` (sample) for `length` samples (fractional), the
    audio after it matching the audio at its start with correlation `corr`."""
    start: int
    length: float
    corr: float


def find_seam(x: np.ndarray, a: int, f0: float) -> Seam | None:
    """Where a long loop of `x` (onset `a`) comes round: for a few starts in LOOP_FROM, the
    span in LOOP_SPAN after which the audio (8 periods either side) best matches its start
    (correlation times the windows' level ratio);
    of the spans within SEAM_SLACK of the best, the shortest (the fewest movement cycles).
    The starts are tried nearest the sustain's median level first, so the handover from the
    attack is level. None if no seam reaches SEAM_MIN."""
    period = SR / f0
    w = int(8 * period)
    env = rms_envelope(x, 0.02)
    lo_s, hi_s = int(LOOP_SPAN[0] * SR), int(LOOP_SPAN[1] * SR)
    starts = range(a + int(LOOP_FROM[0] * SR), a + int(LOOP_FROM[1] * SR), int(0.02 * SR))
    med = float(np.median(env[a + int(LOOP_FROM[0] * SR):a + int((LOOP_FROM[1] + LOOP_SPAN[1]) * SR)]))
    best = None
    for s0 in sorted(starts, key=lambda s: abs(np.log(max(env[s], 1e-9) / max(med, 1e-9))))[:8]:
        s0 = rising_zero(x, s0, int(period) + 2)
        if s0 - w < 0 or s0 + hi_s + w + 1 > len(x):
            continue
        ref = x[s0 - w:s0 + w]
        seg = x[s0 - w + lo_s:s0 + hi_s + w]
        num = fftconvolve(seg, ref[::-1], mode="valid")
        en = np.sqrt(np.maximum(fftconvolve(seg ** 2, np.ones(2 * w), mode="valid"), 1e-18))
        na = float(np.linalg.norm(ref)) or 1.0
        # correlation alone ignores level, and half a beat round a two-partial sound has the
        # same shape at another level: weighted by the windows' level ratio
        c = num / (na * en) * (np.minimum(na, en) / np.maximum(na, en)) ** SEAM_LEVEL_POWER
        peaks = [j for j in range(1, len(c) - 1) if c[j] >= c[j - 1] and c[j] > c[j + 1]]
        if not peaks:
            continue
        top = max(c[j] for j in peaks)
        j = min(j for j in peaks if c[j] >= top - SEAM_SLACK)
        den = c[j - 1] - 2 * c[j] + c[j + 1]
        frac = 0.5 * (c[j - 1] - c[j + 1]) / den if den else 0.0
        cand = Seam(s0, lo_s + j + frac, float(c[j]))
        if best is None or cand.corr > best.corr + SEAM_SLACK:
            best = cand
        if best.corr >= SEAM_MIN + 0.03:
            break
    return best if best and best.corr >= SEAM_MIN else None


def long_loop(x: np.ndarray, seam: Seam, out: int) -> np.ndarray:
    """`out` points holding the seam's span as recorded (its beating and vibrato kept), its last
    XFADE_S faded into the audio just before its start so the end flows into the start."""
    m = out * 4
    step = seam.length / m
    pos = lambda p: np.interp(p, np.arange(len(x)), x)
    body = pos(seam.start + np.arange(m) * step)
    nx = max(2, min(m // 4, int(XFADE_S * SR / step)))
    pre = pos(seam.start - (nx - np.arange(nx)) * step)
    w = np.linspace(0, 1, nx + 2)[1:-1]
    body[-nx:] = body[-nx:] * (1 - w) + pre * w
    return resample(body, out)


def min_loop_rate(key: int) -> float:
    """The lowest rate a sample-mode wave can play at `key`: its tuning's octave 0 (t = -4,
    midisynth_tuning), or LOOP_RATES[0] if higher."""
    return max(LOOP_RATES[0], dt.bytes_per_second(key, -4.0, 3) * 1.002)


def loop_sizes(seam: Seam, key: int) -> list[int]:
    """The wave sizes a seam's span can fill at rates MIDI Synth plays at `key` (and within
    LOOP_RATES), largest first."""
    secs = seam.length / SR
    return [n for n in LOOP_SIZES if min_loop_rate(key) <= n / secs <= LOOP_RATES[1]]


@dataclass
class Side:
    """One wave set: an attack and a loop (one cycle, or `seam` long at `loop_bytes`)."""
    name: str
    x: np.ndarray = field(repr=False)          # the render it is cut from
    a: int                                     # its onset
    f0: float
    attack_bytes: int
    swing: float                               # its sustain's level swing (dB)
    long_x: np.ndarray | None = field(default=None, repr=False)
    seam: Seam | None = None
    loop_bytes: int = LOOP_BYTES               # LOOP_BYTES: one cycle
    attack: Wave | None = None
    loop: Wave | None = None
    rate: float = 0.0                          # the attack's
    loop_rate: float = 0.0                     # a long loop's (bytes/s); 0 for one cycle
    loop_cycles: float = 1.0                   # one cycle: nominal cycles it holds

    @property
    def is_long(self) -> bool:
        return self.loop_bytes > LOOP_BYTES

    def make(self, key: int) -> None:
        """The attack and loop waves (sample_melodic's attack; its loop, or a long one)."""
        x, a, f0, nbytes = self.x, self.a, self.f0, self.attack_bytes
        env = rms_envelope(x)
        rate = min(dt.DOC_RATE, max(nbytes / 0.12, 20 * f0))
        end = rising_zero(x, a + int(nbytes / rate * SR), int(SR / f0) + 2)
        off_peak = float(np.max(env[a:])) or 1.0
        attack = resample(x[a:end] / np.maximum(env[a:end], 0.1 * off_peak), nbytes)
        attack_rms = rms(attack[-nbytes // 4:]) or 1.0
        if self.is_long:
            loop = long_loop(self.long_x, self.seam, self.loop_bytes)
            self.loop_rate = self.loop_bytes * SR / self.seam.length
        else:
            loop_at = rising_zero(x, max(end, a + int(0.3 * SR)), int(SR / f0) + 2)
            period = refine_period(x, loop_at, f0)
            loop = one_cycle(x, loop_at, period, out=LOOP_BYTES)
            self.loop_cycles = key_hz(key) * period / SR
        loop = loop * attack_rms / (rms(loop) or 1.0)
        peak = max(float(np.max(np.abs(attack))), float(np.max(np.abs(loop))))
        self.attack = Wave(f"{self.name} A", to_doc(attack, peak))
        self.loop = Wave(f"~{self.name} L", to_doc(loop, peak))
        self.rate = nbytes / ((end - a) / SR)

    def tunings(self, key: int) -> tuple[tuple, tuple]:
        ta = dt.encode(dt.tuning_for(self.rate, key, self.attack.size_code))
        if self.is_long:
            tl = dt.encode(dt.tuning_for(self.loop_rate, key, self.loop.size_code))
        else:
            tl = dt.encode(dt.single_cycle_tuning(self.loop_cycles))
        return ta, tl


@dataclass
class StereoSound:
    """A slot sampled from the stereo render: one shared wave set or one per channel, and each
    generator's (left, right) envelope and share of the level."""
    spec: dict
    cc10: int
    sides: list[Side]                          # [shared] or [left, right]
    envs: tuple[bytes, bytes]
    shares: tuple[float, float]                # each channel's loudness / their sum
    loudness: float                            # of the channels' mean (the scale every render uses)
    residual_db: float

    @property
    def waves(self) -> list[Wave]:
        return [w for s in self.sides for w in (s.attack, s.loop)]

    def instrument(self, pages: dict[str, int], loudest: float) -> Instrument:
        v = _volume(self.loudness, loudest)
        key = self.spec["key"]
        gens = []
        for g, stereo in enumerate((LEFT, RIGHT)):
            s = self.sides[min(g, len(self.sides) - 1)]
            vol = max(1, round(v * self.shares[g]))
            ta, tl = s.tunings(key)
            gens.append((self.envs[g], [wavelist(127, OSC_SWAP, (pages[s.attack.name], s.attack.size_code, vol, *ta),
                                                 (pages[s.loop.name], s.loop.size_code, vol, *tl), stereo=stereo)]))
        return Instrument.build(self.spec["name"], gens[0], gens[1])


def _contour(x: np.ndarray, a: int, off: int, span: float | None) -> np.ndarray:
    """The loudness contour an envelope is fitted to: with a long loop (`span` samples), the
    sustain is averaged over one loop, so the envelope holds the slow contour and the samples
    the movement."""
    env = rms_envelope(x)
    if span and off - a > 2:
        n = max(1, min(int(span), off - a))
        sm = smooth(env[a:off], n)
        h = n // 2
        if len(sm) > n:                 # near note-off the window would shrink to a beat's slice
            sm[len(sm) - h:] = sm[len(sm) - h - 1]
        # the raw contour up to where it first reaches the averaged level (the attack), the
        # average after: else the envelope's peak is any beat's crest, often near note-off
        r = int(np.argmax(env[a:off] >= sm)) if np.any(env[a:off] >= sm) else 0
        env = env.copy()
        env[a + r:off] = sm[r:]
    return env


def split_channels(ctrl: mt32rom.ControlRom, program: int) -> bool | None:
    """Do the channels differ (not one sound at two levels)? Only a mix-3 partial structure
    (8 or 9) pans its two partials apart (Munt Partial::startPartial); None for a timbre the
    control ROM doesn't hold (then the render decides: `sample`)."""
    if not 0 <= program < 128:
        return None
    t = mt32rom.Timbre.unpack(ctrl.timbre_bytes(program))
    return any(mt32rom.PARTIAL_MIX[st - 1] == 3 for st, _ in t.pairs())


def sample(m: dict, cc10: int, render_note, hold: float, split: bool | None = None,
           long_loops: bool = True) -> StereoSound:
    """Slot `m` from its stereo render at CC10 `cc10` (`render_note(program, key, hold, pan,
    stereo=True)` -> (n, 2)), its long loops' seams found but their sizes not yet chosen.
    `split`: the channels get waves of their own (split_channels); None: when their residual
    is over PROPORTIONAL_DB. `long_loops` False: one-cycle loops only (msdetuned's profile)."""
    x2 = render_note(program=m["program"], key=m["key"], hold=hold, pan=cc10, stereo=True)
    left, right = x2[:, 0], x2[:, 1]
    mono = x2.mean(axis=1)
    a = onset(mono)
    off = a + int(hold * SR)
    sus = slice(a + int(0.3 * SR), off)
    res, _ = proportional(left[sus], right[sus])
    nbytes = m.get("attack_bytes", 2048)
    f0 = key_hz(m["key"])
    shared = res <= PROPORTIONAL_DB if split is None else not split
    sources = [("", mono, 2)] if shared else [(" L", left, 0), (" R", right, 1)]
    long_x2 = None
    sides = []
    for tag, x, ch in sources:
        sw = swing_db(x, a, 0.5, hold - 0.05)
        side = Side(f"{m['name'][:12]}{tag}", x, a, f0, nbytes, sw)
        if sw >= BEAT_MIN_DB and long_loops:
            if long_x2 is None:
                long_x2 = render_note(program=m["program"], key=m["key"], hold=LONG_HOLD, pan=cc10, stereo=True)
            lx = long_x2.mean(axis=1) if ch == 2 else long_x2[:, ch]
            side.long_x = lx
            side.seam = find_seam(lx, onset(long_x2.mean(axis=1)), f0)
        sides.append(side)
    # each generator's envelope from its channel's contour; with shared waves the channels are
    # one sound (their difference is the reverb's leak), so both from their mean
    chans = (mono, mono) if shared else (left, right)
    envs = tuple(fit_envelope(_contour(c, a, off, sides[min(i, len(sides) - 1)].seam and
                                       sides[min(i, len(sides) - 1)].seam.length), a, off)
                 for i, c in enumerate(chans))
    loud = [float(np.max(rms_envelope(c)[a:off])) for c in (left, right)]
    total = sum(loud) or 1.0
    return StereoSound(m, cc10, sides, envs, (loud[0] / total, loud[1] / total),
                       float(np.max(rms_envelope(mono)[a:off])), res)


def plan_loops(sounds: list[StereoSound], other_bytes: list[int], first: int, last: int) -> None:
    """Choose each long loop's size: the largest its seam allows (LOOP_RATES), halved, the
    largest loop first (the one whose sustain swings least among equals), until the song's
    waves fit DOC pages [first, last]; a loop that can't shrink further falls back to one
    cycle. Sets each Side's loop_bytes (the waves are made afterwards)."""
    sides = [(s, snd.spec["key"]) for snd in sounds for s in snd.sides]
    for s, key in sides:
        s.loop_bytes = (loop_sizes(s.seam, key) or [LOOP_BYTES])[0] if s.seam else LOOP_BYTES

    def sizes() -> list[int]:
        return other_bytes + [b for s, _ in sides for b in (s.attack_bytes, s.loop_bytes)]

    while not fits(sizes(), last, first):
        longs = [(s, key) for s, key in sides if s.is_long]
        if not longs:
            return
        s, key = max(longs, key=lambda sk: (sk[0].loop_bytes, -sk[0].swing))
        smaller = [n for n in loop_sizes(s.seam, key) if n < s.loop_bytes]
        s.loop_bytes = smaller[0] if smaller else LOOP_BYTES


def build_slots(entries: list[dict], pans: dict[int, int], ctrl: mt32rom.ControlRom, render_note, hold: float,
                other_bytes: list[int], first: int, last: int, log=print, long_loops: bool = True) -> dict[int, StereoSound]:
    """slot -> StereoSound for the `entries` (spec melodic entries) at their CC10 `pans`
    (slot -> CC10), long loops (unless not `long_loops`) sized to fit beside `other_bytes` in
    DOC pages [first, last]."""
    sounds = {m["slot"]: sample(m, pans[m["slot"]], render_note, hold, split_channels(ctrl, m["program"]), long_loops)
              for m in entries}
    plan_loops(list(sounds.values()), other_bytes, first, last)
    for slot, snd in sounds.items():
        for s in snd.sides:
            s.make(snd.spec["key"])
        loops = ", ".join(
            (f"{s.loop_bytes} B loop of {s.seam.length / SR:.3f} s @ {s.loop_rate:.0f} Hz (seam {s.seam.corr:.3f})"
             if s.is_long else "one-cycle loop" + (f" (seam {s.seam.corr:.3f}: no room)" if s.seam else
                                                    " (no seam)" if s.swing >= BEAT_MIN_DB and long_loops else ""))
            + f", swing {s.swing:.1f} dB" for s in snd.sides)
        log(f"    slot {slot:2d} {snd.spec['name']:<12} key {snd.spec['key']}: stereo render CC10 {snd.cc10} (left {snd.shares[0]:.2f}), "
            f"{'shared waves' if len(snd.sides) == 1 else 'waves per channel'} (L-gR {snd.residual_db:.0f} dB): {loops}")
    return sounds


def slot_pans(spec: dict, notes: list, chan_prog: dict, pans: dict[int, int]) -> dict[int, tuple[float, int]]:
    """Per melodic slot of a song's spec: (mean left share, most common CC10) of its notes."""
    slot_of = {p: m["slot"] for m in spec["melodic"] for p in m["covers"]}
    shares: dict[int, list[float]] = {}
    ccs: dict[int, list[int]] = {}
    for n in notes:
        if n.channel == RHYTHM_CHANNEL:
            continue
        slot = slot_of.get(program_of(n, chan_prog))
        if slot is not None:
            shares.setdefault(slot, []).append(cc10_left(pans[n.channel]))
            ccs.setdefault(slot, []).append(pans[n.channel])
    return {sl: (sum(v) / len(v), collections.Counter(ccs[sl]).most_common(1)[0][0]) for sl, v in shares.items()}


def chosen(spec: dict, notes: list, chan_prog: dict, pans: dict[int, int]) -> dict[int, int]:
    """slot -> CC10 for the slots to sample from the stereo render: every melodic slot not
    panned hard to one side (left share 0 or 1, which keep msstereo's placement)."""
    return {sl: cc for sl, (l, cc) in slot_pans(spec, notes, chan_prog, pans).items() if 0.0 < l < 1.0}


# ---------------------------------------------------------------------------
# Measuring: the voice as a stereo card plays it

def render_sides(inst_raw: bytes, ram: bytes, key: int, hold: float, seconds: float) -> np.ndarray:
    """midisynth_render.render_note, each generator to the side its wavelist's Stereo field
    names (odd = left): (n, 2) at DOC_RATE."""
    from .midisynth_render import GEN_SIZE, render_note
    out = np.zeros((int(seconds * DOC_RATE), 2))
    for g in range(2):
        raw = bytearray(inst_raw)
        other = 1 - g
        raw[other * GEN_SIZE:other * GEN_SIZE + ENVELOPE_SIZE] = bytes(ENVELOPE_SIZE)   # the other generator silent
        wl = inst_raw[g * GEN_SIZE + ENVELOPE_SIZE:g * GEN_SIZE + ENVELOPE_SIZE + WAVELIST_SIZE]
        out[:, 0 if wl[2] & 1 else 1] += render_note(bytes(raw), ram, key, hold, seconds)
    return out


def doc_swing(y: np.ndarray, t0: float, t1: float) -> float:
    """swing_db of a DOC_RATE render from its onset."""
    r = resample(y, int(len(y) * SR / DOC_RATE)) if len(y) else y
    return swing_db(r, onset(r) if np.any(r) else 0, t0, t1)


def pages_of(sizes: list[int]) -> int:
    return sum(n // PAGE for n in sizes)
