# SPDX-License-Identifier: GPL-3.0-or-later
"""Steal check: does MIDI Synth steal voices from a sequence on the emulated DOC, and how long
do its voices linger after note-off?

`just midisynth-stealcheck "160 162" "pairs song"` puts the named songs of those per-song
profiles on a small MSPLAY disk, and `midisynth-stealcheck run` plays each in GSSquared
(through gs2-mcp, driving MSPLAY's "MSPLAYMB" mailbox), sampling all 32 oscillators every
17-33 ms into build/<game>/seq/stealcheck/<profile>/<song>.jsonl. `analyse` (also run after
`run`) then:

- groups the oscillators into MIDI Synth's voices (4 oscillators each, `VOICE_OSCS`) and cuts
  each voice's log into *episodes*: one note each, from a start (the voice wakes, or its
  frequency changes, or its attack oscillator starts again) to its end (all four
  oscillators halted, or the next start);
- matches the sequence's own notes (from its .SEQ, after thinning) to episodes by time and
  frequency register and wave pages (the bank's tuning and zones give each note's), with an offset
  between the two clocks that follows the matches (`align`);
- reports **steals**: a note that never got a voice (`dropped`), a held note whose voice was
  taken for another note before its note-off (`held`), and a release cut by another note
  (`release`); plus notes MIDI Synth ended early itself, leaving the voice idle (`cut`), and
  the most voices sounding at once;
- and **release behaviour**: per instrument, how long its voices stay busy after note-off
  (against the envelope model's figure), how long of that generator 1 sits more than
  `LOW_DB` below its peak, and the bank's release rates.

Results: docs/iigs-midisynth.md "Measured: steals and release tails on the DOC".
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import statistics
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import games
from .midisynth import ENVELOPE_SIZE, Bank, Sequence, played_key
from .midisynth_voices import GEN2_ENVELOPE, envelope_end

OSCILLATORS = 32
VOICE_OSCS = 4                  # Gen 1 A/B, Gen 2 A/B (docs/iigs-midisynth.md "how MIDI Synth drives the DOC")
A4_FREQ = 2197                  # DOC frequency register of A4 at octave 4, semitone 0, fine 0
FREQ_TOL = 0.012                # a fifth of a semitone
VOTE_NOTES = 50                 # the first offset is voted on by this many notes (the clock drifts)
ONSET_TOL_S = 0.06              # a note's voice starts within this of its note-on (after the clock fit)
LOW_DB = -12                    # (tails) generator 1's volume this far below its peak
TICK_WINDOW_S = 1.0             # (frame_times) smoothing of the emulated clock
TRACK = 9                       # (align) the clock offset follows the median of this many matches
TICK_EVERY = 5                  # (sample) read MSPLAY's tick count every this many samples
VOICES = 7                      # oscillators 0-27; MIDI Synth keeps 28-31 for itself
SAMPLE_SLEEP_S = 0.004
BOOT_TIMEOUT_S = 60
TAIL_S = 3.0                    # sample this long after the song's last item
FREED_FREQ = 0xFF00             # frequency registers at or above this: a voice MIDI Synth freed


# ---------------------------------------------------------------------------
# Sampling (needs the emulator)

class Mailbox:
    """MSPLAY's mailbox ("MSPLAYMB", then words cmd, arg, state, folder, song, secs, error,
    plays, banks; docs/iigs-midisynth.md "MSPLAY"). A stale copy of the file may sit in a
    bank (bank $7F in GSSquared; the live one was in bank 3), so the live one is the copy
    that answers a command."""
    SIG = b"MSPLAYMB"
    WORDS = ("cmd", "arg", "state", "folder", "song", "secs", "error", "plays", "banks")

    def __init__(self, gs, addr: int):
        self.gs, self.at = gs, addr + len(self.SIG)

    @classmethod
    def find(cls, gs, timeout: float = BOOT_TIMEOUT_S) -> Mailbox:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            time.sleep(3)
            # FINDMEM searches at most 64 KB. Not banks 0 and 1: reading their $C0xx soft
            # switches through the debugger upsets the machine (MSPLAY stops polling).
            for bank in range(2, 0x80):
                try:
                    hits = json.loads(gs.call("find_mem", domain="MAIN", address=bank << 16, length=0x10000,
                                              pattern=cls.SIG.hex(), max_hits=4)).get("hits", [])
                except (RuntimeError, ValueError):
                    hits = []
                for hit in hits:                        # the live one answers a command
                    mb = cls(gs, hit)
                    if mb.read()["state"] in (0, 1, 2, 3) and mb.command(4, 0, timeout=2):
                        return mb
                    gs.call("write_mem", domain="MAIN", address=mb.at, data="0000")   # not this one
        raise RuntimeError("MSPLAY's mailbox not found (did the disk boot?)")

    # MSPLAY's `lasttick` (GetTick's low word, stored on every pass of its main loop) sits
    # this far before the signature (msplay.s "Data": lasttick, then 7 words, 3 longs and
    # two 32-byte tables): an emulated 60 Hz clock, readable without pausing the machine.
    TICK_BEFORE_SIG = 90

    def tick(self) -> int:
        at = self.at - len(self.SIG) - self.TICK_BEFORE_SIG
        raw = bytes.fromhex(json.loads(self.gs.call("read_mem", domain="MAIN", address=at, length=2))["hex"])
        return raw[0] | raw[1] << 8

    def read(self) -> dict[str, int]:
        text = self.gs.call("read_mem", domain="MAIN", address=self.at, length=2 * len(self.WORDS))
        raw = bytes.fromhex(json.loads(text)["hex"])
        return {w: raw[2 * i] | raw[2 * i + 1] << 8 for i, w in enumerate(self.WORDS)}

    def command(self, cmd: int, arg: int = 0, timeout: float = 5) -> bool:
        """Write arg, then cmd; True once MSPLAY has taken it (cleared cmd)."""
        self.gs.call("write_mem", domain="MAIN", address=self.at + 2, data=f"{arg & 0xFF:02x}{arg >> 8:02x}")
        self.gs.call("write_mem", domain="MAIN", address=self.at, data=f"{cmd:02x}00")
        t0 = time.monotonic()
        while self.read()["cmd"]:
            if time.monotonic() - t0 > timeout:
                return False
            time.sleep(0.05)
        return True


@dataclass(frozen=True)
class Run:
    profile: str
    folder_index: int
    song: str               # sound id
    song_index: int
    seconds: float
    log: Path


def plan_runs(game: games.GameInfo, profiles: list[str], songs: list[str], out: Path,
              only: list[str] | None = None, only_songs: list[str] | None = None) -> list[Run]:
    """The runs for a disk staged with one folder per profile in `profiles` (msdisk sorts
    folders by name, songs by sound id): their folder and song indices in MSPLAY's index.
    `only`, `only_songs`: run just these profiles and songs (the disk still has all of
    `profiles` and `songs`)."""
    cfg = tomllib.loads(game.config("midisynth.toml").read_text())
    folders = {p: cfg["profiles"][p]["folder"].upper() for p in profiles}
    order = sorted(folders.values())
    runs = []
    for p in only or profiles:
        for i, sid in enumerate(sorted(songs, key=int)):
            if only_songs and sid not in only_songs:
                continue
            seq = Sequence.from_bytes((game.build_dir / "seq" / p / game.song_file(sid, "SEQ")).read_bytes())
            runs.append(Run(p, order.index(folders[p]), sid, i, seq.seconds(), out / p / f"{game.prefix}{sid}.jsonl"))
    return runs


RECORD_BOOT_TIMEOUT_S = 240    # booting with SDL's disk audio driver takes longer (2026-11-22)


def sample(config: Path, mcp: Path, gs2: Path, runs: list[Run], record: Path | None = None) -> None:
    """Boot `config` once and play every run's song, logging the 32 oscillators as JSONL:
    a header line, then {"t", "o": [[freq, control, vol, ptr, size, res] x 32], "tick"}
    lines (t: host seconds; tick, every TICK_EVERY lines: MSPLAY's 60 Hz tick count, the
    emulated clock) and
    {"t", "mb": state} every so often.
    `record`: GSSquared's output written there instead of to the speakers (SDL's disk audio
    driver: 44.1 kHz stereo s16le, the whole session from launch), and each run's header gets
    `rec_s`, the host seconds from launch to its song command, to find it in the file."""
    import os
    from .gs2client import GS2
    if record is not None:
        record.parent.mkdir(parents=True, exist_ok=True)
        for k, v in (("SDL_AUDIO_DRIVER", "disk"), ("SDL_AUDIO_DISK_OUTPUT_FILE", str(record.resolve())),
                     ("SDL_AUDIODRIVER", "disk"), ("SDL_DISKAUDIOFILE", str(record.resolve()))):   # SDL3, SDL2
            os.environ[k] = v
    with GS2(str(mcp.resolve()), str(gs2.resolve())) as gs:
        launched = time.monotonic()
        gs.call("launch", platform="IIgs", extra_args=[str(config.resolve())])
        mb = Mailbox.find(gs, RECORD_BOOT_TIMEOUT_S if record else BOOT_TIMEOUT_S)   # (and looping off)
        for r in runs:
            r.log.parent.mkdir(parents=True, exist_ok=True)
            if not mb.command(3, r.folder_index) or mb.read()["folder"] != r.folder_index:
                raise RuntimeError("MSPLAY didn't take the folder command")
            print(f"{r.profile} {r.song}: {r.seconds:.0f} s -> {r.log}", flush=True)
            with r.log.open("w") as f:
                t0 = time.monotonic()
                f.write(json.dumps({"profile": r.profile, "song": r.song, "seconds": r.seconds,
                                    **({"rec_s": round(t0 - launched, 3)} if record else {})}) + "\n")
                mb.command(1, r.song_index)
                n, playing_at = 0, None
                while (now := time.monotonic() - t0) < r.seconds + TAIL_S + (playing_at or 0):
                    hdr, oscs = gs.ensoniq()
                    row = {"t": round(now, 4), "o": [[o.freq, o.control, o.vol, o.ptr, o.size, o.res] for o in oscs]}
                    if n % TICK_EVERY == 0:
                        row["tick"] = mb.tick()
                    f.write(json.dumps(row) + "\n")
                    n += 1
                    if n % 25 == 0 or playing_at is None:
                        st = mb.read()["state"]
                        f.write(json.dumps({"t": round(time.monotonic() - t0, 4), "mb": st}) + "\n")
                        if playing_at is None and st == 1:
                            playing_at = time.monotonic() - t0
                    time.sleep(SAMPLE_SLEEP_S)
            mb.command(2)
            time.sleep(1.0)


# ---------------------------------------------------------------------------
# Analysis (pure: tested in tests/test_midisynth_stealcheck.py)

def frame_times(rows: list[dict]) -> list[float]:
    """Each sample's time in emulated seconds. MSPLAY's tick count (`tick`, 60 Hz, 16 bits,
    in some samples) is the emulated clock but steps in 1/60 s; host time (`t`) is smooth but
    drifts against the emulator by tens of ms. So: host time plus the median of (tick time -
    host time) over the ticked samples within `TICK_WINDOW_S`. Without ticks: host time."""
    ticked = [r for r in rows if "tick" in r]
    if not ticked:
        return [r["t"] for r in rows]
    hosts, diffs, base, last = [], [], 0, ticked[0]["tick"]
    for r in ticked:
        if r["tick"] < last:
            base += 0x10000
        last = r["tick"]
        hosts.append(r["t"])
        diffs.append((base + r["tick"]) / 60 - r["t"])
    import bisect
    out = []
    for r in rows:
        lo = bisect.bisect_left(hosts, r["t"] - TICK_WINDOW_S)
        hi = bisect.bisect_right(hosts, r["t"] + TICK_WINDOW_S)
        window = diffs[lo:hi] or [diffs[min(lo, len(diffs) - 1)]]
        out.append(r["t"] + statistics.median(window) - diffs[0])
    return out


@dataclass
class Episode:
    """One note on one voice, as seen on the DOC."""
    voice: int
    start: float                    # emulated seconds
    end: float                      # last sample it was seen running
    freq_a: int                     # generator 1's oscillators' frequency registers at its start
    freq_b: int
    pages: tuple[int, int] = (-1, -1)   # and their wave pages
    peak: int = 0                   # highest volume register of generator 1
    vols: list[tuple[float, int]] = field(default_factory=list)   # (t, generator 1's volume)
    ended_by: str = "halt"          # "halt": all oscillators stopped; "restart": another note took the voice
    blip: bool = False              # started and stopped between two samples (seen by its registers)


def episodes(rows: list[dict], times: list[float] | None = None, voices: int = VOICES) -> list[Episode]:
    """Cut each voice's samples into notes. A voice is oscillators 4v..4v+3 (generator 1 A
    and B, generator 2 A and B); it runs while any of them does. A note starts when the
    voice wakes, and again (`restart`, another note on the same voice) when generator 1's
    frequencies change or its oscillator A (the attack) starts again while the voice runs;
    it ends when every oscillator is halted. A note too short to be seen running (a drum
    hit between two samples) still leaves generator 1's new frequencies and wave pointers in
    the halted oscillators: a `blip`, put halfway between the two samples."""
    times = times if times is not None else [r["t"] for r in rows]
    out: list[Episode] = []
    cur: list[Episode | None] = [None] * voices
    a_ran = [False] * voices
    regs: list[tuple | None] = [None] * voices
    prev_t = times[0] if times else 0.0
    for t, r in zip(times, rows):
        for v in range(voices):
            g = r["o"][v * VOICE_OSCS:(v + 1) * VOICE_OSCS]
            running = [not o[1] & 1 for o in g]
            now = (g[0][0], g[0][3], g[1][0], g[1][3])
            was, regs[v] = regs[v], now
            e = cur[v]
            if not any(running):
                # (MIDI Synth sets the frequency's high byte to $FF in a voice it frees: not a note)
                if e is None and was is not None and now != was and not a_ran[v] and g[0][0] < FREED_FREQ:
                    mid = (prev_t + t) / 2
                    out.append(Episode(v, mid, mid, g[0][0], g[1][0], (g[0][3] >> 8, g[1][3] >> 8), blip=True))
                cur[v], a_ran[v] = None, False
                continue
            fa, fb = g[0][0], g[1][0]
            if e is not None and ((fa, fb) != (e.freq_a, e.freq_b) or (running[0] and not a_ran[v])):
                e.ended_by = "restart"
                e = None
            a_ran[v] = running[0]
            if e is None:
                e = Episode(v, t, t, fa, fb, (g[0][3] >> 8, g[1][3] >> 8))
                cur[v] = e
                out.append(e)
            e.end = t
            vol = max(g[0][2] if running[0] else 0, g[1][2] if running[1] else 0)
            e.peak = max(e.peak, vol)
            e.vols.append((t, vol))
        prev_t = t
    return out


def _tuning_freq(raw: bytes, at: int, key: int) -> float:
    """The frequency register for `key` of the oscillator whose (octave, semitone, fine)
    tuning bytes start at `at` (docs/iigs-midisynth.md: 2197 at A4, octave 4)."""
    octave, semi, fine = raw[at], raw[at + 1], raw[at + 2]
    semi = semi - 256 if semi > 127 else semi
    fine = fine - 256 if fine > 127 else fine
    return A4_FREQ * 2 ** ((key - 69) / 12 + octave - 4 + (semi + fine / 64) / 12)


def played_keys(key: int) -> list[int]:
    """The keys MIDI Synth sounds `key` at (midisynth.played_key: keys below 36 rise by
    octaves into 36-47, keys above 96 fall into 85-96)."""
    return [played_key(key)]


def zone_index(inst, key: int) -> int | None:
    """The wavelist MIDI Synth plays for `key` (Instrument.zone_index: the first whose
    TopKey is greater than the key)."""
    return inst.zone_index(key)


def note_freqs(bank: Bank, slot: int, key: int) -> list[tuple[float, float]]:
    """The frequency registers MIDI Synth may give generator 1's oscillators A and B for
    `key` (one pair per `played_keys`)."""
    inst = bank.instruments[slot]
    i = zone_index(inst, key)
    if i is None:
        return []
    at = ENVELOPE_SIZE + i * 16
    return [(_tuning_freq(inst.raw, at + 7, k), _tuning_freq(inst.raw, at + 13, k)) for k in played_keys(key)]


def note_pages(bank: Bank, slot: int, key: int) -> tuple[int, int]:
    """The wave pages of generator 1's oscillators A and B for `key`."""
    inst = bank.instruments[slot]
    i = zone_index(inst, key)
    if i is None:
        return (-1, -1)
    wl = inst.gen1_wavelists()[i]
    return (wl.addr_a, wl.addr_b)


