#!/usr/bin/env python3
# Run: uv run python -I tools/rom_pitch_table.py   (needs the game data and MT-32 ROMs; plans/midisynth-rom-all.md R0)
"""R0: the pitch the LA32 plays a PCM partial at, per key, against MIDI Synth's equal-tempered
transposition of a wave sampled at the slot's key (cents; MIDI Synth's own fine step, 1.56 c,
adds at most +-0.78 c per wave on top)."""
import math
from collections import Counter
from pathlib import Path
from migs import la32pcm, msbank, mt32rom, mt32tvp, sounds, games
from migs.ntpsong import read_notes
roms = Path("original files/mt-32 roms")
ctrl = mt32rom.read_control(roms / "MT32_Control.ROM"); tab = ctrl.pcm_table()
game = games.load("monkey"); shared = sounds.load(game.config("mt32sounds.toml"), bank=game.label)
rom_cents = lambda r, w, k: 1200 * math.log2(int(la32pcm.step(mt32tvp.base_pitch(mt32tvp.TvpParams.unpack(r), k, w.pitch))))
rows = {}
for path in sorted(Path("build/monkey/extracted/midi/mt32").glob("1*.mid")):
    notes, cp = read_notes(path)[:2]
    spec = msbank.song_spec(shared, notes, cp, f"MI{path.stem[:3]}")
    for m in spec["melodic"]:
        if m["program"] >= 128:
            continue
        keys = Counter(n.key for n in notes if n.channel != 9 and n.program in m["covers"])
        tb = ctrl.timbre_bytes(m["program"]); t = mt32rom.Timbre.unpack(tb)
        for q in t.partials:
            if not q.pcm:
                continue
            r = la32pcm.partial_bytes(tb, q.index); w = tab[q.wave]
            kf = mt32tvp.TvpParams.unpack(r).keyfollow
            base = rom_cents(r, w, m["key"])
            for k, n in keys.items():
                err = (k - m["key"]) * 100 - (rom_cents(r, w, k) - base)
                row = rows.setdefault((m["name"].strip(), q.index + 1, q.wave + 1, kf), {"err": [], "notes": 0, "songs": set()})
                row["err"].append((abs(err), err, k, n, path.stem[:3])); row["notes"] += n; row["songs"].add(path.stem[:3])
import numpy as np
def wq(row, q):
    e = sorted((a, n) for a, _, _, n, _ in row["err"]); c = np.cumsum([n for _, n in e]); return e[int(np.searchsorted(c, q * c[-1]))][0]
print("sound | partial | PCM | keyfollow | songs | notes | median | p90 | worst | at | notes over 5 c")
for (name, p, wv, kf), row in sorted(rows.items(), key=lambda kv: -max(e[0] for e in kv[1]["err"])):
    worst = max(row["err"]); over = sum(e[3] for e in row["err"] if e[0] > 5.0)
    print(f"{name} | p{p} | {wv} | {kf} | {','.join(sorted(row['songs']))} | {row['notes']} | {wq(row, .5):.1f} | {wq(row, .9):.1f} | {worst[1]:+.1f} c | key {worst[2]} (MI{worst[4]}) | {over}")
