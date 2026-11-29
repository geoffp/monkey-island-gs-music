# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-song MIDI Synth banks (migs.msbank): how an MT-32 timbre's partials go onto the two
generators, and what goes into a song's bank."""

import pytest

from migs import msbank as mb
from migs import mt32rom as mr
from migs.ntpsong import Note

from test_mt32rom import common, partial


def timbre(s12, s34, mute, parts=None):
    parts = parts or [partial()] * 4
    return mr.Timbre.unpack(common(s12=s12 - 1, s34=s34 - 1, mute=mute) + b"".join(parts))


def test_two_pairs_go_one_per_generator():
    assert mb.parts_of(timbre(3, 1, 0b0111)) == [0b0011, 0b0100]
    assert mb.parts_of(timbre(1, 1, 0b1111)) == [0b0011, 0b1100]


def test_one_pair_splits_into_its_partials_unless_ring_modulated():
    assert mb.parts_of(timbre(1, 1, 0b0011)) == [0b0001, 0b0010]       # S + S, added
    assert mb.parts_of(timbre(2, 1, 0b0011)) == [0b0011]               # structure 2: + ring
    assert mb.parts_of(timbre(1, 1, 0b0001)) == [0b0001]               # one partial


def test_a_part_sounds_at_its_lowest_partial():
    t = timbre(1, 1, 0b1111, [partial(coarse=48, fine=53), partial(fine=45), partial(coarse=48), partial()])
    assert mb.part_f0(t, 0b0011, 69) == pytest.approx(440 * 2 ** (-5 / 1200))   # partial 2: -5 cents
    assert mb.part_f0(t, 0b0100, 69) == pytest.approx(880)


def note(ch, key, t=0.0):
    return Note(t, t + 0.5, key, 100, ch)


def test_song_spec_gives_each_program_a_slot_and_caps_the_sampled_key():
    shared = {"bank": "MI1", "melodic": [{"slot": 4, "name": "Vibes", "program": 97, "key": 67,
                                          "covers": [97, 41], "attack_bytes": 4096}], "drum": []}
    notes = [note(1, 60), note(1, 62), note(1, 64), note(2, 96), note(2, 98)]
    spec = mb.song_spec(shared, notes, {1: 97, 2: 41}, "MI160")
    by_prog = {m["program"]: m for m in spec["melodic"]}
    assert sorted(by_prog) == [41, 97] and by_prog[97]["slot"] == 1      # most notes first; 0 is a kit
    assert by_prog[97]["key"] == 62 and by_prog[97]["attack_bytes"] == 4096 and by_prog[97]["covers"] == [97]
    assert by_prog[41]["key"] == mb.MAX_SAMPLED_KEY and by_prog[41]["name"] == "Ice Rain"
    assert spec["bank"] == "MI160"


def test_best_keeps_whichever_design_scores_closer(monkeypatch):
    made = {"single": [mb.Part(0xF, "S")], "pairs": [mb.Part(0x3, "A"), mb.Part(0xC, "B")]}
    monkeypatch.setattr(mb, "sample_parts", lambda m, design, *a: made[design])
    for single_db, pairs_db, want in ((-3.0, -4.0, "pairs"), (-5.0, -4.0, "single")):
        monkeypatch.setattr(mb, "score_db", lambda m, parts, rn: pairs_db if len(parts) == 2 else single_db)
        assert mb.choose_parts({"name": "x"}, "best", None, None, 2.0, log=lambda s: None) == made[want]
    assert mb.choose_parts({"name": "x"}, "pairs", None, None, 2.0) == made["pairs"]


def test_combine_pans_mean_or_most_common():
    assert mb._combine([0.0, 0.0, 1.0], "mean") == 1 / 3
    assert mb._combine([0.5, 1.0, 1.0, 0.0], "mode") == 1.0
    assert mb._combine([0.25, 0.75], "mode") == 0.25      # a tie: the first seen


def test_beats_only_for_small_detune_folded_to_octaves():
    class P:  # a Part with just a mask
        def __init__(self, mask): self.mask = mask
    def timbre(c1, f1, c2, f2):
        class Q:
            def __init__(self, i, c, f): self.index, self.coarse, self.fine = i, c, f
        class T: partials = [Q(0, c1, f1), Q(1, c2, f2)]
        return T()
    a, b = P(1), P(2)
    assert mb.beats(timbre(0, 0, 0, 3), [a, b], 60)            # 3 cents apart
    assert mb.beats(timbre(0, 0, 12, 4), [a, b], 60)           # an octave and 4 cents
    assert not mb.beats(timbre(0, 0, 0, 0), [a, b], 60)        # the same pitch
    assert not mb.beats(timbre(0, 0, 7, 0), [a, b], 60)        # a fifth apart
    assert not mb.beats(timbre(0, 0, 0, 3), [a], 60)           # one generator


