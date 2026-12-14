# SPDX-License-Identifier: GPL-3.0-or-later
"""SCUMM v5 bytecode decoder (migs.scumm_v5_script): operand reading per script_v5.cpp, sound
calls, and the scripts of a synthetic game. Synthetic bytecode throughout."""

import struct

import pytest

from migs import scumm_v5
from migs import scumm_v5_script as sc
from migs.scumm_v5_script import Sub, Var


def w(n: int) -> bytes:
    return struct.pack("<H", n & 0xFFFF)


def names(code: bytes) -> list[str]:
    return [i.name for i in sc.decode(code)]


def test_opcode_table_matches_setup_opcodes():
    assert len(sc.OPCODES) == 244
    assert sc.OPCODES[0x00] == sc.OPCODES[0xa0] == "stopObjectCode"
    assert sc.OPCODES[0x80] == "breakHere" and sc.OPCODES[0xa7] == "dummy"
    assert sc.OPCODES[0xcc] == "pseudoRoom" and sc.OPCODES[0x4c] == "soundKludge"
    for op in (0x2f, 0x4f, 0x6f, 0x45, 0x50, 0x5c, 0xaf, 0xc5, 0xcf, 0xd0, 0xdc, 0xef):
        assert op not in sc.OPCODES


def test_direct_and_var_params():
    # putActor 0x01: actor byte, x word, y word; 0x81: actor is a var
    code = b"\x01\x05" + w(100) + w(-2) + b"\x81" + w(7) + w(100) + w(50) + b"\x00"
    ins = list(sc.decode(code))
    assert [i.name for i in ins] == ["putActor", "putActor", "stopObjectCode"]
    assert ins[0].args == [5, 100, -2]
    assert ins[1].args == [Var(7), 100, 50]
    assert ins[1].end == ins[2].offset


def test_indexed_var():
    # move (0x1a) to var 0x2000|10 indexed by var 3, value from var (0x9a) local 0x4001
    code = b"\x9a" + w(0x2000 | 10) + w(0x2000 | 3) + w(0x4001) + b"\x9a" + w(0x200A) + w(4) + w(1)
    a, b = list(sc.decode(code))
    assert a.args == [Var(10, Var(3)), Var(0x4001)]
    assert b.args == [Var(10, 4), Var(1)]
    assert a.end == 7


def test_print_string_escapes():
    # print actor 1: color 5, then text with an 0xFF 0x0A escape (2 extra bytes) and 0xFF 0x03
    text = b"Hi\xff\x0a\x00\x01x\xff\x03y"
    code = b"\x14\x01" + b"\x01\x05" + b"\x0f" + text + b"\x00" + b"\x00"
    ins = list(sc.decode(code))
    assert [i.name for i in ins] == ["print", "stopObjectCode"]
    assert ins[0].args == [1, [Sub(1, [5]), Sub(15, [text])]]


def test_print_without_text_ends_in_ff():
    code = b"\xd8" + b"\x00" + w(10) + w(20) + b"\x07\xff" + b"\x00"
    assert names(code) == ["printEgo", "stopObjectCode"]


def test_expression_with_nested_opcode():
    # var100 = 70 + random(2): push 70, nested getRandomNr(var0, 2), add
    code = (b"\xac" + w(100) + b"\x01" + w(70) + b"\x06" + b"\x16" + w(0) + b"\x02" + b"\x02" + b"\xff"
            + b"\x9c" + w(100))
    ins = list(sc.decode(code))
    assert [i.name for i in ins] == ["expression", "startSound"]
    res, items = ins[0].args
    assert res == Var(100) and items[0] == Sub(1, [70]) and items[2] == Sub(2)
    nested = items[1].args[0]
    assert nested.name == "getRandomNr" and nested.args == [Var(0), 2]


def test_conditional_and_vararg():
    # isEqual var 5 == 3 else jump +4; startScript 0x0a 12 (args 1, var 9); cutscene []
    code = (b"\x48" + w(5) + w(3) + w(4) + b"\x0a\x0c" + b"\x01" + w(1) + b"\x81" + w(9) + b"\xff"
            + b"\x40\xff")
    ins = list(sc.decode(code))
    assert [i.name for i in ins] == ["isEqual", "startScript", "cutscene"]
    assert ins[0].args == [Var(5), 3, 4]
    assert ins[1].args == [12, [1, Var(9)]]


