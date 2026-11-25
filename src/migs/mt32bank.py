# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a game's MIDI Synth bank (MI1 for monkey) by sampling the MT-32 (Munt) per its mt32sounds.toml.

Melodic slot: OscConfig 3 = osc A plays a short attack sample once, then osc B loops one
sustain cycle (256 B, single-cycle mode). The attack is "flattened" (divided by its own
loudness contour) and MIDI Synth's envelope is fitted to the MT-32's contour instead, so the
attack -> loop handover is level. Drum zone: one-shot sample. Tuning uses the measured model
in midisynth_tuning.py. Writes <out>/<bank>.BNK, <bank>.WAV and <bank>.map.toml (program/drum ->
slot/key), <bank> being the spec's `bank`.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from scipy.signal import resample

from . import games, mskeys, sounds
from . import midisynth_tuning as dt
from .audio import one_cycle, onset, pitch_offset, refine_period, rising_zero, rms, rms_envelope
from .docsim import key_hz
from .docram import SILENCE, Wave, allocate, ram_image, to_doc
from .midisynth import INSTRUMENT_SIZE, INSTRUMENTS, KEY_HIGH, KEY_LOW, WAVELISTS, Bank, Instrument, WaveBank, WaveRec, envelope, wavelist
from .munt import SR, render
from .mt32 import RHYTHM_CHANNEL
from .ntpsong import program_of, read_notes

LOOP_BYTES = 256
FIRST_PAGE = 2                  # pages $00-$01: synthLAB metronome woodblock
MIN_DRUM_RATE = 6000
OSC_SWAP, OSC_ONESHOT, OSC_FREE = 3, 2, 0     # wavelist oscillator configs
# Voices free only at envelope 0, and MIDI Synth steals the least noticeable (quietest) voice.
# Slow tails from loud notes therefore outlive quieter *sustained* notes, which get stolen.
# Keep tails short:
MIN_RELEASE_RATE = 20           # release <= ~0.18 s full scale
MIN_KIT_FALL_RATE = 18          # drum kit voice ends within ~0.28 s
SUSTAIN_FLOOR = 12              # fitted sustain below this -> 0, so the voice frees itself
AUDIBLE = 0.1                   # a decaying sound is "over" below 10% of its peak (-20 dB)
MIN_VOLUME = 16                 # quietest wavelist volume (loudness is relative to the loudest)
# Generator 2 plays silence; an all-zero envelope ends at once so it never holds a voice
# (MIDI Synth frees a voice only when BOTH envelopes reach zero).
GEN2_OFF = envelope(attack=(0, 31), decay1=(0, 31), decay2=(0, 31), sustain=0, decay3_rate=31,
                    release1=(0, 31), release2=(0, 31), release3_rate=31, velocity_gain=0)

Renderer = Callable[..., np.ndarray]           # munt.render with the paths bound


def fit_envelope(env: np.ndarray, start: int, off: int) -> bytes:
    """MIDI Synth envelope approximating a loudness contour (levels linear 0-127): attack to
    the peak, two decays (150 ms and 600 ms after it), sustain at the level 100 ms before
    note-off, and a release fitted to the fall after note-off."""
    top = float(np.max(env[start:off])) or 1.0
    half = int(0.05 * SR)                    # average +-50 ms: tremolo/beating would mislead points
    # at most 127: a window round note-off reaches past `off`, where the contour may sit above
    # its peak before it (msstereorender's loop-averaged contour: MI160 Fantasy read 129, which
    # MIDI Synth can't take, docs/iigs-midisynth.md "Stereo from Munt's render")
    lv = lambda i: min(127, int(round(127 * float(np.mean(env[max(i - half, 0):max(min(i + half, len(env)), 1)])) / top)))
    pk = start + int(np.argmax(env[start:off]))
    t = lambda a, b: (b - a) / SR
    d1, d2 = min(pk + int(0.15 * SR), off), min(pk + int(0.6 * SR), off)
    sus_at = max(off - int(0.1 * SR), d2)
    l1, l2, ls = lv(d1), lv(d2), lv(sus_at)
    level_off = max(lv(off), 1)
    below = np.nonzero(env[off:] < 0.1 * env[off] + 1e-9)[0]
    rel = (below[0] if len(below) else int(0.3 * SR)) / SR
    if ls < SUSTAIN_FLOOR:
        # decaying sound: reach zero where it drops below audibility, freeing the voice
        quiet = np.nonzero(env[pk:off] < AUDIBLE * top)[0]
        gone = pk + (int(quiet[0]) if len(quiet) else off - pk)
        if gone <= d1:
            d1, l1, d2, l2 = gone, 0, gone, 0
        elif gone <= d2:
            d2, l2 = gone, 0
        ls, sus_at = 0, max(gone, d2)
    return envelope(
        attack=(127, dt.segment_rate(0, 127, t(start, pk))),
        decay1=(l1, dt.segment_rate(127, l1, t(pk, d1))),
        decay2=(l2, dt.segment_rate(l1, l2, t(d1, d2))),
        sustain=ls,
        decay3_rate=dt.segment_rate(l2, ls, t(d2, sus_at)),
        # cap the release at ~1 s so stopping playback (All Notes Off -> Release 1) is prompt
        release1=(0, max(MIN_RELEASE_RATE, dt.segment_rate(level_off, 0, rel))),
        release2=(0, 31), release3_rate=31, velocity_gain=4)


