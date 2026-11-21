# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep a sequence's melodic notes inside the keys MIDI Synth plays as they are (36-96,
midisynth.KEY_LOW/KEY_HIGH).

On the DOC (2026-11-21, docs/iigs-midisynth.md "Measured: keys outside 36-96 and TopKeys"), a
key below 36 sounds an octave or more too high and its envelope's decays are instant: a
decaying bass note (sustain 0) at key 28 ended within one sample. A key above 96 sounds an
octave or more too low. So each melodic slot whose notes reach outside 36-96 is moved by whole
octaves: every note of the slot `shift` keys up, and the instrument's tuning `shift / 12`
octaves down (both generators, both oscillators of every wavelist), so every note keeps its
pitch. One shift per slot keeps its notes distinct (one note per key) and costs nothing on
the IIgs: only key numbers and octave fields change.
"""

from __future__ import annotations

from dataclasses import replace

from .midisynth import ENVELOPE_SIZE, KEY_HIGH, KEY_LOW, WAVELIST_SIZE, WAVELISTS, Bank, Instrument, Sequence

GEN_SIZE = ENVELOPE_SIZE + WAVELISTS * WAVELIST_SIZE
OCTAVE_AT = (7, 13)             # oscillator A's and B's octave byte within a WavelistRec
SHIFTS = (0, 12, -12, 24, -24, 36, -36, 48)     # tried in this order: the nearest first
NOTE_KINDS = (0x80, 0x90, 0xA0)                 # note off, note on, poly aftertouch


def slot_keys(seq: Sequence) -> dict[int, list[int]]:
    """Per slot (channel), the keys of its note-ons."""
    out: dict[int, list[int]] = {}
    for it in seq.items:
        if it.status & 0xF0 == 0x90 and it.data[1] > 0:
            out.setdefault(it.status & 0x0F, []).append(it.data[0])
    return out


def _octave_bytes(raw: bytes) -> list[int]:
    """Offsets of the octave bytes of every wavelist in use (TopKey > 0) in both generators."""
    out = []
    for g in range(2):
        for i in range(WAVELISTS):
            at = g * GEN_SIZE + ENVELOPE_SIZE + i * WAVELIST_SIZE
            if raw[at]:
                out += [at + o for o in OCTAVE_AT]
    return out


def retuned(inst: Instrument, shift: int) -> Instrument | None:
    """`inst` with its tuning `shift / 12` octaves down, or None if an octave leaves 0-6."""
    raw = bytearray(inst.raw)
    for at in _octave_bytes(inst.raw):
        o = raw[at] - shift // 12
        if not 0 <= o <= 6:
            return None
        raw[at] = o
    return Instrument(inst.name, bytes(raw))


def choose_shift(keys: list[int], inst: Instrument) -> int:
    """The octave shift (keys) that leaves the fewest of `keys` outside 36-96 and that the
    instrument's tuning can follow; the nearest to 0 on a tie. A multi-zone instrument (a
    kit) isn't shifted: its zones are laid out for its keys."""
    if len(inst.zones()) != 1:
        return 0
    def outside(shift: int) -> int:
        return sum(1 for k in keys if not KEY_LOW <= k + shift <= KEY_HIGH)
    best = 0
    for shift in SHIFTS:
        if all(0 <= k + shift <= 127 for k in keys) and outside(shift) < outside(best) \
                and retuned(inst, shift) is not None:
            best = shift
    return best


def fit_keys(seq: Sequence, bank: Bank, skip: set[int] = frozenset()) -> tuple[Sequence, dict[int, int]]:
    """Shift each melodic slot (not in `skip`, e.g. the kits) whose notes leave 36-96, in the
    sequence and in `bank` (changed in place). Returns the new sequence and slot -> shift for
    the slots that moved."""
    shifts = {}
    for slot, keys in slot_keys(seq).items():
        if slot in skip:
            continue
        shift = choose_shift(keys, bank.instruments[slot])
        if shift:
            shifts[slot] = shift
            bank.instruments[slot] = retuned(bank.instruments[slot], shift)
    return shift_notes(seq, shifts), shifts


def shift_notes(seq: Sequence, shifts: dict[int, int]) -> Sequence:
    """`seq` with the notes of each slot in `shifts` moved by its shift."""
    if not shifts:
        return seq
    items = []
    for it in seq.items:
        sh = shifts.get(it.status & 0x0F, 0)
        if sh and it.status & 0xF0 in NOTE_KINDS:
            it = replace(it, data=bytes([it.data[0] + sh]) + it.data[1:])
        items.append(it)
    return replace(seq, items=items)
