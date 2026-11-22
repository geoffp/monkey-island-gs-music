# SPDX-License-Identifier: GPL-3.0-or-later
"""Beating from two detuned one-cycle loops (migs.msdetuned): partial groups from the ROM,
static pitches, the detune and start phase against Munt's movement, and the instrument."""

import math

import numpy as np
import pytest

from migs import midisynth_tuning as dt
from migs import msdetuned as md
from migs import msstereorender as sr
from migs import mt32rom as mr
from migs.docram import SILENCE, Wave, allocate, ram_image
from migs.docsim import key_hz
from migs.midisynth import ENVELOPE_SIZE, INSTRUMENT_SIZE
from migs.msstereo import LEFT, RIGHT
from migs.munt import SR

from test_mt32rom import common, partial

GEN2 = INSTRUMENT_SIZE // 2


def timbre(fines=(50, 60), s12=0, s34=0, coarses=None, sustain=40, keyfollow=11) -> bytes:
    """A timbre whose partials (as many as `fines`) are synth waves at those ROM fine values
    (50 = in tune) and `coarses` (36 = the key)."""
    coarses = coarses or [36] * len(fines)
    ps = []
    for c, f in zip(coarses, fines):
        p = bytearray(partial(coarse=c, fine=f))
        p[2] = keyfollow
        p[57] = sustain
        ps.append(bytes(p))
    mute = (1 << len(ps)) - 1
    return common(s12=s12, s34=s34, mute=mute) + b"".join(ps + [partial()] * (4 - len(ps)))


def test_folded_cents():
    assert md.folded(5) == 5 and md.folded(-5) == 5
    assert md.folded(1203) == pytest.approx(3) and md.folded(-1197) == pytest.approx(3)
    assert md.folded(700) == 500


def test_two_detuned_partials_are_the_groups():
    t = mr.Timbre.unpack(timbre((55, 45)))          # +5 and -5 cents
    g = md.beat_groups(t)
    assert (g.a, g.b, g.rom_cents) == (0b01, 0b10, -10)


def test_in_tune_partials_dont_beat_and_far_ones_neither():
    assert md.beat_groups(mr.Timbre.unpack(timbre((50, 50)))) is None
    assert md.beat_groups(mr.Timbre.unpack(timbre((50, 50), coarses=[36, 37]))) is None    # a semitone
    assert md.beat_groups(mr.Timbre.unpack(timbre((50, 53), coarses=[36, 48]))) is not None  # an octave + 3 cents


def test_partials_that_die_away_or_dont_follow_the_key_dont_beat():
    assert md.beat_groups(mr.Timbre.unpack(timbre((55, 45), sustain=0))) is None
    assert md.beat_groups(mr.Timbre.unpack(timbre((55, 45), keyfollow=6))) is None


def test_others_join_the_nearer_group_and_attack_partials_are_dropped():
    # pair 1: +5 / -4 cents (structure 1); pair 2: a partial at -3 cents, one that dies away
    tb = bytearray(timbre((55, 46, 47, 50)))
    tb[mr.COMMON_SIZE + 3 * mr.PARTIAL_SIZE + 57] = 0
    g = md.beat_groups(mr.Timbre.unpack(bytes(tb)))
    assert (g.a, g.b, g.dropped) == (0b0001, 0b0110, 0b1000)


def test_a_ring_modulated_pair_stays_together():
    t = mr.Timbre.unpack(timbre((50, 50, 55, 45), s12=1))     # structure 2: ring-modulated
    assert md.units(t) == [0b0011, 0b0100, 0b1000]


def test_table_holds_enough_periods_for_a_fifth():
    t = mr.Timbre.unpack(timbre((50, 50), coarses=[36, 43]))      # the key and a fifth above
    lead = t.partials[0]
    assert md.table_periods(t, 0b11, lead) == 2
    assert md.table_periods(t, 0b01, lead) == 1
    t = mr.Timbre.unpack(timbre((50, 50), coarses=[36, 48]))      # an octave: one period
    assert md.table_periods(t, 0b11, lead) == 1


def test_static_hz_to_a_fraction_of_a_cent():
    f = 441.37
    x = np.sin(2 * np.pi * f * np.arange(2 * SR) / SR)
    assert 1200 * math.log2(md.static_hz(x, 440.0) / f) == pytest.approx(0, abs=0.05)


def test_encode_pair_is_exact_in_steps():
    a, b = md.encode_pair(1.0, -6)
    assert (dt.decode(*b) - dt.decode(*a)) * 12 * dt.FINE_STEPS == pytest.approx(-6)
    a, b = md.encode_pair(0.5, -768 - 4)                          # an octave and 4 steps below
    assert (dt.decode(*b) - dt.decode(*a)) * 12 * dt.FINE_STEPS == pytest.approx(-772)


