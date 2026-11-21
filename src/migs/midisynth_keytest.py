# SPDX-License-Identifier: GPL-3.0-or-later
"""Key experiment: what MIDI Synth does with keys below 36 and at a zone's TopKey, and why
low bass notes ended early on the DOC (docs/iigs-midisynth.md "Measured: steals and release
tails on the DOC").

KEYTEST.SEQ plays notes of a song's own bank (default MI160 of `best-thin-stereo`: an organ, a
decaying bass and two kits), one step at a time (`steps`): each instrument alone over a key
range, and low bass notes with a kit hit at the same time or a kit note-off while they're
held. `midisynth-keytest build` writes the sequence beside a copy of the bank; `just
midisynth-keytest` puts them on a small MSPLAY disk, plays it in GSSquared (gs2-mcp) while
sampling the oscillators (midisynth_stealcheck.sample), and prints, per step, every voice that
started: when, for how long, its frequency register and wave pages.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import NamedTuple

from . import games
from . import midisynth_stealcheck as sc
from .midisynth import TRACK_ON, TRACKS, Bank, SeqItem, Sequence

TICKS_PER_SECOND = 96           # half-note tempo 30
LEAD_S, STEP_S = 1.0, 0.8


class Step(NamedTuple):
    label: str
    notes: list[tuple[int, int, float, float]]     # (slot, key, on, held) seconds after the step's start


def steps(organ: int, bass: int, kit_a: int, kit_b: int) -> list[Step]:
    out = [Step("sync: organ 69", [(organ, 69, 0, 0.3)])]
    out += [Step(f"organ {k}", [(organ, k, 0, 0.4)]) for k in (20, 24, 28, 31, 35, 36, 40, 48, 60, 84, 96, 100, 108, 120)]
    out += [Step(f"bass {k}", [(bass, k, 0, 0.3)]) for k in (24, 28, 31, 35, 36, 38, 40, 43)]
    out += [Step(f"bass {k} + kit B 0 at once", [(bass, k, 0, 0.3), (kit_b, 0, 0, 0.05)]) for k in (28, 31, 40)]
    out += [Step(f"bass {k} + kit A 0 on/off while held", [(bass, k, 0, 0.3), (kit_a, 0, 0.03, 0.03)]) for k in (28, 31, 40)]
    out += [Step(f"bass {k} + organ 36 at once", [(bass, k, 0, 0.3), (organ, 36, 0, 0.3)]) for k in (28, 31, 40)]
    out += [Step(f"bass {k} + bass {k + 12} at once", [(bass, k, 0, 0.3), (bass, k + 12, 0, 0.3)]) for k in (28, 31)]
    out += [Step(f"organ {k} + kit B 0 on/off while held", [(organ, k, 0, 0.4), (kit_b, 0, 0.1, 0.05)]) for k in (28, 40)]
    out += [Step(f"kit A {k}", [(kit_a, k, 0, 0.3)]) for k in (0, 1, 7, 8, 9, 10, 11, 12, 36, 40)]
    out += [Step(f"kit B {k}", [(kit_b, k, 0, 0.3)]) for k in (0, 1, 2, 36)]
    return out


def build(bank_name: str, st: list[Step]) -> Sequence:
    items = [SeqItem(0, 0, 0xB0 | slot, bytes([7, 127])) for slot in range(16)]
    for i, s in enumerate(st):
        t0 = LEAD_S + i * STEP_S
        for slot, key, on, held in s.notes:
            t = round((t0 + on) * TICKS_PER_SECOND)
            items.append(SeqItem(0, t, 0x90 | slot, bytes([key, 100])))
            items.append(SeqItem(0, t + max(1, round(held * TICKS_PER_SECOND)), 0x80 | slot, bytes([key, 0x40])))
    items.sort(key=lambda it: it.time)
    return Sequence(bank_name=bank_name, items=items, tempo=30,
                    track_names=["Key test"] + [""] * (TRACKS - 1), track_play=[TRACK_ON] + [0] * (TRACKS - 1))


def slots_of(bank: Bank) -> tuple[int, int, int, int]:
    """(organ, bass, kit A, kit B) slots in a bank, by instrument name."""
    names = {i.name.strip(): s for s, i in enumerate(bank.instruments)}
    return names["Elec Org 2"], names["Acou Bass2"], names["Kit A"], names["Kit B"]


def analyse(log: Path, st: list[Step]) -> list[str]:
    _, rows = sc.load_rows(log)
    samples = [r for r in rows if "o" in r]
    eps = [e for e in sc.episodes(samples, sc.frame_times(samples)) if e.freq_a < sc.FREED_FREQ]
    if not eps:
        return ["no notes seen"]
    # The emulated clock runs about 1% slow: each step is found from the one before, at the
    # first voice starting near where it should (a step without one keeps the schedule).
    t0, out = min(e.start for e in eps) - STEP_S, []
    for i, s in enumerate(st):
        want = t0 + STEP_S
        near = [e.start for e in eps if abs(e.start - want) <= 0.12]
        t0 = min(near, key=lambda t: abs(t - want)) if near else want
        out.append(f"{s.label}: {', '.join(f'slot {sl} key {k} on {on:.2f} held {h:.2f}' for sl, k, on, h in s.notes)}")
        for e in sorted((e for e in eps if t0 - 0.05 <= e.start < t0 + STEP_S - 0.1), key=lambda e: e.start):
            out.append(f"    voice {e.voice} +{e.start - t0:5.2f} s for {e.end - e.start:4.2f} s{' (blip)' if e.blip else ''} "
                       f"freq {e.freq_a}/{e.freq_b} pages {e.pages[0]:02x}/{e.pages[1]:02x} ended by {e.ended_by}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    games.add_argument(ap)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "run"):
        p = sub.add_parser(name)
        p.add_argument("--profile", default="best-thin-stereo")
        p.add_argument("--song", default="160")
        p.add_argument("-o", "--out-dir", type=Path, help="default build/<game>/seq/keytest")
        if name == "run":
            p.add_argument("--config", type=Path, required=True, help=".gs2 machine config booting the test disk")
            p.add_argument("--mcp", type=Path, default=Path("vendor/bin/gs2-mcp"))
            p.add_argument("--gs2", type=Path, default=Path("vendor/gssquared/GSSquared-x86_64.AppImage"))
            p.add_argument("--reuse", action="store_true", help="analyse the existing log")
    args = ap.parse_args(argv)
    game = games.load(args.game)
    out = args.out_dir or game.build_dir / "seq/keytest"
    src = game.build_dir / "seq" / args.profile
    bnk = game.song_file(args.song, "BNK")
    bank = Bank.from_bytes((src / bnk).read_bytes())
    st = steps(*slots_of(bank))
    seq = build(bnk, st)
    log = out / "doc.jsonl"
    if args.cmd == "build":
        out.mkdir(parents=True, exist_ok=True)
        for ext in ("BNK", "WAV"):
            shutil.copyfile(src / game.song_file(args.song, ext), out / game.song_file(args.song, ext))
        (out / "KEYTEST.SEQ").write_bytes(seq.to_bytes())
        print(f"KEYTEST -> {out}: {len(st)} steps, {seq.seconds():.0f} s, bank {args.profile} {bnk}")
        return 0
    if not args.reuse:
        sc.sample(args.config, args.mcp, args.gs2, [sc.Run("keytest", 0, "KEYTEST", 0, seq.seconds(), log)])
    print("\n".join(analyse(log, st)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
