# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-song MIDI Synth banks: each song gets its own bank (16 slots, the whole 64 KB of DOC
RAM) holding only the sounds it plays, one slot per MT-32 program, and its sequence is mapped
to that bank. Writes build/<game>/seq/<profile>/MInnn.SEQ, MInnn.BNK, MInnn.WAV.

Two instrument designs (`--design`), so they can be heard side by side:
- `single`: as the shared MI1 bank (mt32bank.py): generator 1 plays the whole MT-32 sound
  (attack once, then a one-cycle loop), generator 2 is silent.
- `pairs`: uses all four oscillators the way the MT-32 builds the sound (docs/mt32-rom.md).
  An MT-32 timbre is the sum of its two partial pairs (measured: rendered alone, the pairs add
  up to the full render within -47 to -55 dB), and a MIDI Synth voice is the sum of its two
  generators, each with its own envelope. So generator 1 plays pair 1-2 and generator 2 pair
  3-4, each rendered alone through Munt (the other pair muted) and given its own attack,
  loop, tuning and envelope. A timbre with one pair splits it into its two partials instead
  (unless they are ring-modulated, which only works together). Each part's loop is tuned to
  its own measured pitch, so partials the MT-32 detunes against each other (often +-5 cents)
  beat on the IIGS too, from short loops.

`--rom-envelope` (on every per-song profile): each generator's envelope comes from the
MT-32's own TVA data for its partials (mt32tva.py: Munt's envelope rules run on the control
ROM's timbre, times the PCM ROM sample's own contour), not from the render's loudness.

`--stereo-render` (trial profile `pairs-stereo-render`): each melodic sound not panned hard is
sampled from Munt's stereo render instead (msstereorender.py): generator 1 its left channel,
generator 2 its right, with long loops that keep its beating.

`--detuned` (with `--stereo-render`; trial profile `pairs-detuned`): of those, each sound whose
partials beat plays two detuned one-cycle loops on each side instead (msdetuned.py), and the
rest one-cycle loops only (no long loops).
"""

from __future__ import annotations

import argparse
import collections
import math
import statistics
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import mido
import numpy as np

from . import docsim2, games, msdetuned, mskeys, msshare, msrompcm, mt32, mt32rom, mt32tva, msstereo, msstereorender, msthin, msvolume, sounds
from . import midisynth_tuning as dt
from .docram import SILENCE, Wave, allocate, ram_image
from .mid2seq import BankMap, convert
from .midisynth import INSTRUMENT_SIZE, INSTRUMENTS, Bank, Instrument, WaveBank, wavelist
from .mt32bank import (FIRST_PAGE, GEN2_OFF, LOOP_BYTES, OSC_FREE, OSC_ONESHOT, OSC_SWAP, Melodic, _volume, kit_instrument, kit_layouts,
                       sample_drum, sample_melodic)
from .munt import SR, render
from .ntpsong import program_of, read_notes

KIT_SLOTS = (0, 9)
PAD_S = 2.5                 # a part render is padded to hold + this
QUIET_PART = 10 ** (-30 / 20)   # a part this far below the loudest is left out
# The highest key a sample-mode attack can be sampled at: even at the DOC's rate it must play
# at most 16x slower than B0 there (octave 0 is t = -4; midisynth_tuning.encode).
MAX_SAMPLED_KEY = math.floor(69 + 12 * (math.log2(dt.DOC_RATE / dt.B0) + 4)) - 1
DESIGNS = ("single", "pairs", "best", "hybrid")
ODD_ALONE_DB = -10.0    # hybrid: a generator alone further than this from the whole sound (docsim2) is odd heard alone
SCORE_HOLD, SCORE_SECONDS = 1.0, 2.0     # the scored note: held 1 s, heard for 2 s


@dataclass
class Part:
    """One generator's sound: the MT-32 partials it plays (bit mask) and their sampling."""
    mask: int
    s: Melodic
    osc: int = OSC_SWAP     # the wavelist OscConfig: 3 attack then loop; msrompcm.OSC_BOTH for a ROM attack


