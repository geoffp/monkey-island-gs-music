# SPDX-License-Identifier: GPL-3.0-or-later
"""OscConfig experiment: when MIDI Synth runs a generator's two oscillators for each wavelist
OscConfig (0-5), on the DOC (plans/midisynth-rom-pcm.md stage 2a needs OscConfig 1: A a one-shot
and B a loop, playing at once).

OSCTEST.SEQ plays one instrument per OscConfig, a note held HELD_S, STEP_S apart, on key 69:
- oscillator A: an 8 KB ramp at RATE_A bytes/s (a one-shot lasts 8192/RATE_A = 0.51 s);
- oscillator B: a 256 B square, one cycle per 256 bytes (single-cycle tuning: 440 Hz).
Generator 2 is silent. `midisynth-osctest run` plays it in GSSquared, samples every oscillator
every ~10 ms and prints, per step, when the oscillators reading A's and B's waves ran (from the
note-on, the first time either is seen), and their DOC mode bits (control register bits 1-2:
0 free-run, 1 one-shot, 2 sync/AM, 3 swap), frequency, size and resolution registers. Results: docs/iigs-midisynth.md "Measured: OscConfig".
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import gs2client

from .midisynth import (INSTRUMENT_SIZE, INSTRUMENTS, TRACK_ON, TRACKS, Bank, Instrument, SeqItem,
                        Sequence, WaveBank, envelope, wavelist)
from .midisynth_tuning import encode, single_cycle_tuning, tuning_for

SILENCE_PAGE, SQUARE_PAGE, RAMP_PAGE = 3, 4, 0x20      # the ramp: 8 KB (size 5), 32-page aligned
RAMP_SIZE = 5
RATE_A = 16000.0
KEY = 69
TICKS_PER_SECOND = 96                                   # half-note tempo 30
HELD_S, STEP_S, LEAD_S = 1.5, 2.5, 1.0
CONFIGS = (0, 1, 2, 3, 4, 5)


def build(name: str = "OSCTEST") -> tuple[Bank, WaveBank, Sequence]:
    ram = bytearray([0x80]) * 0x10000
    ram[SQUARE_PAGE * 256:(SQUARE_PAGE + 1) * 256] = bytes([0x40] * 128 + [0xC0] * 128)
    n = 256 << RAMP_SIZE
    ram[RAMP_PAGE * 256:RAMP_PAGE * 256 + n] = bytes(0x20 + (i * 0xC0) // n for i in range(n))   # never 0 (0 halts)
    waves = {SILENCE_PAGE: ("Silence", 0), SQUARE_PAGE: ("Square", 0), RAMP_PAGE: ("Ramp", RAMP_SIZE)}
    a = (RAMP_PAGE, RAMP_SIZE, 127, *encode(tuning_for(RATE_A, KEY, RAMP_SIZE)))
    b = (SQUARE_PAGE, 0, 127, *encode(single_cycle_tuning()))
    silence = (SILENCE_PAGE, 0, 0, 4, 0, 0)
    env = envelope(attack=(127, 31), decay1=(127, 31), decay2=(127, 31), sustain=127, release1=(0, 31), velocity_gain=0)
    off = envelope(attack=(0, 31), decay1=(0, 31), decay2=(0, 31), sustain=0, release1=(0, 31), velocity_gain=0)
    insts = [Instrument.build(f"config {c}", (env, [wavelist(127, c, a, b)]), (off, [wavelist(127, 0, silence, silence)]))
             for c in CONFIGS]
    insts += [Instrument("", bytes(INSTRUMENT_SIZE))] * (INSTRUMENTS - len(insts))
    bank = Bank(f"{name}.WAV", len(CONFIGS), insts)
    items = []
    for i in range(len(CONFIGS)):
        t = round((LEAD_S + i * STEP_S) * TICKS_PER_SECOND)
        items.append(SeqItem(0, t, 0x90 | i, bytes([KEY, 127])))
        items.append(SeqItem(0, t + round(HELD_S * TICKS_PER_SECOND), 0x80 | i, bytes([KEY, 0x40])))
    seq = Sequence(bank_name=f"{name}.BNK", items=items, tempo=30,
                   track_names=["OscConfig test"] + [""] * (TRACKS - 1), track_play=[TRACK_ON] + [0] * (TRACKS - 1))
    return bank, WaveBank(waves, bytes(ram)), seq


def sample(config: Path, mcp: Path, gs2: Path, seconds: float, log: Path) -> None:
    """Boot `config`, press Return (MSPLAY plays the first song), log every oscillator that
    reads the ramp or the square as JSONL (t, osc, running, mode, vol, ptr, acc)."""
    from .gs2client import GS2
    with GS2(str(mcp.resolve()), str(gs2.resolve())) as gs, log.open("w") as f:
        gs.call("launch", platform="IIgs", extra_args=[str(config.resolve())])
        time.sleep(10)
        gs.call("tap_key", scancode=40)                 # Return: play
        t0 = time.monotonic()
        while (now := time.monotonic() - t0) < seconds:
            _, oscs = gs.ensoniq()
            for o in oscs:
                if _wave(o.ptr):
                    f.write(json.dumps({"t": round(now, 3), "osc": o.osc, "running": o.running, "mode": (o.control >> 1) & 3,
                                        "vol": o.vol, "ptr": o.ptr, "acc": o.acc, "freq": o.freq, "size": o.size,
                                        "res": o.res}) + "\n")
            time.sleep(0.01)


def _wave(ptr: int) -> str | None:
    """'A' or 'B' for a pointer to the ramp or the square (as a page or a byte address)."""
    page = ptr >> 8 if ptr > 0xFF else ptr
    return "A" if page == RAMP_PAGE else "B" if page == SQUARE_PAGE else None


def analyse(log: Path) -> list[str]:
    rows = [json.loads(l) for l in log.read_text().splitlines()]
    run = [r for r in rows if r["running"]]
    if not run:
        return ["no oscillator ran either wave"]
    t_first = run[0]["t"]
    out = []
    for i, c in enumerate(CONFIGS):
        lo, hi = t_first + i * STEP_S - 0.3, t_first + (i + 1) * STEP_S - 0.3
        seen = [r for r in rows if lo <= r["t"] < hi]
        on = [r for r in seen if r["running"]]
        t0 = on[0]["t"] if on else lo
        parts = []
        for w in "AB":
            rs = [r for r in on if _wave(r["ptr"]) == w]
            if rs:
                modes = sorted({r["mode"] for r in rs})
                vols = sorted({r["vol"] for r in rs})
                regs = sorted({(r.get("freq"), r.get("size"), r.get("res")) for r in rs})
                parts.append(f"{w} osc {sorted({r['osc'] for r in rs})} runs {rs[0]['t'] - t0:+.2f}..{rs[-1]['t'] - t0:+.2f} s "
                             f"mode {modes} vol {vols[0]}-{vols[-1]} freq/size/res {regs}")
            else:
                halted = sorted({r["osc"] for r in seen if _wave(r["ptr"]) == w})
                parts.append(f"{w} never runs" + (f" (osc {halted} set to it, halted)" if halted else ""))
        out.append(f"OscConfig {c}: " + "; ".join(parts))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write OSCTEST.SEQ/.BNK/.WAV")
    b.add_argument("-o", "--out-dir", type=Path, required=True)
    r = sub.add_parser("run", help="play the test disk in GSSquared and print what ran")
    r.add_argument("--config", type=Path, required=True, help=".gs2 machine config booting the test disk")
    r.add_argument("--log", type=Path, required=True)
    r.add_argument("--mcp", type=Path, default=Path("vendor/bin/gs2-mcp"))
    r.add_argument("--gs2", type=Path, default=Path(gs2client.DEFAULT_GS2))
    r.add_argument("--reuse", action="store_true", help="analyse an existing log without running")
    args = ap.parse_args(argv)
    if args.cmd == "build":
        bank, wb, seq = build()
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / "OSCTEST.BNK").write_bytes(bank.to_bytes())
        (args.out_dir / "OSCTEST.WAV").write_bytes(wb.to_bytes())
        (args.out_dir / "OSCTEST.SEQ").write_bytes(seq.to_bytes())
        print(f"OSCTEST -> {args.out_dir}: {len(CONFIGS)} steps, {seq.seconds():.0f} s")
        return 0
    if not args.reuse:
        sample(args.config, args.mcp, args.gs2, LEAD_S + len(CONFIGS) * STEP_S + 3, args.log)
    print("\n".join(analyse(args.log)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
