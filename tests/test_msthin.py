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
    assert sum(rep.released.values()) == 1 and not rep.held_cut
    assert report(s, bank(SLOW, QUICK)).peak <= 7


def test_under_the_limit_nothing_changes():
    items = [x for k in (60, 64, 67) for x in (on(0, k), off(960, k))]
    s0 = seq(items)
    s, rep = thin(s0, bank())
    assert s.items == s0.items and not rep.dropped and not rep.released and not rep.held_cut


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


def test_a_held_bass_note_is_never_cut_for_a_chord_note():
    # bass held throughout; 6 chord notes held; a 7th and 8th chord note arrive later
    items = [on(0, 36, slot=1), off(1920, 36, slot=1)]
    items += [x for k in (55, 59, 62, 64, 67, 71) for x in (on(0, k), off(1920, k))]
    items += [on(480, 74), off(1920, 74)]
    s, rep = thin(seq(items), bank())
    assert keys_kept(s, 1) == [36]
    assert not any(i.status == 0x81 and i.time < 1920 for i in s.items)     # the bass ends where it did
    assert rep.dropped == {"top": 1} or sum(rep.dropped.values()) == 1


def test_a_release_from_a_chord_gives_way_before_a_bass_release():
    # two parts in their release tails: a bass note (1 note) and a 6-note chord; one new note
    slow = bank(SLOW, SLOW, QUICK)
    items = [on(0, 36, slot=1), off(480, 36, slot=1)]
    items += [x for k in (55, 59, 62, 64, 67, 71) for x in (on(0, k), off(480, k))]
    items += [on(480 + 19, 84, slot=2), off(960, 84, slot=2)]
    s, rep = thin(seq(items), slow)
    bass_off = [i.time for i in s.items if i.status == 0x81]
    assert bass_off == [480]                                       # the bass keeps its tail
    assert rep.released and set(rep.released) != {"line"}
    assert report(s, slow).peak <= 7


def test_a_restruck_key_ends_the_sounding_note():
    items = [on(0, 60), on(96, 60), off(192, 60), off(288, 60)]
    s, rep = thin(seq(items), bank())
    assert rep.restruck == 1
    ev = [(i.time, i.status & 0xF0) for i in s.items]
    assert ev == [(0, 0x90), (96, 0x80), (96, 0x90), (288, 0x80)]


def test_a_bass_note_takes_a_voice_from_two_note_parts_but_not_from_a_lone_tune_note():
    # 6 voices held by three 2-note parts (slots 2-4), a lone tune note (slot 5); the bass enters
    items = [x for sl in (2, 3, 4) for k in (60, 64) for x in (on(0, k + sl, slot=sl), off(1920, k + sl, slot=sl))]
    items += [on(0, 84, slot=5), off(1920, 84, slot=5), on(480, 36, slot=1), off(1920, 36, slot=1)]
    s, rep = thin(seq(items), bank())
    assert keys_kept(s, 1) == [36] and keys_kept(s, 5) == [84]
    assert not any(i.status == 0x85 and i.time < 1920 for i in s.items)     # the tune note isn't cut
    assert sum(rep.held_cut.values()) == 1 and "line" not in rep.dropped
    assert report(s, bank()).peak <= 7


def test_a_line_ends_its_own_held_note_for_its_next_one():
    # 6 held chord-part voices plus a bass note held past the next bass note's onset
    items = [x for sl in (2, 3, 4) for k in (60, 64) for x in (on(0, k + sl, slot=sl), off(1920, k + sl, slot=sl))]
    items += [on(0, 36, slot=1), off(485, 36, slot=1), on(480, 38, slot=1), off(960, 38, slot=1)]
    s, rep = thin(seq(items), bank())
    assert keys_kept(s, 1) == [36, 38] and not rep.held_cut and not rep.dropped
    assert [i.time for i in s.items if i.status == 0x81][0] <= 480


def test_drum_hits_last_their_own_samples_on_a_kit_that_stops_at_note_off():
    kit = Instrument.build("K", (envelope(sustain=0, decay3_rate=16, release1=(0, 31), release2=(0, 31),
                                          release3_rate=31), WL))         # decays over 0.43 s, stops at note-off
    b = bank(kit)
    items = [x for i in range(8) for x in (on(i * 10, 42), off(i * 10 + 9, 42))]    # 8 hats, 52 ms apart
    items += [x for i in range(8) for x in (on(i * 10, 36 + i, slot=1), off(960, 36 + i, slot=1))]
    s, rep = thin(seq(items), b, kit_slots={0}, drum_seconds={(0, 42): 0.03})
    offs = sorted(i.time - j.time for i, j in zip([x for x in s.items if x.status == 0x80],
                                                   [x for x in s.items if x.status == 0x90]))
    assert offs and max(offs) == 6                                  # 0.03 s = 6 ticks at tempo 60
    assert report(s, b).peak <= 7


