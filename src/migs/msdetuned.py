# SPDX-License-Identifier: GPL-3.0-or-later
"""MIDI Synth instruments whose beating comes from two detuned one-cycle loops (`detuned =
true`, msbank `--detuned`; trial profile `pairs-detuned`, docs/iigs-midisynth.md "Beating from
two detuned loops").

The MT-32 makes much of its movement by detuning partials against each other (docs/mt32-rom.md:
Elec Org 2's saws +3 and -3 cents, Fantasy's +5 and -4). `pairs-stereo-render` keeps it by
baking it into long loops, which the DOC, playing without interpolation at only 8-25 kHz,
makes grainy (about 13 dB more error than a one-cycle loop, measured 2026-11-21). Here each
generator plays two one-cycle loops at once instead (OscConfig 0: oscillators A and B both
loop): A one group of the timbre's partials, B the other, tuned apart by the MT-32's detune,
so the two beat at every key with one-cycle smoothness and almost no DOC RAM. Generator 1 is
the left side and generator 2 the right, both on the same two waves, each oscillator at its
group's level in that channel (a mix-3 structure pans its two partials apart on the MT-32,
and so here). The cost: no attack wave (no oscillator is left for one), so the onset is the
envelope's alone.

- The groups (`beat_groups`): the timbre's partials that can be rendered alone (a ring-mod
  pair only together) whose ROM pitches (coarse + fine, folded to an octave) are 0.5-50 cents
  apart (msbank.BEAT_CENTS) and that follow the key (keyfollow 1, s1 or s2) beat; of those
  pairs, the one whose weaker partial is loudest (TVA level x sustain level). Every other
  partial joins the group nearer its pitch.
- The pitch of each group is measured from its own Munt render with the pitch LFO off
  (`static_hz`): the ROM's coarse and fine plus what the ROM adds (a PCM sample's own pitch,
  key-follow stretch, the pitch envelope's sustain), which the coarse/fine figures leave out
  (Pipe Org 2's PCM partial sits 17.5 cents above its nominal pitch). The LFO is a triangle
  round that pitch (Munt TVP::targetPitchOffsetReached), so the static pitch is its mean.
- Where Munt's movement differs from what that static detune makes (`choose_detune`: the
  level track of the two loops, simulated, against Munt's own; cosine of their spectra
  0.5-12 Hz), the detune that matches Munt's is used instead: Elec Org 2's two saws each
  carry a 20-cent vibrato at different rates, which makes the level move faster than their
  6-cent static detune does. Scored over the score's keys, and no wider than twice the
  static detune (one key alone overfits).
- The loops are cut a whole number of their own periods after note-on (`CUT_S`), so at note
  start the two stand in the phase the MT-32's partials start in; B's loop is then turned
  (`choose_phase`) to where Munt's beat stands early in the note, which a pitch envelope moves.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import resample

from . import midisynth_tuning as dt
from . import mt32rom
from .audio import avg_cycle, onset, refine_period, rms, rms_envelope
from .docram import Wave, to_doc
from .docsim import key_hz
from .midisynth import Instrument, wavelist
from .msstereo import LEFT, RIGHT
from .msstereorender import BEAT_MIN_DB, _contour, split_channels, swing_db
from .mt32bank import OSC_FREE, fit_envelope
from .munt import SR

HARMONIC_KF = (11, 15, 16)      # pitch keyfollow 1, s1, s2 (Munt pitchKeyfollowMult): pitched with the key
MIN_CENTS, MAX_CENTS = 0.5, 50.0    # partials this far apart (folded to an octave) beat (msbank.BEAT_CENTS)
CUT_S = 0.4                     # the loops are cut about this long after note-on
LOOP_PERIODS = 4                # source periods averaged into a loop
LFO_DEPTH_AT = 21               # PartialParam byte: pitchLFO.depth
TRACK_HOP = 40                  # level track: one point per this many samples (800 Hz at 32 kHz)
TRACK_SPAN = (0.5, 1.9)         # s after the onset: the level track compared with Munt's
TRACK_BAND = (0.5, 12.0)        # Hz: the level-track spectrum compared
KEEP_STATIC = 0.05              # the static detune is kept unless another is this much closer to Munt (cosine)
# detunes tried: 1 tuning step up to twice the static detune (+1 step), at most MAX_STEPS
FINE_CENTS = 100 / dt.FINE_STEPS    # MIDI Synth's tuning step (1/64 semitone)
MAX_STEPS = 32                  # detunes tried: up to this many tuning steps (50 cents)
PHASES = 16                     # B's loop may start at any of this many turns of its table
PHASE_SPAN = (0.15, 1.9)        # s after the onset: the level tracks the start phase is matched over,
PHASE_BEATS = 1.5               # but no more than this many beats of it
QUIET_VOLUME = 8                # an oscillator below this wavelist volume plays silence instead


def folded(cents: float) -> float:
    """|cents| folded to the nearest octave."""
    return abs((cents + 600) % 1200 - 600)


def units(t: mt32rom.Timbre) -> list[int]:
    """Partial masks that can be rendered alone: each partial, except a ring-modulated pair
    (mix 1 or 2), which sounds only together."""
    out = []
    for st, ps in t.pairs():
        if len(ps) == 2 and mt32rom.PARTIAL_MIX[st - 1] in (1, 2):
            out.append(sum(1 << q.index for q in ps))
        else:
            out += [1 << q.index for q in ps]
    return out


def _lead(t: mt32rom.Timbre, mask: int) -> mt32rom.Partial:
    """A unit's partial that sets its pitch: its lowest."""
    return min((q for q in t.partials if (mask >> q.index) & 1), key=lambda q: q.coarse * 100 + q.fine)


