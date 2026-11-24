# Sounds straight from the MT-32's PCM ROM (MIDI Synth, and what NTP gets)

Status: research and plan, 2026-11-22. **Stage 0 built and passed** the same day (`src/migs/mt32tvp.py`, `src/migs/la32pcm.py`, `uv run la32pcm`: 58 PCM partials at 51–402 dB against Munt; docs/mt32-rom.md "LA32 PCM emulation"). **Stage 0b built as trials** (MIDI Synth `pairs-dry`, NTP `dry-per-song`; docs/mt32-rom.md "Dry renders"), both heard better on 2026-11-22; both promoted the same day (NTP: `dry_render` in every game's defaults; MIDI Synth: `dry` on every per-song profile). **Stage 1 built** the same day as trial profile `pairs-rom-loops` (src/migs/msrompcm.py; docs/iigs-midisynth.md "ROM loops"): MI153's Pipe Org 2 plays PCM 50's ROM loop, whose period is an octave below its nominal pitch; heard "much better" than `pairs-dry` and promoted to every per-song profile (`rom_loops`). Stage 2b dropped (`pairs-detuned`'s lost attacks were heard "unacceptable"); stage 2a built the same day as trial profile `pairs-rom-attack` (OscConfig 1 checked on the DOC first; docs/iigs-midisynth.md "ROM attacks"), unheard. Stage 3 not started. The question (the user): could MIDI Synth
instruments, and maybe the NTP builds, take PCM attacks and loops **directly from the MT-32 ROM**
instead of sampling Munt's output?

Sources: Munt `munt_2_8_3` (`vendor/munt/src/mt32emu/src`): `LA32WaveGenerator.cpp`,
`Partial.cpp`, `TVP.cpp`, `Synth.cpp` (`initPCMList`), `Part.cpp` (`RhythmPart::noteOn`), and
`mt32emu_smf2wav` options. Data: the user's ROMs (`original files/mt-32 roms/`: BlueRidge control,
full MT-32 PCM), the MT-32 MIDI in `build/monkey/extracted/midi/mt32/`. The prototypes were scratch
scripts, not kept. Their method and results are below, and stage 0 rebuilds them properly.

## Headline findings

