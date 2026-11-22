# SPDX-License-Identifier: GPL-3.0-or-later
"""The MI1 MIDI Synth bank builder's Munt-free parts: envelope fitting and the slot map."""

import tomllib

import numpy as np

from migs import midisynth_tuning as dt
from migs.mt32bank import MIN_RELEASE_RATE, SR, fit_envelope, map_toml


def _contour(levels_db, seconds):
    """A piecewise-linear (in dB) loudness envelope through (t, dB) points, at SR."""
    t = np.arange(int(seconds * SR)) / SR
    return 10 ** (np.interp(t, *zip(*levels_db)) / 20)


def test_a_held_sound_keeps_its_sustain_and_releases_promptly():
    env = _contour([(0, -60), (0.02, 0), (0.3, -3), (2.0, -3), (2.05, -40), (3.0, -80)], 3.0)
    e = fit_envelope(env, 0, int(2.0 * SR))
    attack_level, sustain = e[0], e[6]
    assert attack_level == 127 and 80 <= sustain <= 100          # -3 dB of linear 127 is 90
    assert e[9] >= MIN_RELEASE_RATE                              # release 1 rate
    assert e[8] == 0                                             # release 1 goes to silence


def test_a_decaying_sound_reaches_zero_by_itself_so_its_voice_frees():
    env = _contour([(0, -60), (0.01, 0), (0.6, -30), (2.0, -70)], 2.5)
    e = fit_envelope(env, 0, int(2.0 * SR))
    assert e[6] == 0                                             # sustain 0: the voice ends at its decay
    assert dt.ENVELOPE_RATE_SECONDS[e[7]] < 13                   # and gets there (decay 3 isn't the slowest)


def test_levels_stay_at_most_127_when_the_contour_peaks_late():
    # a swell whose peak comes in the last 0.6 s and a louder moment just after note-off (as
    # msstereorender's loop-averaged contour beside the raw one): the sustain window reaches
    # past note-off, which once read 129 (MI160 Fantasy)
    env = _contour([(0, -60), (0.3, -3), (1.6, 0), (2.0, 0), (2.03, 2), (2.06, 2), (2.1, -40), (3.0, -80)], 3.0)
    e = fit_envelope(env, 0, int(2.0 * SR))
    assert max(e[0:12:2]) <= 127 and e[6] == 127


def test_envelope_refuses_levels_midisynth_cant_take():
    import pytest
    from migs.midisynth import envelope
    with pytest.raises(ValueError):
        envelope(decay2=(129, 3))
    with pytest.raises(ValueError):
        envelope(release1=(0, 32))
    assert len(envelope(sustain=127)) == 16


def test_map_toml_is_what_mid2seq_reads():
    m = tomllib.loads(map_toml("config/games/monkey/mt32sounds.toml", {9: 2, 13: 2}, {36: [0, 40], 38: [0, 42]}))
    assert m["programs"] == {"9": 2, "13": 2} and m["drums"]["38"] == [0, 42]
    m = tomllib.loads(map_toml("x", {9: 2}, {}, {4: 12}))
    assert m["key_shift"] == {"4": 12}


def _drum(name, size, rate, offsets, seconds=0.2):
    from migs.docram import Wave
    from migs.mt32bank import Drum
    n = 256 << size
    src = np.sin(np.arange(int(SR * seconds)) * 0.3)
    return Drum({"name": name, "bytes": n, "slot": 0}, Wave(name, bytes([128]) * n), rate, offsets, 1.0, seconds, src)


def test_kit_zones_start_at_key_36_and_take_the_keys_below_their_top_key():
    # MIDI Synth sounds keys below 36 an octave or more up and runs their decays instantly, and a
    # zone plays the keys below its TopKey (docs/iigs-midisynth.md "Measured: keys outside 36-96")
    from migs.midisynth import Bank, Instrument
    from migs.mt32bank import kit_instrument, kit_layout
    kick, toms, hat = _drum("Kick", 3, 8000, {36: 0}), _drum("Tom", 3, 8000, {41: -3, 45: 0, 48: 4}), \
        _drum("Hat", 2, 20000, {42: 0})
    layout = kit_layout(0, [kick, toms, hat])
    drums = {}
    inst, _, _ = kit_instrument(0, layout, {"Kick": 4, "Tom": 12, "Hat": 20}, lambda z: 100, (3, 0, 0, 4, 0, 0), drums)
    assert min(k for _, k in drums.values()) == 36
    assert all(36 <= k <= 96 for _, k in drums.values())
    for rhythm, (_, key) in drums.items():           # every rhythm key lands in its own wave's zone
        wl = inst.gen1_wavelists()[inst.zone_index(key)]
        name = {36: "Kick", 41: "Tom", 45: "Tom", 48: "Tom", 42: "Hat"}[rhythm]
        assert wl.addr_a == {"Kick": 4, "Tom": 12, "Hat": 20}[name], rhythm
    assert len({inst.zone_index(k) for _, k in drums.values()}) == 3


def test_a_kit_wave_too_slow_for_its_key_is_resampled_faster():
    from migs import midisynth_tuning as mt
    from migs.mt32bank import _key_max, kit_layout
    # 1 KB single-cycle-mode waves at 6 kHz play in tune only up to key 42: the second one,
    # needing keys from 43, gets a faster rate (and holds less of its sound)
    a, b = _drum("A", 2, 6000, {60: -4, 62: 0, 64: 2}), _drum("B", 2, 6000, {70: 0})
    layout = kit_layout(0, [a, b])
    assert [kz.home for kz in layout] == [40, 43]
    assert layout[0].drum.rate == 6000 and layout[1].drum.rate > 6000
    assert _key_max(layout[1].drum) >= 43 and layout[1].top == 127
    mt.encode(mt.tuning_for(layout[1].drum.rate, 43, 2))     # in range now
