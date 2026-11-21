# SPDX-License-Identifier: GPL-3.0-or-later
"""MSPLAY.IDX: the song index the MIDI Synth player (src/iigs/msplay/msplay.s) reads at the
root of its disk.

The player has no directory code: the build stages one folder per variant (sequences with
the banks and waves they name) and writes this index of them, with each song's title, length
and whether it loops in the game (so the player plays it again from the start, as the NTP
builds do). Layout, all little-endian:

  "MSPI", version (word, 1), folder count (word)
  per folder: name (Pascal string in 16 bytes), song count (word), then per song a
  SONG_REC-byte record: file name (Pascal, 16 bytes), flags (word, bit 0: loops),
  seconds (word), title (Pascal, 32 bytes), zero padding.
"""

from __future__ import annotations

import argparse
import re
import struct
from dataclasses import dataclass
from pathlib import Path

from . import games
from .midisynth import Sequence

MAGIC = b"MSPI"
VERSION = 1
SONG_REC = 64
NAME_BYTES = 16
TITLE_BYTES = 32
MAX_FOLDERS = 16
INDEX_NAME = "MSPLAY.IDX"


@dataclass(frozen=True)
class Song:
    file: str          # e.g. MI160.SEQ
    title: str
    seconds: int
    loops: bool


def pstr(s: str, size: int) -> bytes:
    raw = s.encode("ascii", "replace")[:size - 1]
    return bytes([len(raw)]) + raw + bytes(size - 1 - len(raw))


def index_bytes(folders: list[tuple[str, list[Song]]]) -> bytes:
    if len(folders) > MAX_FOLDERS:
        raise ValueError(f"at most {MAX_FOLDERS} folders")
    out = bytearray(MAGIC + struct.pack("<HH", VERSION, len(folders)))
    for name, songs in folders:
        if len(name) > 15:
            raise ValueError(f"folder name {name!r}: ProDOS names are 15 characters at most")
        out += pstr(name, NAME_BYTES) + struct.pack("<H", len(songs))
        for s in songs:
            rec = (pstr(s.file, NAME_BYTES) + struct.pack("<HH", int(s.loops), min(s.seconds, 0xFFFF))
                   + pstr(s.title, TITLE_BYTES))
            out += rec + bytes(SONG_REC - len(rec))
    return bytes(out)


def _host_name(p: Path) -> str:
    """A staged file's ProDOS name: without a CiderPress II NAPS suffix (#d50001)."""
    return p.name.split("#")[0]


def folder_songs(folder: Path, game: games.GameInfo, loops: dict[str, bool]) -> list[Song]:
    """Every sequence in a staged folder, in sound-id order."""
    pat = re.compile(rf"^{re.escape(game.prefix)}(\d+)\.SEQ$", re.I)
    found = []
    for p in folder.iterdir():
        m = pat.match(_host_name(p))
        if m:
            found.append((int(m[1]), m[1], p))
    out = []
    for _, sid, p in sorted(found):
        seq = Sequence.from_bytes(p.read_bytes())
        out.append(Song(_host_name(p), game.song_title(sid), round(seq.seconds()), loops.get(sid, False)))
    for p in sorted(folder.iterdir()):          # other sequences (experiments): titled by name
        name = _host_name(p)
        if name.upper().endswith(".SEQ") and not pat.match(name):
            seq = Sequence.from_bytes(p.read_bytes())
            out.append(Song(name, name[:-4].title(), round(seq.seconds()), False))
    return out


def game_loops(midi_dir: Path) -> dict[str, bool]:
    """Sound id -> whether the song loops in the game (its extracted MIDI's loop markers)."""
    from .ntpsong import read_loop
    out = {}
    for p in sorted(midi_dir.glob("*.mid")):
        sid = p.name.split("-")[0]
        out[sid] = read_loop(p) is not None
    return out


def profile_lines(cfg: dict) -> list[str]:
    """"name:folder:bank file:wave file" per export profile of a midisynth.toml, for the disk
    recipes; a per-song profile (its banks are next to its sequences) has "-" for both files."""
    out = []
    for name, v in cfg["profiles"].items():
        bank = cfg["banks"].get(v.get("default_bank", ""), {})
        out.append(f"{name}:{v['folder']}:{bank.get('file', '-')}:{bank.get('wave_file', '-')}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    games.add_argument(ap)
    ap.add_argument("stage", type=Path, nargs="?", help="the disk's staged root: one folder per variant")
    ap.add_argument("--midi", type=Path, help="extracted MIDI, for loop flags (default build/<game>/extracted/midi/mt32)")
    ap.add_argument("--profiles", action="store_true", help="list the game's MIDI Synth export profiles and exit")
    args = ap.parse_args(argv)
    game = games.load(args.game)
    if args.profiles:
        import tomllib
        print(" ".join(profile_lines(tomllib.loads(game.config("midisynth.toml").read_text()))))
        return 0
    if args.stage is None:
        ap.error("the staged disk root is required")
    loops = game_loops(args.midi or game.build_dir / "extracted/midi/mt32")
    folders = []
    for d in sorted(p for p in args.stage.iterdir() if p.is_dir() and p.name != "System"):
        songs = folder_songs(d, game, loops)
        if songs:
            folders.append((d.name, songs))
    (args.stage / f"{INDEX_NAME}#040000").write_bytes(index_bytes(folders))
    for name, songs in folders:
        print(f"{name}: {len(songs)} songs, {sum(s.loops for s in songs)} loop")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