@dataclass
class Note:
    slot: int
    key: int
    vel: int
    on: float                       # sequence seconds
    off: float | None
    freqs: list[tuple[float, float]]
    free: float                     # when the envelope model frees its voice (sequence seconds)
    pages: tuple[int, int] = (-1, -1)
    ep: Episode | None = None


def seq_notes(seq: Sequence, bank: Bank) -> list[Note]:
    """The sequence's notes (note-ons paired first in first out per slot and key), with the
    envelope model's free time (midisynth_voices.envelope_end, both generators)."""
    tick_s = 30 / (96 * seq.tempo)
    held: dict[tuple[int, int], list[Note]] = {}
    out: list[Note] = []
    for it in seq.items:
        kind, slot = it.status & 0xF0, it.status & 0x0F
        if kind not in (0x80, 0x90):
            continue
        k = (slot, it.data[0])
        if kind == 0x90 and it.data[1] > 0:
            n = Note(slot, it.data[0], it.data[1], it.time * tick_s, None, note_freqs(bank, slot, it.data[0]), 0.0,
                     note_pages(bank, slot, it.data[0]))
            held.setdefault(k, []).append(n)
            out.append(n)
        elif held.get(k):
            held[k].pop(0).off = it.time * tick_s
    end = seq.seconds()
    for n in out:
        raw = bank.instruments[n.slot].raw
        h = (n.off if n.off is not None else end) - n.on
        n.free = n.on + max(envelope_end(raw[:ENVELOPE_SIZE], h), envelope_end(raw[GEN2_ENVELOPE:GEN2_ENVELOPE + ENVELOPE_SIZE], h))
    return out


