# SPDX-License-Identifier: GPL-3.0-or-later
"""Two notes in one MIDI Synth voice (plans/midisynth-polyphony.md).

A MIDI Synth voice is two generators, each with its own envelope, waves and tuning (ERS
14-23), and MIDI Synth has 7 voices. A sound held in one generator leaves the other free,
so one voice can play two notes struck together: generator 1 sounds the lower slot's note,
generator 2 the other note's sound, tuned `d` semitones away. This finds such pairs in a
sequence and moves each onto a slot of its own (a "shared" slot), so the pair takes one voice:

- **layers** (`share_layers`): two parts striking notes together, e.g. MI160's Xylophone and
  Panpipes in unison (161 times);
- **chords** (`share_chords`): two notes of one part's chord, e.g. MI160's organ triads.

Any pair qualifies, in any song, when:
- both notes start within `WINDOW_S` of each other and last nearly as long (`DUR_S`, `DUR_SHARE`);
  the shared note lasts as long as the longer one;
- each slot's sound has a one-generator form (`forms`: a sound already in one generator, or
  its `single` design sampled for the purpose, msbank `--share-*`);
- the song is busy then: at least `BUSY` notes are held at some point while the pair sounds,
  so a pair in a quiet passage keeps its own voices and full sound;
- a kind that needs a single form sampled has at least `COSTLY_PAIRS` pairs (it costs DOC RAM);
- their level ratio is within `LEVEL_DB` of their kind's median: the shared slot carries one
  fixed balance (generator volumes), and the note's velocity is the louder one's.
A kind is (slot of the first note, slot of the second, interval). Kinds are taken greedily,
the one with the most pairs first, one free slot each, while one has at least `MIN_PAIRS`.
A slot with pitch bends or a sustain pedal is left out (one voice can't follow two channels).

The shared slot's key zones follow both sounds: each zone of the played keys is the pair of
zones (generator 1's at the key, generator 2's at the key + d), at most 8. With stereo, each
generator goes to its own sound's side (a centred one opposite the other; both centred, left
and right), so a sound between the sides is put on one.

Cost on the IIgs: none expected (fewer notes and voices; the same per-voice work), unmeasured.
DOC RAM: none for sounds already in one generator; a two-generator sound's single form adds its
waves.
"""

from __future__ import annotations

import bisect
import math
import statistics
from dataclasses import dataclass, field, replace

from .midisynth import (ENVELOPE_SIZE, INSTRUMENTS, WAVELIST_SIZE, WAVELISTS, Bank, Instrument, SeqItem, Sequence,
                        top_key_zone)
from .midisynth_voices import VOICES
from .msstereo import GEN2, LEFT, RIGHT, _STEREO, _VOL_A, _VOL_B
from .msthin import _notes, _Note
from .msvolume import register

WINDOW_S = 0.02         # the two notes start this close together
DUR_S = 0.1             # ... and their lengths differ by at most this
DUR_SHARE = 0.2         # ... or by this share of the longer
BUSY = VOICES           # at least this many notes held at once while the pair sounds
LEVEL_DB = 3.0          # a pair's level ratio within this of its kind's median
MIN_PAIRS = 8           # a kind needs this many pairs to take a slot
COSTLY_PAIRS = 24       # ... and this many if it needs a sound's single form sampled (DOC RAM)
TUNING_AT = ((7, 8), (13, 14))  # oscillator A's and B's (octave, semitone) bytes in a WavelistRec


@dataclass
class Kind:
    p: int              # generator 1's slot
    q: int              # generator 2's slot
    d: int              # q's note is d keys above p's (in the sequence's keys)
    slot: int = -1
    pairs: list[tuple[_Note, _Note]] = field(default_factory=list)
    scale: tuple[float, float] = (1.0, 1.0)     # generator volumes (the louder 1)
    vels: list[int] = field(default_factory=list)   # each pair's velocity (at CC7 127)


