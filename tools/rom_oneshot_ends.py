#!/usr/bin/env python3
# Run: uv run python -I tools/rom_oneshot_ends.py   (needs the game data and MT-32 ROMs; plans/midisynth-rom-all.md R0)
"""R0: each PCM one-shot's true end (LA32: ROM wave end at the TVP's step, or the TVA's end) against
where msrompcm.trimmed_length cuts Munt's render of it, at each MI1 slot key."""
from pathlib import Path
import numpy as np
from migs import la32pcm, msbank, msrompcm, mt32rom, sounds, games
from migs.munt import render, SR
from migs.ntpsong import read_notes
from migs.audio import onset
roms = Path("original files/mt-32 roms")
ctrl = mt32rom.read_control(roms / "MT32_Control.ROM"); rom = mt32rom.read_pcm_log(roms / "mt32_pcm.rom"); tab = ctrl.pcm_table()
game = games.load("monkey"); shared = sounds.load(game.config("mt32sounds.toml"), bank=game.label)
rn = lambda **kw: render(Path("vendor/munt/bin/mt32emu-smf2wav"), roms, Path("build/cache/mt32samples"), dry=True, **kw)
seen = set(); rows = []
for path in sorted(Path("build/monkey/extracted/midi/mt32").glob("1*.mid")):
    notes, cp = read_notes(path)[:2]
    spec = msbank.song_spec(shared, notes, cp, f"MI{path.stem[:3]}")
    hold = spec.get("hold_seconds", 2.0)
    for m in spec["melodic"]:
        if m["program"] >= 128:
            continue
        tb = ctrl.timbre_bytes(m["program"]); t = mt32rom.Timbre.unpack(tb)
        for q in t.partials:
            if not q.pcm or tab[q.wave].loop or (m["name"], q.index, m["key"]) in seen:
                continue
            seen.add((m["name"], q.index, m["key"]))
            w = tab[q.wave]
            r = la32pcm.render(tb, q.index, m["key"], rom, tab, hold=hold, seconds=hold + 2.5)
            mono = r.mono.astype(float)
            _, stop = la32pcm.positions(r.steps, w.length, False)
            nz = np.nonzero(mono)[0]; last = int(nz[-1]) + 1 if len(nz) else 0
            o = onset(mono)
            true40 = msrompcm.trimmed_length(mono[o:])
            x = rn(program=0, key=m["key"], hold=hold, timbre=mt32rom.with_partials(tb, 1 << q.index)); xo = onset(x)
            trim = msrompcm.trimmed_length(x[xo:])
            rows.append((m["name"].strip(), q.index + 1, q.wave + 1, m["key"], stop, last, o, true40, trim))
print("sound | partial | PCM | key | wave ends (sample) | last sound | LA32 to -40 dB | Munt trimmed | diff")
for name, p, wv, k, stop, last, o, t40, trim in rows:
    print(f"{name} | p{p} | {wv} | {k} | {stop} ({stop / SR * 1000:.0f} ms) | {last} | {t40} | {trim} | {trim - t40:+d}")
