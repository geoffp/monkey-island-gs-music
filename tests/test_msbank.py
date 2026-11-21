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
