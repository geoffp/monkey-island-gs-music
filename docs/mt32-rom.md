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

## TVA envelopes (2026-11-21)
`src/migs/mt32tva.py` runs a partial's amplitude envelope (TVA) from its ROM timbre bytes the way Munt does, integer for integer. `uv run mt32tva` compares the result with Munt's renders. Sources: Munt `munt_2_8_3`, `TVA.cpp` (`calcBasicAmp`, `calcBiasAmpSubtractions`, `calcVeloAmpSubtraction`, `calcKeyTimeSubtraction`, `reset`, `nextPhase`, `startDecay`), `LA32Ramp.cpp` (`startRamp`, `nextValue`), `Tables.cpp` (`levelToAmpSubtraction`, `envLogarithmicTime`, `masterVolToAmpSubtraction`, `exp9`), `Partial.cpp` `getAmpValue`, `LA32WaveGenerator.cpp` (PCM stepping, log samples), `Part.cpp` (no-sustain timbres ignore note-off).
- **TVA bytes** (partial bytes 41–57): level, velocity sensitivity, bias point/level ×2, time key-follow, time velocity sensitivity, 5 times (0–100), 4 levels (0–100; the 4th is the sustain).
- **Amp scale:** a ramp value *a* (0–255) is a log attenuation of (65544 − 256*a*)/4096 octaves, so 16 units an octave (0.376 dB a unit); 255 is full level.
- **Levels are dB above a base amp:**
  - base = 155 − master volume − part volume − expression − bias − `levelToAmpSubtraction[level]` − velocity term − resonance/2;
  - velocity term = |s − 50| − (s − 50)(velocity − 64)/64, with s the velocity sensitivity;
  - each envelope target is base + level, so level 100 is 37.6 dB above level 0.
  - **An MT-32 envelope is therefore piecewise linear in dB**, where MIDI Synth's is linear in amplitude.
- **Phases:** attack (time 1 to level 1), then time 2 to level 2, time 3 to level 3, time 4 to level 4, then the sustain holds until note-off. A time of 0 is an instant jump. If level 4 is 0, the partial ends after phase 4; if levels 3 and 4 are 0, after phase 3, and so on.
  - A no-sustain timbre goes straight from phase 4 into its release and ignores note-off.
  - At note-off the release ramps to 0 from wherever the envelope is, with increment −time 5.
- **Segment times:** increment = `envLogarithmicTime[depth]` − time = ⌈64 + 8 log₂ depth⌉ − T. The ramp's step per sample is about 2^((increment + 24)/8) / 2^18 amp units, so a segment takes about 2^(7 + T/8) samples at 32 kHz (4 ms × 2^(T/8)) **whatever its depth**. Each phase then waits 7 samples (the ramp's interrupt delay).
  - The attack time is shortened by (velocity − 64) >> (6 − time velocity sensitivity).
  - Times 2–4 are shortened by (key − 60) >> (5 − time key-follow); the release isn't.
  - The release takes depth / 2^((152 − T5)/8 − 18) samples: a fixed rate in dB per second.
- **PCM partials carry their own contour.** A PCM partial's output is its TVA times the PCM sample, which is one-shot unless its table loop bit is set. Xylophone's PCM 34, for example, has a flat TVA (T0/0/0/0, L100 ×4): its decay is all in the sample. The model reads the sample's RMS from the PCM ROM at the partial's playback step, 2^(pitch/4096 − 5) ROM samples per output sample (pitch from `calcBasePitch`, including the table's pitch word).
- **Synth partials** count at a constant RMS of 0.74 on the PCM samples' linear scale. That is the measured median: single-partial Munt renders against the model, at each MI1 sound's sampled key, give 0.094 for 28 synth partials (range 0.03–0.13; it depends on the TVF cutoff) and 0.128 for 27 PCM partials. A part's contour is the power sum of its partials. A ring-modulated pair counts as the product of its two, plus the first partial in mix "+ring".
- **Not modelled:** the TVF (filter cutoff and its envelope, which changes a synth partial's loudness), the pitch envelope and LFO, and beating between detuned partials. A ±5-cent pair beats in the render; the model only power-sums the two.

### Checked against Munt (2026-11-21, `uv run mt32tva`)
- **Method:** each MI1 sound, split into parts as msbank's `pairs` design splits it (42 parts), is rendered alone through Munt at its sampled key, velocity 100, held 2 s. Its 10 ms RMS contour (from the render's onset) is compared with the model's contour. The figure is the mean |dB difference| over note-off + 1 s, each contour against its own peak, both floored at −30 dB.
- **Result:** mean 1.0 dB. 32 of the 42 parts are within 1 dB; Elec Org 2, Str Sect 3, Violin 2, Xylophone, Vibe 1 and the Trombone/Fr Horn PCM partials are within 0.2 dB.
- **The worst parts,** and why:

  | part | error | cause |
  |---|---|---|
  | Ice Rain p3 (PCM 106, a "rain" loop of bursts) | 6.1 dB | the bursts don't line up (timing of a looped noisy sample) |
  | Marimba p1+p2 | 4.7 dB | the resonant saw (cut 45, res 22) fades faster in Munt: its TVF |
  | Fantasy p1+p2 | 3.3 dB | not examined (two slow-attack synth partials, TVF cutoff 78/60) |
  | Ice Rain p1+p2, Trombone 1 p1+p2, Fr Horn 1 p1+p2 | 2.7–2.9 dB | ±5-cent pairs beat in Munt (dips to 39–51 of 127 at +0.3 s) |
  | Shakuhachi p3+p4, Chorale p1+p2, Acou Bass2 | 2.1–2.4 dB | beating; Acou Bass2's TVF (cut 43) |

- **Below about −35 dB** Munt keeps a tail for a second or more after the model's partial has ended (reverb in the render). It's below the −20 dB point where the MIDI Synth envelopes end anyway.