1. **PCM partials do skip the filter (verified).** `Partial::getCutoffValue` returns 0 for a PCM
   partial, and `LA32WaveGenerator::generateNextSample` returns right after
   `generateNextPCMWaveLogSamples`, before the cutoff is used. A PCM partial still takes its TVA,
   its TVP (pitch envelope, LFO, bend), pan, and ring modulation as master or slave (a ring slave
   isn't interpolated).
2. **A looped ROM wave loops its whole length from sample 0, and every length is a power of two**
   (2048 << n samples). That is exactly how a DOC wave loops, so a ROM loop maps onto a DOC wave
   one to one, with no seam to fit. An entry holds no separate attack: on the MT-32 the attack and
   the loop are *different partials*.
3. **The ROM's "native 32 kHz" isn't free.** A PCM partial plays its wave at a step of
   2^(pitch/4096 − 5) ROM samples per 32 kHz output sample. At MI1's keys that is 0.11–12.7, so
   the wave's effective rate is 3.7–407 kHz. Two things follow on the DOC, which doesn't
   interpolate:
   - Below about 0.8 stored samples per DOC sample, the stored rate must be raised to keep the grit
     down. It falls 6 dB per doubling (measured below), so ROM data costs **the same bytes per
     second** as sampled data for the same smoothness.
   - Above about 1.2 the wave needs decimated copies per zone, or it aliases (the MT-32 aliases
     there too).

   What the ROM buys is exactness: true lengths and loops, exact pitch, partials separated, no
   reverb. It doesn't save RAM.
4. **How much of MI1 is PCM.** By held note time (capped at 4 s a note, all 16 songs):
   - **all-PCM 24.3 %**: drums 19.2 % (510 s, 3,984 hits), Xylophone 4.7 %, Taiko 0.5 %;
   - **mixed PCM + synth 60.7 %**;
   - **all-synth 14.9 %**: Acou Bass2, Str Sect 3, Syn Brass4, Elec Bass1.

   By energy (the `mt32tva` model: TVA × PCM contour, synth partials at constant RMS, no TVF):
   PCM is 30 % overall and 13.4 % of the melodic sounds.
   - In the mixed sounds the PCM partials are mostly **short attacks** with ≤ 4 % of the energy
     (Elec Org 2, Marimba, Trombones, Fr Horn, Panpipes, Vibe, Shakuhachi, Violin 2). They carry
     far more of the perceived attack than of the energy.
   - The exceptions: Pipe Org 2 48 % (loop 50), Fretless 2 32 % (an 8K one-shot body), Sax 1
     17 %, Ice Rain 11 %, Fantasy 11 %.
   - Ring modulation is 2.6 % of the energy, all synth × synth (Sax 1, BottleBlow).
5. **Our own LA32 PCM emulation already matches Munt at 36–52 dB SNR** where no pitch envelope is
   involved:
   - Xylophone 46.4 dB;
   - Trombone 2's PCM 23 at 46.1 / 42.1 dB;
   - Elec Org 2's PCM 22 at 36.5 dB;
   - Fantasy's loop 51 at 39.9 dB;
   - drums R24 52.4 dB and R11 48.4 dB.

   The three cases with a pitch envelope fail (0–1.5 dB: Pipe Org 2 p2, Fretless 2 p1, R14)
   because the prototype doesn't run the TVP. Porting `TVP.cpp` is stage 0.
6. **Munt's PCM step has an 8-bit fraction.** It is truncated to 1/256 sample (`pcmSampleStep >>= 9`;
   the comment says this was seen in captures), so low PCM partials play flat:
   - −26 c at step 0.115 (Trombone 2's attack at key 46);
   - −29 c at 0.139 (Xylophone at key 60);
   - −17 c for Xylophone at key 76;
   - exact at power-of-two steps.

   Sampling the render bakes this in. A ROM-direct build must reproduce it to match Munt.
7. **The "1–2 LSB junk" in NTP's kick and snare tails is Munt's reverb leak.** The ROM waves end at
   128 ms. After that the usual render (`munt.render`, reverb level 0) still holds −40.8 to
   −44.2 dB re peak, which is the wet stream (−43.9 to −47.3 dB, `smf2wav -w 4/5`). The dry
   streams (`-w 0..3`) are silent there. So the cheapest gain of this whole topic doesn't need the
   ROM: **render dry** (stage 0b).
8. **For NTP the ROM gains little.** NTP plays one sample per note for the whole timbre. A
   partial-level NTP design would need a track (1–2 oscillators) per partial, against the
   31-oscillator budget and the per-tick CPU. Not recommended. NTP gets stage 0b, and the ROM's
   exact one-shot ends and pitches as checks.

## What the ROM holds (verified 2026-11-22)

- **PCM ROM** (`mt32_pcm.rom`, 524,288 bytes = 262,144 words):
  - The bits are scrambled (`loadPCMROM` order, `mt32rom.decode_pcm_rom`).
  - Each word is a sign plus a 15-bit log magnitude: attenuation = (32787 − m) × 2 in 1/4096 octave
    (`pcm_linear`).
  - `mt32rom.PCM_ROM_SAMPLES = 512 * 1024` ("1 MB file") is wrong (the file is 512 KB). Nothing
    uses it; fix it with the first code change.
- **No fixed sample rate.**
  - The step is `interpolateExp(~pitch & 4095) << (pitch >> 12) >> 9` in 1/256 ROM samples. The
    position has 8 fraction bits.
  - The output is linear interpolation between two unlogged samples, with a 7-bit factor
    (`(pos & 255) >> 1`).
  - The TVA amp is added in the log domain before the unlog: (65544 − 256 a) / 4096 octaves, as in
    `mt32tva`.
  - A pitch (`calcBasePitch`) of 20480 is step 1 (32 kHz). A PCM partial's pitch is the key part
    (× keyfollow), plus coarse and fine, plus the table's pitch word, which replaces the synth
    partials' 37133/33037.
  - Master tune is 0 after reset (`Synth.cpp`). Bit 0 of the length byte gates it (`TVP::updatePitch`).
- **Wave table** (control ROM `$3000`, 128 × 4 bytes: position × 2048, length byte, pitch LSB,
  MSB):
  - length = 2048 << bits 6–4; bit 7 = loop;
  - 66 of 128 entries are looped;
  - one-shots: 2K ×17, 4K ×31, 8K ×9, 16K ×5; loops: 2K ×16, 4K ×26, 8K ×13, 16K ×5, 32K ×6.
  - **Entries overlap:** the lengths sum to 841,728 samples (3.2 × the ROM).
    - Wave 106 (Ice Rain's "rain") is Xylophone's data (wave 34, both at 163840), looped
      *including* about 1,300 samples of trailing silence, so it repeats the hit.
    - Wave 83 (R29) is wave 64's data looped.
- **Rhythm:** a rhythm key's timbre number ≥ 64 is bank R (abs 192+, `RhythmPart::noteOn`). Rhythm
  PCM partials use keyfollow 0 (fixed pitch), and most carry pitch envelopes:
  - toms (keys 41/43/45/48): depth 5–6, levels 53 → 1–8;
  - kick (35/36): depth 7, L7/63/48/52/36;
  - the pitch envelopes' velocity sensitivity is 1–3, so the pitch depends on velocity.
- **What the code reads already:**
  - `mt32rom`: the table (address, length, loop, pitch word) and the timbres;
  - `mt32tva.partial_pitch`: calcBasePitch with the pitch word, but not the patch key shift or fine
    tune (0 for presets);
  - `mt32tva.pcm_contour`: a float RMS contour at the exact step (no truncation, no interpolation,
    loops wrapped).

  None of it runs the TVP, the integer step, unlog or the interpolation. Bit 0 of the length byte
  is ignored.

## MI1's PCM partials (`mt32rom` + the songs' notes)

"Energy" is the partial's share of its sound (the model above, at the median key and hold).
"kf" is the pitch keyfollow factor. Cycles are counted in the loop, by circular autocorrelation.

| sound (held s) | PCM partial | wave, kind | role / energy | at the keys played |
|---|---|---|---|---|
| Elec Org 2 (447) | p1 PCM 22 | 4K one-shot, flat TVA | key click, 2 % | step 0.26–3.98, sounds 31–477 ms |
| Marimba (260) | p1 PCM 32 / p3 PCM 51 | 4K one-shot / 2K loop | attack 2 % / 0 % | step 0.39–8.5 (key 89: 271 kHz of ROM) |
| Pipe Org 2 (202) | p1 PCM 54, kf 0.375 / **p2 PCM 50** | 2K noise loop / **2K loop, 4 identical cycles of 512** | chiff 0 % / **48 %** | p2 step 0.52–12.7; both have pitch-env swoops (L21 → 50) |
| Panpipes (149) | p1 PCM 28 / p3 PCM 54 kf 0.25, LFO depth 100 | 4K one-shot / noise loop | attack 1 % / breath 0 % | |
| Xylophone (126) | p1 PCM 34 | 4K one-shot (2,795 used), flat TVA | 100 % | step 0.14–0.75 |
| Chorale (117) | p3 PCM 54 kf 0.125 | noise loop | 0 % | |
| Trombone 1 / 2, Fr Horn 1 (202) | PCM 23 | 4K one-shot | attack 1–4 % | step 0.115–0.66, sounds 0.19–1.1 s |
| BottleBlow (73) | p1 PCM 29 / p2 PCM 54 kf 0.5 | one-shot / noise loop | 8 % / 0 % (ring pair 91 %) | |
| Fretless 2 (61) | p1 PCM 36, pitch-env | 8K one-shot | body, 32 % | step 0.28–0.62, 0.4–0.9 s |
| Vibe 1 (28) | p1 PCM 53 / p3 PCM 33 | 2K loop, **inharmonic** / 4K one-shot | 0 % / 1 % | p1 step 1.06–3.6 |
| Shakuhachi (25) | p1 PCM 49 / p2 PCM 54 kf 1.5 | 2K one-shot / noise loop | chiff 4 % / 0 % | |
| Violin 2 (23) | p1 PCM 46, pitch-env, LFO | 4K one-shot | bow 0 % | |
| Ice Rain (20) | p3 PCM 106 kf 0.25 | Xylophone data looped | 11 % | |
| Fantasy (8) | p3 PCM 51 | 2K loop, **76 cycles** | 11 % | step 0.31–0.50 |
| Sax 1 (5) | p3 PCM 31 / p4 PCM 30 | 4K one-shots, flat TVA | 0 % / 17 % | |
| Taiko (12) | PCM 4 ×2, PCM 1 | one-shots, kf 0.375, one key (48) | 100 % | |
| drums (510) | R1–R30 | one-shots (2K–16K); R30 and R29 add noise loops 60 / 83 / 84 | 100 % | fixed pitch, step 0.53–1.64 |

The loops, measured:

| wave | length | cycles | one static cycle holds | per-cycle RMS range | seam continuity | used by |
|---|---|---|---|---|---|---|
| 50 | 2048 | 4 × 512.00 | 100.00 % | 0.00 dB | 1.00 | Pipe Org 2 p2 |
| 51 | 2048 | 76 × 26.95 | 81.8 % | 2.8 dB | 1.00 | Fantasy p3, Marimba p3 |
| 53 | 2048 | no period (157 "cycles" hold 0.1 %) | n/a | 8.0 dB | 0.80 | Vibe 1 p1 |
| 54 | 2048 | noise (autocorrelation 0.23) | n/a | n/a | 0.30 | 5 sounds' breath layer, levels 26–46 |
| 106 | 4096 | the hit, then silence | n/a | n/a | n/a | Ice Rain |

So wave 50 is exactly one 512-sample cycle repeated, and a ROM-exact one-cycle loop loses nothing.
Wave 51 keeps 18 % of its energy in slow change across its cycles, which one cycle loses. The
rest can only be played whole.

**The pitch.** The ROM predicts a PCM partial's pitch exactly: the pitch word, the s2 stretch
(kf 16 = ×8226/8192) and the step truncation. For example, Pipe Org 2's wave 50 sounds an
octave down, at +5.5 c (key 57), +7.1 (60), +14.7 (73) and +17.9 (81) against equal temperament.
`pairs-detuned` measures each group's static pitch from Munt and gets +17.5 c for this partial
(docs/iigs-midisynth.md). That is in this range; at which key it was measured wasn't checked here.

**Keyfollow that MIDI Synth can't follow** (its pitch always follows the key 1:1, so the only way
is a zone per key range):
- wave 54's breath layers (kf 0.125–1.5, almost no energy);
- Ice Rain p3 (kf 0.25, keys 87–96);
- Taiko (kf 0.375, but one key);
- the drums (kf 0, one key each).

So in MI1 none of them matters.

## DOC grit of ROM data (prototype, 2026-11-22)

Method: each wave stepped as the DOC steps it (the sample under the accumulator, 8-bit), against
the same wave band-limited to the DOC's Nyquist and evaluated half a sample late (the hold's
centre). Error energy over signal, **unweighted**: these numbers are not A-weighted, unlike the
2026-11-21 grit figures in docs/iigs-midisynth.md, so compare them only with each other.

