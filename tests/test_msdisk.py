# SPDX-License-Identifier: GPL-3.0-or-later
"""MSPLAY.IDX, the MIDI Synth player's song index (migs.msdisk; read by src/iigs/msplay)."""

import struct

import pytest

from migs import msdisk as md


def test_index_layout_is_what_the_player_reads():
    songs = [md.Song("MI160.SEQ", "Opening Theme", 192, True), md.Song("MI153.SEQ", "Church Organ", 61, False)]
    b = md.index_bytes([("MT32", songs), ("STOCK", songs[:1])])
    assert b[:4] == b"MSPI" and struct.unpack_from("<HH", b, 4) == (1, 2)
    f0 = 8                                            # first folder record
    assert b[f0] == 4 and b[f0 + 1:f0 + 5] == b"MT32" and struct.unpack_from("<H", b, f0 + 16)[0] == 2
    s0 = f0 + md.NAME_BYTES + 2                       # FOLDER_HEAD in msplay.s
    assert b[s0] == 9 and b[s0 + 1:s0 + 10] == b"MI160.SEQ"
    assert struct.unpack_from("<HH", b, s0 + 16) == (1, 192)                  # flags, seconds
    assert b[s0 + 20] == 13 and b[s0 + 21:s0 + 34] == b"Opening Theme"       # title
    assert struct.unpack_from("<H", b, s0 + md.SONG_REC + 16)[0] == 0         # 153 plays once
    f1 = s0 + 2 * md.SONG_REC                         # next folder: Y += 2 + count * 64 after the name
    assert b[f1 + 1:f1 + 6] == b"STOCK" and len(b) == f1 + 18 + md.SONG_REC


def test_names_are_cut_to_their_fields():
    rec = md.index_bytes([("F", [md.Song("A.SEQ", "x" * 40, 70000, False)])])[8 + 18:]
    assert rec[20] == 31 and struct.unpack_from("<H", rec, 18)[0] == 0xFFFF
    with pytest.raises(ValueError, match="15 characters"):
        md.index_bytes([("SIXTEEN.LETTERS1", [])])
    with pytest.raises(ValueError, match="at most 16"):
        md.index_bytes([("F", [])] * 17)
