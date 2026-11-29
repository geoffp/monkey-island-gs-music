#!/usr/bin/env python3
# Run: uv run python -I tools/ntp_rom_pitch.py [variant]   (needs the game data, MT-32 ROMs and a built variant; plans/midisynth-rom-all.md R6)
"""R0's ROM pitch per key, for NTP: each PCM partial's LA32 pitch at the played key against an
equal-tempered transposition of the NTP zone sampled nearest it (zone keys from the MOD's sample
names; a plain name is the sound's spec key). Cents, weighted by notes."""
import math, re, sys
from collections import Counter
from pathlib import Path
import numpy as np
from migs import la32pcm, msbank, mt32rom, mt32tvp, sounds, games
from migs.ntpsong import read_notes
variant = sys.argv[1] if len(sys.argv) > 1 else "inst-per-song"
roms = Path("original files/mt-32 roms")
ctrl = mt32rom.read_control(roms / "MT32_Control.ROM"); tab = ctrl.pcm_table()
game = games.load("monkey"); shared = sounds.load(game.config("mt32sounds.toml"), bank=game.label)
rom_cents = lambda r, w, k: 1200 * math.log2(int(la32pcm.step(mt32tvp.base_pitch(mt32tvp.TvpParams.unpack(r), k, w.pitch))))
def names(mod):
    b = Path(mod).read_bytes()
    return [b[20 + 30 * i:42 + 30 * i].split(b"\0")[0].decode("latin1").strip() for i in range(31)]
rows = {}
for path in sorted(Path("build/monkey/extracted/midi/mt32").glob("1*.mid")):
    sid = path.stem[:3]; notes, cp = read_notes(path)[:2]
    spec = msbank.song_spec(shared, notes, cp, f"MI{sid}")
    sn = names(f"build/monkey/ntp/{variant}/MI{sid}.mod")
    for m in spec["melodic"]:
        if m["program"] >= 128:
            continue
        nm = m["name"].strip()
        # NTP's sample names are mt32sounds.toml's (Elec Organ, not Elec Org 2): any sound covering the program
        ntp = [(e["name"].strip(), e["key"]) for e in shared["melodic"] if m["program"] in e.get("covers", [e.get("program")])
               or e.get("program") == m["program"]]
        zk = sorted({int(x.rsplit(" ", 1)[1]) if re.fullmatch(re.escape(n) + r" \d+", x) else k
                     for n, k in ntp for x in sn if x == n or re.fullmatch(re.escape(n) + r" \d+", x)}) or [m["key"]]
        keys = Counter(n.key for n in notes if n.channel != 9 and n.program in m["covers"])
        tb = ctrl.timbre_bytes(m["program"]); t = mt32rom.Timbre.unpack(tb)
        for q in t.partials:
            if not q.pcm:
                continue
            r = la32pcm.partial_bytes(tb, q.index); w = tab[q.wave]
            if mt32tvp.TvpParams.unpack(r).keyfollow != 16:
                continue                    # not tracking the key a semitone a step (wave 54 breaths, Ice Rain's glide)
            for k, n in keys.items():
                z = min(zk, key=lambda z: abs(z - k))
                err = (k - z) * 100 - (rom_cents(r, w, k) - rom_cents(r, w, z))
                row = rows.setdefault((nm, q.index + 1, q.wave + 1), {"e": [], "songs": set(), "zones": set()})
                row["e"].append((abs(err), err, k, n, sid)); row["songs"].add(sid); row["zones"].add(len(zk))
def wq(e, q):
    e = sorted((a, n) for a, _, _, n, _ in e); c = np.cumsum([n for _, n in e]); return e[int(np.searchsorted(c, q * c[-1]))][0]
print(f"{variant}: sound | partial | PCM | songs | zones | notes | median | p90 | worst | notes over 5 c / 10 c")
tot = Counter()
for (nm, p, wv), row in sorted(rows.items(), key=lambda kv: -wq(kv[1]["e"], .9)):
    e = row["e"]; worst = max(e); nn = sum(x[3] for x in e)
    o5 = sum(x[3] for x in e if x[0] > 5); o10 = sum(x[3] for x in e if x[0] > 10)
    tot.update(notes=nn, o5=o5, o10=o10)
    print(f"{nm} | p{p} | {wv} | {','.join(sorted(row['songs']))} | {'/'.join(map(str, sorted(row['zones'])))} | {nn} | "
          f"{wq(e, .5):.1f} | {wq(e, .9):.1f} | {worst[1]:+.1f} c key {worst[2]} MI{worst[4]} | {o5} / {o10}")
print("total", dict(tot))
