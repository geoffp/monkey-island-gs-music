# SPDX-License-Identifier: GPL-3.0-or-later
"""Two notes in one MIDI Synth voice (msshare), and the thinner's rule D (msthin drop_doubled)."""

from migs import msshare
from migs.midisynth import Bank, Instrument, SeqItem, Sequence, envelope, wavelist
from migs.msstereo import GEN2, LEFT, RIGHT
from migs.msthin import _notes, thin

WL = [wavelist(127, 0, (0, 0, 100, 4, 0, 0))]
MONO = Instrument.build("Mono", (envelope(), WL))
OTHER = Instrument.build("Other", (envelope(), [wavelist(127, 0, (4, 0, 90, 3, 5, 0))]))


def on(t, k, slot=0, v=100):
    return SeqItem(slot, t, 0x90 | slot, bytes([k, v]))


def off(t, k, slot=0):
    return SeqItem(slot, t, 0x80 | slot, bytes([k, 64]))


def seq(items):
    return Sequence("B", sorted(items, key=lambda i: (i.time, i.status & 0xF0 != 0x80)), tempo=60)


def bank(n=4):
    insts = [MONO, OTHER] + [MONO] * (n - 2)
    return Bank("W", 16, insts + [Instrument("", bytes(288))] * (16 - n))


def busy(t0, t1):
    """5 long notes on slots 2 and 3: with a pair, 7 held."""
    return [x for k, sl in ((40, 2), (43, 2), (47, 3), (50, 3), (53, 3)) for x in (on(t0, k, sl), off(t1, k, sl))]


def test_transposed_carries_semitones_into_the_octave_and_refuses_past_6():
    wl = wavelist(127, 0, (0, 0, 100, 4, 10, 5), (0, 0, 0, 2, 0, 0))
    up = msshare.transposed(wl, 5)
    assert (up[7], up[8], up[9]) == (5, 3, 5)           # 4/10 + 5 semitones = 5/3, fine kept
    assert (up[13], up[14]) == (2, 0)                   # a silent oscillator is left alone
    assert msshare.transposed(wl, -50)[7:9] == bytes([0, 8])
    assert msshare.transposed(wl, 40) is None


def test_two_parts_in_unison_share_a_voice_when_the_song_is_busy():
    items = busy(0, 96 * 40)
    for i in range(10):
        t = i * 192
        items += [on(t, 60 + i, 0, 100), off(t + 150, 60 + i, 0), on(t + 1, 60 + i, 1, 80), off(t + 160, 60 + i, 1)]
    b = bank()
    forms = {0: MONO, 1: OTHER}
    s, shared, rep = msshare.share(seq(items), b, forms, set(), layers=True, chords=False, lefts={0: 0.7, 1: 0.3})
    assert shared == {4: (0, 1, 0)} and rep.kinds[0][2] == 10
    ns = _notes(s)
    assert sum(n.slot == 4 for n in ns) == 10 and not any(n.slot in (0, 1) for n in ns)
    first = next(n for n in ns if n.slot == 4)
    assert first.on == 0 and first.off == 160 and first.vel == 100       # the longer note's end, the louder's level
    raw = b.instruments[4].raw
    assert raw[16 + 4] == 0 and raw[GEN2 + 16 + 4] == 4                  # gen 1 slot 0's wave, gen 2 slot 1's
    assert raw[16 + 2] == LEFT and raw[GEN2 + 16 + 2] == RIGHT           # each on its own side
    assert raw[GEN2 + 16 + 6] < 90                                       # the softer part's volume scaled down


def test_a_quiet_passage_keeps_its_voices():
    items = []
    for i in range(10):
        t = i * 192
        items += [on(t, 60 + i, 0), off(t + 150, 60 + i, 0), on(t, 60 + i, 1), off(t + 150, 60 + i, 1)]
    s, shared, rep = msshare.share(seq(items), bank(), {0: MONO, 1: OTHER}, set(), True, True)
    assert not shared and s.items == seq(items).items


def test_a_chords_two_notes_share_a_voice_tuned_apart():
    items = busy(0, 96 * 40)
    for i in range(10):
        t = i * 192
        items += [on(t, 60, 0), off(t + 150, 60, 0), on(t, 64, 0), off(t + 150, 64, 0)]
    b = bank()
    s, shared, _ = msshare.share(seq(items), b, {0: MONO}, set(), layers=False, chords=True)
    assert shared == {4: (0, 0, 4)}
    raw = b.instruments[4].raw
    assert raw[16 + 7:16 + 9] == bytes([4, 0]) and raw[GEN2 + 16 + 7:GEN2 + 16 + 9] == bytes([4, 4])
    assert {n.key for n in _notes(s) if n.slot == 4} == {60}


def test_rule_d_ends_a_doubled_note_rather_than_drop_a_new_pitch():
    quick = Instrument.build("Q", (envelope(release1=(0, 31)), WL))
    b = Bank("W", 16, [quick] * 16)
    items = [x for k in (60, 64, 67, 70) for x in (on(0, k, 0), off(1920, k, 0))]
    items += [x for k in (48, 55, 72) for x in (on(0, k, 1), off(1920, k, 1))]
    items += [on(96, 62, 0), off(1920, 62, 0)]
    plain, rep0 = thin(seq(items), b)
    assert 62 not in [n.key for n in _notes(plain)] and rep0.doubled == 0
    s, rep = thin(seq(items), b, drop_doubled=True)
    assert 62 in [n.key for n in _notes(s)] and rep.doubled == 1 and not rep.dropped
    cut = [n for n in _notes(s) if n.off is not None and n.off < 1920]
    assert len(cut) == 1 and cut[0].key % 12 == 0                       # a C: two others still sound it


def test_a_shared_chord_note_counts_as_its_parts_two_notes():
    quick = Instrument.build("Q", (envelope(release1=(0, 31)), WL))
    b = Bank("W", 16, [quick] * 16)
    # slot 2 plays a 3-note chord ten times; as shared, 60+64 on slot 4 and 67 left on slot 2
    whole = [x for i in range(10) for k in (60, 64, 67) for x in (on(i * 192, k, 2), off(i * 192 + 150, k, 2))]
    split = [x for i in range(10) for x in (on(i * 192, 60, 4), off(i * 192 + 150, 60, 4),
                                            on(i * 192, 67, 2), off(i * 192 + 150, 67, 2))]
    _, rw = thin(seq(whole), b)
    _, alone = thin(seq(split), b)
    _, shared = thin(seq(split), b, intervals={4: 4}, parents={4: (2, 2)})
    assert rw.leads == () and alone.leads != ()                          # unshared: a chord, no lead
    assert shared.leads == () and shared.parts == rw.parts


def test_a_zero_length_note_keeps_its_note_off_after_sharing():
    items = busy(0, 96 * 40)
    for i in range(10):
        t = i * 192
        items += [on(t, 60, 0), off(t + 150, 60, 0), on(t, 64, 0), off(t + 150, 64, 0)]
    items += [on(3000, 50, 0), off(3000, 50, 0), on(3100, 50, 0), off(3110, 50, 0)]   # a zero-length note, then a short one
    s0 = Sequence("B", sorted(items, key=lambda i: i.time), tempo=60)              # each note-on before its note-off
    s, shared, _ = msshare.share(s0, bank(), {0: MONO}, set(), layers=False, chords=True)
    assert shared
    assert [(n.on, n.off) for n in _notes(s) if n.key == 50 and n.slot == 0] == [(3000, 3000), (3100, 3110)]