def test_hybrid_parts_picks_the_design_per_sound(monkeypatch):
    from types import SimpleNamespace
    from migs import msbank, msrompcm
    pairs = [msbank.Part(0b0011, None), msbank.Part(0b0100, None)]
    single = [msbank.Part(0b0111, None)]
    monkeypatch.setattr(msbank, "sample_parts", lambda m, design, *a, **k: pairs if design == "pairs" else single)
    monkeypatch.setattr(msbank.mt32rom.Timbre, "unpack", staticmethod(lambda b: None))
    ctrl = SimpleNamespace(timbre_bytes=lambda p: b"")
    m = {"program": 104, "key": 60, "name": "X", "slot": 2}
    q = lambda *a: None

    def run(beat, alone):
        monkeypatch.setattr(msbank, "beats", lambda t, ps, k: beat)
        it = iter(alone)
        monkeypatch.setattr(msbank, "alone_db", lambda *a: next(it))
        return msbank.hybrid_parts(m, ctrl, None, 2.0, q)
    assert run(True, []) == (pairs, True)                    # beating: pairs, one side
    assert run(False, [-15.0, -12.0]) == (pairs, False)      # both alone like the sound: split
    assert run(False, [-15.0, 3.0]) == (single, False)       # lopsided: single, panned
    pairs[0] = msbank.Part(0b0011, None, msrompcm.OSC_BOTH)
    assert run(False, [-15.0, 3.0]) == (pairs, True)         # lopsided with a ROM attack: pairs, one side


def test_rom_loop_layers_keeps_a_sound_with_a_whole_rom_loop_pairs(monkeypatch):
    from types import SimpleNamespace as NS
    from migs import msbank
    w, c = NS(name="Fantasy 2"), NS(name="Fantasy 1 cycle")
    pairs = [msbank.Part(0b0011, NS(attack=NS(name="Fantasy 1 attack"), loop=c)),
             msbank.Part(0b0100, NS(attack=w, loop=w, rom_partials=(2, 2)))]   # a whole ROM loop: its attack is its loop
    single = [msbank.Part(0b0111, None)]
    monkeypatch.setattr(msbank, "sample_parts", lambda m, design, *a, **k: pairs if design == "pairs" else single)
    monkeypatch.setattr(msbank.mt32rom.Timbre, "unpack", staticmethod(lambda b: None))
    monkeypatch.setattr(msbank, "beats", lambda t, ps, k: False)
    ctrl = NS(timbre_bytes=lambda p: b"")
    m = {"program": 104, "key": 69, "name": "Fantasy", "slot": 7}
    q = lambda *a: None

    def run(**k):
        it = iter([-14.4, 1.2])                          # MI160's Fantasy: gen 2 alone is odd
        monkeypatch.setattr(msbank, "alone_db", lambda *a: next(it))
        return msbank.hybrid_parts(m, ctrl, None, 2.0, q, **k)
    assert run() == (single, False)                      # hybrid-real: lopsided, so single
    glide = [0.0]
    monkeypatch.setattr(msbank.msrompcm, "glide_cents", lambda tb, i, k, h, c: glide[0] if i == 2 else 1e9)
    assert run(loop_layers=True) == (pairs, True)        # the trial: pairs, one side
    glide[0] = 816.5                                     # MI162's Ice Rain: the loop would freeze its glide
    assert run(loop_layers=True) == (single, False)
    assert msbank.is_whole_loop(pairs[1]) and not msbank.is_whole_loop(pairs[0])


def test_a_low_loop_is_widened_to_the_doc_rate_and_keeps_its_wave():
    import numpy as np
    from migs.docram import Wave, to_doc
    from migs.msbank import widened
    from migs.mt32bank import Melodic
    cyc = np.sin(2 * np.pi * np.arange(256) / 256) * 0.5
    s = Melodic({}, Wave("a", bytes([128]) * 256), Wave("l", to_doc(cyc, 1.0)), 10000.0, 1.0, b"", 1.0, 100.0)
    assert widened(s, 69).loop.data == s.loop.data                 # 440 Hz: 256 B already steps fast enough
    w = widened(s, 33)                                               # 55 Hz: 26 kHz / 55 = 478 B -> 512
    assert len(w.loop.data) == 512 and w.loop_cycles == 1.0
    y = np.frombuffer(w.loop.data, np.uint8).astype(float) - 128
    assert abs(y[128] - y.max()) <= 1 and min(w.loop.data) >= 1   # the same sine, no 0 bytes (0 halts)
    assert len(widened(s, 10).loop.data) == 2048                     # capped


