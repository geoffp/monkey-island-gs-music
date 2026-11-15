# SPDX-License-Identifier: GPL-3.0-or-later
"""The offline MIDI Synth note model (migs.midisynth_render)."""

import numpy as np
import pytest

from migs import midisynth_render as mr
from migs import midisynth_tuning as dt
from migs.docram import DOC_RATE
from migs.midisynth import Instrument, envelope, wavelist

FLAT = envelope(attack=(127, 31), decay1=(127, 31), decay2=(127, 31), sustain=127, decay3_rate=31,
                release1=(0, 20), release2=(0, 31), release3_rate=31)
OFF = envelope(attack=(0, 31), decay1=(0, 31), decay2=(0, 31), sustain=0, decay3_rate=31,
               release1=(0, 31), release2=(0, 31), release3_rate=31)


def ram_with(pages: dict[int, bytes]) -> bytes:
    r = bytearray([128]) * 65536
    for p, d in pages.items():
        r[p * 256:p * 256 + len(d)] = d
    return bytes(r)


def square(n=256):
    return bytes([200] * (n // 2) + [56] * (n // 2))


def test_a_single_cycle_loop_plays_at_the_key_pitch():
    tune = dt.encode(dt.single_cycle_tuning(1.0))
    inst = Instrument.build("t", (FLAT, [wavelist(127, 0, (2, 0, 127, *tune), (2, 0, 0, *tune))]),
                            (OFF, [wavelist(127, 0, (2, 0, 0, *tune), (2, 0, 0, *tune))]))
    y = mr.render_note(inst.raw, ram_with({2: square()}), 69, 0.5, 0.5)
    f = np.fft.rfftfreq(len(y), 1 / DOC_RATE)[np.argmax(np.abs(np.fft.rfft(y)))]
    assert f == pytest.approx(440, rel=0.01)


def test_swap_mode_plays_the_attack_once_then_the_loop():
    att = bytes([250]) * 2048                     # 2 KB at 26320/s: sample mode, plays ~0.078 s
    tune_a = dt.encode(dt.tuning_for(DOC_RATE, 60, 3))
    tune_l = dt.encode(dt.single_cycle_tuning(1.0))
    inst = Instrument.build("t", (FLAT, [wavelist(127, 3, (8, 3, 127, *tune_a), (2, 0, 127, *tune_l))]))
    y = mr.render_note(inst.raw, ram_with({2: square(), 8: att}), 60, 0.5, 0.3)
    k = int(2048 * 0.99)
    assert np.all(y[:k] > 0.9) and np.ptp(y[int(0.2 * DOC_RATE):]) > 1      # attack level, then the square


def test_envelope_ramps_and_release():
    env = envelope(attack=(127, 20), decay1=(64, 20), decay2=(64, 31), sustain=64, decay3_rate=31,
                   release1=(0, 20), release2=(0, 31), release3_rate=31)
    e = mr.envelope_curve(env, hold=1.0, seconds=1.5, fs=1000)
    up = dt.ENVELOPE_RATE_SECONDS[20]
    assert e[int(up * 1000)] == pytest.approx(127, abs=2)
    assert e[900] == pytest.approx(64, abs=1)
    assert e[1000 + int(up * 64 / 127 * 1000) + 5] == pytest.approx(0, abs=1)


def test_above_every_top_key_is_silent():
    inst = Instrument.build("t", (FLAT, [wavelist(60, 0, (2, 0, 127, 4, 0, 0), (2, 0, 0, 4, 0, 0))]))
    assert not mr.render_note(inst.raw, ram_with({2: square()}), 61, 0.2, 0.2).any()
