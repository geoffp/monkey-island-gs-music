# SPDX-License-Identifier: GPL-3.0-or-later
"""Record each NinjaTrackerPlus song as SenseiPlay plays it in GSSquared: video and sound, one
lossless file a song, headless (Linux, Wayland; docs/ninjatrackerplus.md "Recording the songs").

The emulator runs in `cage`, a kiosk compositor, on wlroots' headless backend, so nothing shows on
the desktop, and `wf-recorder` records cage's output. The sound is GSSquared's own: SDL's disk audio
driver writes what it plays to a file (44.1 kHz stereo s16le, in real time) and nothing goes to the
speakers or through the desktop's audio (an EasyEffects-style filter would grab a PipeWire stream).
GSSquared is driven through gs2-mcp: keys, and its text screen to see where SenseiPlay is (the file
list, the entry highlighted, the play screen and the song's title).

A song that plays once stops by itself (F00); a looping one is stopped with Esc after its pass
(docrender.song_pass) and `tail` seconds of its next, which fade out. The two files are lined up
on one moment, SenseiPlay leaving its file list for the song: in the sound, the file's size when
the screen is seen to change (polled; the driver writes 23 ms blocks); in the video, the frame where
the picture changes. ffmpeg then trims each song, crops the picture to the IIgs display (no window
menu bar or side bars) and writes build/<game>/capture/<variant>/<song>.mkv: a master, lossless from
the emulator on (H.264 RGB at QP 0, 60 fps, and FLAC). It's a source to transcode from, not a file for
browsers; whoever publishes a song makes the lossy formats straight from it.

Each song's sound is then checked for dropouts against the DOC render of its MOD (capturecheck). One
that fails is written as <song>.bad.mkv instead, and the run exits with an error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from . import bram, capturecheck, docrender, games, gs2client
from .gs2config import Disk, _read_hex, write_config

TOOLS = ("cage", "wf-recorder", "ffmpeg", "ffprobe")
RATE, FRAME_BYTES = 44100, 4          # SDL disk audio as GSSquared opens it: s16le stereo
# Frames a block of the disk driver. It waits whole milliseconds between blocks (rounded down), so
# SDL's default 1024 (23.22 ms, waits 23) takes sound about 0.6% too fast: more than the 0.5%
# GSSquared can make up, so its queue ran dry every 15 s and it put in 50 ms of silence. 886 frames
# are 20.09 ms: the 20 ms wait plus what a wait overruns by.
BLOCK_FRAMES = 886
FPS = 60
# Lossless RGB, as the compositor has it: no 4:2:0, and no YUV matrix or range to get wrong
# (wf-recorder's own YUV was limited-range BT.601 marked full range).
LOSSLESS = {"preset": "ultrafast", "qp": "0"}
# SDL scancodes (gs2-mcp tap_key)
RETURN, ESC, DOWN, UP = 40, 41, 81, 82
BOOT_TIMEOUT_S = 120
LIST_COLS = slice(40, 55)        # file names in SenseiPlay's list box: ProDOS names, 15 characters
                                 # (a size of 100,000 bytes or more reaches column 62)
LEAD_S = 0.5                     # kept before the song's screen appears
END_S = 0.5                      # kept after a song stops by itself
FADE_S = 2.0                     # a looping song fades out over its last seconds
SCENE = 0.03                     # least ffmpeg scene score of the list -> song change


@dataclass
class Take:
    """One song: its video file, and where it lies in the session's sound file (seconds)."""
    song: str                    # MI150
    title: str
    video: str
    a_start: float               # the clip, in the sound file
    a_end: float
    a_leave: float               # when SenseiPlay left its file list, in the sound file
    loops: bool


def folder_name(variant: str) -> str:
    """The variant's folder on the disk: inst-per-song -> INST.PER.SONG (justfile ntp_folders)."""
    return variant.upper().replace("-", ".")


def screen_char(b: int) -> str:
    """A text-screen byte as the character shown: normal ($A0-$FF) or inverse ($00-$3F)."""
    if b >= 0x80:
        c = b & 0x7F
        return chr(c) if 32 <= c < 127 else " "
    if b < 0x20:
        return chr(b + 0x40)
    return chr(b) if b < 0x40 else " "      # $40-$7F: flashing or MouseText


