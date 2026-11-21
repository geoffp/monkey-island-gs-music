# SPDX-License-Identifier: GPL-3.0-or-later
"""Thinning MIDI Synth sequences to 7 voices (msthin): inner chord notes go first."""

from migs.midisynth import Bank, Instrument, SeqItem, Sequence, envelope, wavelist
from migs.midisynth_voices import report
from migs.msthin import thin

WL = [wavelist(127, 0, (0, 0, 255, 4, 0, 0))]
QUICK = Instrument.build("Q", (envelope(release1=(0, 31)), WL))      # silent at note-off
SLOW = Instrument.build("S", (envelope(release1=(0, 16)), WL))       # 0.43 s release


def bank(*insts):
    return Bank("W", 16, [*insts, *[QUICK] * (16 - len(insts))])


def on(t, k, slot=0, v=100):
    return SeqItem(slot, t, 0x90 | slot, bytes([k, v]))


def off(t, k, slot=0):
    return SeqItem(slot, t, 0x80 | slot, bytes([k, 64]))


def seq(items):
    return Sequence("B", sorted(items, key=lambda i: i.time), tempo=60)


def keys_kept(s, slot=None):
    return sorted(i.data[0] for i in s.items if i.status & 0xF0 == 0x90 and (slot is None or i.status & 15 == slot))


def test_an_eight_note_chord_loses_an_inner_note():
    chord = [60, 62, 64, 65, 67, 69, 71, 72]
    s, rep = thin(seq([x for k in chord for x in (on(0, k), off(960, k))]), bank())
    kept = keys_kept(s)
    assert len(kept) == 7 and 60 in kept and 72 in kept
    assert sum(rep.dropped.values()) == 1 and rep.dropped == {"inner": 1}
    assert report(s, bank()).peak <= 7


def test_a_bass_line_and_a_lead_keep_their_notes_over_a_big_chord():
    items = [on(0, 36, slot=1), off(1920, 36, slot=1),          # bass: one note at a time
             on(0, 84, slot=2), off(1920, 84, slot=2)]          # lead
    chord = [55, 59, 62, 64, 67, 71, 74]                        # 7 more: 9 voices wanted
    items += [x for k in chord for x in (on(96, k), off(1920, k))]
    s, rep = thin(seq(items), bank())
    assert keys_kept(s, 1) == [36] and keys_kept(s, 2) == [84]
    assert len(keys_kept(s, 0)) == 5 and {55, 74} <= set(keys_kept(s, 0))
    assert set(rep.dropped) == {"inner"}
    assert report(s, bank()).peak <= 7


def test_a_release_tail_is_shortened_rather_than_a_note_dropped():
    # 7 slow-release notes end at tick 480 (a tick is 5.2 ms at tempo 60); a new note 0.1 s
    # later would find their 0.43 s tails all still sounding.
    items = [x for k in range(60, 67) for x in (on(0, k), off(480, k))]
    items += [on(480 + 19, 72, slot=1), off(960, 72, slot=1)]
    s, rep = thin(seq(items), bank(SLOW, QUICK))
    assert 72 in keys_kept(s) and not rep.dropped
    assert sum(rep.cut.values()) == 1
    assert report(s, bank(SLOW, QUICK)).peak <= 7


def test_under_the_limit_nothing_changes():
    items = [x for k in (60, 64, 67) for x in (on(0, k), off(960, k))]
    s0 = seq(items)
    s, rep = thin(s0, bank())
    assert s.items == s0.items and not rep.dropped and not rep.cut


def test_a_note_never_released_gets_a_note_off_when_ended_early():
    items = [on(0, k) for k in range(60, 67)] + [on(960, 72, slot=1), off(1920, 72, slot=1)]
    s, rep = thin(seq(items), bank())
    assert 72 in keys_kept(s)
    assert any(i.status & 0xF0 == 0x80 and i.time <= 960 for i in s.items)
    assert report(s, bank()).peak <= 7


def test_a_bass_line_with_legato_overlaps_is_still_a_line():
    # each bass note overlaps the next by 5 ticks (26 ms): still one line, not a chord part
    bass = [x for i, k in enumerate((36, 38, 40, 41)) for x in (on(i * 192, k, slot=1), off(i * 192 + 197, k, slot=1))]
    chord = [x for k in (55, 59, 62, 64, 67, 71, 74) for x in (on(0, k), off(960, k))]
    s, rep = thin(seq(bass + chord), bank())
    assert keys_kept(s, 1) == [36, 38, 40, 41]
    assert "line" not in rep.dropped
    assert report(s, bank()).peak <= 7
