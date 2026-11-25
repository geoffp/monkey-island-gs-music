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
- **Phases:** attack (time 1 to level 1), then time 2 to level 2, time 3 to level 3, time 4 to level 4, then the sustain holds until note-off. A time of 0 is an instant jump. If level 4 is 0, the partial ends after phase 4; if levels 3 and 4 are 0, after phase 3, and so on. **Not on the old MT-32** (correction, 2026-11-22): its ROMs set Munt's `quirkTVAZeroEnvLevels` (`Synth.cpp`, `OLD_MT32_*` quirks), so only a zero level 4 ends the partial (after phase 4); a zero level 2 or 3 is a ramp to the base amp. `mt32tva.tva_points` keeps the general rule by default (msbank's `rom_envelope` fits were made with it) and takes `zero_levels_quirk=True` for the old one; `la32pcm` turns it on ("LA32 PCM emulation" below).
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

## LA32 PCM emulation (2026-11-22, `uv run la32pcm`)
`src/migs/la32pcm.py` plays one PCM partial from the user's ROMs as the LA32 does, and `src/migs/mt32tvp.py` is Munt's `TVP.cpp` (pitch) ported integer for integer. Stage 0 of `plans/midisynth-rom-pcm.md`: no audible output yet, nothing in a build uses it. Sources: Munt `munt_2_8_3`: `LA32WaveGenerator.cpp`, `Partial.cpp`, `TVP.cpp`, `TVA.cpp` (`reset`, `nextPhase`, `recalcSustain`), `LA32Ramp.cpp`, `Part.cpp` (`setVolume`, `setPan`, `stopNote`), `Poly.cpp`, `Synth.cpp` (quirks), `Analog.cpp`.
- **The PCM ROM is 512 KB:** 256 K samples of 2 bytes (`mt32rom.PCM_ROM_SAMPLES`, corrected 2026-11-22). `mt32rom.read_pcm_log` gives the decoded 16-bit log words; `PcmWave.no_master_tune` is the length byte's bit 0.
- **A sample:**
  - ROM word: sign + 15 bits; its log value is (32787 − |s|) × 2 in 1/4096 octave of attenuation, plus the TVA's amp >> 10 (65544 − ⌈256 *a*⌉), clipped at 65535;
  - unlog: `interpolateExp(v & 4095) >> (v >> 12)`;
  - the two ROM samples around the position are interpolated linearly with a 7-bit factor ((pos & 255) >> 1), in 16-bit integers; a ring-modulation slave takes the first only (none in MI1: untested);
  - a looped wave wraps its whole length; a one-shot stops at the sample whose advance passes its end (that sample is already silent).
- **The step has 8 fraction bits** (Munt's comment: seen in the lengths of captured PCM waves): `interpolateExp(~pitch & 4095) << (pitch >> 12) >> 9`, in 1/256 of a ROM sample a sample. Pitch 20480 is 256, exact; a low step plays flat: Trombone 2's attack at key 46 asks 29.43/256 and gets 29 (−25.7 cents), Pipe Org 2 p1 at key 73 −12.6 cents, Fantasy p3 at key 69 −14.0, Xylophone at key 76 −17.1. Munt's renders (and so every sample in our builds) have it baked in; anything played from the ROM must truncate the same way to match. **Per key** (2026-11-24, `tools/rom_pitch_table.py`): the truncation is always flat and grows as the step shrinks, so it changes from key to key: Panpipes p1 is −3.8 c at its slot key 72 and −45.4 c at key 38 (step 36/256), Xylophone −17.1 c at 76 and −39.8 c at 62. A sample transposed in equal temperament from one key can't follow it (docs/iigs-midisynth.md "ROM pitch per key").
- **Pitch (TVP):** base pitch with the old MT-32's key-shift and 16-bit overflow quirks; the pitch envelope (velocity, time keyfollow, the `lowerDurationToDivisor` table); the LFO; and the MCU timer, which updates the pitch every 8 + (`rand()` & 3) samples. **The jitter is glibc `rand()` from seed 1** (Munt calls it unseeded): `mt32tvp.GlibcRand` reproduces it (1804289383, 846930886, 1681692777, ...). Another generator costs 15–55 dB on pitch-enveloped partials (Violin 2 p1: 73.9 dB with glibc's sequence, 28.4 with another random one, 19.7 with no jitter), so **the check matches only a Munt built against glibc**: on macOS (BSD `rand()`) expect lower figures there.
- **What else the match needed** (each worth 10–60 dB on some partials):
  - the part's level: CC7 100 is level 78 (`Part::setVolume`: CC7 × 100 / 127), not 100;
  - the old MT-32's zero-level quirk (above; Violin 2 p1, Shakuhachi p1, the toms and Quijada failed at 4–27 dB without it);
  - `TVA::recalcSustain` at every TVP pitch update: phase 4 at the sustain's own level ramps to one unit below it (to get an interrupt), and the next pitch update ramps it back up at increment 62 (Elec Org 2 p1 was 0.38 dB low from 50 ms on);
  - a no-sustain timbre (the drums) ignores note-off in its TVP too, not only its TVA (`Part::stopNote`);
  - the TVA's first sample: LA32Ramp moves to the reset's target in its first `nextValue`, so the curve is one sample on from `tva_points`' (Marimba p3 38 → 51 dB, Closed Hat 45 → 53).
