# SPDX-License-Identifier: GPL-3.0-or-later
"""The MT-32's own sound data, read from the user's ROMs: every preset timbre's partials
(control ROM) and the PCM samples they play (PCM ROM).

The layouts are Munt's (vendor/munt/src/mt32emu/src, munt_2_8_3; docs/mt32-rom.md):
- Synth.cpp `ControlROMMaps`: where each control ROM keeps its PCM table, timbre maps and
  rhythm settings; `initTimbres`/`initCompressedTimbre`: timbre records; `initPCMList`: the
  PCM table; `loadPCMROM`: the PCM ROM's bit order.
- Structures.h `TimbreParam`: the 246-byte timbre record (14 common bytes, 4 x 58 per partial).
- Part.cpp `PartialStruct`/`PartialMixStruct`: what partial structures 1-13 mean.
- TVP.cpp `calcBasePitch`: a partial's pitch (4096 units an octave).
- LA32WaveGenerator.cpp `pcmSampleToLogSample` / `unlog`: PCM samples are logarithmic.

Nothing from the ROMs is written into the repository; this reads them where the user put them.
"""

from __future__ import annotations

import argparse
import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CONTROL_ROM_SIZE = 65536
TIMBRE_SIZE = 246
COMMON_SIZE = 14
PARTIAL_SIZE = 58
PCM_ROM_SAMPLES = 256 * 1024          # MT-32: a 512 KB file, 2 bytes a sample


@dataclass(frozen=True)
class RomMap:
    """Synth.cpp ControlROMMaps columns used here."""
    name: str
    pcm_table: int
    pcm_count: int
    timbre_a: int
    timbre_a_offset: int
    timbre_a_compressed: bool
    timbre_b: int
    timbre_b_offset: int
    timbre_b_compressed: bool
    timbre_r: int
    timbre_r_count: int
    rhythm: int
    rhythm_count: int


# Control ROMs by SHA-1 (ROMInfo.cpp) -> map (Synth.cpp). The old MT-32 ROMs share one layout.
_OLD = dict(pcm_table=0x3000, pcm_count=128, timbre_a=0x8000, timbre_a_offset=0x0000,
            timbre_a_compressed=False, timbre_b=0xC000, timbre_b_offset=0x4000,
            timbre_b_compressed=False, timbre_r=0x3200, timbre_r_count=30, rhythm_count=85)
ROM_MAPS = {
    "5a5cb5a77d7d55ee69657c2f870416daed52dea7": RomMap("ctrl_mt32_1_04", rhythm=0x73A6, **_OLD),
    "e17a3a6d265bf1fa150312061134293d2b58288c": RomMap("ctrl_mt32_1_05", rhythm=0x7414, **_OLD),
    "a553481f4e2794c10cfe597fef154eef0d8257de": RomMap("ctrl_mt32_1_06", rhythm=0x7414, **_OLD),
    "b083518fffb7f66b03c23b7eb4f868e62dc5a987": RomMap("ctrl_mt32_1_07", rhythm=0x73FE, **_OLD),
    "7b8c2a5ddb42fd0732e2f22b3340dcf5360edf92": RomMap("ctrl_mt32_bluer", rhythm=0x741C, **_OLD),
}
PCM_ROMS = {"f6b1eebc4b2d200ec6d3d21d51325d5b48c60252": "pcm_mt32"}

# Part.cpp: per structure 1-13, bit 1 = the pair's first partial is PCM, bit 0 = its second;
# mix 0 = the two added, 1 = first + ring(first, second), 2 = ring only, 3 = added (other order).
PARTIAL_STRUCT = (0, 0, 2, 2, 1, 3, 3, 0, 3, 0, 2, 1, 3)
PARTIAL_MIX = (0, 1, 0, 1, 1, 0, 1, 3, 3, 2, 2, 2, 2)
MIX_NAMES = {0: "+", 1: "+ring", 2: "ring", 3: "+"}