def song_spec(shared: dict, notes: list, chan_prog: dict, bank: str, median_velocity: bool = False,
              release_db: float | None = None) -> dict:
    """A bank spec for one song: every program it plays in its own slot (its median key the
    sampled one, the shared entry's settings kept), the shared drum entries it uses, and
    defaults for anything else (sounds.complete). `median_velocity` (`rom_median_velocity`):
    each sound is sampled at its median velocity in the song, not 100 (`velocity`). `release_db`
    (`rom_release_tails`): each sound's ROM releases fade to that many dB (`release_db`)."""
    programs, rhythm = sounds.played([(notes, chan_prog)])
    slots = [s for s in range(INSTRUMENTS) if s not in KIT_SLOTS]
    if len(programs) > len(slots):
        raise ValueError(f"{len(programs)} programs > {len(slots)} melodic slots")
    by_prog = {p: m for m in shared["melodic"] for p in m["covers"]}
    vels: dict[int, list[int]] = {}
    for n in notes:
        if n.channel != sounds.RHYTHM_CHANNEL and (p := program_of(n, chan_prog)) >= 0:
            vels.setdefault(p, []).append(n.vel)
    melodic = []
    for slot, (p, keys) in zip(slots, sorted(programs.items(), key=lambda kv: -len(kv[1]))):
        base = dict(by_prog.get(p, {}))
        ks = sorted(keys)
        base.update(slot=slot, program=p, covers=[p], key=min(MAX_SAMPLED_KEY, int(statistics.median_low(keys))),
                    score_keys=sorted({ks[len(ks) // 4], ks[3 * len(ks) // 4]}), low_key=ks[0],
                    key_counts=dict(collections.Counter(ks)),
                    velocity=int(statistics.median_low(vels[p])) if median_velocity and p < 128 else REF_VELOCITY,
                    name=mt32.MT32_PRESET_NAMES[p] if p < 128 else base.get("name", f"timbre {p}"))
        if release_db is not None:
            base["release_db"] = release_db
        melodic.append(base)
    drums = []
    for d in shared["drum"]:
        used = [k for k in d["covers"] if k in rhythm]
        if used:
            drums.append({**d, "covers": used})
    spec = {**shared, "bank": bank, "melodic": melodic, "drum": drums}
    return sounds.complete(spec, [(notes, chan_prog)])


def parts_of(t: mt32rom.Timbre) -> list[int]:
    """Partial masks for the generators (design `pairs`): one per pair when there are two, else
    the pair's two partials apart unless ring-modulated, else the one partial."""
    pairs = t.pairs()
    if len(pairs) == 2:
        return [sum(1 << q.index for q in ps) for _, ps in pairs]
    st, ps = pairs[0]
    if len(ps) == 2 and mt32rom.PARTIAL_MIX[st - 1] in (0, 3):
        return [1 << ps[0].index, 1 << ps[1].index]
    return [sum(1 << q.index for q in ps)]


def part_f0(t: mt32rom.Timbre, mask: int, key: int, saw_period: bool = False) -> float:
    """The pitch a part sounds at: its lowest partial's key + coarse + fine. With `saw_period`
    (what a loop is cut at, since 2026-11-23), a synth saw partial counts an octave lower: LA32 starts a saw an octave
    below its nominal pitch (Munt TVP.cpp calcBasePitch: "Sawtooth waves are effectively double
    the frequency of square waves"), and a part may repeat only there. MI165's Elec Bass1 p2
    (SAW, coarse +12, keyfollow 16) sounds at the key, not an octave up, so its loop was cut
    at half its period and played an octave high (docs/iigs-midisynth.md "Saw partials").
    A loop of two nominal cycles is seamless either way. Without it (the nominal pitch), as
    hybrid_parts compares parts' tunings."""
    shift = lambda q: q.coarse * 100 + q.fine - (1200 if saw_period and not q.pcm and q.wave == 1 else 0)
    lo = min((q for q in t.partials if (mask >> q.index) & 1), key=shift)
    return 440 * 2 ** ((key - 69 + shift(lo) / 100) / 12)


WIDE_LOOP_MAX = 2048   # widened: a loop grows to at most this


def widened(s: Melodic, low_key: int) -> Melodic:
    """A 256-byte loop resampled (band-limited, periodic) to the power of
    two that the DOC steps through at about its output rate at `low_key`, the lowest the song
    plays it, at most WIDE_LOOP_MAX. Below that rate the DOC holds each byte for one or two
    output samples unevenly (no interpolation): MI165's Elec Bass1 at 55 Hz stepped its loop
    at 7-14 kHz, with energy above 4 kHz at -34 dB of the note against Munt's -61; a 1 KB
    loop gives -45 dB, 2 KB -46 (the 8-bit floor; docs/iigs-midisynth.md "Saw partials")."""
    if len(s.loop.data) != LOOP_BYTES:
        return s
    need = dt.DOC_RATE * s.loop_cycles / (440 * 2 ** ((low_key - 69) / 12))
    n = LOOP_BYTES
    while n < need and n < WIDE_LOOP_MAX:
        n *= 2
    if n == LOOP_BYTES:
        return s
    x = np.frombuffer(s.loop.data, dtype=np.uint8).astype(np.float64) - 128
    y = np.fft.irfft(np.fft.rfft(x), n) * (n / LOOP_BYTES)
    return replace(s, loop=Wave(s.loop.name, bytes(np.clip(np.round(y + 128), 1, 255).astype(np.uint8))))


def env_text(e: bytes) -> str:
    """An EnvelopeRec in short: level/rate per segment, sustain, release rate."""
    return (f"A{e[0]}/{e[1]} D{e[2]}/{e[3]} {e[4]}/{e[5]} S{e[6]}/{e[7]} R{e[9]}")


TAIL_DB = (-40, -20)      # rom_tails: a generator that ends by itself may end as far down as this, in 2 dB steps
TAIL_HELDS = (0.1, 0.25, 0.5, 1.0, 2.0)   # note lengths (s) a longer tail must not outlast the others at
TAIL_WORSE_DB = 1.0       # ... nor follow the ROM's contour worse by this, over the life of the -20 dB envelope


def contour_db(env: bytes, curve: np.ndarray, until: float) -> float:
    """Mean |dB| between an envelope's level and a ROM loudness contour (at SR), floored at -40
    dB, over the first `until` s of a note held through it."""
    from .midisynth_render import envelope_curve
    n = max(1, int(until * SR))
    e = envelope_curve(env, until + 1.0, until, fs=SR)[:n] / 127
    return mt32tva.contour_error(curve[:n], np.pad(e, (0, max(0, n - len(e)))), n, -40.0, ta=float(np.max(curve[:n])), tb=1.0)


def rom_enveloped(m: dict, parts: list[Part], ctrl: mt32rom.ControlRom, pcm, hold: float, log=print,
                  tails: bool = False) -> list[Part]:
    """`parts` with each generator's envelope from the ROM's TVA data (mt32tva.rom_envelope)
    instead of the render's loudness; a custom timbre (program >= 128) keeps its fitted one.

    `tails` (`rom_tails`, plans/midisynth-rom-all.md R2): a generator that ends by itself (no
    sustain) ends further down than 20 dB below its peak, as far as -40 dB, as long as it still
    ends no later than the instrument's other generator would at every note length of
    TAIL_HELDS. MIDI Synth frees a voice only when both generators' envelopes reach 0, so the
    tail costs no voice time. Marimba's generator 2 (partial 3, wave 51, the wood) ended
    40-60 ms after the note-on, where Munt rings on at -22 to -34 dB of it for 0.4 s and more."""
    from .midisynth_voices import envelope_end
    if m["program"] >= 128:
        return parts
    tb = ctrl.timbre_bytes(m["program"])
    vel = m.get("velocity", REF_VELOCITY)
    rdb = m.get("release_db")
    envs = [mt32tva.rom_envelope(tb, p.mask, m["key"], hold, pcm, velocity=vel, release_db=rdb) for p in parts]
    out = []
    for i, (p, env) in enumerate(zip(parts, envs)):
        others = [e for j, e in enumerate(envs) if j != i]
        if tails and env[6] == 0 and others:
            last = {h: max(envelope_end(e, h) for e in others) for h in TAIL_HELDS}
            curve = mt32tva.part_curve(tb, p.mask, m["key"], hold, hold + 2.5, pcm, velocity=vel)
            life = min(envelope_end(env, hold), hold)
            was = contour_db(env, curve, life)
            for db in range(TAIL_DB[0], TAIL_DB[1], 2):
                longer = mt32tva.rom_envelope(tb, p.mask, m["key"], hold, pcm, velocity=vel, audible=10 ** (db / 20),
                                              release_db=rdb)
                if longer == env:
                    break
                if not all(envelope_end(longer, h) <= last[h] for h in TAIL_HELDS):
                    continue
                now = contour_db(longer, curve, life)
                if now > was + TAIL_WORSE_DB:
                    log(f"    {p.s.spec['name']:<15} rom tail to {db} dB refused: {env_text(longer)} follows the ROM "
                        f"{now:.1f} dB off over the first {life:.2f} s, against {was:.1f}")
                    continue
                log(f"    {p.s.spec['name']:<15} rom tail to {db} dB: {env_text(longer)}  (was {env_text(env)}; "
                    f"{was:.1f} -> {now:.1f} dB off the ROM over the first {life:.2f} s, "
                    f"{contour_db(env, curve, hold):.1f} -> {contour_db(longer, curve, hold):.1f} dB over {hold:g} s)")
                env = longer
                break
        log(f"    {p.s.spec['name']:<15} rom {env_text(env)}  (fitted {env_text(p.s.env)})")
        out.append(Part(p.mask, replace(p.s, env=env), p.osc))
    return out


def sample_parts(m: dict, design: str, ctrl: mt32rom.ControlRom, render_note, hold: float,
                 rom_pcm=None, log=print, rom_loops=None, rom_attacks: bool = False,
                 rom_oneshots: bool = False, whole_loops: bool = False, tails: bool = False,
                 quiet_layers: bool = False) -> list[Part]:
    """`rom_pcm`: the PCM ROM's samples, to take the envelopes from the ROM (rom_enveloped).
    `rom_loops`: the PCM ROM's samples, to play a looped PCM part's loop from the ROM (msrompcm).
    `rom_attacks` (needs rom_pcm): a PCM one-shot + synth part plays the one-shot on osc A over
    the synth partial's loop on B (OscConfig 1, msrompcm.rom_attack), at the level it had.
    `rom_oneshots` (needs rom_pcm): a lone PCM one-shot part plays it whole, once (OscConfig 2,
    msrompcm.rom_oneshot), at the level it had over its first ONESHOT_LEVEL_S. `whole_loops` (with
    rom_loops): a looped PCM part with no exact short period plays its whole ROM loop instead
    (msrompcm.rom_loop `whole`, plans/midisynth-rom-all.md R2). `tails`: see rom_enveloped. `quiet_layers`: see oneshot_part."""
    parts = _sample_parts(m, design, ctrl, render_note, hold)
    if rom_loops is not None and design != "single" and m["program"] < 128:
        tb = ctrl.timbre_bytes(m["program"])
        rn = lambda timbre, **kw: render_note(program=0, timbre=timbre, **{k: v for k, v in kw.items() if k != "program"})
        parts = [Part(p.mask, msrompcm.rom_loop(m, tb, p.mask, p.s, ctrl, rom_loops, rn, hold,
                                               max(m.get("score_keys", []) + [m["key"]]), log, whole_loops) or p.s)
                 for p in parts]
    parts = parts if rom_pcm is None else rom_enveloped(m, parts, ctrl, rom_pcm, hold, log, tails)
    if rom_attacks and rom_pcm is not None and design != "single" and m["program"] < 128:
        tb = ctrl.timbre_bytes(m["program"])
        rn = lambda timbre, key, hold: render_note(program=0, timbre=timbre, key=key, hold=hold)
        out = []
        for i, p in enumerate(parts):
            tries = []
            for instant in (True, False):
                s = msrompcm.rom_attack(m, tb, p.mask, p.s, ctrl, rn, hold, rom_pcm, log, instant=instant)
                if s is None:
                    break
                new = Part(p.mask, s, msrompcm.OSC_BOTH)
                # the same level as the sampled part: held RMS of each, rendered alone on the DOC
                k, n = m["key"], slice(int(0.3 * SR), int(SCORE_HOLD * SR))
                was, now = (float(np.sqrt(np.mean(doc_note(m, [x], k)[n] ** 2))) for x in (p, new))
                new.s = replace(s, loudness=p.s.loudness * (was / now if now else 1.0))
                with_new = parts[:i] + [new] + parts[i + 1:]
                tries.append((score_db(m, with_new, render_note, msrompcm.ATTACK_SCORE_S), instant, new, was / now if now else 1.0))
            if not tries:
                out.append(p)
                continue
            sc, instant, new, gain = min(tries, key=lambda t: t[0])
            log(f"    {new.s.spec['name']:<15} rom attack: envelope attack {'instant' if instant else 'as the ROM'} "
                f"({', '.join(f'{x:.2f}' for x, *_ in tries)} dB over {msrompcm.ATTACK_SCORE_S} s), level x{gain:.2f} loudness")
            out.append(new)
        parts = out
    if rom_oneshots and rom_pcm is not None and design != "single" and m["program"] < 128:
        parts = [oneshot_part(m, p, parts, ctrl, render_note, hold, log, rom_pcm if quiet_layers else None)
                 for p in parts]
    return parts


ONESHOT_LEVEL_S = 0.5       # rom_oneshots: a one-shot part's level is matched over a note's first this


def oneshot_part(m: dict, p: Part, parts: list[Part], ctrl: mt32rom.ControlRom, render_note, hold: float,
                 log=print, quiet_pcm=None) -> Part:
    """`p` as a whole ROM one-shot (msrompcm.rom_oneshot), the envelope attack instant or as
    the ROM's, whichever scores closer to Munt over ATTACK_SCORE_S; `p` itself when it isn't a
    lone PCM one-shot. Its loudness gives Munt's balance against the instrument's loudest other
    generator (RMS over ONESHOT_LEVEL_S: each generator alone on the DOC, against its partials
    alone through Munt), or with no other generator the sampled part's level. Matching the
    sampled part instead would keep its error: MI150's Trombone 2 PCM generator played 4.5 dB
    too quiet against its synth partial (DOC -19.7 dB, Munt -15.2).

    `quiet_pcm` (`rom_quiet_layers`: the PCM ROM's samples): a generator of a PCM one-shot and
    other PCM partials all more than msrompcm.QUIET_DB below the whole sound (msrompcm.loud_mask) plays as
    the one-shot alone, with that partial's own ROM envelope. MI1: MI165's Shakuhachi gen 1,
    PCM 49 with the wave 54 breath 32 dB below the whole sound (plans/midisynth-rom-all.md R2)."""
    from . import docsim2
    tb = ctrl.timbre_bytes(m["program"])
    rn = lambda timbre, key, hold: render_note(program=0, timbre=timbre, key=key, hold=hold)
    i = parts.index(p)
    if quiet_pcm is not None:
        t, table = mt32rom.Timbre.unpack(tb), ctrl.pcm_table()
        ps = [q for q in t.partials if (p.mask >> q.index) & 1]
        if (msrompcm.lone_oneshot(t, p.mask, table) is None and len(ps) > 1 and all(q.pcm for q in ps)
                and any(not table[q.wave].loop for q in ps)):
            shots = sum(1 << q.index for q in ps if not table[q.wave].loop)
            loud = msrompcm.loud_mask(tb, p.mask, m["key"], hold, render_note, p.s.spec["name"], "rom one-shot", log,
                                      against=15, keep=shots)
            if loud != p.mask and msrompcm.lone_oneshot(t, loud, table) is not None:
                alone = Part(loud, replace(p.s, env=mt32tva.rom_envelope(tb, loud, m["key"], hold, quiet_pcm,
                                                                         velocity=m.get("velocity", REF_VELOCITY),
                                                                         release_db=m.get("release_db"))), p.osc)
                got = oneshot_part(m, alone, parts[:i] + [alone] + parts[i + 1:], ctrl, render_note, hold, log)
                return got if got is not alone else p
    others = [q for q in parts if q is not p]
    ref = max(others, key=lambda q: q.s.loudness) if others else None
    win, wm = slice(0, int(ONESHOT_LEVEL_S * docsim2.DOC_RATE)), slice(0, int(ONESHOT_LEVEL_S * SR))
    doc_rms = lambda x: float(np.sqrt(np.mean(doc_note(m, [x], m["key"])[win] ** 2)))
    munt_rms = lambda mask: float(np.sqrt(np.mean(rn(mt32rom.with_partials(tb, mask), m["key"], SCORE_HOLD)[wm] ** 2)))
    if ref is not None:
        want_db = 20 * math.log10(max(munt_rms(p.mask), 1e-9) / max(munt_rms(ref.mask), 1e-9))
        ref_full = doc_rms(ref) * ref.s.loudness           # doc_note plays a part alone at volume 127
        was_db = 20 * math.log10(max(doc_rms(p) * p.s.loudness, 1e-12) / max(ref_full, 1e-12))
    tries = []
    for instant in (True, False):
        s = msrompcm.rom_oneshot(m, tb, p.mask, p.s, ctrl, rn, hold, log, instant=instant)
        if s is None:
            return p
        new = Part(p.mask, s, OSC_ONESHOT)
        now = doc_rms(new)
        if ref is not None:
            loud = ref_full * 10 ** (want_db / 20) / max(now, 1e-12)
        else:
            loud = p.s.loudness * doc_rms(p) / max(now, 1e-12)
        new.s = replace(s, loudness=loud)
        tries.append((score_db(m, parts[:i] + [new] + parts[i + 1:], render_note, msrompcm.ATTACK_SCORE_S),
                      instant, new))
    sc, instant, new = min(tries, key=lambda t: t[0])
    before = score_db(m, parts, render_note, msrompcm.ATTACK_SCORE_S)
    whole = [score_db(m, ps, render_note) for ps in (parts, parts[:i] + [new] + parts[i + 1:])]
    bal = (f"against gen {parts.index(ref) + 1}: Munt {want_db:+.1f} dB, sampled part {was_db:+.1f} dB"
           if ref is not None else "alone: the sampled part's level")
    log(f"    {new.s.spec['name']:<15} rom one-shot: envelope attack {'instant' if instant else 'as the ROM'} "
        f"(first {msrompcm.ATTACK_SCORE_S} s {before:.2f} -> {', '.join(f'{x:.2f}' for x, *_ in tries)} dB), "
        f"whole note {whole[0]:.2f} -> {whole[1]:.2f} dB; level {bal}")
    return new


def doc_note(m: dict, parts: list[Part], key: int, hold: float = SCORE_HOLD, seconds: float = SCORE_SECONDS) -> np.ndarray:
    """The instrument of `parts` alone, one note rendered offline on the DOC (midisynth_render),
    at DOC_RATE, every generator at its own level (volumes from loudness, the loudest 127)."""
    from . import midisynth_render
    waves = unique([Wave("Silence", bytes([SILENCE]) * 256), *(w for p in parts for w in (p.s.attack, p.s.loop))])
    pages = allocate(waves, FIRST_PAGE, 255)
    inst = instrument(m["name"], parts, pages, max(p.s.loudness for p in parts), (pages["Silence"], 0, 0, 4, 0, 0))
    return midisynth_render.render_note(inst.raw, ram_image(waves, pages), key, hold, seconds)


def unique(waves: list[Wave]) -> list[Wave]:
    """`waves` without repeats by name: a whole ROM loop is a part's attack and its loop."""
    seen: dict[str, Wave] = {}
    for w in waves:
        if w.name in seen:
            if seen[w.name].data != w.data:
                raise ValueError(f"two waves named {w.name}")
            continue
        seen[w.name] = w
    return list(seen.values())


def _sample_parts(m: dict, design: str, ctrl: mt32rom.ControlRom, render_note, hold: float) -> list[Part]:
    if design == "single" or m["program"] >= 128:
        return [Part(0xF, sample_melodic(m, render_note, hold))]
    tb = ctrl.timbre_bytes(m["program"])
    t = mt32rom.Timbre.unpack(tb)

    def rn(program, key, hold, _tb):
        # smf2wav drops trailing silence too: a part that dies early still gets its full length
        x = render_note(program=0, key=key, hold=hold, timbre=_tb)
        return np.pad(x, (0, max(0, int((hold + PAD_S) * SR) - len(x))))

    out = []
    for i, mask in enumerate(parts_of(t)):
        part_tb = mt32rom.with_partials(tb, mask)
        pm = {**m, "name": f"{m['name'][:12]} {i + 1}"}
        out.append(Part(mask, sample_melodic(pm, lambda _tb=part_tb, **kw: rn(_tb=_tb, **kw), hold,
                                             f0=part_f0(t, mask, m["key"], saw_period=True))))
    loudest = max(p.s.loudness for p in out)
    return [p for p in out if p.s.loudness >= loudest * QUIET_PART] or out


GLIDE_CENTS = 10.0  # loop_layers: a whole ROM loop whose partial glides more than this stays `single`
BEAT_CENTS = 50     # partials detuned by less than this (folded to an octave) beat against each other


def beats(t: mt32rom.Timbre, parts: list[Part], key: int) -> bool:
    """Do two generators' partials beat: pitches within BEAT_CENTS of each other (or of an octave
    apart) but not equal? Then they must sum in one channel (msstereo)."""
    if len(parts) != 2:
        return False
    cents = 1200 * math.log2(part_f0(t, parts[0].mask, key) / part_f0(t, parts[1].mask, key))
    d = abs((cents + 600) % 1200 - 600)
    return 0.5 < d <= BEAT_CENTS


def score_db(m: dict, parts: list[Part], render_note, seconds: float = SCORE_SECONDS) -> float:
    """docsim2 distance (dB, lower is closer) of the instrument against Munt, mean over the
    sampled key and the song's quartile keys: each note rendered offline from a DOC RAM image
    holding only this instrument (midisynth_render), its level matched to Munt's."""
    from . import docsim2
    n, held = int(seconds * docsim2.DOC_RATE), slice(0, int(min(seconds, SCORE_HOLD) * docsim2.DOC_RATE))
    out = []
    for k in sorted({m["key"], *m.get("score_keys", [])}):
        ref = docsim2.to_doc_rate(render_note(program=m["program"], key=k, hold=SCORE_HOLD), SR)
        ref = np.pad(ref, (0, max(0, n - len(ref))))[:n]
        got = doc_note(m, parts, k)[:n]
        gain = np.sqrt(np.mean(ref[held] ** 2) / max(float(np.mean(got[held] ** 2)), 1e-12))
        d = docsim2.distance(docsim2.loudness_pattern(ref), docsim2.loudness_pattern(got * gain),
                             mod_weight=1.0, live_weight=0.2)
        out.append(docsim2.amp_db(d))
    return float(np.mean(out))


def alone_db(m: dict, mask: int, ctrl: mt32rom.ControlRom, render_note) -> float:
    """docsim2 distance (dB) of the partials in `mask` alone against the whole timbre, both
    Munt renders of the slot's key, held SCORE_HOLD, heard SCORE_SECONDS. Each is RMS-normalised,
    so a quiet generator alone scores far off: it sounds unlike the instrument."""
    from .audio import onset
    n = int(SCORE_SECONDS * docsim2.DOC_RATE)

    def pattern(x):
        x = docsim2.to_doc_rate(x, SR)
        x = x[onset(x):]
        return docsim2.loudness_pattern(np.pad(x, (0, max(0, n - len(x))))[:n])
    k = m["key"]
    full = pattern(render_note(program=m["program"], key=k, hold=SCORE_HOLD))
    part = pattern(render_note(program=0, key=k, hold=SCORE_HOLD, timbre=mt32rom.with_partials(ctrl.timbre_bytes(m["program"]), mask)))
    return docsim2.amp_db(docsim2.distance(full, part, mod_weight=1.0, live_weight=0.2))


def hybrid_parts(m: dict, ctrl: mt32rom.ControlRom, render_note, hold: float, log=print, rom_pcm=None,
                 rom_loops=None, rom_attacks: bool = False, rom_oneshots: bool = False,
                 whole_loops: bool = False, tails: bool = False, quiet_layers: bool = False,
                 loop_layers: bool = False) -> tuple[list[Part], bool]:
    """Design `hybrid` (trial `pairs-hybrid`): (parts, keep both generators on one side).
    A pairs sound whose generators beat stays pairs, together. One where either generator
    alone is odd (alone_db above ODD_ALONE_DB: lopsided sounds, the quiet generator 14-27 dB
    down) becomes `single` (the whole sound in generator 1, copied to generator 2 by msstereo,
    so it pans as the MT-32 does), unless it has a ROM attack (stays pairs, together). Else
    split pairs.

    `loop_layers` (`rom_loop_layers`, plans/midisynth-rom-all.md R1b): a whole ROM loop
    (msrompcm.rom_loop `whole`) counts as a ROM attack, so its sound stays pairs, together,
    instead of `single`: generator 1 the render without that partial, generator 2 the ROM
    loop, both on the nearer side (the in-between pan is lost), unless the loop's partial glides
    more than GLIDE_CENTS (msrompcm.glide_cents): the loop would freeze it. MI1: MI160's Fantasy,
    p3 wave 51, taken (0 c); MI162's Ice Rain, p3 PCM 106, refused (816.5 c)."""
    pairs = sample_parts(m, "pairs", ctrl, render_note, hold, rom_pcm, log, rom_loops, rom_attacks, rom_oneshots,
                         whole_loops, tails, quiet_layers)
    if len(pairs) != 2 or m["program"] >= 128:
        return pairs, False
    if beats(mt32rom.Timbre.unpack(ctrl.timbre_bytes(m["program"])), pairs, m["key"]):
        log(f"    {m['name']:<12} hybrid: pairs, beating: together")
        return pairs, True
    ds = [alone_db(m, p.mask, ctrl, render_note) for p in pairs]
    got = ", ".join(f"gen {i + 1} alone {d:.1f} dB" for i, d in enumerate(ds))
    if max(ds) <= ODD_ALONE_DB:
        log(f"    {m['name']:<12} hybrid: pairs, split ({got})")
        return pairs, False
    if any(p.osc in (msrompcm.OSC_BOTH, OSC_ONESHOT) for p in pairs):
        log(f"    {m['name']:<12} hybrid: pairs with a ROM attack, together ({got})")
        return pairs, True
    if loop_layers:
        tb = ctrl.timbre_bytes(m["program"])
        for p in pairs:
            if not is_whole_loop(p):
                continue
            glide = msrompcm.glide_cents(tb, p.s.rom_partials[0], m["key"], hold, ctrl)
            if glide <= GLIDE_CENTS:
                log(f"    {m['name']:<12} hybrid: pairs with a whole ROM loop, together ({got}; it glides {glide:.1f} c)")
                return pairs, True
            log(f"    {m['name']:<12} hybrid: whole ROM loop refused: its partial glides {glide:.1f} c, the loop can't")
    log(f"    {m['name']:<12} hybrid: single ({got})")
    return sample_parts(m, "single", ctrl, render_note, hold, rom_pcm, log), False


def is_whole_loop(p: Part) -> bool:
    """Does `p` play a whole ROM loop (msrompcm.rom_loop `whole`: its attack is its loop)?"""
    return p.s.attack.name == p.s.loop.name


def choose_parts(m: dict, design: str, ctrl: mt32rom.ControlRom, render_note, hold: float,
                 log=print, rom_pcm=None, rom_loops=None, rom_attacks: bool = False,
                 together: set | None = None, rom_oneshots: bool = False, whole_loops: bool = False,
                 tails: bool = False, quiet_layers: bool = False, loop_layers: bool = False) -> list[Part]:
    """The parts for a slot: the design's, or for `best` whichever of single and pairs scores
    closer to Munt (score_db), or for `hybrid` hybrid_parts' (the slot added to `together` when
    its generators must share a side)."""
    if design == "hybrid":
        parts, one_side = hybrid_parts(m, ctrl, render_note, hold, log, rom_pcm, rom_loops, rom_attacks, rom_oneshots,
                                       whole_loops, tails, quiet_layers, loop_layers)
        if one_side and together is not None:
            together.add(m["slot"])
        return parts
    if design != "best":
        return sample_parts(m, design, ctrl, render_note, hold, rom_pcm, log, rom_loops, rom_attacks, rom_oneshots,
                            whole_loops, tails, quiet_layers)
    single = sample_parts(m, "single", ctrl, render_note, hold, rom_pcm, log)
    pairs = sample_parts(m, "pairs", ctrl, render_note, hold, rom_pcm, log, rom_loops, rom_attacks, rom_oneshots,
                         whole_loops, tails, quiet_layers)
    if len(pairs) == 1 and pairs[0].mask == single[0].mask:
        return single
    a, b = score_db(m, single, render_note), score_db(m, pairs, render_note)
    log(f"    {m['name']:<12} single {a:6.2f} dB, pairs {b:6.2f} dB -> {'pairs' if b < a else 'single'}")
    return pairs if b < a else single


ZONE_DB = 1.0       # key_zones: a zone holds keys whose ROM level stays within this of its first key's (per generator)
ZONE_CENTS = 3.0    # ... and whose ROM pitch error stays within this (per oscillator playing a ROM partial)


@dataclass
class KeyZone:
    """One key zone of a slot (key_zones): the keys below `top`; each generator's oscillators'
    levels (A, B: dB against the slot key) and tuning corrections (cents; None: none)."""
    top: int
    levels: list[tuple[float, float]]
    cents: list[tuple[float | None, float | None]]


def key_zones(m: dict, parts: list[Part], ctrl: mt32rom.ControlRom, log=print) -> list[KeyZone]:
    """Key zones for slot `m` (`rom_key_zones`, plans/midisynth-rom-all.md R3), from the keys
    the song plays (`key_counts`):
    - level: the TVA's key bias (mt32tva.basic_amp, 0.376 dB a unit) at each key against the
      slot key, per oscillator: one that plays a ROM partial straight takes that partial's, the
      other oscillator of a ROM attack (OscConfig 1: the synth loop) the generator's other
      partials', and a sampled oscillator the mean of the generator's partials;
    - pitch: for an oscillator that plays a PCM partial straight from the ROM
      (Melodic.rom_partials), the LA32's own pitch at each key against MIDI Synth's equal-
      tempered transposition from the slot key: the step's 8-bit truncation and keyfollow
      (la32pcm.step, mt32tvp.base_pitch; docs/iigs-midisynth.md "ROM pitch per key").
    Each zone plays its keys' note-weighted mean. The zones: the fewest that leave every key
    within ZONE_DB and ZONE_CENTS of its zone's; if midisynth.WAVELISTS aren't enough, that
    many with the least note-weighted squared miss (in tolerances): both by dynamic programming."""
    from . import la32pcm, mt32tvp
    from .midisynth import WAVELISTS
    key = m["key"]
    counts = m.get("key_counts") or {key: 1}
    tb = ctrl.timbre_bytes(m["program"])
    t, table = mt32rom.Timbre.unpack(tb), ctrl.pcm_table()
    qs = {q.index: q for q in t.partials}

    def amp(i: int, k: int) -> int:
        return mt32tva.basic_amp(mt32tva.Tva.unpack(la32pcm.partial_bytes(tb, i)), k, m.get("velocity", REF_VELOCITY))

    def rom_cents(i: int, k: int) -> float:
        r = la32pcm.partial_bytes(tb, i)
        return 1200 * math.log2(int(la32pcm.step(mt32tvp.base_pitch(mt32tvp.TvpParams.unpack(r), k,
                                                                     table[qs[i].wave].pitch))))

    def osc_partials(p: Part, o: int) -> list[int]:
        mine = [i for i in range(4) if (p.mask >> i) & 1]
        if p.s.rom_partials[o] is not None:
            return [p.s.rom_partials[o]]
        if p.s.rom_partials[1 - o] is not None and p.osc == msrompcm.OSC_BOTH:
            return [i for i in mine if i != p.s.rom_partials[1 - o]] or mine
        return mine

    def level(p: Part, k: int) -> tuple[float, float]:
        return tuple(float(np.mean([mt32tva.AMP_DB * (amp(i, k) - amp(i, key)) for i in osc_partials(p, o)]))
                     for o in (0, 1))

    def corr(i: int | None, k: int) -> float | None:
        return None if i is None else rom_cents(i, k) - rom_cents(i, key) - (k - key) * 100

    def metrics(k: int) -> tuple[list[float], list[tuple]]:
        return [level(p, k) for p in parts], [tuple(corr(i, k) for i in p.s.rom_partials) for p in parts]

    keys = sorted(counts)
    got = {k: metrics(k) for k in keys}
    flat = lambda k: [*(v for lv in got[k][0] for v in lv), *(c for cs in got[k][1] for c in cs if c is not None)]
    tols = np.array([ZONE_DB] * (2 * len(parts)) + [ZONE_CENTS] * (len(flat(keys[0])) - 2 * len(parts)))
    x = np.array([flat(k) for k in keys]) / tols                  # in tolerances
    w = np.array([counts[k] for k in keys], dtype=float)
    n = len(keys)
    # each run of keys i..j as one zone: its note-weighted mean, and the worst / weighted squared miss
    worst, cost = np.zeros((n, n)), np.zeros((n, n))
    for i in range(n):
        for j in range(i, n):
            mu = w[i:j + 1] @ x[i:j + 1] / w[i:j + 1].sum()
            d = x[i:j + 1] - mu
            worst[i, j] = float(np.abs(d).max()) if d.size else 0.0
            cost[i, j] = float(w[i:j + 1] @ (d ** 2).sum(axis=1))
    # the fewest zones with every key within its tolerances; else WAVELISTS zones, least cost
    INF = float("inf")
    best = [[(INF, None)] * (n + 1) for _ in range(WAVELISTS + 1)]   # best[z][j]: keys[:j] in z zones
    best[0][0] = (0.0, None)
    fits = False
    for z in range(1, WAVELISTS + 1):
        for j in range(1, n + 1):
            best[z][j] = min(((best[z - 1][i][0] + (0.0 if worst[i, j - 1] <= 1 + 1e-9 else INF), i)
                              for i in range(j) if best[z - 1][i][0] < INF), default=(INF, None))
        if best[z][n][0] < INF:
            fits, nz = True, z
            break
    if not fits:
        for z in range(1, WAVELISTS + 1):
            for j in range(1, n + 1):
                best[z][j] = min(((best[z - 1][i][0] + cost[i, j - 1], i) for i in range(j)
                                  if best[z - 1][i][0] < INF), default=(INF, None))
        nz = WAVELISTS if n >= WAVELISTS else n
    cuts, j = [], n
    for z in range(nz, 0, -1):
        i = best[z][j][1]
        cuts.append((i, j))
        j = i
    groups = [keys[i:j] for i, j in reversed(cuts)]
    zones = []
    for gi, g in enumerate(groups):
        wg = np.array([counts[k] for k in g], dtype=float)
        mean = lambda xs: float(np.dot(wg, xs) / wg.sum())
        levels = [tuple(mean([got[k][0][j][o] for k in g]) for o in (0, 1)) for j in range(len(parts))]
        cents = [tuple(None if got[g[0]][1][j][o] is None else mean([got[k][1][j][o] for k in g]) for o in (0, 1))
                 for j in range(len(parts))]
        zones.append(KeyZone(groups[gi + 1][0] if gi + 1 < len(groups) else 128, levels, cents))
    zones[-1].top = 127 if zones[-1].top == 128 else zones[-1].top
    # what's left: each key's level and pitch against its zone's (the worst, over the song's keys)
    zflat = lambda z: [*(v for lv in z.levels for v in lv), *(c for cs in z.cents for c in cs if c is not None)]
    nl = 2 * len(parts)
    off = [(abs(a - b), i < nl) for gi, g in enumerate(groups) for k in g
           for i, (a, b) in enumerate(zip(flat(k), zflat(zones[gi])))]
    worst_db = max((d for d, lv in off if lv), default=0.0)
    worst_c = max((d for d, lv in off if not lv), default=0.0)
    log(f"    {m.get('name', ''):<12} key zones: {zones_text(zones)}; left within {worst_db:.1f} dB, {worst_c:.1f} c"
        + ("" if fits else f" (more than {WAVELISTS} zones needed: least note-weighted miss)"))
    return zones


def zones_text(zones: list[KeyZone]) -> str:
    lo, out = 0, []
    for z in zones:
        hi = z.top - 1 if z.top < 127 else 127
        cs = [f"{c:+.1f}" for cc in z.cents for c in cc if c is not None]
        lv = [f"{a:+.1f}" if abs(a - b) < 0.05 else f"{a:+.1f},{b:+.1f}" for a, b in z.levels]
        out.append(f"{lo}-{hi} {'/'.join(lv)} dB" + (f" {'/'.join(cs)} c" if cs else ""))
        lo = z.top
    return "; ".join(out)


def instrument(name: str, parts: list[Part], pages: dict[str, int], loudest: float, silence: tuple,
               zones: list[KeyZone] | None = None) -> Instrument:
    """The slot's InstrumentRec: a generator per part. `zones` (key_zones): one wavelist per
    zone, sharing the waves, each with its generators' volumes and its ROM oscillators'
    tunings moved by the zone's levels and cents (the instrument scaled down if a volume would
    pass 127; real_levels renormalises every zone anyway)."""
    zones = zones or [KeyZone(127, [(0.0, 0.0)] * len(parts), [(None, None)] * len(parts))]
    vols = [[[_volume(p.s.loudness, loudest) * 10 ** (z.levels[j][o] / 20) for o in (0, 1)] for z in zones]
            for j, p in enumerate(parts)]
    over = max(v for g in vols for z in g for v in z) / 127
    gens = []
    for j, p in enumerate(parts):
        s = p.s
        ta = dt.tuning_for(s.rate, s.spec["key"], s.attack.size_code)
        # the loop's `loop_cycles` nominal cycles in its bytes, at any size (widened)
        tl = dt.tuning_for(440 * len(s.loop.data) / s.loop_cycles, 69, s.loop.size_code)
        wls = []
        for zi, z in enumerate(zones):
            va, vb = (max(1, min(127, round(v / max(over, 1.0)))) if v > 0 else 0 for v in vols[j][zi])
            ca, cb = z.cents[j]
            a = (pages[s.attack.name], s.attack.size_code, va, *dt.encode(ta + (ca or 0.0) / 1200))
            b = silence if p.osc == OSC_ONESHOT else (pages[s.loop.name], s.loop.size_code, vb,
                                                      *dt.encode(tl + (cb or 0.0) / 1200))
            wls.append(wavelist(z.top, p.osc, a, b))
        gens.append((s.env, wls))
    if len(gens) == 1:
        gens.append((GEN2_OFF, [wavelist(z.top, OSC_FREE, silence, silence) for z in zones]))
    return Instrument.build(name, gens[0], gens[1])


REF_VELOCITY = 100          # the velocity a sound is sampled at (the bank's level reference)
RELEASE_TAIL_DB = -40.0     # rom_release_tails: releases fade this far under the note-off level (level 1 of ~100)


def at_velocity(m: dict, render_note, hold: float, choose) -> list[Part]:
    """`choose(render_note)` (choose_parts) with every render at the sound's own `velocity`
    (`rom_median_velocity`, plans/midisynth-rom-all.md R4a), its parts' loudness scaled back to
    REF_VELOCITY's: the bank's volumes and MIDI Synth's velocity gain take that as their
    reference, so a note's level still comes from its velocity once, and only the sound's shape
    follows the render's (Munt's TVA times, partial balance and TVF at that velocity)."""
    vel = m.get("velocity", REF_VELOCITY)
    if vel == REF_VELOCITY:
        return choose(render_note)
    parts = choose(lambda **kw: render_note(**{"velocity": vel, **kw}))
    frames = lambda x: x[:len(x) // 1024 * 1024].reshape(-1, 1024)
    peak = lambda x: float(np.sqrt(np.max(np.mean(frames(x) ** 2, axis=1))))
    ratio = (peak(render_note(program=m["program"], key=m["key"], hold=hold))
             / max(peak(render_note(program=m["program"], key=m["key"], hold=hold, velocity=vel)), 1e-9))
    return [Part(p.mask, replace(p.s, loudness=p.s.loudness * ratio), p.osc) for p in parts]


def build(spec: dict, design: str, ctrl: mt32rom.ControlRom, smf2wav: Path, roms: Path, cache: Path, log=print,
          rom_pcm=None, stereo_render: dict[int, int] | None = None, detuned: bool = False, dry: bool = False,
          rom_loops=None, rom_attacks: bool = False, rom_oneshots: bool = False, whole_loops: bool = False,
          tails: bool = False, quiet_layers: bool = False, zoned: bool = False, loop_layers: bool = False,
          singles: set[int] | frozenset[int] = frozenset()):
    """(Bank, WaveBank, program -> slot, rhythm key -> [slot, key]); as mt32bank.build, with
    the instrument design chosen. `rom_pcm`: take the envelopes from the ROM (rom_enveloped).
    `stereo_render`: slot -> CC10 of the slots sampled from Munt's stereo render instead
    (msstereorender: generator 1 the left channel, generator 2 the right). `detuned`: of
    those, the ones whose partials beat play two detuned one-cycle loops a side (msdetuned),
    the others one-cycle loops only. `dry`: sample Munt's LA32 output without the reverb's
    wet leak (munt.render dry, docs/mt32-rom.md "Dry renders"). `rom_loops`: the PCM ROM's
    samples, for looped PCM parts' loops from the ROM (msrompcm). `rom_attacks`: PCM one-shot +
    synth parts as OscConfig 1 (msrompcm.rom_attack; needs rom_pcm). `rom_oneshots`: lone PCM
    one-shot parts played whole (msrompcm.rom_oneshot; needs rom_pcm). `whole_loops`: looped PCM
    parts with no exact short period play the whole ROM loop (msrompcm.rom_loop; needs rom_loops). `tails`: longer tails
    for a generator that ends while another sustains (rom_enveloped; needs rom_pcm). `quiet_layers`:
    a PCM one-shot with only quiet PCM partials beside it plays as a lone one-shot (oneshot_part).
    `zoned`: each melodic slot in key zones with the ROM's level and pitch per key (key_zones).
    `loop_layers` (design `hybrid`): a sound with a whole ROM loop stays pairs, together (hybrid_parts).
    `singles` (msshare): slots whose two-generator sound also gets its `single` design, for a
    shared slot; its waves take DOC RAM beside the slot's own.

    Returns (bank, wave bank, program -> slot, rhythm key -> [slot, key], drum seconds, beating
    slots, one-generator forms: slot -> its sound in generator 1 alone, for every melodic slot
    in one generator and every one of `singles`)."""
    render_note = lambda **kw: render(smf2wav, roms, cache, dry=dry, **kw)
    hold = spec.get("hold_seconds", 2.0)
    stereo_render = stereo_render or {}
    together: set[int] = set()
    melodic = {m["slot"]: at_velocity(m, render_note, hold, lambda rn, m=m: choose_parts(
                   m, design, ctrl, rn, hold, log, rom_pcm, rom_loops, rom_attacks, together, rom_oneshots,
                   whole_loops, tails, quiet_layers, loop_layers))
               for m in spec["melodic"] if m["slot"] not in stereo_render}
    for m in spec["melodic"]:
        if m["slot"] in melodic:
            melodic[m["slot"]] = [p if p.osc == OSC_ONESHOT else Part(p.mask, widened(p.s, m["low_key"]), p.osc)
                                  for p in melodic[m["slot"]]]
            sizes = [len(p.s.loop.data) for p in melodic[m["slot"]] if p.osc != OSC_ONESHOT]
            if any(n > LOOP_BYTES for n in sizes):
                log(f"    {m['name']:<12} wide loops: {' + '.join(map(str, sizes))} bytes (lowest key {m['low_key']})")
    single = {m["slot"]: [Part(p.mask, widened(p.s, m["low_key"]), p.osc) for p in at_velocity(
                  m, render_note, hold, lambda rn, m=m: sample_parts(m, "single", ctrl, rn, hold, rom_pcm, log))]
              for m in spec["melodic"] if m["slot"] in singles and len(melodic.get(m["slot"], [])) == 2}
    kits, drum_list = kit_layouts([sample_drum(d, render_note) for d in spec["drum"]], log)
    silence_wave = Wave("Silence", bytes([SILENCE]) * 256)
    waves = [silence_wave, *(w for ps in [*melodic.values(), *single.values()] for p in ps
                             for w in ((p.s.attack,) if p.osc == OSC_ONESHOT else (p.s.attack, p.s.loop))),
             *(z.wave for z in drum_list)]
    waves = unique(waves)
    reserve = spec.get("reserve_pages", 0)
    sr_entries = [m for m in spec["melodic"] if m["slot"] in stereo_render]
    groups = msdetuned.chosen(sr_entries, stereo_render, ctrl, render_note, hold, log) if detuned else {}
    det = msdetuned.build_slots([m for m in sr_entries if m["slot"] in groups], groups, stereo_render, ctrl,
                                render_note, hold, log)
    waves += [w for snd in det.values() for w in snd.waves]
    sr = msstereorender.build_slots([m for m in sr_entries if m["slot"] not in groups], stereo_render, ctrl,
                                    render_note, hold, [len(w.data) for w in waves], FIRST_PAGE, 255 - reserve, log,
                                    long_loops=not detuned)
    waves += [w for snd in sr.values() for w in snd.waves]
    pages = allocate(waves, FIRST_PAGE, 255 - reserve)
    used = sum(w.pages for w in waves)
    loudest = max([p.s.loudness for ps in [*melodic.values(), *single.values()] for p in ps] + [z.loudness for z in drum_list]
                  + [snd.loudness for snd in sr.values()] + [snd.loudness for snd in det.values()])
    silence = (pages[silence_wave.name], 0, 0, 4, 0, 0)
    insts = [Instrument("", bytes(INSTRUMENT_SIZE)) for _ in range(INSTRUMENTS)]
    beating = {m["slot"] for m in spec["melodic"] if m["slot"] in melodic and m["program"] < 128 and beats(
        mt32rom.Timbre.unpack(ctrl.timbre_bytes(m["program"])), melodic[m["slot"]], m["key"])} | together
    programs: dict[int, int] = {}
    drums: dict[int, list[int]] = {}
    forms: dict[int, Instrument] = {}
    for m in spec["melodic"]:
        programs.update(dict.fromkeys(m["covers"], m["slot"]))
        if m["slot"] in sr:
            insts[m["slot"]] = sr[m["slot"]].instrument(pages, loudest)
            continue
        if m["slot"] in det:
            insts[m["slot"]] = det[m["slot"]].instrument(pages, loudest, silence)
            continue
        zones = key_zones(m, melodic[m["slot"]], ctrl, log) if zoned and m["program"] < 128 else None
        insts[m["slot"]] = instrument(m["name"], melodic[m["slot"]], pages, loudest, silence, zones)
        if len(melodic[m["slot"]]) == 1:
            forms[m["slot"]] = insts[m["slot"]]
        elif m["slot"] in single:
            ps = single[m["slot"]]
            forms[m["slot"]] = instrument(m["name"], ps, pages, loudest, silence,
                                          key_zones(m, ps, ctrl, log) if zoned and m["program"] < 128 else None)
            log(f"    slot {m['slot']:2d} {m['name']:<12} single form for sharing: partials {ps[0].mask:04b} ({ps[0].s.loudness:.3f})")
        log(f"    slot {m['slot']:2d} {m['name']:<12} key {m['key']}: "
            + ", ".join(f"gen {i + 1} partials {p.mask:04b} ({p.s.loudness:.3f})" for i, p in enumerate(melodic[m["slot"]])))
    for slot, layout in kits.items():
        insts[slot], _, _ = kit_instrument(slot, layout, pages, lambda z: _volume(z.loudness, loudest), silence, drums)
    drum_seconds = {tuple(drums[c]): z.seconds for z in drum_list for c in z.offsets if c in drums}
    log(f"    DOC RAM: {used} pages of {256 - FIRST_PAGE - reserve}")
    bank = Bank(f"{spec['bank']}.WAV", INSTRUMENTS, insts)
    wb = WaveBank({pages[w.name]: (w.name[:15], w.size_code) for w in waves}, ram_image(waves, pages))
    return bank, wb, programs, drums, drum_seconds, beating, forms


def sharp_kits(bank: Bank, slots=KIT_SLOTS) -> None:
    """Kits whose note-off ends the sound at once (release rates 31): a kit's single envelope
    decays over its longest sample, so with its usual release every hit held its voice that
    long. msthin then ends each hit when its own sample does."""
    for slot in slots:
        raw = bytearray(bank.instruments[slot].raw)
        if any(raw):
            raw[9] = raw[11] = raw[12] = 31               # Release1/2 rates, Release3 rate
            bank.instruments[slot] = Instrument(bank.instruments[slot].name, bytes(raw))


def channel_pans(mf: mido.MidiFile) -> dict[int, int]:
    """Each channel's pan (CC10, MT-32 sense): its first CC10, else the MT-32 power-on pan of
    its part (channels 2-9), else centre. MI1 never moves a channel's pan."""
    pans: dict[int, int] = {}
    for tr in mf.tracks:
        for m in tr:
            if m.type == "control_change" and m.control == 10:
                pans.setdefault(m.channel, m.value)
    return {ch: pans.get(ch, mt32.default_pan(ch) if 1 <= ch <= 8 else 64) for ch in range(16)}


def _combine(values: list[float], rule: str) -> float:
    """One pan share from many: the mean ("mean", one song's notes weighted by their number) or
    the most common one ("mode", a bank shared by every song; ties go to the first seen)."""
    if rule == "mode":
        return collections.Counter(values).most_common(1)[0][0]
    return sum(values) / len(values)


def stereo_bank(bank: Bank, songs: list[tuple[list, dict, dict[int, int]]], programs: dict[int, int],
                drums: dict[int, list[int]], ctrl: mt32rom.ControlRom, rule: str = "mean",
                beating: frozenset | set = frozenset(), together: bool = False) -> dict[int, list[float]]:
    """Place every instrument of `bank` as the MT-32 pans it (msstereo.py): a melodic slot at
    its channels' pan, a kit zone at its rhythm keys', over every song's notes
    (`songs`: notes, channel -> program, channel -> pan), combined by `rule` (_combine).
    `together`: every pairs instrument on one side (msstereo pairs_together); centred ones
    alternate left, right, ... in slot order.
    Returns slot -> left shares (one per zone for kits), for the log."""
    weights: dict[int, list[float]] = {}
    kit_hits: dict[int, dict[int, list[float]]] = {}
    for notes, chan_prog, pans in songs:
        for n in notes:
            if n.channel == mt32.RHYTHM_CHANNEL:
                hit = drums.get(n.key)
                if hit and 24 <= n.key <= 108:
                    slot, key = hit
                    kit_hits.setdefault(slot, {}).setdefault(key, []).append(msstereo.left_share(ctrl.rhythm_key(n.key)[2]))
                continue
            slot = programs.get(program_of(n, chan_prog))
            if slot is not None:
                weights.setdefault(slot, []).append(msstereo.cc10_left(pans[n.channel]))
    out: dict[int, list[float]] = {}
    centred = 0
    for slot, ls in sorted(weights.items()):
        out[slot] = [_combine(ls, rule)]
        side = msstereo.LEFT
        if together and out[slot][0] == 0.5 and not msstereo.gen2_silent(bank.instruments[slot].raw):
            side = (msstereo.LEFT, msstereo.RIGHT)[centred % 2]
            centred += 1
        bank.instruments[slot] = msstereo.place(bank.instruments[slot], out[slot][0], together or slot in beating, side)
    for slot, by_key in kit_hits.items():
        inst = bank.instruments[slot]
        shares = []
        for i in range(len(msstereo._used(inst.raw, 0))):
            ls = [l for k, v in by_key.items() if inst.zone_index(k) == i for l in v]
            shares.append(_combine(ls, rule) if ls else 0.5)
        out[slot] = shares
        bank.instruments[slot] = msstereo.place(inst, shares)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    games.add_argument(ap)
    ap.add_argument("inputs", nargs="+", type=Path, help="the game's MT-32 MIDI files")
    ap.add_argument("-o", "--out-dir", type=Path, required=True)
    ap.add_argument("--design", choices=DESIGNS, default="single")
    ap.add_argument("--thin", action="store_true",
                    help="thin each sequence to MIDI Synth's 7 voices (msthin.py) so it never steals")
    ap.add_argument("--rom-median-velocity", action="store_true",
                    help="trial: sample each sound (renders, ROM envelopes, key zones) at its median velocity in "
                         "the song instead of 100, its level kept at 100's (plans/midisynth-rom-all.md R4a)")
    ap.add_argument("--rom-release-tails", action="store_true",
                    help="trial: each ROM envelope's release in three segments following the MT-32's fade to "
                         f"{RELEASE_TAIL_DB:.0f} dB, instead of one to 0 timed to -20 dB (plans/midisynth-polyphony.md)")
    ap.add_argument("--share-layers", action="store_true",
                    help="trial: two parts' notes struck together share one voice, one generator each (msshare.py)")
    ap.add_argument("--share-chords", action="store_true",
                    help="trial: two notes of one part's chord share one voice, one generator each (msshare.py)")
    ap.add_argument("--drop-doubled", action="store_true",
                    help="with --thin, trial: a note whose pitch class others already sound gives way first (msthin rule D)")
    ap.add_argument("--stereo", action="store_true",
                    help="pan each instrument and kit zone as the MT-32 does, for a stereo card (msstereo.py)")
    ap.add_argument("--keep-beating", action="store_true",
                    help="with --stereo: a pairs instrument whose partials beat stays on one side (msstereo.place)")
    ap.add_argument("--pairs-together", action="store_true",
                    help="with --stereo: every pairs instrument keeps both generators on one side (msstereo.place)")
    ap.add_argument("--doc-volume", action="store_true",
                    help="remap wavelist volumes through the real DOC's measured volume curve (msvolume.py)")
    ap.add_argument("--real-levels", action="store_true",
                    help="trial: carry every note's level in its velocity, through the real DOC's measured curve "
                         "(msvolume.real_levels; instead of --doc-volume)")
    ap.add_argument("--stereo-render", action="store_true",
                    help="sample each melodic sound not panned hard from Munt's stereo render: generator 1 the left "
                         "channel, generator 2 the right, long loops for sounds that beat (msstereorender.py)")
    ap.add_argument("--detuned", action="store_true",
                    help="with --stereo-render: a sound whose partials beat plays two detuned one-cycle loops a side "
                         "(msdetuned.py); the others one-cycle loops only")
    ap.add_argument("--rom-envelope", action="store_true",
                    help="take each generator's envelope from the MT-32 ROM's TVA data, not the render (mt32tva.py)")
    ap.add_argument("--dry", action="store_true",
                    help="sample Munt's LA32 output without the reverb's wet leak (munt.render dry)")
    ap.add_argument("--rom-loops", action="store_true",
                    help="pairs: a part that is one looped PCM wave plays its loop from the PCM ROM (msrompcm.py)")
    ap.add_argument("--rom-attacks", action="store_true",
                    help="pairs (with --rom-envelope): a PCM one-shot + synth part plays both at once (OscConfig 1, msrompcm.py)")
    ap.add_argument("--rom-oneshots", action="store_true",
                    help="pairs (with --rom-envelope): a lone PCM one-shot part plays it whole, once (OscConfig 2, msrompcm.py)")
    ap.add_argument("--rom-whole-loops", action="store_true",
                    help="with --rom-loops: a looped PCM part with no exact short period plays its whole ROM loop "
                         "(msrompcm.rom_loop)")
    ap.add_argument("--rom-tails", action="store_true",
                    help="with --rom-envelope: a generator that ends while another sustains fades to -40 dB of its "
                         "peak, not -20 (msbank.rom_enveloped)")
    ap.add_argument("--rom-key-zones", action="store_true",
                    help="each melodic slot in key zones carrying the ROM's level (TVA key bias) and pitch (LA32 step) "
                         "per key (msbank.key_zones)")
    ap.add_argument("--rom-quiet-layers", action="store_true",
                    help="with --rom-oneshots: a PCM one-shot whose other PCM partials are all quiet plays as a lone "
                         "one-shot (msbank.oneshot_part)")
    ap.add_argument("--rom-loop-layers", action="store_true",
                    help="design hybrid, with --rom-whole-loops: a sound with a whole ROM loop stays pairs on one side "
                         "instead of single (msbank.hybrid_parts)")
    ap.add_argument("--spec", type=Path, help="MT-32 sounds (default the game's mt32sounds.toml)")
    ap.add_argument("--smf2wav", type=Path, default=Path("vendor/munt/bin/mt32emu-smf2wav"))
    ap.add_argument("--roms", type=Path, default=Path("original files/mt-32 roms"))
    ap.add_argument("--cache", type=Path, default=Path("build/cache/mt32samples"))
    args = ap.parse_args(argv)
    if args.real_levels and args.doc_volume:
        ap.error("--real-levels replaces --doc-volume")
    if args.rom_whole_loops and not args.rom_loops:
        ap.error("--rom-whole-loops needs --rom-loops")
    if args.rom_quiet_layers and not (args.rom_oneshots and args.rom_envelope):
        ap.error("--rom-quiet-layers needs --rom-oneshots and --rom-envelope")
    if args.rom_loop_layers and not (args.rom_whole_loops and args.design == "hybrid"):
        ap.error("--rom-loop-layers needs --rom-whole-loops and --design hybrid")
    if args.rom_release_tails and not args.rom_envelope:
        ap.error("--rom-release-tails needs --rom-envelope")
    if args.rom_median_velocity and args.stereo_render:
        ap.error("--rom-median-velocity doesn't reach --stereo-render's slots")
    if (args.share_layers or args.share_chords or args.drop_doubled) and not args.thin:
        ap.error("--share-layers, --share-chords and --drop-doubled need --thin")
    if (args.share_layers or args.share_chords) and (args.stereo_render or args.doc_volume):
        ap.error("--share-* doesn't handle --stereo-render or --doc-volume")
    if args.rom_tails and not args.rom_envelope:
        ap.error("--rom-tails needs --rom-envelope")
    if args.detuned and not args.stereo_render:
        ap.error("--detuned needs --stereo-render")
    game = games.load(args.game)
    shared = sounds.load(args.spec or game.config("mt32sounds.toml"), bank=game.label)
    ctrl = mt32rom.read_control(args.roms / "MT32_Control.ROM")
    rom_pcm = None
    if args.rom_envelope:
        rom_pcm = mt32rom.read_pcm(args.roms / "mt32_pcm.rom")
        mt32tva.use_rom(ctrl)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for path in args.inputs:
        sid = path.stem.split("-")[0]
        name = f"{game.prefix}{sid}"
        notes, chan_prog = read_notes(path)[:2]
        spec = song_spec(shared, notes, chan_prog, name, median_velocity=args.rom_median_velocity,
                         release_db=RELEASE_TAIL_DB if args.rom_release_tails else None)
        print(f"{name}: {len(spec['melodic'])} sounds, {len(spec['drum'])} drums ({args.design}{', ROM envelopes' if args.rom_envelope else ''}{', dry' if args.dry else ''})")
        pans = channel_pans(mido.MidiFile(path))
        sr_slots = msstereorender.chosen(spec, notes, chan_prog, pans) if args.stereo_render else {}

        def make(singles: frozenset[int]):
            """The bank and sequence up to the keys' fit, with the log lines (a second pass with
            `singles` may replace them)."""
            log: list[str] = []
            say = log.append
            placed: dict[int, list[float]] = {}
            bank, wb, programs, drums, drum_seconds, beating, forms = build(
                spec, args.design, ctrl, args.smf2wav, args.roms, args.cache, rom_pcm=rom_pcm, stereo_render=sr_slots,
                detuned=args.detuned, dry=args.dry,
                rom_loops=mt32rom.read_pcm(args.roms / "mt32_pcm.rom") if args.rom_loops else None,
                rom_attacks=args.rom_attacks, rom_oneshots=args.rom_oneshots, whole_loops=args.rom_whole_loops,
                tails=args.rom_tails, quiet_layers=args.rom_quiet_layers, zoned=args.rom_key_zones,
                loop_layers=args.rom_loop_layers, singles=singles, log=say)
            if args.thin:
                sharp_kits(bank)
            if args.stereo:
                kept = {sl: bank.instruments[sl] for sl in sr_slots}    # placed by their own render
                placed = stereo_bank(bank, [(notes, chan_prog, pans)], programs, drums, ctrl,
                                     beating=beating if args.keep_beating or args.design == "hybrid" else set(),
                                     together=args.pairs_together)
                for sl, inst in kept.items():
                    bank.instruments[sl] = inst
                say(("    pairs kept on one side: " if args.keep_beating or args.design == "hybrid" else "    beating pairs (not kept together): ") + (", ".join(bank.instruments[sl].name.strip() for sl in sorted(beating)) or "none"))
                say("    stereo (left share): " + ", ".join(
                    f"{bank.instruments[sl].name.strip() or sl} " + "/".join(f"{l:.2f}" for l in ls) for sl, ls in sorted(placed.items())))
            if args.doc_volume:
                msvolume.remap_bank(bank)
            first = min(programs.values(), default=1)
            bmap = BankMap(name, f"{name}.BNK", KIT_SLOTS[0], first, programs, drums, f"{name}.WAV")
            seq, rep = convert(mido.MidiFile(path), bmap, {}, bank, title=game.song_title(sid))
            seq, shifts = mskeys.fit_keys(seq, bank, set(KIT_SLOTS))
            if shifts:
                say("    keys moved into 36-96 (tuning follows): " + ", ".join(
                    f"{bank.instruments[sl].name.strip()} {sh:+d}" for sl, sh in sorted(shifts.items())))
            return bank, wb, programs, drums, drum_seconds, seq, rep, shifts, forms, placed, log

        bank, wb, programs, drums, drum_seconds, seq, rep, shifts, forms, placed, log = make(frozenset())
        sharing = args.share_layers or args.share_chords
        shared_slots: dict[int, tuple[int, int, int]] = {}

        def share_voices(bank, seq, forms, shifts, placed, costly):
            forms = {sl: f for sl, f in ((sl, mskeys.retuned(f, shifts[sl]) if sl in shifts else f)
                                         for sl, f in forms.items()) if f is not None}
            lefts = {sl: ls[0] for sl, ls in placed.items()} if args.stereo else None
            return msshare.share(seq, bank, forms, set(KIT_SLOTS), args.share_layers, args.share_chords, lefts, costly)
        if sharing:
            # a two-generator sound needs its `single` form sampled to share a voice: find which
            # kinds would want one (their own instruments stand in for the zones), then build
            # again with those; and again with only the ones used, so none takes DOC RAM for nothing
            two = {sl: bank.instruments[sl] for sl in programs.values() if sl not in forms and sl not in sr_slots}
            want = msshare.find(seq, {**forms, **two}, set(KIT_SLOTS), args.share_layers, args.share_chords,
                                msshare.free_slots(seq, bank, set(KIT_SLOTS)), set(two))
            need = sorted({sl for k in want for sl in (k.p, k.q) if sl in two},
                          key=lambda sl: -sum(len(k.pairs) for k in want if sl in (k.p, k.q)))
            first = (bank, wb, programs, drums, drum_seconds, seq, rep, shifts, forms, placed, log)
            for _ in range(4):
                if need:
                    try:
                        built = make(frozenset(need))
                    except ValueError as e:     # DOC RAM full: the least-used single form goes first
                        print(f"    sharing: single forms of slots {need} don't fit ({e}); trying without slot {need[-1]}")
                        need.pop()
                        continue
                else:
                    built = first
                b_, _, _, _, _, s_, _, sh_, f_, pl_, _ = built
                done = share_voices(b_, s_, f_, sh_, pl_, set(need))
                used = [sl for sl in need if any(sl in (p, q) for p, q, _ in done[1].values())]
                if used == need:
                    break
                need = used
            bank, wb, programs, drums, drum_seconds, seq, rep, shifts, forms, placed, log = built
        for line in log:
            print(line)
        if sharing:
            seq, shared_slots, srep = done
            print(f"    shared voices: {srep.line()}")
        if args.real_levels:      # before thinning: msthin plans voices with the real envelopes
            seq, bank, lrep = msvolume.real_levels(seq, bank)
            print(f"    real levels: {lrep.line()}")
        (args.out_dir / f"{name}.BNK").write_bytes(bank.to_bytes())
        (args.out_dir / f"{name}.WAV").write_bytes(wb.to_bytes())
        if args.thin:
            seq, trep = msthin.thin(seq, bank, kit_slots=set(KIT_SLOTS), drum_seconds=drum_seconds,
                                    loudness=msvolume.real_loudness() if args.real_levels else None,
                                    silent_first=args.real_levels, drop_doubled=args.drop_doubled,
                                    intervals={sl: d for sl, (_, _, d) in shared_slots.items()},
                                    parents={sl: (p, q) for sl, (p, q, _) in shared_slots.items()})
            print(f"    thinned to 7 voices: {trep.line()}")
            print("    parts (notes with none / at most 1 of their own audible): " + "; ".join(
                f"{sl} {bank.instruments[sl].name.strip()} {a:.0%}/{d:.0%}{' lead' if sl in trep.leads else ''}"
                for sl, (a, d) in sorted(trep.parts.items())))
            rep.warnings = [w for w in rep.warnings if "will steal voices" not in w]
        (args.out_dir / game.song_file(sid, "SEQ")).write_bytes(seq.to_bytes())
        for w in rep.warnings:
            print(f"    warning: {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