def _freq_ok(ep: Episode, n: Note) -> bool:
    """Whether `ep` can be note `n`: generator 1 reads the note's wave (A or B) at its frequency."""
    if not (ep.pages[0] == n.pages[0] or ep.pages[1] == n.pages[1]):
        return False
    return any(abs(x - y) <= FREQ_TOL * y + 1 for f in n.freqs for x, y in ((ep.freq_a, f[0]), (ep.freq_b, f[1])))


class Clock:
    """Sequence time -> emulated time: an offset that follows the matched notes (MIDI Synth's
    clock runs a fraction of a percent off the file's nominal tempo, and the sampling is
    jittery), as (sequence t, offset) points, held flat between them."""

    def __init__(self, points: list[tuple[float, float]]):
        self.points = sorted(points) or [(0.0, 0.0)]
        self._ts = [p[0] for p in self.points]

    def offset(self, seq_t: float) -> float:
        import bisect
        i = bisect.bisect_right(self._ts, seq_t) - 1
        return self.points[max(i, 0)][1]

    def emu(self, seq_t: float) -> float:
        return seq_t + self.offset(seq_t)

    def seq(self, emu_t: float) -> float:
        guess = emu_t - self.points[0][1]
        return emu_t - self.offset(emu_t - self.offset(guess))