@dataclass(frozen=True)
class Partial:
    index: int               # 0-3
    pcm: bool                # plays a PCM sample (else the square/saw synth wave through the TVF)
    wave: int                # PCM sample number (pcm), else 0 square / 1 saw
    coarse: int              # semitones from the key (wg.pitchCoarse - 36)
    fine: int                # cents (wg.pitchFine - 50)
    keyfollow: int           # wg.pitchKeyfollow, 0-16 (11 = 1: normal)
    pulse_width: int
    tvf_cutoff: int
    tvf_resonance: int
    tvf_env_depth: int
    tva_level: int           # 0-100
    tva_velo: int
    tva_time: tuple[int, ...]    # 5 times, 0-100
    tva_level_env: tuple[int, ...]  # 4 levels (the last is the sustain), 0-100
    lfo_rate: int
    lfo_depth: int
    pitch_env_depth: int

    @classmethod
    def unpack(cls, i: int, r: bytes, pcm: bool) -> Partial:
        # Structures.h PartialParam: wg 0-7, pitchEnv 8-19, pitchLFO 20-22, tvf 23-40, tva 41-57
        return cls(i, pcm, r[5] if pcm else r[4] & 1, r[0] - 36, r[1] - 50, r[2], r[6],
                   r[23], r[24], r[28], r[41], r[42], tuple(r[49:54]), tuple(r[54:58]),
                   r[20], r[21], r[8])

    def describe(self, pcm_names: dict[int, str] | None = None) -> str:
        what = (f"PCM {self.wave + 1}" + (f" {pcm_names[self.wave]}" if pcm_names and self.wave in pcm_names else "")
                if self.pcm else ("SQU" if self.wave == 0 else "SAW") + f" cut {self.tvf_cutoff} res {self.tvf_resonance}")
        pitch = f"{self.coarse:+d}st{self.fine:+d}c" + ("" if self.keyfollow == 11 else f" kf{self.keyfollow}")
        return (f"p{self.index + 1} {what:<22} {pitch:<12} lvl {self.tva_level:3d} "
                f"T{'/'.join(map(str, self.tva_time))} L{'/'.join(map(str, self.tva_level_env))}"
                + (f" lfo {self.lfo_rate}/{self.lfo_depth}" if self.lfo_depth else ""))


@dataclass(frozen=True)
class Timbre:
    name: str
    structure12: int         # 1-13
    structure34: int
    mute: int                # bit n: partial n plays
    no_sustain: bool
    partials: tuple[Partial, ...]   # the playing ones only

    @classmethod
    def unpack(cls, d: bytes) -> Timbre:
        s12, s34, mute = d[10], d[11], d[12]
        parts = []
        for i in range(4):
            if not (mute >> i) & 1:
                continue
            st = s12 if i < 2 else s34
            pcm = bool(PARTIAL_STRUCT[st] & (2 if i % 2 == 0 else 1))
            parts.append(Partial.unpack(i, d[COMMON_SIZE + i * PARTIAL_SIZE:COMMON_SIZE + (i + 1) * PARTIAL_SIZE], pcm))
        return cls(d[:10].decode("latin-1").rstrip(), s12 + 1, s34 + 1, mute, bool(d[13]), tuple(parts))

    def pairs(self) -> list[tuple[int, list[Partial]]]:
        """(structure, partials) per partial pair that plays."""
        out = []
        for pair, st in ((0, self.structure12), (1, self.structure34)):
            ps = [p for p in self.partials if p.index // 2 == pair]
            if ps:
                out.append((st, ps))
        return out


@dataclass(frozen=True)
class PcmWave:
    addr: int                # sample index in the PCM ROM
    length: int              # samples
    loop: bool
    pitch: int               # added to the partial's pitch (4096 an octave)
    no_master_tune: bool = False   # length byte bit 0: master tune doesn't move it (TVP::updatePitch)


@dataclass
class ControlRom:
    map: RomMap
    data: bytes

    def timbre_bytes(self, number: int) -> bytes:
        """Preset timbre 0-127's 246 bytes (group A 0-63, B 64-127: patch n plays timbre n,
        Synth.cpp), as a custom timbre SysEx would carry them."""
        group = number // 64
        tmap, off, comp = ((self.map.timbre_a, self.map.timbre_a_offset, self.map.timbre_a_compressed) if group == 0
                           else (self.map.timbre_b, self.map.timbre_b_offset, self.map.timbre_b_compressed))
        return self._timbre_bytes(tmap, off, number % 64, comp)

    def timbre(self, number: int) -> Timbre:
        return Timbre.unpack(self.timbre_bytes(number))

    def rhythm_timbre(self, number: int) -> Timbre:
        """Rhythm timbre R1-R30 (0-29); always stored compressed."""
        return Timbre.unpack(self._timbre_bytes(self.map.timbre_r, 0, number, True))

    def rhythm_key(self, key: int) -> tuple[int, int, int, bool]:
        """(timbre, output level, pan, reverb) of rhythm key 24-108 (timbre >= 64 = R1...)."""
        at = self.map.rhythm + (key - 24) * 4
        return self.data[at], self.data[at + 1], self.data[at + 2], bool(self.data[at + 3])

    def _timbre_bytes(self, tmap: int, offset: int, n: int, compressed: bool) -> bytes:
        addr = (self.data[tmap + 2 * n + 1] << 8 | self.data[tmap + 2 * n]) + offset
        if not compressed:
            return self.data[addr:addr + TIMBRE_SIZE]
        # initCompressedTimbre: a muted partial (other than the first) isn't stored; the
        # previous stored partial is used in its place
        out = bytearray(self.data[addr:addr + COMMON_SIZE])
        mute, src = out[12], addr + COMMON_SIZE
        for t in range(4):
            if t and not (mute >> t) & 1:
                src -= PARTIAL_SIZE
            out += self.data[src:src + PARTIAL_SIZE]
            src += PARTIAL_SIZE
        return bytes(out)

    def pcm_table(self) -> list[PcmWave]:
        out = []
        for i in range(self.map.pcm_count):
            pos, ln, plsb, pmsb = self.data[self.map.pcm_table + 4 * i:self.map.pcm_table + 4 * i + 4]
            out.append(PcmWave(pos * 0x800, 0x800 << ((ln & 0x70) >> 4), bool(ln & 0x80), pmsb << 8 | plsb,
                               bool(ln & 1)))
        return out


def read_control(path: Path) -> ControlRom:
    data = path.read_bytes()
    sha = hashlib.sha1(data).hexdigest()
    if sha not in ROM_MAPS:
        raise ValueError(f"{path}: not a control ROM this reader knows (SHA-1 {sha}; known: old MT-32 1.04-1.07, BlueRidge)")
    return ControlRom(ROM_MAPS[sha], data)


_PCM_BIT_ORDER = (0, 9, 1, 2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15, 8)


def decode_pcm_rom(raw: bytes) -> np.ndarray:
    """The PCM ROM's 16-bit words with their bits unscrambled (Synth.cpp loadPCMROM), as int16."""
    b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 2).astype(np.uint16)
    s, c = b[:, 0], b[:, 1]
    word = np.zeros(len(b), dtype=np.uint16)
    for u, o in enumerate(_PCM_BIT_ORDER):
        bit = (s >> (7 - o)) & 1 if o < 8 else (c >> (7 - (o - 8))) & 1
        word |= (bit << (15 - u)).astype(np.uint16)
    return word.view(np.int16)