def highlighted(hexdump: str, cols: int = 80) -> str | None:
    """The name SenseiPlay's list cursor is on: the row of the list box shown in inverse."""
    b = bytes.fromhex(hexdump)
    for r in range(len(b) // cols):
        cells = b[r * cols:(r + 1) * cols][LIST_COLS]
        shown = [x for x in cells if x not in (0xA0, 0x20)]
        if shown and all(x < 0x40 for x in shown):
            return "".join(screen_char(x) for x in cells).strip()
    return None


class Sensei:
    """SenseiPlay on the emulated IIgs, read through its text screen."""

    def __init__(self, gs):
        self.gs = gs

    def screen(self) -> dict:
        return json.loads(self.gs.call("video_text"))

    def lines(self) -> list[str]:
        return self.screen()["lines"]

    def key(self, code: int) -> None:
        self.gs.call("tap_key", scancode=code)
        time.sleep(0.12)

    def in_list(self) -> bool:
        return "SenseiPlay v2.0" in "".join(self.lines()[:3])

    def playing(self) -> bool:
        return any("Pos:" in line for line in self.lines()[:3])

    def title(self) -> str:
        quoted = [line.strip() for line in self.lines() if line.strip().startswith('"')]
        return quoted[0].strip('"') if quoted else ""

    def wait(self, cond, timeout: float, what: str) -> float:
        t0 = time.monotonic()
        while not cond():
            if time.monotonic() - t0 > timeout:
                raise RuntimeError(f"SenseiPlay: no {what} after {timeout:.0f} s")
            time.sleep(0.02)
        return time.monotonic()

    def select(self, name: str, limit: int = 64) -> None:
        """Move the list cursor onto `name` (down from wherever it is, then up)."""
        for code in (DOWN, UP):
            for _ in range(limit):
                if highlighted(self.screen()["hex"]) == name:
                    return
                self.key(code)
        raise RuntimeError(f"SenseiPlay: {name} isn't in the list")

    def open(self, name: str) -> None:
        self.select(name)
        self.key(RETURN)
        time.sleep(0.6)


def record(plan: dict, takes: list[Take]) -> None:
    """Inside cage: boot, then play and record each song of the plan, adding each to `takes`."""
    from .gs2client import GS2
    out, sound = Path(plan["out"]), Path(plan["sound"])
    sound.unlink(missing_ok=True)
    for k, v in (("SDL_AUDIO_DRIVER", "disk"), ("SDL_AUDIO_DISK_OUTPUT_FILE", str(sound)),   # SDL3
                 ("SDL_AUDIODRIVER", "disk"), ("SDL_DISKAUDIOFILE", str(sound)),              # SDL2
                 ("SDL_AUDIO_DEVICE_SAMPLE_FRAMES", str(BLOCK_FRAMES)),
                 ("SDL_VIDEO_DRIVER", "wayland")):
        os.environ[k] = v

    def at() -> float:
        return sound.stat().st_size / FRAME_BYTES / RATE

    def note(line: str) -> None:
        with open(out / "progress.log", "a") as f:
            f.write(line + "\n")

    with GS2(plan["mcp"], plan["gs2"]) as gs:
        gs.call("launch", platform="IIgs", extra_args=[plan["config"], "--no-quit-confirm"])
        sp = Sensei(gs)
        sp.wait(lambda: any("SONGS" in line for line in sp.lines()), BOOT_TIMEOUT_S, "file list at boot")
        sp.open("SONGS")
        sp.open(plan["folder"])
        for s in plan["songs"]:
            video = out / f"{s['song']}.video.mkv"
            sp.select(f"{s['song']}.NTP")
            rec = subprocess.Popen(["wf-recorder", "-y", "-c", "libx264rgb", "-x", "bgr0",
                                    *(a for k, v in LOSSLESS.items() for a in ("-p", f"{k}={v}")),
                                    "-f", str(video)],
                                   stdout=subprocess.DEVNULL, stderr=open(out / f"{s['song']}.wf-recorder.log", "w"))
            time.sleep(1.5)                 # wf-recorder's first frames
            gs.call("tap_key", scancode=RETURN)
            while sp.in_list():
                pass
            a_leave = at()
            start = sp.wait(sp.playing, 30, "song screen")
            title = sp.title()
            note(f"{s['song']} \"{title}\": {s['seconds']:.1f} s{' + a faded tail' if s['loops'] else ''}")
            limit = start + s["seconds"] + (plan["tail"] if s["loops"] else 0)
            while time.monotonic() < limit and sp.playing():
                time.sleep(0.05)
            if sp.playing():                # a loop, or a song that overran its pass
                a_end = at()
                sp.key(ESC)
            else:
                a_end = at() + END_S
            sp.wait(sp.in_list, 10, "file list after the song")
            while at() < a_end + 0.2:
                time.sleep(0.05)
            rec.send_signal(signal.SIGINT)
            rec.wait(timeout=30)
            takes.append(Take(s["song"], title, str(video), round(a_leave - LEAD_S, 4), round(a_end, 4),
                              round(a_leave, 4), s["loops"]))


def scene_change(video: Path, after: float = 0.5, within: float = 6.0) -> float:
    """The time of the frame, between `after` and `within` s, most unlike the one before it:
    SenseiPlay's list giving way to the song's screen (its border and frame stay, so ffmpeg's
    scene score is only about 0.08 there, against 0.01 for anything else seen)."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(video), "-t", str(within),
                        "-vf", "select='gte(scene,0)',metadata=print", "-an", "-f", "null", "-"],
                       capture_output=True, text=True, check=True)
    frames = re.findall(r"pts_time:([0-9.]+)[^\n]*\n[^\n]*scene_score=([0-9.]+)", p.stderr)
    scored = [(float(sc), float(t)) for t, sc in frames if float(t) >= after]
    if not scored or max(scored)[0] < SCENE:
        raise RuntimeError(f"{video}: no change of screen found")
    return max(scored)[1]


def border_box(a) -> tuple[int, int, int, int]:
    """(w, h, x, y) of the IIgs display in an RGB frame (h, w, 3): the box of its border colour,
    read at the left edge of the middle row (cage's background and GSSquared's menu bar are greys).
    Edge rows and columns the border doesn't fill are left out: GSSquared's last three rows stop
    60 pixels short, which showed as a dark sliver in the corner. Sizes are even (4:2:0)."""
    import numpy as np
    a = a.astype(int)
    row = a[a.shape[0] // 2]
    grey = np.abs(row - row.mean(1, keepdims=True)).max(1) < 12
    if grey.all():
        raise ValueError("no IIgs display found")
    m = np.abs(a - row[int(np.argmax(~grey)) + 8]).max(2) < 24      # 8 in: past the blended edge
    cols = m.sum(0)
    xs = np.flatnonzero(cols > 0.95 * cols.max())
    x0, x1 = int(xs[0]), int(xs[-1])
    ys = np.flatnonzero(m[:, x0:x1 + 1].mean(1) > 0.99)
    y0, y1 = int(ys[0]), int(ys[-1])
    w, h = x1 - x0 + 1, y1 - y0 + 1
    return w - w % 2, h - h % 2, x0, y0


def display_box(video: Path, at: float) -> tuple[int, int, int, int]:
    """border_box of the frame at `at` s."""
    import numpy as np
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                            "-of", "json", str(video)], capture_output=True, text=True, check=True)
    st = json.loads(probe.stdout)["streams"][0]
    frame = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-i", str(video), "-frames:v", "1",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    try:
        return border_box(np.frombuffer(frame, np.uint8).reshape(st["height"], st["width"], 3))
    except ValueError as e:
        raise RuntimeError(f"{video}: {e} at {at:.2f} s") from None


def check_sound(take: Take, sound: Path, mod: Path, tables) -> list[str]:
    """The take's dropouts (capturecheck.dropouts), from the sound as the emulator wrote it."""
    import numpy as np
    pcm = np.fromfile(sound, "<i2", count=2 * int((take.a_end - take.a_start) * RATE),
                      offset=FRAME_BYTES * int(take.a_start * RATE)).reshape(-1, 2)
    ref, _ = docrender.render_wav(docrender.read_mod(mod.read_bytes()), tables,
                                  docrender.volume_gains(None), RATE, 0.1)
    return capturecheck.dropouts(pcm, ref)


def finish(take: Take, sound: Path, out: Path) -> Path:
    """The take's picture and sound lined up, trimmed, cropped, faded if it loops: the
    lossless master <song>.mkv."""
    video = Path(take.video)
    v_leave = scene_change(video)
    v_start = v_leave - (take.a_leave - take.a_start)
    if v_start < 0:
        raise RuntimeError(f"{video}: starts {-v_start:.2f} s too late to line up")
    w, h, x, y = display_box(video, v_leave + 1.5)
    dur = take.a_end - take.a_start
    # a constant frame rate: the capture has a frame only when the picture changes, on a 1 ms clock
    vf, af = f"crop={w}:{h}:{x}:{y},fps={FPS}", "anull"
    if take.loops:
        vf += f",fade=t=out:st={dur - FADE_S:.3f}:d={FADE_S}"
        af = f"afade=t=out:st={dur - FADE_S:.3f}:d={FADE_S}"
    master = out / f"{take.song}.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-ss", f"{v_start:.3f}", "-t", f"{dur:.3f}", "-i", str(video),
                    "-f", "s16le", "-ar", str(RATE), "-ac", "2",
                    "-ss", f"{take.a_start:.4f}", "-t", f"{dur:.3f}", "-i", str(sound),
                    "-map", "0:v", "-map", "1:a", "-vf", vf, "-af", af,
                    "-c:v", "libx264rgb", "-preset", "medium", "-qp", "0", "-c:a", "flac",
                    "-metadata", f"title={take.title or take.song}", str(master)], check=True)
    return master