# ---------------------------------------------------------------------------
# Sampling

@dataclass
class Melodic:
    spec: dict                  # its [[melodic]] entry
    attack: Wave
    loop: Wave
    rate: float                 # the attack's sample rate
    loop_cycles: float          # nominal cycles the loop holds (see sample_melodic)
    env: bytes                  # fitted EnvelopeRec
    loudness: float             # peak RMS of the render
    period: float               # MT-32 period at the loop (samples at SR)
    rom_partials: tuple = (None, None)   # the partial index osc A / B plays straight from the PCM ROM (msrompcm), else None


@dataclass
class Drum:
    spec: dict                  # its [[drum]] entry
    wave: Wave
    rate: float
    offsets: dict[int, int]     # rhythm key it covers -> semitones from the sampled key
    loudness: float
    seconds: float              # length to -46 dB
    source: np.ndarray | None = field(default=None, repr=False, compare=False)  # the Munt render from its onset


def sample_melodic(m: dict, render_note: Renderer, hold: float, f0: float | None = None) -> Melodic:
    """`f0`: the pitch to look for the loop period at (default the key's); a part of a timbre
    may sound elsewhere (an MT-32 partial's coarse and fine pitch, msbank.py)."""
    x = render_note(program=m["program"], key=m["key"], hold=hold)
    f0 = f0 or key_hz(m["key"])
    a = onset(x)
    off = a + int(hold * SR)                # smf2wav drops leading silence: the note starts at a
    env = rms_envelope(x)
    nbytes = m.get("attack_bytes", 2048)
    rate = min(dt.DOC_RATE, max(nbytes / 0.12, 20 * f0))
    # no lower than MIDI Synth's lowest tuning (octave 0) plays at this key: a high saw part,
    # whose f0 is an octave below nominal (msbank.part_f0), asked 17 kHz of MI162's Ice Rain at key 90
    # (with room for the attack's end moving up to a period on, to a rising zero)
    lowest = dt.bytes_per_second(m["key"], -4.0, 3)
    rate = max(rate, lowest * (1 + 1.05 * lowest / (nbytes * f0)) * 1.001)
    end = rising_zero(x, a + int(nbytes / rate * SR), int(SR / f0) + 2)
    loop_at = rising_zero(x, max(end, a + int(0.3 * SR)), int(SR / f0) + 2)
    period = refine_period(x, loop_at, f0)
    flat = x[a:end] / np.maximum(env[a:end], 0.1 * np.max(env[a:off]))
    attack = resample(flat, nbytes)
    # the loop is level-matched to the attack's last quarter, so the handover is level
    cycle = one_cycle(x, loop_at, period, out=LOOP_BYTES)
    cycle_rms = rms(cycle) or 1.0
    attack_rms = rms(attack[-nbytes // 4:]) or 1.0
    peak = max(np.max(np.abs(attack)), np.max(np.abs(cycle)) * attack_rms / cycle_rms)
    return Melodic(
        m, Wave(f"{m['name']} A", to_doc(attack, peak)),
        Wave(f"~{m['name']} L", to_doc(cycle * attack_rms / cycle_rms, peak)),
        rate=nbytes / ((end - a) / SR),
        # the loop holds one MT-32 period = key_f0*period/SR nominal cycles, so it plays at
        # the MT-32's own pitch, matching the attack sample
        loop_cycles=440 * 2 ** ((m["key"] - 69) / 12) * period / SR,
        env=fit_envelope(env, a, off), loudness=float(np.max(env[a:off])), period=period)


def sample_drum(d: dict, render_note: Renderer) -> Drum:
    """A one-shot of d["bytes"], at the rate that spreads its -46 dB length over them (at
    least MIN_DRUM_RATE), faded out over its last 10%."""
    x = render_note(program=None, key=d["key"], hold=0.5)
    a = onset(x)
    env = rms_envelope(x, 0.005)
    tail = np.nonzero(env[a:] > 0.005 * np.max(env))[0]
    dur = (tail[-1] + 1) / SR if len(tail) else 0.1
    rate = min(dt.DOC_RATE, max(MIN_DRUM_RATE, d["bytes"] / dur))
    offsets = {c: 0 if c == d["key"] else pitch_offset(x, render_note(program=None, key=c, hold=0.5))
               for c in d["covers"]}
    return Drum(d, _drum_wave(d, x[a:], dur, rate), rate, offsets, float(np.max(env)), dur, x[a:])


def _drum_wave(d: dict, x: np.ndarray, dur: float, rate: float) -> Wave:
    """The one-shot wave of `x` (a render from its onset) at `rate`: as much of its `dur`
    seconds as d["bytes"] hold, faded out over its last 10%."""
    n = d["bytes"]
    seg = x[:int(min(dur, n / rate) * SR)]
    fade = np.ones(len(seg))
    k = max(1, len(seg) // 10)
    fade[-k:] = np.linspace(1, 0, k)
    data = to_doc(resample(seg * fade, int(len(seg) / SR * rate)))
    return Wave(d["name"], data.ljust(n, bytes([SILENCE]))[:n])


def faster_drum(z: Drum, rate: float) -> Drum:
    """`z` resampled at `rate` (higher): the wave holds less of the sound, cut with a fade."""
    if z.source is None:
        raise ValueError(f"{z.spec['name']}: no source render to resample")
    return replace(z, wave=_drum_wave(z.spec, z.source, z.seconds, rate), rate=rate)


# ---------------------------------------------------------------------------
# Instruments

def _volume(loudness: float, loudest: float) -> int:
    return max(MIN_VOLUME, min(127, round(127 * loudness / loudest)))


def melodic_instrument(s: Melodic, pages: dict[str, int], volume: int, silence: tuple) -> Instrument:
    m = s.spec
    ta = dt.encode(dt.tuning_for(s.rate, m["key"], s.attack.size_code))
    tl = dt.encode(dt.single_cycle_tuning(s.loop_cycles))
    wl = wavelist(127, OSC_SWAP, WaveRec(pages[s.attack.name], s.attack.size_code, volume, *ta),
                  WaveRec(pages[s.loop.name], 0, volume, *tl))
    return Instrument.build(m["name"], (s.env, [wl]), (GEN2_OFF, [wavelist(127, OSC_FREE, silence, silence)]))


def _key_max(z: Drum) -> int:
    """The highest home key at which a drum's wave plays in tune: its tuning must fit in
    octaves 0-6, so slow and small (single-cycle mode) waves need low keys."""
    size = z.wave.size_code
    return math.floor(69 + 12 * (math.log2(z.rate / dt.B0) - (size - dt.resolution(size)) + 4) - 0.5)


def _rate_for_key(z: Drum, key: int) -> float:
    """The lowest rate at which `z`'s wave plays in tune at home key `key` (_key_max = key)."""
    size = z.wave.size_code
    return dt.B0 * 2 ** ((key + 0.5 - 69) / 12 - 4 + (size - dt.resolution(size))) * 1.0001


@dataclass(frozen=True)
class KitZone:
    drum: Drum
    home: int                   # the key its wave plays at its own pitch
    top: int                    # its wavelist's TopKey: it plays the keys below


def kit_layout(slot: int, zones: list[Drum], log=None) -> list[KitZone]:
    """Where a kit's zones go on the keyboard: from key 36 up (MIDI Synth sounds a key below
    36 an octave or more higher, and runs its decays instantly: midisynth.KEY_LOW), in order
    of how high each can play in tune (`_key_max`), each wide enough for the rhythm keys it
    covers; a zone covers the keys from the previous TopKey to below its own (on the DOC; the
    ERS says up to and including it). A wave too slow to play in tune at its home key is
    resampled faster (`faster_drum`: it then holds less of its sound)."""
    if len(zones) > WAVELISTS:
        raise ValueError(f"kit slot {slot}: {len(zones)} zones > {WAVELISTS}")
    out, cursor = [], KEY_LOW
    ordered = sorted(zones, key=_key_max)
    for j, z in enumerate(ordered):
        home = cursor + max(0, -min(z.offsets.values()))
        hi = home + max(0, max(z.offsets.values()))
        if hi > KEY_HIGH:
            raise ValueError(f"kit slot {slot}: no key range left for {z.spec['name']} (keys up to {hi} > {KEY_HIGH})")
        if home > _key_max(z):
            r = _rate_for_key(z, home)
            if r > dt.DOC_RATE:
                raise ValueError(f"kit slot {slot}: {z.spec['name']} would need {r:.0f} Hz at key {home}")
            if log:
                log(f"    kit slot {slot}: {z.spec['name']} resampled {z.rate:.0f} -> {r:.0f} Hz to play in tune at key {home}")
            z = faster_drum(z, r)
        top = 127 if j == len(ordered) - 1 else hi + 1
        out.append(KitZone(z, home, top))
        cursor = top
    return out


def _audible_seconds(z: Drum) -> float:
    """Where the one-shot falls below AUDIBLE of its peak."""
    y = np.abs(np.frombuffer(z.wave.data, np.uint8).astype(float) - 128)
    e = np.convolve(y, np.ones(32) / 32, mode="same")
    above = np.nonzero(e >= AUDIBLE * e.max())[0]
    return (above[-1] + 1) / z.rate if len(above) else 0.05


def kit_instrument(slot: int, layout: list[KitZone], pages: dict[str, int], volume: Callable[[Drum], int],
                   silence: tuple, drums: dict[int, list[int]]) -> tuple[Instrument, float, int]:
    """A drum kit from its `kit_layout`. Fills `drums` (rhythm key -> [slot, key]). Returns
    the instrument, its longest one-shot (s) and its fall rate."""
    wls = []
    for kz in layout:
        z = kz.drum
        t = dt.encode(dt.tuning_for(z.rate, kz.home, z.wave.size_code))
        wls.append(wavelist(kz.top, OSC_ONESHOT, WaveRec(pages[z.wave.name], z.wave.size_code, volume(z), *t), silence))
        for c, off in z.offsets.items():
            drums[c] = [slot, kz.home + off]
    zones = [kz.drum for kz in layout]
    # One-shot drums: decay to zero over the kit's longest sample, so each hit frees its
    # voice by itself (note-off, if early, releases at the same rate).
    longest = max(_audible_seconds(z) for z in zones)
    fall = max(MIN_KIT_FALL_RATE, dt.segment_rate(127, 0, longest))
    env = envelope(attack=(127, 31), decay1=(127, 31), decay2=(127, 31), sustain=0,
                   decay3_rate=fall, release1=(0, fall), velocity_gain=4)
    inst = Instrument.build(f"Kit {'AB'[slot != 0]}", (env, wls),
                            (GEN2_OFF, [wavelist(127, OSC_FREE, silence, silence)] * len(wls)))
    return inst, longest, fall


def kit_layouts(drum_list: list[Drum], log=None) -> tuple[dict[int, list[KitZone]], list[Drum]]:
    """Each kit slot's `kit_layout`, and the drums as laid out (some resampled), in the
    order given."""
    by_slot: dict[int, list[Drum]] = {}
    for z in drum_list:
        by_slot.setdefault(z.spec["slot"], []).append(z)
    kits = {slot: kit_layout(slot, zones, log) for slot, zones in by_slot.items()}
    placed = {id(z): kz.drum for slot, zones in by_slot.items() for z, kz in
              zip(sorted(zones, key=_key_max), kits[slot])}
    return kits, [placed[id(z)] for z in drum_list]


# ---------------------------------------------------------------------------
# Building

def build(spec: dict, smf2wav: Path, roms: Path, cache: Path, log=print):
    """(Bank, WaveBank, MT-32 program -> slot, rhythm key -> [slot, key])."""
    render_note = lambda **kw: render(smf2wav, roms, cache, **kw)
    hold = spec.get("hold_seconds", 2.0)
    entries = [*spec["melodic"], *spec["drum"]]
    if over := [f"{e['name']} (slot {e['slot']})" for e in entries
                if not isinstance(e["slot"], int) or not 0 <= e["slot"] < INSTRUMENTS]:
        raise ValueError(f"no MIDI Synth bank slot for {', '.join(over)}: the bank has {INSTRUMENTS}; merge "
                         "them into other sounds (`covers` in mt32sounds.toml)")
    kit_slots = {d["slot"] for d in spec["drum"]}
    if clash := sorted({m["slot"] for m in spec["melodic"]} & kit_slots):
        raise ValueError(f"bank slot(s) {clash} hold both a melodic sound and a drum kit")
    melodic: dict[int, Melodic] = {}
    for m in spec["melodic"]:
        s = melodic[m["slot"]] = sample_melodic(m, render_note, hold)
        nbytes, f0 = len(s.attack.data), key_hz(m["key"])
        log(f"  {m['name']:<12} prog {m['program']:3d} key {m['key']}: attack {nbytes} B @ {s.rate:7.0f} Hz "
            f"({nbytes / s.rate * 1000:.0f} ms), loop period {s.period:.2f} smp "
            f"(MT-32 {SR / s.period:.2f} Hz vs {f0:.2f})")
    drum_list: list[Drum] = []
    for d in spec["drum"]:
        z = sample_drum(d, render_note)
        drum_list.append(z)
        log(f"  {d['name']:<12} rhythm key {d['key']}: {d['bytes']} B @ {z.rate:6.0f} Hz "
            f"({z.seconds * 1000:.0f} ms), covers {z.offsets}")
    kits, drum_list = kit_layouts(drum_list, log)

    silence_wave = Wave("Silence", bytes([SILENCE]) * 256)
    # spec order: the allocator places equal-size waves in list order
    waves = [silence_wave, *(w for s in melodic.values() for w in (s.attack, s.loop)),
             *(z.wave for z in drum_list)]
    reserve = spec.get("reserve_pages", 0)
    pages = allocate(waves, FIRST_PAGE, 255 - reserve)
    used = sum(w.pages for w in waves)
    log(f"  DOC RAM: {used} pages used of {256 - FIRST_PAGE - reserve} "
        f"(+{reserve} reserved for effects, {FIRST_PAGE} metronome)")
    loudest = max([s.loudness for s in melodic.values()] + [z.loudness for z in drum_list])
    silence = WaveRec(pages[silence_wave.name], 0, 0, 4, 0, 0)

    insts = [Instrument("", bytes(INSTRUMENT_SIZE)) for _ in range(INSTRUMENTS)]
    programs: dict[int, int] = {}
    drums: dict[int, list[int]] = {}
    for slot, s in melodic.items():
        insts[slot] = melodic_instrument(s, pages, _volume(s.loudness, loudest), silence)
        programs.update(dict.fromkeys(s.spec["covers"], slot))
    for slot, layout in kits.items():
        insts[slot], longest, fall = kit_instrument(slot, layout, pages, lambda z: _volume(z.loudness, loudest),
                                                    silence, drums)
        log(f"  kit slot {slot}: {len(layout)} zones, voice frees after ~{longest:.2f}s (rate {fall})")
    bank = Bank(f"{spec['bank']}.WAV", INSTRUMENTS, insts)
    wb = WaveBank({pages[w.name]: (w.name[:15], w.size_code) for w in waves}, ram_image(waves, pages))
    return bank, wb, programs, drums


def fit_bank_keys(bank: Bank, programs: dict[int, int], songs: list[tuple[list, dict[int, int]]],
                  kit_slots: set[int]) -> dict[int, int]:
    """The shared bank's octave shifts (mskeys): per melodic slot, over every song's notes of
    the programs it plays, the shift that keeps them in 36-96; the slot's tuning moves the
    other way (changed in place). Returns slot -> shift for the slots that moved."""
    keys: dict[int, list[int]] = {}
    for notes, chan_prog in songs:
        for n in notes:
            slot = programs.get(program_of(n, chan_prog))
            if n.channel != RHYTHM_CHANNEL and slot is not None and slot not in kit_slots:
                keys.setdefault(slot, []).append(n.key)
    shifts = {}
    for slot, ks in keys.items():
        if sh := mskeys.choose_shift(ks, bank.instruments[slot]):
            shifts[slot] = sh
            bank.instruments[slot] = mskeys.retuned(bank.instruments[slot], sh)
    return shifts


def map_toml(spec_path: Path, programs: dict[int, int], drums: dict[int, list[int]],
             key_shift: dict[int, int] | None = None) -> str:
    """The generated mapping mid2seq reads (BankMap `map_file`)."""
    lines = [f"# Generated by migs.mt32bank from {spec_path} -- do not edit",
             "[programs]   # MT-32 program -> slot",
             *(f'"{p}" = {s}' for p, s in sorted(programs.items())),
             "", "[drums]      # MT-32 rhythm key -> [slot, key]",
             *(f'"{k}" = {v}' for k, v in sorted(drums.items())),
             "", "[key_shift]  # slot -> keys its notes move to stay in 36-96 (its tuning follows; mskeys)",
             *(f'"{k}" = {v}' for k, v in sorted((key_shift or {}).items()))]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    games.add_argument(ap)
    ap.add_argument("inputs", nargs="*", type=Path,
                    help="the game's MT-32 MIDI files: sounds they play that the spec doesn't cover get defaults")
    ap.add_argument("--spec", type=Path, help="MT-32 sounds (default the game's mt32sounds.toml)")
    ap.add_argument("--smf2wav", type=Path, default=Path("vendor/munt/bin/mt32emu-smf2wav"))
    ap.add_argument("--roms", type=Path, default=Path("original files/mt-32 roms"))
    ap.add_argument("--cache", type=Path, default=Path("build/cache/mt32samples"))
    ap.add_argument("-o", "--out-dir", type=Path, help="default build/<game>/seq/shared-bank")
    args = ap.parse_args(argv)
    game = games.load(args.game)
    args.spec = args.spec or game.config("mt32sounds.toml")
    args.out_dir = args.out_dir or game.build_dir / "seq/shared-bank"
    spec = sounds.load(args.spec, bank=game.label)
    spec = sounds.complete(spec, [read_notes(p)[:2] for p in args.inputs], log=print)
    print(f"sampling MT-32 per {args.spec}")
    bank, wb, programs, drums = build(spec, args.smf2wav, args.roms, args.cache)
    songs = [read_notes(p)[:2] for p in args.inputs]
    key_shift = fit_bank_keys(bank, programs, songs, {d["slot"] for d in spec["drum"]})
    if key_shift:
        print("  keys moved into 36-96 (tuning follows): " + ", ".join(
            f"{bank.instruments[sl].name.strip()} {sh:+d}" for sl, sh in sorted(key_shift.items())))
    import tomllib
    profile = tomllib.loads(game.config("midisynth.toml").read_text())["profiles"].get("shared-bank", {})
    if profile.get("stereo"):           # one bank for every song: each sound at its most common pan
        import mido
        from . import mt32rom
        from .msbank import channel_pans, stereo_bank
        ctrl = mt32rom.read_control(args.roms / "MT32_Control.ROM")
        placed = stereo_bank(bank, [(n, cp, channel_pans(mido.MidiFile(p))) for p, (n, cp) in zip(args.inputs, songs)],
                             programs, drums, ctrl, rule="mode")
        print("  stereo (left share, most common pan): " + ", ".join(
            f"{bank.instruments[sl].name.strip() or sl} " + "/".join(f"{l:.2f}" for l in ls) for sl, ls in sorted(placed.items())))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    name = spec["bank"]
    wave_bytes = wb.to_bytes()
    (args.out_dir / f"{name}.BNK").write_bytes(bank.to_bytes())
    (args.out_dir / f"{name}.WAV").write_bytes(wave_bytes)
    (args.out_dir / f"{name}.map.toml").write_text(map_toml(args.spec, programs, drums, key_shift))
    print(f"wrote {args.out_dir}/{name}.BNK, {name}.WAV (sha {hashlib.sha256(wave_bytes).hexdigest()[:12]}), "
          f"{name}.map.toml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
