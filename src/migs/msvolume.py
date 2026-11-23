# SPDX-License-Identifier: GPL-3.0-or-later
"""A MIDI Synth bank's wavelist volumes through the real DOC's volume curve (`doc_volume = true`).

MIDI Synth writes the DOC volume register as about the wavelist volume at full velocity and CC7
(measured in GSSquared 2026-11-21, `just midisynth-voltest`: wavelist 32/64/96/127 -> register
32/64/94/125; a floor of 16; velocity and CC7 scale it down), so the bank is built as if the DOC
were linear, as NTP's MODs were (docvolume.py). The real chip isn't (config/doc-volume.toml:
quiet volumes far below linear). Each used wavelist volume v is mapped like a MOD volume
m = v / 2 through `docvolume.measured_map`. Only right at full velocity: velocity scales the
register afterwards, so soft notes still come out quieter than the MT-32's. Applied last, so
stereo's split halves (each its own oscillator) are remapped separately.

That scale is wrong (found 2026-11-23): NTP's DOC register is MOD x 1020/256, about 4x, so a
MIDI Synth register v is MOD v / 4, and register 125 (MIDI Synth's loudest) is only MOD 31.
Kept as it is for the profiles that use it; the trial `real_levels` below replaces it
(docs/iigs-midisynth.md "Real levels").
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median

import numpy as np

from .docvolume import DIP_TOLERANCE_DB, load_curve, measured_map
from .midisynth import ENVELOPE_SIZE, Bank, Instrument, SeqItem, Sequence
from .midisynth_tuning import ENVELOPE_RATE_SECONDS
from .msstereo import _STEREO, _VOL_A, _VOL_B, GEN2, _used, _wl  # noqa: F401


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


# --- real_levels (trial, 2026-11-23): every note's level through the real DOC's curve ---------
#
# MIDI Synth writes the volume register as R(vol) x V(velocity) x CC7/127 x envelope/127, linear
# in each, with R(127) = 125 and at most 128 (docs/iigs-midisynth.md "Measured: the DOC volume
# MIDI Synth writes"). That is half the DOC's range: register 125 is MOD 31 of NTP's scale (the
# DOC register is MOD x 1020/256), and below it the real chip's curve falls steeply, to a null at
# 19-23 and a floor under it. Our banks' notes peak at a median register of about 32, and a third
# at 27 or less (where NTP's audible floor is). `remap` can't help: it moves only the wavelist
# volume, which velocity, CC7 and the envelope then scale down linearly. So `real_levels` puts the
# level in each note's velocity instead, with velocity gain 0 (registers 16-125 at volume 127):
# - each note's intended level is its linear register (what an emulator plays, which matches
#   Munt within a few dB), from the bank's volumes, velocity gain 4, its CC7 and envelope peak;
# - the song is raised so its loudest note is register 125, and each note gets the register whose
#   measured level is that far below register 125's (`Curve.register_for`), as a velocity;
# - every zone's loudest oscillator plays at volume 127, the envelope's peak level is 127 and CC7
#   is 127; the other oscillators' volumes and the envelope levels are mapped through the curve
#   at the slot's median note register, and each envelope segment's rate re-picked so its level
#   on the real DOC follows the linear one (`_matched_rate`; fades get longer). msbank runs it
#   before thinning, so msthin plans voices with these envelopes.

TOP_REGISTER = 125                      # MIDI Synth's register at volume, velocity and CC7 127
REG_FLOOR = 16                          # its lowest (any volume, velocity)
GAIN4_VELOCITY = ((1, 64, 127), (48, 88, 125))   # velocity -> register at volume 127, gain 4
GAIN0_VELOCITY = ((1, 16, 32, 48, 64, 80, 96, 112, 127), (16, 28, 44, 57, 71, 86, 100, 114, 125))
VELOCITY_GAIN_AT = 14                   # EnvelopeRec byte: velocity gain
_LEVELS = (0, 2, 4, 6, 8, 10)           # EnvelopeRec level bytes: attack, decay 1, decay 2, sustain, release 1, 2
_SEGS = ((None, 0, 1), (0, 2, 3), (2, 4, 5), (4, 6, 7), (6, 8, 9), (8, 10, 11), (10, None, 12))  # (from, to, rate)


def _interp(x: float, xs, ys) -> float:
    return float(np.interp(x, xs, ys))


def register(vol: int, vel: int, cc7: int, gain0: bool = False) -> float:
    """The register MIDI Synth writes at an envelope level of 127 (measured in GSSquared:
    multiplicative in volume, the gain's velocity table, then CC7; floor 16 before CC7)."""
    r = max(REG_FLOOR, vol * TOP_REGISTER / 127) if vol else 0.0
    t = _interp(vel, *(GAIN0_VELOCITY if gain0 else GAIN4_VELOCITY))
    return max(REG_FLOOR, r * t / TOP_REGISTER) * cc7 / 127 if vol else 0.0


class Curve:
    """The real DOC's level per register 1-128 (config/doc-volume.toml is per MOD volume)."""

    def __init__(self, levels: list[float] | None = None):
        lv = levels or load_curve()
        mods = [r * 256 / 1020 for r in range(129)]
        self.db = [-120.0] + [_interp(m, range(1, 65), lv) if m >= 1 else lv[0] for m in mods[1:]]
        self.cands, top = [], -1e9           # registers that never sound quieter than a lower one
        for r in range(REG_FLOOR, 129):
            if self.db[r] >= top - DIP_TOLERANCE_DB:
                self.cands.append(r)
            top = max(top, self.db[r])

    def level(self, reg: float) -> float:
        lo = int(reg)
        if lo >= 128:
            return self.db[128]
        return self.db[lo] + (self.db[lo + 1] - self.db[lo]) * (reg - lo) if lo else -120.0

    def register_for(self, db: float) -> int:
        """The candidate register whose level is nearest `db`."""
        return min(self.cands, key=lambda r: (abs(self.db[r] - db), -r))


def _db(x: float) -> float:
    return 20 * math.log10(x) if x > 0 else -120.0


def velocity_for(reg: float) -> int:
    """The velocity (gain 0, volume 127, CC7 127) whose register is nearest `reg`."""
    vs, rs = GAIN0_VELOCITY
    return max(1, min(127, round(_interp(reg, rs, vs))))


def real_loudness(curve: Curve | None = None):
    """msthin's `loudness` for a real_levels bank: a note's amplitude (0-127, 127 = register 125)
    at `vel` (gain 0, volume and CC7 127) and envelope level `env`, through the real chip's curve.
    Registers under 27 all sound at -48 to -52 dB, so a tail there counts as silent."""
    curve = curve or Curve()
    top = curve.level(TOP_REGISTER)

    def loud(vel: int, env: float) -> float:
        reg = register(127, vel, 127, gain0=True) * env / 127
        return 127 * 10 ** ((curve.level(reg) - top) / 20) if reg > 0 else 0.0
    return loud


def _env_peak(env: bytes) -> int:
    return max(env[i] for i in _LEVELS[:4]) or 127


def _remap_env(env: bytes, reg: float, curve: Curve) -> bytes:
    """`env` (peak -> 127) with each level through the curve at a peak register `reg`, rates
    re-picked by `_matched_rate`, and velocity gain 0."""
    e = bytearray(env)
    peak = _env_peak(env)
    top = curve.level(reg)
    for i in _LEVELS:
        if env[i]:
            r = curve.register_for(top + _db(env[i] / peak)) if env[i] < peak else reg
            e[i] = max(1, min(127, round(127 * r / reg)))
    for frm, to, rate in _SEGS:
        old = (env[frm] if frm is not None else 0, env[to] if to is not None else 0)
        new = (e[frm] if frm is not None else 0, e[to] if to is not None else 0)
        if env[rate] == 31 or old[0] == old[1] or new[0] == new[1]:
            continue
        e[rate] = _matched_rate(old, env[rate], new, peak, reg, curve)
    e[VELOCITY_GAIN_AT] = 0
    return bytes(e)


SEGMENT_FLOOR_DB = -40.0                # _matched_rate: levels further below the peak count as this


def _matched_rate(old: tuple[int, int], rate: int, new: tuple[int, int], peak: int, reg: float,
                  curve: Curve) -> int:
    """The rate for a segment `new` (levels in register terms, peak 127 at register `reg`)
    whose level on the real DOC best follows the linear segment `old` at `rate` (levels of
    `peak`), in dB clipped at SEGMENT_FLOOR_DB. A ramp to 0 that keeps its time falls into the
    curve's foot early (Acou Bass2's decay: -16 dB over 0.6-1.0 s), so a fade usually gets longer."""
    sec = lambda k, a, b: max(ENVELOPE_RATE_SECONDS[k] * abs(b - a) / 127, 1e-4)
    t_old = sec(rate, *old)
    top = curve.level(reg)

    def path(a: float, b: float, t_seg: float, ts: np.ndarray) -> np.ndarray:
        return a + (b - a) * np.minimum(ts / t_seg, 1.0)

    def err(k: int) -> float:
        t_new = sec(k, *new)
        ts = np.linspace(0, max(t_old, t_new), 64)
        want = np.maximum(20 * np.log10(np.maximum(path(*old, t_old, ts), 1e-3) / peak), SEGMENT_FLOOR_DB)
        regs = reg * path(*new, t_new, ts) / 127
        got = np.array([curve.level(r) - top if r >= 1 else -120.0 for r in regs])
        return float(np.mean((np.maximum(got, SEGMENT_FLOOR_DB) - want) ** 2))
    return min(range(31), key=err)


@dataclass
class RealLevels:
    notes: int = 0
    gain_db: float = 0.0
    low_before: int = 0                 # notes peaking at register <= LOW_REGISTER
    low_after: int = 0
    median_before: float = 0.0
    median_after: float = 0.0

    def line(self) -> str:
        return (f"{self.notes} notes, song raised {self.gain_db:+.1f} dB; median peak register "
                f"{self.median_before:.0f} -> {self.median_after:.0f}; at or under {LOW_REGISTER}: "
                f"{self.low_before} -> {self.low_after}")


LOW_REGISTER = 27                       # NTP's audible floor on the measured IIgs (docs/es5503.md)


def _oscs(raw: bytes, z: int) -> list[tuple[int, int, int]]:
    """(gen, byte offset of the volume, volume) for zone `z`'s oscillators."""
    out = []
    for gen in (0, 1):
        at = _wl(raw, gen, z).start
        for off in (_VOL_A, _VOL_B):
            out.append((gen, at + off, raw[at + off]))
    return out


def real_levels(seq: Sequence, bank: Bank, curve: Curve | None = None) -> tuple[Sequence, Bank, RealLevels]:
    """`seq` and `bank` (built for a linear DOC: velocity gain 4, no `remap`) with every note's
    level carried by its velocity for the real DOC (module notes above)."""
    curve = curve or Curve()
    insts = bank.instruments
    cc = list(seq.channel_volume)
    peaks = {s: [_env_peak(insts[s].raw[g * GEN2:g * GEN2 + ENVELOPE_SIZE]) for g in (0, 1)]
             for s in range(len(insts))}
    # each note-on: (item index, slot, zone, linear register of its loudest oscillator)
    ons = []
    for i, it in enumerate(seq.items):
        kind, slot = it.status & 0xF0, it.status & 0x0F
        if kind == 0xB0 and it.data[0] == 7:
            cc[slot] = it.data[1]
        if kind != 0x90 or len(it.data) < 2 or not it.data[1]:
            continue
        z = insts[slot].zone_index(it.data[0])
        if z is None:
            continue
        raw = insts[slot].raw
        r = max((register(v, it.data[1], cc[slot]) * peaks[slot][g] / 127 for g, _, v in _oscs(raw, z)), default=0)
        if r > 0:
            ons.append((i, slot, z, r))
    rep = RealLevels(notes=len(ons))
    if not ons:
        return seq, bank, rep
    loudest = max(r for *_, r in ons)
    gain = TOP_REGISTER / loudest
    rep.gain_db = _db(gain)
    top = curve.level(TOP_REGISTER)
    items = list(seq.items)
    want: dict[tuple[int, int], list[int]] = {}
    after = []
    for i, slot, z, r in ons:
        reg = curve.register_for(top + _db(r * gain / TOP_REGISTER))
        it = items[i]
        items[i] = SeqItem(it.track, it.time, it.status, bytes([it.data[0], velocity_for(reg)]))
        want.setdefault((slot, z), []).append(reg)
        after.append(register(127, velocity_for(reg), 127, gain0=True))
    for i, it in enumerate(items):
        if it.status & 0xF0 == 0xB0 and it.data[0] == 7:
            items[i] = SeqItem(it.track, it.time, it.status, bytes([7, 127]))
    before = [r for *_, r in ons]
    rep.median_before, rep.median_after = median(before), median(after)
    rep.low_before = sum(r <= LOW_REGISTER for r in before)
    rep.low_after = sum(r <= LOW_REGISTER for r in after)
    for slot in sorted({s for s, _ in want}):
        raw = bytearray(insts[slot].raw)
        old = bytes(raw)
        slot_reg = median(r for (s, _), rs in want.items() if s == slot for r in rs)
        for (s, z), rs in want.items():
            if s != slot:
                continue
            zreg = median(rs)
            oscs = _oscs(old, z)
            lin = [(gen, at, v * peaks[slot][gen]) for gen, at, v in oscs]
            top_lin = max(x for *_, x in lin)
            for gen, at, x in lin:
                if x == 0:
                    continue
                if x == top_lin:
                    raw[at] = 127
                    continue
                reg = curve.register_for(curve.level(zreg) + _db(x / top_lin))
                raw[at] = max(1, min(127, round(127 * reg / zreg)))
        for gen in (0, 1):
            at = gen * GEN2
            raw[at:at + ENVELOPE_SIZE] = _remap_env(old[at:at + ENVELOPE_SIZE], slot_reg, curve)
        insts[slot] = Instrument(insts[slot].name, bytes(raw))
    out = Sequence(**{**seq.__dict__, "items": items, "channel_volume": [127] * len(seq.channel_volume)})
    return out, bank, rep
