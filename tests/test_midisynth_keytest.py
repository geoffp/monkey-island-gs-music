"""midisynth_keytest: the key experiment's sequence (the analysis needs the emulator's log)."""

from migs import midisynth_keytest as kt
from migs.midisynth import Sequence


def test_keytest_sequence_plays_every_step_in_order():
    st = kt.steps(1, 4, 0, 9)
    seq = Sequence.from_bytes(kt.build("MI160.BNK", st).to_bytes())
    ons = [it for it in seq.items if it.status & 0xF0 == 0x90]
    assert len(ons) == sum(len(s.notes) for s in st)
    assert {it.data[0] for it in ons if it.status == 0x94} >= {24, 28, 35, 36}   # bass below and at 36
    assert seq.seconds() > kt.LEAD_S + (len(st) - 1) * kt.STEP_S
