# SPDX-License-Identifier: GPL-3.0-or-later
"""MT-32 ROM layouts (migs.mt32rom; Munt's Synth.cpp, Structures.h, Part.cpp), on synthetic
ROM bytes: the user's ROMs aren't needed."""

import numpy as np

from migs import mt32rom as mr

MAP = mr.ROM_MAPS["7b8c2a5ddb42fd0732e2f22b3340dcf5360edf92"]     # BlueRidge


def partial(coarse=36, fine=50, wave=0, pcm=0, level=100) -> bytes:
    p = bytearray(mr.PARTIAL_SIZE)
    p[0], p[1], p[2], p[4], p[5], p[41] = coarse, fine, 11, wave, pcm, level
    p[49:54], p[54:58] = bytes([1, 2, 3, 4, 5]), bytes([10, 20, 30, 40])
    return bytes(p)


def common(name=b"TEST", s12=0, s34=0, mute=0b1111) -> bytes:
    return name.ljust(10) + bytes([s12, s34, mute, 0])


def rom_with(timbres_a: dict[int, bytes], rhythm: dict[int, bytes] = (), pcm=()) -> mr.ControlRom:
    d = bytearray(mr.CONTROL_ROM_SIZE)
    at = 0x0100
    for n, t in timbres_a.items():             # group A: uncompressed, offset 0
        d[MAP.timbre_a + 2 * n:MAP.timbre_a + 2 * n + 2] = at.to_bytes(2, "little")
        d[at:at + len(t)] = t
        at += len(t)
    for n, t in dict(rhythm).items():          # rhythm: compressed, offset 0
        d[MAP.timbre_r + 2 * n:MAP.timbre_r + 2 * n + 2] = at.to_bytes(2, "little")
        d[at:at + len(t)] = t
        at += len(t)
    for i, e in enumerate(pcm):
        d[MAP.pcm_table + 4 * i:MAP.pcm_table + 4 * i + 4] = bytes(e)
    return mr.ControlRom(MAP, bytes(d))


def test_preset_timbre_fields_and_structures():
    # structure 3 on 1-2 (PCM + synth), 1 on 3-4 (synth + synth), partial 4 muted
    data = common(s12=2, s34=0, mute=0b0111) + partial(pcm=21) + partial(coarse=48, fine=53, wave=1) \
        + partial(fine=47) + partial()
    t = rom_with({5: data}).timbre(5)
    assert (t.name, t.structure12, t.structure34) == ("TEST", 3, 1)
    assert [q.index for q in t.partials] == [0, 1, 2]
    p1, p2, p3 = t.partials
    assert p1.pcm and p1.wave == 21 and not p2.pcm and p2.wave == 1 and not p3.pcm
    assert (p2.coarse, p2.fine, p3.fine) == (12, 3, -3)
    assert p1.tva_time == (1, 2, 3, 4, 5) and p1.tva_level_env == (10, 20, 30, 40)
    assert [st for st, _ in t.pairs()] == [3, 1]


def test_compressed_rhythm_timbre_reuses_the_previous_partial_for_a_muted_one():
    # partials 1 and 3 play; 2 and 4 are not stored (initCompressedTimbre)
    stored = common(mute=0b0101) + partial(fine=10) + partial(fine=90)
    t = rom_with({}, rhythm={3: stored}).rhythm_timbre(3)
    assert [(q.index, q.fine) for q in t.partials] == [(0, -40), (2, 40)]


def test_pcm_table_entries():
    rom = rom_with({}, pcm=[(2, 0x80 | 0x20, 0x34, 0x12), (0, 0x00, 0, 0)])
    w0, w1 = rom.pcm_table()[:2]
    assert (w0.addr, w0.length, w0.loop, w0.pitch) == (2 * 0x800, 0x800 << 2, True, 0x1234)
    assert (w1.length, w1.loop) == (0x800, False)


def test_with_partials_masks_the_mute_byte():
    t = common(mute=0b1011) + bytes(4 * mr.PARTIAL_SIZE)
    assert mr.with_partials(t, 0b0011)[12] == 0b0011 and mr.with_partials(t, 0b0100)[12] == 0


def test_pcm_rom_bit_order_and_log_samples():
    # loadPCMROM: output bit 15-u comes from input bit order[u] (of s then c, MSB first)
    word = 0x8000                                       # want only output bit 15 -> order[0] = 0: s bit 7
    raw = bytes([0x80, 0x00])
    assert mr.decode_pcm_rom(raw)[0].astype(np.uint16) == word
    raw = bytes([0x00, 0x80])                           # c bit 7 = order index 8 -> u = 15 -> output bit 0
    assert mr.decode_pcm_rom(raw)[0] == 1
    # sign bit + 15-bit log magnitude: 0x7FFF loudest positive, 0xFFFF loudest negative, 0 ~silent
    lin = mr.pcm_linear(np.array([0x7FFF, 0xFFFF, 0], dtype=np.uint16).view(np.int16))
    assert abs(lin[0] - 2 ** (-40 / 4096)) < 1e-9 and lin[1] == -lin[0] and abs(lin[2]) < 1e-4


def test_pitch_units():
    assert abs(mr.pitch_hz(37133) - 261.6256) < 1e-3 and abs(mr.pitch_hz(37133 + 4096) - 523.2511) < 1e-3