def align(notes: list[Note], eps: list[Episode]) -> Clock:
    """Match notes to episodes and fit the clock. A first pass starts from the offset that
    lines up the most of the first VOTE_NOTES note-ons with episode starts of their
    frequency (10 ms bins); note by note in time order, each takes the unused episode of its
    frequency that starts nearest its expected time (within ONSET_TOL_S), and the offset
    follows the median of the last `TRACK` matches. The emulated clock drifts against the
    sequence's (about 0.9% in MI160), so a second pass starts from the first pass's
    straight-line fit, which also places the notes before the first matches."""
    if not eps or not notes:
        return Clock([])
    by_start = sorted(eps, key=lambda e: e.start)
    starts = [e.start for e in by_start]
    order = sorted(notes, key=lambda n: n.on)
    votes: dict[int, int] = {}
    for n in order[:VOTE_NOTES]:
        i, j = bisect.bisect_left(starts, n.on - 1.0), bisect.bisect_right(starts, n.on + 3.0)
        for e in by_start[i:j]:
            if not e.blip and _freq_ok(e, n):          # (a blip's time is only known to a sample)
                b = round((e.start - n.on) / 0.01)
                votes[b] = votes.get(b, 0) + 1
    if not votes:
        return Clock([])
    off = 0.01 * max(votes, key=lambda b: votes[b] + votes.get(b - 1, 0) + votes.get(b + 1, 0))
    clock = _match(order, by_start, starts, lambda t: off)
    pts = clock.points[1:]
    if len(pts) >= 2:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
        for n in notes:
            n.ep = None
        clock = _match(order, by_start, starts, lambda t: my + slope * (t - mx))
    return clock