| wave at key | stored | stored samples per DOC sample | error |
|---|---|---|---|
| 50 (Pipe Org 2) at 73 | native 2 KB / ×2 4 KB / ×4 8 KB | 5.44 / 10.9 / 21.8 | −31.4 / −36.7 / −40.5 dB |
| 50, one cycle in 256 B | 256 B | 2.72 | −25.6 dB (aliasing: the cycle isn't band-limited to the key) |
| 51 (Fantasy) at 69 | native 2 KB / ×2 / ×4 8 KB | 0.45 / 0.91 / 1.82 | −11.4 / −17.3 / −23.3 dB |
| 51, one cycle in 256 B | 256 B | 4.32 | −33.3 dB (but 18 % of the wave's change is gone) |
| PCM 23 (trombone) at 60 | native 4 KB / ×2 / ×3 / ×4 | 0.31 / 0.63 / 0.94 / 1.26 | −18.2 / −24.1 / −27.5 / −29.9 dB |
| PCM 23 at 46 | native / ×2 / ×3 / ×4 | 0.14 – 0.56 | −19.0 / −25.0 / −28.4 / −30.7 dB |
| PCM 34 (Xylophone) at 76 | native / ×2 / ×3 / ×4 | 0.43 – 1.71 | −6.3 / −12.0 / −15.9 / −17.7 dB |

## What ROM data buys, and what it can't do

**Buys:**
- **Loops with no fitting.** The ROM loops are whole-wave and power-of-two, so a DOC wave plays
  them as the LA32 does. Wave 50's period is exact (512), and wave 51's is 2048/76.
- **True attacks.** The whole one-shot (Trombone's PCM 23 lasts 0.19–1.1 s at the keys played;
  `pairs` keeps 120 ms), with its TVA from `mt32tva`. Its pitch envelope can be baked in once the
  TVP is ported.
- **Partials kept apart.** A PCM partial no longer has to be cut out of a render that beats against
  its pair, which is the reason `pairs-detuned` leaves Trombone 1's, Fr Horn 1's and Shakuhachi's
  attacks out.
- **No reverb leak and no pan in the data.** This also removes the stereo-render L/R issue for
  these waves, since one wave and two volumes is exact.
- **Exact pitch and lengths** as checks for every build. A one-shot's real end is known (Xylophone
  2,795 of 4,096 samples).
- **One resampling, of the source,** rather than of an interpolated render. But the LA32's own
  interpolation and aliasing are then *not* in the data, so the result is closer to the ROM than
  to Munt. Whether that is wanted is open question 1.

**Can't do, or costs:**
- **Synth partials** (square/saw, pulse width, resonance, TVF sweep) are still sampled: 75 % of
  held time is in sounds with synth partials. Emulating the synth wave generator too would be a
  separate, larger project, not proposed.
- **LFO vibrato**, as in every one-cycle design.
- **Pitch envelopes on loops**, which only a baked long loop could keep. The pitch envelopes on
  the organ and Fretless are swoops at the start of the note, about 20 c at depth 3.
- **Ring modulation** (synth × synth in MI1: not affected).
- **Level matching between partials:** the TVA gives it in principle (`basic_amp`), but the synth
  partials' level depends on the TVF, which the model lacks (mt32-rom.md: synth RMS 0.03–0.13).
  The levels of mixed generators still need Munt.
- **Velocity:** per-generator VelocityGain exists in the EnvelopeRec, but its curve is only partly
  measured.
- **Keyfollow ≠ 1** needs zones (above; not an issue in MI1).
- **Bytes:**
  - Waves played at steps below about 0.8 need ×2–×4 copies to reach `pairs`' smoothness. For
    example, a whole trombone attack at ×2 is 8 KB, against 2 KB now.
  - Waves above about 1.2 need decimated zone copies.
  - So DOC pages go up wherever the attack gets longer.
- **Munt is a model.** Its PCM details (8-bit step, interpolation, ring slave) are "SEMI-CONFIRMED
  from sample analysis". The target stays Munt, as everywhere else in the project.

## Plan (each stage a side-by-side trial; nothing is promoted without listening)

### Stage 0: an LA32 PCM emulation, checked against Munt (no audible output)
- **Files:**
  - `src/migs/mt32tvp.py`: Munt's `TVP.cpp` ported integer for integer, as `mt32tva` ported
    `TVA.cpp`. It covers the base pitch with patch shifts, the pitch envelope (velocity, time
    keyfollow), the LFO with modulation, and the 4 kHz timer.
  - `src/migs/la32pcm.py`: one PCM partial (or a PCM + PCM pair) rendered as the LA32 does: the
    integer step, the log-domain TVA add, unlog, the 7-bit interpolation, the loop wrap, no
    interpolation for a ring slave.
  - A CLI, `uv run la32pcm --check`, renders every PCM partial of the game's sounds at the slot
    keys and compares them with Munt.
- **Munt's dry output:** `munt.render(..., dry=True)` takes streams 0–3 (`-w 0 -w 1 -w 2 -w 3`,
  big-endian int16; PURE DAC mode, so 6 dB below NICE). Cache names gain `-dry`.