def _cents(q: mt32rom.Partial) -> float:
    return q.coarse * 100.0 + q.fine


def _weight(q: mt32rom.Partial) -> float:
    """How loud a partial sustains: TVA level x its sustain level."""
    return q.tva_level * q.tva_level_env[3]


@dataclass(frozen=True)
class Groups:
    a: int                      # partial mask of oscillator A's group
    b: int                      # of oscillator B's
    lead_a: int                 # the beating partial of each (index)
    lead_b: int
    rom_cents: float            # B's lead minus A's, ROM coarse + fine, folded to the octave
    dropped: int = 0            # partials left out: they die away while the key is held


def beat_groups(t: mt32rom.Timbre) -> Groups | None:
    """The two partial groups whose loops beat (module doc), or None: no two partials beat."""
    us = units(t)
    best = None
    for i, u in enumerate(us):
        for v in us[i + 1:]:
            pu, pv = _lead(t, u), _lead(t, v)
            if pu.keyfollow not in HARMONIC_KF or pv.keyfollow not in HARMONIC_KF:
                continue
            d = folded(_cents(pv) - _cents(pu))
            if not MIN_CENTS < d <= MAX_CENTS or not min(_weight(pu), _weight(pv)) > 0:
                continue
            key = (min(_weight(pu), _weight(pv)), d)
            if best is None or key > best[0]:
                best = (key, u, v)
    if best is None:
        return None
    _, u, v = best
    pu, pv = _lead(t, u), _lead(t, v)
    a, b, dropped = u, v, 0
    for w in us:
        if w in (u, v):
            continue
        if not any(_weight(q) > 0 for q in t.partials if (w >> q.index) & 1):
            dropped |= w        # an attack partial: a loop would hold it at one level for ever
            continue
        c = _cents(_lead(t, w))
        if folded(c - _cents(pv)) < folded(c - _cents(pu)):
            b |= w
        else:
            a |= w
    d = (_cents(pv) - _cents(pu) + 600) % 1200 - 600
    return Groups(a, b, pu.index, pv.index, d, dropped)


def without_lfo(tb: bytes) -> bytes:
    """The timbre with every partial's pitch LFO depth 0."""
    b = bytearray(tb)
    for i in range(4):
        b[mt32rom.COMMON_SIZE + i * mt32rom.PARTIAL_SIZE + LFO_DEPTH_AT] = 0
    return bytes(b)