def test_cut_loop_starts_where_the_note_does():
    """Cut a whole number of periods after sample 0, a sine that starts at phase 0 gives a
    loop that starts at phase 0."""
    f = 437.0
    x = np.sin(2 * np.pi * f * np.arange(SR) / SR)
    tab = md.cut_loop(x, f, 1, 256)
    assert abs(tab[0]) < 0.03 and tab[3] > 0
    assert np.corrcoef(tab, np.sin(2 * np.pi * np.arange(256) / 256))[0, 1] > 0.999


# ---------------------------------------------------------------------------
# A whole instrument from a fake Munt: each partial a sine at its ROM pitch

def fake_render(base: bytes, left: float = 8 / 14, lfo_hz: float = 0.0):
    """render_note: the partials the timbre's mute byte leaves, each a sine at its ROM pitch
    from phase 0 at sample 0, panned `left`; with `lfo_hz`, the full render (a preset,
    program > 0) wobbles the second partial's pitch +-15 cents at that rate (an LFO)."""
    def render_note(program, key, hold, timbre=None, pan=64, stereo=False):
        tb = timbre if timbre is not None else base
        t = mr.Timbre.unpack(tb)
        n = int((hold + 0.5) * SR)
        tt = np.arange(n) / SR
        x = np.zeros(n)
        for q in t.partials:
            f = key_hz(key) * 2 ** ((q.coarse * 100 + q.fine) / 1200)
            ph = 2 * np.pi * f * tt
            if lfo_hz and timbre is None and q.index == 1:
                ph += 2 * np.pi * f * (2 ** (15 / 1200) - 1) * np.sin(2 * np.pi * lfo_hz * tt) / (2 * np.pi * lfo_hz)
            x += 0.2 * np.sin(ph)
        x *= np.minimum(tt / 0.01, 1.0) * np.where(tt < hold, 1.0, np.exp(-(tt - hold) / 0.05))
        return np.stack([left * x, (1 - left) * x], axis=1) if stereo else x
    return render_note


M = {"name": "Organ", "program": 9, "key": 69, "slot": 1}


def build(tb, render_note, m=M, split=False):
    t = mr.Timbre.unpack(tb)
    g = md.beat_groups(t)
    snd = md.sample(m, 72, g, t, tb, render_note, 2.0, split)
    silence = Wave("Silence", bytes([SILENCE]) * 256)
    waves = [silence, *snd.waves]
    pages = allocate(waves, 2, 255)
    return snd, snd.instrument(pages, snd.loudness, (pages["Silence"], 0, 0, 4, 0, 0)), ram_image(waves, pages)


def beat_line(y: np.ndarray, fs: float) -> float:
    from scipy.signal import resample
    r = resample(y, int(len(y) * SR / fs))
    f, s = md.track_spectrum(md.level_track(r, md.onset(r), (0.5, 3.9)))
    return float(f[int(np.argmax(s))])


def test_two_loops_beat_at_the_detune_on_both_sides():
    tb = timbre((55, 45))                                         # 10 cents apart: 2.54 Hz at A4
    snd, inst, ram = build(tb, fake_render(tb))
    assert snd.steps == round(-10 / md.FINE_CENTS)
    raw = inst.raw
    wl1, wl2 = raw[ENVELOPE_SIZE:ENVELOPE_SIZE + 16], raw[GEN2 + ENVELOPE_SIZE:GEN2 + ENVELOPE_SIZE + 16]
    assert wl1[1] == wl2[1] == md.OSC_FREE                        # both oscillators loop
    assert (wl1[2], wl2[2]) == (LEFT, RIGHT)
    assert wl1[4] != wl1[10] and wl1[4:6] == wl2[4:6] and wl1[10:12] == wl2[10:12]   # two waves, shared
    assert wl1[6] / wl2[6] == pytest.approx(8 / 6, rel=0.08)      # the channels' levels
    steps = round((dt.decode(*wl1[13:16]) - dt.decode(*wl1[7:10])) * 12 * dt.FINE_STEPS)
    assert steps == snd.steps
    y = sr.render_sides(raw, ram, 69, 4.0, 4.3)
    want = abs(snd.loops[0].hz * (2 ** (snd.steps * md.FINE_CENTS / 1200) - 1))
    for c in (0, 1):
        assert beat_line(y[:, c], dt.DOC_RATE) == pytest.approx(want, abs=0.15)
        assert sr.doc_swing(y[:, c], 0.5, 3.9) > 10                # two equal partials: deep
    # and at another key, the beat follows the pitch, as a detune's does
    y = sr.render_sides(raw, ram, 81, 4.0, 4.3)
    assert beat_line(y[:, 0], dt.DOC_RATE) == pytest.approx(2 * want, abs=0.3)


