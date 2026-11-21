"""mskeys: melodic notes kept in the keys MIDI Synth plays as they are (36-96), tuning following."""

import pytest

from migs import mskeys
from migs import midisynth_tuning as dt
from migs.midisynth import Bank, Instrument, SeqItem, Sequence, envelope, wavelist

BASS = Instrument.build("Bass", (envelope(sustain=0), [wavelist(127, 3, (8, 3, 100, 3, 11, 59), (40, 0, 100, 4, 2, 0))]))
LEAD = Instrument.build("Lead", (envelope(), [wavelist(127, 0, (9, 0, 100, 4, 0, 0))]))
EMPTY = Instrument("", bytes(288))


def _seq(notes):
    items = []
    for slot, key, on in notes:
        items += [SeqItem(0, on, 0x90 | slot, bytes([key, 100])), SeqItem(0, on + 10, 0x80 | slot, bytes([key, 64]))]
    return Sequence("T.BNK", sorted(items, key=lambda i: i.time))


def _pitch(inst, key):
    wl = inst.raw[16:32]
    return key / 12 + dt.decode(*wl[7:10]), key / 12 + dt.decode(*wl[13:16])


def test_a_low_bass_moves_up_an_octave_and_its_tuning_down_so_pitch_is_unchanged():
    bank = Bank("T.WAV", 16, [BASS, LEAD] + [EMPTY] * 14)
    seq = _seq([(0, 28, 0), (0, 40, 20), (0, 33, 40), (1, 60, 0), (1, 101, 30)])
    before = {k: _pitch(BASS, k) for k in (28, 33, 40)}
    out, shifts = mskeys.fit_keys(seq, bank)
    assert shifts == {0: 12, 1: -12}
    keys = [(i.status, i.data[0]) for i in out.items if i.status & 0xF0 == 0x90]
    assert sorted(k for s, k in keys if s == 0x90) == [40, 45, 52]
    assert sorted(k for s, k in keys if s == 0x91) == [48, 89]
    assert all(i.data[0] in (40, 45, 52) for i in out.items if i.status == 0x80)    # note-offs follow
    for k, p in before.items():
        assert _pitch(bank.instruments[0], k + 12) == pytest.approx(p)
    assert bank.instruments[0].raw[16 + 7] == 2 and bank.instruments[0].raw[16 + 13] == 3


def test_in_range_notes_kits_and_untunable_instruments_stay():
    kit = Instrument.build("Kit", (envelope(), [wavelist(40, 2, (1, 0, 100, 4, 0, 0)), wavelist(127, 2, (2, 0, 100, 4, 0, 0))]))
    low = Instrument.build("Low", (envelope(), [wavelist(127, 0, (9, 0, 100, 0, 0, 0))]))   # octave 0 already
    bank = Bank("T.WAV", 16, [kit, LEAD, low] + [EMPTY] * 13)
    seq = _seq([(0, 20, 0), (1, 40, 0), (1, 90, 5), (2, 30, 0)])
    out, shifts = mskeys.fit_keys(seq, bank)
    assert shifts == {} and out.items == seq.items
    assert mskeys.choose_shift([30, 50], kit) == 0


def test_a_wide_part_takes_the_shift_with_fewest_notes_outside():
    assert mskeys.choose_shift([30, 90, 95], LEAD) == 0             # +12 would push 90 and 95 out
    assert mskeys.choose_shift([30, 31, 32, 90, 95], LEAD) == 12    # 2 outside rather than 3
    assert mskeys.choose_shift([30, 31, 32, 80], LEAD) == 12