@dataclass
class ShareReport:
    kinds: list[tuple[str, int, int]] = field(default_factory=list)    # (name, interval, pairs)

    def line(self) -> str:
        if not self.kinds:
            return "none"
        return (f"{sum(n for *_, n in self.kinds)} pairs in one voice: "
                + "; ".join(f"{name} {d:+d} x{n}" for name, d, n in self.kinds))


def _wl(gen: int, i: int) -> int:
    return gen * GEN2 + ENVELOPE_SIZE + i * WAVELIST_SIZE


def _tops(inst: Instrument) -> list[int]:
    return [inst.raw[_wl(0, i)] for i in range(WAVELISTS)]


def transposed(wl: bytes, d: int) -> bytes | None:
    """WavelistRec `wl` with both oscillators tuned `d` semitones up (octave and semitone bytes;
    a silent oscillator is left as it is), or None if an octave leaves 0-6."""
    b = bytearray(wl)
    for (o, s), vol in zip(TUNING_AT, (_VOL_A, _VOL_B)):
        if not b[vol]:
            continue
        total = b[o] * 12 + b[s] + d
        if not 0 <= total // 12 <= 6:
            return None
        b[o], b[s] = divmod(total, 12)
    return bytes(b)


def _level(vel: int, cc7: int) -> float:
    return register(127, vel, cc7)


def _velocity_for(level: float) -> int:
    """The velocity whose level at CC7 127 is nearest `level` (the shared slot's CC7 stays 127)."""
    return min(range(1, 128), key=lambda v: abs(_level(v, 127) - level))


class _Busy:
    """Notes held at once over time (all slots, drums as held), for max-over-a-span queries."""

    def __init__(self, notes: list[_Note], end: int):
        ev = sorted([(n.on, 1) for n in notes] + [(n.off if n.off is not None else end, -1) for n in notes])
        self.t, self.c, c = [], [], 0
        for t, dc in ev:
            c += dc
            if self.t and self.t[-1] == t:
                self.c[-1] = c
            else:
                self.t.append(t)
                self.c.append(c)

    def peak(self, a: int, b: int) -> int:
        i = max(0, bisect.bisect_right(self.t, a) - 1)
        j = max(i + 1, bisect.bisect_left(self.t, b))
        return max(self.c[i:j], default=0)


