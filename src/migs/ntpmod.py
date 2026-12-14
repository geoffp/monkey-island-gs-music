# SPDX-License-Identifier: GPL-3.0-or-later
"""A game's MT-32 MIDI -> multi-channel ProTracker MOD, built to NinjaTrackerPlus' constraints.

The MOD is the primary artefact: it renders on the desktop (ffmpeg/libopenmpt) and converts
to .NTP for the IIGS. See docs/ninjatrackerplus.md. This module is the build: configuration
(the game's ntp.toml: defaults < sample-set mode < trial variant < per-song overrides), the sample
set for each song (ntpsamples: Munt renders packed as NTP packs DOC RAM), the arrangement
(ntpsong: tracks, timing, levels) and the MOD file (modfile).

Sample sets: "per-song" gives each song only the sounds it plays and spends its free DOC RAM
on longer loops; "shared" builds one set for every song, byte-identical in each file, so a
game could keep it resident (like the MIDI Synth bank) if its player kept the instruments in
DOC RAM between songs; whether a game wants that is open (plans/docsim2.md).
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import ctypes.util
import gc
import functools
import hashlib
import io
import math
import multiprocessing
import os
import sys
import tomllib
import time
import traceback
from typing import NamedTuple
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import audio, docram, docsim2, docvolume, games, mt32rom, ntplayers, pitchplan, slotpool, sounds
from .docsim import NoteError, key_hz
from .imuse import read_timbres
from .modfile import mod_file
from .mt32 import GM_DRUM_NAMES, rhythm_keys
from .munt import SR, Munt
from .ntpsamples import (MAX_SAMPLES, PAL, ModSample, best_tuning, build_samples, cached_render, cc7_curve, forget_renders, floor_time,
                         median_velocities, ref_velocity, sample_velocity, set_sample_velocities,
                         DrumStep, drum_steps, is_steady, loop_problems, loop_summary, ntp_block, ntp_doc_pages, period_tables, rate_summary,
                         build_drum, build_melodic, plan_loops_valued, SHOT, size_label)
from .ntpsong import RHYTHM, Note, convert_song, ntp_oscillators, plan_tracks, program_of, read_notes, sample_for

SAMPLE_SETS = ("per-song", "shared")


def ntp_spec(spec: dict, conf: dict, mode: str | None = None, variant: str | None = None) -> dict:
    """The bank spec (mt32sounds.toml) plus ntp.toml's NTP-only `[[melodic]]` sounds. An extra sound takes
    its `covers` away from the shared bank's merges (NTP has DOC RAM the 16-slot MIDI Synth
    bank doesn't), e.g. Pipe Org 2, which MI1.BNK plays with Elec Org 2's sample. A sound's
    `modes` names sample-set modes or build variants (a trial's own sound)."""
    extra = [m for m in conf.get("melodic", [])
             if mode is None or "modes" not in m or {mode, variant} & set(m["modes"])]
    taken = {p for m in extra for p in m["covers"]}
    melodic = [{**m, "covers": [p for p in m["covers"] if p not in taken]} for m in spec["melodic"]]
    return {**spec, "melodic": [m for m in melodic if m["covers"]] + list(extra)}


def unmerged(spec: dict) -> dict:
    """`spec` without its merges (mode option `merges = false`): each sound keeps only its own
    program or rhythm key. A melodic program it covered is left uncovered, so sounds.complete
    gives it a default sound (its preset, at its median key); a rhythm key it covered becomes a
    drum of its own, the same length, named by its GM name. The 16-slot MIDI Synth bank needs
    the merges; NTP's per-song sets may not (docs/ninjatrackerplus.md)."""
    melodic = [{**m, "covers": [m["program"]] if m["program"] in m["covers"] else m["covers"][:1]}
               for m in spec["melodic"]]
    names = {e["name"] for e in [*spec["melodic"], *spec["drum"]]}
    drum = []
    for d in spec["drum"]:
        drum.append({**d, "covers": [d["key"]]})
        for k in d["covers"]:
            if k != d["key"]:
                name = GM_DRUM_NAMES.get(k, f"Rhythm {k}")
                name = name if name not in names else f"{name} (key {k})"
                names.add(name)
                drum.append({**d, "name": name, "key": k, "covers": [k]})
    return {**spec, "melodic": melodic, "drum": drum}


def merge_options(spec: dict) -> dict[str, list[tuple[str, int]]]:
    """The merges `spec` makes, as (sound name, program or rhythm key it also plays): what
    `merges = "priced"` decides per song (_priced_merges)."""
    return {"melodic": [(m["name"], p) for m in spec["melodic"] for p in m["covers"] if p != m["program"]],
            "drum": [(d["name"], k) for d in spec["drum"] for k in d["covers"] if k != d["key"]]}


def _priced_merges(spec: dict, opts: dict, songs: list[tuple[list[Note], dict]], cfg: dict, tables, munt: Munt,
                   log, force: frozenset = frozenset(), grants: list | None = None) -> dict:
    """`spec` (unmerged) with the merges worth making for these songs (`merges = "priced"`):
    a program (rhythm key) the song plays shares a merged sound's sample when playing its
    notes from that sample scores at most `merge_max_cost_db` (docsim2, dB) worse than its own
    sample does, both built as they would ship at their best (a steady sound at its longest raw
    loop). Synth brass on the trombone was heard as harsh,
    the toms sharing one sample as no loss (docs/similarity-measures.md).
    `force`: sounds merged whatever they cost (a loop took their pages back: sample_set).
    `grants` collects the own samples kept, as (name, dB gained, "melodic" or "drum")."""
    limit = cfg.get("merge_max_cost_db", 1.0)
    hold = spec.get("hold_seconds", 2.0)
    held: dict[int, dict[int, float]] = {}
    hits = _rhythm_hits(songs)
    for notes, chan_prog in songs:
        for n in notes:
            if n.channel != RHYTHM:
                w = held.setdefault(program_of(n, chan_prog), {})
                _add_held(w, n)
    scorer = docsim2_scorer(munt, cfg)
    cfg1 = {**cfg, "one_shots": False}
    max_loop = cfg.get("max_loop_bytes", 16384)

    def best_loop(m: dict, keys: tuple[int, int]) -> ModSample:
        """The sample at its longest raw loop if it is steady: a sound's identity can be in its
        movement (Violin 2's vibrato), which a 512 B loop removes from both candidates alike
        (Violin 2 then scored as close to Strings as to itself)."""
        s = build_melodic(m, cfg1, keys, munt, tables, hold)[0]
        sizes = [z for z in s.raw_ok if z <= min(max_loop, s.max_loop)] if s.steady else []
        return build_melodic({**m, "ntp_loop_bytes": max(sizes)}, cfg1, keys, munt, tables, hold)[0] if sizes else s
    melodic = [dict(m) for m in spec["melodic"]]
    drum = [dict(d) for d in spec["drum"]]
    gone: set[int] = set()
    for name, p in opts.get("melodic", []):
        if p not in held:
            continue
        e = next((m for m in melodic if m["name"] == name), None)
        own = next((m for m in melodic if m["covers"] == [p] and m is not e), None)
        if e is None or own is None or "keys" in e or "keys" in own:
            continue
        w = held[p]
        lo, hi = min(w), max(w)
        s_e = best_loop(e, (min(lo, e["key"]), max(hi, e["key"])))
        s_o = best_loop(own, (min(lo, own["key"]), max(hi, own["key"])))
        keys = docsim2.pick_keys(w)
        a, b = scorer.sample_db(s_e, p, keys), scorer.sample_db(s_o, p, keys)
        keep = _judge_merge(own["name"], name, a, b, limit, force, grants, "melodic", log)
        if keep:
            _absorb(e, own, p, gone)
    # Drums. A key whose Munt render is identical to one already sampled shares that sample (the
    # MT-32's toms come in identical pairs: 41/43, 45/47, 48/50). A key that is the same sound at
    # another pitch merges whatever it costs: the user heard the toms as one sound at three
    # pitches (2026-11-13). Their shared sample is then taken at the key that prices best.
    render = functools.lru_cache(maxsize=None)(lambda k: np.asarray(cached_render(munt, None, k, 0.5)))
    digest = lambda k: hashlib.sha1(render(k).tobytes()).hexdigest()
    kept: dict[str, dict] = {}                     # render digest -> the own drum entry that has it
    pitched: set[int] = set()                      # drum entries given a same-sound merge
    for name, c in opts.get("drum", []):
        if c not in hits:
            continue
        d = next((x for x in drum if x["name"] == name), None)
        own = next((x for x in drum if x["covers"] == [c] and x is not d), None)
        if d is None or own is None:
            continue
        if digest(c) == digest(d["key"]):
            log(f"  merge {own['name']:<16} -> {name:<14} identical render (merged)")
            _absorb(d, own, c, gone)
            continue
        twin = kept.get(digest(c))
        if twin is not None:
            log(f"  merge {own['name']:<16} -> {twin['name']:<14} identical render (merged)")
            _absorb(twin, own, c, gone)
            continue
        same, semis = audio.same_sound(render(d["key"]), render(c), SR)
        if same and cfg.get("merge_same_sound", True):
            log(f"  merge {own['name']:<16} -> {name:<14} the same sound {semis:+.1f} semitones (merged)")
            _absorb(d, own, c, gone)
            pitched.add(id(d))
            continue
        s_d, covers, _ = build_drum({**d, "covers": [d["key"], c]}, cfg, munt, tables)
        s_o, _, _ = build_drum(own, cfg, munt, tables)
        x = render(c)
        ref = audio.onset_cut(x)
        a = docsim2.drum_db(ref, SR, s_d.data, s_d.rate, covers[c][0], s_d.seconds)
        b = docsim2.drum_db(ref, SR, s_o.data, s_o.rate, 0, s_o.seconds)
        keep = _judge_merge(own["name"], name, a, b, limit, force, grants, "drum", log)
        if keep:
            _absorb(d, own, c, gone)
        else:
            kept[digest(c)] = own
    for d in drum:
        if id(d) in pitched:
            d["key"] = _best_drum_key(d, hits, digest, render, cfg, munt, tables, log)
    scorer.cache.save()
    return {**spec, "melodic": [m for m in melodic if id(m) not in gone],
            "drum": [d for d in drum if id(d) not in gone]}


def _best_drum_key(d: dict, hits: dict[int, float], digest, render, cfg: dict, munt: Munt, tables, log) -> int:
    """The key to sample a merged drum at: of its distinct sounds, the one whose sample scores
    best (docsim2, weighted by hits) over every key it covers, each played at its offset. The
    toms were sampled at 45, so 41/43 played 5.5 semitones down from it."""
    covered = [c for c in d["covers"] if c in hits] or [d["key"]]
    cands = list({digest(c): c for c in sorted(d["covers"])}.values())
    best = None
    for k in cands:
        s, covers, _ = build_drum({**d, "key": k}, cfg, munt, tables)
        tot = sum(hits.get(c, 0.0) for c in covered) or 1.0
        score = sum(hits.get(c, 0.0) * docsim2.drum_db(audio.onset_cut(render(c)), SR, s.data, s.rate,
                                                        covers[c][0], s.seconds) for c in covered) / tot
        if best is None or score < best[0]:
            best = (score, k)
    if best[1] != d["key"]:
        log(f"  merge {d['name']:<16} sampled at key {best[1]} (was {d['key']}): {best[0]:+5.1f} dB over its keys")
    return best[1]


def _add_held(w: dict[int, float], n: Note) -> None:
    """Add note `n`'s held seconds to `w`, the seconds held per key."""
    w[n.key] = w.get(n.key, 0.0) + (n.off - n.t)


def _rhythm_hits(songs: list) -> dict[int, float]:
    """How many times the songs hit each rhythm key."""
    hits: dict[int, float] = {}
    for notes, _ in songs:
        for n in notes:
            if n.channel == RHYTHM:
                hits[n.key] = hits.get(n.key, 0.0) + 1
    return hits


def _zone_cost(m: dict, cfg: dict) -> list[int]:
    """DOC blocks one more zone of sound `m` takes: its attack and its loop."""
    return [ntp_block(m.get("ntp_attack_bytes", cfg["attack_bytes"])), ntp_block(cfg["loop_bytes"])]


def _log_pitches(plans: dict, count: dict[str, int], log) -> None:
    """One line per sound: the pitch plan it ended with, `count[name]` zones."""
    for name, (ps, secs, now, _) in plans.items():
        p = ps[count[name] - 1]
        log(f"  pitch {name:<13} {secs:6.1f} s of notes: {now:+5.1f} -> {p.error_db:+5.1f} dB  "
            f"{pitchplan.describe(p)}")


def _merge_word(cheap: bool, forced: bool) -> str:
    return "merged" if cheap else "merged: a loop took its pages" if forced else "own sample"


def _absorb(target: dict, own: dict, covered, gone: set) -> None:
    """Merge: `target`'s sample also covers `covered` (a program or rhythm key), and entry `own`,
    whose sample it replaces, is gone."""
    target["covers"] = [*target["covers"], covered]
    gone.add(id(own))


def _judge_merge(own: str, into: str, merged_db: float, own_db: float, limit: float, force: set,
                 grants: list | None, kind: str, log) -> bool:
    """Whether sound `own` merges into `into`, given the dB each scores (`merged_db` playing its
    notes from `into`'s sample, `own_db` from its own): within `limit`, or forced. Logs the verdict
    and, when the own sample is kept, records what it gains in `grants` (kind: "melodic" or "drum")."""
    cost = merged_db - own_db
    keep = cost <= limit or own in force
    log(f"  merge {own:<16} -> {into:<14} {merged_db:+5.1f} vs own {own_db:+5.1f} dB: "
        f"{cost:+4.1f} ({_merge_word(cost <= limit, own in force)})")
    if not keep and grants is not None:
        grants.append((own, cost, kind))
    return keep


def melodic_entry(spec: dict, prog: int, key: int) -> dict | None:
    """The spec's melodic entry that plays (prog, key), honouring `keys` splits."""
    hits = [m for m in spec["melodic"] if prog in m["covers"]]
    split = [m for m in hits if "keys" in m]
    inside = [m for m in split if m["keys"][0] <= key <= m["keys"][1]]
    if inside:
        return inside[0]
    whole = [m for m in hits if "keys" not in m]
    if whole:
        return whole[0]
    return min(split, key=lambda m: max(m["keys"][0] - key, key - m["keys"][1], 0)) if split else None


def with_attack_bytes(spec: dict, cfg: dict) -> dict:
    """`spec` with the mode's per-sound attack lengths (`ntp_attack_bytes`, by name) applied."""
    over = cfg.get("ntp_attack_bytes", {})
    return {**spec, "melodic": [{**m, "ntp_attack_bytes": over[m["name"]]} if m["name"] in over else m
                                for m in spec["melodic"]]}


def key_weights(w: dict[int, float], cfg: dict) -> dict[int, float]:
    """What each played key counts for in the pitch plan. "weighted" (default): its note
    seconds, so samples gather where notes are held longest (MI153 Pipe Organ: key 52 from a
    sample at 74, two samples 2 semitones apart). "hybrid": a mix, `pitch_key_share` (0.5) of
    an equal share per played key plus the rest by note seconds, so every played key pulls
    on the zones but long notes still pull harder. Unplayed keys never count."""
    if cfg.get("pitch_zones", "weighted") != "hybrid":
        return w
    share, total = cfg.get("pitch_key_share", 0.5), sum(w.values())
    return {k: share / len(w) + (1 - share) * v / total for k, v in w.items()}


class PitchEntry(NamedTuple):
    """A melodic sound's pitch plans: `plans` for 1..pitch_max_zones zones, `seconds` of notes,
    the `error_db` of the configured key at its usual rate, and whether it is a `one_shot`."""
    plans: list
    seconds: float
    error_db: float
    one_shot: bool


class ZoneBuy(NamedTuple):
    """An extra zone the value budget bought: its `value` per page, the `sound`, how many `zones`
    it then has, and the `pages` it took. Field order is the sort order the loop trading relies on."""
    value: float
    sound: str
    zones: int
    pages: int


class SampleSet(NamedTuple):
    """What sample_set builds for a set of songs."""
    samples: list
    programs: dict
    drums: dict


class SongJob(NamedTuple):
    """One song's build, sent to a worker process (_build_song)."""
    song: object
    song_cfg: dict
    spec: dict
    cfg: dict
    shared: SampleSet | None
    last_page: int
    tables: object
    munt: object
    cc7: object
    out_dir: Path
    game: object


def _pitch_plans(spec: dict, usage_notes: list[tuple[int, Note]], cfg: dict, tables, munt: Munt
                 ) -> dict[str, PitchEntry]:
    """Per melodic entry (by name): (plans for 1..pitch_max_zones zones, note seconds, the error
    of the configured key at its usual rate, whether it is planned as a one-shot)."""
    weights: dict[str, dict[int, float]] = {}
    for prog, n in usage_notes:
        m = melodic_entry(spec, prog, n.key)
        if m is not None:
            w = weights.setdefault(m["name"], {})
            _add_held(w, n)
    loop, min_rate = cfg["loop_bytes"], cfg["min_rate"]
    max_rate = cfg.get("pitch_max_rate", cfg["max_rate"])
    hold = spec.get("hold_seconds", 2.0)

    tunings: dict = {}

    def tuned(k: int, r: float, whole: bool) -> tuple | None:
        if (k, r, whole) not in tunings:
            try:
                tunings[k, r, whole] = best_tuning(key_hz(k), tables, r * 0.97, r * 1.03, loop, k, k, k, whole_cycles=whole)
            except ValueError:
                tunings[k, r, whole] = None
        return tunings[k, r, whole]

    def base_note(k: int, r: float, whole: bool) -> int | None:
        t = tuned(k, r, whole)
        return None if t is None else t.base_note

    # The period table's whole-number periods step unevenly where they are small (the top
    # octave: up to 50 cents), so a key far above its sample can't be played in tune: each
    # cent past `pitch_free_cents` costs `pitch_cents_db`, and a key more than `pitch_max_cents`
    # off is a wrong note, short or not: 100 dB, so such a sound gets another zone or a better
    # key (Atlantis 147's Clarinet 1, keys 45-101 from key 76: its top notes 36 cents off)
    free_c, per_c = cfg.get("pitch_free_cents", 15.0), cfg.get("pitch_cents_db", 2.0)
    max_c = cfg.get("pitch_max_cents", 25.0)

    def cents_db(c: float) -> float:
        return per_c * max(0.0, c - free_c) + (100.0 if c > max_c else 0.0)

    out = {}
    for m in spec["melodic"]:
        w = weights.get(m["name"])
        if not w:
            continue

        def render(key: int, prog=m["program"]) -> np.ndarray:
            x = cached_render(munt, prog, key, hold)
            return audio.onset_cut(x)

        pitch: dict[int, float] = {}

        def pitch_hz(key: int, prog=m["program"]) -> float:
            """The pitch the build tunes to: measured on the render (build_melodic), not the key's
            nominal one (ReggaeBass at key 34 is 12 cents flat)."""
            if key not in pitch:
                x = cached_render(munt, prog, key, hold)
                pitch[key] = SR / audio.refine_period(x, audio.onset(x) + int(0.25 * SR), key_hz(key))
            return pitch[key]

        spans: dict = {}

        def span_cost(c, lo: int, hi: int, whole: bool = True, w=None) -> float:
            """The tuning's cost over keys lo..hi, as the build tunes the zone: over all of them
            (best_tuning's RMS), from the measured pitch, within 3 % of the planned rate. Tuned at
            its own key alone, the plan saw MI2 222's ReggaeBass (keys 26-67 from key 34) at most
            21 cents off; built, keys 66-67 were 29-33 cents off (2026-11-17)."""
            tag = (c.key, c.rate, lo, hi, whole)
            if tag not in spans:
                try:
                    _, _, rate, n0, ft = best_tuning(pitch_hz(c.key), tables, c.rate * 0.97, c.rate * 1.03, loop,
                                                     c.key, min(lo, c.key), max(hi, c.key), whole_cycles=whole)
                except ValueError:
                    spans[tag] = np.inf
                    return np.inf
                cost = 0.0
                for n, wt in w.items():
                    if lo <= n <= hi:
                        cents = abs(1200 * math.log2(PAL / tables[ft][n0 + n - c.key] / rate) - 100 * (n - c.key))
                        cost += wt * cents_db(cents)
                spans[tag] = cost
            return spans[tag]

        def shot_rate(key: int, m=m) -> float | None:
            """The rate this sound would be a one-shot at, sampled at `key` (build_melodic's
            rule: decaying, and the whole sound to the 8-bit floor fits in one block no larger
            than attack + loop), else None."""
            if not cfg.get("one_shots", True):
                return None
            x = cached_render(munt, m["program"], key, hold)
            a = audio.onset(x)
            off = a + int(hold * SR)
            if is_steady(audio.rms_envelope(x), a, off, cfg.get("sustain_s", 0.4)):
                return None
            pages = (ntp_block(m.get("ntp_attack_bytes", cfg["attack_bytes"])) + ntp_block(loop)) // 256
            block = 1 << int(math.log2(pages * 256))
            r = min(max_rate, (block - 8) / max(floor_time(x, a, off, cfg.get("one_shot_floor_lsb", 1.5)), 1e-6))
            return r if r >= min_rate else None

        def rates(k: int, shots: bool) -> list[float]:
            if shots:                                    # one-shot: only where it stays one
                r = shot_rate(k)
                return [r] if r else []
            return pitchplan.loop_rates(k, loop, min_rate, max_rate)
        # A one-shot frees an oscillator per note (polyphony, which this measure doesn't see):
        # a sound that is one at its configured key stays one.
        shots = shot_rate(m["key"]) is not None
        if cfg.get("pitch_measure", "docsim") == "docsim2":           # the whole note, as the ear hears it
            err = docsim2.NoteError(doc_key(munt, m["program"]), render, SR, munt.cache.parent / "docsim2.json",
                                    mod_weight=cfg.get("docsim2_mod_weight", 1.0),
                                    live_weight=cfg.get("docsim2_live_weight", 0.0))
        else:
            err = NoteError(doc_key(munt, m["program"]), render, munt.cache.parent / "docsim.json")
        cands = pitchplan.candidates(min(w), max(w), lambda k: rates(k, shots),
                                     lambda k, r: base_note(k, r, whole=not shots))
        now_rates = [shot_rate(m["key"])] if shots else pitchplan.loop_rates(m["key"], loop, min_rate, cfg["max_rate"])
        # only rates from which the period table reaches every played key, as the candidates'
        # (MI2 177's ReggaeBass kept key 38 at 18795 Hz for keys 29-72: key 72 is past the
        # table there, so the build tuned it a note lower, every note 30 cents flat)
        now_rates = [r for r in now_rates if r and any(
            c.key == m["key"] and c.lo_ok <= min(w) and c.hi_ok >= max(w)
            for c in pitchplan.candidates(m["key"], m["key"], lambda k, r=r: [r],
                                          lambda k, r: base_note(k, r, whole=not shots)))]
        wp = key_weights(w, cfg)
        tune = functools.partial(span_cost, whole=not shots, w=wp)
        plans = pitchplan.plan(wp, cands, err, cfg.get("pitch_max_zones", 1), span_cost=tune)
        now = ((sum(wt * err(m["key"], now_rates[0], k) for k, wt in wp.items())
                + tune(pitchplan.Candidate(m["key"], now_rates[0], 0, 127), min(wp), max(wp))) / sum(wp.values())
               if now_rates else float("nan"))
        err.save()
        # the measure sees the first 0.6 s, not the loop the new key and rate get: move only
        # for a real gain (Panpipes in MI154: key 72 -> 74 for 0.0 dB, its raw loop 16384 ->
        # 8192 B and rougher)
        if plans and now_rates and now - plans[0].error_db < cfg.get("pitch_move_gain_db", 0.5):
            plans[0] = pitchplan.Plan((pitchplan.Zone(min(w), max(w), m["key"], now_rates[0], now),), now)
        if plans:
            out[m["name"]] = PitchEntry(plans, sum(w.values()), now, shots)
    return out


def _zone_entries(m: dict, p: pitchplan.Plan, shot: bool) -> list[dict]:
    """The spec entries that play entry m's keys under plan p: one per zone, each sampled at
    its key and rate (a one-shot's rate goes to one_shot_tuning: `ntp_shot_rate`). Several
    zones become a key split (`keys`, like ntp.toml's)."""
    rate = "ntp_shot_rate" if shot else "ntp_rate"
    if p.count == 1:
        z = p.zones[0]
        return [{**m, "key": z.key, rate: z.rate}]
    lo, hi = m.get("keys", (0, 127))
    return [{**m, "name": f"{m['name']} {z.key}", "slot": f"{m['slot']}/{z.key}", "key": z.key, rate: z.rate,
             "keys": list(r), "zone_keys": (z.lo, z.hi)}
            for z, r in zip(p.zones, pitchplan.zone_ranges(p.zones, lo, hi))]


def _extra_zones(plans: dict, samples: list[ModSample], spec: dict, cfg: dict, last_page: int) -> dict[str, int]:
    """Zones per entry name: 1, plus extra zones while each still gains `pitch_zone_gain_db` on
    its sound's mean error and fits (DOC pages up to last_page, the MOD's sample slots), the
    largest gain first. Each extra zone costs an attack + short loop."""
    count = {name: 1 for name in plans}
    blocks = [b for s in samples for b in s.ntp_blocks()]
    slots = MAX_SAMPLES - len(samples)
    entry = {m["name"]: m for m in spec["melodic"]}
    min_gain = cfg.get("pitch_zone_gain_db", 1.0)
    while slots > 0:
        best = None
        for name, (ps, *_) in plans.items():
            z = count[name]
            if z < len(ps):
                g = pitchplan.gain_db(ps[z - 1], ps[z])
                if g >= min_gain and (best is None or g > best[0]):
                    best = (g, name)
        if best is None:
            break
        name = best[1]
        m = entry[name]
        extra = _zone_cost(m, cfg)
        if not docram.fits(blocks + extra, last_page):
            plans = {k: v for k, v in plans.items() if k != name}     # no room for this one: try the others
            continue
        blocks += extra
        slots -= 1
        count[name] += 1
    return count


class Alone:
    """How exposed each song's parts are. While k other channels sound (rhythm included; a
    part's own chord doesn't count), a note's time counts 1 + weight / (1 + k): fully alone
    it counts 1 + weight, under one other part half the extra, and so on. A part heard with
    little else in the mix (MI160's opening organ, over one held bass note; MI153's drone) is
    heard closely, so its nuance counts for more than its note time (the user, 2026-11-13).
    `exposure(n, a, b)` weighs n's window [n.t + a, min(n.off, n.t + b)]."""

    def __init__(self, songs, weight: float = 0.0):
        self.weight = weight
        self._steps: dict[int, tuple[np.ndarray, np.ndarray]] = {}    # by id(note): other parts sounding
        if not weight:
            return
        for notes, _ in songs:
            per: dict[int, list[tuple[float, float]]] = {}
            for n in notes:
                if n.off > n.t:                         # a zero-length note sounds for no time
                    per.setdefault(n.channel, []).append((n.t, n.off))
            unions = {c: _union(ivs) for c, ivs in per.items()}
            steps = {}
            for c in per:
                ev = sorted([(x, 1) for d, u in unions.items() if d != c for x, _ in u] +
                            [(y, -1) for d, u in unions.items() if d != c for _, y in u])
                t = np.array([0.0] + [x for x, _ in ev])
                k = np.concatenate([[0], np.cumsum([dk for _, dk in ev])])
                steps[c] = (t, k)
            for n in notes:
                self._steps[id(n)] = steps.get(n.channel, (np.array([0.0]), np.array([0])))

    def exposure(self, n: Note, a: float = 0.0, b: float = float("inf")) -> float:
        lo, hi = n.t + a, min(n.off, n.t + b)
        if hi <= lo:
            return 0.0
        if not self.weight:
            return hi - lo
        t, k = self._steps[id(n)]
        i0 = max(int(np.searchsorted(t, lo, side="right")) - 1, 0)
        i1 = int(np.searchsorted(t, hi, side="left"))
        edges = np.concatenate([[lo], np.clip(t[i0 + 1:i1], lo, hi), [hi]])
        return float(np.sum(np.diff(edges) * (1 + self.weight / (1 + np.maximum(k[i0:i1], 0)))))


def _union(ivs) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for x, y in sorted(ivs):
        if out and x <= out[-1][1]:
            out[-1][1] = max(out[-1][1], y)
        else:
            out.append([x, y])
    return [(x, y) for x, y in out]


def _loop_from(s: ModSample, key: int) -> float:
    """Seconds into a note of `key` before sample `s` reaches its loop (0: loops from the start)."""
    if not s.loop_start or not s.rate:
        return 0.0
    return s.loop_start / (s.rate * 2 ** ((key - s.key0) / 12))


def _budget(plans, samples, song_spec, unplanned, songs, usage_notes, cfg, last_page, tables, munt, log,
            alone: Alone) -> tuple[dict[str, int], dict[str, int], dict]:
    """Exposures and drum steps for _value_budget, which it runs; logs its choices. Returns
    (zones per sound, drum bytes, what the loop budget needs to trade pages with it: the
    exposures, their total, and the drum upgrades taken)."""
    limit = cfg.get("exposure_cap_s", 0.6)       # each note counted up to the window the measure sees
    cap = lambda d: min(d, limit)
    exposure: dict[str, float] = {}
    for prog, n in usage_notes:
        m = melodic_entry(unplanned, prog, n.key)
        if m is not None:
            exposure[m["name"]] = exposure.get(m["name"], 0.0) + alone.exposure(n, 0.0, limit)
    hits = _rhythm_hits(songs)
    steps = {}
    for d in song_spec["drum"]:
        st = drum_steps(d, cfg, munt, tables, hits)
        steps[d["name"]] = st
        exposure[d["name"]] = sum(hits.get(c, 0.0) for c in d["covers"]) * cap(st[0].seconds)
    # sounds by their own names (unplanned): a sound too wide for one sample starts zoned already
    taken: list = []
    zones: list = []
    count, drum_bytes, lines = _value_budget(plans, samples, unplanned, cfg, last_page, exposure, steps, taken,
                                             zones)
    for line in lines:
        log(line)
    return count, drum_bytes, {"exposure": exposure, "total": sum(exposure.values()) or 1.0, "steps": steps,
                               "taken": taken, "zones": zones, "cap": limit, "alone": alone}


def _value_budget(plans: dict, samples: list[ModSample], spec: dict, cfg: dict, last_page: int,
                  exposure: dict[str, float], steps: dict[str, list[DrumStep]],
                  taken: list | None = None, zones: list | None = None
                  ) -> tuple[dict[str, int], dict[str, int], list[str]]:
    """sample_budget = "value": extra key zones and bigger drum blocks compete for the same DOC
    pages (and zones for MOD slots), the best value per page first, while it is at least
    `upgrade_min_db_per_page`. Value = dB gained (the sound's mean docsim error) x the sound's
    share of the set's exposure (each note counted up to 0.6 s: the window both measures see).
    A drum may jump straight to any larger block (Tom gains 0.2 dB at 16 pages, 3.8 more at
    32). What stays free goes to loop growth. `taken` and `zones` collect the drum and zone
    upgrades bought, for a loop to take back (_valued_loops, loops_take_zones). Returns (zones
    per planned sound, drum bytes per drum, log lines)."""
    count = {name: 1 for name in plans}
    level = {name: 0 for name in steps}
    entry = {m["name"]: m for m in spec["melodic"]}
    blocks = [b for s in samples if s.kind != "drum" for b in s.ntp_blocks()]
    drum_blocks = {name: st[0].size for name, st in steps.items()}
    slots = MAX_SAMPLES - len(samples)
    total = sum(exposure.values()) or 1.0
    floor = cfg.get("upgrade_min_db_per_page", 0.01)
    drum_w = cfg.get("drum_value_weight", 1.0)      # a drum's dB against a melodic sound's (masked in the mix)
    # an extra zone's dB against a loop's: the user found MI163/MI167's moved zones "about the same"
    # and wanted MI160's organ loop over zones (2026-11-13)
    zone_w = cfg.get("zone_value_weight", 1.0)
    lines = []

    def fits(extra: list[int], drums: dict[str, int]) -> bool:
        return docram.fits(blocks + extra + list(drums.values()), last_page)
    banned: set = set()
    while True:
        opts = []
        for name, (ps, *_) in plans.items():
            z = count[name]
            if z < len(ps) and slots > 0 and ("zone", name) not in banned:
                g = pitchplan.gain_db(ps[z - 1], ps[z])
                pages = sum(_zone_cost(entry[name], cfg)) // 256
                opts.append((zone_w * g * exposure.get(name, 0.0) / total / pages, "zone", name, z + 1, g, pages))
        for name, st in steps.items():
            i = level[name]
            for j in range(i + 1, len(st)):
                if ("drum", name, j) in banned:
                    continue
                g, pages = st[i].err_db - st[j].err_db, (st[j].size - st[i].size) // 256
                opts.append((drum_w * g * exposure.get(name, 0.0) / total / pages, "drum", name, j, g, pages))
        opts = [o for o in opts if o[0] >= floor]
        if not opts:
            break
        v, kind, name, to, g, pages = max(opts)
        if kind == "zone":
            extra = _zone_cost(entry[name], cfg)
            if not fits(extra, drum_blocks):
                banned.add(("zone", name))
                continue
            blocks += extra
            slots -= 1
            count[name] = to
            if zones is not None:                       # (value per page, sound, its zones now, pages)
                zones.append(ZoneBuy(v, name, to, pages))
            lines.append(f"  budget zone {name:<13} -> {to} zones: {g:+.1f} dB, {pages} pages ({v:.3f}/page)")
        else:
            trial = {**drum_blocks, name: steps[name][to].size}
            if not fits([], trial):
                banned.add(("drum", name, to))
                continue
            st = steps[name]
            lines.append(f"  budget drum {name:<13} {st[level[name]].size // 256:3d} -> {st[to].size // 256:3d} pages: "
                         f"{st[level[name]].err_db:+.1f} -> {st[to].err_db:+.1f} dB ({v:.3f}/page)")
            if taken is not None:                       # (drum, from level, to level, value per page)
                taken.append((name, level[name], to, v))
            drum_blocks, level[name] = trial, to
    return count, drum_blocks, lines


def docsim2_scorer(munt: Munt, cfg: dict, seconds: float = 3.0) -> docsim2.Scorer:
    """Scores built samples against Munt's notes held `seconds`, cached in
    build/cache/docsim2.json (keyed by what is played, like docsim.json)."""
    def render(prog, key):
        x = cached_render(munt, prog, key, seconds, velocity=ref_velocity(prog))
        return audio.onset_cut(x)
    return docsim2.Scorer(render, SR, seconds, munt.cache.parent / "docsim2.json", name=lambda p: doc_key(munt, p, ref=True),
                          mod_weight=cfg.get("docsim2_mod_weight", 1.0),
                          live_weight=cfg.get("docsim2_live_weight", 0.0),
                          vib_weight=cfg.get("docsim2_vib_weight", 0.0),
                          fine_weight=cfg.get("docsim2_fine_weight", 0.0))


def _loop_score(samples: list[ModSample], melodic: list[dict], ranges: dict, weights: dict[int, dict[int, float]],
                cfg: dict, munt: Munt, tables, hold: float, scorer: docsim2.Scorer) -> Callable[[int, int], float]:
    """score(i, z): docsim2 dB of melodic sample i built with a z-byte raw loop, as it would
    ship, on up to 5 of its keys (weights: key -> held note-seconds)."""
    built: dict[tuple[int, int], ModSample] = {}

    def score(i: int, z: int) -> float:
        m = melodic[i]
        if (i, z) not in built:
            built[(i, z)] = samples[i] if z == samples[i].loop_len else build_melodic(
                {**m, "ntp_shot_bytes": z & ~SHOT} if z & SHOT else {**m, "ntp_loop_bytes": z}, {**cfg, "one_shots": False},
                ranges.get(m["slot"], (m["key"], m["key"])), munt, tables, hold)[0]
        return scorer.sample_db(built[(i, z)], m["program"], docsim2.pick_keys(weights.get(i, {m["key"]: 1.0})))
    return score


def _valued_loops(samples: list[ModSample], song_spec: dict, ranges: dict, usage: dict[int, float],
                  usage_notes: list[tuple[int, Note]], programs: dict, cfg: dict, last_page: int, tables, munt: Munt,
                  log, trade: dict | None = None, songs=(), blocked: list | None = None,
                  blocked_sets: list | None = None, sets_bought: list | None = None
                  ) -> tuple[dict[int, int], dict[str, int]]:
    """Loop sizes by measured value (ntpsamples.plan_loops_valued): every raw size a steady
    sound allows is built as it would ship and scored with docsim2 against Munt, on up to 5
    of its keys (weighted by held note-seconds). With `trade` (the value budget's exposures and
    drum upgrades, on docsim2's scale too: pitch_measure = "docsim2"), a loop is valued like a
    zone or drum (dB x share of the set's exposure, per page) and may take back drum upgrades
    worth less per page. `blocked_sets` and `sets_bought` (sets_take_zones) collect the movement
    sets that didn't fit, as (value per page, sample names, pages), and those bought, as (worth,
    sample names). Returns (loop sizes, drum bytes after any take-back, by name)."""
    hold = song_spec.get("hold_seconds", 2.0)
    melodic = song_spec["melodic"]                  # build_samples puts melodic samples first, in order
    weights: dict[int, dict[int, float]] = {}
    exposure: dict[int, float] = {}
    # Long sustains count in full for a loop (`loop_exposure_cap_s`), past the window the
    # measure hears: a pitch error is heard at once, but a short loop's sameness grows the
    # longer a note is held (the user, 2026-11-13: MI153's drone, MI160's opening organ).
    limit = cfg.get("loop_exposure_cap_s", trade["cap"] if trade else float("inf"))
    alone = (trade or {}).get("alone") or Alone(songs, cfg.get("alone_weight", 0.0))
    after = cfg.get("loop_time_after_attack", False)      # a note that ends in the attack never hears the loop
    short: dict[int, list[int]] = {}
    for prog, n in usage_notes:
        si = sample_for(programs, prog, n.key)
        if si is not None:
            w = weights.setdefault(si, {})
            _add_held(w, n)
            a = _loop_from(samples[si], n.key) if after else 0.0
            exposure[si] = exposure.get(si, 0.0) + alone.exposure(n, a, limit)
            c = short.setdefault(si, [0, 0])
            c[0] += n.off - n.t <= _loop_from(samples[si], n.key)
            c[1] += 1
    for si, (k, tot) in sorted(short.items()):
        s = samples[si]
        if s.kind == "melodic" and s.steady and k:
            log(f"  loop notes {s.name:<16} {k} of {tot} end before the loop ({_loop_from(s, s.key0) * 1000:.0f} ms at its key)")
    scorer = docsim2_scorer(munt, cfg)
    score = _loop_score(samples, melodic, ranges, weights, cfg, munt, tables, hold, scorer)

    revertible = []
    if trade:
        index = {s.name: i for i, s in enumerate(samples) if s.kind == "drum"}
        for name, frm, to, v in trade["taken"]:
            if name in index:
                st = trade["steps"][name]
                revertible.append((v, index[name], st[frm].size, st[to].size, name))
    stuck: list = []
    b_sets: list = []
    bought: list = []
    sizes, lines, reverted = plan_loops_valued(
        samples, exposure if (trade or after or alone.weight) else usage, last_page, cfg.get("max_loop_bytes", 16384), score,
        cfg.get("loop_min_db_per_page", 0.0), total=trade["total"] if trade else None, revertible=revertible,
        blocked=stuck,
        sound={i: melodic[i]["program"] for i, s in enumerate(samples)
               if s.kind == "melodic" and i < len(melodic)} if cfg.get("sync_loops") else None,
        singles_give_way=bool(cfg.get("long_shots")), blocked_sets=b_sets, sets_bought=bought)
    scorer.cache.save()
    for line in lines:
        log(line)
    if blocked is not None:                         # (value per page, sample name, size, pages)
        blocked += [(v, samples[i].name, z, pages) for v, i, z, pages in stuck]
    if blocked_sets is not None:
        blocked_sets += [(v, tuple(samples[i].name for i, _ in items), pages) for v, items, pages in b_sets]
    if sets_bought is not None:
        sets_bought += [(w, tuple(samples[i].name for i in idx)) for w, idx in bought]
    return sizes, {samples[i].name: b for i, b in reverted.items()}


def inharmonic_warnings(samples: list[ModSample], programs: dict, usage_notes: list[tuple[int, Note]], munt: Munt,
                        hold: float, limit_db: float = 6.0) -> list[str]:
    """Build check (log only): for each steady looped sample, its lowest and highest played
    keys through the DOC model against Munt's notes; a key whose inharmonic energy (between
    the harmonics: images, carried beating) is more than `limit_db` above Munt's is reported."""
    keys: dict[int, tuple[int, set[int]]] = {}
    for prog, n in usage_notes:
        si = sample_for(programs, prog, n.key)
        if si is not None:
            keys.setdefault(si, (prog, set()))[1].add(n.key)
    out = []
    for si, (prog, ks) in sorted(keys.items()):
        s = samples[si]
        if s.kind != "melodic" or not s.loop_len or not s.steady:
            continue
        for k in sorted({min(ks), max(ks)}):
            x = cached_render(munt, prog, k, hold)
            ref = audio.onset_cut(x)
            got = docsim2.play_sample(s, k - s.key0, hold)
            excess = docsim2.inharmonic_db(got, docram.DOC_RATE, key_hz(k)) - docsim2.inharmonic_db(ref, SR, key_hz(k))
            if excess > limit_db:
                out.append(f"  inharmonic {s.name:<16} key {k:3d}: {excess:+5.1f} dB over Munt "
                           f"({k - s.key0:+d} semitones from its key, {s.rate:.0f} Hz)")
    return out


def drop_least_used(spec: dict, songs: list[tuple[list[Note], dict]], room: int, log=lambda *a: None) -> dict:
    """`spec` with its least-played sounds (fewest notes; ties: the later entry) left out until
    at most `room` remain: a MOD holds 31 samples, one of them the rest. Their notes go
    unplayed (MI2's sound 222 plays 37 sounds). Returns `spec` itself when everything fits."""
    entries = [("melodic", m) for m in spec["melodic"]] + [("drum", d) for d in spec["drum"]]
    if len(entries) <= room:
        return spec
    count = {id(e): 0 for _, e in entries}
    for notes, chan_prog in songs:
        for n in notes:
            if n.channel == RHYTHM:
                e = next((d for d in spec["drum"] if n.key in d["covers"]), None)
            else:
                e = melodic_entry(spec, program_of(n, chan_prog), n.key)
            if e is not None and id(e) in count:
                count[id(e)] += 1
    order = sorted(range(len(entries)), key=lambda i: (count[id(entries[i][1])], -i))
    gone = {id(entries[i][1]) for i in order[:len(entries) - room]}
    for i in order[:len(entries) - room]:
        log(f"  dropped {entries[i][1]['name']} ({count[id(entries[i][1])]} notes): "
            f"{len(entries)} sounds, room for {room}")
    return {**spec, "melodic": [m for m in spec["melodic"] if id(m) not in gone],
            "drum": [d for d in spec["drum"] if id(d) not in gone]}


def sample_set(spec: dict, cfg: dict, songs: list[tuple[list[Note], dict]], last_page: int, tables,
               munt: Munt, log=lambda *a: None, _force: frozenset = frozenset()) -> SampleSet:
    """(samples, programs, drums) for the sounds these songs play, with loop sizes planned into
    the DOC RAM they leave free (pages up to `last_page`). One song: a per-song set; all songs:
    the shared set. With `pitch_plan`, each sound's sampled key(s), zones and rate are chosen
    from the notes the songs play (pitchplan; extra zones before loop growth)."""
    whole, out = spec, log
    held_lines: list[str] = []
    log = held_lines.append                        # flushed at the end, or dropped for a re-merged rebuild
    grants: list = []
    if spec.get("_merge_options"):                 # merges = "priced": decided per song
        opts = spec["_merge_options"]
        spec = _priced_merges({k: v for k, v in spec.items() if k != "_merge_options"}, opts, songs, cfg, tables,
                              munt, log, _force, grants)
    used, ranges, keys = {}, {}, set()
    usage_notes = []
    for notes, chan_prog in songs:
        for n in notes:
            if n.channel == RHYTHM:
                keys.add(n.key)
                continue
            m = melodic_entry(spec, program_of(n, chan_prog), n.key)
            if m is None:
                continue
            used[m["slot"]] = m
            lo, hi = ranges.get(m["slot"], (n.key, n.key))
            ranges[m["slot"]] = (min(lo, n.key), max(hi, n.key))
            usage_notes.append((program_of(n, chan_prog), n))
    song_spec = {**spec, "melodic": [m for m in spec["melodic"] if m["slot"] in used],
                 "drum": [d for d in spec["drum"] if keys & set(d["covers"])]}
    note_ranges = ranges

    def ranges_of(sp: dict) -> dict:
        """Each slot's keys in this spec: the notes' range, a planned zone's own keys. Taken from
        the spec, not kept: a re-plan that is turned down (sets_take_zones, loops_take_zones)
        must not leave its zones' keys behind for the final build."""
        return {**note_ranges, **{m["slot"]: m["zone_keys"] for m in sp["melodic"] if "zone_keys" in m}}
    build = lambda sp, c=cfg: build_samples(sp, c, ranges_of(sp), munt, tables, log=lambda *a: None)
    every = song_spec
    all_plans = _pitch_plans(song_spec, usage_notes, cfg, tables, munt) if cfg.get("pitch_plan") else {}

    def planned(count: dict[str, int]) -> dict:
        """song_spec with each planned sound replaced by its zones under its count-zone plan."""
        melodic = []
        for m in unplanned["melodic"]:
            if m["name"] not in plans:
                melodic.append(m)
                continue
            ps, _, _, shot = plans[m["name"]]
            melodic += _zone_entries(m, ps[count[m["name"]] - 1], shot)   # each tuned for its zone_keys
        return {**unplanned, "melodic": melodic}

    # Loops are planned with every melodic sound looped; one-shots are decided afterwards, so a
    # one-shot never takes more than its attack + loop and what it saves stays free (reserve)
    # instead of growing some other loop into a short raw loop.
    # Too many sounds for the MOD's 31 samples (one is the rest) or for DOC RAM at their
    # smallest: the least-played are dropped, one more each time the set still doesn't fit.
    room = MAX_SAMPLES - bool(cfg.get("halt_released_loops", True))
    while True:
        dropped: list[str] = []
        unplanned = drop_least_used(every, songs, room, dropped.append)
        names = {m["name"] for m in unplanned["melodic"]}
        plans = {k: v for k, v in all_plans.items() if k in names}
        song_spec = planned({name: 1 for name in plans}) if plans else unplanned
        samples, programs, drums = build(song_spec, {**cfg, "one_shots": False})
        try:
            check_fit(samples, cfg, last_page, log)
            break
        except ValueError:
            room = len(unplanned["melodic"]) + len(unplanned["drum"]) - 1
            if room < 1:
                raise
    for line in dropped:
        log(line)
    budget_info = None
    if cfg.get("sample_budget", "zones") == "value":
        count, drum_bytes, budget_info = _budget(plans, samples, song_spec, unplanned, songs, usage_notes, cfg,
                                                 last_page, tables, munt, log, Alone(songs, cfg.get("alone_weight", 0.0)))
        song_spec = {**planned(count), "drum": [{**d, "ntp_bytes": drum_bytes[d["name"]]} if d["name"] in drum_bytes
                                                else d for d in song_spec["drum"]]}
        _log_pitches(plans, count, log)
        samples, programs, drums = build(song_spec, {**cfg, "one_shots": False})
    elif plans:
        count = _extra_zones(plans, samples, unplanned, cfg, last_page)   # by name: see _budget
        _log_pitches(plans, count, log)
        if any(c > 1 for c in count.values()):
            song_spec = planned(count)
            samples, programs, drums = build(song_spec, {**cfg, "one_shots": False})
    def held(programs) -> dict[int, float]:
        usage: dict[int, float] = {}
        for prog, n in usage_notes:
            si = sample_for(programs, prog, n.key)
            if si is not None:
                usage[si] = usage.get(si, 0.0) + (n.off - n.t)
        return usage
    usage = held(programs)
    if cfg.get("loop_budget", "docsim2") != "docsim2":
        raise SystemExit(f"loop_budget = {cfg['loop_budget']!r}: the usage-per-byte loop planner was removed "
                         "(2026-11-18); loops are always priced by docsim2, so drop the setting")
    trade = budget_info if cfg.get("pitch_measure", "docsim") == "docsim2" else None   # one scale only
    tried: set[str] = set()                     # sounds that tried giving up a zone for their movement
    for _ in range(8 if cfg.get("sets_take_zones") else 4):
        lines: list[str] = []
        blocked: list = []
        b_sets: list = []
        now_bought: list = []
        sizes, reverted = _valued_loops(samples, song_spec, ranges_of(song_spec), usage, usage_notes, programs, cfg, last_page,
                                        tables, munt, lines.append, trade, songs=songs, blocked=blocked,
                                        blocked_sets=b_sets, sets_bought=now_bought)
        have = {_sound_of(names[0], plans) for _, names in now_bought}     # sounds whose movement is in
        owns = _own_sample_values(grants, trade, samples, cfg) if trade else []
        back = _zones_for_loop(blocked, trade, count, plans, owns) if trade and cfg.get("loops_take_zones") else None
        if back is None and trade and cfg.get("sets_take_zones") and b_sets:
            # a sound whose movement set didn't fit may give up its own last zone for it
            # (a whistle with vibrato in 2 zones against a plain one in 3): re-planned
            # with one zone fewer, kept if the set is then bought and worth more than the zone
            took = None
            for own, worth in _set_candidates(b_sets, plans, count, tried):
                tried.add(own)
                # the cheapest zones per page first (each sound's last zone; the set's own
                # sound's too), while what they are worth in all stays below the set's worth
                gave, lost, gone = dict(count), 0.0, []
                while True:
                    pool = [z for z in trade["zones"] if gave.get(z.sound) == z.zones and z.zones > 1]
                    nxt = min(pool, default=None)
                    if nxt is None or lost + nxt.value * nxt.pages >= worth:
                        lines.append(f"  loop set {own:<16} keeps its zones: "
                                     + ("no zone left to take back" if nxt is None else
                                        f"the zones it would take ({lost + nxt.value * nxt.pages:.2f}) are worth more "
                                        f"than its set ({worth:.2f})") + (f", after {', '.join(gone)}" if gone else ""))
                        break
                    gave[nxt.sound] = nxt.zones - 1
                    lost += nxt.value * nxt.pages
                    gone.append(f"{nxt.sound} {nxt.zones} -> {nxt.zones - 1}")
                    trial_spec = {**planned(gave), "drum": song_spec["drum"]}
                    t_samples, t_programs, t_drums = build(trial_spec, {**cfg, "one_shots": False})
                    t_bought: list = []
                    _valued_loops(t_samples, trial_spec, ranges_of(trial_spec), held(t_programs), usage_notes, t_programs, cfg,
                                  last_page, tables, munt, lambda *a: None, trade, songs=songs, sets_bought=t_bought)
                    got = max((w for w, names in t_bought if _sound_of(names[0], plans) == own), default=0.0)
                    kept = {_sound_of(names[0], plans) for _, names in t_bought}
                    # and every sound that had its movement keeps it (MI165: Trombone 1's set
                    # then pushed Syn Brass4's out, so Shakuhachi's zone went for nothing)
                    if got > lost and have <= kept:
                        log(f"  loop set {own:<16} takes back zones {', '.join(gone)} ({lost:.2f} in all) "
                            f"for its movement (set worth {got:.2f})")
                        took = gave, trial_spec, t_samples, t_programs, t_drums
                        break
                if took is not None:
                    break
            if took is not None:
                gave, song_spec, samples, programs, drums = took
                count = gave
                trade["zones"] = [z for z in trade["zones"] if z.zones <= count[z.sound]]
                usage = held(programs)
                for line in lines:
                    if "keeps its zones" in line:
                        log(line)
                continue
        if back is None:
            if blocked:
                v, name, z, pages = max(blocked)
                lines.append(f"  loop blocked {name:<16} {size_label(z):>5} B, {pages} pages ({v:.4f}/page): no cheaper "
                             f"upgrades free its pages")
            break
        want, gave, log_back, remerge = back
        if remerge:                                 # own samples go back to their merge: build again from the top
            again: list[str] = []
            res = sample_set(whole, cfg, songs, last_page, tables, munt, again.append, _force | remerge)
            own = _sound_of(want[1], plans)
            if any(sm.loop_len >= want[2] for sm in res.samples if _is_sound(sm.name, own)):
                for line in log_back + again:
                    out(line)
                return res
            lines.append(f"  loop {want[1]} {want[2]} B would need own samples merged, but still wouldn't fit")
            break
        trial_spec = {**planned(gave), "drum": song_spec["drum"]}
        t_samples, t_programs, t_drums = build(trial_spec, {**cfg, "one_shots": False})
        t_lines: list[str] = []
        t_sizes, t_rev = _valued_loops(t_samples, trial_spec, ranges_of(trial_spec), held(t_programs), usage_notes, t_programs,
                                       cfg, last_page, tables, munt, t_lines.append, trade, songs=songs)
        got = {t_samples[i].name: z for i, z in t_sizes.items()}
        if got.get(want[1], 0) < want[2]:           # the loop still didn't get its pages: keep the zones
            lines.append(f"  loop {want[1]} {want[2]} B would need zones back, but still wouldn't fit")
            break
        for line in log_back:
            log(line)
        changed = {name for name in gave if gave[name] != count[name]}
        count = gave
        trade["zones"] = [z for z in trade["zones"] if z.zones <= count[z.sound]]
        song_spec, samples, programs, drums = trial_spec, t_samples, t_programs, t_drums
        usage = held(programs)
        for name in sorted(changed):
            p = plans[name][0][count[name] - 1]
            log(f"  pitch {name:<13} now {count[name]} zones: {p.error_db:+5.1f} dB  {pitchplan.describe(p)}")
    for line in lines:
        log(line)
    if reverted:
        song_spec = {**song_spec, "drum": [{**d, "ntp_bytes": reverted[d["name"]]} if d["name"] in reverted else d
                                           for d in song_spec["drum"]]}
    if cfg.get("one_shots", True) or any(sizes[i] != samples[i].loop_len for i in sizes):
        by_name = {samples[i].name: sz for i, sz in sizes.items()}
        song_spec = {**song_spec, "melodic": [_planned_size(m, by_name.get(m["name"], cfg["loop_bytes"]))
                                              for m in song_spec["melodic"]]}
        samples, programs, drums = build(song_spec)
    if cfg.get("inharmonic_check", True):
        for line in inharmonic_warnings(samples, programs, usage_notes, munt, song_spec.get("hold_seconds", 2.0),
                                        cfg.get("inharmonic_limit_db", 6.0)):
            log(line)
    for line in held_lines:
        out(line)
    return SampleSet(samples, programs, drums)


def _planned_size(m: dict, z: int) -> dict:
    """A melodic spec with its planned loop size, or its long one-shot (SHOT | block bytes)."""
    return {**m, "ntp_shot_bytes": z & ~SHOT} if z & SHOT else {**m, "ntp_loop_bytes": z}


def _set_candidates(b_sets: list, plans: dict, count: dict[str, int], tried: set[str]
                    ) -> list[tuple[str, float]]:
    """Sounds whose movement set didn't fit and that have a zone to give up (more than one,
    not tried yet): (sound, the set's worth: value x pages, its best try), the most worth first."""
    best: dict[str, float] = {}
    for v, names, pages in b_sets:
        own = _sound_of(names[0], plans)
        if own in plans and count.get(own, 1) > 1 and own not in tried:
            best[own] = max(best.get(own, 0.0), v * pages)
    return sorted(best.items(), key=lambda kv: -kv[1])


def _is_sound(sample: str, sound: str) -> bool:
    """Whether sample `sample` is `sound`'s: its sample or one of its zones ("<sound> <key>")."""
    return sample == sound or sample.startswith(sound + " ")


def _sound_of(sample: str, plans: dict) -> str:
    """The sound a sample belongs to: a zone is named "<sound> <key>"."""
    return max((p for p in plans if _is_sound(sample, p)), key=len, default=sample)


def _own_sample_values(grants: list, trade: dict, samples: list[ModSample], cfg: dict
                       ) -> list[tuple[float, str, int]]:
    """Own samples merge pricing kept (`merges = "priced"`), priced like upgrades: (value per
    page, name, pages). The value is the dB its notes gain over the merged sample, x its share
    of the set's exposure (drums x drum_value_weight), over the pages its samples take."""
    out = []
    for name, g, kind in grants:
        pages = sum(b for sm in samples if _is_sound(sm.name, name)
                    for b in sm.ntp_blocks()) // 256
        if pages:
            w = cfg.get("drum_value_weight", 1.0) if kind == "drum" else 1.0
            out.append((w * g * trade["exposure"].get(name, 0.0) / trade["total"] / pages, name, pages))
    return out


def _zones_for_loop(blocked: list, trade: dict, count: dict[str, int], plans: dict, owns: list = ()
                    ) -> tuple[tuple, dict[str, int], list[str], frozenset] | None:
    """`loops_take_zones`: the best loop that didn't fit (blocked: (value per page, sample,
    size, pages)) may take back upgrades bought for less per page than it, cheapest first:
    zones (a sound's last zone first, never the loop's own sound's) and own samples that
    merge pricing kept (`owns`: (value per page, name, pages); they go back to their merge),
    until they and the drum upgrades cheaper than it (which the loop planner takes back)
    free its pages. Returns (that loop, the zone counts without them, log lines, the own
    samples to merge), or None. MI160: the opening organ's 16 KB loop lost its pages to third
    zones, then to BottleBlow's and Low Bongo's own samples (worth less per page; the user
    wanted the loop)."""
    if not blocked:
        return None
    v, name, z, pages = max(blocked)
    own = _sound_of(name, plans)
    left = dict(count)
    st = trade.get("steps", {})
    # drum upgrades cheaper than the loop: the loop planner takes those back itself
    freed = sum((st[d][to].size - st[d][frm].size) // 256 for d, frm, to, dv in trade.get("taken", ()) if dv < v)
    lines: list[str] = []
    merge: set[str] = set()
    pool = sorted([(zv, "zone", zn, to, zp) for zv, zn, to, zp in trade.get("zones", ()) if zv < v and zn != own] +
                  [(ov, "own", on, 0, op) for ov, on, op in owns if ov < v and on != own])
    while freed < pages:
        nxt = next((x for x in pool if x[1] == "own" or x[3] == left[x[2]]), None)   # a sound's last zone first
        if nxt is None:
            return None
        pool.remove(nxt)
        xv, kind, xn, to, xp = nxt
        freed += xp
        if kind == "own":
            merge.add(xn)
            lines.append(f"  loop takes back own sample {xn:<13} ({xv:.4f}/page < {v:.4f}, for {name} {z} B)")
        else:
            left[xn] = to - 1
            lines.append(f"  loop takes back zone {xn:<13} {to} -> {to - 1} zones ({xv:.4f}/page < "
                         f"{v:.4f}, for {name} {z} B)")
    return (v, name, z, pages), left, lines, frozenset(merge)


def check_fit(samples: list[ModSample], cfg: dict, last_page: int, log=lambda *a: None) -> int:
    """Pages a sample set takes at its smallest (before extra zones and loop growth), checked
    against `last_page`. `ntp_attack_bytes` (by sound name, e.g. [modes.shared]) is a decision to
    shorten those attacks so the set fits: the build fails, naming the pages missing and the sounds
    still at full length, when the cuts are not enough, and says so when a cut is no longer needed
    (the set fits with that attack at full length)."""
    def blocks(full: str | None = None) -> list[int]:
        out = []
        for s in samples:
            b = s.ntp_blocks()
            if s.name == full and s.loop_start:
                b = [ntp_block(cfg["attack_bytes"]), *b[1:]]
            out += b
        return out

    def fits(b: list[int]) -> bool:
        return docram.fits(b, last_page)

    need = sum(blocks()) // docram.PAGE
    cuts = [n for n in cfg.get("ntp_attack_bytes", {}) if any(s.name == n for s in samples)]
    if not fits(blocks()):
        cut = ntp_block(min(cfg.get("ntp_attack_bytes", {}).values(), default=cfg["attack_bytes"]))
        full = [s.name for s in samples if s.kind == "melodic" and s.loop_start
                and s.name not in cfg.get("ntp_attack_bytes", {}) and ntp_block(s.loop_start) > min(cut, 1024)]
        raise ValueError(f"the sounds need {need} DOC pages at their smallest, {last_page + 1} are free "
                         f"(reserve_pages {255 - last_page}): shorten more attacks (`ntp_attack_bytes`; at full "
                         f"length: {', '.join(full) or 'none'}) or merge sounds (`covers`)")
    for n in cuts:
        if fits(blocks(full=n)):
            log(f"  attack cut {n} isn't needed to fit: the set fits with its {cfg['attack_bytes']} B attack "
                "(the pages it frees go to zones, loops and drums)")
    if cuts:
        log(f"  smallest: {need} of {last_page + 1} DOC pages with the attack cuts ({', '.join(cuts)})")
    return need


def resolve_mode(conf: dict, variant: str) -> tuple[str, dict]:
    """(sample-set mode, settings) for a build variant: per-song, shared, or a [modes.<name>]
    trial with a `base`: per-song, shared or another [modes.<name>] (a chain, e.g. slides-per-song
    on inst-per-song on per-song). Settings layer as defaults < the chain's modes, base first;
    `ntp_attack_bytes` add up along the chain instead of replacing each other."""
    modes = conf.get("modes", {})
    chain, name = [], variant
    while name not in SAMPLE_SETS:
        if name in chain or name not in modes or "base" not in modes[name]:
            raise SystemExit(f"samples must be per-song, shared or a [modes.<name>] whose `base` leads to "
                             f"per-song/shared, not {variant!r}")
        chain.append(name)
        name = modes[name]["base"]
    mode = name
    cfg = {**conf["defaults"], **modes.get(mode, {})}
    attack = dict(modes.get(mode, {}).get("ntp_attack_bytes", {}))
    for name in reversed(chain):
        cfg.update({k: v for k, v in modes[name].items() if k != "base"})
        attack.update(modes[name].get("ntp_attack_bytes", {}))
    if attack:
        cfg["ntp_attack_bytes"] = attack
    return mode, cfg


@dataclass
class _Song:
    path: Path
    notes: list[Note]
    programs: dict[int, int]

    @property
    def sid(self) -> str:
        return self.path.stem.split("-")[0]


def _shared_levels(songs: list[_Song], shared, cfg: dict, conf: dict, cc7, out_dir: Path,
                   game: games.GameInfo) -> dict:
    """The song settings a resident bank needs, and levels.toml for the game.

    Every shared .NTP must carry byte-identical instruments and samples, so a game can load
    them once and then only each song's header + patterns. So each sample's default volume
    is its median note-on volume over all songs (also consistent levels between songs). Each
    song is still normalised on its own (loudest moment = volume 64): a common reference left
    quiet songs at MOD volume ~4, where one step is ~2.5 dB (choppy). The MT-32's song-to-song
    balance goes to levels.toml for the game (NTPsetplayvolume)."""
    refs, vols = {}, {}
    for song in songs:
        _, _, r = convert_song(song.path, *shared, cfg, {**cfg, **conf.get("songs", {}).get(song.sid, {})}, cc7)
        refs[song.sid] = r.level_ref
        for si, v in r.sample_volumes.items():
            vols.setdefault(si, []).extend(v)
    top = max(refs.values())
    (out_dir / "levels.toml").write_text(
        "# Song loudness relative to the loudest (MT-32 balance). Each shared .NTP is normalised\n"
        "# to its own loudest moment; a game restores the balance with NTPsetplayvolume.\n"
        + "".join(f'{game.prefix}{sid} = {{ gain_db = {20 * math.log10(ref / top):.2f}, play_volume_scale = {ref / top:.3f} }}\n'
                  for sid, ref in refs.items()))
    return {"default_volumes": {si: int(np.median(v)) for si, v in vols.items()}}


def _print_reports(reports: list, prefix: str) -> None:
    print(f"{'song':<6} {'tempo':>5} {'spd':>3} {'row ms':>6} {'pat':>3} {'trk':>3} {'osc':>3} {'notes':>5} "
          f"{'drop':>4} {'steal':>5} {'tchg':>4} {'delay':>5} {'v:cell':>6} {'v:prev':>6} {'v:dflt':>6} "
          f"{'err ms':>6} {'halt':>5} {'st.vol':>6} {'plan':>4} {'snap':>4}")
    for sid, rep in reports:
        plan = ("-" if rep.melodic_cap is None else str(rep.melodic_cap)) + ("f" if rep.borrow == "first" else "")
        print(f"{sid:<6} {rep.tempo:5d} {rep.speed:3d} {rep.row_ms:6.1f} {rep.patterns:3d} {rep.tracks_used:3d} "
              f"{rep.oscillators:3d} {rep.notes:5d} {rep.dropped:4d} {rep.stolen:5d} {rep.tempo_changes:4d} "
              f"{rep.delayed:5d} {rep.vel_in_cell:6d} {rep.vel_preceding:6d} {rep.vel_default:6d} "
              f"{rep.timing_err_ms:6.1f} {rep.halted:5d} {max(rep.stolen_levels, default=0):6d} {plan:>4} "
              f"{rep.vel_snapped:4d}")
    if any(rep.snap_near for _, rep in reports):
        print("delay_snap_ms: " + ", ".join(f"{prefix}{sid} {rep.snap_near} moved" for sid, rep in reports
                                            if rep.snap_near))
    ms = [x for _, rep in reports for x in rep.default_row_ms]
    if ms:
        ms.sort()
        print(f"v:dflt notes ({len(ms)}), ms from their nearest row: " + ", ".join(
            f"{q}% {ms[min(len(ms) - 1, len(ms) * q // 100)]:.0f}" for q in (10, 25, 50, 75, 90))
            + f"; within 10/15/20/25 ms: " + "/".join(str(sum(x <= c for x in ms)) for c in (10, 15, 20, 25)))
    if any(rep.ghost_halts or rep.ghost_moves for _, rep in reports):
        print("halt_before_delayed: " + ", ".join(f"{prefix}{sid} {rep.ghost_halts} halts {rep.ghost_moves} moved"
                                                for sid, rep in reports if rep.ghost_halts or rep.ghost_moves))
    loops = [(sid, rep) for sid, rep in reports if rep.loop_rows]
    if loops:
        def note(rep) -> str:
            extra = [f"{rep.loop_wrapped} release cells into the next pass"] if rep.loop_wrapped else []
            extra += [f"{rep.loop_late} late notes on the last row"] if rep.loop_late else []
            extra += [f"{rep.loop_cut} notes past the end dropped"] if rep.loop_cut else []
            extra += ["start tempo not restored"] if rep.loop_tempo_kept else []
            extra += ["jump over a volume step"] if rep.loop_jump_over_volume else []
            fit = f", last {rep.loop_fit_rows} at tempo {rep.loop_fit_tempo}" if rep.loop_fit_rows else ""
            return f"{rep.loop_rows} rows ({rep.loop_err_ms:+.1f} ms{fit})" + "".join(f", {e}" for e in extra)
        print("loops (like the game): " + "; ".join(f"{prefix}{sid} {note(rep)}" for sid, rep in loops))
        print("play once: " + (", ".join(f"{prefix}{sid}" for sid, rep in reports if not rep.loop_rows) or "none"))
    for sid, rep in reports:
        if rep.dropped_by:
            print(f"{prefix}{sid} dropped (no oscillator): "
                  + ", ".join(f"{k} {v}" for k, v in sorted(rep.dropped_by.items(), key=lambda kv: -kv[1])))


def _build_song(job) -> tuple[str, object, str, str | None]:
    """One song's samples (unless shared), track plan and MOD file: (sid, report, its log,
    error or None). Runs in a worker process; the log is printed by the caller, in order. An
    exception comes back as the error (with its traceback), so the song's log is kept."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            rep, err = _build_song_quiet(job)
        except Exception:
            rep, err = None, f"{job.game.prefix}{job.song.sid}: build failed\n{traceback.format_exc()}"
        finally:
            forget_renders()                    # a worker builds many songs: don't keep them all
            _give_back()
    return job.song.sid, rep, buf.getvalue(), err


def _give_back() -> None:
    """Hand the song's freed memory back to the system. glibc keeps what a song's temporary
    arrays freed: MI2 workers grew 230 -> 530 MB in 30 songs with under 1 MB live (tracemalloc,
    2026-11-17); trimmed, 240 MB. A no-op without glibc's malloc_trim (macOS)."""
    gc.collect()
    if _TRIM is not None:
        _TRIM(0)


_libc = ctypes.util.find_library("c")
_TRIM = getattr(ctypes.CDLL(_libc), "malloc_trim", None) if _libc else None


def _gather(results) -> tuple[list[tuple[str, object]], list[tuple[str, str]]]:
    """_build_song results, in song order: prints each song's log (and a failed song's error),
    and returns (sid, report) for the songs built and (sid, last error line) for the failed.
    One song's failure doesn't stop the others."""
    reports, failed = [], []
    for sid, rep, log, err in results:
        print(log, end="")
        if err:
            print(err)
            failed.append((sid, err.strip().splitlines()[-1]))
        else:
            reports.append((sid, rep))
    return reports, failed


def _build_song_quiet(job: SongJob) -> tuple[object, str | None]:
    """_build_song's work: (report, error or None)."""
    song, song_cfg, spec, cfg, shared, last_page, tables, munt, cc7, out_dir, game = job   # (SongJob)
    name = f"{game.prefix}{song.sid}"
    reserve = 255 - last_page
    layers = [la for la in ntplayers.layers_of(cfg) if not shared and any(
        n.channel != RHYTHM and program_of(n, song.programs) == la.program for n in song.notes)]
    if shared:
        samples, programs, drums = shared
    else:
        if cfg.get("median_velocity"):
            # each sound sampled (and docsim2's references rendered) at its median velocity here
            vels = median_velocities(song.notes, song.programs, RHYTHM)
            set_sample_velocities(vels, refs_only=cfg["median_velocity"] == "refs")
            print(f"{name}: sampled at median velocities " + " ".join(f"p{p}:{v}" for p, v in sorted(vels.items())))
        layer_pages = sum(ntp_block(la.nbytes) for la in layers) // 256    # the layers' loops, planned around
        samples, programs, drums = sample_set(spec, cfg, [(song.notes, song.programs)], last_page - layer_pages,
                                              tables, munt, log=lambda line: print(f"{name}{line}"))
        if bad := loop_problems(samples, cfg):
            return None, f"{name}: loops fail the tremolo/buzz check: " + "; ".join(bad)
        print(f"{name}: {len(samples)} samples, DOC {ntp_doc_pages(samples, last_page)}/256 pages "
              f"(reserve {reserve}); loops {loop_summary(samples, cfg)}")
        print(f"{name}: rates (Hz) {rate_summary(samples)}")
    if layers:
        samples, song_cfg = _with_layers(layers, song, samples, programs, song_cfg, tables, munt, name)
    if cfg.get("pitch_bend"):
        song_cfg = {**song_cfg, "period_tables": tables}         # (write_bends reads the slides' periods)
    grid, patterns, rep = plan_tracks(song.path, samples, programs, drums, cfg, song_cfg, cc7)
    if rep.bent:
        e = np.array(rep.bend_err_cents)        # (empty when every bent note is shorter than two rows)
        err = (f"pitch error mean {e.mean():.1f} c, p90 {np.percentile(e, 90):.1f} c, max {e.max():.1f} c "
               f"at {len(e)} row ends" if len(e) else "no row ends to check")
        print(f"{name}: pitch bend: {rep.bent} notes follow the wheel, {rep.bend_rows} slide rows "
              f"({rep.bend_blocked} blocked by another effect), {rep.bend_displaced} volume steps moved later; {err}")
    if layers:
        print(f"{name}: layers {rep.layered} notes placed, {rep.layer_dropped} without a track")
    if line := tuning_report(samples, rep.played, tables):
        print(f"{name}: {line}")
    if ntp_oscillators([2 if k == "melodic" else 1 for k in rep.track_kinds]) is None:
        return None, f"{name}: NTP's converter can't assign oscillators to these tracks"
    vmap = docvolume.measured_map() if cfg.get("doc_volume", "linear") == "measured" else None
    (out_dir / game.song_file(song.sid, "mod")).write_bytes(
        mod_file(game.song_title(song.sid), samples, grid, patterns, tables, vmap))
    return rep, None


def _with_layers(layers: list, song: _Song, samples: list[ModSample], programs: dict, song_cfg: dict, tables,
                 munt: Munt, name: str) -> tuple[list[ModSample], dict]:
    """`layers` (ntplayers): the samples with each layer's loop added, and the song settings
    with every layered note's second note (`layer_notes`, read by ntpsong.convert_song)."""
    ctrl = mt32rom.read_control(munt.roms / "MT32_Control.ROM")
    pcm = mt32rom.read_pcm(munt.roms / "mt32_pcm.rom")
    samples, notes = list(samples), {}
    for la in layers:
        if len(samples) >= MAX_SAMPLES:
            print(f"{name}: layers: no sample slot left for program {la.program}'s layer")
            continue
        si = sample_for(programs, la.program, 60)
        src = ntplayers.source(la, ctrl, pcm, (samples[si].name if si is not None else f"P{la.program}")[:16] + " layer")
        samples.append(src.sample)
        for n in song.notes:
            if n.channel != RHYTHM and program_of(n, song.programs) == la.program:
                notes[(n.t, n.channel, n.key)] = (len(samples) - 1, src.data_rms,
                                                  ntplayers.note_layer(src, munt, n.key, n.vel, n.off - n.t), tables[0])
        print(f"{name}: layer {src.sample.name!r}: {la.nbytes} B loop for {sum(1 for v in notes.values() if v[0] == len(samples) - 1)} notes")
    return samples, {**song_cfg, "layer_notes": notes}


def note_cents(s: ModSample, note: int, key: int, tables) -> float:
    """Cents by which sample `s` played at table note `note` is off MIDI key `key` (against
    the sample's own pitch at key0): NTP plays the note's whole-number period as it is."""
    return 1200 * math.log2(PAL / tables[s.finetune][note] / s.rate) - 100 * (key - s.key0)


def tuning_report(samples: list[ModSample], played: dict, tables, over: float = 10.0) -> str:
    """One log line: how many melodic notes play more than `over` and 20 cents off their key,
    and the sounds with any, worst first ("" when none is over)."""
    notes = bad = bad20 = 0
    worst: dict[str, float] = {}
    for (si, note, key), n in played.items():
        s = samples[si]
        if not s.rate:
            continue
        c = abs(note_cents(s, note, key, tables))
        notes += n
        if c > over:
            bad += n
            bad20 += n if c > 20 else 0
            worst[s.name] = max(worst.get(s.name, 0.0), c)
    if not bad:
        return ""
    return (f"tuning {bad} of {notes} notes over {over:.0f} cents ({bad20} over 20): "
            + ", ".join(f"{k} {v:.0f}" for k, v in sorted(worst.items(), key=lambda kv: -kv[1])))


def doc_key(munt: Munt, program: int, ref: bool = False) -> int | str:
    """The DOC measure cache's name for a sound: its preset number (as it always was), or
    what the MT-32 plays (munt.sound_tag) for a custom timbre, a game with a driver set-up or
    dry renders (`dry_render`: the tag ends -dry), with `@v` and the velocity when it isn't
    rendered at 100 (`median_velocity`)."""
    key = program if program < 128 and not munt.setup and not munt.dry else munt.sound_tag(program)
    v, r = sample_velocity(program), ref_velocity(program) if ref else sample_velocity(program)
    tag = "" if v == 100 else f"@v{v}"              # sampled at its median velocity (`median_velocity`)
    return key if not tag and r == v else f"{key}{tag}" + (f"@r{r}" if r != v else "")


def _same_id(sid: str, want: str) -> bool:
    """A song's id (its MIDI file's stem: 154, Atlantis 009) against one given on the command
    line, with or without leading zeros."""
    return sid == want or (sid.isdigit() and want.isdigit() and int(sid) == int(want))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    games.add_argument(ap)
    ap.add_argument("inputs", nargs="+", type=Path, help="MT-32 MIDI files (build/<game>/extracted/midi/mt32)")
    ap.add_argument("-o", "--out-dir", type=Path, required=True)
    ap.add_argument("--config", type=Path, help="NTP settings (default the game's ntp.toml)")
    ap.add_argument("--spec", type=Path, help="MT-32 sounds (default the game's mt32sounds.toml)")
    ap.add_argument("--make-tables", type=Path, default=Path("vendor/ntp/src/make_tables.php"))
    ap.add_argument("--smf2wav", type=Path, default=Path("vendor/munt/bin/mt32emu-smf2wav"))
    ap.add_argument("--roms", type=Path, default=Path("original files/mt-32 roms"))
    ap.add_argument("--cache", type=Path, default=Path("build/cache/mt32samples"))
    ap.add_argument("-j", "--jobs", type=int, default=0,
                    help="most songs of this variant built at once; default the slot pool's size (migs.slotpool: CPUs, "
                         "cut down to what half the RAM holds), shared with the variants building at the same time")
    ap.add_argument("--only", nargs="+", metavar="ID",
                    help="build only these songs (sound ids, e.g. 154 or 9). Every input is still read, so "
                         "default sounds and a shared set come out as in a full build (just testdisk)")
    ap.add_argument("--samples", help="build variant: per-song, shared, or a [modes.<name>] with a `base` "
                                      "(e.g. shared-avg); default ntp.toml's `samples`")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)        # progress shows as it happens, even into a log file
    t0 = time.monotonic()
    if missing := [str(p) for p in args.inputs if not p.is_file()]:
        raise SystemExit(f"ntpmod: no MIDI file {', '.join(missing)} (extract the songs first: just extract)")
    game = games.load(args.game)
    args.config = args.config or game.config("ntp.toml")
    args.spec = args.spec or game.config("mt32sounds.toml")
    conf = tomllib.loads(args.config.read_text())
    variant = args.samples or conf["defaults"].get("samples", "per-song")
    mode, cfg = resolve_mode(conf, variant)
    print(f"ntpmod: {game.id} {variant}: reading {len(args.inputs)} MIDI files", flush=True)
    songs = []
    for p in args.inputs:
        try:
            songs.append(_Song(p, *read_notes(p)[:2]))
        except ValueError as e:                  # e.g. tempo changes: not built yet
            print(f"skipped {p.name}: {e}")
    # the songs decide which sounds; mt32sounds.toml (and ntp.toml's [[melodic]]) how
    timbres = read_timbres(game.build_dir / "extracted" / "timbres.toml")
    spec = ntp_spec(sounds.load(args.spec), conf, mode, variant)
    if cfg.get("doc_volume", "linear") not in ("linear", "measured"):
        raise SystemExit(f"doc_volume must be \"linear\" or \"measured\", not {cfg['doc_volume']!r}")
    merges = cfg.get("merges", True)
    if merges not in (True, False, "priced"):
        raise SystemExit(f"merges must be true, false or \"priced\", not {merges!r}")
    opts = merge_options(spec) if merges == "priced" else None
    spec = with_attack_bytes(spec if merges is True else unmerged(spec), cfg)
    spec = sounds.complete(spec, [(s.notes, s.programs) for s in songs], log=print,
                           timbre_names={p: tb.name for p, tb in timbres.items()},
                           rhythm_keys=rhythm_keys(game.mt32_init))
    if opts:
        spec = {**spec, "_merge_options": opts}
    print(f"ntpmod: {len(songs)} songs read, sounds resolved ({time.monotonic() - t0:.0f} s)", flush=True)
    tables = period_tables(args.make_tables)
    munt = Munt(args.smf2wav, args.roms, args.cache, tuple(game.mt32_init),
                tuple((p, tb.data) for p, tb in sorted(timbres.items())), dry=bool(cfg.get("dry_render", False)))
    if layers := ntplayers.layers_of(cfg):          # the layered programs render as their pads
        munt = ntplayers.layered_munt(munt, mt32rom.read_control(args.roms / "MT32_Control.ROM"), layers)
    cc7 = cc7_curve(munt)
    print("MT-32 CC7 curve: " + " ".join(f"{int(v)}:{g:.2f}" for v, g in zip(*cc7)))

    last_page = 255 - cfg.get("reserve_pages", 16)
    reserve = 255 - last_page
    args.out_dir.mkdir(parents=True, exist_ok=True)
    shared, bank = None, {}
    pool = slotpool.Pool()          # slots shared with every other build on this machine (migs.slotpool)
    if mode == "shared":
        # planning the shared set is heavy work in this process, outside the worker pool below: it
        # counts as one build, so it waits for a slot like a song does
        with pool.acquire():
            shared = sample_set(spec, cfg, [(s.notes, s.programs) for s in songs], last_page, tables, munt, log=print)
        if bad := loop_problems(shared.samples, cfg):
            raise SystemExit("shared loops fail the tremolo/buzz check: " + "; ".join(bad))
        print(f"shared samples ({len(shared.samples)}, DOC {ntp_doc_pages(shared.samples, last_page)}/256 pages, "
              f"reserve {reserve}): {loop_summary(shared.samples, cfg)}")
        print(f"shared rates (Hz): {rate_summary(shared.samples)}")
        bank = _shared_levels(songs, shared, cfg, conf, cc7, args.out_dir, game)
    built = songs
    if args.only:
        built = [s for s in songs if any(_same_id(s.sid, i) for i in args.only)]
        if missing := [i for i in args.only if not any(_same_id(s.sid, i) for s in songs)]:
            raise SystemExit(f"ntpmod: no song {', '.join(missing)} among the inputs")
    work = [SongJob(song, {**cfg, **conf.get("songs", {}).get(song.sid, {}), **bank}, spec, cfg, shared, last_page,
                    tables, munt, cc7, args.out_dir, game) for song in built]
    # songs are independent once the samples are known (per-song: each makes its own): one worker
    # each, logs printed in song order. How many run at once is decided by the slots (migs.slotpool),
    # shared with the other variants building at the same time; -j caps this variant's share.
    jobs = min(args.jobs or pool.size, len(work))
    print(f"ntpmod: building {len(work)} songs, {jobs} at a time of {pool.size} slots ({time.monotonic() - t0:.0f} s)",
          flush=True)
    if jobs > 1:
        # One song per worker process (max_tasks_per_child=1): a worker that stayed alive after its
        # song would keep its memory (the slot is released when the song ends, so idle workers aren't
        # counted), and its peak would be a high-water mark over several songs. The start method is
        # pinned so that behaves the same everywhere: with the default `fork` (Linux, Python < 3.14)
        # every worker would start at the first submit, and max_tasks_per_child isn't allowed. A fresh
        # process costs an import of numpy and scipy; forkserver preloads migs.ntpmod once so that's a fork.
        ctx = multiprocessing.get_context("spawn" if sys.platform == "darwin" else "forkserver")
        if ctx.get_start_method() == "forkserver":
            ctx.set_forkserver_preload(["migs.ntpmod"])

        def progress(n, i, f):                                     # in finishing order; the songs'
            sid, _, _, err = f.result()                            # logs are printed below, in song order
            print(f"ntpmod: [{n}/{len(work)}] {game.prefix}{sid} {'FAILED' if err else 'built'} "
                  f"({time.monotonic() - t0:.0f} s)", flush=True)

        # Slowest song first, by the seconds each took last time (build/cache/songtimes/<game>-<variant>.json):
        # with the long songs started last, one of them runs alone at the end. Only the order of
        # starting changes; the MODs and the logs (in song order) are the same.
        times_file = slotpool.COSTS_DIR / f"{game.id}-{variant}.json"
        keys = [str(w.song.sid) for w in work]
        took: dict[int, float] = {}
        with ProcessPoolExecutor(jobs, mp_context=ctx, max_tasks_per_child=1) as executor:
            futures = slotpool.run_jobs(_build_song, work, pool, executor, width=jobs, on_done=progress,
                                        order=slotpool.longest_first(keys, slotpool.read_costs(times_file)),
                                        seconds=took)
            results = [f.result() for f in futures]
        slotpool.write_costs(times_file, {keys[i]: t for i, t in took.items()
                                          if results[i][3] is None})     # a failed song's time says nothing
    else:
        # in this process: still one slot per song, or three variants at -j 1 would build three at once
        def one(w):
            with pool.acquire():
                return _build_song(w)
        results = [one(w) for w in work]
    if pool.waited_for_memory:
        print(f"ntpmod: held back {pool.waited_for_memory} times by low free memory")
    reports, failed = _gather(results)
    _print_reports(reports, game.prefix)
    for sid, why in failed:
        print(f"FAILED {game.prefix}{sid}: {why} (no MOD; its log is above)")
    if failed:
        print(f"{len(failed)} of {len(work)} songs failed")
    return 0 if reports or not work else 1      # every song failed: the build did


if __name__ == "__main__":
    sys.exit(main())