def _match(order: list[Note], by_start: list[Episode], starts: list[float], guess) -> Clock:
    """One matching pass (see align): `guess(seq_t)` is the offset until TRACK matches."""
    used: set[int] = set()
    recent: list[float] = []
    points = [(order[0].on, guess(order[0].on))]
    for n in order:
        off = statistics.median(recent) if len(recent) >= TRACK else guess(n.on)
        want = n.on + off
        i, j = bisect.bisect_left(starts, want - ONSET_TOL_S), bisect.bisect_right(starts, want + ONSET_TOL_S)
        cand = [e for e in by_start[i:j] if id(e) not in used and _freq_ok(e, n)]
        if not cand:
            continue
        e = min(cand, key=lambda e: abs(e.start - want))
        used.add(id(e))
        n.ep = e
        if not e.blip:
            recent = (recent + [e.start - n.on])[-TRACK:]
            points.append((n.on, statistics.median(recent) if len(recent) >= TRACK else guess(n.on)))
    return Clock(points)


@dataclass
class Steal:
    kind: str           # dropped, held, release, cut, restruck
    note: Note
    lost_s: float       # held or release time lost
    busy: int = 0       # voices sounding at the time (the note's own excluded)
    releasing: int = 0  # of which past their note-off


@dataclass
class SongResult:
    notes: list[Note]
    episodes: list[Episode]
    clock: Clock
    steals: list[Steal]
    max_voices: int
    sample_dt: float
    unseen: int = 0     # unmatched notes too short to be seen between two samples