def find(seq: Sequence, forms: dict[int, Instrument], kit_slots: set[int], layers: bool, chords: bool,
         free: list[int], costly: set[int] | frozenset[int] = frozenset()) -> list[Kind]:
    """The kinds to share (Kind.pairs filled, one free slot each), by the rules above. `costly`:
    slots whose form is a single design sampled for sharing; a kind using one needs COSTLY_PAIRS."""
    tick_s = 30 / (96 * seq.tempo)
    end = seq.items[-1].time if seq.items else 0
    notes = _notes(seq)
    cc, cc_at = list(seq.channel_volume), {}
    barred = set()
    for i, it in enumerate(seq.items):
        kind, slot = it.status & 0xF0, it.status & 0x0F
        if kind == 0xB0 and it.data[0] == 7:
            cc[slot] = it.data[1]
        elif kind == 0xB0 and it.data[0] == 64 and it.data[1]:
            barred.add(slot)
        elif kind == 0xE0 and it.data != bytes([0, 64]):
            barred.add(slot)
        elif kind == 0x90:
            cc_at[i] = cc[slot]
    busy = _Busy(notes, end)
    win = WINDOW_S / tick_s
    ok = [n for n in notes if n.slot not in kit_slots and n.slot in forms and n.slot not in barred
          and n.off is not None and n.off > n.on]
    ok.sort(key=lambda n: (n.on, n.slot, n.key))
    level = lambda n: _level(n.vel, cc_at[n.on_i])
    cands: dict[tuple[int, int, int], list[tuple[_Note, _Note]]] = {}
    for i, x in enumerate(ok):
        for y in ok[i + 1:]:
            if y.on - x.on > win:
                break
            a, b = (x, y) if (x.slot, x.key) < (y.slot, y.key) else (y, x)
            if a.slot == b.slot and not (chords and b.key > a.key):
                continue
            if a.slot != b.slot and not layers:
                continue
            da, db = a.off - a.on, b.off - b.on
            if abs(da - db) * tick_s > max(DUR_S, DUR_SHARE * max(da, db) * tick_s):
                continue
            if busy.peak(min(a.on, b.on), max(a.off, b.off)) < BUSY:
                continue
            if forms[a.slot].zone_index(a.key) is None or top_key_zone(_tops(forms[b.slot]), b.key) is None:
                continue
            cands.setdefault((a.slot, b.slot, b.key - a.key), []).append((a, b))
    used: set[int] = set()
    kinds: list[Kind] = []
    free = list(free)
    while free and cands:
        live = {k: [(a, b) for a, b in ps if id(a) not in used and id(b) not in used] for k, ps in cands.items()}
        k, ps = max(live.items(), key=lambda kv: (len(kv[1]), -kv[0][0], -kv[0][1], -kv[0][2]))
        del cands[k]
        if len(ps) < MIN_PAIRS:
            break
        p, q, d = k
        least = COSTLY_PAIRS if {p, q} & set(costly) else MIN_PAIRS
        if len(ps) < least:
            continue
        if any(transposed(forms[q].raw[_wl(0, z)], d) is None
               for z in range(WAVELISTS) if forms[q].raw[_wl(0, z)]):
            continue
        ratios = [level(b) / level(a) for a, b in ps]
        med = statistics.median(ratios)
        keep = []
        for (a, b), r in zip(ps, ratios):
            if abs(20 * math.log10(r / med)) <= LEVEL_DB and id(a) not in used and id(b) not in used:
                keep.append((a, b))
                used |= {id(a), id(b)}
        if len(keep) < least:
            for a, b in keep:
                used -= {id(a), id(b)}
            continue
        scale = (1.0, med) if med <= 1 else (1 / med, 1.0)
        # the note's level is the louder generator's: generator 1's note when it is the louder
        vels = [_velocity_for(level(a) if med <= 1 else level(b)) for a, b in keep]
        kinds.append(Kind(p, q, d, free.pop(0), keep, scale, vels))
    return kinds


MAX_ZONES = WAVELISTS


def instrument(kind: Kind, fp: Instrument, fq: Instrument, sides: tuple[int, int] | None) -> Instrument:
    """The shared slot: generator 1 `fp`'s sound, generator 2 `fq`'s `kind.d` semitones up, in
    zones over the keys the pairs play (each the pair of zones there; adjacent ones merged,
    the one with fewer notes giving way, down to 8)."""
    keys = sorted(a.key for a, _ in kind.pairs)
    tq = _tops(fq)
    runs: list[list] = []                   # [lo, z1, z2, notes]
    for k in keys:
        z = (fp.zone_index(k), top_key_zone(tq, k + kind.d))
        if runs and (runs[-1][1], runs[-1][2]) == z:
            runs[-1][3] += 1
        else:
            runs.append([k, *z, 1])
    while len(runs) > MAX_ZONES:
        i = min(range(len(runs) - 1), key=lambda i: runs[i][3] + runs[i + 1][3])
        a, b = runs[i], runs[i + 1]
        keep = a if a[3] >= b[3] else b
        runs[i:i + 2] = [[a[0], keep[1], keep[2], a[3] + b[3]]]
    runs[0][0] = 0
    raw = bytearray(fp.raw[:ENVELOPE_SIZE] + bytes(WAVELISTS * WAVELIST_SIZE)
                    + fq.raw[:ENVELOPE_SIZE] + bytes(WAVELISTS * WAVELIST_SIZE))
    for i, (lo, z1, z2, _) in enumerate(runs):
        top = runs[i + 1][0] if i + 1 < len(runs) else 127
        for gen, src, z, d, s in ((0, fp, z1, 0, kind.scale[0]), (1, fq, z2, kind.d, kind.scale[1])):
            wl = bytearray(transposed(src.raw[_wl(0, z):_wl(0, z) + WAVELIST_SIZE], d))
            wl[0] = top
            for v in (_VOL_A, _VOL_B):
                if wl[v]:
                    wl[v] = max(1, min(127, round(wl[v] * s)))
            if sides is not None:
                wl[_STEREO] = sides[gen]
            raw[_wl(gen, i):_wl(gen, i) + WAVELIST_SIZE] = wl
    name = f"{fp.name.strip()[:7]}+{fq.name.strip()[:7]}" if kind.p != kind.q else f"{fp.name.strip()[:11]} {kind.d:+d}"
    return Instrument(name[:15], bytes(raw))


