# SPDX-License-Identifier: GPL-3.0-or-later
"""Volume experiment: how MIDI Synth turns a wavelist's volume, the note's velocity, the
channel's CC7 and the envelope's level into the DOC's oscillator volume register.

The real DOC's volume isn't linear (config/doc-volume.toml, docs/es5503.md), and the NTP
build remaps its volumes through the measured curve. To do the same for MIDI Synth banks we
need the register MIDI Synth writes. VOLTEST.SEQ plays one square-wave instrument per step,
each step a note held 0.5 s and 0.3 s apart (`STEPS`):
- wavelist volume 0-127 (velocity gain 4, as our banks), at velocity 127 and 100;
- velocity 1-127 at volume 127, for velocity gains 4 and 0, and at volume 64 for gain 0
  (gain 10, always 128, was measured on 2026-11-21 in this slot);
- CC7 127-0 at volume 127, velocity 127;
- sustain levels 96, 64, 32 (read once the decay has settled).

`midisynth-voltest build` writes the files; `just midisynth-voltest` puts them on a small
MSPLAY disk, and `midisynth-voltest run` plays it in GSSquared (through gs2-mcp), samples the
oscillators every ~20 ms and prints the register read for every step (the median over the
held note's middle). Results: docs/iigs-midisynth.md "Measured: the DOC volume MIDI Synth writes".
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import NamedTuple

from . import gs2client
from .midisynth import (INSTRUMENT_SIZE, INSTRUMENTS, TRACK_ON, TRACKS, Bank, Instrument, SeqItem,
                        Sequence, WaveBank, envelope, wavelist)

SQUARE_PAGE, SILENCE_PAGE = 4, 3
TICKS_PER_SECOND = 96           # half-note tempo 30
HELD_S, STEP_S, LEAD_S = 0.5, 0.8, 1.0
VOLUMES = (0, 8, 16, 32, 48, 64, 80, 96, 112, 120, 127)
VELOCITIES = (1, 16, 32, 48, 64, 80, 96, 112, 127)
CC7S = (127, 96, 64, 32, 16, 1, 0)
SUSTAINS = (96, 64, 32)


class Step(NamedTuple):
    label: str
    slot: int
    velocity: int
    cc7: int = 127


def instruments() -> tuple[list[tuple[str, int, int, int]], list[Step]]:
    """([(name, volume, velocity gain, sustain)] per slot, the steps)."""
    slots = [(f"vol {v}", v, 4, 127) for v in VOLUMES]
    slots += [("gain 0", 127, 0, 127), ("g0 vol 64", 64, 0, 127)]   # gain 10 (always 128) measured 2026-11-21
    slots += [(f"sus {s}", 127, 4, s) for s in SUSTAINS]
    assert len(slots) <= INSTRUMENTS
    full = VOLUMES.index(127)
    steps = [Step(f"vol {v} vel {vel}", i, vel) for vel in (127, 100) for i, v in enumerate(VOLUMES)]
    steps += [Step(f"gain 4 vel {vel}", full, vel) for vel in VELOCITIES]
    steps += [Step(f"gain 0 vel {vel}", 11, vel) for vel in VELOCITIES]
    steps += [Step(f"gain 0 vol 64 vel {vel}", 12, vel) for vel in VELOCITIES]
    steps += [Step(f"cc7 {c}", full, 127, c) for c in CC7S]
    steps += [Step(f"sus {s}", 13 + i, 127) for i, s in enumerate(SUSTAINS)]
    return slots, steps


def build(name: str = "VOLTEST") -> tuple[Bank, WaveBank, Sequence, list[Step]]:
    ram = bytearray([0x80]) * 0x10000
    ram[SQUARE_PAGE * 256:(SQUARE_PAGE + 1) * 256] = bytes([0x08] * 128 + [0xF8] * 128)
    waves = {SILENCE_PAGE: ("Silence", 0), SQUARE_PAGE: ("Square", 0)}
    silence = (SILENCE_PAGE, 0, 0, 4, 0, 0)
    off = envelope(attack=(0, 31), decay1=(0, 31), decay2=(0, 31), sustain=0, release1=(0, 31), velocity_gain=0)
    slots, steps = instruments()
    insts = []
    for label, vol, gain, sus in slots:
        env = envelope(attack=(127, 31), decay1=(sus, 31), decay2=(sus, 31), sustain=sus, decay3_rate=31,
                       release1=(0, 31), velocity_gain=gain)
        sq = (SQUARE_PAGE, 0, vol, 4, 0, 0)
        insts.append(Instrument.build(label, (env, [wavelist(127, 0, sq, sq)]), (off, [wavelist(127, 0, silence, silence)])))
    insts += [Instrument("", bytes(INSTRUMENT_SIZE))] * (INSTRUMENTS - len(insts))
    bank = Bank(f"{name}.WAV", len(slots), insts)
    items = []
    for i, st in enumerate(steps):
        t = round((LEAD_S + i * STEP_S) * TICKS_PER_SECOND)
        for slot in range(len(slots)):          # CC7 on every slot: the CC7 steps' value, else 127
            items.append(SeqItem(0, max(0, t - 4), 0xB0 | slot, bytes([7, st.cc7 if slot == st.slot else 127])))
        items.append(SeqItem(0, t, 0x90 | st.slot, bytes([69, st.velocity])))
        items.append(SeqItem(0, t + round(HELD_S * TICKS_PER_SECOND), 0x80 | st.slot, bytes([69, 0x40])))
    items.sort(key=lambda it: it.time)
    seq = Sequence(bank_name=f"{name}.BNK", items=items, tempo=30,
                   track_names=["Volume test"] + [""] * (TRACKS - 1), track_play=[TRACK_ON] + [0] * (TRACKS - 1))
    return bank, WaveBank(waves, bytes(ram)), seq, steps


def sample(config: Path, mcp: Path, gs2: Path, seconds: float, log: Path) -> None:
    """Boot `config`, press Return (MSPLAY plays the first song), log every running
    oscillator as JSONL (t, osc, vol, ptr) for `seconds`."""
    from .gs2client import GS2
    with GS2(str(mcp.resolve()), str(gs2.resolve())) as gs, log.open("w") as f:
        gs.call("launch", platform="IIgs", extra_args=[str(config.resolve())])
        time.sleep(10)                                  # boot to the song list (< 4 s at 7 MHz)
        gs.call("tap_key", scancode=40)                 # Return: play
        t0 = time.monotonic()
        while (now := time.monotonic() - t0) < seconds:
            _, oscs = gs.ensoniq()
            for o in oscs:
                if o.running:
                    f.write(json.dumps({"t": round(now, 3), "osc": o.osc, "vol": o.vol, "ptr": o.ptr}) + "\n")
            time.sleep(0.02)


def analyse(log: Path, steps: list[Step]) -> list[tuple[Step, float | None]]:
    """The median volume register per step, from the oscillators reading the square wave
    (its pointer, as a page or a byte address). Notes start STEP_S apart: each is read over
    the middle of its held time, counted from the first note seen."""
    rows = [r for r in map(json.loads, log.read_text().splitlines())
            if r["ptr"] in (SQUARE_PAGE, SQUARE_PAGE << 8)]
    if not rows:
        return [(st, None) for st in steps]
    t_first = rows[0]["t"]
    by_step: dict[int, list[int]] = {}
    for r in rows:
        i, frac = divmod(r["t"] - t_first, STEP_S)
        if 0.1 <= frac <= HELD_S - 0.1:
            by_step.setdefault(int(i), []).append(r["vol"])
    return [(st, statistics.median(by_step[i]) if i in by_step else None) for i, st in enumerate(steps)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write VOLTEST.SEQ/.BNK/.WAV")
    b.add_argument("-o", "--out-dir", type=Path, required=True)
    r = sub.add_parser("run", help="play the test disk in GSSquared and print the registers")
    r.add_argument("--config", type=Path, required=True, help=".gs2 machine config booting the test disk")
    r.add_argument("--log", type=Path, required=True)
    r.add_argument("--mcp", type=Path, default=Path("vendor/bin/gs2-mcp"))
    r.add_argument("--gs2", type=Path, default=Path(gs2client.DEFAULT_GS2))
    r.add_argument("--reuse", action="store_true", help="analyse an existing log without running")
    args = ap.parse_args(argv)
    bank, wb, seq, steps = build()
    if args.cmd == "build":
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / "VOLTEST.BNK").write_bytes(bank.to_bytes())
        (args.out_dir / "VOLTEST.WAV").write_bytes(wb.to_bytes())
        (args.out_dir / "VOLTEST.SEQ").write_bytes(seq.to_bytes())
        print(f"VOLTEST -> {args.out_dir}: {len(steps)} steps, {seq.seconds():.0f} s")
        return 0
    if not args.reuse:
        sample(args.config, args.mcp, args.gs2, LEAD_S + len(steps) * STEP_S + 3, args.log)
    for st, v in analyse(args.log, steps):
        print(f"{st.label:<18} {'-' if v is None else f'{v:g}'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
