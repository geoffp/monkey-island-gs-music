# SPDX-License-Identifier: GPL-3.0-or-later
"""The MT-32 TVA model (migs.mt32tva): Munt's envelope rules on synthetic timbres, and the
MIDI Synth envelope fitted to a contour."""

import numpy as np
import pytest

from migs import msbank as mb
from migs import mt32tva as tv
from migs import midisynth_tuning as dt
from migs.mt32bank import MIN_RELEASE_RATE

from test_mt32rom import common, partial


def tva(time=(0, 0, 0, 0, 30), levels=(100, 100, 100, 100), level=100, velo=50, keyfollow=0, velo_time=0):
    return tv.Tva(level, velo, 0, 12, 0, 12, keyfollow, velo_time, tuple(time), tuple(levels), 0)


def amp(t: tv.Tva, hold=1.0, seconds=2.0, sustain=True, key=60, velocity=100):
    return tv.amp_curve(tv.tva_points(t, key, velocity, hold, sustain, seconds), int(seconds * tv.SR))


def test_tables_match_munt():
    assert tv.ENV_LOG_TIME[0] == 64 and tv.ENV_LOG_TIME[1] == 64 and tv.ENV_LOG_TIME[2] == 72
    assert tv.ENV_LOG_TIME[255] == 128
    assert tv.LEVEL_TO_AMP_SUB[100] == 0 and tv.LEVEL_TO_AMP_SUB[0] == 255
    assert tv.MASTER_VOL_SUB[100] == 0


def test_ramp_step_is_about_two_to_the_increment_over_8():
    # LA32Ramp.cpp: EXP2F(((increment & 0x7F) + 24) / 8.0f), one more when descending
    for inc in (8, 40, 64, 100, 127):
        assert tv.ramp_step(inc) == pytest.approx(2 ** ((inc + 24) / 8), rel=0.01, abs=1)
        assert tv.ramp_step(inc | 0x80) == tv.ramp_step(inc) + 1
    assert tv.ramp_step(0) == 0


def test_basic_amp_subtracts_level_and_velocity():
    assert tv.basic_amp(tva(level=100), 60, 100) == 155        # velocity sensitivity 50: none
    assert tv.basic_amp(tva(level=0), 60, 100) == 0
    soft, loud = tv.basic_amp(tva(velo=100), 60, 20), tv.basic_amp(tva(velo=100), 60, 127)
    assert loud - soft == pytest.approx((127 - 20) * 50 / 64, abs=1)   # (velocity - 64) * (sens - 50) / 64


def test_a_segment_takes_about_4_ms_times_two_to_the_time_over_8_whatever_its_depth():
    # increment = ENV_LOG_TIME[depth] - time: about 2^(7 + T/8) samples for any depth
    for depth in (20, 100):
        a = amp(tva(time=(40, 0, 0, 0, 30), levels=(100, 100, 100, 100)), seconds=1.0) if depth == 100 else \
            amp(tva(time=(40, 0, 0, 0, 30), levels=(depth, depth, depth, depth)), seconds=1.0)
        top = 155 + depth
        reach = int(np.argmax(a >= top - 0.01))
        assert reach == pytest.approx(2 ** (7 + 40 / 8), rel=0.15)


def test_sustain_holds_until_note_off_then_releases_to_zero():
    a = amp(tva(levels=(100, 100, 100, 90)), hold=1.0)
    assert a[int(0.9 * tv.SR)] == pytest.approx(245, abs=0.01)
    assert a[int(1.5 * tv.SR)] < a[int(1.01 * tv.SR)] < 245 and a[-1] == 0


def test_a_zero_last_level_ends_the_partial_and_no_sustain_ignores_note_off():
    a = amp(tva(time=(0, 0, 0, 20, 30), levels=(100, 100, 100, 0)), hold=1.5)
    assert a[int(0.5 * tv.SR)] == 0
    # no-sustain: the release starts at the end of phase 4, not at note-off
    a1 = amp(tva(time=(0, 0, 0, 0, 60)), hold=0.2, sustain=False)
    a2 = amp(tva(time=(0, 0, 0, 0, 60)), hold=0.9, sustain=False)
    assert np.array_equal(a1, a2)