def pcm_linear(log_samples: np.ndarray) -> np.ndarray:
    """Log PCM samples -> linear, -1..1 (LA32WaveGenerator: log value = (32787 - |s|) * 2 in
    4096ths of an octave of attenuation from full scale, sign = the sample's sign)."""
    s = log_samples.astype(np.int32)
    att = (32787 - (s & 32767)) * 2
    lin = np.exp2(-att / 4096.0)
    return np.where(s < 0, -lin, lin)


def read_pcm_log(path: Path) -> np.ndarray:
    """The PCM ROM's samples as the LA32 reads them: log words (decode_pcm_rom), int16."""
    raw = path.read_bytes()
    sha = hashlib.sha1(raw).hexdigest()
    if sha not in PCM_ROMS:
        raise ValueError(f"{path}: not the MT-32 PCM ROM (SHA-1 {sha})")
    return decode_pcm_rom(raw)


def read_pcm(path: Path) -> np.ndarray:
    """The PCM ROM's samples, linear (-1..1)."""
    return pcm_linear(read_pcm_log(path))


def with_partials(timbre: bytes, keep: int) -> bytes:
    """The timbre with only the partials in bit mask `keep` playing (its partial-mute byte)."""
    b = bytearray(timbre)
    b[12] = b[12] & keep
    return bytes(b)


def pcm_wave(pcm: np.ndarray, w: PcmWave) -> np.ndarray:
    return pcm[w.addr:w.addr + w.length]


def pitch_hz(pitch: int) -> float:
    """A partial pitch (TVP units) as Hz: 37133 + key 60 is middle C at 261.63 Hz (calcBasePitch)."""
    return 261.6256 * 2 ** ((pitch - 37133) / 4096)


def main(argv: list[str] | None = None) -> int:
    from . import games, mt32, sounds
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    games.add_argument(ap)
    ap.add_argument("--roms", type=Path, default=Path("original files/mt-32 roms"))
    ap.add_argument("--all", action="store_true", help="every preset, not only the game's")
    args = ap.parse_args(argv)
    ctrl = read_control(args.roms / "MT32_Control.ROM")
    print(f"control ROM: {ctrl.map.name}")
    if args.all:
        progs = list(range(128))
    else:
        spec = sounds.load(games.load(args.game).config("mt32sounds.toml"))
        progs = sorted({p for m in spec.get("melodic", []) for p in m.get("covers", [m["program"]])})
    for p in progs:
        t = ctrl.timbre(p)
        print(f"\n{p:3d} {mt32.MT32_PRESET_NAMES[p]:<12} timbre {t.name!r} structures {t.structure12}/{t.structure34}"
              f"{' no-sustain' if t.no_sustain else ''}")
        for st, ps in t.pairs():
            print(f"    pair {st:2d} ({MIX_NAMES[PARTIAL_MIX[st - 1]]})")
            for q in ps:
                print("      " + q.describe())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
