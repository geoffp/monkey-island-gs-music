# SPDX-License-Identifier: GPL-3.0-or-later
"""Thin a MIDI Synth sequence to its voice limit before MIDI Synth has to steal.

MIDI Synth has 7 voices and frees one only when both its envelopes reach zero (ERS p.16);
past that it steals the "least noticeable" voice, which in MI1 is often a held bass or lead
note (docs/iigs-midisynth.md "Voice pressure"). This replays the sequence against the bank's
envelopes (as midisynth_voices does) and frees voices itself, with the NTP build's rules
(docs/ninjatrackerplus.md "Track allocation"):

1. **One note per key,** as on the MT-32: striking a key that is still sounding ends the old
   note there (a key struck twice at one tick plays once).
2. **When a note-on would need an eighth voice, a releasing note gives way** (its note-off
   has passed and its release is still sounding). Its note-off moves earlier, just enough
   for the release to be over by the new note-on: the same as NTP cutting a release, which
   MIDI Synth can't do itself. In NTP's order: a release already silent, then one from a
   part with more than `PROTECT` notes sounding (a chord loses one voice of many; a bass line
   or a solo keeps its tail), then the quietest, then the one nearest its end.
   2a. **MIDI Synth's lag:** on the DOC, MIDI Synth sometimes steals a voice although the
   envelope model freed one a few ms earlier (stealcheck, 2026-11-21: mostly short Kit A hits
   and kit hits ended by their own re-strike). So a voice free for less than `FREE_LAG_S`
   still counts; at an eighth voice its note-off moves `FREE_LAG_S` earlier,
   cutting only the last of a tail that is nearly over, or, if it can't, it counts as free.
   It never causes a drop or a held note's end by itself.
2b. **A faded held note gives way** (2026-11-22, MI160's opening: Marimba's tune lost its
   first notes to its own earlier notes, held 4.7 s but faded 12-20 dB after a second): a
   held note at least `FADED_DB` below its own peak (envelope level x velocity) ends, the most
   faded first. Drums excepted. Sustained sounds don't fade, so this only frees tails of
   decaying sounds the MIDI holds long (pedal-style).
3. **Nothing releasing or faded: the new note is dropped,** unless it belongs to a small part (its
   slot has at most `PROTECT` notes sounding, itself included) or is a drum. Then a held note
   of another part ends early instead, never a line's or a drum's: one from a part of more
   than `PROTECT` notes first, a part's only note (often the tune) last; within that an inner
   chord note before its bottom, its bottom before its top; then the quietest. NTP has 15-odd
   tracks and rarely gets here; MIDI Synth's 7 voices often fill with parts of one or two
   notes (MI160: a 2-note organ chord, Marimba, Panpipes, Xylophone and two drum hits), and
   without this the bass is dropped there.
   3b. **A bigger chord gives way:** a note of any part may also end a held note of a part
   holding at least as many notes as its own would (MI160: the 4-note organ pad gives inner notes to
   Marimba's second and third), by the same order.
   3a. Before dropping, **a decaying part's new note ends its own quietest held note** if
   that one is at least `SAME_PART_DB` below the new note's peak (a percussive arpeggio
   keeps its newest notes, as a stealing synth would). A sustained chord's notes are level,
   so the new one is still dropped there.

Drum hits: with `drum_seconds` each hit lasts as long as its own sample, for a kit that stops
at note-off (msbank.sharp_kits); a kit's envelope otherwise holds every hit as long as its
longest sample, and a fading hit can't be shortened. A hit ends the same drum's previous one.

Before all that, a line's new note ends the line's previous note if it is still held by no more
than `LEGATO_S` past the new note-on: a bass line plays one note at a time, and MI1's overlap by
a few ticks. (Since 2026-11-22: a line's note held on under the next is not a legato overlap.)

Roles in the report: `line` (a slot whose notes nearly all start alone: bass lines, solos),
`drum` (kit slots), and in a chord part `top`, `bottom` or `inner`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .midisynth import ENVELOPE_SIZE, Bank, SeqItem, Sequence
from .midisynth_voices import FULL_SCALE, GEN2_ENVELOPE, VOICES, _ramp, envelope_end

PROTECT = 2                 # NTP's steal_protect: parts of this many notes or fewer are spared
SILENT = 2                  # an envelope level (of 127, x velocity) this low counts as silent
LINE_SHARE = 0.85           # (report) a slot is a line when this share of its notes start alone...
LEGATO_S = 0.06             # ...not counting a note that ends within this of the next one's start
MARGIN_S = 0.01             # free a voice this long before the note-on (MIDI Synth ticks 5 ms)
FREE_LAG_S = 0.02           # a voice this recently free may still be busy to MIDI Synth (rule 2a)
FADED_DB = 12.0             # rule 2b: a held note this far below its own peak gives way
SAME_PART_DB = 3.0          # rule 3a: a part's held note this far below its new note's peak gives way to it


def envelope_level(e: bytes, held: float, at: float) -> float:
    """Level (0-127) of a 16-byte EnvelopeRec `at` s after note-on, for a note held `held` s
    (the ramps of midisynth_voices.envelope_end)."""
    held_segments = [(e[0], e[1]), (e[2], e[3]), (e[4], e[5]), (e[6], e[7])]
    t, lvl = 0.0, 0.0
    for target, rate in held_segments:
        dur = _ramp(rate, abs(target - lvl))
        stop = min(held, at)
        if t + dur >= stop:
            lvl = lvl + (target - lvl) * ((stop - t) / dur if dur else 1)
            if at <= held:
                return lvl
            break
        t, lvl = t + dur, float(target)
        if lvl == 0:
            return 0.0
    if at <= held:
        return lvl                                  # holding at sustain
    t = held
    for target, rate in [(e[8], e[9]), (e[10], e[11]), (0, e[12])]:
        if lvl <= target:
            continue
        dur = _ramp(rate, lvl - target)
        if t + dur >= at:
            return lvl - (lvl - target) * ((at - t) / dur if dur else 1)
        t, lvl = t + dur, float(target)
    return 0.0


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
    dropped: bool = False
    new_off: int | None = None      # set when the note is ended early


@dataclass
class ThinReport:
    notes: int = 0
    restruck: int = 0                                           # notes ended by their key struck again
    lag_cut: int = 0                                            # nearly free voices ended earlier (rule 2a)
    dropped: dict[str, int] = field(default_factory=dict)       # role -> notes dropped
    released: dict[str, int] = field(default_factory=dict)      # role -> releases cut short
    held_cut: dict[str, int] = field(default_factory=dict)      # role -> held notes ended early
    faded: dict[str, int] = field(default_factory=dict)         # role -> faded held notes ended (rule 2b, 3a)
    cut_seconds: float = 0.0                                    # held time removed (both kinds)

    def line(self) -> str:
        fmt = lambda d: ", ".join(f"{k} {v}" for k, v in sorted(d.items(), key=lambda kv: -kv[1])) or "none"
        n = lambda d: sum(d.values())
        return (f"{self.notes} notes; re-struck {self.restruck}; tails ended {FREE_LAG_S * 1000:.0f} ms early {self.lag_cut}; dropped {n(self.dropped)} ({fmt(self.dropped)}); "
                f"releases cut {n(self.released)} ({fmt(self.released)}); "
                f"faded notes ended {n(self.faded)} ({fmt(self.faded)}); "
                f"held notes ended {n(self.held_cut)} ({fmt(self.held_cut)}); {self.cut_seconds:.1f} s cut")


def _notes(seq: Sequence) -> list[_Note]:
    """Note-ons paired with note-offs, first in first out per slot and key."""
    sounding: dict[tuple[int, int], list[_Note]] = {}
    out: list[_Note] = []
    for i, it in enumerate(seq.items):
        kind, slot = it.status & 0xF0, it.status & 0x0F
        if kind not in (0x80, 0x90):
            continue
        k = (slot, it.data[0])
        if kind == 0x90 and it.data[1] > 0:
            n = _Note(slot, it.data[0], it.data[1], it.time, None, i, None)
            sounding.setdefault(k, []).append(n)
            out.append(n)
        elif sounding.get(k):
            n = sounding[k].pop(0)
            n.off, n.off_i = it.time, i
    return out


def _drum_lengths(notes: list[_Note], kit_slots: set[int], drum_seconds: dict, tick_s: float) -> None:
    """Each drum hit lasts as long as its own sample (`drum_seconds`, (slot, key) -> s), not
    the 50 ms gate mid2seq gives it: with a kit that stops at note-off (msbank.sharp_kits),
    its voice is then free when its sound is over."""
    for n in notes:
        sec = drum_seconds.get((n.slot, n.key)) if n.slot in kit_slots else None
        if sec is not None:
            n.new_off = n.on + max(1, math.ceil(sec / tick_s))


def _one_per_key(notes: list[_Note], end: int, rep: ThinReport) -> None:
    """Rule 1: a re-struck key ends its sounding note at the new onset; a second strike at
    the same tick is dropped. (Each note keeps the note-off it was paired with, moved: the old
    note's to the new onset, so neither ends the other.)"""
    last: dict[tuple[int, int], _Note] = {}
    for n in sorted(notes, key=lambda n: n.on):
        k = (n.slot, n.key)
        o = last.get(k)
        o_off = o.new_off if o is not None and o.new_off is not None else o.off if o is not None else None
        if o is not None and not o.dropped and n.on < (o_off if o_off is not None else end):
            if n.on == o.on:
                n.dropped = True
                rep.dropped["restruck"] = rep.dropped.get("restruck", 0) + 1
                continue
            o.new_off = n.on
            rep.restruck += 1
        last[k] = n


def _roles(notes: list[_Note], kit_slots: set[int], end: int, tick_s: float) -> None:
    off = lambda n: n.new_off if n.new_off is not None else n.off if n.off is not None else end
    legato = LEGATO_S / tick_s
    by_slot: dict[int, list[_Note]] = {}
    for n in notes:
        if not n.dropped:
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
            keys = [m.key for m in ns if m is n or m.on <= n.on < off(m)]     # n: even if zero length
            n.role = ("top" if len(keys) == 1 or n.key == max(keys)
                      else "bottom" if n.key == min(keys) else "inner")


def thin(seq: Sequence, bank: Bank, kit_slots: set[int] | frozenset[int] = frozenset(),
         voices: int = VOICES, drum_seconds: dict | None = None,
         free_lag: float = FREE_LAG_S) -> tuple[Sequence, ThinReport]:
    """A copy of `seq` that never needs more than `voices` voices with `bank`'s envelopes.
    With `drum_seconds`, drum hits last their samples' lengths (`_drum_lengths`)."""
    tick_s = 30 / (96 * seq.tempo)
    end = seq.items[-1].time if seq.items else 0
    notes = _notes(seq)
    rep = ThinReport(notes=len(notes))
    if drum_seconds:
        _drum_lengths(notes, set(kit_slots), drum_seconds, tick_s)
    _one_per_key(notes, end, rep)
    _roles(notes, set(kit_slots), end, tick_s)
    kits = set(kit_slots)

    envs = lambda n: (bank.instruments[n.slot].raw[:ENVELOPE_SIZE],
                      bank.instruments[n.slot].raw[GEN2_ENVELOPE:GEN2_ENVELOPE + ENVELOPE_SIZE])
    cur_off = lambda n: n.new_off if n.new_off is not None else (n.off if n.off is not None else end)

    def env_free(n: _Note, off: int) -> float:
        held = (off - n.on) * tick_s
        return n.on * tick_s + max(envelope_end(e, held) for e in envs(n))

    def level(n: _Note, t: float) -> float:
        held, at = (cur_off(n) - n.on) * tick_s, t - n.on * tick_s
        return max(envelope_level(e, held, at) for e in envs(n)) * n.vel / FULL_SCALE

    def peak(n: _Note) -> float:
        return max(e[0] for e in envs(n)) * n.vel / FULL_SCALE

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

    def end_early(a: _Note, x: int, kind: dict[str, int]) -> None:
        if x <= a.on:                   # nothing left (a note-off can't precede its note-on)
            drop(a)
            return
        rep.cut_seconds += (cur_off(a) - x) * tick_s
        kind[a.role] = kind.get(a.role, 0) + 1
        a.new_off = x
        free_t[id(a)] = env_free(a, x)

    def drop(a: _Note) -> None:
        a.dropped = True
        rep.dropped[a.role] = rep.dropped.get(a.role, 0) + 1

    free_t: dict[int, float] = {id(n): env_free(n, cur_off(n)) for n in notes if not n.dropped}
    active: list[_Note] = []
    first = {"line": 0, "drum": 1, "top": 2, "bottom": 3, "inner": 4}     # at one tick, the bass and tune first
    for n in sorted((n for n in notes if not n.dropped), key=lambda n: (n.on, first[n.role])):
        t = n.on * tick_s
        active = [a for a in active if not a.dropped and free_t[id(a)] > t - free_lag]
        part = lambda a: sum(1 for b in active if b.slot == a.slot)
        while len(active) >= voices:
            # rule 2a: a voice whose envelopes reached 0 only just now may not be free to MIDI
            # Synth yet: end it `free_lag` earlier (a near-silent tail), or if it can't, take the risk
            near = [a for a in active if free_t[id(a)] <= t]
            if near:
                cut = [(a, x) for a in near for x in [latest_off(a, t - free_lag)]
                       if x is not None and x > a.on]
                if cut:
                    a, x = min(cut, key=lambda ax: (level(ax[0], t - free_lag), -ax[1]))
                    rep.lag_cut += 1
                    a.new_off = x
                    old, free_t[id(a)] = free_t[id(a)], env_free(a, x)
                    rep.cut_seconds += old - free_t[id(a)]
                else:
                    a = min(near, key=lambda a: free_t[id(a)])
                active.remove(a)
                continue
            # a line plays one note at a time: its previous note, still held (legato), ends here
            # (only a legato overlap: a note held on under the next, e.g. MI160's Marimba arpeggio
            # held 4.6 s, is no legato and goes by the rules below)
            prev = [(a, x) for a in active if n.role == "line" and a.slot == n.slot
                    and (cur_off(a) - n.on) * tick_s <= LEGATO_S
                    for x in [latest_off(a, t - MARGIN_S)] if x is not None and x > a.on]
            if prev:
                a, x = max(prev, key=lambda ax: ax[1])
                end_early(a, x, rep.released)
                active.remove(a)
                continue
            # rule 2: a release gives way (note-off passed, release still sounding)
            rel = [(a, x) for a in active if cur_off(a) <= n.on
                   for x in [latest_off(a, t - MARGIN_S)] if x is not None]
            if rel:
                a, x = min(rel, key=lambda ax: (level(ax[0], t) > SILENT, part(ax[0]) <= PROTECT,
                                                level(ax[0], t), free_t[id(ax[0])], cur_off(ax[0])))
                end_early(a, x, rep.released)
                active.remove(a)
                continue
            # rule 2b: a held note faded far below its peak gives way
            fade = [(a, x, level(a, t) / pk) for a in active if a.slot not in kits and cur_off(a) > n.on
                    for pk in [peak(a)] if pk > 0 and level(a, t) <= pk * 10 ** (-FADED_DB / 20)
                    for x in [latest_off(a, t - MARGIN_S)] if x is not None]
            if fade:
                a, x, _ = min(fade, key=lambda f: (f[2], -f[0].on))
                end_early(a, x, rep.faded)
                active.remove(a)
                continue
            # rule 3: nothing releasing. A small part's note (or a drum) ends any other part's held
            # note; another's ends one of a part holding more notes than its own would (3b)
            small = n.slot in kits or part(n) + 1 <= PROTECT
            held = [(a, x) for a in active if a.slot not in kits and a.role != "line" and a.slot != n.slot
                    and (small or part(a) >= part(n) + 1)
                    for x in [latest_off(a, t - MARGIN_S)] if x is not None]
            if not held:
                # rule 3a: the new note's own part has a held note well below the new one's peak
                own = [(a, x) for a in active if a.slot == n.slot and n.slot not in kits and cur_off(a) > n.on
                       and level(a, t) <= peak(n) * 10 ** (-SAME_PART_DB / 20)
                       for x in [latest_off(a, t - MARGIN_S)] if x is not None]
                if own:
                    a, x = min(own, key=lambda ax: (level(ax[0], t), ax[0].on))
                    end_early(a, x, rep.faded)
                    active.remove(a)
                    continue
                drop(n)
                break
            rank = {"inner": 0, "bottom": 1, "top": 2}
            a, x = min(held, key=lambda ax: (part(ax[0]) <= PROTECT, part(ax[0]) == 1, rank[ax[0].role],
                                             level(ax[0], t), -ax[0].on))
            end_early(a, x, rep.held_cut)
            active.remove(a)
        if not n.dropped:
            active.append(n)

    drop_i = {i for n in notes if n.dropped for i in (n.on_i, n.off_i) if i is not None}
    moved = {n.off_i: n for n in notes if not n.dropped and n.new_off is not None and n.off_i is not None}
    # a zero-length note's note-off stays after its note-on (moved ones never are zero length)
    zero = {n.off_i for n in notes if n.off_i is not None and n.off == n.on}
    items: list[tuple[int, int, float, SeqItem]] = []
    for i, it in enumerate(seq.items):
        if i in drop_i:
            continue
        if i in moved:              # note-offs go before anything else at their tick
            items.append((moved[i].new_off, 0, i, SeqItem(it.track, moved[i].new_off, it.status, it.data)))
        else:
            items.append((it.time, 0 if it.status & 0xF0 == 0x80 and i not in zero else 1, i, it))
    for n in notes:                 # notes never released that now end
        if not n.dropped and n.new_off is not None and n.off_i is None:
            items.append((n.new_off, 0, math.inf, SeqItem(seq.items[n.on_i].track, n.new_off, 0x80 | n.slot,
                                                           bytes([n.key, 0x40]))))
    items.sort(key=lambda e: e[:3])
    return Sequence(**{**seq.__dict__, "items": [e[3] for e in items]}), rep
