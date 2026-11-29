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


WHOLE_MAX = 8192            # rom_whole_loops: a whole ROM loop is stored in at most this many bytes
WHOLE_MIN = 2048
GRIT_STEP = 0.8             # the DOC steps a wave at least this many bytes per output sample (else grit)


def whole_size(f_loop_low: float, n_harmonics: int) -> int:
    """Bytes to store a whole ROM loop in: the smallest power of two, WHOLE_MIN to WHOLE_MAX,
    that holds its harmonics and that the DOC steps through at least GRIT_STEP bytes per output
    sample at the song's lowest key, where the loop repeats at `f_loop_low` Hz (fewer, and it
    holds bytes unevenly: the grit bound of plans/midisynth-rom-pcm.md finding 3)."""
    n = WHOLE_MIN
    while n < WHOLE_MAX and (n * f_loop_low < GRIT_STEP * DOC_RATE or n < 2 * n_harmonics + 2):
        n *= 2
    return n


def loud_mask(tb: bytes, mask: int, key: int, hold: float, render_note, name: str = "", what: str = "",
              log=print, against: int | None = None, keep: int = 0) -> int:
    """`mask` without the partials more than QUIET_DB below its loudest, each rendered alone
    through Munt (RMS of the held note): Pipe Org 2's wave 54 breath. `against`: a partial mask
    to measure them against instead (15, the whole sound: Shakuhachi's breath is only 13 dB
    under its PCM 49 chiff in the attack, but 30 dB under the sound). `keep`: partials never left
    out (a one-shot, short, so quiet over a held note)."""
    idx = [i for i in range(4) if (mask >> i) & 1]
    if len(idx) < 2:
        return mask
    rms = lambda m: float(np.sqrt(np.mean(render_note(program=0, key=key, hold=hold,
                                                      timbre=mt32rom.with_partials(tb, m)) ** 2)))
    lv = {i: rms(1 << i) for i in idx}
    top = (rms(against) if against is not None else max(lv.values())) or 1.0
    dropped = [i for i in idx if lv[i] < top * 10 ** (-QUIET_DB / 20) and not (keep >> i) & 1]
    if dropped:
        log(f"    {name:<15} {what}: partial {', '.join(str(i + 1) for i in dropped)} left out "
            f"({', '.join(f'{20 * math.log10(max(lv[i], 1e-12) / top):.0f} dB' for i in dropped)})")
    return mask & ~sum(1 << i for i in dropped)


def rom_loop(m: dict, tb: bytes, mask: int, s, ctrl: mt32rom.ControlRom, pcm: np.ndarray, render_note,
             hold: float, top_key: int, log=print, whole: bool = False):
    """`s` (an msbank part's Melodic) with its loop from the ROM, or None when the part isn't
    one looped PCM wave (see the module docstring).

    `whole` (`rom_whole_loops`, plans/midisynth-rom-all.md R2): a wave with no exact short
    period (wave 51, Marimba's body: 76 periods that drift, self-match 0.972) plays its whole ROM
    loop instead of keeping the sampled loop, as the LA32 does: from the note-on, as the attack
    (osc A, once) and then the loop (osc B), the same bytes, so the swap is seamless and the
    part's start is the ROM's (the sampled attack is dropped). Stored at whole_size bytes,
    band-limited to the song's top key, tuned from the LA32's truncated step."""
    t = mt32rom.Timbre.unpack(tb)
    ps = [q for q in t.partials if (mask >> q.index) & 1]
    if not ps or not all(q.pcm for q in ps):
        return None
    table = ctrl.pcm_table()
    if not all(table[q.wave].loop for q in ps):
        return None
    if len(ps) > 1:                                     # which are audible, alone through Munt
        loud = loud_mask(tb, mask, m["key"], hold, render_note, s.spec["name"], "rom loop", log)
        ps = [q for q in ps if (loud >> q.index) & 1]
        if len(ps) != 1:
            return None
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
    if not k and whole:
        return _whole_loop(m, s, q, w, wave, step, f_nom, top_key, k_nom, corr, log)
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
    return replace(s, loop=Wave(s.loop.name, to_doc(data / peak, 1.0)), loop_cycles=cycles,
                   rom_partials=(s.rom_partials[0], q.index))