def plan_songs(game: games.GameInfo, variant: str, only: list[str]) -> list[dict]:
    mods = sorted((game.build_dir / "ntp" / variant).glob(f"{game.prefix}*.mod"))
    if only:
        want = {s.upper() if s.upper().startswith(game.prefix) else game.prefix + s for s in only}
        mods = [m for m in mods if m.stem.upper() in want]
        if missing := want - {m.stem.upper() for m in mods}:
            raise SystemExit(f"no MOD for {', '.join(sorted(missing))} in {game.build_dir / 'ntp' / variant}")
    songs = []
    for m in mods:
        seconds, loops = docrender.song_pass(docrender.read_mod(m.read_bytes()))
        songs.append({"song": m.stem.upper(), "seconds": seconds, "loops": loops})
    return songs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("songs", nargs="*", help="song numbers or names (150, MI150); default every song")
    games.add_argument(ap)
    ap.add_argument("--variant", default="inst-per-song")
    ap.add_argument("--disk", type=Path, help="default build/<game>/disks/<prefix>.NTP.PO")
    ap.add_argument("--out", type=Path, help="default build/<game>/capture/<variant>/")
    ap.add_argument("--speed", default="7.159mhz")
    ap.add_argument("--tail", type=float, default=4.0, help="seconds of a looping song's next pass, faded")
    ap.add_argument("--mcp", type=Path, default=Path("vendor/bin/gs2-mcp"))
    ap.add_argument("--gs2", type=Path, default=Path(gs2client.DEFAULT_GS2))
    ap.add_argument("--make-tables", type=Path, default=Path("vendor/ntp/src/make_tables.php"))
    ap.add_argument("--keep-raw", action="store_true", help="keep the raw video and sound")
    ap.add_argument("--inner", type=Path, help=argparse.SUPPRESS)      # inside cage: the plan
    args = ap.parse_args(argv)

    if args.inner:
        plan = json.loads(args.inner.read_text())
        takes: list[Take] = []
        try:
            record(plan, takes)
            result = {"ok": True}
        except Exception as e:  # noqa: BLE001 - reported by the outer process
            result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        result["takes"] = [asdict(t) for t in takes]     # the songs done, either way
        Path(plan["result"]).write_text(json.dumps(result, indent=1))
        return 0

    if sys.platform != "linux" or (missing := [t for t in TOOLS if not shutil.which(t)]):
        why = "Linux only" if sys.platform != "linux" else f"needs {', '.join(missing)}"
        print(f"emu-record: {why} (cage, wf-recorder, ffmpeg); skipped")
        return 0
    for p in (args.mcp, args.gs2):
        if not p.exists():
            raise SystemExit(f"{p} missing (just setup)")
    game = games.load(args.game)
    disk = (args.disk or game.build_dir / "disks" / f"{game.prefix}.NTP.PO").resolve()
    if not disk.exists():
        raise SystemExit(f"{disk} missing (just disk)")
    out = (args.out or game.build_dir / "capture" / args.variant).resolve()
    out.mkdir(parents=True, exist_ok=True)
    songs = plan_songs(game, args.variant, args.songs)
    if not songs:
        raise SystemExit(f"no songs in {game.build_dir / 'ntp' / args.variant}")

    config = out / "capture.gs2"
    write_config(config, f"{game.label} capture", args.speed, {7: "bazfast3"}, [Disk(7, 1, str(disk))],
                 {bram.STARTUP_SLOT: 7, bram.SLOT_INTERNAL[6]: 1, bram.SLOT_INTERNAL[7]: 1},
                 _read_hex(Path("config/emu/default-bram.hex")))
    sound = out / "session.s16"
    plan = {"out": str(out), "config": str(config), "sound": str(sound), "folder": folder_name(args.variant),
            "songs": songs, "tail": args.tail, "mcp": str(args.mcp.resolve()), "gs2": str(args.gs2.resolve()),
            "result": str(out / "result.json")}
    plan_file = out / "plan.json"
    plan_file.write_text(json.dumps(plan, indent=1))
    result_path = Path(plan["result"])
    result_path.unlink(missing_ok=True)
    progress = out / "progress.log"
    progress.write_text("")

    env = dict(os.environ, WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1")
    deadline = time.monotonic() + sum(s["seconds"] + args.tail + 30 for s in songs) + BOOT_TIMEOUT_S + 60
    shown = 0

    def echo() -> None:
        nonlocal shown
        lines = progress.read_text().splitlines()
        for line in lines[shown:]:
            print(line, flush=True)
        shown = len(lines)

    with open(out / "cage.log", "w") as log:
        cage = subprocess.Popen(["cage", "--", sys.executable, "-m", "migs.emurecord", "--inner", str(plan_file)],
                                env=env, stdout=log, stderr=subprocess.STDOUT)
        while cage.poll() is None:
            if time.monotonic() > deadline:
                cage.terminate()
                cage.wait()
                break
            echo()
            time.sleep(0.5)
        echo()
    if not result_path.exists():
        raise SystemExit(f"emu-record: the run inside cage gave no result (see {out / 'cage.log'})")
    result = json.loads(result_path.read_text())
    os.nice(int(os.environ.get("MIGS_NICE", "10")))      # the encodes: a build step (CLAUDE.md)
    tables, failed = docrender.period_tables(args.make_tables), []
    for t in result["takes"]:
        take = Take(**t)
        master = finish(take, sound, out)
        mod = game.build_dir / "ntp" / args.variant / f"{take.song}.mod"
        bad = check_sound(take, sound, mod, tables)
        bad_master = out / f"{take.song}.bad.mkv"
        bad_master.unlink(missing_ok=True)
        if bad:
            failed.append(take.song)
            master = master.rename(bad_master)
        if not args.keep_raw:
            Path(take.video).unlink()
            (out / f"{take.song}.wf-recorder.log").unlink(missing_ok=True)
        print(f"{master} ({take.a_end - take.a_start:.1f} s): "
              + ("DROPOUTS: " + "; ".join(bad) if bad else "no dropouts"))
    if not result["ok"]:
        raise SystemExit(f"emu-record: {result['error']} (see {out / 'cage.log'}; the songs before it are done)")
    if not args.keep_raw:
        sound.unlink()
    if failed:
        raise SystemExit(f"emu-record: dropouts in {', '.join(failed)} (kept as .bad.mkv): record again, "
                         "with less running on this machine")
    return 0


if __name__ == "__main__":
    sys.exit(main())
