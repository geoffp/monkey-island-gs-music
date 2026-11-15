# The MT-32's sound data, read from its ROMs

`src/migs/mt32rom.py` (`uv run mt32rom [--all]`) reads every preset timbre's partials from the
control ROM, and the PCM samples they play from the PCM ROM. The ROMs are the user's
(`original files/mt-32 roms/`) and are never written into the repository.

Sources: Munt `munt_2_8_3` (`vendor/munt/src/mt32emu/src`):
- `Synth.cpp`: `ControlROMMaps`, `initTimbres`, `initCompressedTimbre`, `initPCMList`, `loadPCMROM`, and the default patches (patch *n* = timbre group *n* / 64, number *n* % 64);
- `ROMInfo.cpp`: ROMs by SHA-1;
- `Structures.h`: `TimbreParam`, `ControlROMPCMStruct`;
- `Part.cpp`: `PartialStruct`, `PartialMixStruct`;
- `TVP.cpp`: `calcBasePitch`;
- `LA32WaveGenerator.cpp`: `pcmSampleToLogSample`, `unlog`.

## Layout
- **Our ROMs** (verified 2026-11-13):
  - control: "MT-32 Control BlueRidge" (SHA-1 `7b8c2a5d…`, `ctrl_mt32_bluer`);
  - PCM: the full MT-32 PCM ROM (`f6b1eebc…`).
- **The old MT-32 control ROM layout** (1.04–1.07 and BlueRidge):

  | what | where |
  |---|---|
  | PCM table | `$3000`, 128 entries of 4 bytes |
  | timbre group A | 64 little-endian addresses at map `$8000`, offset 0 |
  | timbre group B | map `$C000`, offset `$4000` |
  | rhythm timbres R1–R30 | map `$3200` |
  | rhythm key settings | 85 keys from 24, 4 bytes each, at `$741C` on BlueRidge |

- **Timbres** are 246 bytes: 14 common bytes, then 4 partials of 58 bytes each.
  - Common: name (10), structure 1-2, structure 3-4, partial mute (bit *n* = partial *n* plays), no-sustain.
  - Partial: WG 0–7, pitch envelope 8–19, pitch LFO 20–22, TVF 23–40, TVA 41–57.
  - Groups A and B are stored whole. The rhythm timbres are "compressed": a muted partial other than the first isn't stored, and the previous stored partial stands in for it.
- **Partial structures 1–13** (the `PartialStruct` and `PartialMixStruct` tables):
  - per pair, whether each partial is PCM or synth;
  - whether the pair is added, or ring-modulated (first + ring, or ring only).
- **Pitch** is in units of 1/4096 octave. Coarse 36 and fine 50 are no offset. Key 60 on a square wave is 37133, i.e. 261.63 Hz.
  - Most partials use pitch keyfollow 16 ("s2", ×8226/8192: a slight stretch).
- **PCM table entry:** position × 2048 is the address; bits 6–4 of the length byte give 2048 << n samples; bit 7 = loop; then a pitch word added to the partial's pitch.
- **PCM ROM:** 16-bit words with scrambled bits (`loadPCMROM` order). Each sample is a sign bit plus a 15-bit log magnitude. The attenuation is (32787 − magnitude) × 2, in 1/4096 octave below full scale.

## What MI1 plays
MI1 has no custom timbres, so all 22 programs it plays are ROM presets. Run `uv run mt32rom` for the full list. Common patterns:
- **Detuned pairs of synth partials,** the MT-32's chorus:
  - ±5 cents: Trombone 1, Fr Horn 1, Shakuhachi, Fantasy, Ice Rain, Syn Brass4;
  - ±6 cents: Chorale;
  - 0/+10 cents: Str Sect 3;
  - +3/−3 cents, one partial in each pair: Elec Org 2.
- **A PCM attack partial with its own decaying envelope** over sustained synth partials: Trombone 1/2 (PCM 23), Violin 2 (PCM 46), Marimba, Vibe 1.
- **Pitch LFO** on most synth partials. MIDI Synth has no LFO.
- **Ring modulation** only in Sax 1 (pair 1-2) and BottleBlow (pair 3-4).

## Measured: a timbre is the sum of its two pairs (2026-11-13)
- **Method:** render each preset through Munt three ways: the ROM's timbre bytes sent as a custom timbre, then the same with only one pair playing (the partial-mute byte), then the other pair.
- **The ROM reader is exact:** the ROM timbre renders identically to the preset (−168 dB).
- **The two pairs add up to the full render** within −47 to −55 dB:

  | timbre | pairs added up (pair 2 shifted) |
  |---|---|
  | Pipe Org 2 | −55.0 dB |
  | Shakuhachi | −52.7 dB (1 sample) |
  | Elec Org 2 | −49.9 dB |
  | Fr Horn 1 | −48.8 dB (50 samples) |
  | Trombone 1 | −48.2 dB (38 samples) |
  | Chorale | −47.7 dB (70 samples) |
  | Sax 1 | −47.4 dB (7 samples) |

  - The shifts are not the MT-32's doing: `smf2wav` drops leading silence, so a render whose sound starts later is trimmed differently. Unaligned, the residual sits in the first 0.2 s (−6 to −15 dB).
- **Within one pair, the two partials add up too.** Str Sect 3: −48.6 dB; Violin 2: −26.8 dB unaligned.

This is the basis for the `pairs` MIDI Synth design (`src/migs/msbank.py`, docs/iigs-midisynth.md "Per-song banks"). A MIDI Synth voice is likewise the sum of two generators, each with its own envelope.