GLIDE_FROM_S = 0.05         # glide_cents: the pitch's span is measured from this far into the note


def glide_cents(tb: bytes, index: int, key: int, hold: float, ctrl: mt32rom.ControlRom) -> float:
    """How far partial `index` of timbre `tb` glides at `key` (cents, the TVP's pitch span from
    GLIDE_FROM_S to `hold`). A loop plays one pitch, so it freezes a glide: MI162's Ice Rain p3
    (PCM 106, pitch envelope depth 8) spans 816.5 c at key 90, 4234 -> 2641 Hz as
    docs/ninjatrackerplus.md has it; Fantasy's and Marimba's p3 (wave 51) 0 c."""
    w = ctrl.pcm_table()[mt32rom.Timbre.unpack(tb).partials[index].wave]
    pitch, _ = la32pcm.tvp_pitch(la32pcm.partial_bytes(tb, index), key, 100, w, None, int(hold * SR))
    p = pitch[int(GLIDE_FROM_S * SR):]
    return float(p.max() - p.min()) * 1200 / 4096 if len(p) else 0.0


def _whole_loop(m: dict, s, q, w, wave: np.ndarray, step: float, f_nom: float, top_key: int, k_nom: int,
                corr: float, log=print):
    """rom_loop's `whole` case: `s` playing the whole ROM loop `wave` from the note-on."""
    f_loop = step * SR / w.length                               # the loop repeats this often at the slot's key
    harmonics = max(1, int(DOC_RATE / 2 / (f_loop * 2 ** ((top_key - m["key"]) / 12))))
    harmonics = min(harmonics, w.length // 2 - 1)
    low_key = m.get("low_key", m["key"])
    n = whole_size(f_loop * 2 ** ((low_key - m["key"]) / 12), harmonics)
    data = exact_cycle(wave, 1, out=n, harmonics=harmonics)
    old = (np.frombuffer(s.loop.data, dtype=np.uint8).astype(np.float64) - 128) / 126
    gain = (np.sqrt(np.mean(old ** 2)) or 1.0) / (np.sqrt(np.mean(data ** 2)) or 1.0)
    data = data * gain
    peak = max(1.0, float(np.max(np.abs(data))))
    if peak > 1.0:
        log(f"    {s.spec['name']:<15} rom whole loop clipped: scaled by {1 / peak:.2f}")
    loop = Wave(s.loop.name, to_doc(data / peak, 1.0))
    cycles = 440 * 2 ** ((m["key"] - 69) / 12) / f_loop          # nominal cycles the loop holds (msbank)
    step_low = n * f_loop * 2 ** ((low_key - m["key"]) / 12) / DOC_RATE
    log(f"    {s.spec['name']:<15} rom whole loop: PCM {q.wave + 1} ({w.length} samples, no exact period: "
        f"best self-match {corr:.3f} near {k_nom}), {f_loop:.3f} loops/s at key {m['key']} "
        f"({1200 * math.log2(f_loop * k_nom / f_nom):+.1f} c at {k_nom} periods), {n} B, {harmonics} harmonics "
        f"(to key {top_key}), {step_low:.2f} B/sample at key {low_key}; attack dropped ({len(s.attack.data)} B)")
    return replace(s, attack=loop, loop=loop, rate=n * f_loop, loop_cycles=cycles, rom_partials=(q.index, q.index))


# ---------------------------------------------------------------------------
# ROM attacks (`rom_attacks`, trial profile `pairs-rom-attack`; plans/midisynth-rom-pcm.md stage 2a)

ATTACK_SCORE_S = 0.3        # the two envelope attacks are compared over a note's first this (docsim2)
OSC_BOTH = 1                # wavelist OscConfig 1: A once while B loops, from the same note-on (measured)
TRIM_DB = 40.0              # the attack's one-shot ends where the PCM partial stays this far below its peak
MAX_BOOST = 8.0             # flattening by the envelope boosts the attack at most this (18 dB)
HEADROOM = 2.0             # the flattened attack peaks at most this times the loop's peak (a limiter holds it)
MAX_ATTACK_BYTES = 8192
ATTACK_RATE = 26000.0       # stored rate, lowered to fit MAX_ATTACK_BYTES (not below 20 x f0)


def attack_pair(t: mt32rom.Timbre, mask: int, table) -> tuple | None:
    """(PCM partial, synth partial) when generator `mask` is a PCM one-shot mixed (not ring-
    modulated) with a synth partial, else None."""
    ps = [q for q in t.partials if (mask >> q.index) & 1]
    if len(ps) != 2:
        return None
    pcm = [q for q in ps if q.pcm]
    syn = [q for q in ps if not q.pcm]
    if len(pcm) != 1 or len(syn) != 1 or table[pcm[0].wave].loop:
        return None
    st = next(st for st, qs in t.pairs() if any(q.index == ps[0].index for q in qs))
    if mt32rom.PARTIAL_MIX[st - 1] not in (0, 3):
        return None
    return pcm[0], syn[0]


def flattened(x: np.ndarray, e: np.ndarray, limit: float, max_boost: float = MAX_BOOST,
              win: int = 64) -> tuple[np.ndarray, float]:
    """(x / e, its boost capped at max_boost and its peaks limited to `limit` (a gain smoothed
    over `win` samples), the share of x's energy that is missing from y * e)."""
    from scipy.ndimage import maximum_filter1d, uniform_filter1d
    y = x / np.maximum(e, 1.0 / max_boost)
    over = np.maximum(1.0, maximum_filter1d(np.abs(y), 2 * win + 1) / limit)
    y = y / np.maximum(1.0, uniform_filter1d(maximum_filter1d(over, 2 * win + 1), 2 * win + 1))
    lost = float(np.sum((x - y * e) ** 2) / max(float(np.sum(x ** 2)), 1e-12))
    return y, lost


def trimmed_length(x: np.ndarray, db: float = TRIM_DB, win: int = 160) -> int:
    """Samples of `x` up to where its envelope (RMS per `win`) last stands above `db` below its peak."""
    n = len(x) // win
    env = np.sqrt(np.mean(x[:n * win].reshape(n, win) ** 2, axis=1))
    live = np.nonzero(env >= env.max() * 10 ** (-db / 20))[0]
    return int((live[-1] + 1) * win) if len(live) else len(x)


def rom_attack(m: dict, tb: bytes, mask: int, s, ctrl: mt32rom.ControlRom, render_note, hold: float,
               rom_pcm: np.ndarray, log=print, instant: bool = True):
    """`s` (an msbank part's Melodic) as OscConfig 1: osc A the PCM partial's one-shot, osc B the
    synth partial's one-cycle loop, under the synth partial's ROM envelope (the one-shot divided
    by it, boost capped); None when the part isn't a PCM one-shot + synth pair. `render_note`
    (timbre=, key=, hold=) renders a timbre through Munt. `instant`: the envelope's attack
    segment at rate 31 (msbank tries both and keeps the closer to Munt over ATTACK_SCORE_S)."""
    from scipy.signal import resample

    from . import midisynth_tuning as dt
    from . import mt32tva
    from .audio import onset
    from .midisynth_render import envelope_curve
    t = mt32rom.Timbre.unpack(tb)
    pair = attack_pair(t, mask, ctrl.pcm_table())
    if pair is None:
        return None
    p, q = pair
    key = m["key"]
    env = bytearray(mt32tva.rom_envelope(tb, 1 << q.index, key, hold, rom_pcm, velocity=m.get("velocity", 100),
                                         release_db=m.get("release_db")))
    if instant:
        # the attack segment instant: the one-shot then needs no boost where the synth partial's
        # attack would start from 0. (A boost by the modelled ramp over-shot on the DOC, whose rise
        # measured about twice as fast as the model for rate 28: Marimba's click came out too loud,
        # heard 2026-11-22 as "a high-pitched off-key secondary note behind every note".) The synth
        # loop then starts at full level under the one-shot, up to ~30 ms early.
        env[1] = 31
    env = bytes(env)
    e = envelope_curve(env, hold, hold + 2.5, fs=SR) / 127
    # B keeps the part's sampled loop and its tuning (taken at least 0.3 s in, where the one-shot
    # has ended: below -40 dB by 90-205 ms in MI1), at the level that, under the synth partial's
    # envelope, gives that partial's own render (tuning it to the ROM's nominal pitch instead
    # scored 1.5-6 dB further from Munt on Elec Org 2: Munt's synth pitch isn't the nominal one)
    f0 = 440 * 2 ** ((key - 69 + q.coarse + q.fine / 100) / 12)
    x_s = render_note(timbre=mt32rom.with_partials(tb, 1 << q.index), key=key, hold=hold)
    a_s = onset(x_s)
    # the PCM partial alone, from its onset, trimmed
    x_p = render_note(timbre=mt32rom.with_partials(tb, 1 << p.index), key=key, hold=hold)
    x_p = x_p[onset(x_p):]
    x_p = x_p[:trimmed_length(x_p)]
    n = len(x_p)
    # B: the synth loop at the level that, under the envelope, gives the synth render's level
    loop_at = a_s + int(0.3 * SR)
    seg = x_s[loop_at:loop_at + int(0.1 * SR)]
    cyc = (np.frombuffer(s.loop.data, dtype=np.uint8).astype(np.float64) - 128) / 126
    e_at = float(e[min(len(e) - 1, int(0.35 * SR))]) or 1.0
    b_data = cyc * (np.sqrt(np.mean(seg ** 2)) / (np.sqrt(np.mean(cyc ** 2)) or 1.0)) / e_at
    a, rate, size, cut, lost = oneshot_wave(x_p, e[:n], HEADROOM * float(np.max(np.abs(b_data))), f0, key)
    peak = max(float(np.max(np.abs(a))), float(np.max(np.abs(b_data)))) or 1.0
    a_bytes = to_doc(a, peak).ljust(size, bytes([128]))
    log(f"    {s.spec['name']:<15} rom attack: PCM {p.wave + 1} (partial {p.index + 1}) {n / SR * 1000:.0f} ms "
        f"to -{TRIM_DB:.0f} dB, {size} B at {rate:.0f} Hz{' (cut)' if cut else ''}, flattened by partial "
        f"{q.index + 1}'s envelope ({100 * lost:.0f} % of its energy missing: {MAX_BOOST:g}x boost cap, "
        f"{HEADROOM:g}x loop-peak limit), envelope attack {'instant' if instant else f'rate {env[1]}'}")
    return replace(s, attack=Wave(s.attack.name, a_bytes), loop=Wave(s.loop.name, to_doc(b_data, peak)),
                   rate=rate, env=env, rom_partials=(p.index, None))


def oneshot_wave(x: np.ndarray, e: np.ndarray, limit: float, f0: float, key: int) -> tuple[np.ndarray, float, int, bool, float]:
    """(wave, stored rate, its power-of-two size, cut, energy share lost to flattening) of a
    one-shot `x` (Munt, at SR) flattened by envelope `e` (0-1, at SR): stored at ATTACK_RATE,
    lower if it won't fit MAX_ATTACK_BYTES (not below 20 x f0, nor below MIDI Synth's lowest
    tuning at `key`); a cut one fades over its last 10 %."""
    from scipy.signal import resample

    from . import midisynth_tuning as dt
    n = len(x)
    y, lost = flattened(x, e[:n], limit)
    rate = min(ATTACK_RATE, max(MAX_ATTACK_BYTES * SR / n, 20 * f0))
    for _ in range(3):              # no slower than MIDI Synth's lowest tuning (octave 0) plays at `key`
        dur = min(n / SR, MAX_ATTACK_BYTES / rate)
        k = max(1, int(dur * rate))
        code = (max(256, 1 << (k - 1).bit_length()) // 256).bit_length() - 1
        lowest = dt.bytes_per_second(key, -4.0, code) * 1.001
        if rate >= lowest:
            break
        rate = lowest
    a = resample(y[:int(dur * SR)], k)
    cut = dur < (n - 1) / SR            # (not by a rounding error: a rate slowed to fit holds it all)
    if cut:
        f = max(1, k // 10)
        a[-f:] *= np.linspace(1, 0, f)
    return a, rate, max(256, 1 << (k - 1).bit_length()), cut, lost


def lone_oneshot(t: mt32rom.Timbre, mask: int, table) -> mt32rom.Partial | None:
    """The PCM partial when generator `mask` plays one PCM one-shot alone (no synth partial, no
    other PCM: plans/midisynth-rom-all.md R1), else None."""
    ps = [q for q in t.partials if (mask >> q.index) & 1]
    if len(ps) != 1 or not ps[0].pcm or table[ps[0].wave].loop:
        return None
    return ps[0]


def rom_oneshot(m: dict, tb: bytes, mask: int, s, ctrl: mt32rom.ControlRom, render_note, hold: float,
                log=print, instant: bool = True):
    """`s` (an msbank part's Melodic, its envelope already the ROM's) as one whole one-shot
    (OscConfig 2, `rom_oneshots`, plans/midisynth-rom-all.md R1): osc A plays Munt's render of
    the PCM partial alone, from its onset to TRIM_DB below its peak, with the TVP's pitch
    envelope in it, divided by the generator's own ROM envelope so their product is the render
    (boost capped); osc B is silent. None when the part isn't a lone PCM one-shot. `instant`:
    the envelope's attack at rate 31, as rom_attack."""
    from .audio import onset
    from .midisynth_render import envelope_curve
    t = mt32rom.Timbre.unpack(tb)
    p = lone_oneshot(t, mask, ctrl.pcm_table())
    if p is None:
        return None
    key = m["key"]
    env = bytearray(s.env)
    if instant:
        env[1] = 31
    env = bytes(env)
    e = envelope_curve(env, hold, hold + 2.5, fs=SR) / 127
    x = render_note(timbre=mt32rom.with_partials(tb, mask), key=key, hold=hold)
    x = x[onset(x):]
    x = x[:trimmed_length(x)]
    n = len(x)
    f0 = 440 * 2 ** ((key - 69 + p.coarse + p.fine / 100) / 12)
    a, rate, size, cut, lost = oneshot_wave(x, np.pad(e, (0, max(0, n - len(e)))),
                                            HEADROOM * float(np.max(np.abs(x))), f0, key)
    a_bytes = to_doc(a, float(np.max(np.abs(a))) or 1.0).ljust(size, bytes([128]))
    log(f"    {s.spec['name']:<15} rom one-shot: PCM {p.wave + 1} (partial {p.index + 1}) {n / SR * 1000:.0f} ms "
        f"to -{TRIM_DB:.0f} dB, {size} B at {rate:.0f} Hz{' (cut)' if cut else ''}, flattened by its own envelope "
        f"({100 * lost:.0f} % of its energy missing), envelope attack {'instant' if instant else f'rate {env[1]}'}")
    return replace(s, attack=Wave(s.attack.name, a_bytes), rate=rate, env=env, rom_partials=(p.index, None))