def test_a_saw_part_loops_at_half_its_nominal_pitch():
    from migs.msbank import part_f0
    from migs.mt32rom import Partial
    import dataclasses
    fields = {f.name: 0 for f in dataclasses.fields(Partial)}
    saw = Partial(**{**fields, "index": 1, "pcm": False, "wave": 1, "coarse": 12, "fine": 0})
    t = type("T", (), {"partials": [saw]})()
    assert abs(part_f0(t, 2, 57) - 440.0) < 0.01                    # nominal: key + 12
    assert abs(part_f0(t, 2, 57, saw_period=True) - 220.0) < 0.01   # LA32 saw: an octave lower


def test_a_high_part_sampled_at_half_its_pitch_keeps_an_attack_midi_synth_can_tune():
    # MI162's Ice Rain at key 90: a saw part's f0 an octave down asked a 17 kHz attack, below
    # what MIDI Synth's lowest tuning (octave 0) plays there
    import numpy as np
    from migs import midisynth_tuning as dt
    from migs.mt32bank import SR, sample_melodic
    f = 440 * 2 ** ((90 - 69) / 12)

    def render(program, key, hold):
        t = np.arange(int((hold + 0.5) * SR)) / SR
        return np.sin(2 * np.pi * f * t) * np.minimum(1, t / 0.01) * (t < hold)
    s = sample_melodic({"program": 0, "key": 90, "name": "high"}, render, 1.0, f0=f / 2)
    octave, _, _ = dt.encode(dt.tuning_for(s.rate, 90, s.attack.size_code))
    assert octave >= 0


def test_rom_tails_fade_further_only_within_the_other_generators_life(monkeypatch):
    from migs import midisynth as ms
    from migs import mt32tva
    from migs.docram import Wave
    from migs.mt32bank import Melodic

    def env(decay_rate, sustain=0):
        return ms.envelope(attack=(127, 31), decay1=(0 if not sustain else sustain, decay_rate), decay2=(sustain, 31),
                           sustain=sustain, decay3_rate=31, release1=(0, 20), release2=(0, 31), release3_rate=31)
    long_life = env(10)                         # 1.56 s full scale: the partner ends late
    def rom_envelope(tb, mask, key, hold, pcm, velocity=100, audible=0.1, release_db=None):
        if mask == 0b0011:
            return long_life
        return env(28 if audible >= 0.1 else 20)    # further down = slower to reach 0 (0.23 s)

    from migs.midisynth_render import envelope_curve
    from migs.munt import SR
    monkeypatch.setattr(mt32tva, "rom_envelope", rom_envelope)
    monkeypatch.setattr(mt32tva, "part_curve",          # the ROM's contour: the slow decay's
                        lambda tb, mask, key, hold, seconds, pcm, velocity=100: envelope_curve(env(20), hold, seconds, fs=SR) / 127)
    ctrl = type("C", (), {"timbre_bytes": lambda self, p: b""})()
    s = Melodic({"name": "x"}, Wave("a", b"\x80"), Wave("l", b"\x80"), 1.0, 1.0, env(28), 1.0, 1.0)
    parts = [mb.Part(0b0011, s), mb.Part(0b0100, s)]
    m = {"program": 0, "key": 60}
    same = mb.rom_enveloped(m, parts, ctrl, None, 2.0, log=lambda *a: None)
    assert same[1].s.env == env(28)                                    # off: the -20 dB end
    got = mb.rom_enveloped(m, parts, ctrl, None, 2.0, log=lambda *a: None, tails=True)
    assert got[1].s.env == env(20) and got[0].s.env == long_life
    long_life = env(25)                                                # partner ends sooner than the tail would
    got = mb.rom_enveloped(m, parts, ctrl, None, 2.0, log=lambda *a: None, tails=True)
    assert got[1].s.env == env(28)
    long_life = env(10)                                                # a tail that misfits the ROM's start
    monkeypatch.setattr(mt32tva, "part_curve",
                        lambda tb, mask, key, hold, seconds, pcm, velocity=100: envelope_curve(env(28), hold, seconds, fs=SR) / 127)
    got = mb.rom_enveloped(m, parts, ctrl, None, 2.0, log=lambda *a: None, tails=True)
    assert got[1].s.env == env(28)


def test_a_wave_used_as_attack_and_loop_is_placed_once():
    from migs.docram import Wave
    w = Wave("l", b"\x80" * 256)
    assert mb.unique([w, Wave("a", b"\x80" * 256), w]) == [w, Wave("a", b"\x80" * 256)]
    with pytest.raises(ValueError):
        mb.unique([w, Wave("l", b"\x81" * 256)])


def _biased_timbre(point, level):
    p = bytearray(partial())
    p[43], p[44] = point, level                       # TVA bias point 1 and its level
    return common(s12=0, s34=0, mute=0b0001) + bytes(p) + partial() * 3