GAP_DT = 5      # frames this many sample spacings apart: the sampler stalled (host side), nothing seen between


def frame_gaps(times: list[float], dt: float) -> list[tuple[float, float]]:
    """(last frame before, first frame after) of each stretch the sampler didn't see: frames
    over GAP_DT x dt apart. MI160's pairs-hybrid log (2026-11-22) had 1.36 s without frames,
    and its 14 notes there counted as dropped although the emulator played on."""
    return [(a, b) for a, b in zip(times, times[1:]) if b - a > GAP_DT * dt]


def find_steals(notes: list[Note], eps: list[Episode], clock: Clock, dt: float,
                end: float, gaps: list[tuple[float, float]] = ()) -> tuple[list[Steal], int]:
    """Notes that never got a voice (`dropped`), and notes whose voice was cut early: taken
    for another note before their note-off (`held`), halted before it and before the envelope
    model frees them, the voice left idle (`cut`: not a steal, MIDI Synth ended the note
    itself), or taken before the envelope model frees them (`release`). `dt` is the sample spacing: a voice can't be seen to end
    closer than that, and an unmatched note that would sound less than 2 dt may simply not
    have been seen (counted as unseen, not dropped). An unmatched note whose key is still
    sounding on a voice that starts its envelope again at the note's time (generator 1's
    volume jumps up) is `restruck`: MIDI Synth played it on that voice, which the matching
    can't tell from the old note (same frequency and wave). Notes starting after `end` (emulated
    seconds, the log's end) aren't judged, nor (counted unseen) a note that starts in one of
    `gaps` (frame_gaps) or whose voice was last seen just before one. Returns (steals, unseen)."""
    in_gap = lambda t: any(a - dt <= t <= b for a, b in gaps)
    owner = {id(n.ep): n for n in notes if n.ep is not None}
    live = [e for e in eps if not e.blip]

    def load(t: float, me: Note) -> tuple[int, int]:
        busy = rel = 0
        for e in live:
            if e.start <= t <= e.end and e is not me.ep:
                busy += 1
                o = owner.get(id(e))
                rel += o is not None and o.off is not None and clock.emu(o.off) < t
        return busy, rel

    out, unseen = [], 0
    for n in notes:
        t_on = clock.emu(n.on)
        if t_on > end - 0.2:
            continue
        if in_gap(t_on) or (n.ep is not None and in_gap(n.ep.end + dt)):
            unseen += 1
            continue
        if n.ep is None:
            if _restruck(n, t_on, live, owner, dt):
                out.append(Steal("restruck", n, 0.0, *load(t_on, n)))
                continue
            life = min(n.off if n.off is not None else n.free, n.free) - n.on
            if life < 2 * dt:
                unseen += 1
                continue
            out.append(Steal("dropped", n, (n.off if n.off is not None else n.free) - n.on, *load(t_on, n)))
            continue
        if n.ep.blip:
            continue
        gone = clock.seq(n.ep.end + dt)
        if gone >= n.free - 2 * dt or (n.off is not None and gone >= n.off - 2 * dt and n.ep.ended_by == "halt"):
            continue
        t_gone = n.ep.end + dt
        if n.off is not None and gone < n.off - 2 * dt and (n.ep.ended_by == "restart" or n.free > gone + 0.1):
            out.append(Steal("held" if n.ep.ended_by == "restart" else "cut", n, n.off - gone, *load(t_gone, n)))
        elif n.ep.ended_by == "restart" and (n.off is None or gone >= n.off - 2 * dt):
            out.append(Steal("release", n, n.free - gone, *load(t_gone, n)))
    return out, unseen


