# SPDX-License-Identifier: GPL-3.0-or-later
"""MIDI Synth file formats: byte layout, round trips, TopKey zones."""

import struct
from pathlib import Path

import pytest

from migs import midisynth as ms
from migs.midisynth import (played_key, END_OF_SEQ, SEQ_HEADER_SIZE, Bank, Instrument, SeqItem, Sequence, WaveBank, envelope,
                            wavelist)

STOCK = Path(__file__).resolve().parents[1] / "vendor" / "synthlab"


def test_ers_example_items_pack_exactly():
    # MIDI Synth ERS p.25: middle C on instrument 6 at beat 1, E on instrument 12 at beat 2,
    # both off on beat 4. Time stamp bytes are high, low, mid.
    items = [SeqItem(8, 0, 0x95, bytes([0x3C, 0x7F])), SeqItem(0, 96, 0x98, bytes([0x40, 0x7F])),
             SeqItem(8, 288, 0x85, bytes([0x3C, 0x7F])), SeqItem(0, 288, 0x88, bytes([0x40, 0x7F]))]
    assert [i.pack().hex(" ") for i in items] == [
        "08 00 00 00 02 95 3c 7f", "00 00 60 00 02 98 40 7f",
        "08 00 20 01 02 85 3c 7f", "00 00 20 01 02 88 40 7f",
    ]
    assert SeqItem.unpack(bytes.fromhex("0812345602903c7f")).time == 0x125634


def test_sequence_header_layout_and_end_marker():
    s = Sequence(bank_name="COMBO.BNK", tempo=75, items=[SeqItem(0, 0, 0xC3, bytes([5]))])
    s.channel_volume[3] = 100
    b = s.to_bytes()
    assert b[:4] == b"MSEQ" and struct.unpack_from("<HH", b, 4) == (0x0100, SEQ_HEADER_SIZE)
    # bank name: Pascal string followed by the bank's file type/aux type, as synthLAB writes it
    assert b[0x18:0x28] == b"\x09COMBO.BNK" + bytes([0xD6, 0, 1, 0]) + bytes(2)
    assert struct.unpack_from("<H", b, 0x128 + 3 * 2)[0] == 100     # c_volume[3]
    assert struct.unpack_from("<H", b, 0x18A)[0] == 75              # tempo (half-note BPM)
    assert struct.unpack_from("<H", b, 0x190)[0] == 96              # ticks per beat
    assert b[SEQ_HEADER_SIZE:SEQ_HEADER_SIZE + 8] == bytes.fromhex("0000000001c30500")
    assert b.endswith(END_OF_SEQ) and len(b) == SEQ_HEADER_SIZE + 8 + 2


def test_sequence_round_trip():
    s = Sequence(bank_name="ORCH.BNK", tempo=67, track_names=["Lead"] + [""] * 15,
                 items=[SeqItem(1, 1000, 0x92, b"\x40\x50"), SeqItem(1, 70000, 0x82, b"\x40\x40")])
    back = Sequence.from_bytes(s.to_bytes())
    assert back.items == s.items and back.bank_name == "ORCH.BNK" and back.tempo == 67
    assert back.track_names[0] == "Lead"
    assert abs(back.seconds() - 70000 * 30 / (96 * 67)) < 1e-9


def test_writer_rejects_out_of_order_items_and_bad_tempo():
    with pytest.raises(ValueError):
        Sequence("X.BNK", items=[SeqItem(0, 10, 0x90, b"\x3c\x40"), SeqItem(0, 5, 0x80, b"\x3c\x40")]).to_bytes()
    with pytest.raises(ValueError):
        Sequence("X.BNK", tempo=200).to_bytes()


