# SPDX-License-Identifier: GPL-3.0-or-later
"""MIDI Synth instruments from Munt's stereo render (migs.msstereorender): generator 1 the
left channel, generator 2 the right, and long loops that keep a sound's beating."""

import numpy as np
import pytest

from migs import msstereorender as sr
from migs.docram import SILENCE, Wave, allocate, ram_image
from migs.midisynth import ENVELOPE_SIZE, INSTRUMENT_SIZE
from migs.munt import SR, _note_file
from migs.msstereo import LEFT, RIGHT
from migs.ntpsong import Note

from test_mt32rom import common, partial

F0 = 440.0
BEAT_HZ = 1.6


def beating(seconds: float, depth: float = 0.6) -> np.ndarray:
    """A note at F0 whose two partials beat at BEAT_HZ (an organ's detuned pair), with a fast
    rise and 0.2 s of silence before it."""
    t = np.arange(int(seconds * SR)) / SR
    x = 0.3 * np.sin(2 * np.pi * F0 * t) + 0.3 * depth * np.sin(2 * np.pi * (F0 + BEAT_HZ) * t)
    x *= np.minimum(t / 0.02, 1.0)
    return np.concatenate([np.zeros(int(0.2 * SR)), x])


def steady(seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    x = 0.3 * np.sin(2 * np.pi * F0 * t) + 0.1 * np.sin(2 * np.pi * 2 * F0 * t)
    return np.concatenate([np.zeros(int(0.2 * SR)), x * np.minimum(t / 0.02, 1.0)])


def fake_render(source, left=8 / 14, split=False):
    """render_note for `sample`: the note held `hold` s (+ a 0.3 s release), panned `left`;
    `split`: the right channel plays a different sound (a mix-3 structure)."""
    def render_note(program, key, hold, pan, stereo):
        x = source(hold + 0.5)
        n = int((hold + 0.2) * SR)
        x[n:] *= np.exp(-np.arange(len(x) - n) / (0.05 * SR))
        r = steady(hold + 0.5) if split else x
        return np.stack([left * x, (1 - left) * r], axis=1)
    return render_note


M = {"name": "Organ", "program": 9, "key": 69, "slot": 1}


def test_swing_is_the_level_movement_not_a_decay():
    a = int(0.2 * SR)
    assert sr.swing_db(beating(3.0), a, 0.5, 2.9) > 6
    assert sr.swing_db(steady(3.0), a, 0.5, 2.9) < 0.5
    t = np.arange(3 * SR) / SR
    decay = np.concatenate([np.zeros(a), np.sin(2 * np.pi * F0 * t) * np.exp(-t)])
    assert sr.swing_db(decay, a, 0.5, 2.9) < 1.0          # a straight dB line is taken out


def test_proportional_channels():
    x = beating(1.0)
    res, g = sr.proportional(8 / 14 * x, 6 / 14 * x)
    assert res < -100 and g == pytest.approx(8 / 6)
    assert sr.proportional(x, steady(1.0))[0] > -6


def test_seam_holds_whole_beat_cycles():
    x = beating(sr.LONG_HOLD)
    s = sr.find_seam(x, int(0.2 * SR), F0)
    assert s is not None and s.corr >= sr.SEAM_MIN
    cycles = s.length / SR * BEAT_HZ
    assert abs(cycles - round(cycles)) < 0.02 and round(cycles) >= 1
    assert s.length / SR <= sr.LOOP_SPAN[1]


def test_loop_sizes_keep_the_rate_in_range():
    s = sr.Seam(0, 0.625 * SR, 1.0)                          # one 1.6 Hz beat
    sizes = sr.loop_sizes(s, 60)
    assert sizes == [16384, 8192]                            # 26.2 and 13.1 kHz; 4096 B is under 8 kHz
    assert all(sr.min_loop_rate(60) <= n / 0.625 <= sr.LOOP_RATES[1] for n in sizes)
    # a high key can't play a slow sample-mode wave (its tuning would be under octave 0)
    assert sr.min_loop_rate(96) > sr.LOOP_RATES[0]
    assert 8192 not in sr.loop_sizes(sr.Seam(0, 0.9 * SR, 1.0), 96)


def built(snd):
    for s in snd.sides:
        s.make(snd.spec["key"])
    waves = [Wave("Silence", bytes([SILENCE]) * 256), *snd.waves]
    pages = allocate(waves, 2, 255)
    return snd.instrument(pages, snd.loudness), ram_image(waves, pages)


def test_beating_sound_shares_one_long_loop_and_keeps_its_beating_on_both_sides():
    snd = sr.sample(M, 72, fake_render(beating), 2.0, split=False)
    assert len(snd.sides) == 1 and snd.sides[0].seam is not None
    assert snd.shares == pytest.approx((8 / 14, 6 / 14), abs=0.01)
    sr.plan_loops([snd], [], 2, 255)
    assert snd.sides[0].is_long
    inst, ram = built(snd)
    raw = inst.raw
    gen2 = INSTRUMENT_SIZE // 2
    wl1, wl2 = raw[ENVELOPE_SIZE:ENVELOPE_SIZE + 16], raw[gen2 + ENVELOPE_SIZE:gen2 + ENVELOPE_SIZE + 16]
    assert (wl1[2], wl2[2]) == (LEFT, RIGHT)
    assert wl1[4:6] == wl2[4:6] and wl1[10:12] == wl2[10:12]            # the same waves
    assert wl1[11] == snd.sides[0].loop.size_code > 0                   # the long loop
    assert wl1[6] / wl2[6] == pytest.approx(8 / 6, rel=0.05)            # the channels' levels
    y = sr.render_sides(raw, ram, M["key"], 4.0, 4.3)
    src = sr.swing_db(beating(4.5), int(0.2 * SR), 0.5, 3.9)
    for c in (0, 1):
        assert sr.doc_swing(y[:, c], 0.5, 3.9) == pytest.approx(src, abs=1.5)


def test_one_cycle_loop_loses_the_beating():
    snd = sr.sample(M, 72, fake_render(beating), 2.0, split=False)
    snd.sides[0].seam = None                                            # as if no room for it
    sr.plan_loops([snd], [], 2, 255)
    inst, ram = built(snd)
    y = sr.render_sides(inst.raw, ram, M["key"], 4.0, 4.3)
    assert sr.doc_swing(y[:, 0], 0.5, 3.9) < 0.5 * sr.swing_db(beating(4.5), int(0.2 * SR), 0.5, 3.9)


def test_mix3_channels_get_waves_of_their_own():
    snd = sr.sample(M, 72, fake_render(beating, split=True), 2.0, split=True)
    assert [s.name for s in snd.sides] == ["Organ L", "Organ R"]
    assert snd.sides[0].seam is not None and snd.sides[1].seam is None  # only the left beats
    assert sr.sample(M, 72, fake_render(beating, split=True), 2.0).sides[1].name == "Organ R"   # by the residual


def test_plan_loops_shrinks_then_falls_back_to_one_cycle():
    a = sr.sample(M, 72, fake_render(beating), 2.0, split=False)
    b = sr.sample({**M, "name": "Organ 2", "slot": 2}, 72, fake_render(beating), 2.0, split=False)
    sr.plan_loops([a, b], [], 2, 255)
    assert a.sides[0].loop_bytes == b.sides[0].loop_bytes == sr.loop_sizes(a.sides[0].seam, 69)[0]
    taken = [64 * 256, 32 * 256, 16 * 256]               # 112 pages taken: the largest loop halves first
    sr.plan_loops([a, b], taken, 2, 255)
    got = sorted(s.loop_bytes for s in (a.sides[0], b.sides[0]))
    first = sr.loop_sizes(a.sides[0].seam, 69)[0]
    assert got[0] < first and got[0] > sr.LOOP_BYTES
    assert sr.fits([*taken, 2048, 2048, *got], 255, 2)
    sr.plan_loops([a, b], [128 * 256, 64 * 256, 32 * 256, 16 * 256], 2, 255)     # no room for a long loop
    assert all(not s.sides[0].is_long for s in (a, b))


class FakeRom:
    def __init__(self, s12, s34):
        self.raw = common(s12=s12 - 1, s34=s34 - 1, mute=0b1111) + partial() * 4

    def timbre_bytes(self, program):
        return self.raw


def test_only_mix3_structures_split_the_channels():
    assert sr.split_channels(FakeRom(3, 1), 9) is False     # Elec Org 2: PCM + synth, added
    assert sr.split_channels(FakeRom(8, 1), 27) is True     # Syn Brass4: structure 8 pans its partials apart
    assert sr.split_channels(FakeRom(1, 9), 1) is True
    assert sr.split_channels(FakeRom(1, 1), 200) is None    # a custom timbre: the render decides


def test_slots_panned_hard_keep_their_placement():
    spec = {"melodic": [{"slot": 1, "covers": [9]}, {"slot": 2, "covers": [13]}, {"slot": 3, "covers": [0]}]}
    notes = [Note(0, 1, 60, 100, 1, program=9), Note(0, 1, 60, 100, 1, program=9), Note(0, 1, 60, 100, 3, program=9),
             Note(0, 1, 60, 100, 2, program=13), Note(0, 1, 60, 100, 4, program=0)]
    pans = {1: 72, 2: 127, 3: 72, 4: 0}
    sp = sr.slot_pans(spec, notes, {}, pans)
    assert sp[1] == (pytest.approx(8 / 14), 72) and sp[2][0] == 1.0 and sp[3][0] == 0.0
    assert sr.chosen(spec, notes, {}, pans) == {1: 72}


def test_munt_note_file_carries_the_pan():
    mf = _note_file(9, 60, 1.0, 100, 100, pan=72)
    assert [m.value for m in mf.tracks[0] if m.type == "control_change" and m.control == 10] == [72]