- **Old MT-32 pan:** panpot = CC10 / 9, then & 0x0E; the factors are int(0.5 + *i* × 8192/14), applied >> 13. At CC10 64, left 3511 and right 4681 (L/R 0.750).
- **Checked against Munt:** each PCM partial of MI1's sounds, alone (the timbre with its other partials muted, part 1, CC7 100, velocity 100, held 1 s; drums 0.3 s), at each slot key from `mt32sounds.toml` plus the plan's extra keys, against Munt's dry streams ("Dry renders" below). SNR after the best lag and least-squares gain (the gain is 2.000: Munt's NICE DAC mode doubles each stream). **58 partials, 51.2 to 401.8 dB, median 76.2; gate 35 dB, none below** (about 10 s). 18 are bit-exact (348–402 dB: Sax 1 p3/p4, Vibe 1 p3, Xylophone, Marimba p1, BottleBlow p1, R1, R11 and most rhythm keys); the lowest:

  | partial | key | SNR | what it is |
  |---|---|---|---|
  | Marimba p3 | 60 | 51.2 dB | short one-shot attack |
  | R7 (Closed Hat) | 42 | 53.3 | one-shot |
  | Vibe 1 p1 | 72 | 56.4 | gain 1.999, lag +1 |
  | Chorale p3, R30 p1 (Open Hat), R28 (Cabasa) | | 58.4–58.8 | noise loops |
  | R29 (Quijada) p1/p2 | 73 | 59.0–59.6 | |
  | Pipe Org 2 p2 (pitch envelope), Fretless 2 p1, Violin 2 p1 | | 82.2, 76.9, 73.9 | failed at 0–1.5 dB in the plan's scratch (no TVP) |

  The remaining error is a few LSBs here and there (the first 10 ms of Marimba p3: rms 7 on a peak near 600); not traced. Not covered: synth partials, the TVF, ring modulation, pitch bend and modulation (the TVP takes them, unchecked), Munt built on another libc.