def test_every_thinned_note_off_follows_its_note_on():
    # dense random texture with re-strikes and slow releases: the output must pair cleanly
    import random
    rnd = random.Random(1)
    items = []
    for i in range(400):
        t, sl, k = rnd.randrange(0, 4000), rnd.randrange(0, 4), rnd.randrange(55, 62)
        items += [on(t, k, slot=sl), off(t + rnd.randrange(1, 60), k, slot=sl)]
    b = bank(SLOW, QUICK, SLOW, QUICK)
    s, _ = thin(seq(items), b)
    sounding = {}
    for it in s.items:
        k = (it.status & 15, it.data[0])
        if it.status & 0xF0 == 0x90:
            assert not sounding.get(k), "two notes on one key"
            sounding[k] = True
        else:
            assert sounding.get(k), "note-off with nothing sounding"
            sounding[k] = False
    assert report(s, b).peak <= 7


def test_a_voice_only_just_free_ends_a_little_earlier_for_midi_synths_lag():
    # 7 QUICK notes end (silent at once) at tick 480; an 8th note 1 tick later: the model has
    # them free, but MIDI Synth may not yet, so one of them ends FREE_LAG_S earlier
    items = [x for k in range(60, 67) for x in (on(0, k), off(480, k))]
    items += [on(481, 72, slot=1), off(960, 72, slot=1)]
    s, rep = thin(seq(items), bank())
    assert keys_kept(s) == [*range(60, 67), 72] and not rep.dropped and not rep.held_cut
    assert rep.lag_cut == 1
    assert sorted(i.time for i in s.items if i.status == 0x80)[0] <= 481 - 4     # 20 ms = 3.8 ticks
    # ...and with a voice free well before (a note that ended 0.1 s earlier), nothing changes
    items = [x for k in range(60, 66) for x in (on(0, k), off(480, k))] + [on(0, 66), off(461, 66)]
    items += [on(481, 72, slot=1), off(960, 72, slot=1)]
    s, rep = thin(seq(items), bank())
    assert rep.lag_cut == 0 and not rep.released


def test_midi_synths_lag_never_drops_a_note_or_ends_a_held_one():
    # 6 notes held on; a 7th ends at tick 480; the next note at 481 finds it barely free. Its
    # note can't end early enough (it started at 479), so the risk is taken: nothing is dropped.
    items = [x for k in range(60, 66) for x in (on(0, k), off(1920, k))]
    items += [on(479, 70, slot=2), off(480, 70, slot=2), on(481, 72, slot=1), off(960, 72, slot=1)]
    s, rep = thin(seq(items), bank())
    assert 72 in keys_kept(s) and 70 in keys_kept(s) and not rep.dropped and not rep.held_cut


def test_a_zero_length_note_in_a_chord_part_is_kept_in_order():
    # MI151's organ plays key 62 on and off at one tick, alone, in a part of chords
    items = [on(0, 60), on(0, 64), off(200, 60), off(200, 64), on(300, 62), off(300, 62)]
    s, _ = thin(seq(items), bank())
    assert [(i.time, i.status & 0xF0, i.data[0]) for i in s.items if i.data[0] == 62] == [(300, 0x90, 62), (300, 0x80, 62)]


FADING = Instrument.build("F", (envelope(decay1=(10, 16), decay2=(10, 31), sustain=10, release1=(0, 31)), WL))  # to -22 dB in ~0.4 s


def test_a_faded_held_note_gives_way_before_a_chord_note_is_cut_or_a_new_one_dropped():
    # two sustained 2-note parts (slots 2-3), a lone note (slot 4) and a decaying 2-note chord
    # held long (slot 1, a pedal-style note-off: a chord part, not a lead); at 2.5 s a 2-note
    # part's third note needs an eighth voice
    items = [x for sl in (2, 3) for k in (60, 64) for x in (on(0, k + sl, slot=sl), off(1920, k + sl, slot=sl))]
    items += [on(0, 64, slot=4), off(1920, 64, slot=4)]
    items += [on(0, 50, slot=1), off(1920, 50, slot=1), on(0, 53, slot=1), off(1920, 53, slot=1)]
    items += [on(480, 70, slot=2), off(960, 70, slot=2)]
    s, rep = thin(seq(items), bank(QUICK, FADING))
    assert 70 in keys_kept(s, 2) and not rep.dropped and not rep.held_cut
    assert sum(rep.faded.values()) == 1
    assert [i.time for i in s.items if i.status == 0x81][0] <= 480          # the faded note ended
    assert report(s, bank(QUICK, FADING)).peak <= 7


def test_a_bigger_chord_gives_an_inner_note_to_a_smaller_part():
    # a 4-note pad (slot 2), a lone note (slot 3), a 2-note part (slot 4); its third note at 2.5 s
    items = [x for k in (52, 59, 64, 66) for x in (on(0, k, slot=2), off(1920, k, slot=2))]
    items += [on(0, 40, slot=3), off(1920, 40, slot=3)]
    items += [x for t, k in ((10, 88), (20, 83), (480, 79)) for x in (on(t, k, slot=4), off(1920, k, slot=4))]
    s, rep = thin(seq(items), bank())
    assert keys_kept(s, 4) == [79, 83, 88] and not rep.dropped
    assert rep.held_cut == {"inner": 1} and len(keys_kept(s, 2)) == 4      # the pad's inner note ends early
    assert report(s, bank()).peak <= 7