- **Tests** (synthetic, no ROMs):
  - the step formula (pitch 20480 → 256/256; 7698 → 29), unlog, the interpolation factor, the loop
    wrap, the TVP's envelope phases;
  - a real-ROM test that skips without the ROMs.
- **Gate:** at least 35 dB SNR (best lag and gain) on every MI1 PCM partial at its slot keys,
  including the pitch-envelope ones. Today without the TVP: 36–52 dB on 8 cases, 0–1.5 dB on 3.
- **Cost on the IIgs:** none (offline). Build time: a few seconds per game (Python loop; vectorise
  later).
- **Risk:** the TVP's timer and LFO details; ring-slave PCM (none in MI1).

### Stage 0b: dry renders (both targets; cheap, no ROM code)
- **Trial modes:**
  - MIDI Synth: `dry = true` on a per-song profile (`pairs-dry`, folder `Pairs.Dry`);
  - NTP: `dry_render = true` in a mode `dry-per-song` with `base = "inst-per-song"`.
  - Every Munt render of the build uses the dry streams.
- **Expect:**
  - drum tails without the −41 to −44 dB wash, so `drum_end` cuts shorter, fewer pages, and tracks
    free sooner;
  - sustains without the decorrelated −26 dB reverb;
  - `stereo_render`'s two channels exactly proportional (today they differ by −16 to −31 dB, all
    reverb).