def static_hz(x: np.ndarray, f0: float, t0: float = 0.5, t1: float = 1.8) -> float:
    """The frequency of `x` (a steady pitch near `f0`) to a fraction of a cent: the lag of
    about (t1 - t0) s, a whole number of periods, at which 4 periods from t0 best match
    (parabolic peak)."""
    a = int(t0 * SR)
    p = refine_period(x, a, f0)
    n = max(1, int((t1 - t0) * SR / p))
    w = int(4 * p)
    ref = x[a:a + w]
    lags = np.arange(int(n * p) - int(p / 2), int(n * p) + int(p / 2) + 1)
    c = np.array([float(np.dot(ref, x[a + lag:a + lag + w])) for lag in lags])
    i = int(np.argmax(c))
    fr = 0.0
    if 0 < i < len(c) - 1:
        den = c[i - 1] - 2 * c[i] + c[i + 1]
        fr = 0.5 * (c[i - 1] - c[i + 1]) / den if den else 0.0
    return SR * n / (lags[i] + fr)


def table_periods(t: mt32rom.Timbre, mask: int, lead: mt32rom.Partial) -> int:
    """Lead periods a group's loop holds: the fewest (1, 2 or 4) in which every partial of the
    group that follows the key makes whole cycles (a fifth above needs 2)."""
    rs = [2 ** ((_cents(q) - _cents(lead)) / 1200) for q in t.partials
          if (mask >> q.index) & 1 and q.keyfollow in HARMONIC_KF]
    for m in (1, 2, 4):
        if all(abs(r * m - round(r * m)) < 0.03 for r in rs):
            return m
    return 1


def level_track(x: np.ndarray, a: int, span=TRACK_SPAN) -> np.ndarray:
    """dB loudness (10 ms windows) every TRACK_HOP samples over `span` s after onset `a`,
    its straight-line drift taken out."""
    env = rms_envelope(x, 0.01)[a + int(span[0] * SR):a + int(span[1] * SR):TRACK_HOP]
    e = 20 * np.log10(np.maximum(env, 1e-6 * (float(np.max(env)) or 1.0)))
    i = np.arange(len(e))
    return e - np.polyval(np.polyfit(i, e, 1), i) if len(e) > 2 else e