RESTRIKE_RISE = 4       # a volume register rise this big between two samples restarts an envelope


def _restruck(n: Note, t_on: float, live: list[Episode], owner: dict, dt: float) -> bool:
    for e in live:
        o = owner.get(id(e))
        if o is None or o is n or (o.slot, o.key) != (n.slot, n.key) or not e.start < t_on <= e.end + dt:
            continue
        if any(abs(t2 - t_on) <= 2 * dt and v2 >= v1 + RESTRIKE_RISE
               for (_, v1), (t2, v2) in zip(e.vols, e.vols[1:])):
            return True
    return False


def analyse_rows(rows: list[dict], seq: Sequence, bank: Bank) -> SongResult:
    samples = [r for r in rows if "o" in r]
    times = frame_times(samples)
    eps = episodes(samples, times)
    notes = seq_notes(seq, bank)
    clock = align(notes, eps)
    dt = statistics.median(b - a for a, b in zip(times, times[1:])) if len(times) > 1 else 0.02
    steals, unseen = find_steals(notes, eps, clock, dt, times[-1] if times else 0.0, frame_gaps(times, dt))
    most = 0
    for r in samples:
        most = max(most, sum(1 for v in range(VOICES)
                             if any(not o[1] & 1 for o in r["o"][v * VOICE_OSCS:(v + 1) * VOICE_OSCS])))
    return SongResult(notes, eps, clock, steals, most, dt, unseen)


@dataclass
class Tail:
    """One released note's tail on the DOC (seconds after its note-off)."""
    busy_s: float               # until the voice is free (all its oscillators halted)
    model_s: float              # what the envelope model predicts
    low_s: float                # of the busy time, with generator 1 below LOW_DB of its peak


def tails(res: SongResult) -> dict[int, list[Tail]]:
    """Per slot: released notes whose voice ended by itself (halted) after note-off."""
    out: dict[int, list[Tail]] = {}
    low = 10 ** (LOW_DB / 20)
    restruck = [s.note for s in res.steals if s.kind == "restruck"]
    for n in res.notes:
        e = n.ep
        if e is None or e.blip or n.off is None or e.ended_by != "halt":
            continue
        if any((r.slot, r.key) == (n.slot, n.key) and n.on < r.on and res.clock.emu(r.on) <= e.end + res.sample_dt
               for r in restruck):
            continue                    # its voice went on to play the re-strike
        t_off = res.clock.emu(n.off)
        if e.end < t_off:
            continue
        end = e.end + res.sample_dt / 2
        under = [t for t, v in e.vols if t >= t_off and v < e.peak * low]
        low_s = end - min(under) if under else 0.0
        out.setdefault(n.slot, []).append(Tail(end - t_off, n.free - n.off, low_s))
    return out


def release_rates(bank: Bank, slot: int) -> str:
    """Release 1-3 (level/rate) of both generators, for the report."""
    raw = bank.instruments[slot].raw
    def gen(at: int) -> str:
        e = raw[at:at + ENVELOPE_SIZE]
        return f"{e[8]}/{e[9]} {e[10]}/{e[11]} 0/{e[12]}"
    return f"{gen(0)} | {gen(GEN2_ENVELOPE)}"


QUIET_DB = -20             # a voice taken this far below its peak lost only a near-silent tail


def _quiet_when_taken(s: Steal) -> bool:
    e = s.note.ep
    return bool(e is not None and e.vols and e.peak and e.vols[-1][1] <= e.peak * 10 ** (QUIET_DB / 20))