- **Measure:** drum lengths and DOC pages (`variant-diff`), docsim2 against the (dry) Munt, steals.
  The reference renders for docsim2 should be dry too: decide (open question 4).
- **Cost on the IIgs:** none (sample data only); `.NTP` sizes slightly smaller.
- **Listen:** MI162 and MI160 drums (kick, snare tails); MI153 organ sustain.

### Stage 1: ROM loops for looped PCM partials (MIDI Synth, `pairs-rom-loops`)
- A `pairs` generator whose partials are all PCM and loop plays the ROM loop. In MI1 that is
  Pipe Org 2's pair 1-2: drop or keep the near-silent wave 54 layer, and play **wave 50 as an exact
  one-cycle loop** (512 → 256 B band-limited to the zone's top key, or 512 B), tuned from the
  ROM's pitch (stage 0).
- Fantasy and Marimba p3 (wave 51) aren't alone in their generator, so they wait for stage 2.
- The attack before the loop comes from `la32pcm` (wave 50 from note-on with its pitch swoop and
  TVA, about 120 ms baked).
- **Files:** `src/migs/msrompcm.py` (the wave builder), plus a flag in msbank (`--rom-pcm loops`),
  tests on synthetic waves (an exact cycle extracted from a k-cycle loop; band-limiting to a key).
- **Measure:**
  - MI153 against `pairs`: docsim2 (`best`'s scoring), grit (A-weighted, as in the 2026-11-21
    measurement), pitch per key against Munt;
  - pages (wave 50 as 512 B: less than any sampled loop of the pair).
- **Cost on the IIgs:** none (same 4 oscillators and envelopes).
- **Risk:** p3 (resonant saw, 52 %) stays sampled. Pipe Org 2 sounds through both generators, and
  the balance between them is the level-matching problem above: use Munt's render of the pair for
  the volume.
- **Listen:** MI153 (Pipe Org 2, 201 s held); also MI160 and MI162, if they play it.

### Stage 2: ROM attacks for PCM one-shot partials (the hybrid)
The PCM one-shot partials are the attacks of 9 MI1 sounds. Each becomes a **baked one-shot**:
`la32pcm` at the slot key and a median velocity, with TVA and pitch envelope; trimmed where it
falls below −40 dB; stored at ×1–×3 so that it plays at about 0.6–1.2 stored samples per DOC
sample at the zone's keys. Two placements, as two trials:

- **2a `pairs-rom-attack`:** in `pairs`, a generator whose pair is PCM attack + synth (structure
  3: Elec Org 2 p1+p2, Trombone 2, Violin 2, Fretless 2, Panpipes p1+p2, Marimba p1+p2, Vibe
  p1+p2) uses **OscConfig 1**:
  - osc A plays the baked ROM one-shot and osc B, at the same time, the synth partial's one-cycle
    loop (rendered alone through partial mute, as now);
  - the envelope is the synth partial's (`mt32tva`), so the baked one-shot is divided by it over
    its span, as mt32bank flattens attacks, with the boost capped where the synth partial starts
    near 0 (Violin 2 p2 L43, Panpipes p2 T17).
  - *Measured 2026-11-22* (`just midisynth-osctest`, docs/iigs-midisynth.md "Measured: OscConfig on the DOC"):
    OscConfig 1 runs A (one-shot) and B (free-run loop) from the same note-on.
- **2b `detuned-rom-attack`:** on `pairs-detuned` (if the user likes it):
  - generator 1 keeps the two detuned one-cycle loops (OscConfig 0);
  - generator 2 plays the baked attack (OscConfig 2) with its own envelope (rate-31 attack, its TVA
    fitted). That gives back the attacks `pairs-detuned` leaves out: Trombone 1 p3, Fr Horn 1 p3,
    Shakuhachi p1, Elec Org 2 p1, and Pipe Org 2's chiff.
  - It costs `pairs-detuned`'s per-side generators, so a mono build. A stock IIgs is mono, and a
    stereo card hears both loops centred.
- **Files:** msrompcm (one-shots), msbank flags (`--rom-pcm attacks`, placement), tests (the
  flattening and its cap, trimming, the ×m choice against grit).
- **Measure:**
  - docsim2 over the first 0.3 s per slot against `pairs` / `pairs-detuned`;
  - the A-weighted grit of the attack waves;
  - pages per song (expect +4 to +8 KB per sound whose attack lengthens: Trombone PCM 23 ×2 = 8 KB);
  - voice time: the one-shot ends by itself, and the generator frees at its envelope's end, so run
    `midisynth-voices` and `midisynth-stealcheck` on MI160, MI162, MI165.
- **Cost on the IIgs:** no new per-tick work. 2a: the same 4 oscillators and 2 envelopes; whether
  OscConfig 1 lets MIDI Synth skip the swap handling is unmeasured. 2b: as `pairs-detuned`.
- **Listen:**
  - MI150 / MI151 (Trombone 2's attack, Elec Org 2's click);
  - MI165 (Trombone 1, Shakuhachi chiff);
  - MI167 / MI168 (Fr Horn 1);
  - MI152 (Marimba).
  - Against `pairs`: are the attacks closer to Munt, and is there a seam where the one-shot ends?

### Stage 3: whole all-PCM sounds from the ROM (Xylophone, Taiko, drums; both targets)
These are exact by construction (fixed-pitch drums bake completely), but after stage 0b they equal
a dry Munt render at the same key and velocity. The only gains are building without Munt and
per-velocity pitch envelopes (drums with velocity-sensitive pitch: one zone per velocity band
would cost pages). **Do it only if 0b's drums sound short of Munt**; otherwise skip.

### NTP
Stage 0b only, plus the ROM's exact data as checks in `ntpsamples`:
- one-shot ends (e.g. `one_shots`' Xylophone: 2,795 samples of 4,096);
- the predicted pitch per key (the step truncation, for `pitch_plan`).

A partial per track is not proposed. It would add 1–2 oscillators and one track's tick work per
note for each extra partial: unmeasured, but against the 31-oscillator budget it means more
steals.

## Recommendation
Start with **stage 0 and stage 0b together**:
- 0b is cheap and the only part that helps NTP (the target). It also gives every later stage clean
  references.
- Stage 0 bounds the error before anything is heard.

Then **stage 1 (MI153's Pipe Org 2)** as the first audible ROM-direct trial: wave 50 is exactly
periodic, the partial holds about half the sound, and the sound is 201 s of one song. Stage 2b
after the user's verdict on `pairs-detuned`; 2a if OscConfig 1 checks out on the DOC.

## Left after `hybrid-real` (2026-11-23)
The full plan for these is plans/midisynth-rom-all.md.

`hybrid-real` is MI1's only per-song MIDI Synth profile. From the ROM it takes every TVA envelope (at the slot's key and a median velocity), wave 50's loop (Pipe Org 2) and the PCM attacks of Elec Org 2, Marimba and Panpipes. Still to try, in rough order of gain:
1. **PCM partials alone in a generator.** Stage 2a only covers a generator that mixes PCM with synth (`msrompcm.attack_pair`, mask 0b11). In a two-partial timbre the design per sound gives each partial its own generator: Trombone 2 (PCM 23), Fretless 2 (PCM 36: 32 % of the sound), Violin 2 (PCM 46; built `single`). Partial 3 alone does the same in Trombone 1 and Fr Horn 1 (PCM 23), and in Vibe 1 (PCM 33). Those are still sampled from Munt. A ROM one-shot generator (osc A only, OscConfig 2) would carry the whole attack with its TVP pitch envelope baked in (`mt32tvp`), at Munt's truncated step.
2. **Wave 51 whole** (Fantasy, Marimba p3): `rom_loop` rejects it, as there is no exact short period, and keeps a sampled loop. It loops whole on the LA32, so a DOC wave of its 2048 samples (raised ×2–×4 for grit) would keep the 18 % of its change that a one-cycle loop loses.
3. **Key and velocity scaling from the TVA, per zone.** The ROM's bias points and levels (level by key), its velocity sensitivity and its time key-follow are read by `mt32tva` but only at one key and velocity per slot. Zones could take their own wavelist volumes from the bias, which is cheap. Envelopes are per generator, not per zone, so time key-follow would need a slot per key range. A generator's own velocity sensitivity would need its own VelocityGain, which `real_levels` now sets to 0 for both.
4. **Stage 3** (all-PCM sounds, drums with velocity-dependent pitch envelopes): only if the dry drums sound short of Munt.
5. **NTP checks:** each one-shot's true end, and the ROM-predicted pitch per key for `pitch_plan`.
6. Out of reach or not proposed: LFO vibrato on MIDI Synth (no LFO; the user declined a pitch-bend LFO on CPU grounds), the synth partials and their TVF (the ROM holds only their parameters; emulating them would rebuild Munt), ring modulation, and reverb.

## Open questions for the user
1. **Munt or the ideal?** Munt plays low PCM partials flat (−26 c at Trombone 2's key 46) and
   with the LA32's own interpolation and aliasing. Match Munt (the project's reference so far), or
   take the ROM wave as the truth where they differ?
2. **Mono for 2b?** It gives up `pairs-detuned`'s left/right generators for the attack wave.
3. **Is the MIDI Synth aside worth stages 1–2?** NTP is the target, and it gets only 0b from this.
4. **Dry references:** if 0b is tried, should docsim2's Munt references (and the `best` profile's
   scores) switch to dry renders too? Otherwise the measure rewards the reverb leak.
   *2026-11-22:* `dry-per-song` uses dry references (they come from the same renders), and
   docsim2 prices against them without an artefact: measured on MI153/160/162, where a dry
   reference's late segment is silent the built sound is too (docs/ninjatrackerplus.md "Dry
   renders"). The one bad change, the Xylophone's lost one-shot, was `is_steady` reading digital
   silence as steady (fixed).