def test_a_munt_that_beats_faster_picks_a_wider_detune_but_no_more_than_twice():
    tb = timbre((53, 47))                                         # 6 cents apart: 1.5 Hz at A4
    snd = build(tb, fake_render(tb))[0]
    static = round(-6 / md.FINE_CENTS)
    assert snd.steps == static
    la, lb = snd.loops
    gains = (1.0, 1.0)

    def munt(cents, seconds=2.5):
        hz = la.hz * 2 ** (cents / 1200)
        y = md.synth([(la.table, la.hz / la.periods, 1.0), (lb.table, hz / lb.periods, 1.0)], seconds)
        return {69: (y, 0)}

    # Munt beats as a 12-cent detune would (an LFO, say): the search widens to it
    steps, sc, st_sc = md.choose_detune(snd.loops, gains, munt(-12), 69)
    assert steps == round(-12 / md.FINE_CENTS) and sc > st_sc + md.KEEP_STATIC
    # 30 cents is past twice the static detune: capped
    steps = md.choose_detune(snd.loops, gains, munt(-30), 69)[0]
    assert abs(steps) <= 2 * abs(static) + 1
    # Munt beating as the static detune does: kept
    assert md.choose_detune(snd.loops, gains, munt(-6.25), 69)[0] == static


def test_a_mix3_pair_panned_apart_plays_each_loop_on_its_own_side():
    tb = timbre((55, 45))

    def render_note(program, key, hold, timbre=None, pan=64, stereo=False):
        x = fake_render(tb)(program, key, hold, timbre=timbre)
        t = mr.Timbre.unpack(timbre if timbre is not None else tb)
        if not stereo:
            return x
        # partial 1 all left, partial 2 all right (mix 3 at the centre)
        one = [fake_render(mr.with_partials(tb, 1 << q.index))(program, key, hold, timbre=mr.with_partials(tb, 1 << q.index))
               for q in t.partials]
        lr = [sum(o for o, q in zip(one, t.partials) if q.index == side) for side in (0, 1)]
        return np.stack([np.asarray(lr[0]) + 0 * x, np.asarray(lr[1]) + 0 * x], axis=1)

    snd, inst, ram = build(tb, render_note, split=True)
    raw = inst.raw
    wl1, wl2 = raw[ENVELOPE_SIZE:ENVELOPE_SIZE + 16], raw[GEN2 + ENVELOPE_SIZE:GEN2 + ENVELOPE_SIZE + 16]
    silence_page = min(p for p in (wl1[4], wl1[10], wl2[4], wl2[10]))
    assert wl1[4] != silence_page and wl1[10] == silence_page     # left: A only (B's would be under QUIET_VOLUME)
    assert wl2[4] == silence_page and wl2[10] != silence_page     # right: B only
    y = sr.render_sides(raw, ram, 69, 4.0, 4.3)
    assert all(sr.doc_swing(y[:, c], 0.5, 3.9) < 2.0 for c in (0, 1))    # no side beats alone, as on the MT-32
    assert sr.doc_swing(y.sum(axis=1), 0.5, 3.9) > 10                  # together they do


def test_the_start_phase_follows_munt():
    """A Munt whose second partial starts half a cycle late (a pitch envelope, say): B's loop
    is turned so the voice's beat lines up with Munt's from the start."""
    tb = timbre((55, 45))
    base = fake_render(tb)

    def late(program, key, hold, timbre=None, pan=64, stereo=False):
        t = mr.Timbre.unpack(timbre if timbre is not None else tb)
        if timbre is not None or len(t.partials) < 2:
            return base(program, key, hold, timbre=timbre, pan=pan, stereo=stereo)
        a = base(program, key, hold, timbre=mr.with_partials(tb, 1), pan=pan, stereo=stereo)
        b = -base(program, key, hold, timbre=mr.with_partials(tb, 2), pan=pan, stereo=stereo)
        return a + b

    import re

    def turned(render_note):
        snd = build(tb, render_note)[0]
        turn, ph, ph0 = re.search(r"turned (\d+)/16 \(level-track correlation ([-+.\d]+), unturned ([-+.\d]+)",
                                  snd.note).groups()
        return int(turn), float(ph), float(ph0)

    plain, lt = turned(base), turned(late)
    assert plain[0] in (15, 0, 1) and plain[1] > 0.8                   # in phase from the cut
    assert lt[2] < 0 < lt[1] - 0.5                                     # unturned it beats against Munt
    assert 5 <= (lt[0] - plain[0]) % 16 <= 11                          # about half a cycle


def test_msbank_needs_stereo_render_for_detuned(capsys):
    from migs import msbank
    with pytest.raises(SystemExit):
        msbank.main(["--detuned", "x.mid", "-o", "/nonexistent"])
    assert "--detuned needs --stereo-render" in capsys.readouterr().err


def test_stereo_render_without_long_loops_keeps_one_cycle():
    from test_msstereorender import M as SM, beating, fake_render as sr_fake
    snd = sr.sample(SM, 72, sr_fake(beating), 2.0, split=False, long_loops=False)
    assert all(s.seam is None for s in snd.sides)