def test_sound_calls():
    code = (b"\x1c\x2a"                                   # startSound 42
            + b"\x9c" + w(100)                            # startSound var100
            + b"\x02\x07"                                 # startMusic 7
            + b"\x3c\x2a"                                 # stopSound 42
            + b"\x20"                                     # stopMusic
            + b"\x7c" + w(0) + b"\x2a"                    # isSoundRunning var0 = 42
            + b"\x0c\x02\x2b"                             # resourceRoutines load sound 43
            + b"\x0c\x0a\x2b"                             # lock sound 43
            + b"\x0c\x01\x05"                             # load script 5: not a sound
            + b"\x4c\x01" + w(8) + b"\x01" + w(42) + b"\xff"           # soundKludge [8, 42]
            + b"\x4c\x01" + w(0x10F) + b"\x01" + w(8) + b"\x01" + w(99) + b"\xff"   # queue start 99
            + b"\x4c\x01" + w(0x10D) + b"\x81" + w(4) + b"\x01" + w(0) + b"\xff"    # fade player var4
            + b"\x4c\x01" + w(-1) + b"\xff"               # flush
            + b"\x00")
    calls = sc.sound_calls(code)
    got = [(c.handler, c.action, c.sound) for c in calls]
    assert got == [
        ("startSound", "start", 42), ("startSound", "start", Var(100)), ("startMusic", "start", 7),
        ("stopSound", "stop", 42), ("stopMusic", "stopAll", None), ("isSoundRunning", "status", 42),
        ("resourceRoutines", "load", 43), ("resourceRoutines", "lock", 43),
        ("soundKludge", "start", 42), ("soundKludge", "queueStart", 99),
        ("soundKludge", "player13", Var(4)), ("soundKludge", "flush", None)]
    assert calls[9].args == [0x10F, 8, 99] and calls[9].is_start
    assert not calls[3].is_start


def test_sub_op_bits_come_from_the_sub_op_byte():
    # actorOps actor 1: costume (0x01) direct 9, costume from var (0x81), end
    code = b"\x13\x01" + b"\x01\x09" + b"\x81" + w(30) + b"\xff" + b"\x00"
    ins = list(sc.decode(code))
    assert ins[0].args == [1, [Sub(1, [9]), Sub(0x81, [Var(30)])]]
    assert ins[1].name == "stopObjectCode"


def test_errors():
    with pytest.raises(ValueError, match="unknown opcode 0x2f"):
        list(sc.decode(b"\x00\x2f"))
    with pytest.raises(ValueError, match="past its end"):
        list(sc.decode(b"\x01\x05\x00"))
    with pytest.raises(ValueError, match="past its end"):
        list(sc.decode(b"\x14\x01\x0fabc"))            # unterminated text
    with pytest.raises(ValueError, match="actorOps"):
        list(sc.decode(b"\x13\x01\x0f\xff"))


# --- a synthetic game ---------------------------------------------------------------------

def blk(tag: bytes, body: bytes) -> bytes:
    return tag + struct.pack(">I", len(body) + 8) + body


def test_script_blocks(tmp_path):
    encd = b"\x1c\x65\x00"                               # startSound 101
    lscr = bytes([200]) + b"\x1c\x66\x00"                # script 200: startSound 102
    verb_code = b"\x1c\x67\x00" + b"\x1c\x68\x00"        # verb 1 at 0, verb 2 at 3
    table_len = 8 + 3 * 2 + 1
    verb = blk(b"VERB", bytes([1]) + w(table_len) + bytes([2]) + w(table_len + 3) + b"\x00" + verb_code)
    obcd = blk(b"OBCD", blk(b"CDHD", w(500) + bytes(11)) + verb + blk(b"OBNA", b"rock\x00"))
    room = blk(b"ROOM", blk(b"RMHD", bytes(6)) + blk(b"ENCD", encd) + blk(b"EXCD", b"\x00")
               + blk(b"LSCR", lscr) + obcd)
    scrp_code = b"\x4c\x01" + w(8) + b"\x01" + w(105) + b"\xff\x00"
    loff_len = 8 + 1 + 5
    room_at = 8 + loff_len + 8
    lflf = blk(b"LFLF", room + blk(b"SCRP", scrp_code))
    data = blk(b"LECF", blk(b"LOFF", bytes([1]) + struct.pack("<BI", 3, room_at)) + lflf)
    scrp_rel = len(room)
    index = (blk(b"DSCR", w(2) + bytes([0, 3]) + struct.pack("<2I", 0, scrp_rel))
             + blk(b"DSOU", w(0)))
    (tmp_path / "game.000").write_bytes(scumm_v5.xor(index))
    (tmp_path / "game.001").write_bytes(scumm_v5.xor(data))
    g = scumm_v5.Game(tmp_path)
    got = {(b.kind, b.ident): b for b in sc.script_blocks(g)}
    assert set(got) == {("ENCD", None), ("EXCD", None), ("LSCR", 200), ("VERB", 500), ("SCRP", 1)}
    assert all(b.room == 3 for b in got.values())
    assert got[("VERB", 500)].entries == {1: 0, 2: 3}
    room_, kind, ident, code = got[("LSCR", 200)]
    assert (room_, kind, ident) == (3, "LSCR", 200)
    starts = {k: [c.sound for c in sc.sound_calls(b.code) if c.is_start] for k, b in got.items()}
    assert starts == {("ENCD", None): [101], ("EXCD", None): [], ("LSCR", 200): [102],
                      ("VERB", 500): [103, 104], ("SCRP", 1): [105]}
