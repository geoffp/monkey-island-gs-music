# SPDX-License-Identifier: GPL-3.0-or-later
"""Thin a MIDI Synth sequence to its voice limit before MIDI Synth has to steal.

MIDI Synth has 7 voices and frees one only when both its envelopes reach zero (ERS p.16);
past that it steals the "least noticeable" voice, which in MI1 is often a held bass or lead
note (docs/iigs-midisynth.md "Voice pressure"). This replays the sequence against the bank's
envelopes (midisynth_voices) and, whenever a note-on would need an eighth voice, frees one
itself, choosing what is cheapest to lose:

- end a sounding note early: its note-off moves to the latest tick whose release is over
  by the new note-on (a note in its release tail loses only the end of its held part);
- or drop a note entirely (the new one, or one whose cut would leave nothing).

The cost of a choice is the held time it removes (capped at 2 s; a dropped note at least
0.3 s, a drum hit 0.5 s, since a lost onset is what is heard) x velocity x a weight for the
note's role. Roles: a slot whose notes nearly all start alone is a `line` (bass lines,
solos: at least `LINE_SHARE` of its notes, ignoring a previous note that ends within
`LEGATO_S`, as MI1's bass lines overlap by a few ticks); kit slots are `drum`; in a slot that plays chords the highest held note is `top`
(often the tune), the lowest `bottom`, the rest `inner`. So chords lose inner voices first,
and bass and lead lines keep theirs. Notes struck again on a key that is still sounding are
never cut (MIDI Synth pairs their note-offs by key; a moved one could end the wrong note).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .midisynth import ENVELOPE_SIZE, Bank, SeqItem, Sequence
from .midisynth_voices import GEN2_ENVELOPE, VOICES, envelope_end

WEIGHTS = {"line": 8.0, "drum": 6.0, "top": 4.0, "bottom": 2.0, "inner": 1.0}
MAX_LOSS_S = 2.0            # a longer note counts as 2 s held
DROP_MIN_S = 0.3            # a dropped note costs at least this much held time (its onset is heard)...
DRUM_DROP_S = 0.5           # ...and a drum hit this much (it's gated short, but the hit is the sound)
LINE_SHARE = 0.85          # a slot is a line when this share of its notes start alone...
LEGATO_S = 0.06             # ...not counting a note that ends within this of the next one's start
MARGIN_S = 0.01             # free a voice this long before the note-on (MIDI Synth ticks 5 ms)


@dataclass
class _Note:
    slot: int
    key: int
    vel: int
    on: int                 # tick
    off: int | None         # tick of its note-off, None if never released
    on_i: int               # item indices
    off_i: int | None
    role: str = ""
    cuttable: bool = True
    dropped: bool = False
    new_off: int | None = None      # set when the note is ended early


@dataclass
class ThinReport:
    notes: int = 0
    dropped: dict[str, int] = field(default_factory=dict)       # role -> notes dropped
    cut: dict[str, int] = field(default_factory=dict)           # role -> notes ended early
    cut_seconds: float = 0.0                                    # held time removed by cuts

    def line(self) -> str:
        fmt = lambda d: ", ".join(f"{k} {v}" for k, v in sorted(d.items(), key=lambda kv: -kv[1])) or "none"
        return (f"{self.notes} notes; dropped {sum(self.dropped.values())} ({fmt(self.dropped)}); "
                f"ended early {sum(self.cut.values())} ({fmt(self.cut)}, {self.cut_seconds:.1f} s)")


def _notes(seq: Sequence) -> list[_Note]:
    """Note-ons paired with note-offs (oldest sounding note of the slot and key first, as
    midisynth_voices.spans)."""
    sounding: dict[tuple[int, int], list[_Note]] = {}
    out: list[_Note] = []
    for i, it in enumerate(seq.items):
        kind, slot = it.status & 0xF0, it.status & 0x0F
        if kind not in (0x80, 0x90):
            continue
        k = (slot, it.data[0])
        if kind == 0x90 and it.data[1] > 0:
            n = _Note(slot, it.data[0], it.data[1], it.time, None, i, None)
            if sounding.get(k):                 # re-struck while sounding: neither may be cut
                n.cuttable = False
                for o in sounding[k]:
                    o.cuttable = False
            sounding.setdefault(k, []).append(n)
            out.append(n)
        elif sounding.get(k):
            n = sounding[k].pop(0)
            n.off, n.off_i = it.time, i
    return out


def _roles(notes: list[_Note], kit_slots: set[int], end: int, tick_s: float) -> None:
    off = lambda n: n.off if n.off is not None else end
    legato = LEGATO_S / tick_s
    by_slot: dict[int, list[_Note]] = {}
    for n in notes:
        by_slot.setdefault(n.slot, []).append(n)
    for slot, ns in by_slot.items():
        if slot in kit_slots:
            for n in ns:
                n.role = "drum"
            continue
        alone = sum(1 for n in ns if not any(m is not n and m.on <= n.on and off(m) - n.on > legato for m in ns))
        if alone >= LINE_SHARE * len(ns):
            for n in ns:
                n.role = "line"
            continue
        for n in ns:
            keys = [m.key for m in ns if m.on <= n.on < off(m)]
            n.role = ("top" if len(keys) == 1 or n.key == max(keys)     # a lone note in a chord part: its top
                      else "bottom" if n.key == min(keys) else "inner")


def thin(seq: Sequence, bank: Bank, kit_slots: set[int] | frozenset[int] = frozenset(),
         voices: int = VOICES) -> tuple[Sequence, ThinReport]:
    """A copy of `seq` that never needs more than `voices` voices with `bank`'s envelopes."""
    tick_s = 30 / (96 * seq.tempo)
    end = seq.items[-1].time if seq.items else 0
    notes = _notes(seq)
    _roles(notes, set(kit_slots), end, tick_s)
    rep = ThinReport(notes=len(notes))

    def env_free(n: _Note, off: int) -> float:
        raw = bank.instruments[n.slot].raw
        held = (off - n.on) * tick_s
        return n.on * tick_s + max(envelope_end(raw[:ENVELOPE_SIZE], held),
                                   envelope_end(raw[GEN2_ENVELOPE:GEN2_ENVELOPE + ENVELOPE_SIZE], held))

    cur_off = lambda n: n.new_off if n.new_off is not None else (n.off if n.off is not None else end)
    free_t: dict[int, float] = {id(n): env_free(n, cur_off(n)) for n in notes}

    def latest_off(n: _Note, by: float) -> int | None:
        """The latest note-off tick (from its start to its current note-off) that frees n's
        voice by `by` seconds, or None if even ending it at once is too late."""
        lo, hi = n.on, cur_off(n)
        if env_free(n, lo) > by:
            return None
        while lo < hi:                          # envelope_end grows with the held time
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if env_free(n, mid) <= by else (lo, mid - 1)
        return lo

    weight = lambda n: WEIGHTS[n.role] * n.vel / 127
    held_s = lambda n, frm: min(max(cur_off(n) - frm, 0) * tick_s, MAX_LOSS_S)
    drop_s = lambda n: DRUM_DROP_S if n.role == "drum" else max(held_s(n, n.on), DROP_MIN_S)
    order = sorted(notes, key=lambda n: (n.on, -WEIGHTS[n.role], -n.vel))
    active: list[_Note] = []
    for n in order:
        t = n.on * tick_s
        active = [a for a in active if free_t[id(a)] > t]
        while len(active) >= voices:
            options: list[tuple[float, int, _Note, int | None]] = [(weight(n) * drop_s(n), 0, n, None)]
            for a in active:
                if not a.cuttable:
                    continue
                x = latest_off(a, t - MARGIN_S)
                if x is None:
                    continue
                if x <= a.on:                   # nothing left: drop it
                    options.append((weight(a) * drop_s(a), 1, a, None))
                else:
                    options.append((weight(a) * held_s(a, x), 1, a, x))
            _, _, victim, x = min(options, key=lambda o: (o[0], o[1]))
            if x is None:
                victim.dropped = True
                rep.dropped[victim.role] = rep.dropped.get(victim.role, 0) + 1
                if victim is n:
                    break
                active.remove(victim)
            else:
                rep.cut_seconds += (cur_off(victim) - x) * tick_s
                if victim.new_off is None:
                    rep.cut[victim.role] = rep.cut.get(victim.role, 0) + 1
                victim.new_off = x
                free_t[id(victim)] = env_free(victim, x)
                active.remove(victim)
        if not n.dropped:
            active.append(n)

    drop_i = {i for n in notes if n.dropped for i in (n.on_i, n.off_i) if i is not None}
    moved = {n.off_i: n for n in notes if not n.dropped and n.new_off is not None and n.off_i is not None}
    items: list[tuple[int, int, int, SeqItem]] = []
    for i, it in enumerate(seq.items):
        if i in drop_i:
            continue
        if i in moved:
            items.append((moved[i].new_off, 0, i, SeqItem(it.track, moved[i].new_off, it.status, it.data)))
        else:
            items.append((it.time, 1, i, it))
    track_of = {n.on_i: seq.items[n.on_i].track for n in notes}
    for n in notes:                             # notes never released that were ended early
        if not n.dropped and n.new_off is not None and n.off_i is None:
            items.append((n.new_off, 0, math.inf, SeqItem(track_of[n.on_i], n.new_off, 0x80 | n.slot,
                                                           bytes([n.key, 0x40]))))
    items.sort(key=lambda e: e[:3])
    out = Sequence(**{**seq.__dict__, "items": [e[3] for e in items]})
    return out, rep