def test_a_melody_or_bass_note_is_never_ended_for_a_chord_note():
    # a bass (slot 1) and a tune (slot 5) hold; a 6-note pad fills the rest; a new pad note comes
    items = [on(0, 36, slot=1), off(1920, 36, slot=1), on(0, 84, slot=5), off(1920, 84, slot=5)]
    items += [x for k in (60, 62, 64, 65, 67) for x in (on(0, k, slot=2), off(1920, k, slot=2))]
    items += [on(480, 69, slot=2), off(1920, 69, slot=2)]
    s, rep = thin(seq(items), bank(), keep_leads=True)
    assert {1, 5} <= set(rep.leads) and 2 not in rep.leads
    assert not any(i.status in (0x81, 0x85) and i.time < 1920 for i in s.items)
    assert rep.dropped == {"top": 1} or rep.dropped == {"inner": 1}
    assert report(s, bank()).peak <= 7


def test_a_melody_note_takes_a_voice_from_a_lone_chord_part_note():
    # 7 voices: a bass, a 2-note tune-less part, and lone notes of three chord parts; the tune enters
    items = [on(0, 36, slot=1), off(1920, 36, slot=1)]
    items += [x for sl in (2, 3, 4) for k in (60, 64) for x in (on(0, k + sl, slot=sl), off(1920, k + sl, slot=sl))]
    items += [on(480, 84, slot=5), off(960, 84, slot=5), on(1000, 86, slot=5), off(1500, 86, slot=5)]
    s, rep = thin(seq(items), bank(), keep_leads=True)
    assert keys_kept(s, 5) == [84, 86] and keys_kept(s, 1) == [36] and not rep.dropped
    assert not any(i.status == 0x81 and i.time < 1920 for i in s.items)     # the bass isn't cut
    assert report(s, bank()).peak <= 7


def test_a_duet_in_one_part_is_a_lead():
    # slot 3 plays two voices in thirds, note by note; slot 2 a 5-note pad
    items = [x for i in range(4) for k in (72, 76) for x in (on(i * 480, k + i, slot=3), off(i * 480 + 470, k + i, slot=3))]
    items += [x for k in (48, 52, 55, 60, 64) for x in (on(0, k, slot=2), off(1920, k, slot=2))]
    s, rep = thin(seq(items), bank(), keep_leads=True)
    assert 3 in rep.leads and 2 not in rep.leads
    assert len(keys_kept(s, 3)) == 8


def test_silent_first_lets_a_leads_silent_tail_give_way_to_a_drum():
    # every pitched part a lead (MI162): a drum hit was dropped while the leads' tails, decayed
    # to silence, still held their voices
    tail = Instrument.build("T", (envelope(sustain=1, decay3_rate=20, release1=(0, 31)), WL))
    items = [x for sl in range(1, 8) for x in (on(0, 60 + sl, slot=sl), off(1920, 60 + sl, slot=sl))]
    items += [on(480, 36), off(490, 36)]
    b = bank(QUICK, *[tail] * 7)
    s, rep = thin(seq(items), b, kit_slots={0})
    assert 36 not in keys_kept(s, 0)                       # by default the hit is dropped
    s, rep = thin(seq(items), b, kit_slots={0}, silent_first=True)
    assert 36 in keys_kept(s, 0) and rep.silent == 1 and not rep.dropped
    assert report(s, b).peak <= 7


def test_pads_give_way_lets_a_lead_tune_take_an_inner_note_of_a_bigger_lead_chord():
    # MI165: Syn Brass4's 4-note pad is a lead (most of its notes start alone); a 2-note
    # Shakuhachi tune note was dropped while the pad kept all four
    pad = [x for i, k in enumerate((60, 64, 67, 71)) for x in (on(i, k, slot=1), off(1920, k, slot=1))]
    pad += [x for i in range(5) for x in (on(2000 + 100 * i, 50 + i, slot=1), off(2050 + 100 * i, 50 + i, slot=1))]
    tune = [x for t in (10, 480) for i, k in enumerate((80, 84)) for x in (on(t + i, k + t // 480, slot=2), off(t + 100, k + t // 480, slot=2))]
    bass = [on(0, 30, slot=3), off(1920, 30, slot=3)]
    b = bank(QUICK, QUICK, QUICK, QUICK)
    s, rep = thin(seq(pad + tune + bass), b, voices=6, pads_give_way=False)
    assert set(rep.leads) >= {1, 2} and len(keys_kept(s, 2)) < 4          # without it a tune note is dropped
    s, rep = thin(seq(pad + tune + bass), b, voices=6)
    assert sorted(keys_kept(s, 2)) == [80, 81, 84, 85] and rep.pad_cut >= 1 and not rep.dropped
    assert report(s, b).peak <= 6