def test_amp_is_16_units_an_octave():
    assert tv.amp_to_linear(np.array([255.0]))[0] == pytest.approx(1.0)
    assert tv.amp_to_linear(np.array([239.0]))[0] == pytest.approx(0.5)
    assert tv.amp_to_linear(np.array([0.0]))[0] == 0.0


def test_a_straight_segment_costs_nothing():
    c = tv._seg_cost(np.linspace(0, 10, 11))
    assert c[0, 10] == pytest.approx(0, abs=1e-9) and c[3, 2] == np.inf
    assert tv._seg_cost(np.array([0.0, 2.0, 0.0]))[0, 2] == pytest.approx(4.0)


def test_fit_follows_the_contour_to_its_sustain():
    fs, hold = tv.SR, 1.0
    t = np.arange(int(2.0 * fs)) / fs
    c = np.interp(t, [0, 0.1, 0.4, hold, hold + 0.05], [0, 1, 0.5, 0.5, 0])
    e = tv.fit_rom_envelope(c, hold)
    assert e[0] == round(0.95 * 127) and e[1] == dt.segment_rate(0, e[0], 0.095)   # to -0.45 dB of the peak
    assert e[6] == 64                                       # sustain at the held level
    assert e[9] >= MIN_RELEASE_RATE


def test_a_sound_that_dies_ends_at_its_audible_end():
    fs, hold = tv.SR, 1.0
    t = np.arange(int(2.0 * fs)) / fs
    c = np.exp(-t / 0.1)                                    # -20 dB after 0.23 s
    e = tv.fit_rom_envelope(c, hold)
    assert e[6] == 0                                        # sustain 0: the voice frees itself
    from migs.midisynth_render import envelope_curve
    over = np.nonzero(envelope_curve(e, hold, 2.0, 1000) <= 0)[0]
    assert over[0] / 1000 == pytest.approx(0.23, abs=0.06)  # where it falls below -20 dB


def test_partial_curves_add_as_power_in_a_part():
    tb = common(s12=0, s34=0, mute=0b0011) + partial() + partial() + partial() + partial()
    one = tv.part_curve(tb, 0b0001, 60, 0.5, 1.0, None)
    two = tv.part_curve(tb, 0b0011, 60, 0.5, 1.0, None)
    assert two[1000] == pytest.approx(one[1000] * np.sqrt(2))


def test_rom_enveloped_replaces_each_generators_envelope(monkeypatch):
    from migs.mt32bank import Melodic
    calls = []
    monkeypatch.setattr(tv, "rom_envelope", lambda tb, mask, key, hold, pcm, velocity=100, release_db=None: calls.append(mask) or bytes([mask] * 16))

    class Ctrl:
        def timbre_bytes(self, n):
            return b"t"
    mel = lambda: Melodic({"name": "x"}, None, None, 1.0, 1.0, bytes(16), 1.0, 1.0)
    parts = [mb.Part(0b0011, mel()), mb.Part(0b0100, mel())]
    got = mb.rom_enveloped({"program": 5, "key": 60}, parts, Ctrl(), None, 2.0, log=lambda s: None)
    assert calls == [0b0011, 0b0100] and [p.s.env[0] for p in got] == [3, 4]
    assert mb.rom_enveloped({"program": 130, "key": 60}, parts, Ctrl(), None, 2.0) is parts


def test_a_release_tail_follows_an_exponential_fade_to_its_floor():
    from migs.midisynth_render import envelope_curve, DOC_RATE
    mt32tva = tv
    sr, hold = mt32tva.SR, 0.3
    t = np.arange(int(1.5 * sr)) / sr
    curve = np.where(t < hold, 1.0, 10 ** (-25 * (t - hold) / 20 / 0.1))      # -25 dB per 100 ms after note-off
    one = mt32tva.fit_rom_envelope(curve, hold)
    tail = mt32tva.fit_rom_envelope(curve, hold, release_db=-40)
    assert one[8] == 0 and tail[8] > tail[10] >= 1                            # two breakpoints on the way down
    lc = envelope_curve(tail, hold, 1.0)
    o = int(hold * DOC_RATE)
    db = lambda s: 20 * np.log10(max(lc[o + int(s * DOC_RATE)] / lc[o], 1e-9))
    assert abs(db(0.08) + 20) < 4 and abs(db(0.12) + 30) < 5                  # on the fade, not cut at -20 dB
    assert db(0.25) < -60                                                      # and over by its floor