def test_topkey_zones_follow_first_match_scan():
    # ERS p.18 example: TopKeys 59, 70, 62, 84, 72, 127 -> wavelists 3 and 5 are never used.
    # On the DOC a zone takes the keys *below* its TopKey (2026-11-21), so key 59 plays wavelist 1.
    raw = bytearray(288)
    for i, top in enumerate([59, 70, 62, 84, 72, 127, 0, 0]):
        raw[16 + i * 16] = top
    inst = Instrument("t", bytes(raw))
    zones = [(lo, hi) for lo, hi, _ in inst.zones()]
    assert zones == [(0, 58), (59, 69), (70, 83), (84, 126)]
    assert [inst.zone_index(k) for k in (0, 58, 59, 70, 84, 126, 127)] == [0, 0, 1, 3, 5, 5, None]


def test_keys_outside_36_96_move_by_octaves():
    # measured on the DOC (just midisynth-keytest): 20 -> 44, 24 -> 36, 28 -> 40, 100 -> 88, 108 and 120 -> 96
    assert [played_key(k) for k in (0, 7, 20, 24, 28, 35, 36, 60, 96, 97, 100, 108, 120)] == \
        [36, 43, 44, 36, 40, 47, 36, 60, 96, 85, 88, 96, 96]


@pytest.mark.skipif(not (STOCK / "BEE.SEQ").exists(), reason="run `just stock-banks`")
def test_stock_sequences_round_trip_semantically():
    for f in sorted(STOCK.glob("*.SEQ")):
        s = Sequence.from_bytes(f.read_bytes())
        again = Sequence.from_bytes(s.to_bytes())
        assert again.items == s.items and again.tempo == s.tempo, f.name
        times = [i.time for i in s.items]
        assert times == sorted(times), f.name


@pytest.mark.skipif(not (STOCK / "COMBO.BNK").exists(), reason="run `just stock-banks`")
def test_stock_combo_bank():
    bank = Bank.from_bytes((STOCK / "COMBO.BNK").read_bytes())
    assert bank.wave_name == "Combo.wav"
    assert [i.name for i in bank.instruments[:3]] == ["Drum Kit 1", "Slap Bass", "Synth Lead"]
    kit = [(lo, hi) for lo, hi, _ in bank.instruments[0].zones()]     # TopKeys 48, 56, 72, 78, 84, 127
    assert kit == [(0, 47), (48, 55), (56, 71), (72, 77), (78, 83), (84, 126)]


def test_bank_and_wave_writers_round_trip():
    env = envelope(sustain=100)
    inst = Instrument.build("Sine", (env, [wavelist(127, 0, (0x10, 0, 120, 3, 0, 0))]))
    bank = Bank("T.WAV", 1, [inst] + [Instrument("", bytes(288))] * 15)
    raw = bank.to_bytes()
    assert len(raw) == 5632 and raw[:4] == b"INST"
    back = Bank.from_bytes(raw)
    assert back.wave_name == "T.WAV" and back.instruments[0].name == "Sine"
    assert back.instruments[0].raw == inst.raw and inst.raw[:16] == env
    (lo, hi, wl), = back.instruments[0].zones()
    assert (lo, hi, wl.addr_a, wl.vol_a, wl.vol_b) == (0, 126, 0x10, 120, 0)   # gen 2 silent copy
    ram = bytearray(0x10000)
    ram[0x1000:0x1100] = bytes(range(1, 256)) + b"\x01"
    wraw = WaveBank({0x10: ("Sine", 0)}, bytes(ram)).to_bytes()
    assert len(wraw) == 67840
    wb = WaveBank.from_bytes(wraw)
    assert wb.waves == {0x10: ("Sine", 0)} and wb.ram == bytes(ram)


def test_build_silences_generator_2_and_items_reject_three_data_bytes():
    env = ms.envelope()
    wl = ms.wavelist(127, 0, (0x10, 3, 200, 4, 0, 0), (0x20, 3, 150, 4, 0, 0))
    inst = ms.Instrument.build("Test", (env, [wl]))
    gen2 = inst.raw[144:]
    assert gen2[16 + 6] == 0 and gen2[16 + 12] == 0          # both oscillator volumes off
    assert gen2[16:16 + 6] == wl[:6] and gen2[16 + 7:16 + 12] == wl[7:12]
    with pytest.raises(ValueError):
        ms.SeqItem(0, 0, 0x90, bytes(3)).pack()
