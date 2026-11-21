# SPDX-License-Identifier: GPL-3.0-or-later
"""A MIDI Synth bank's wavelist volumes through the real DOC's volume curve (`doc_volume = true`).

MIDI Synth writes the DOC volume register as about the wavelist volume at full velocity and CC7
(measured in GSSquared 2026-11-21, `just midisynth-voltest`: wavelist 32/64/96/127 -> register
32/64/94/125; a floor of 16; velocity and CC7 scale it down), so the bank is built as if the DOC
were linear, as NTP's MODs were (docvolume.py). The real chip isn't (config/doc-volume.toml:
quiet volumes far below linear). Each used wavelist volume v is mapped like a MOD volume
m = v / 2 (the register is twice the MOD volume) through `docvolume.measured_map`. Only right at
full velocity: velocity scales the register afterwards, so soft notes still come out quieter
than the MT-32's. Applied last, so stereo's split halves (each its own oscillator) are
remapped separately.
"""

from __future__ import annotations

from .docvolume import measured_map
from .midisynth import Bank, Instrument
from .msstereo import _STEREO, _VOL_A, _VOL_B, _used, _wl  # noqa: F401


def remap_volume(v: int, vmap: list[int]) -> int:
    """Wavelist volume `v` (0-127) for the real DOC; 0 stays 0."""
    if v == 0:
        return 0
    return min(127, 2 * vmap[min(64, max(1, round(v / 2)))])


def remap(inst: Instrument, vmap: list[int]) -> Instrument:
    raw = bytearray(inst.raw)
    for gen in (0, 1):
        for i in _used(inst.raw, gen):
            at = _wl(raw, gen, i).start
            for off in (_VOL_A, _VOL_B):
                raw[at + off] = remap_volume(raw[at + off], vmap)
    return Instrument(inst.name, bytes(raw))


def remap_bank(bank: Bank, vmap: list[int] | None = None) -> None:
    vmap = vmap or measured_map()
    bank.instruments[:] = [remap(i, vmap) if any(i.raw) else i for i in bank.instruments]