## Dry renders (2026-11-22)
Our renders set the reverb level to 0, but **Munt's reverb still leaks into them**: the wet stream is not silent. `munt.render(..., dry=True)` takes smf2wav's raw LA32 streams instead (`-w 0 -w 1 -w 2 -w 3`: left/right non-reverb and left/right reverb-dry, big-endian int16) and mixes them as the normal render does without the wet stream (`munt.dry_streams`): each stream doubled and clipped (they are PURE DAC input; the normal render is NICE: `Synth.cpp` `produceLA32Output`), the two of a side summed and clipped (`Analog.cpp`, analogue filter off, gains 1). The raw file stops where the dry streams fall silent, so it is padded to the normal render's length. Cache names end `-dry` (`munt.sound_tag`, `ntpmod.doc_key`).
- **Verified:** the dry render is the normal one minus the wet stream. The difference is exactly 0 until the reverb starts (18 ms after a drum's onset) and has no component along the dry signal; it is −38 to −61 dB rms re peak.
- **What the leak is** (2026-11-22, the normal render against the dry one, mono, rms re the note's peak):

  | sound | after 128 ms (normal / dry) | 250–500 ms | last sample above −60 dB (normal / dry) |
  |---|---|---|---|
  | Kick (key 36) | −49.4 / silent | −43.3 / silent | 1.92 / 0.13 s |
  | Snare (38) | −49.4 / −71.0 | −44.2 / silent | 2.19 / 0.13 s |
  | Rim (37) | −58.3 / silent | −53.7 / silent | 1.41 / 0.06 s |
  | Closed Hat (42) | −66.1 / silent | −62.0 / silent | 0.73 / 0.12 s |
  | Tom (45) | −23.1 / −23.1 | −17.9 / −18.0 | 2.28 / 0.75 s |
  | Open Hat (44) | −37.6 / −37.7 | −37.4 / −37.5 | 1.39 / 0.55 s |
  | Elec Org 2, 1 s held (after note-off) | −52.8 / −59.3 | −48.8 / −63.2 | 2.74 / 1.41 s |
  | Pipe Org 2 (after note-off) | −37.6 / −39.4 | −37.8 / −41.8 | 2.90 / 1.60 s |
  | Trombone 2 (after note-off) | −41.2 / silent | −36.6 / silent | 3.00 / 1.10 s |

  Sounds that ring on (Fantasy, Ice Rain, Tom) barely change: their own tail is louder than the leak. Short drums and released notes lose a tail of 1–2 s at −43 to −54 dB.
- **Drum lengths:** the sampled length of a drum (to −46 dB of its RMS peak, `mt32bank.sample_drum`) was the reverb's in most cases. Dry, it is 1.1–8× shorter, so a drum's fixed byte budget holds it at a higher rate:

  | drum (bytes) | length normal / dry | rate normal / dry |
  |---|---|---|
  | Kick (2048) | 0.903 / 0.129 s | 6000 / 15926 Hz |
  | Snare (4096) | 0.829 / 0.131 s | 6000 / 26320 |
  | Rim (1024) | 0.370 / 0.052 | 6000 / 19752 |
  | Closed Hat (1024) | 0.148 / 0.108 | 6901 / 9490 |
  | Open Hat (4096) | 0.490 / 0.461 | 8363 / 8883 |
  | Tom (2048) | 1.408 / 0.751 | 6000 / 6000 |
  | Cabasa (1024) | 0.257 / 0.072 | 6000 / 14297 |
  | Claves (512) | 0.311 / 0.062 | 6000 / 8313 |
  | Bongo (1024) | 0.334 / 0.040 | 6000 / 25924 |
  | Mute Conga (1024) | 0.508 / 0.063 | 6000 / 16294 |
  | Conga (2048) | 0.545 / 0.250 | 6000 / 8184 |
  | Timbale (2048) | 0.778 / 0.347 | 6000 / 6000 |
  | Agogo (2048) | 0.434 / 0.079 | 6000 / 26058 |
  | Quijada (2048) | 1.313 / 1.272 | 6000 / 6000 |

  (MIDI Synth's banks: `mt32bank`/`msbank`; NTP cuts its drums its own way, see docs/ninjatrackerplus.md "Dry renders".)
- **Trials and use:** MIDI Synth `pairs-dry` (docs/iigs-midisynth.md; heard 2026-11-22: drums "a huge, huge improvement", better stereo imaging; every per-song profile's default the same day). NTP: the trial `dry-per-song` was heard better than `inst-per-song` ("better all around") and dry renders became every NTP build's default the same day (`dry_render = true` in each game's `ntp.toml` `[defaults]`; docs/ninjatrackerplus.md "Dry renders").