def track_spectrum(e: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(Hz, magnitude) of a level track within TRACK_BAND."""
    n = 1 << 14
    s = np.abs(np.fft.rfft(e * np.hanning(len(e)), n))
    f = np.fft.rfftfreq(n, TRACK_HOP / SR)
    m = (f >= TRACK_BAND[0]) & (f <= TRACK_BAND[1])
    return f[m], s[m]


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) or 1.0))


def synth(loops: list[tuple[np.ndarray, float, float]], seconds: float) -> np.ndarray:
    """Band-limited loops summed: (table, its repeat rate in Hz, gain) each, from phase 0."""
    t = np.arange(int(seconds * SR)) / SR
    out = np.zeros(len(t))
    for tab, hz, g in loops:
        n = len(tab)
        pos = (t * hz * n) % n
        out += g * np.interp(pos, np.arange(n + 1), np.append(tab, tab[0]))
    return out


@dataclass
class Loop:
    """One group's loop: `periods` periods of its lead at `hz` (the static pitch)."""
    name: str
    mask: int
    hz: float
    periods: int
    table: np.ndarray = field(repr=False)
    levels: tuple[float, float]         # its RMS in each channel at the cut
    wave: Wave | None = None

    @property
    def nbytes(self) -> int:
        return 256 * (1 << max(0, math.ceil(math.log2(self.periods))))


def cut_loop(x: np.ndarray, hz: float, periods: int, nbytes: int) -> np.ndarray:
    """`periods` periods of `x` at `hz` as `nbytes` points, averaged over LOOP_PERIODS from a
    whole number of periods after sample 0 (note-on: smf2wav drops the silence before it)."""
    p = SR / hz
    n0 = max(1, round(CUT_S / (p / SR)))
    return resample(avg_cycle(x, n0 * p, p * periods, LOOP_PERIODS // periods or 1, 4096,
                              lambda y, pos: np.interp(pos, np.arange(len(y)), y)), nbytes)


def choose_detune(loops: list[Loop], gains: tuple[float, float], munts: dict[int, tuple[np.ndarray, int]],
                  key: int) -> tuple[int, float, float]:
    """(tuning steps of B's lead above A's, octaves included; the mean cosine of that detune's
    level track to Munt's; the static detune's): the static detune (the leads' measured
    pitches, sampled at `key`) unless a whole number of tuning steps, same sign, gets
    KEEP_STATIC closer to Munt's movement. Scored at every key of `munts` (key -> Munt's mono
    render and its onset), so the choice holds over the song's range: a movement that comes
    from LFOs has a rate in Hz that doesn't follow the key, as a detune's beat does."""
    la, lb = loops
    static = 1200 * math.log2(lb.hz / la.hz)
    octave = 1200 * round(static / 1200)            # Chorale: B's lead an octave below A's
    st_steps = round(static / FINE_CENTS)
    refs = {k: track_spectrum(level_track(x, a))[1] for k, (x, a) in munts.items()}
    sign = 1 if static >= octave else -1
    secs = TRACK_SPAN[1] + 0.1

    def score(steps: int) -> float:
        out = []
        for k, ref in refs.items():
            hz_a = la.hz * 2 ** ((k - key) / 12)
            hz_b = hz_a * 2 ** (steps * FINE_CENTS / 1200)
            y = synth([(la.table, hz_a / la.periods, gains[0]), (lb.table, hz_b / lb.periods, gains[1])], secs)
            out.append(cosine(track_spectrum(level_track(y, 0))[1], ref))
        return float(np.mean(out))

    st_score = score(st_steps)
    best = (st_score, st_steps)
    base = round(octave / FINE_CENTS)
    # at most twice the static detune: further, the loops would be out of tune with each other
    # (MI163's Elec Org 2 scored best at the 50-cent end, a 20 Hz flutter)
    for k in range(1, min(MAX_STEPS, 2 * abs(st_steps - base) + 1) + 1):
        sc = score(base + sign * k)
        if sc > best[0]:
            best = (sc, base + sign * k)
    if best[0] < st_score + KEEP_STATIC:
        return st_steps, st_score, st_score
    return best[1], best[0], st_score


def choose_phase(loops: list[Loop], gains: tuple[float, float], munts: dict[int, tuple[np.ndarray, int]],
                 key: int, steps: int) -> tuple[int, float, float]:
    """(how many PHASES-ths of its table B's loop is turned by; the mean correlation of the
    level tracks with Munt's, turned and unturned): where in the beat a note starts. Cutting
    both loops a whole number of periods after note-on starts them as the MT-32 does if the
    pitches held still, but a pitch envelope moves the phase early on (MI160 Fantasy's beat
    came out half a beat late), so the turn that best matches Munt's level track is chosen.
    The match runs over the first PHASE_BEATS beats after PHASE_SPAN[0] only: over a longer
    span a detune that is off by a fraction of a tuning step drifts, and the best turn would
    centre that drift instead of matching the start."""
    la, lb = loops
    ratio = 2 ** (steps * FINE_CENTS / 1200)
    fold = steps * FINE_CENTS - 1200 * round(steps * FINE_CENTS / 1200)
    jobs = []
    for k, (x, a) in munts.items():
        hz_a = la.hz * 2 ** ((k - key) / 12)
        beat = abs(hz_a * (2 ** (fold / 1200) - 1)) or 1.0
        span = (PHASE_SPAN[0], min(PHASE_SPAN[1], PHASE_SPAN[0] + PHASE_BEATS / beat))
        jobs.append((hz_a, span, level_track(x, a, span)))

    def score(j: int) -> float:
        tab_b = np.roll(lb.table, -round(j * len(lb.table) / PHASES))
        out = []
        for hz_a, span, ref in jobs:
            y = synth([(la.table, hz_a / la.periods, gains[0]), (tab_b, hz_a * ratio / lb.periods, gains[1])],
                      span[1] + 0.1)
            e = level_track(y, 0, span)
            n = min(len(e), len(ref))
            ok = n > 2 and np.std(e[:n]) > 0 and np.std(ref[:n]) > 0
            out.append(float(np.corrcoef(e[:n], ref[:n])[0, 1]) if ok else 0.0)
        return float(np.mean(out))

    scores = [score(j) for j in range(PHASES)]
    j = int(np.argmax(scores))
    return j, scores[j], scores[0]


def encode_pair(cycles_a: float, steps: int) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Oscillator A's tuning for a loop of `cycles_a` key periods, and B's `steps` tuning steps
    above it (so the detune is exact in steps, not two roundings)."""
    ta = dt.single_cycle_tuning(cycles_a)
    ea = dt.encode(ta)
    return ea, dt.encode(dt.decode(*ea) + steps / (12 * dt.FINE_STEPS))


@dataclass
class DetunedSound:
    spec: dict
    cc10: int
    groups: Groups
    loops: list[Loop]
    steps: int                          # B's tuning steps above A
    vols: tuple[tuple[float, float], tuple[float, float]]   # per side (L, R): (A, B) level shares
    envs: tuple[bytes, bytes]
    loudness: float
    note: str = ""

    @property
    def waves(self) -> list[Wave]:
        return [lp.wave for lp in self.loops]

    def instrument(self, pages: dict[str, int], loudest: float, silence: tuple) -> Instrument:
        """`silence`: the WaveRec of the silent wave, played by an oscillator whose volume
        would be under QUIET_VOLUME (MIDI Synth's DOC volume has a floor of 16, so a lower
        volume would sound at least twice too loud: a mix-3 partial the MT-32 pans to the
        other side would beat on both)."""
        key = self.spec["key"]
        la, lb = self.loops
        cyc = key_hz(key) * la.periods / la.hz            # key periods in A's table
        # B's table holds lb.periods of B's lead: cycles_b = key_hz * lb.periods / hz_b, so in
        # steps above A: the detune plus the periods' ratio
        steps = self.steps + round(1200 * math.log2(la.periods / lb.periods) / FINE_CENTS)
        ta, tb = encode_pair(cyc, steps)
        gens = []
        for g, stereo in enumerate((LEFT, RIGHT)):
            recs = []
            for lp, v, tune in ((la, self.vols[g][0], ta), (lb, self.vols[g][1], tb)):
                vol = min(127, round(127 * v / loudest))
                recs.append((pages[lp.wave.name], lp.wave.size_code, vol, *tune) if vol >= QUIET_VOLUME else silence)
            gens.append((self.envs[g], [wavelist(127, OSC_FREE, *recs, stereo=stereo)]))
        return Instrument.build(self.spec["name"], gens[0], gens[1])


def sample(m: dict, cc10: int, groups: Groups, t: mt32rom.Timbre, tb: bytes, render_note, hold: float,
           split: bool | None) -> DetunedSound:
    """Slot `m` as two detuned loops: each group rendered alone (LFO off) in stereo at CC10
    `cc10`, its loop cut and its pitch measured; the detune (choose_detune) against the full
    timbre's stereo render, whose contour the envelopes are fitted to."""
    key = m["key"]
    full = render_note(program=m["program"], key=key, hold=hold, pan=cc10, stereo=True)
    mono = full.mean(axis=1)
    a = onset(mono)
    off = a + int(hold * SR)
    loops = []
    for tag, mask, lead in (("A", groups.a, groups.lead_a), ("B", groups.b, groups.lead_b)):
        lq = next(q for q in t.partials if q.index == lead)
        x2 = render_note(program=0, key=key, hold=hold, timbre=without_lfo(mt32rom.with_partials(tb, mask)),
                         pan=cc10, stereo=True)
        x = x2.mean(axis=1)
        # the pitch from the lead partial alone (the group's others would pull the estimate)
        alone = render_note(program=0, key=key, hold=hold, timbre=without_lfo(mt32rom.with_partials(tb, 1 << lead)))
        hz = static_hz(alone, key_hz(key) * 2 ** (_cents(lq) / 1200))
        periods = table_periods(t, mask, lq)
        lp = Loop(f"{m['name'][:11]} {tag}", mask, hz, periods, np.zeros(0), (0.0, 0.0))
        lp.table = cut_loop(x, hz, periods, lp.nbytes)
        at = slice(int(CUT_S * SR), int((CUT_S + 0.2) * SR))
        lp.levels = (rms(x2[at, 0]), rms(x2[at, 1]))
        loops.append(lp)
    # waves at equal RMS (their levels go into the volumes)
    for lp in loops:
        lp.table = lp.table / (rms(lp.table) or 1.0)
    gains = tuple(math.hypot(*lp.levels) for lp in loops)
    munts = {key: (mono, a)}
    for k in m.get("score_keys", []):
        if k != key:
            y = render_note(program=m["program"], key=k, hold=hold, pan=cc10, stereo=True).mean(axis=1)
            munts[k] = (y, onset(y))
    steps, sc, st_sc = choose_detune(loops, gains, munts, key)
    turn, ph, ph0 = choose_phase(loops, gains, munts, key, steps)
    loops[1].table = np.roll(loops[1].table, -round(turn * len(loops[1].table) / PHASES))
    peak = max(float(np.max(np.abs(lp.table))) for lp in loops)       # one peak for both
    for lp in loops:
        lp.wave = Wave(lp.name if lp is loops[0] else "~" + lp.name, to_doc(lp.table, peak))
    fold = steps * FINE_CENTS - 1200 * round(steps * FINE_CENTS / 1200)
    beat_hz = abs(loops[0].hz * (2 ** (fold / 1200) - 1))
    span = min(int(SR / beat_hz), off - a) if beat_hz > 0 else None
    shared = not split
    chans = (mono, mono) if shared else (full[:, 0], full[:, 1])
    envs = tuple(fit_envelope(_contour(c, a, off, span), a, off) for c in chans)
    # each side: its channel's peak loudness split between the groups by their share of the
    # channel's level at the cut (so at a beat's crest the two add up to the channel's peak);
    # halved, as every stereo-render side (the two sides sum to the mono level)
    vols = []
    for c in (0, 1):
        peak_c = float(np.max(rms_envelope(full[:, c])[a:off]))
        tot = math.hypot(loops[0].levels[c], loops[1].levels[c]) or 1.0
        vols.append(tuple(peak_c / 2 * lp.levels[c] / tot for lp in loops))
    note = (f"A {loops[0].hz:.2f} Hz x{loops[0].periods}, B {loops[1].hz:.2f} Hz x{loops[1].periods}: "
            f"static {1200 * math.log2(loops[1].hz / loops[0].hz):+.2f} c (ROM {groups.rom_cents:+.0f} c), "
            f"used {fold:+.2f} c (level-track cosine {sc:.2f}, static {st_sc:.2f}, keys {sorted(munts)}), "
            f"B turned {turn}/{PHASES} (level-track correlation {ph:+.2f}, unturned {ph0:+.2f}), "
            f"swing {swing_db(mono, a, 0.5, hold - 0.05):.1f} dB")
    return DetunedSound(m, cc10, groups, loops, steps, (vols[0], vols[1]), envs,
                        float(np.max(rms_envelope(mono)[a:off])), note)


def chosen(entries: list[dict], pans: dict[int, int], ctrl: mt32rom.ControlRom, render_note, hold: float,
           log=print) -> dict[int, Groups]:
    """slot -> Groups of the `entries` (melodic spec entries, at their CC10 `pans`) whose
    partials beat (preset timbres only: a custom timbre's isn't in the control ROM) and whose
    Munt render moves by msstereorender.BEAT_MIN_DB (else the attack wave is worth more than
    a beat nobody hears)."""
    out = {}
    for m in entries:
        if not 0 <= m["program"] < 128:
            continue
        g = beat_groups(mt32rom.Timbre.unpack(ctrl.timbre_bytes(m["program"])))
        if not g:
            continue
        x = render_note(program=m["program"], key=m["key"], hold=hold, pan=pans[m["slot"]], stereo=True).mean(axis=1)
        sw = swing_db(x, onset(x), 0.5, hold - 0.05)
        if sw >= BEAT_MIN_DB:
            out[m["slot"]] = g
        else:
            log(f"    slot {m['slot']:2d} {m['name']:<12} key {m['key']}: partials beat, but the render swings only "
                f"{sw:.1f} dB: attack and one-cycle loop")
    return out


def build_slots(entries: list[dict], groups: dict[int, Groups], pans: dict[int, int], ctrl: mt32rom.ControlRom,
                render_note, hold: float, log=print) -> dict[int, DetunedSound]:
    out = {}
    for m in entries:
        tb = ctrl.timbre_bytes(m["program"])
        t = mt32rom.Timbre.unpack(tb)
        snd = sample(m, pans[m["slot"]], groups[m["slot"]], t, tb, render_note, hold, split_channels(ctrl, m["program"]))
        out[m["slot"]] = snd
        g = snd.groups
        log(f"    slot {m['slot']:2d} {m['name']:<12} key {m['key']}: detuned loops, CC10 {snd.cc10}, "
            f"A partials {g.a:04b} B {g.b:04b}: {snd.note}")
    return out