def report(res: SongResult, bank: Bank, label: str) -> list[str]:
    name = lambda slot: bank.instruments[slot].name or f"slot {slot}"
    matched = sum(1 for n in res.notes if n.ep is not None)
    lines = [f"{label}: {len(res.notes)} notes, {matched} matched to DOC voices, {res.unseen} too short to see; "
             f"clock offset {res.clock.points[0][1]:.3f} to {res.clock.points[-1][1]:.3f} s; sampled every {res.sample_dt * 1000:.0f} ms; "
             f"most voices at once {res.max_voices}"]
    for kind in ("dropped", "held", "release", "cut", "restruck"):
        ss = [s for s in res.steals if s.kind == kind]
        by_inst: dict[str, int] = {}
        for s in ss:
            by_inst[name(s.note.slot)] = by_inst.get(name(s.note.slot), 0) + 1
        inst = ", ".join(f"{k} {v}" for k, v in sorted(by_inst.items(), key=lambda kv: -kv[1]))
        full = sum(1 for s in ss if s.busy >= VOICES - 1)
        quiet = sum(1 for s in ss if _quiet_when_taken(s))
        title = {"cut": "cut short, voice left idle", "restruck": "re-struck on its own voice (not a steal)"}
        lines.append(f"  {title.get(kind, 'steals ' + kind)}: {len(ss)}" + (f" ({inst}; {sum(s.lost_s for s in ss):.1f} s lost; "
                                                     f"{full} with all other voices busy"
                                                     + (f"; {quiet} below {QUIET_DB} dB of their peak when taken" if kind in ("held", "release") else "")
                                                     + ")" if ss else ""))
        for s in sorted(ss, key=lambda s: s.note.on)[:15]:
            n = s.note
            lines.append(f"    {n.on:7.2f} s slot {n.slot:2d} key {n.key:3d} vel {n.vel:3d} {name(n.slot):<14} "
                         f"{s.lost_s:5.2f} s lost; other voices {s.busy}, {s.releasing} of them released")
    lines.append(f"  release tails (note-off to voice free, ended by itself), seconds: slot instrument n "
                 f"DOC median/p90, model median, below {LOW_DB} dB median; release level/rate g1 | g2")
    p90 = lambda xs: xs[min(len(xs) - 1, int(0.9 * len(xs)))]
    for slot, ts in sorted(tails(res).items()):
        b = sorted(t.busy_s for t in ts)
        lines.append(f"    {slot:2d} {name(slot):<14} {len(ts):4d}  {statistics.median(b):5.2f}/{p90(b):5.2f}  "
                     f"{statistics.median(t.model_s for t in ts):5.2f}  {statistics.median(t.low_s for t in ts):5.2f}  "
                     f"{release_rates(bank, slot)}")
    return lines


def load_rows(log: Path) -> tuple[dict, list[dict]]:
    lines = log.read_text().splitlines()
    return json.loads(lines[0]), [json.loads(x) for x in lines[1:]]


def analyse_log(log: Path, seq_dir: Path, game: games.GameInfo) -> tuple[SongResult, Bank, str]:
    meta, rows = load_rows(log)
    seq = Sequence.from_bytes((seq_dir / game.song_file(meta["song"], "SEQ")).read_bytes())
    bank = Bank.from_bytes((seq_dir / seq.bank_name).read_bytes())
    return analyse_rows(rows, seq, bank), bank, f"{meta['profile']} {game.prefix}{meta['song']}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    games.add_argument(ap)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "analyse"):
        p = sub.add_parser(name)
        p.add_argument("--songs", nargs="+", required=True, help="sound ids")
        p.add_argument("--profiles", nargs="+", required=True,
                       help="per-song MIDI Synth profiles: all those on the test disk (they set its folder order)")
        p.add_argument("--only", nargs="+", help="run or analyse just these of --profiles")
        p.add_argument("--only-songs", nargs="+", help="run or analyse just these of --songs")
        p.add_argument("--out", type=Path, help="logs (default build/<game>/seq/stealcheck)")
        if name == "run":
            p.add_argument("--config", type=Path, required=True, help=".gs2 machine config booting the test disk")
            p.add_argument("--mcp", type=Path, default=Path("vendor/bin/gs2-mcp"))
            p.add_argument("--gs2", type=Path, default=Path("vendor/gssquared/GSSquared-x86_64.AppImage"))
            p.add_argument("--record", type=Path, help="write GSSquared's audio here (raw 44.1 kHz stereo s16le)")
    args = ap.parse_args(argv)
    game = games.load(args.game)
    out = args.out or game.build_dir / "seq/stealcheck"
    songs = [s for a in args.songs for s in a.split()]
    profiles = [s for a in args.profiles for s in a.split()]
    only = [s for a in args.only for s in a.split()] if args.only else None
    only_songs = [s for a in args.only_songs for s in a.split()] if args.only_songs else None
    runs = plan_runs(game, profiles, songs, out, only, only_songs)
    if args.cmd == "run":
        sample(args.config, args.mcp, args.gs2, runs, args.record)
    text = []
    for r in runs:
        if not r.log.exists():
            text.append(f"{r.profile} {r.song}: no log")
            continue
        res, bank, label = analyse_log(r.log, game.build_dir / "seq" / r.profile, game)
        text += report(res, bank, label)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.txt").write_text("\n".join(text) + "\n")
    print("\n".join(text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