def side_pair(lp: float | None, lq: float | None) -> tuple[int, int] | None:
    """Each generator's side from its sound's left share (None: no stereo)."""
    if lp is None or lq is None:
        return None
    side = lambda l: LEFT if l > 0.5 else RIGHT if l < 0.5 else None
    sp, sq = side(lp), side(lq)
    if sp is None and sq is None:
        return LEFT, RIGHT
    if sp is None:
        sp = LEFT if sq == RIGHT else RIGHT
    if sq is None:
        sq = LEFT if sp == RIGHT else RIGHT
    return sp, sq


def free_slots(seq: Sequence, bank: Bank, kit_slots: set[int]) -> list[int]:
    played = {it.status & 0x0F for it in seq.items if it.status & 0xF0 in (0x80, 0x90, 0xB0, 0xE0)}
    return [s for s in range(INSTRUMENTS) if s not in kit_slots and s not in played
            and not any(bank.instruments[s].raw)]


def share(seq: Sequence, bank: Bank, forms: dict[int, Instrument], kit_slots: set[int], layers: bool, chords: bool,
          lefts: dict[int, float] | None = None, costly: set[int] | frozenset[int] = frozenset()
          ) -> tuple[Sequence, dict[int, tuple[int, int, int]], ShareReport]:
    """`seq` with the kinds found (find) on shared slots, and those slots added to `bank` (in
    place). `forms`: slot -> its sound in generator 1 alone (retuned as the slot is). `lefts`:
    slot -> left share, with stereo. Returns the sequence, shared slot -> (its first slot, its
    second, the interval) for msthin (`parents`, `intervals`), and the report."""
    rep = ShareReport()
    kinds = find(seq, forms, kit_slots, layers, chords, free_slots(seq, bank, kit_slots), costly)
    if not kinds:
        return seq, {}, rep
    items = list(seq.items)
    gone: set[int] = set()
    for kd in kinds:
        sides = side_pair(lefts.get(kd.p), lefts.get(kd.q)) if lefts is not None else None
        bank.instruments[kd.slot] = instrument(kd, forms[kd.p], forms[kd.q], sides)
        rep.kinds.append((bank.instruments[kd.slot].name, kd.d, len(kd.pairs)))
        for (a, b), vel in zip(kd.pairs, kd.vels):
            on = items[a.on_i]
            items[a.on_i] = SeqItem(on.track, min(a.on, b.on), 0x90 | kd.slot, bytes([a.key, vel]))
            off = items[a.off_i]
            items[a.off_i] = SeqItem(off.track, max(a.off, b.off), 0x80 | kd.slot, off.data)
            gone |= {b.on_i, b.off_i}
    # by time, keeping the items' order within a tick: putting note-offs first would end a
    # zero-length note before it starts, and its key's later note-offs would each end the note
    # before (MIDI Synth pairs them first in, first out: MI152's organ held to the next strike)
    order = sorted((i for i in range(len(items)) if i not in gone), key=lambda i: items[i].time)
    out = replace(seq, items=[items[i] for i in order])
    return out, {kd.slot: (kd.p, kd.q, kd.d) for kd in kinds}, rep