def test_key_zones_follow_the_tva_key_bias_and_take_their_keys_note_weighted_level():
    from types import SimpleNamespace
    from migs import la32pcm, mt32tva
    tb = _biased_timbre(64 + 40, 2)                   # attenuate keys above the bias point (key 73)
    tva = mt32tva.Tva.unpack(la32pcm.partial_bytes(tb, 0))
    assert (tva.bias_point1, tva.bias_level1) == (104, 2)
    ctrl = SimpleNamespace(timbre_bytes=lambda p: tb, pcm_table=lambda: [])
    m = {"key": 60, "program": 0, "key_counts": {k: 1 for k in range(48, 97, 2)}}
    s = SimpleNamespace(rom_partials=(None, None))         # a sampled part: both oscillators the partial's level
    zones = mb.key_zones(m, [mb.Part(0b0001, s)], ctrl, log=lambda *_: None)
    db = lambda k: mt32tva.AMP_DB * (mt32tva.basic_amp(tva, k, 100) - mt32tva.basic_amp(tva, 60, 100))
    assert 1 < len(zones) <= 8 and zones[-1].top == 127
    lo = 0
    for z in zones:
        keys = [k for k in m["key_counts"] if lo <= k < z.top]
        assert z.levels[0] == pytest.approx((sum(db(k) for k in keys) / len(keys),) * 2)
        assert z.cents == [(None, None)]              # no ROM oscillator: no tuning
        lo = z.top
    assert zones[0].levels[0][0] > zones[-1].levels[0][0] + 3


def test_a_zoned_instrument_shares_its_waves_and_moves_each_zones_volume_and_rom_tuning():
    from types import SimpleNamespace
    from migs import midisynth_tuning as dt
    from migs.docram import Wave
    s = SimpleNamespace(loudness=1.0, rate=26000.0, spec={"key": 60}, attack=Wave("a", bytes(4096)),
                        loop=Wave("l", bytes(256)), loop_cycles=1.0, env=bytes(16), rom_partials=(0, None))
    zones = [mb.KeyZone(60, [(0.0, 0.0)], [(10.0, None)]), mb.KeyZone(127, [(-6.0, -12.0)], [(-20.0, None)])]
    inst = mb.instrument("x", [mb.Part(0b0001, s, mb.msrompcm.OSC_BOTH)], {"a": 1, "l": 17}, 1.0, (0, 0, 0, 4, 0, 0), zones)
    w = inst.gen1_wavelists()
    assert [x.top_key for x in w[:2]] == [60, 127] and w[2].top_key == 0
    assert (w[0].addr_a, w[0].addr_b) == (w[1].addr_a, w[1].addr_b) == (1, 17)
    assert w[0].vol_a == w[0].vol_b == 127 and w[1].vol_a == round(127 * 10 ** (-6 / 20))
    assert w[1].vol_b == round(127 * 10 ** (-12 / 20))                # B (the synth loop) at its own level
    tune = lambda i: dt.decode(*inst.raw[16 + i * 16 + 7:16 + i * 16 + 10])
    base = dt.tuning_for(26000.0, 60, 4)
    assert 1200 * (tune(0) - base) == pytest.approx(10.0, abs=0.8)   # A moved, within MIDI Synth's fine step
    assert 1200 * (tune(1) - base) == pytest.approx(-20.0, abs=0.8)


def test_rom_median_velocity_samples_each_sound_at_its_median_velocity():
    shared = {"bank": "MI1", "melodic": [], "drum": []}
    notes = [Note(0.0, 0.5, 60, v, 1) for v in (40, 50, 90)] + [Note(0.0, 0.5, 60, 70, 2)]
    by = lambda spec: {m["program"]: m["velocity"] for m in spec["melodic"]}
    assert by(mb.song_spec(shared, notes, {1: 97, 2: 41}, "X")) == {97: 100, 41: 100}
    assert by(mb.song_spec(shared, notes, {1: 97, 2: 41}, "X", median_velocity=True)) == {97: 50, 41: 70}


def test_at_velocity_renders_at_the_sounds_velocity_and_keeps_100s_level():
    import numpy as np
    seen = []

    def render_note(program, key, hold, velocity=100, **kw):
        seen.append(velocity)
        return np.full(4096, velocity / 200)                # twice as loud at 100 as at 50

    def choose(rn):
        rn(program=0, key=60, hold=1.0, timbre=b"")
        return [mb.Part(1, mb.Melodic({}, None, None, 1.0, 1.0, b"", 0.25, 1.0))]

    m = {"program": 97, "key": 60, "velocity": 50}
    (p,) = mb.at_velocity(m, render_note, 1.0, choose)
    assert seen[0] == 50 and p.s.loudness == pytest.approx(0.5)
    assert mb.at_velocity({**m, "velocity": 100}, render_note, 1.0, choose)[0].s.loudness == 0.25
