# NinjaTrackerPlus (NTP): everything we know

NinjaTrackerPlus is Ninjaforce's (Jesse Blue) Apple IIGS tracker player. It's a rewrite of NinjaTracker, which played SoundSmith-format files. It plays music converted from Protracker MOD files.

Sources (fetched by `just fetch-ntp` into `vendor/ntp/`):
- [NTP] `ntpsources.zip`: `file_format.txt`, `FTN.D5.08.TXT`, `ninjatrackerplus.s` (the player, Merlin 32), `ntpconverter.php` + `ntpconverter_lib.php` (MOD → NTP), `call_player_sample.s`, `make_tables.php`.
- [PAGE] https://www.ninjaforce.com/html/products_ninjatrackerplus.php
- [DEMO] `ntp.2mg`: a ProDOS 8 demo disk (BASIC `MENU`, `DEMOSTUFF/ntpplayer`, `ntpcall`, example `.NTP` files).
- [SENSEI] SenseiPlay (digarok, NinjaForce): https://github.com/digarok/senseiplay. A ProDOS 8 NTP jukebox using the same engine; the release ships an 800K disk.

## Why consider it instead of MIDI Synth
- **Many tracks:** 1–31, "TL;DR 15" [PAGE]. Each track uses 1 or 2 of the 32 DOC oscillators; 2 when looped samples need swap mode, 4 with "channel doubling" (which limits a song to 7 tracks). Compare MIDI Synth's **7 voices × 4 oscillators**.
- **Static allocation:** each tracker channel owns its oscillators, so there's **no voice stealing**. The converter assigns notes to tracks itself.
- **Effects:** 30 of 31 Protracker effects (not E0 filter). Effect 9 (sample offset) only works on streamed samples [PAGE]. Effect by effect, as the player's source implements them (tick model, effect memory, quirks such as arpeggio restarting the sample, ED0 losing the note, EC0 not cutting, B/D/F00 sharing one variable): `docs/ntp-effects.md` (2026-11-17, read from `ninjatrackerplus.s`, partly not run); which could help us: `plans/protracker-effects.md`.
- **No envelopes:** loudness over time is done with volume effects (C set volume, A volume slide, EC note cut), i.e. a primitive ADSR.
- **Samples:** up to 255 instruments in NTP. The MOD route limits that to **31** samples. 8-bit mono. 64 KB DOC RAM, aligned to power-of-two sizes (256 B–32 KB).
- **Streaming:** samples over 32 KB − 8 bytes (or any, by option) are streamed from main RAM through a 512-byte DOC buffer per streaming track. This costs CPU; "the normal 4 streamed tracks work fine" [PAGE].
- **Timing** runs off the DOC (sound) interrupt. Blocking interrupts too long makes the music hang [PAGE].
- **Game-friendly API** (`call_player_sample.s`): the player is loaded at a fixed address (example `$0F0000`), with a jump table:
  - `NTPprepare` (+0): X/Y = song pointer, A = 1 to try channel doubling; C set on error, A = 3 means doubling isn't possible
  - `NTPplay` (+3): A = 1 plays once
  - `NTPstop` (+6)
  - `NTPgetvuptr` (+9)
  - `NTPgete8ptr` (+12)
  - `NTPforcesongpos` (+15)
  - `NTPgetsongpos` (+18)
  - `NTPsetplayvolume` (+21): A = volume, e.g. 180
  - `NTPstreamsound` (+24): play a sound effect from main RAM

  Free DOC RAM can hold sound effects too, but you write the code to play them.

## File format (`.NTP`, ProDOS type `$D5`, aux `$0008`) [NTP file_format.txt]
Versions 0, 1 and 2. The converter writes version 2 (`save_ntp`, `ntpconverter_lib.php`: `chr(2)`, then the MOD's title as the Pascal song name; checked in `MI160.ntp`, 2026-11-12); song and instrument names are stored "since 1.4". Our MOD titles are the song names (`song_names.toml`), else `MI1 150`. SenseiPlay shows the name, in quotes, when you press `i` while a song plays (GSSquared, `MI160.ntp` "Opening Theme" and the full 20 characters of `MI164.ntp` "Following Shopkeeper", 2026-11-12).
```
header:      "nfc!", version, #tracks (1-31), #instruments (1-255), #patterns (1-255),
             order length (1-255), [v2: Pascal song name]
per track:   output channel (0 FL, 1 FR, 2 SL, 3 SR, 4..7 height/back);
             [v1+] stream-buffer DOC page (512 B buffers);
             [v2] %x00yyyyy: x = 2 oscillators, yyyyy = first oscillator
per instr.:  type %0000zxyy (z streamed; x ideal power-of-2 size;
                  yy 0 not looped, 1 whole sample is the loop, 2 loop header (next instr. is type 3), 3 the loop),
             length (3 bytes LE; v0: 2), [v1+] repeat position (3), repeat length (3),
             volume 0-64, finetune -8..7, DOC page (0 if streamed), DOC wave size/resolution register,
             [v2] Pascal name
order:       pattern numbers
patterns:    64 rows x tracks x 4 bytes: note (0 = none, else 1 + index into the period table),
             instrument (0 = none), effect 0-15, parameter
samples:     raw bytes, already DOC-ready (no 0 bytes; "stopper bytes" appended where needed)
```

## Converter rules (ntpconverter_lib.php)
- **Accepted MOD IDs:** `M.K.` (4 channels), `nCHN` (1–9), `nnCH`/`nnCN` (01–31).
- **Notes:** the MOD period is matched (exactly, else nearest) against a **6-octave Protracker table**, 72 notes: periods 1712 … 28 (C-1 … B-6 in the table's comments). NTP note = index + 1.
- **Samples:**
  - 8 stopper bytes are added unless the size is an ideal power of two.
  - Looped samples are split into a loop header (type 2) and the loop (type 3).
  - Very short, non-ideal loops are repeated up to 512 bytes.
  - Over 32760 bytes, or used with effect 9, means **streamed** (if streaming is allowed).
- **DOC RAM:** samples are placed largest first, with stream buffers added only for tracks that play a streamed sample. The player handles oscillator use per track ("one-oscillator tracks" since Jan 2022).
- Running it: `php ntpconverter.php SONG.MOD` (needs PHP CLI), or Ninjaforce's online converter.
- **Its log (`<song>.log` beside each `.ntp`)** lists every NTP instrument as `number=…, modnumber=…, type=%…, streamed=…, length=…, volume=…, finetune=…, docptr=$…, docsiz=%…, pos=$…`:
  - `modnumber` is the MOD sample it came from, numbered from 1.
  - `type` is `%0000zxyy` [file_format.txt]: z = streamed; x = the size is an ideal power of two; yy = 0 not looped (a one-shot), 1 looped whole, 2 loop header (our attack), 3 the loop.
  - `docptr` is the block's DOC RAM address.
  - `docsiz` is the value for the DOC's wavetable-size register. Bits 5–3 hold n for a block of 2ⁿ pages (256 << n bytes, 0–7: 256 B to 32 KB), and bits 2–0 repeat n as the resolution. The converter picks the smallest block that holds the instrument, aligned to its own size [ntpconverter_lib.php `DOC_PAGE_BOUNDARIES`, `DOC_REGISTER_SIZES`, `find_doc_register_size`].
  - `just ntp` reads these logs to draw each variant's DOC RAM map (`src/migs/docmap.py` → `build/<game>/ntp/<variant>/docram.html`).

## MI1 timing (measured 2026-11-06)
MI1's MT-32 data is **performed, not quantized**. Note-ons sit on a quarter-beat grid only 5% of the time, even with the best per-song offset. Inter-onset gaps cluster around 33–36 ticks (at 120 PPQN) with 0–4 ticks of jitter. A tracker conversion therefore uses a fine grid:
- MOD tempo 240, so one tracker tick = 2.5/240 s ≈ 10.4 ms (2.5 MI1 ticks);
- speed 3, so one row = 31.25 ms;
- `EDx` note delay for the in-row tick.

Timing error ≤ ~5 ms. MI160 (94 s) ≈ 3000 rows ≈ 47 patterns.

### Underlying grid per song (circular fit of note-ons to a grid unit; R = 1 means perfectly on the grid)
| song | unit (ticks / ms) | R | median / max deviation (ticks) | BPM if unit = 16th |
|---|---|---|---|---|
| 150 | 36.90 / 154 | 0.81 | 2.3 / 12.9 | 97.6 |
| 151 | 39.65 / 165 | 0.58 | 4.4 / 19.3 | 90.8 |
| 152 | 56.85 / 237 | 0.56 | 7.0 / 28.4 | 63.3 |
| 153 | 73.95 / 308 | 0.71 | 3.9 / 36.3 | 48.7 |
| 154 | 51.75 / 216 | 0.88 | 2.7 / 20.2 | 69.6 |
| 158 | 56.10 / 234 | 0.64 | 5.4 / 27.8 | 64.2 |
| 159 | 33.25 / 139 | 0.70 | 2.0 / 15.7 | 108.3 |
| 160 | 40.60 / 169 | 0.51 | 4.5 / 20.3 | 88.7 |
| 161 | 33.95 / 142 | 0.52 | 4.5 / 15.9 | 106.0 |
| 162 | 37.90 / 158 | 0.77 | 2.7 / 15.0 | 95.0 |
| 163 | 26.30 / 110 | 0.59 | 3.2 / 12.6 | 136.9 |
| 164 | 34.95 / 146 | 0.61 | 3.1 / 17.5 | 103.0 |
| 165 | 35.80 / 149 | 0.82 | 1.5 / 17.5 | 100.6 |
| 166 | 47.45 / 198 | 0.66 | 4.1 / 23.7 | 75.9 |
| 167 | 53.55 / 223 | 0.56 | 5.7 / 26.6 | 67.2 |
| 168 | 53.65 / 224 | 0.61 | 5.4 / 25.9 | 67.1 |

So the songs were played to a beat, but the outliers (50–150 ms: drift, grace notes, rolled chords) rule out a naive snap.

**Plan (hybrid quantization):**
- Rows sit on each song's detected unit. MOD speed 6, and the MOD tempo is set per song so that one row = one unit.
- Each note goes in the row at or before its time, with `EDx` (0–5 ticks) keeping its micro-timing: error ≤ half a tracker tick, ~14 ms at MI160's tempo.
- An optional hard quantize drops the `EDx` delays.
- Pattern RAM matters for a game. MI160 on a 31 ms grid ≈ 47 patterns × 15 tracks × 64 × 4 B ≈ 180 KB; on its unit grid ≈ 9 patterns ≈ 35 KB.

## Our MOD-first pipeline (`src/migs/ntpmod.py` with `ntpsamples.py`, `ntpsong.py`, `modfile.py`; `just ntpmod` → `just ntp`)
The MOD is the primary artefact: it renders on the desktop (ffmpeg's libopenmpt → `build/monkey/ntp/wav/`), and Ninjaforce's converter (`php-cli`, `STREAM_FORBIDDEN`) turns it into `.NTP`. Settings live in `config/games/monkey/ntp.toml`; sounds come from `config/games/monkey/mt32sounds.toml` (the same 14 melodic and 14 drum sounds as MI1.BNK).

- **Samples:**
  - **Melodic:** the raw MT-32 attack (2040 B, so with NTP's 8 stopper bytes it fills a 2 KB block), then a 512 B loop holding k sustain cycles. The rate is set by 512 B = k periods. The note base + finetune (16 ProTracker finetune tables read from `make_tables.php`) tune it to within ±4 cents. NTP rate = PAL 3 546 894.6 / period.
    - The loop is **one averaged cycle tiled k times** (`periodic_loop`), so it is exactly periodic. Its RMS is matched to the source.
    - The loop's cycles are taken from the **steady sustain** (`sustain_s`, default 0.4 s after the onset; earlier if the sound has decayed below 20% of its peak), not from the attack's end at about 0.12 s.
    - Rows that play during the attack use **gain 1**, since the attack is raw audio with its own contour. The attack→loop handover time scales with pitch (lower notes play the attack slower).
    - The attack is resampled with a margin, so the FFT resampler doesn't ring at its end. Its last 2 cycles crossfade into the loop's periodic continuation (`attack_and_loop`).
  - **Drums:** one-shots. The rate follows each drum's bandwidth (`drum_rate`): 2.2 × the frequency below which 95% of its energy lies, in 6–26 kHz (`drum_min_rate`/`drum_max_rate`). If the bytes can't hold 95% of the energy at that rate, it's lowered by at most half. Results:
    - hats and agogo 26.3 kHz;
    - cabasa 17.6, rim 15.7, snare 11.1, quijada 10.5 kHz;
    - kick, toms, congas, bongos, timbale, claves 5.9 kHz.

    Pitched pairs are offset by whole notes.

    **Length (2026-11-08, `drum_floor_lsb = 1.5`):** a drum ends at the 8-bit floor (`drum_end`): where its decay first falls below 1.5 LSB RMS (−38.5 dB re peak, the `one_shot_floor_lsb` melodic one-shots use), after its last point above twice that. Before, it ran to its −46 dB point, and most of that tail was below what 8 bits carry (seen by the user in a tracker; measured on the stored MI160 samples): bongo 80 %, mute conga 65 %, conga 43 %, snare 39 %, claves 34 %, rim 29 %. The kick and snare stop abruptly in the MT-32 render (kick 7 → 1 LSB, snare 11 → 1.5 LSB within 128 bytes), then carry ~1 KB of junk around 1–2 LSB with bursts above the floor. The user heard it on the snare. A plain last-crossing rule (`floor_time`) keeps that junk (snare 2477 B), hence the 2× rule. Stored lengths (B): kick 2038 → 788, snare 4086 → 1506, bongo 1014 → 218, mute conga 1014 → 358, conga 2038 → 1150, rim 1014 → 766, claves 502 → 330. The hats, cabasa, toms, timbale, agogo and quijada are unchanged: they still have energy at their byte limit.
  - **Memory:** sized and packed by NTP's rules (stopper bytes, loop split, power-of-two blocks, largest at page 0), giving **242 of 256 DOC pages** for 28 samples.
- **Timing:** rows sit on each song's detected grid unit / `rows_per_unit` (default 32nds), speed 3, MOD tempo per song (48–136). `EDx` keeps micro-timing (`quantize = 0`). The measured mean error is 4.6–12 ms.
  - **Tempo dithering** (`tempo_commands`): MOD tempos are integers, so a single tempo misses the ideal row length by up to 0.65%. Notes are placed on the ideal grid, and `Fxx` commands switch between the two neighbouring integer tempos whenever the playback clock drifts more than `tempo_tolerance_ms` (default 2 ms) from it. They go in any free effect cell. This takes 1–106 commands per song.
- **Levels (measured, `just ntpmod` prints the CC7 curve):** a note's loudness = sample peak (Munt, velocity 100, CC7 100) × its **velocity response** × **key response** (melodic) or per-key rhythm level (drum covers) × the MT-32 **CC7 curve**. All three are measured in Munt (`velocity_response`, `key_response`, `cc7_curve`). Each song is normalised so its loudest moment (99.5th percentile, including sounds that swell after the attack) is volume 64. A song's `level_ref` is an optional per-song override of that reference; no config sets it.
- **Velocity placement:**
  - in the note's own cell when it needs no delay;
  - else, on a drum track that has gone silent, a `Cxx` in the preceding cell plus an instrument-less note (NTP keeps the track volume; `setup_effect` in `ninjatrackerplus.s`);
  - else the instrument's default volume (the sample's median volume in that song), corrected by the next row's envelope `Cxx`.
- **Envelope:** per-row `Cxx` follows the MT-32 loudness contour after the attack, including swells above the attack level (strings and organ reach about 2×).
  - The contour is smoothed in the **log domain**: over 250 ms for decaying sounds (decays stay unbiased), and over 0.8 s (at least the raw loop's length) for steady sounds, so the rows carry only the slow contour (see "Smoother sustains" below).
  - Each row's `Cxx` is the contour's **mean over that row** (`env_at`), not a point sample. Release is a ramp of up to 0.3 s, then `C00`.
  - A sustain row **rises** at most `env_max_rise_db` (1.5 dB, at least one volume step) above the previous one; falls follow the contour, and the release starts from the level that plays (see "Smoother sustains", step 5).
- **NTP-only sounds:** `[[melodic]]` entries in `config/games/monkey/ntp.toml` split programs out of the shared bank's merges (`ntp_spec`), using DOC RAM the MIDI Synth bank doesn't have.
  - `keys = [lo, hi]` makes a **key split** (`sample_for`, `melodic_entry`).
  - `ntp_attack_bytes` overrides the loop-header length.
  - Currently Pipe Org 2 (MI153): "Pipe Organ" for keys 52+, sampled at key 60, and "Pipe Organ Lo" for keys ≤ 51, sampled at key 41. Both use 1016 B attacks (organs speak in about 50 ms). Total: 254/256 pages, 30 samples.
- **Tracks:** created on demand within NTP's **31-oscillator** budget; see "Track allocation" below for the full rules. There's no separate control track: speed and tempo sit in row 0 (the lead-in). How a song ends follows the game: see "Song ends and loops" below.
- **Channel tag:** `nCHN` below 10 channels, `nnCH` from 10. libopenmpt didn't recognise `09CH` (it rendered silence), so the format matters.

### First build (2026-11-06)
- 9–19 tracks per song, using up to 31 oscillators. Dropped notes are 0–16 per song, except MI167 (89).
- **MI160:** 797 releases stolen, 16 notes dropped.
- About 60% of notes need an `EDx` delay. Most of those start at the default volume for one row (70–150 ms) before the envelope corrects them.

### First listening (2026-11-06)
The user listened to the desktop previews (`build/monkey/ntp/wav/`): **the pipeline works**, but there are problems still to fix. The `.NTP` conversion and SenseiPlay on the IIGS are wired up (`just ntp`, `just emu-synthlab`) but haven't been run yet; they need `php-cli`.

Known problems and open work, from the build log and analysis:
- **MI167 drops 89 notes** (MI152 and MI160 drop 16 each). *Resolved 2026-11-07:* see "Track allocation" (drum tracks borrowing idle melodic tracks).
- **Velocity on delayed notes:** about 60% of notes need `EDx`. Most of those start at the instrument's default volume for one row (70–150 ms) until the next row's `Cxx` corrects it. This may sound like uneven attacks. Fix options: put velocity in the preceding cell more often (needs an idle track), or pick the default volume per song from the median velocity.
- **Drums are low-fi**: one-shots at about 5.9–8.3 kHz, to fit 64 KB.
- **Level:** previews peak around −10 dB.
- **Pattern size and player CPU** haven't been measured on the IIGS. Rows are 32nds of the detected grid unit (`rows_per_unit = 2`). `config/games/monkey/ntp.toml` per-song overrides can coarsen this.

User's listening notes:
1. **MI160's drums were almost inaudible.**
2. **Sustains buzzed and didn't sound tonal**, as if the loops weren't aligned.

### Fixes (2026-11-06, second build)
Diagnosed by rendering the same notes through Munt and through the MOD (ffmpeg/libopenmpt) and comparing energy, one note per sound and one channel at a time:
- **Buzzing sustains:** the loop was k raw source cycles. MT-32 tones drift from cycle to cycle (chorus, detuned partials, vibrato), so the loop's end didn't meet its start. Seam jumps were up to 70× a normal sample step, and only 26–57% of the loop's energy was harmonic for organ, strings and shakuhachi, so it buzzed at the loop rate (rate/512, about 20–40 Hz). The attack→loop junction also jumped, because the attack and the loop were FFT-resampled separately.
  - **Fix:** a tiled averaged cycle and a crossfaded junction (above). All 14 loops are now >99.9% harmonic.
  - **Trade-off:** chorus and ensemble movement inside the sustain are gone. A future option: a longer loop, or two detuned tracks.
- **Wrong mix: ±7 dB per sound in single-note tests** (one note per sound, compared with Munt). Causes:
  - **CC7 was ignored.** MI160 sets the drums to 120 and melodic parts to 52–127. The MT-32 curve is steep. Measured in Munt, gain relative to CC7 100, the same on melodic and rhythm parts: 127 → 1.83, 120 → 1.61, 90 → 0.77, 77 → 0.55, 64 → 0.35, 52 → 0.21, 40 → 0.11, 20 → 0.02.
  - **Velocity was treated as linear.** The MT-32's velocity response differs per timbre. Velocity 127 vs 100: closed hat ×2.49, strings and snare ×1.76, kick ×1.54, bass ×1.41, horn ×1.23. Velocity 40: hat 0.13, bass 0.44.
  - **Velocity below 20 was extrapolated to silence (found 2026-11-15, Atlantis sound 1).** The response curve was anchored at (0, 0) with its first measurement at velocity 20, so velocity 1 got ~-41 dB. Munt plays velocity 1 only ~-15 dB under velocity 100 (measured, v1/v100: Harp 1 0.17, Str Sect 3 0.13, Clarinet 1 0.31, Fantasy 0.26, Echo Pan 0.30), and Atlantis writes whole parts at velocity 1-6. In FOA001 66% of the `Cxx` volumes were <=3 of 64 (those parts inaudible). `VEL_POINTS` now starts (1, 10, 20, ...) with no zero anchor: 45% <=3, median 5. MI1 songs with notes under velocity 20 change too.
  - **Levels came from RMS, with a √ compression**, not from the sample's peak. MOD output = volume × normalised data, so volume ∝ source peak reproduces the MT-32's level exactly.
  - **Drums at 5.9–8.3 kHz:** the old rule stretched each drum over its whole −46 dB tail. Hats, cabasa and agogo have 90% of their energy at 11–15 kHz but only 40–60 ms of real energy, so a 3 kHz Nyquist removed nearly all of them: 6–14 dB too quiet.
  - **"Headroom" scaled swelling sounds down.** It multiplied the whole note, not just the attack, so organ, strings, shakuhachi and Fantasy were 6–9 dB too quiet. Fix: the envelope uses the true gain and normalisation includes the swell.

  **After the fixes**, every sound is within ±2.5 dB of the MT-32 in single-note tests. In MI160, drums sit 6.8 dB under the melodic parts (MT-32: 6.1 dB); in MI150, 7.8 dB (MT-32: 6.7 dB).
- **Preview pitfall:** libopenmpt scales its MOD mix by channel count. Compare stems only at equal channel counts. This doesn't affect the mix within one song.
- **Previews as the DOC plays them** (`src/migs/docrender.py`, `uv run docrender`, since 2026-11-17). libopenmpt smooths a MOD in ways the DOC doesn't: it interpolates between sample points (the DOC steps through them), ramps volume changes (the DOC applies them at once) and mixes with linear volume (the real DOC follows the measured curve). The user heard the previews as "smoothed in a way they won't be on the GS" (2026-11-17). `docrender` plays our MODs the way NTP drives the DOC: one oscillator per track at PAL / period from the sample's finetune table, no interpolation, at DOC_RATE (26320 Hz); volumes at the tick they're set, through `config/doc-volume.toml`; tracks panned hard (`$doc_stereo_defaults` 1 0 0 1 …); each DOC sample held for its scan, then a 17.7 kHz low-pass (a stereo card's filter, docs/es5503.md), then 48 kHz. It plays only the commands our MODs use (notes, instruments, `Cxx`, `Bxx`, `Dxx`, `EDx`, `Fxx`), and a looping song's pass once, as libopenmpt does. Against libopenmpt on MI150 and MI162 the note envelopes agree (correlation 0.92–0.95, no lag), and 10–20 kHz carries 14–17 dB more: the DOC's sample images. `just ntpmod` and `tools/ntp_listen.sh` write these to `<variant>/wav/`; `just ntpmod` writes libopenmpt's to `wav-desktop/` when ffmpeg has it. *Not modelled:* the DOC's frequency-register rounding, swap-mode clicks, the neighbour effect on quiet oscillators (es5503.md), and the Audio Animator's own output stage (undocumented). Not yet checked against a recording of the real machine. Tests: `tests/test_docrender.py`.

### Grid analysis for quantization (2026-11-06)
Measured on the onsets of all 16 songs (scripts were ad hoc; method below).
- **The detected unit is the music's real subdivision; finer grids only catch jitter.** Median snap error to unit/2 is barely below unit/1 (e.g. MI150 9.8 → 9.8 ms; uniformly random onsets would give u/4 → u/8, 38 → 19 ms). unit/3 and unit/4 give what random onsets would. So there are no systematic 32nds, and no triplets inside duple songs.
- **Triplet feel is already captured by the unit.** Circular concentration at 3 × unit is high (R 0.22–0.47) for 159, 161–165, 167 and 168: there the unit is a triplet 8th, a beat is 3 units. For the others the beat is 2 or 4 units (153: R 0.46 at 4u).
- **Tempo drifts.** A local phase (fitted over ±4 units) wanders 22–85 ms (5–95th percentile) across a song. Following it cuts the median deviation sharply for some songs (MI160 18.9 → 7.9 ms, MI163 13.2 → 4.2, MI150 9.8 → 5.9), so a fixed grid is wrong by up to ~40 ms in places.
- **Some songs barely sit on any grid** (152, 158: the median deviation is about half of random even with a local phase). Expect rubato, or a unit to recheck.
- **Pattern cost:** NTP patterns are uncompressed: 64 rows × tracks × 4 B = 256 B per track per pattern. MI160 now: 18 patterns × 17 tracks ≈ 78 KB. 32 rows per beat would be ~4× the current 8 (≈ 310 KB) and force speed 1 (a new row every tick: more player CPU).
- **Grid drift from tempo rounding** (fixed by tempo dithering, above). With one fixed integer tempo, the row-length error and the drift it accumulates over each song were:
  - MI160 −0.37% (−347 ms, 4.1 rows); MI152 +0.52% (+375 ms, 3.1 rows); MI153 −0.65% (−368 ms, 2.4 rows);
  - MI150, 165 and 167 about ±0.4% (1.7 rows);
  - 161–164 negligible.

  This came on top of the performance's own drift. After the fix, delayed (`EDx`) notes fell, e.g. MI150 586 → 280, MI153 97 → 30, MI159 291 → 98, MI165 245 → 79, MI160 1962 → 1540.

### MI153: velocity "jumping" (2026-11-06)
User report: velocity jumps up and down unnaturally in MI153, which is a single Pipe Org 2 part.
- **Cause 1, the wrong sound's envelope.** MI1.BNK merges Pipe Org 2 into Elec Org 2's sample. Measured in Munt, Elec Org 2 has a deep, irregular rotary-style wobble: level 0.24–1.0, peak modulation about 1.8 Hz, depth 36%. Pipe Org 2 is steady: about 0.6 Hz and 13% depth. The two have the same velocity response (127/100 ≈ 1.45) and similar key response (within about 30%).
- **Cause 2, aliasing.** Per-row `Cxx` point-sampled that wobble every 154 ms (MI153's row length), producing volume sequences like C0A → C25 → C13 → C0E → C28.
- **Fix:** an NTP-only Pipe Organ sample, log-domain smoothing, and row-mean envelope sampling (above). The organ now follows Pipe Org 2's real slow swell (volume 29 → 40 → 29 over about 1 s).

## On the IIGS (verified in GSSquared, 2026-11-06)
- **`just emu`** boots `build/monkey/disks/MI.NTP.PO` (`just disk`). This is a ProDOS 8 BazFast disk made from SenseiPlay's own `PRODOS` + `sensei.system` + `ntpplayer` + `dgr.radio.dgr`, with our songs in `/songs/<VARIANT>` (`INST.PER.SONG`, `INST.SHARED`, plus any trial variants; `PER.SONG` / `SHARED` before 2026-11-09), all 16 in one folder. It boots straight into SenseiPlay. A `README.TXT` at the root says what the two variant folders are: the template `config/games/monkey/disk/README.TXT` filled in from the staged songs (count, file names, placeholders: `src/migs/diskreadme.py`), staged as ProDOS TXT with CR line ends. `just emu-synthlab` also has them, under `/SenseiPlay/MI/<MODE>`.
  - **Size (2026-11-09):** the smallest power of two that holds it: `just disk` builds it at 1, 2, 4, ... 32 MB until every entry fits (4 MB now: about 2.9 MB used, 2363 blocks free). Verified in GSSquared: boots into SenseiPlay and plays MI160. A ProDOS volume can have any number of 512-byte blocks up to 65,535 (32 MB), recorded in its volume directory.
    - **CFFA3000:** mounts `.PO` / `.HDV` / `.2MG` of at least 256 KB and a multiple of 512 bytes as block devices; 140 KB images may be taken as Disk II floppies ([applefritter](https://www.applefritter.com/node/32022); [CFFA3000 Reference Manual](https://manualmachine.com/rdautomation/cffa3000/20407985-reference-manual) for the 32 MB ProDOS limit).
    - **Floppy Emu:** SmartPort hard-disk mode takes `.PO` / `.HDV` / `.2MG`, 32 MB per ProDOS image (more on recent firmware, HFS only). The image must be contiguous on the SD card ("image not contiguous" otherwise), and the 3.5″ modes need real 400K/800K images ([BMOW](https://www.bigmessowires.com/?p=2938), [BMOW](https://www.bigmessowires.com/2015/07/02/2-gb-smartport-hard-drive-for-apple-iigs/)).
    - **Emulators:** GSSquared, KEGS and AppleWin size hard-disk images from the file ([AppleWin help](https://git.applefritter.com/Apple-2-Tools/AppleWin/raw/commit/7f9563b8ea24ce51ecbb5fb18a8ff9fbbee3aa12/help/ddi-harddisk.html)).
  - **Distribution archives:** `just disk` also writes `build/monkey/dist/MI.NTP.zip` (the image, 1.5 MB: for emulators, CFFA3000, Floppy Emu) and `build/monkey/dist/MI.NTP.SHK` (ShrinkIt LZW/2 archive of the volume's files with their ProDOS types, 1.8 MB: unpack with ShrinkIt on a IIgs). cp2 writes `.SDK` ShrinkIt *disk* archives only at floppy sizes. Both are copyrighted derivatives of the game and ROMs, like the rest of `build/`.
- **Checked in the emulator** by driving it through gs2-mcp (`tap_key`, `video_text`, `state_get`, `read_mem ENSONIQ`):
  - MI150, MI160 and MI165 play, with 10–17 oscillators running and frequencies and volumes changing;
  - DOC RAM holds every sample byte for byte at the page the `.NTP` header gives;
  - the whole file is consumed by the header layout in `file_format.txt`.

  Not yet listened to by ear.
- **Converter loop rotation** (`split_rotate_loop`, since Nov 2019, "to reduce the swap bug"): each loop is rotated to start at its first sample nearest zero (unsigned 128), and the skipped bytes are appended to the loop header. It has no switch. With our 2040 B headers that made 2094 B + 8 stopper bytes, i.e. a 4 KB block per melodic sound, so DOC RAM overflowed ("Too large"). Fix: our loops start at a rising zero crossing with `loop[0] = 0` exactly, so the rotation is a no-op. The attack window shifts up to one period earlier to meet it.
- **SenseiPlay v2.0 directory bug:** it skips the first entry of each directory block after the first. A ProDOS directory's first block holds the header + 12 entries, so the 13th file is the first entry of block 2. With all 16 songs in one folder, MI165 was missing from the list.
  - **Cause** (SenseiPlay `src/p8lib.s`, tag v2.0): after each directory-block READ it points at offset 4 and steps one entry length before the first read. That skips the header in block 1, but in every later block it skips a real file. Entries 13, 26, 39, … of a folder are never shown.
  - **Workaround** (since 2026-11-07; before that, `PART1`/`PART2` folders of at most 12): `p8_tree` in the justfile adds a folder's files in sorted order and puts a small text file, `GAP.<n>`, in each skipped slot. `cp2 add` sorts the files of one call, so each run between placeholders is added separately. Verified in GSSquared: `PER.SONG` lists all 16 songs, with no `GAP.13`.
- **Navigation:** Down/Return move through the browser (".." comes first); Return on a song plays it.
- **GSSquared stereo is a heuristic (checked 2026-11-09, source `src/devices/es5503/soundglu.cpp` `ensoniq_mirror_mono_to_stereo`, since commit `160721cc`, in our pinned v1.0.0).** DOC channels map odd → left, even → right (TN #19 stereo card). But when every running (not halted) oscillator is on the same side, that side is copied to both speakers, so mono programs aren't heard on one side only. NTP gives each track a fixed side (`$doc_stereo_defaults`: 1 0 0 1 …, per track), so a song flips between true stereo and centred mono whenever the last oscillator of one side halts or one starts (a one-shot ending, a released loop stopped by the rest sample). The centred side is also louder. Our songs flip 0–110 times a minute (MI168: 52; simulated from the MODs). User report on MI168: channels "jumping from left to right or to center" well after note-ons. This is an emulator artefact: a real IIGS sums the channels to mono unless a stereo card is fitted, which then doesn't mirror. Not worked around.
  - **Measured 2026-12-02: today's songs don't trigger it.** Recordings made with `just emu-record` on GSSquared v1.1.0 (MI160, MI161 and MI168 of `inst-per-song`) have no mirrored audio. Not one 10 ms block that sounds has left and right correlated above 0.98 and within 0.5 dB of each other, and there are no flips. Recorded on a build of upstream's main (`e569985e`, with the stereo-hold fix of PR #257: once both sides have run, mirroring stays off for 5 s of emulated time), MI168 measures the same. Presumably both sides now keep an oscillator running through a song, but that wasn't checked on the DOC's registers. The fix still matters for MIDI Synth (docs/iigs-midisynth.md). An earlier reading of "1–2 % mirrored" from these recordings was wrong: it counted silent stretches, where both sides are trivially equal.
  - **The stereo-hold fix is in GSSquared v1.2.0, our pin since 2026-12-28** (source `soundglu.cpp`, `STEREO_HOLD_SECONDS = 5`). Checked on it: the first 30 s of MI168 (`inst-per-song`), recorded through SDL's disk audio driver, have no 480-frame block that sounds with equal left and right (0 of 2747). The Ensoniq's device id (21) and state blob are as in v1.1.0, and `ensoniq.cpp` is identical. The batching and `halt_osc` code read in v1.0.0 is still there, so the early swap-mode loops below remain. Output level did change between v1.0.0 and v1.1.0 (`generate_samples`): the mix is averaged over the enabled oscillators + 2 slots, cut by the system volume ($C03C, 20 ms glide) and multiplied by 64, where v1.0.0 divided it by 8, so absolute levels aren't comparable with v1.0.0 recordings.
- **GSSquared starts swap-mode loops early (checked 2026-11-09; source `src/devices/es5503/ensoniq.cpp` `generate_samples` / `halt_osc` and `soundglu.cpp` `ensoniq_catch_up`, v1.0.0).** The emulator renders the DOC in batches of up to 256 output samples (≈ 9.7 ms at 26 320 Hz), one oscillator at a time over the whole batch, in oscillator order. When a swap-mode attack oscillator reads its stopper byte, `halt_osc` starts the partner with accumulator 0, and the partner then renders from the *start* of that batch if its number is higher. The converter always gives a 2-oscillator track an even first oscillator (`ntpconverter_lib.php`, track assignment steps by 2), and NTP plays the attack on it and the loop on the next one (`generate_osc_2`). So in GSSquared every loop starts 0–255 samples early and sounds on top of the attack's last milliseconds, at an unrelated phase. A real DOC steps all oscillators every sample, so the loop starts on the sample after the stopper. Simulated on MI153's Pipe Organ (`gs2swap.py`: attack + loop summed with the loop δ = 0..255 samples early): level bumps up to +6 to +9 dB and dips to −5 to −7 dB over a few ms, beyond +3/−6 dB on 38–88 % of swaps, about equally in `shared` (key 60) and `shared-pitch` (key 74). User report (2026-11-09): the shared Pipe Organ loop has "a nasty misalignment on the GS that isn't super evident on Linux MOD players", in both versions, more so with the pitch plan. Every looped sound is affected; sustained organ chords in a slow song expose it most. Our sample data can't avoid it (the overlap length is set by the emulator's batch timing). Not worked around; a fix belongs in the emulator (start the partner at the halting sample's index within the batch).
- **Loops start at their gentlest rising crossing (2026-11-09).** User report, in KEGS (whose DOC starts the partner at the exact sample, `src/doc.c` `doc_sound_end`): shared-pitch Pipe Organ "does still have a noticeable click on each loop". The handover still slips by a fraction of a sample: the attack oscillator spends an output sample reading its 0 stopper byte, and the loop oscillator starts at phase 0. The error that costs is the waveform's slope at the loop's start. `join_aligned` took the first rising crossing of the cycle, which in an organ cycle (several crossings) was often the steepest: shared-pitch Pipe Organ started at band-limited slope 85 (8-bit steps −74 → 0 → +70, its largest anywhere) where 11 was on offer; Pipe Organ Lo 23 for 1; shared Pipe Organ 21 for 13. Now it rotates to the rising crossing of least slope in the first cycle (the attack then moves into phase with it, as before). Crossings are found on the 8× oversampled waveform (`rising_crossings`): the gentlest is often a shallow dip below zero between two samples of the same sign, which a sample sign test misses. Only the first cycle, because a raw loop's level moves: a crossing deep in a 16 KB loop can sit in a wobble trough, and the loop is level-matched to the attack there (searching the whole loop moved per-song-pitch steals 433 → 278 through those level changes). Test: `test_aligned_join_starts_the_loop_at_its_gentlest_rising_crossing`.

### MI153: low notes "not coming across" (2026-11-07)
User report: heard on the IIgs.
- **Cause 1, the loop was taken from the attack.** It was taken right where the 2040 B attack ends (about 0.12 s), before Pipe Org 2's fundamental has built up. Even at the sampled key (60), the MT-32 has 61% of its sustained energy in the fundamental; the loop had 17%, with 34% in the 2nd harmonic. So the whole organ was thin.
  - **Fix:** take the loop from the steady sustain, with a 4-cycle raised-cosine crossfade from the attack. To keep the converter's rotation a no-op, the loop still starts at a rising zero crossing; of those, it picks the one whose phase best matches the attack's tail.
  - **After:** harmonic profiles at each sound's sampled key are within 0.12 (half the L1 distance over 8 harmonics) for 12 of the 14 shared sounds. Strings are at 0.19: averaging a chorused ensemble thins its upper harmonics.
- **Cause 2, the MT-32 voices Pipe Org 2's low register differently.** Fundamental share by key: 36 → 5%, 40 → 2%, 43 → 29%, 48 → 25%, 55 → 52%, 60 → 61%. Below key 52, most of the energy is in the 2nd–4th harmonics. Transposing the key-60 sample down put about 50% of the energy at 65–98 Hz, where small speakers have little output.
  - **Fix:** the key-split low sample (above). Keys 40–51 now match: about 26% fundamental, 31% 2nd harmonic.
  - **Remaining:** keys 36–39, where the MT-32 is 3rd-harmonic heavy, would need a third sample. Only 2 DOC pages are left.
  - In-song balance: low notes (below key 52) sit 8.6 dB under the upper notes in the MOD, 7.1 dB on the MT-32.
- **Side bug found:** with the loop taken later, rows inside the attack were scaled by the loop-relative gain. That made decaying sounds' attacks too loud (Taiko +5 dB in its first 100 ms). Fixed with gain 1 during the attack.

## Recording the songs (`just emu-record`, 2026-12-02)
`just emu-record` (`src/migs/emurecord.py`) records each song of the NTP disk as SenseiPlay plays it in GSSquared, as one lossless master per song: `build/<game>/capture/<variant>/<song>.mkv`, H.264 RGB at QP 0 cropped to the IIgs display (948×652 with GSSquared 1.2.0; 1000×694 on 2026-12-02) plus FLAC, titled with the song's name. Nothing appears on the desktop or comes out of the speakers. It's Linux only and needs Wayland (`cage`, `wf-recorder`, `ffmpeg`, all in Fedora's repos); elsewhere it says so and skips. It was built and checked on Fedora 45 with GNOME on Wayland.
- **Picture:** GSSquared runs in `cage`, a kiosk compositor, on wlroots' headless backend (`WLR_BACKENDS=headless`, a 1280×720 output), with SDL on Wayland, so there's no XWayland. `wf-recorder` records the output with libx264rgb `ultrafast` at QP 0. GSSquared draws its menu bar and the display at x 140–1139, y 26–719. The tool finds that box from the border colour on a frame, so the window's layout isn't hard-coded. GSSquared reports the same speed headless as on the GNOME desktop: "CPS 4.37 MHz" at the `7.159mhz` setting on SenseiPlay's file list. VAAPI encoding (`-c h264_vaapi`) failed in wf-recorder 0.6.0's filter graph ("A hardware device reference is required").
- **Sound:** SDL's disk audio driver writes GSSquared's output to a file, so the samples are exactly what the emulator produces. It writes in real time: measured 177.5 KB/s against 176.4 KB/s for 44.1 kHz stereo s16le, and MI154's 9.6 s pass took 9.63 s. It writes 4096-byte (23 ms) blocks. A PipeWire null sink was tried first and dropped, for two reasons. SDL opens the default device by name, which overrides `PULSE_SINK`. And EasyEffects holds every application stream on its own sink, so `pactl move-sink-input` is accepted and has no effect. That attempt played about 8 s of MI150 on the user's speakers.
- **Dropouts in the first recordings (found and fixed 2026-12-29).** Every clip longer than about 15 s had 50 ms of exact silence every 15 s. SDL's disk driver waits whole milliseconds between blocks, rounded down (`SDL_diskaudio.c`: `io_delay = sample_frames * 1000 / freq`). At its default of 1024 frames that is 23 ms for 23.22 ms of sound, measured 0.62% too fast. GSSquared stretches its output by at most 0.5% to keep its queue filled (`soundglu.cpp`, `ensoniq_flush_sdl_staging`), so the queue ran dry, and it then puts in 50 ms of silence. The recorder now sets `SDL_AUDIO_DEVICE_SAMPLE_FRAMES=886` (20.09 ms: the 20 ms wait plus its overrun), measured 0.04% fast; 895 and 904 were 1.1% and 2.1% fast. It's a fault of recording to a file only, not of the songs.
- **Every recording is checked for dropouts** (`src/migs/capturecheck.py`) against the DOC render of its MOD with linear volume. It looks for exact zeros of 5 ms or more where the render is sounding, and for lasting shifts of 10 ms or more in the recording's delay behind the render (note onsets, 3 s windows). SenseiPlay's tempo is up to about 0.35% faster than the render's, depending on the song, so a steady drift isn't a fault. A clip that fails is written as `<song>.bad.mkv` and the run exits with an error. Measured 2026-12-29: no false alarm on seven clean takes of five songs; every 50 ms gap found in four faulty ones; one 1/60 s frame cut out of a clean take was found at 5 of 5 places in MI158, MI159, MI160 and MI165, but 2 of 5 in MI154, which is only 10 s long.
- **The files are lossless masters** (since 2026-12-29; lossy MP4s before): RGB as the compositor has it, checked on the border colour (`$22F` reads exactly 34, 34, 255), constant 60 fps, about 2 Mbit/s with the sound. They're for transcoding, not for browsers: the web site's own script makes its H.264/AAC and VP9/Opus files, each straight from the master. Staying in RGB also avoids wf-recorder's YUV, which is limited-range BT.601 marked full range and made the first clips look washed out. The crop leaves out GSSquared's last three rows, which stop 60 pixels short of the right edge.
- **Driving SenseiPlay** goes through gs2-mcp: `tap_key` with SDL scancodes (Return 40, Esc 41, Down 81, Up 82) and `video_text`.
  - Its list cursor is drawn in inverse, with bit 7 clear (`$0D $09 $31 $35 $30` = `MI150`), so the tool reads which entry is selected from the screen. A folder opens with the cursor on `..`. After a song, the cursor stays on that song.
  - The song's screen ("Pos: nn Pat: nn", the VU bars, the title in quotes) appears about 0.5 s after Return. A song that plays once returns to the list by itself at its F00, and a looping one stops on Esc. Each song's pass comes from its MOD (`docrender.song_pass`, which follows `doc_blocks`' rules; within 0.1 s of the DOC previews' lengths less their 1 s tail). A loop gets `--tail` seconds (4) of its next pass, faded out over the last 2.
- **Picture and sound are lined up** on SenseiPlay leaving its file list. In the sound, that's the file's size when the screen is first read as changed. In the video, it's the frame with the highest ffmpeg scene score in the first 6 s. That's only about 0.08, because the border and frame stay, against ≤ 0.013 for any other frame. Checked on MI150 and MI154: the VU area brightens in the same 50 ms bin as the sound starts. Loading takes 0.05–0.24 s from leaving the list to the first note.
- **Cost:** about the songs' total length plus about 2 s each. The emulator must keep real time, so the recording runs at normal priority; the final encodes run at nice 10. GSSquared is launched with `--no-quit-confirm` and quit through gs2-mcp's `quit`. A SIGTERM opens a quit dialog, which headless leaves the process running.

## Sample-set modes and long loops (2026-11-07)
NTP files carry their own samples, and `NTPprepare` copies them into DOC RAM for each song. So the MIDI Synth "one shared bank" constraint doesn't apply. Both modes are built side by side (`ntp_modes` in the justfile). Since 2026-11-09 the builds are named `inst-per-song` and `inst-shared`: `[modes.*]` variants with these sample-set modes as `base` and nothing overridden (`build/monkey/ntp/inst-*/`, disk folders `INST.PER.SONG`, `INST.SHARED`). Measurements below use the mode names.
- **`per-song`** (default `samples` in `config/games/monkey/ntp.toml`): each song carries only the sounds it plays (`sample_set`). Its free DOC RAM, after `reserve_pages` (16 pages = 4 KB for game sound effects), goes to longer loops. Until 2026-11-18 a legacy planner (`ntpsamples.plan_loops`, the `loop_budget` option) repeatedly doubled the loop with the most sustained playing time per byte; it was removed, and `plan_loops_valued` (docsim 2.0, loops priced by measured value per DOC page) is now the only planner. Either way, while everything still packs the way NTP packs it, up to `max_loop_bytes` (16 KB) and the recording's length. Example: MI153 carries 3 organ samples with 16 KB loops (204 pages).
- **`shared`**: one set for every song (union of sounds and key ranges; loops planned over all songs' usage). `[modes.shared]` sets `reserve_pages = 0`, because the full set needs 256/256 pages with 512 B loops. NTP-only sounds can be limited with `modes = [...]` (Pipe Organ Lo2 is per-song only; in shared mode keys 36–39 fall back to the nearest split).
- **Long loops** (`raw_loop`) are for **steady** sounds only: the level's trend must drop ≤ 6 dB from the sustain start to note-off (`is_steady`). They hold k recorded periods (chorus, beating and vibrato kept), with a crossfade seam: the last 25% fades into the audio just before the loop start. Decaying sounds (bass, marimba, vibes, xylophone) keep the 512 B averaged-cycle loop, because a raw loop would bake the decay in and pump.
  - **Trend, not range (2026-11-09).** `is_steady` used to require the 250 ms-smoothed level's *range* to stay within 6 dB. The MT-32 Elec Organ's rotary wobble swings ±10 dB at every key, so the range test passed or failed by where the wobble fell: steady at keys 60–64, not at 40–58. French Horn (beating) and Strings flipped the same way. It now fits a least-squares line to the dB envelope. Measured trend drops at the sampled key ±12: decaying sounds 10–50 dB, steady ones within ±5 dB, with no sound changing class across keys. French Horn is now steady: in MI167/MI168 it gets an 8192–16384 B raw loop that carries its beating (MI167's Strings loop shrank 16384 → 8192 B to make room). Not yet listened to.
- **The loop start is still exactly zero** (`zero_start`): a fractional FFT rotation of the periodic loop. Forcing the start sample to 0 left a step of up to 11× a normal sample step at steep crossings, a click every pass (heard as a buzz in MI153, about 25 Hz).

### Ninjaforce converter: oscillator assignment bug
`determine_osc_per_track` assigns oscillators first-fit in track order over 0–30, with 2-oscillator tracks starting on even oscillators. Interleaved 1- and 2-oscillator tracks strand odd oscillators, so tracks can get no oscillator even with ≤ 31 in total. The converter reports no error: it writes 0 (PHP "Undefined array key 17/18" at `ntpconverter_lib.php:1613`), so those tracks use oscillator 0, which clashes with track 1.
- **Fix:** `convert_song` emits all melodic (2-oscillator) tracks first, then drums. `ntp_oscillators` replays the converter's assignment, and `main` fails the build if it wouldn't fit.

### Disk folder order
SenseiPlay lists entries in directory order, and `cp2 add` of a tree follows the host's readdir order: `SHARED` came before `PER.SONG`, and `PART2` before `PART1`. `ntpdisk` and `hdimage` now `cp2 mkdir` the folders in sorted order, then add each folder's files sorted (`p8_tree`).

## Shared set as a resident instrument bank (2026-11-07)
Goal: a game loads the instruments once and leaves them in DOC RAM, then loads only each song's sequence data from disk. We don't write that loader; the shared-mode output is built to make it possible.

**Patch inventory** (all 16 songs, every channel, every note):
- No song changes program mid-song, so recording the first program per channel (`read_notes`) is exact.
- Every program on every channel maps to a shared-set sample (`melodic_entry`), and every rhythm key but one maps to a drum sample.
- The exception is rhythm key 76, one hit in MI166. It's silent on a stock MT-32 (Munt renders nothing) and is dropped, as in the GM conversion (`docs/mt32-to-gm.md`).

**Byte-identical bank in every shared `.NTP`:**
- **Samples and DOC placement** were already identical: the same sample set, same order, packed by the converter the same way.
- **Default volumes** used to differ per song. Shared mode now uses one loudness reference for all songs (`level_ref` = the loudest song's) and sets each sample's default volume to its median note-on volume over all songs. A side effect is consistent levels between songs.
- `just ntp` runs `ntpcheck --shared` (`src/migs/ntpfile.py`), which fails if any shared song's instrument records or sample data differ.

**4 KB sound-effect reserve, always** (`reserve_pages = 16` in both modes):
- The full shared set needed 254 pages with 512 B loops. `[modes.shared] ntp_attack_bytes` (a decision the build checks since 2026-11-11: `check_fit` fails when the set doesn't fit at its smallest and logs a cut no longer needed) gives 1016 B attacks to the four sounds where that costs least, by mean log-spectral distance vs Munt over the first 0.6 s at the sampled key:

  | sound | cost |
  |---|---|
  | Elec Organ | −0.28 dB |
  | Sax | −0.10 dB |
  | Acou Bass | +0.04 dB |
  | Vibes | +0.06 dB |

  Others cost more: Pipe Organ +0.57, Panpipes +1.00, and Xylophone +28 (its whole sound is the attack).
- Result: 240/256 pages, highest page used 239, so pages 240–255 are free in every song. Per-song mode keeps the same reserve (e.g. MI153 uses pages 0–203).

**A game loader's view** (`ntpfile.NTP`):
- **Bank, loaded once** (62,444 B): the `instruments` section (14-byte records + names: type, length, loop, volume, finetune, DOC page, DOC size) and the `samples` section. Copy each sample to its DOC page. The instrument records stay in RAM for the player.
- **Per song** (7–78 KB; 534 KB for all 16): `header` + `tracks` + `order` + `patterns` (`NTP.song_part`).
- The stock `NTPprepare` expects one contiguous file. A resident-bank game would rebuild that image in RAM (song header + resident instrument records + song order and patterns), skipping the sample copy. Alternatively it could patch the player to keep its instrument table and skip `NTPprepare`'s DOC upload. That's outside this project's scope; `ninjatrackerplus.s` is the reference.

## Build speed (2026-11-07)
`just disk` (both modes, previews, `.NTP`, bank check, boot disk) went from about 4 min to **22 s**. All 64 MOD/NTP outputs are byte-identical to the build before the changes (sha256).
| cause (cProfile) | fix |
|---|---|
| `smooth()`: `np.convolve` with 250 ms (8000-tap) windows, O(n·w); 36 of 56 s in shared mode | cumulative-sum moving average, O(n), the same window as `np.convolve(..., "same")` (max deviation ~1e-12) |
| velocity/key responses re-measured from the same WAVs for every song (3177 `rms_envelope` calls, 3000 WAV reads) | in-process `_render` cache (read-only arrays) plus `_peak` memo. `mt32bank` is untouched, so the MIDI Synth bank can't change |
| `best_tuning` (then `_best_tuning`): Python triple loop (k × finetune × note) | NumPy over (k, finetune, note). `argmin` picks the first minimum in the same scan order, so the same tuning is chosen (tested against the loop) |
| MIDI parsing and grid detection repeated per pass | `read_notes` cached by path + mtime, `detect_grid` by onsets |
| recipes serial | modes build concurrently; ffmpeg previews and PHP conversions run on all cores (`xargs -P $(nproc)`) |

`ntpmod` itself: per-song mode 169 s → 10 s, shared mode 49 s → 10 s.

## Build scheduling and memory (`migs.slotpool`, 2026-11-19)
`just ntpmod` builds every variant in its own `ntpmod` process, and each used to start `cpus // 2` workers: 12 workers on 4 cores for MI1's three variants, and on a 64-thread CPU 96 workers at up to ~750 MB each. Now every song build, the shared-set planning (it runs in the variant's own process) and each preview step takes one of N **slots** first, in whichever process it runs, so at most N run at once.
- **N** = min(logical CPUs, RAM × 0.5 ÷ 800 MB), at least 1 (`MIGS_SLOTS` forces it; `MIGS_WORKER_MB`, `MIGS_RAM_FRACTION` tune it). Here (8 threads, 15.8 GB): 8. `-j` / `MIGS_JOBS` is now only a cap on one variant's share.
- **Slots are flock(2) files** in `build/cache/slots/` (made on demand): the OS drops a lock when its holder dies, so a killed build leaves nothing stale, and no process holds one slot while waiting for another (no deadlock). The directory is global, so `testdisk`, `tools/ntp_bench.sh` and concurrent bench runs share one budget. Standard library only, so recipes call `python3 -I src/migs/slotpool.py run -- CMD` (the previews).
- **Memory guard (Linux):** a song waits while free memory minus a reserve (1 GB or a tenth of the RAM) is below one worker's estimate, but only while some other slot is held, so a small machine builds one song at a time rather than never. Admissions are also **staggered** (1 s, `MIGS_STAGGER_S`): a worker admitted a moment ago hasn't allocated its memory yet, so free memory overstates what is left. macOS has no cheap, reliable free-memory figure (`vm_stat` counts compressed pages badly), so there the slot count is the only limit.
- **One song per worker process** (`max_tasks_per_child=1`) with a pinned start method (`forkserver` on Linux, `spawn` on macOS): a worker kept alive after its song would hold its memory while its slot was free, and a reused worker's `ru_maxrss` is a high-water mark over several songs. `fork`, the default on Linux before Python 3.14, would start every worker at the first submit and doesn't allow `max_tasks_per_child`.
- **Measured** (MI1 `inst-per-song`, 16 songs alone, `ps` over the process tree, 2026-11-19): 2 workers 111 s, peak 1.6 GB; 4 workers 88 s, 2.5 GB; the largest single process ~750 MB; each extra worker ~440 MB on average, and ~0.7 GB for a variant's own process. All three MI1 variants on four songs (152, 154, 165, 167), interleaved repeats: 1 worker per variant 77–83 s (1.8 GB drop in free memory), 2 per variant 67–69 s (3.2–3.6 GB), 4 per variant 65–67 s (4.0 GB).
- Output is byte-identical (scheduling only); playback on the IIgs is unaffected.

## Smoother sustains (2026-11-07)
User report: shared-version sustains "still a little choppy". Measured from the MOD patterns, on held notes: note-volume level, ±1 flicker reversals, and step sizes. Then fixed in four steps:
1. **Volume resolution (shared only).** The common loudness reference from the resident-bank work left quiet songs at MOD volume ~4 (MI153: median 4, 29.5% flicker, 2.5 dB per step; per-song: 32, 0.1%). **Fix:** shared mode normalises each song to its own loudest moment again, like per-song. Bank-compatible default volumes are each sample's median over the per-song-normalised volumes. The MT-32's song-to-song balance goes to `build/monkey/ntp/shared/levels.toml` (`gain_db`, `play_volume_scale`) for a game's `NTPsetplayvolume`.
2. **Rounding flicker.** A slowly moving target near x.5 flipped the volume 4→5→4. **Fix:** `volume_hysteresis` (0.75): a row changes volume only when the target has moved ≥ 0.75 of a step from the current value.
3. **Handover step.** The loop was level-matched to the source at the sustain point (0.4 s), not where the attack ends. Every note stepped at the attack→loop handover, against an MT-32 that doesn't: Strings +3.1 dB vs +1.2, French Horn −3.1 vs −0.4, Fantasy +1.7 vs −1.4. **Fix:** the loop is level-matched to the attack's tail, and the envelope eases from gain 1 to the contour over `handover_s` (150 ms, linear in dB). Handover changes are now within ±0.7 dB, following the MT-32's direction (Shakuhachi's real −4.4 dB fade is eased to −2.2).
4. **Stepped tremolo.** Steady sounds' chorus/beating (Chorale: −1…−8 dB at 2.5 Hz) passed the 250 ms smoothing as ±1-step row flips: a stepped tremolo on a static loop. A raw loop already contains that modulation, so the rows doubled it. **Fix:** steady sounds smooth their contour over `env_smooth_steady_s` (0.8 s), and at least the raw loop's length.
5. **Pumping beats (2026-11-09).** User report: MI168 has "unpleasant jumps in volume" well after some note-ons, subtle in a desktop MOD player, pronounced on the IIGS. **Cause, measured from the MOD:** French Horn is a decaying sound (512 B averaged loop, 250 ms smoothing), and its MT-32 beating (0.57 s, 13 dB; "Loop lab" below) survives that smoothing. The rows pump it in 111 ms steps: `29 26 20 23 33 34 25 19 22`. MI168 had 93 mid-note horn steps of 2.5–3.6 dB, 36 of them upwards; every other melodic part stayed under 2 dB. The DOC applies a new volume at once (GSSquared `ensoniq.cpp` uses the register value directly; there is no volume ramp), while libopenmpt ramps volume changes by default, hence "subtle on the desktop". **Fix:** `env_max_rise_db` (1.5): a sustain row rises at most 1.5 dB (at least one volume step) above the previous row, and the release starts from the level that plays, not the unlimited target. **Falls are not limited:** a symmetric limit slowed real decays (Marimba, Vibes fall 3–5 dB a row), which held tracks longer: steals per-song MI160 261 → 278, shared 167 → 223, plus one dropped note. With rises only, notes, drops, steals and delays are identical in every song, in both modes.

   Rises ≥ 2.5 dB on held notes (all parts, drums included): MI168 41 → 5, MI167 50 → 4 (per-song) and 27 → 5 (shared); no other song changes on this measure, and the 5 left are drums. Cost: the limited rows lag the contour where it rises fast: French Horn mean 0.2–0.4 dB per row (p95 1.7–2.1 dB), Strings in per-song MI161/MI167 0.4–0.65 dB (p95 1.9–2.8 dB): their beat and swell are softened. Everything else changes ≤ 0.1 dB on average. Not yet listened to.

Results (flicker % of held-note volume triples; median note volume):

| song | shared before | shared after | per-song after |
|---|---|---|---|
| MI153 | 4 vol, 29.5% | 32 vol, 3.7% (±1 at vol 32 ≈ 0.3 dB) | 30 vol, 5.7% |
| MI159 | 4 vol, 7.3% | 10 vol, 2.2% | 10 vol, 0.2% |
| MI160 | 10 vol, 3.5% | 24 vol, 0.2% | 24 vol, 0.5% |
| MI161 | 7 vol, 3.4% | 20 vol, 1.4% | 20 vol, 0.4% |

Single-note levels vs Munt are unchanged (all within about ±3 dB, as before). The shared bank check still passes.

Not done, noted for later: a longer attack→loop crossfade (12 vs 4 cycles) made no measurable difference to the handover spectral flux.

## Loop lab: why the shared loops still buzzed (2026-11-07)
Measured with `just looplab`; details, sources and the full method comparison are in `docs/sample-construction.md`.
- **The converter is innocent:** NTP header and loop bytes equal the MOD bytes + 128.
- **8-bit rounding:** the averaged-cycle loops were exactly periodic only in float. With a fractional number of samples per cycle (e.g. 512 B / 15 = 34.13), each cycle rounds differently. The error repeats once per loop: a loop-rate buzz at −37 to −48 dB in 10 of the 16 shared sounds (Xylophone −21 dB). Loops with a whole number of samples per cycle had none.
- **`zero_start` forced `loop[0] = 0`** at a linear-interpolation crossing. The band-limited wave isn't 0 there (up to 1 LSB), so one sample per pass was wrong.
- **What fixes both:**
  - k must divide the loop length;
  - band-limit one cycle and tile it;
  - put an exact (Newton) band-limited zero crossing at `loop[0]`;
  - shift the attack by up to one period so it ends in phase with the loop.

  With a power-averaged harmonic cycle as well, there is no buzz in any sound, the timbre is within 0.6 dB of the MT-32's sustain average, and handover steps are ≤ 0.3 dB. Not integrated yet: waiting for the user's listening verdict.
- **Not swells but beats:** the "slow swells" in Strings, Horn, Fantasy, Shakuhachi and Chorale are deep beating between detuned partials, at 0.4–0.9 s and 5–13 dB. A 512 B loop can't hold it.

### One-shots (2026-11-07)
Decaying melodic sounds that reach the 8-bit floor within the DOC RAM their attack + loop would take are stored whole, with exact tuning. Today that is only Xylophone. Rule and measurements: `docs/sample-construction.md`, "One-shots". The freed pages stay free (the shared bank is now 238/256). The build log now lists dropped notes per sound (`MInnn dropped (no oscillator): ...`).

### Tremolo from short raw loops (2026-11-07)
User report: a noticeable, unpleasant tremolo on a prominent instrument in shared MI158 and MI160 (the organ), absent from per-song and from the MT-32.

**Cause, measured.** Shared Elec Organ was the one raw loop left in the shared bank: 1024 B, 65 ms, 17 cycles. That is a slice of the organ's rotary wobble (≈ 0.53 s, 12.6 dB), so its cycle levels span **6.3 dB**, replayed **15.3 times a second**. In per-song the loop is 8192 B (1.1 Hz) and holds about two wobble periods, so it moves the way the MT-32 does. The `Cxx` contour isn't the cause: every averaged loop has ≤ 0.2 dB of level range. The same defect was in per-song MI160: Fantasy 2048 B, 6.1 dB at 5.6 Hz; Shakuhachi 2048 B, 2.5 dB at 5.4 Hz.

**Fix: a measured gate** (`raw_loop_ok`; config `raw_loop_slow_hz`, `raw_loop_max_tremolo_db`, `raw_loop_max_buzz_db`). Every raw loop size a steady sound might grow to is built and measured, and only passing sizes go into `raw_ok`. The loop planner grows only through those, skipping sizes that fail.

A size passes when either:
- **it repeats slowly** (≤ 2 Hz), so its movement reads as the sound's own wobble; or
- **it is as clean as the averaged loop it replaces:** the level range across its cycles is ≤ 1 dB (`loop_tremolo_db`) *and* its loop-rate content is ≤ −50 dB (`loop_buzz_db`). For comparison, Trombone at 1024 B had no tremolo but −39 dB of buzz.

**Build check:** the build fails if any loop in either mode fails the gate (`loop_problems`).

**Result:**
- **Shared:** every sound now has a 512 B averaged loop, with no raw loops. Elec Organ has 0.1 dB of level range (was 6.3 dB). The bank is 236/256 pages, and the freed pages stay free.
- **Per-song:**
  - MI160: Fantasy 2048 B → 512 B averaged; Shakuhachi 2048 B → 8192 B (1.4 Hz).
  - MI163: Sax 4096 B → 512 B averaged, and Trombone grows to 16384 B.

  Note statistics are unchanged, except 9 more steals in shared MI160.

### E′+ loops: trialled, then the standard (2026-11-07)
E′+ was first built as trial variants, `per-song-e` and `shared-e` (`[modes.<name>]` in `config/games/monkey/ntp.toml`: `base` + `loop_construction = "eprime"`), next to `per-song` and `shared`. After listening (user, 2026-11-07), it became the default:
- `loop_construction = "eprime"` is set in `[defaults]`.
- The variants were dropped, and the new `per-song` / `shared` are byte-identical to the old `-e` builds (64 MOD/NTP checksums).
- The original averaged-cycle loops stay selectable with `loop_construction = "averaged"`. A variant using them, `base = "shared"` + `"averaged"`, reproduces the old `shared` byte for byte.
- The code is in `src/migs/loopbuild.py`, moved from the research harness `looplab`.
- **What changes:** only the short (512 B) loops, which are built as E′+ (`ntpsamples.eprime_attack_and_loop`, using `loopbuild`):
  - whole samples per cycle (`ntpsamples.best_tuning(whole_cycles=True)`);
  - a power-averaged harmonic cycle over the sustain detected by `looplab.settle`;
  - an exact band-limited zero crossing at the loop start;
  - an attack aligned in phase with the loop.

  Long raw loops are unchanged, and still pass through the tremolo/buzz gate.
- **Measured on the built `shared-e` bank:** the 8-bit loop-rate buzz is gone in all 15 looped sounds. In `shared`, 10 have it, at −37 to −48 dB. Tuning error grows to at most 3.5 cents (Pipe Organ Lo).
- **When the variants were added,** the original builds were unchanged: `per-song` and `shared` were byte-identical to before (64 MOD/NTP checksums). Both shared banks passed `ntpcheck --shared`, at 236/256 pages.

## Ghosts: delayed notes revive the previous note's loop (2026-11-07)
User report: SenseiPlay has abrupt note endings that sound like evictions, absent when VLC plays the same MODs.

**Cause** (NinjaTrackerPlus source, `vendor/ntp/src/ninjatrackerplus.s`, `setup_effect` and `setup_note_delay`):
- A cell's instrument number is applied at **tick 0**, and so is its default volume (`what_to_do |= 1`, written to the DOC that tick).
- `EDx` postpones only the **note** (`note_delay_note`). The old oscillators are stopped and restarted only at tick x.
- Our note-offs fade to `C00`, and a looped sound keeps running silently after that.

So on every delayed note, NTP first turned the *previous* note's loop up to the new instrument's default volume, for 1–2 ticks (23–56 ms), then cut it. Desktop players delay the whole cell (libmodplug, libopenmpt), so they never play it.

There were about 3,500 such ghosts per build. Examples: MI152 ≈ 600, MI160 ≈ 500–580, MI163 ≈ 490.

**Confirmed in GSSquared:**
- Test MOD: a looped organ note, `C00`, then `ED2` notes with an instrument number. SenseiPlay was driven through `gs2-mcp` (keys plus `video_text`), and the DOC registers were polled at 60 Hz.
- At the delayed row, the old loop oscillator (still at the old pitch, freq 327) went from volume 0 to 160. It ran for 100 ms (2 ticks at tempo 50), then the new note (freq 489) started.
- A non-delayed control note had no ghost.
- libopenmpt renders the same window as silence (−180 dB).

**Fix** (`halt_released_loops`, on in every variant):
- `build_samples` adds a silent 248 B one-shot, `rest`: 1 page and 1 sample slot. Shared now has 31 samples, the MOD maximum, and 237/256 pages. (Since 2026-11-09 the rest is looped, 2 pages, and only 2-oscillator tracks get it: see "Flicker" below.)
- Where a release reaches volume 0, `convert_song` writes `C00` *plus* a rest note into that cell. Triggering the rest stops the loop's oscillators, and the rest halts itself on its stopper bytes. MOD 0 = DOC 128 = silence; DOC 0 would stop it at once.
- In GSSquared, at the same delayed rows the volume still rises at tick 0, but every oscillator is halted, so nothing sounds.
- The built MODs now have 0 ghosts in all four variants built then (per-song, shared and their E′+ trials), out of about 5,400 delayed notes each. The build log's `halt` column counts the halted releases.

**Desktop output:** unchanged apart from inaudible mixer residue (−68 to −71 dB, at most about 20 LSB), as long as the rest doesn't alter track choice: `trk_inst` keeps the note's sample. Marking released tracks as "rest" had moved notes between the panned channels.

**One cost:** per-song MI167 was exactly at its page limit, so the rest's page halved its Strings loop (16384 → 8192 B, about one beat long; it passes the tremolo gate).

**Flicker: delayed notes started their loop at a stale volume (fixed 2026-11-09).**
- **User report:** "some flicker on the notes" early in MI153's pattern 3.
- **Measured** with a GSSquared DOC register log (all 32 oscillators about every 17 ms):
  - a delayed note's attack oscillator started at the new default volume, but its loop oscillator still held the last release level of the track's previous note;
  - track 11 (key 82): attack 120, loop 28. The attack lasts about 35 ms, then the loop played 12.6 dB down for about 65 ms until the next row's `Cxx` (92);
  - track 7 (key 48): 132, then 24, then 104.
- **Cause** (`ninjatrackerplus.s`): at tick 0 the player writes the cell's default volume through the routine for the *current* instrument's type (`talk_to_doc_play`, indexed by `osc_instrument_type`). After a halt that instrument is the rest. As a one-shot, the rest used `talk_to_doc_1osc`, which writes oscillator A only. At tick `x` the note starts with control, pointer and size writes but no volume write (`talk_to_doc_2osc`, `what_to_do` bit 7), so B kept its old value. On a track's very first note there is no instrument yet, with the same result (MI153 track 12: loop at 0).
- **Fix:**
  - **The rest is looped:** a silent 248 B header plus a silent 256 B loop. NTP treats it as a 2-oscillator instrument (converter types `%0010` and `%0111`), so tick 0 writes both volumes. Cost: 2 DOC pages instead of 1 (+1 page in every song; no loop changed), still 1 sample slot.
  - **Only 2-oscillator tracks get it:** on a 1-oscillator track it would make the converter give the track a pair. Cut one-shots there (MI160 and MI162 Xylophone: 179 and 130 halts) now end with `C00` alone. Ghost check on the built MODs: of 345–363 delayed notes on MI160's 1-oscillator tracks and 200–208 on MI162's, none follows a cut one-shot that is still sounding. This also removes a latent bug: `preceding_silent` could put a delayed drum note with no instrument right after a rest, which NTP would have played with the rest.
  - **A melodic track whose first note is delayed** gets the rest on the row before it (a looping song's later passes find the track already 2-oscillator): +1 to +7 halts per song.
- **After** (GSSquared, whole of per-song MI153): 199 attack-to-loop handovers. The only one with the loop more than 3 dB below the attack is a row's `Cxx` landing at the same moment (both oscillators 144 → 96). Every other build number is unchanged in both modes, apart from the halt counts.

**Ghosts on still-sounding tracks (fixed 2026-11-11: `halt_before_delayed`, on by default).**
- **User report:** in MI160, "a pretty audible wacko out-of-place tone in pattern 4 and several in pattern 6. Very brief, high volume." Heard in SenseiPlay on GSSquared and on KEGS, not in VLC.
- **Measured** with a GSSquared DOC register log (all 32 oscillators every ~17 ms, SenseiPlay driven through gs2-mcp; DOC pointers matched to the samples through a dump of DOC RAM):
  - the same tick-0 ghost as above, on tracks `halt_released_loops` doesn't reach: a release still above 0 (DOC volume 4–8, about −30 to −36 dB) or a note cut for this one (a Marimba at 72);
  - the previous note jumped to the delayed note's default volume (228: Acou Bass 57 × 4) for 50–67 ms, +24 to +35 dB (+10 dB for the cut Marimba);
  - patterns 4 and 6 (counted from 0, as SenseiPlay shows them) held 1 and 6 of the loud ones; whole song, per-song: 105 jumps to DOC volume ≥ 100, 336 to ≥ 20.
- **Where:** a scan of the built MODs (a delayed note with an instrument, on a track whose last volume is above 0 and isn't the rest) agreed with the log (14 loud ones in patterns 0–7 in both). Per-song MI160 had 463, MI152 57, other songs 0–3; shared 195 and 41. MI160 reuses its 19 tracks for 2,726 notes (378 steals), and 1,480 of its notes are delayed.
- **Option `halt_before_delayed`** (default on; trialled as modes `per-song-halt`, `shared-halt`): when a delayed note lands on a 2-oscillator track still sounding on the row before (a looped note above volume 0, or a one-shot whose sample hasn't ended), that row gets the rest + `C00`. When that row starts a note there is nothing to halt it with, so the note moves to the nearest row instead (no `EDx`).
- **Result:**
  - the MOD scan finds 0 left in every song, in both sample-set modes;
  - the DOC log of the whole of per-song MI160 has 2 jumps, both on 1-oscillator tracks, which the option doesn't touch (Xylophone, Conga; +6 to +7 dB). The rest would make those tracks 2-oscillator ones;
  - halts and moves per song (per-song): MI160 459 + 5, MI152 57 + 0, MI167 18 + 19, others 0–3;
  - cost: the old note ends up to a row (85 ms) early, at −30 dB or below for the release tails; moved notes shift by 1–2 ticks (MI167's mean timing error 10.3 → 10.9 ms). Notes, drops and steals are unchanged; with the option off the MODs are byte-identical to before it.
- **Listened** (user, 2026-11-11, GSSquared): "sounds really good"; made the default.

**Still open (theory 2):** steals, i.e. a releasing note cut for a new one, are abrupt on the DOC. NTP halts oscillators outright, with no declick ramp, where desktop players ramp over a few milliseconds. MI160 had about 620–780 of them; since 2026-11-08 most fall on a release that has already reached 0 (see "Track allocation", step 4).

## Song ends and loops (2026-11-11)
**In the game.** An `RO` track ends either in `FF` or `00` (`docs/ro-format.md`). ScummVM's `MidiParser_RO` sets `_autoLoop` on `FF`, and `MidiParser` then answers the end of track with `jumpToTick(0)` (`ref/scummvm/audio/midiparser.cpp`, `parseNextEvent`/`onTimer`): the track plays again from its start, at once, with the notes still sounding stopped (`jumpToTick`'s `stopNotes` default), so their releases sound into the next pass. On `00` it stops. The extractor writes `loopStart`/`loopEnd` markers for `FF` tracks (`extract_music._conductor`), and `ntpsong.read_loop` reads them. In MI1, 12 of the 16 songs loop and 4 play once (`docs/games/monkey.md`). Scripts can also restart a sound; that isn't followed here (a byte search of the room scripts for the start-sound opcodes naming 150–168 finds mostly false hits, and decoding v4 scripts is a project of its own).

**Before** every MOD ended with `B00` on the last row of its last *pattern*: every song looped, the play-once ones too, and each pass was padded to a 64-row boundary plus the lead-in row (MI154: 9.1 s of music, 13.7 s a pass).

**Now** (`_Arranger.finish`, `seam`, `fit_pass`):
- **Play-once songs** end on their last row, once the releases and one-shots are done, with `F00` (stop; since 2026-11-12). That row is never a pattern's last: a song that would end there gets one more pattern. MI154 lasts 9.6 s, MI160 94.1 s (was 97.4 s).
  - **The stray note (bug, 2026-11-12).** Until then a play-once song ended with `D00` on its last row, moving past the last order position (or simply ran off its last pattern). NTP then stops in `check_pattern_end_2` (`play_song_once`), but `check_pattern_end` and `handle_pattern_break` reset the row pointer first, and the same tick (`parse_tracks`, after `jsr check_pattern_jump`) goes on to parse row 0 of the last pattern and start its notes, after `stop_playing` has stopped every oscillator and the sound interrupt. Nothing stops them: MI154's last pattern starts with an Elec Organ loop, which droned on after the song (heard by the user); MI152 started a bass note and a conga. `F00` (`setup_setspeed`: `pattern_jump = 6`, `stop_playing`) leaves the row pointer alone, so the row parsed after it is the next row of the same pattern, which is empty.
  - **Desktop players** (libopenmpt) ignore `F00` in a MOD, so a `D00` on that next row ends the song for them one row later (MI154's preview: 9.9 s; without it 13.9 s, to the end of the pattern). NTP has stopped by then; `play` zeroes `pattern_jump` for the next song.
  - **SenseiPlay's "Loop NTP" toggle** no longer repeats a play-once song: `F00` stops whatever the player asked. The game plays these songs once. Test: `test_a_song_that_plays_once_stops_on_its_last_row_with_F00`.
- **Looping songs** repeat by themselves, whatever the player's setting:
  - **Lead-in once.** Row 0 (speed, tempo) is alone in pattern 0, ended at once by `D00`; the song proper starts at pattern 1, and `B01` on the pass's last row jumps back there. NTP's `B` and `D` share one variable (`pattern_jump`), so a single row can't hold both; this layout needs neither in the same row. Cost: one extra pattern.
  - **The pass lasts the game's loop.** The rows follow the song's fitted grid (`detect_grid`), which doesn't divide the loop: rounding left passes 33–59 ms short or long. Fitting the rows to the loop instead cost timing (MI153 mean error 12.1 → 15.7 ms, shared MI164 8.1 → 13.4). So the grid stays, and the pass's last row gets its own tempo (`fit_pass`; tempo 35–166 in MI1), with pass row 1 restoring the start tempo. Every pass is within 2 ms of the game's loop (simulated from the MOD bytes: B/D/F replayed).
  - **Across the seam.** A note the grid would put past the end plays on the last row (`loop_late`: one in MI153). Release cells past the end move to the same place in the next pass (`seam`): onto rows before the track's first note, where nothing of the first pass sounds; from that note on, it takes the track. 1–22 cells per song. The rest that ends a release moves with it, so no loop rings on into the next pass.
- Track allocation, drops and steals are unchanged in both modes; timing error too except MI153 (12.1 → 12.7 ms, the late note).
- **Checked in GSSquared** (SenseiPlay, Loop NTP off): MI154 stops by itself after its 9.6 s; MI158 is still playing after 30 s (its loop is 22.4 s).
- Tests: `test_a_looping_song_repeats_exactly_as_long_as_the_game_loop`, `test_a_song_that_plays_once_ends_after_its_last_row`, `test_releases_that_cross_the_loop_sound_into_the_next_pass`, `test_a_note_the_grid_puts_past_the_loop_end_plays_on_the_last_row`.
- **Loops after an intro** (iMUSE songs, 2026-11-11): the loop starts on the row nearest its start (`loop_rows`). The intro (rows 1 .. start-1) gets patterns of its own from pattern 1, its last one ended by `D00`, and the pass starts on a fresh pattern, which `Bxx` jumps back to. A release crossing the seam moves into the pass only on a track that is silent when the first pass arrives there (else it would change what the intro left sounding); one that can't move ends with the rest on the pass's last row (`loop_halted`). Test: `test_a_loop_after_an_intro_jumps_back_to_a_pattern_start`.

## Songs that change tempo (2026-11-11)
MI1's songs have one tempo; iMUSE songs can change it (MI2: 4 songs, Fate of Atlantis: 17). `read_notes` gives times at the song's first tempo throughout, which is musical time (beats), so the grid detection and the arrangement work as for a one-tempo song, and `read_tempo_map` gives the changes as (time, speed factor). `tempo_commands` then follows a per-row ideal tempo (`_Timing.ideal_at`: the first tempo's times the factor where the row starts) with the same dithering, and a loop's pass is fitted to its real length (`_Timing.real`). Test: `test_a_song_that_changes_tempo_is_arranged_in_beats_and_its_mod_follows_the_tempo` (16 beats at 120 BPM then 16 at 150, every note within 4 ms). Not adjusted: sample envelopes and releases are laid out in beats too, so they run faster or slower by the tempo's factor where it changes.

## Custom timbres and the driver's set-up (iMUSE games, 2026-11-11)
A custom MT-32 timbre (an iMUSE song's Roland upload, `docs/imuse-format.md`) is a sound like a preset: its id (from 128) stands in for a program number throughout (`ntpsong.Note.program`, `sounds.complete`, which names it by the timbre's own name), and Munt renders it by writing the timbre into part 1's temporary area (`munt._note_file`). The game's driver set-up (`game.toml` `[mt32] init`: MI2 maps rhythm keys 24-34) is sent before every render, and `mt32.rhythm_keys` makes those keys sounds. Render and DOC-measure caches name a custom timbre by its content and the set-up by its hash (`munt.sound_tag`, `ntpmod.doc_key`); a preset with no set-up keeps its old name, so MI1's caches and MODs are unchanged. The MT-32's effect presets (programs 118-127) can end before their note-off, and smf2wav then drops the silence after them: `build_melodic` pads such a render to its note-off.

## A song that fails to build (2026-11-12)
A song whose build raises is logged with its traceback and a closing `FAILED <song>: <error>` line, and gets no MOD; the other songs build, and the variant's build succeeds unless every song failed (`ntpmod.main`). Before this, the first failure cancelled the queued songs, which cost a full rebuild per bug found (Fate of Atlantis: 009, then 020). On a disk with two variants, a song that fails in only one of them makes `diskreadme` refuse the disk (its folders must hold the same songs).

## Songs with too many sounds (2026-11-12)
A MOD holds 31 samples, and one of them is the rest; the sounds must also fit DOC RAM at their smallest (`check_fit`). MI1 needs neither rule. MI2's sound 222 plays 17 melodic sounds and 20 drum keys, and sounds that share no sample (`covers`) need one each. So `sample_set` drops the least-played sounds (`drop_least_used`: fewest notes, the later entry first on a tie) until there are at most 30. If the set still doesn't fit DOC RAM, it drops one more each time (222: 8 drum keys of 1-6 notes, which leaves 30 samples and 237/256 pages). The build log lists each dropped sound (`dropped <name> (<n> notes)`). Their notes are counted in the report's dropped notes and go unplayed. This is a stopgap: merging sounds (`covers` in the game's `mt32sounds.toml`) keeps them, but each merge needs listening. Test: `test_too_many_sounds_drop_the_least_played`.
- **Shared sets for iMUSE games.** Across all their songs, MI2 plays 71 melodic sounds and 47 drum keys, and Fate of Atlantis 75 and 32. One shared set of 30 would drop most of them, so the shared variant isn't a fit for these games without many merges.

## Sound merges (trial `no-merges`, 2026-11-12)
**Heard:** MI165's brass is "quite a bit more harsh on the MOD than the wav".

**Cause.** The NTP builds read the game's `mt32sounds.toml`, whose `covers` let several MT-32 programs and rhythm keys share one sample. The 16-slot MIDI Synth bank needs those merges. Each NTP song carries its own samples, so it may not. MI165's Syn Brass4 chords (keys 69-81) played on Trombone 2's sample (`covers = [90, 91, 27]`).

**Measured (Munt renders of each pair at keys the songs play, 0.05-1.5 s; each band's share of the note's energy, the sample that plays it minus the program's own, dB):**

| merge (own <- played by) | songs | difference |
|---|---|---|
| Syn Brass4 <- Trombone 2 | 165 | +5-7 at 2-4 kHz, up to +12 above 4 kHz; level within 1 dB |
| Elec Bass1 <- Acou Bass2 | 165 | -15 to -30 at 1-4 kHz (much duller); level -8 |
| Fretless 2 <- Acou Bass2 | 162 | -8 to -12 at 0.5-2 kHz; level -3 |
| Ice Rain <- Vibe 1 | 162 | a different sound |
| BottleBlow <- Shakuhachi | 160, 162, 163 | the spectrum's shape differs, depending on the key; level +2 |
| Violin 2 <- Str Sect 3 | 161 | +9 near the fundamental; level +3 |
| Trombone 1 <- Trombone 2 | 163, 165, 167, 168 | within 1 dB: a sound merge |

In the song, against the MT-32 recording (`build/monkey/extracted/wav/mt32/165.wav`), the MOD's 1-4 kHz bands were +3.1 to +4.6 dB too strong in the four windows where the chords play, and within 1.3 dB without them. So the sampling and the DOC add no brightness of their own; the substituted sound does.

**Option `merges = false`** (`ntpmod.unmerged`; trial mode `no-merges`, base per-song; the shared set's 31 MOD slots are already full). Each sound keeps only its own program or rhythm key. A melodic program it covered gets a default sound (`sounds.complete`: its preset, at its median key, then the pitch plan). A rhythm key it covered becomes a drum of its own, of the same length, named by its GM name.

**MI1 build (vs `inst-per-song`):**
- Unchanged: MI151, 152, 153, 154, 158.
- New melodic samples: MI160 BottleBlow; MI161 Violin 2; MI162 Fretless 2, BottleBlow, Ice Rain; MI163 Trombone 1, BottleBlow; MI165 Syn Brass4, Elec Bass1, Trombone 1; MI167, MI168 Trombone 1.
- New drums in most other songs (separate toms, Low Bongo, Low Conga, Acoustic Bass Drum; MI162 five toms).
- Raw loops lost to the extra DOC RAM (8192 or 16384 B -> 512 B): MI159 Chorale, MI163 Elec Organ, MI165 Shakuhachi, MI167 French Horn. In MI160 and MI168 the long loop moves to the other Elec Organ sample.
- Drops 1 (unchanged); steals 315 -> 299 in all (MI160 300 -> 284). `.NTP` 1,434 -> 1,447 KB (MI166 +11 KB, MI160 -6 KB).
- MI165 against the MT-32: in the brass windows, 2-4 kHz +3.1-3.9 -> +1.4-2.4 dB; 1-2 kHz mixed (+1.1/+4.6/+3.2 -> +0.7/+2.8/+3.8).

**Listening (user, 2026-11-13): not a win.** Instruments' identity comes out (the synth brass, the violin), but the lost raw loops cost more: "I really miss the detailed organ loop in 160". Some merges are fine by ear (the toms: "doesn't matter much"), others are not (Elec Org 2 + Pipe Org 2: "a train wreck"; Violin 2 vs Str Sect 3: "quite different"). So neither all merges nor none: merges should be priced per song against what their pages buy. That needs a measure that hears loops, which `docsim` doesn't (`docs/similarity-measures.md`, `plans/docsim2.md`). The variant stays as a trial for comparison. Tests: `test_unmerged_sounds_keep_only_their_own_program_or_key`, `test_a_trial_variant_can_have_its_own_sound` (a `[[melodic]]` sound's `modes` may name a build variant).

## Staccato (trials `stacc-per-song` / `rel-per-song`, 2026-11-12; mean release rows the default since)
**Heard:** MI2's 101 lost its extreme staccato, and its drums sounded quieter than in the Munt render.

**Measured.** Every drum note is in the MOD, and a kick against a bass note matches the MT-32 within 0.8 dB. Each drum sample holds 99 % of its MT-32 energy. But per instrument, relative to the drums, the MOD's energy exceeds Munt's: Accordion +8.1 dB, Elec Org 2 +5.0, Acou Bass1 +3.8, Pizzicato +3.3. The drums aren't too quiet; the short notes are held too long. Two causes:
1. **A note lasts at least a row** (`r_off = max(r_off, r + 1)`). 101's grid unit is an 8th at 135.6 BPM (221 ms), so its rows are 110.6 ms, while its organ and accordion notes last 35-50 ms (10th percentile / median). Rows are longer than the 10th-percentile melodic note in 51 of 96 MI2 songs and 9 of 16 MI1 songs (MI152: 118 ms rows, 38 ms notes).
2. **The first release row is at full volume.** A row holds one volume, and the release used its gain at the row's first instant. Elec Org 2 and Accordion fall 20 dB within 10 ms of note-off; averaged (RMS) over a 110 ms row, their release gain is 0.31.

**Options:**
- `row_fit = "short-notes"` (`ntpsong._fit_rows`; off, `"grid"`, by default): `rows_per_unit` doubles while a row is longer than the song's `row_fit_percentile` (10th) melodic note length. Not below `row_fit_min_ms` (30: speed 3 at MOD tempo 250), nor past 120 patterns. A song opts out with its own `row_fit = "grid"`.
- `release_rows = "mean"` (**default since 2026-11-12**; `"start"` before): each release row plays the release's RMS gain over the row. The steps keep the MT-32 release's energy, though not its shape: just after the note-off a row is a little quieter than the MT-32, later a little louder.

**101, energy relative to the drums (MOD minus Munt, dB).** Neither change does much alone; together they come close:

| | now | mean release | 55 ms rows | both |
|---|---|---|---|---|
| Elec Org 2 | +5.0 | +2.9 | +2.9 | +1.0 |
| Accordion | +8.1 | +5.0 | +4.8 | +1.7 |
| Acou Bass1 | +3.8 | +2.6 | +2.9 | +2.3 |
| Pizzicato | +3.3 | +3.0 | +2.3 | +2.4 |
| Swell 1 | -6.7 | -6.8 | -6.6 | -6.6 |

Swell 1 is a separate problem. Its velocities are 5-31, so its MOD volumes are 1-2.

**MI1 builds** (per-song; steals, `.NTP` size):
- `rel-per-song` (mean release rows only): steals fall in three songs (MI160 387 -> 300, MI152 17 -> 12, MI168 1 -> 0); the files are the same size (MI150 2 KB smaller). Releases reach 0 sooner, so tracks free up earlier, and the steals left cut quieter releases.
- `stacc-per-song` (both options): 9 of 16 songs get finer rows (MI153 154 -> 39 ms, MI152 118 -> 59, MI160 85 -> 42). Steals fall further (MI160 -> 220, MI152 -> 1) and the mean timing error drops (MI153 12.7 -> 8.4 ms), but the `.NTP` files grow from 1,436 to 1,688 KB in all (MI153 +67 %, MI160 +55 %, MI152 +38 %).

**Listening (2026-11-12):** `REL.PER.SONG` is "both a fidelity improvement and a stealing improvement"; `STACC.PER.SONG` "sounds a tiny bit better, but it doesn't pay for the inflated file size". So mean release rows became the default for every game and mode, and both trial modes were removed. `row_fit` stays available per song (`[songs.<id>] row_fit = "short-notes"`) for a song whose rows are far longer than its notes (MI2's 101: 110 ms rows, 35 ms notes); no song uses it yet.

Tests: `test_short_notes_halve_the_rows_until_they_fit`, `test_mean_release_rows_play_the_release_averaged_over_the_row`.

### Release slides (trial `slides-per-song`, 2026-11-17)
**Heard (2026-11-17):** MI2 177's ReggaeBass, plucked on the MT-32, sounded held in the MOD. Its rows are 141.5 ms (MOD tempo 54, speed 3), so each release was one flat row at its mean, then near silence. 36 of the 62 MI2 songs in the timing table have rows over 100 ms (up to 215 ms).

**How NTP plays `Axy`** (`vendor/ntp/src/ninjatrackerplus.s`): `setup_volslide` takes y down if x is 0, else x up (y ignored); `handle_volslide` adds it to the track's volume on every tick after the first (`tracker_interrupt`: tick 0 parses the row, the other ticks run `handle_effects`), clamped to 0–64, through `volume_lookup` as `Cxx` is. Every track's cell is parsed on every row (`parse_tracks_loop`), so an empty cell ends the slide: it lasts its own row.

**`release_slides = true`** (`ntpsong.plan_release`, `write_release_slides`): each release row is a `Cxx` (any wanted volume, mapped as usual) or `A0y` (y = 1–15, from the written volume playing), whichever plays nearer the release tick by tick in dB (floor −45 dB). Slides step the *written* volume, so they are planned on the written levels (`docvolume.written_levels`: the measured curve, or linear). Then a row at 0 with the rest, as before. **`tick_max_ms = 25`**: the speed rises until a tick is at most that (177: 6 ticks of 24 ms, was 3 of 47; at most 15 so EDx still fits). Rows and pattern data are unchanged. docrender plays `Axy` as NTP does.

**MI2, all 97 songs** (against `inst-per-song` with `sets_take_zones`): speeds 3 (20 songs) to 9; steals 719 → 693; drops 190 → 197 (177 8 → 12: Vibe 2, Acou Bass2); mean timing error 8.1 → 6.2 ms (finer EDx); MOD data +0.2 %. 177's ReggaeBass solo, level after note-off (median of 70 notes, dB re the note) at 20/50/100 ms: Munt −5.9/−10.6/−16.5; now −8.6/−9.9/−10.4; slides −6.9/−11.9/−29.9. Munt's tail around −20 dB is probably the MT-32's reverb, which the measured release (`rel_g`, from a dry single note's envelope) doesn't carry. **Playback CPU (measured 2026-11-17, GSSquared at 2.8 MHz, MI1 test disk, SenseiPlay).** The player's DOC interrupt handler (`interrupt_handler`, at $02:0796 here: the vector at $E1:002C is `JML $020796`; its `rtl` at $02:07DD) was timed from entry to exit with two exec breakpoints, by the trace's cycle counter, on MI160 (19 tracks, 31 oscillators). Every interrupt there was a tick. `inst-per-song` (speed 3, tempo 88): ticks of 2,416, 2,423, 2,425, 2,751 cycles and row ticks of 5,628, 5,692. `slides-per-song` (speed 4, tempo 119): 2,425, 2,425, 2,540, and a row tick of 6,374. So a tick costs about the same with slides; what grows is the number of ticks a second. Modelled per song from the build logs as tempo × 0.4 ticks/s × (2,420 + 3,300 / speed) cycles × tracks / 19: the player's cycles a second with slides are on average ×1.27 (MI1), ×1.52 (MI2), ×1.42 (Atlantis), at most ×1.93 (MI153), ×2.92 (M2165), ×2.65 (FOA001). **The peak doesn't rise:** the busiest songs already had ticks under 25 ms and are unchanged (MI1 163 about 6.1 % of a 2.8 MHz CPU, MI2 209 7.5 %, Atlantis 110 9.5 %, and as many ticks a second, 54/93/96, as before). Caveats: one song measured; the per-track scaling is assumed linear; the ROM's interrupt dispatch before the handler isn't counted; the trace's cycle counter ran at different rates against wall time in the two runs (54.2k and 49.6k cycles between ticks of 28.4 and 21.0 ms), so the shares are against a nominal 2.8 MHz. **Slow sound-chip cycles:** every access to the Sound GLU ($C03C–$C03F) runs at 1.024 MHz, 2–5 extra fast cycles an 8-bit access (*Apple IIgs Hardware Reference*, ch. 2, "slow I/O", `vendor/docs/es5503/apple/hardware_reference.txt`); whether GSSquared's cycle counter adds them is unverified. A sliding track sets 2 oscillators' volume each tick, about 4–6 GLU accesses, so about 10–30 extra cycles a sliding track a tick: a few per cent on the ~2,420 a tick costs anyway. The same holds for any effect that runs after tick 0 (pitch slides, vibrato, tremolo; arpeggio and retrigger also restart oscillators); effects on tick 0 only cost what a `Cxx` does. So the tick rate, not the slides' chip writes, is the cost that matters. The emulator twice crashed into BRK after resuming from a debugger pause (GSSquared + gs2-mcp v0.1.4), so read measurements in a fresh run.

**Heard (2026-11-17,** DOC renders of 177, 208, 160 against `inst-per-song` and Munt): "I think the slides version sounds great"; the user agrees the too-quiet 100 ms tail is likely reverb. MI1 and Fate of Atlantis built with it next, for listening. **Decision (user, 2026-11-17):** slides stay an option (`release_slides`, `tick_max_ms`; the trial `slides-per-song` stays in MI2 and Fate of Atlantis), but not in MI1: "it doesn't benefit monkey 1 much, and has a cost" (MI1's steals 317 → 358, MI160 302 → 338; its player CPU ×1.27 on average). MI1's trial mode is removed.

Tests: `test_plan_release_slides_down_a_fast_release_within_its_row`, `test_plan_release_plans_on_the_written_curve`, `test_release_slides_write_axy_and_end_on_the_rest`, `test_a_volume_slide_falls_on_each_tick_after_the_first`.

## Pitch bend (trial `bend-per-song`, MI2, 2026-12-13)
**Why:** MI2's MT-32 songs bend notes (docs/imuse-format.md "Pitch bend": 16,193 events, 20 of 97 songs). The extracted MIDI and the Munt references carry them; the MODs played none. 133's Elec Gtr 2 (channel 1, program 62: 26 of its 68 notes, 755 wheel events) swoops by up to 1.6 semitones (wheel −736…+144 at 512 units a semitone).

**`pitch_bend = true`** (`ntpsong.read_bends`, `_Arranger.write_bends`; `bend_min_cents`, default 10): a melodic note that the wheel moves by at least `bend_min_cents` (at its onset or during it) plays the table note *nearest the wheel at its onset* (so the cell's note is up to a semitone or two off its key), then 1xy / 2xy slide rows carry its period along the wheel (the envelope and one-shot length follow the shifted key, and the build log's tuning lines record the table note played). A note the shift would take off the period table isn't bent. Each row from the one after the note-on (two after for a delayed note, whose velocity `Cxx` needs that row) to the one before the envelope's release row (the note-off, or a one-shot's end, where the track is freed) gets, if its cell is free, a slide aimed at the wheel at that row's end: x = round((target period − period reached so far) / (speed − 1)), x periods on each of ticks 1..speed−1 (NTP moves the pointer into `freq_finetune` by x entries a tick, which is ProTracker's: docs/ntp-effects.md note 3). The period reached so far is tracked, so a quantized step (whole periods: about 8 cents at period 214, so up to ±1 period of residual) or a row that had no slide is made up on the next. Periods come from the sample's finetune table, and the tracked period stops at NTP's table ends (27-1814), so the error reported is what plays. At speed 1 nothing is bent (1xy/2xy run on ticks after the first). A looping song's seam drops slides past the pass instead of wrapping them onto its first rows. The slides are written *before* the envelope, which then fits around them (an envelope row a slide takes waits for the next free row); the release is never touched (slides stop before the note-off row).

**Why rows, not ticks:** a cell holds one effect and the slide rate is fixed for the row, so the wheel is followed as a polyline with a knot at each row's end. Offline (133, the wheel's own events against a knot every row_s): row 104 ms mean 5.2 c, p90 17.9 c, max 101 c; half-rows 2.4 / 8.3 / 70 c. The closed-loop version below does better than that open-loop figure because it aims at where the pitch is, not where it was meant to be.

**Measured** (the build's own check: |MOD pitch − wheel| at each bent note's row ends, in cents; no audio yet):
| Song | bent notes | slide rows | pitch error mean / p90 / max | volume steps waiting a row |
|---|---|---|---|---|
| M2133 (rows 104 ms, speed 3) | 26 | 73 | 2.0 / 5.8 / 9.0 | 64 |
| M2153 | 44 | 85 | 2.7 / 7.1 / 11.9 | 34 |
| M2211 (a detune: 0.26 semitone) | 309 | 135 | 4.5 / 8.2 / 13.4 | 130 |
"Volume steps waiting a row" (`bend_displaced`) counts each envelope row whose new volume found a slide in its cell (a step blocked two rows running counts twice). 133's MOD has 37 fewer `Cxx` cells than `inst-per-song` (1,255).
With the slides written *after* the envelope, 133 got 27 slide rows and 51 blocked by a volume (error 16.9 / 75 / 157 c): the sustain rows are mostly occupied by `Cxx`, so slides go first.

**Cost on the IIgs: unmeasured.** The MOD gains 72 slide cells in 133 (no `.NTP` size change: cells aren't compressed, `docs/ntp-effects.md`); each runs `handle_slide_*` on ticks 1..speed−1 of its row for its track, plus the 2-oscillator track's two frequency writes. Not measured as cycles between tracker interrupts. Nobody has listened: previews of 133 as the DOC plays them are in `build/bench/bend5/wav/` (`base133.wav`: `inst-per-song` with the 2026-12-13 promotions, without bends; `bend133.wav`: with them). On the MI2 disk as `BEND.PER.SONG` since 2026-12-13 (in `ntp_variants`, after shot-per-song and vel-per-song were promoted and left the disk).

**Not done:** Fate of Atlantis (no mode there yet), Munt-side checks of the bend scale against the audio, bends on drums (the driver doesn't bend them), bends faster than a row (an MI2 swoop over 40 ms is under half a row), and notes whose wheel is already off-centre but never moves (they take the nearest semitone and a residual of at most 50 cents, which a slide corrects only if it fits a free cell).

Tests: `test_read_bends_is_512_wheel_units_a_semitone`, `test_a_bend_becomes_slide_rows_that_reach_the_wheel`, `test_without_pitch_bend_the_wheel_is_ignored`, `test_a_note_struck_off_pitch_plays_the_nearest_semitone`, `test_a_wheel_that_barely_moves_leaves_the_note_alone`, `test_bends_at_speed_one_write_nothing_and_do_not_fail`, `test_a_bent_note_shorter_than_two_rows_has_no_rows_to_check`, `test_a_one_shots_slides_end_with_its_sample`, `test_a_delayed_notes_velocity_row_stays_free_of_slides`, `test_played_records_the_table_note_the_cell_plays`, `test_a_slide_moves_the_period_no_further_than_ntp_does`, `test_the_loop_seam_drops_a_bends_slides`.

## docsim 2.0 trials (`ds2-loops`, `ds2-pitch`, `ds2-merges`, 2026-11-13)
The measure: `src/migs/docsim2.py`, chosen in a bake-off against listening verdicts
(`docs/similarity-measures.md`); plan `plans/docsim2.md`. Three cumulative per-song trials,
disk folders `DS2.LOOPS`, `DS2.PITCH`, `DS2.MERGES`. First listened to 2026-11-13; revised
the same day (below, "Revision after listening"). The list that follows describes the first
version. **Made the default 2026-11-13:** after the third round the user found everything
"sounds awesome", so `ds2-merges`' settings became `[modes.inst-per-song]` in MI1's `ntp.toml`.
The trial modes and their disk folders were removed, and the disk again holds `INST.PER.SONG`
and `INST.SHARED`. `inst-shared` is unchanged; it keeps the configured merges, since its 31
slots are full.

- **`ds2-loops`** (`loop_budget = "docsim2"`; the option and the usage-per-byte planner were removed 2026-11-18: now the only planner): every raw loop size a steady sound allows is
  built as it would ship (attack, loop, row contour) and scored against Munt (notes held 3 s,
  up to 5 keys weighted by held note-seconds). Loops grow by measured gain per DOC page, not
  by usage per byte (`ntpsamples.plan_loops_valued`), and may jump to any larger size.
  Zones and drums are as in `inst-per-song`.
  - MI160 keeps Elec Organ 64's 16 KB loop.
  - MI163's Elec Organ 71 gets 8 KB back (512 B in `no-merges`: −2.8 → −11.4 dB).
  - Elec Organ 49's 8 KB loop scores worse than 512 B and stays short.
  - Brass loses its raw loops: Trombone in MI150/151/165, 16 KB scored worse than 512 B
    (−18.8 vs −21.0 dB in MI165). Brass has little movement, so a raw loop mostly adds
    crossfade drift.
- **`ds2-pitch`** (+ `pitch_measure = "docsim2"`): the pitch plan, zones and drum sizes are
  priced with docsim2 over the whole held note, on one scale with the loops.
  - `exposure_cap_s = 3`: notes count up to the 3 s the measure hears.
  - `docsim2_mod_weight = 3`: movement counts 3×. All five verdicts hold for 1–6; above 4,
    Syn Brass4 falls below Fretless 2.
  - `drum_value_weight = 0.5`: the starved toms of `no-merges` went unheard in the mix,
    while a smaller melodic loss (Syn Brass4) was heard.
  - A loop may take back drum upgrades worth less per page (none did in the full build).
  - MI153: the pipe organ's low zone is sampled at key 56 instead of 60 (keys 52–65). The
    inharmonic check's worst key, 52, goes from +16.3 to +12.2 dB over Munt.
  - MI160: eight zone splits (0.014–0.072 per page) outbid the organ's 16 KB loops
    (0.01 per page, 62 pages each), so its organ keeps 512 B loops here. **This is the open
    question for listening:** finer zones and better drums (this trial), or the organ's
    movement (`ds2-loops`)?
- **`ds2-merges`** (+ `merges = "priced"`, `merge_max_cost_db = 1.0`): per song, a program or
  rhythm key shares a merged sound's sample only when its notes score at most 1 dB worse
  from it than from their own sample. Both candidates are built at their best: a steady
  sound at its longest raw loop. At 512 B, Violin 2's vibrato was gone from both, and it
  merged with Strings.
  - Own samples:
    - Syn Brass4 (+6.0 dB), Elec Bass1 (+8.8), Violin 2 (+9.0), Ice Rain (+4.6),
      BottleBlow (+6.7 to +8.4);
    - Trombone 1 in MI163/167/168 (+3.3 to +4.4);
    - the low toms (+3.1), Low Bongo (+9.2), Low Agogo (+5.3).
  - Merged: Fretless 2 (−0.7), Trombone 1 in MI165 (−1.3), Low Conga, the upper toms,
    Acoustic Bass Drum.
- **docsim2 for drums**: the whole hit's mean with 25 ms forward masking. This was fitted to
  ISO 532-1 time-varying loudness on four drums, within 0.05. Without it, a 37 ms bongo was
  one frame and scored 0, and tails' 8-bit noise counted 1.5–3× what the standard model says.
- **All 16 songs, all variants** (drops / steals / `.NTP` total / raw loops / inharmonic
  warnings):

  | variant | drops | steals | `.NTP` | raw loops | warnings |
  |---|---|---|---|---|---|
  | `inst-per-song` | 1 | 315 | 1401 KB | 27 | 5 |
  | `ds2-loops` | 1 | 313 | 1371 KB | 24 | 2 |
  | `ds2-pitch` | 1 | 283 | 1361 KB | 23 | 3 |
  | `ds2-merges` | 1 | 272 | 1361 KB | 20 | 2 |

  `inst-per-song`, `inst-shared` and `no-merges` are byte-identical to before (48 MODs).
- **Build check (all variants, log only; `inharmonic_check`, `inharmonic_limit_db = 6`):**
  - What it does: each steady looped sample's lowest and highest played keys go through the
    DOC model. Inharmonic energy more than 6 dB over Munt's is logged as `inharmonic …`.
  - What it flags: on `inst-per-song` it flags exactly MI153's buzz keys (Pipe Organ 60 at
    key 52 +16.3 dB; Pipe Organ Lo 43–51 +6.5 to +8.6).
  - Still open: Pipe Organ Lo 43 stays at 12.5 kHz in every variant. A 512 B E′+ loop needs
    a rate of f0 × 2^n, and the next one (25.1 kHz) is above `pitch_max_rate`.

### Revision after listening (2026-11-13)
**What the user heard in the first version** (all verdicts:
`docs/similarity-measures.md`, "Ground truth"):
- MI165 in `DS2.MERGES` was "dramatically more faithful", and the longer Shakuhachi loops in
  `DS2.LOOPS` were a good trade.
- MI159 in `DS2.LOOPS` kept the organ's tremolo, and `DS2.PITCH` was a further gain.
- MI163 and MI167 sounded about the same in `DS2.PITCH`.
- Losing MI160's 16 KB organ loop in `DS2.PITCH` was bad. The organ is a first impression,
  with little else in the mix, which suggests a principle: a part heard with little else in
  the mix needs its nuance more than its note time suggests.
- MI153 got worse in every trial. Its opening drone (keys 70/74, about 19 beats) lost its
  16 KB loop in `DS2.LOOPS` and sounded "flat, buzzy". (`DS2.PITCH` and `DS2.MERGES` were
  byte-identical for MI153.)

**The causes:**
- **153 (the measure).** docsim2 called the two loops even (−17.4 vs −18.6 dB). The
  512 B loop loses Munt's 2–8 Hz shimmer; the 16 KB loop keeps it but adds a ~1 Hz pulse,
  and the linear per-band `mod` term priced the two alike. A 10 s window didn't change that.
  The fix is the `live` term (`docsim2_live_weight = 0.2`, `docsim2_mod_weight = 1`): all 8
  melodic verdicts now hold (`docs/similarity-measures.md`, "Revision after listening").
- **160 (the budget).** docsim2 did hear the organ's loop (+5.3 dB), but at 0.006 dB per page
  it was below every zone (≥ 0.015). Zones and drums took the pages first, and a loop could
  take back only drums.

**The changes** (all three trials):
- **`alone_weight = 2`.** While k other parts sound, a note's time counts 1 + 2/(1 + k);
  the part's own chord doesn't count (`ntpmod.Alone`). MI160's organ is never strictly
  alone: a bass note is held under its opening 20 s chord, and Panpipes enter at 4 s.
- **`loop_time_after_attack = true`.** A loop is valued only by note time after the attack.
  Staccato is common: 77 of the 356 notes on MI160's Elec Organ 64 end before the loop, as do
  27 of 51 Shakuhachi notes and 24 of 42 Fantasy notes. The build logs it as `loop notes …`.
- **`loop_exposure_cap_s = 20`** (the user's suggestion). Loops count long sustains up to
  20 s, while zones keep the 3 s the measure hears. A pitch error is heard at once, but a
  short loop's sameness grows the longer a note is held. 10 s wasn't enough for MI160, whose
  opening chord is 20.6 s.
- **`loops_take_zones = true`** (`DS2.PITCH`, `DS2.MERGES`). A loop that doesn't fit may
  take back zones bought for less per page, a sound's last zone first and never its own
  sound's, then the set is rebuilt (`ntpmod._zones_for_loop`). It is kept only if the loop
  then fits. In the full build it fired once: MI167's Strings 67 8 KB took back the third
  zones of Trombone, Elec Organ and Acou Bass.
- **Tried and dropped: loop bids in the zone budget.** They were priced on the one-zone sample,
  where MI160's organ allows only 8 KB, so the pages they kept free went to another loop.

**Results** (vs the first version):

| variant | steals | `.NTP` | MI153 drone (Pipe Organ 74) | MI160 Elec Organ 64 |
|---|---|---|---|---|
| `ds2-loops` | 313 (313) | 1383 KB (1370) | 16 KB (was 512 B) | 16 KB (16 KB) |
| `ds2-pitch` | 283 (283) | 1372 KB (1361) | 16 KB (512 B) | 16 KB (512 B) |
| `ds2-merges` | 260 (272) | 1356 KB (1361) | 16 KB (512 B) | 512 B (512 B) |

- MI153 also gets 16 KB on Pipe Organ 81 and 8 KB on 57 in `DS2.PITCH` and `DS2.MERGES`.
- **Still open, in `ds2-merges`:**
  - MI160's organ loop is blocked again, narrowly: 0.0140 per page against 0.015 for the
    cheapest zone. The pages go to the own samples merge pricing grants (BottleBlow, Low
    Bongo), and merge pricing doesn't yet count page cost.
  - MI165's Shakuhachi loses its long loops to Syn Brass4's.
  - Both wait for the user's merges feedback.
- `inst-per-song`, `inst-shared` and `no-merges` are byte-identical (48 MODs).
- The previous disk is kept as `build/monkey/disks/MI.NTP.prev.PO`.

**Second round (same day).** The user asked that own samples pay for their pages, and that
extra zones count for less against detailed loops:
- **`zone_value_weight = 0.5`** (`ds2-pitch`, `ds2-merges`). An extra zone's dB counts at
  half a loop's: the moved zones in MI163/MI167 went unheard, and MI160's organ loop was
  wanted over them.
- **Own samples as take-backs** (with `loops_take_zones`). A blocked loop may also send an own
  sample that merge pricing kept back to its merge, when that sample is worth less per page.
  Its value is the dB its notes gain over the merged sample × its share of the exposure ÷
  its pages. The whole set is then rebuilt from the top (`sample_set(_force=…)`), and the
  rebuild is kept only if the loop then fits. The loop's own sound is never re-merged.
- **Full build.** No take-back of any kind fired: the zone weight alone freed the pages. MI160
  gets Elec Organ 64's 16 KB loop in all three trials. Sounds with fewer samples (one fewer
  zone): Acou Bass in most songs, Marimba, some Panpipes, Elec Organ in MI151/152/159/167.
  Own samples are unchanged from the first version.

| variant | steals | `.NTP` | inharmonic warnings |
|---|---|---|---|
| `ds2-loops` | 313 | 1383 KB | 5 |
| `ds2-pitch` | 316 | 1346 KB | 3 |
| `ds2-merges` | 307 | 1336 KB | 2 |

  MI160 alone has about 300 steals, as in `inst-per-song` (300). The first version's 272 came
  from level changes.

**Third round: drums (same day).** In MI162 the user heard Low Floor Tom and High Floor Tom as
exactly the same, and suspected all the toms are one sound at different pitches. Measured on
Munt (scratch `toms.py`):
- Keys 41/43, 45/47 and 48/50 render bit-identically.
- 41 played +5.5 semitones matches 45 at correlation 0.97, and 45 played +5.9 matches 48 at 0.91.

`merges = "priced"` handles this in three ways now:
- **Identical renders share one sample** at no cost (SHA-1 of the Munt render). That includes
  two keys whose own samples would otherwise both be kept.
- **The same sound at another pitch merges whatever it costs** (`merge_same_sound`, on by
  default; `audio.same_sound`: transposed correlation ≥ 0.9). This takes the user's ear as the
  verdict over the 1 dB price.
- **The shared sample is taken at the key that prices best** over the keys it covers
  (`_best_drum_key`).

Full build:
- **Toms:** all six on one sample, taken at key 43 (was 45): −15.3 to −15.7 dB over their keys
  (MI159/162/164/166).
- **Low Bongo:** Bongo at −7.0 semitones. Sampled at 61, it scores −19.3 to −22.9 dB, as well
  as its own sample did (MI159/160/162/164/166/168).
- **Low Agogo:** Agogo at −5.2 semitones (MI163).
- **Acoustic Bass Drum:** identical to Kick (MI150).
- **Totals:** `ds2-merges` 1320 KB (was 1336), steals 307, 2 inharmonic warnings. The other
  variants are unchanged.

MI165 (no toms) is unchanged. The user preferred keeping its Shakuhachi's long loops, which
lost to Syn Brass4's 8 KB loops. An A/B of the two uses of the same pages: the user narrowly preferred
A (Syn Brass4's loops, as built), "sort of a toss-up". So the measure's ranking stands, with no
extra weight for a lead's held notes.
- A bug found on the way: a zero-length note made another part's count −1, so MI152's and
  MI168's exposures went infinite and they lost every upgrade. It is fixed and has a test.

## Loops that follow movement (trials `vib-per-song`, `move-per-song`, 2026-11-16; the default since)
User report: Fate of Atlantis 48's whistle (Whistle 2) had lost its vibrato. Its three zones had 512 B loops, and one averaged cycle has no vibrato in it.

**Why the planner didn't buy it back.** Two reasons, both measured:
- *The measure couldn't hear it.* docsim2 compares loudness per 0.5-Bark band, and a ±28 cent vibrato barely moves a band's loudness. Trial `vib-per-song` adds a term for it: `docsim2_vib_weight` × |log10| of the two vibrato depths (`docsim2.pitch_vibrato`, cents at 3–9 Hz, with a 12-cent dead zone for the tracker's own noise). At weight 8 the 512 B whistle loop scores +14 dB instead of −6.
- *The loops that keep it were too dear.* A raw loop passed `raw_loop_ok` only if it repeated at most twice a second or was as clean as an averaged loop, and a loop with vibrato in it is never clean. At 21 kHz that left 16384 B (62 pages) per zone, and three zones didn't fit: at any weight up to 32 the planner bought one or two zones' loops and left the others flat, which is worse than either.

**Movement, measured on Munt alone** (`docsim2.movement`). The partial at the note's pitch is followed in 32 ms frames (peak by a parabola through the log spectrum: bins alone are 26 cents apart at middle C, which is where the old tracker's 10 cents of noise came from). That gives a pitch track (cents) and a level track (dB). Each track's strongest line between 0.7 and 12 Hz is *regular* when it holds at least 60 % of the track's motion and has the same rate in both halves of the note. Measured (6 s notes):

| Sound | Movement | Same at every key? |
|---|---|---|
| Whistle 2 (Atlantis) | vibrato 6.16 Hz, ±28 cents, no level change | yes: an LFO |
| Chorale | vibrato 5.66 Hz, ±18 cents | yes |
| Elec Organ | vibrato 3.66 Hz, ±16 cents | yes |
| Sax | vibrato 5.18 Hz, ±11–13 cents | yes |
| Panpipes, Trombone | vibrato 4.75 / 4.36 Hz, ±7 cents: under the threshold | yes |
| Strings, Str Sect 3, French Horn | level swing ±7–8 dB, 1.2–3.8 Hz | no: the rate follows the pitch (detuned partials beating) |
| Pipe Org 2 (MI153), Pipe Org 1 (Atlantis) | level swing ±3–6 dB, 0.7–3.9 Hz | no: follows the pitch |

A sound gets **one verdict** (`docsim2.sound_kind`, from keys 48, 60 and 72): vibrato if it is regular at most keys with a median depth of 10 cents or more, else a level swing likewise at 2 dB, else none. Per key, Sax (11.3, 12.0, 12.6 cents) would have had some zones in and some out. Each zone then uses the rate measured at its own key.

**Loops of whole cycles** (`sync_loops = true`; `ntpsamples._sync_tuning`). A moving sound's raw loops hold a whole number of its movement's cycles, fewest first: rate = loop bytes × movement rate / cycles, inside the usual 9–22 kHz window. One cycle of the whistle's vibrato is 2048 B at 12.6 kHz: 8 pages, not 64.
- The span is *measured* (`sync_span`): of the lengths within 4 % of the cycles' length, the one after which the waveform best matches itself, with its note periods counted on the fundamental's phase. The build's period estimate is read at one instant, and at the top of a 28-cent vibrato it is 1.6 % off the mean: half a period over a 36-period loop, so the crossfade joined two waves in anti-phase (prototype: a 16 dB dip every pass; the old 16384 B whistle loops measured 11–24 dB).
- Gate: the match is at least 0.9, the loop tunes within 3 cents, and the crossfaded loop's level range is within 1 dB of the uncrossfaded span's. These loops skip `raw_loop_ok`: their repeat rate *is* the sound's own.
- A moving sound offers only these sizes. If none passes at a zone (a note too low to follow; a cycle longer than any loop; Pipe Org 2 at key 57, where the waveform comes round only every second beat), that zone keeps the ordinary raw sizes.
- Cost: the rate. One or two whistle cycles in 2048 or 4096 B means 12.6 kHz where the short loop had 21 kHz; the measure prices that with everything else.

**One purchase per sound** (`plan_loops_valued`, `sound`). A moving sound's zones get their loops together or not at all: the first purchase is one loop for every zone (each zone's size of the best value per page; if that set doesn't fit, each zone's smallest size that gains), valued as the zones' summed value over their summed pages. After it each zone grows by itself. A set that doesn't fit may take the pages of one other sound's loops if those are worth less in total (value × pages): by value per page alone, a 92-page organ set lost to a 74-page strings set at 0.0281 against 0.0285 a page, and its pages went to upgrades at 0.006.

**Heard 2026-11-16** (user, the `move-per-song` WAVs of both games): "They all actually sound great!" No song was singled out, so this covers the builds as a whole, not each change below. **Decision (user, same day):** promoted. `inst-per-song` of MI1 and Fate of Atlantis now sets `docsim2_vib_weight = 8.0` and `sync_loops = true`, and the two trial modes are removed. MI2's `inst-per-song` kept the usage-ranked loop planner until 2026-11-17, when the user asked for MI2 to have "the latest and greatest settings from monkey 1": it now has the same docsim 2.0 block as MI1 and Fate of Atlantis (priced loops, zones, drums and merges, `docsim2_vib_weight = 8.0`, `sync_loops = true`). Not yet heard.

**Benchmarks** (the two songs the user named):
- *Atlantis 48:* Whistle 2's three zones all hold their vibrato (4096, 8192 and 2048 B: 54 pages for the three, where one zone's 16384 B cost 62). Pipe Org 1's two upper zones hold a whole beat each (16384 and 8192 B). Str Sect 3 is plain in all three zones: its set (74 pages) and the organ's (92) don't both fit, and the organ's is worth more. Before, one strings zone of three and two organ zones had half-cycle loops.
- *MI153:* Pipe Org 2 turned out to beat regularly too. Zones 74 and 81 get whole-beat loops (16384 and 8192 B) that score −21.0 and −23.7 dB against −17.6 and −17.0 for the 16384 B loops they replace; zone 57 keeps its 16384 B loop. DOC 224 → 192 pages.

**Whole builds** (`move-per-song` against `inst-per-song`, `tools/ntp_loops_diff.py`):
- *MI1:* 14 of 16 songs differ, 11 in their loops. Sounds that had one zone raw and the rest plain now move in every zone: MI162's BottleBlow (three zones, 140 → 238 pages), MI163's BottleBlow and Sax, MI167's Strings (three zones), MI168's French Horn, MI159's and MI160's Elec Organ. Several 16384 B loops became 8192 or 4096 B loops of whole cycles (MI153, MI154, MI161, MI164).
- *Sets that didn't fit, so the sound is plain in every zone:* MI165's Trombone 1 (122 pages), MI167's and MI168's Trombone 1 (44; zone 69 had an 8192 B loop before), MI167's French Horn (74), MI168's Elec Organ (28); Atlantis 48's Str Sect 3 (74), Atlantis 133's Fr Horn 2 (122; zone 70 had 8192 B) and Fantasy (92).
- *Atlantis* (songs 1, 30, 48, 133): 3 of 4 differ. Song 1's Whistle 1 went from two plain zones to one 4096 B zone with its vibrato, and its Str Sect 3 moves in three zones.

### Sets that take back zones (trial `zones-per-song`, 2026-11-17; MI1's and MI2's default since, Fate of Atlantis's since 2026-12-13)
The user, after the sets that didn't fit: "a full movement 2-zone might perceptually beat a no-movement 3-zone." Sets that didn't fit in the docsim2 build: MI1 5 sounds in 3 songs (165, 167, 168: Trombone 1, French Horn); MI2 42 sounds in 32 songs; Fate of Atlantis 98 sounds in 71 of 113 songs (mostly Trombone 1, French Horn 1/2, Str Sect 3, Fantasy, BottleBlow).

**`sets_take_zones = true`** (`ntpmod`, the planner's outer loop). When a movement set is blocked, the cheapest last zones of any sound in the song (lowest value per page as the budget bought them) are taken back one at a time, and the song is re-planned after each, until the zones removed are worth as much as the set. The trade is kept if the set is then bought, is worth more than the zones it cost (both on the planner's scale: dB × share of exposure), and every set bought before is still bought. Without that last rule MI165's Trombone 1 set later displaced Syn Brass4's, and Shakuhachi had given up a zone for nothing (`plan_loops_valued` now drops displaced sets from `sets_bought`).

**MI1** (2 of 16 songs change):
- *MI165:* Trombone 1 moves in two zones (16384 and 8192 B) for its own third zone, Shakuhachi's third, Elec Bass1's second and Syn Brass4's third (0.68 in all, for a set worth 2.07). Syn Brass4 keeps its movement in its two zones (4096, 8192 B).
- *MI168:* Trombone 1 moves in two zones (8192, 4096 B) for Elec Organ 3 → 2, Acou Bass 2 → 1 and French Horn 3 → 2 (0.59, for 0.64). French Horn keeps its movement in its two zones.
- *MI167* is unchanged: the zones French Horn's set would need are worth more than it.

**Heard 2026-11-17** (user, DOC renders on the phone): MI168, "I don't miss the extra zones much at all in 168, but the movement really improves things"; MI165, "the sustained trombone notes in 165 are definitely audibly better too. I didn't notice much quality loss in other instruments." The user's view: movement should be valued higher, and an extra zone is worth more the wider the range of notes it covers (zone gains are already scored over the notes the song plays). MI168 passed by a narrow measured margin (0.64 against 0.59) and was heard as a clear gain, so the measure likely undervalues movement against zones. **Decision (user, same day):** promoted in MI1's `inst-per-song`; MI2 and Fate of Atlantis to follow after their own listening builds.

**MI2** (built after the tuning fix, "Tuning over the played keys"; 6 songs change, the trades from `zones-per-song.log`):
- *M2151:* Elec Org 2 moves for ReggaeBass 2 → 1 zones (0.11, for a set worth 0.70).
- *M2160:* Fantasy moves for Soundtrack 3 → 2 and its own 3 → 2 (0.47, for 2.17).
- *M2174:* Fantasy moves for its own third zone (0.18, for 1.90).
- *M2177:* Elec Org 2 moves for ReggaeBass 2 → 1 (0.12, for 0.45).
- *M2178:* Fr Horn 1 moves for Flute 2 2 → 1, Trombone 1 2 → 1 and its own third zone (0.36, for 0.44).
- *M2208:* Pipe Org 1 moves for Big Drum 2 → 1, Str Sect 3 3 → 1 and Brs Sect 1 2 → 1 (0.92, for 2.36).

**Heard 2026-11-17** (user, DOC renders against Munt on the phone): 151 "indistinguishable"; 160 "the zones version has noticeably better movement, and it really helps this one"; 174 "better again"; 178 "an upgrade"; 208 "marginally better"; 177 not judged on this (other faults, below). M2178 passed by the narrowest measured margin (0.44 against 0.36) and was heard as an upgrade, as MI168 was. **Decision:** promoted in MI2's `inst-per-song` the same day; the trial mode is removed. Fate of Atlantis not yet heard.

Heard in the same renders, not caused by this option (both versions; open):
- *M2160:* the Soundtrack patch's slow release is missing. Cause (measured 2026-11-17, Munt key 60): Soundtrack (preset 36) falls 10 dB in 0.44–1.0 s after note-off and 40 dB in 3.9–5.1 s (hold 0.5 / 2 s), but the build measures and plays only `release_max` = 0.3 s of a release, at which it is still only 2–3.5 dB down, and then cuts to 0. A longer `release_max` (per sound or global) would keep it, at the cost of tracks held longer (more steals). The MOD's pulsing is stronger than Munt's (the user is unsure it is worth chasing).
- *M2177:* the very staccato pluck, "very misrepresented", is the ReggaeBass (the user, from solo clips: "laughable abuse of the bass patch"). One zone against two: "doesn't sound that much worse; both versions sound pretty bad", and Munt's release is "much quicker". Measured on solo renders (the 2-zone MOD, docrender, against Munt): 100 ms after note-off Munt is down 16.5 dB (median of 70 notes), the MOD 9.3 dB. Cause: 177's rows are 141.5 ms (MOD tempo 54, speed 3), about one row per note, so the release is one 141 ms step at C1B (−8.5 dB under the note) and then C07 (−37.6 dB), where Munt falls 0 → −31 dB over 150 ms. That step is the release's RMS mean over the row (−5 dB), as designed ("Staccato"); the release itself is measured right (from a 2 s hold it matches a 0.13 s note within 2 dB over 150 ms, keys 37 and 48). The shape inside a row is what's lost. 36 of the 62 MI2 songs in the timing table have rows over 100 ms (up to 215 ms). Unexplored option: volume slides (`Axy`) on release rows, with a higher speed for ~20–25 ms ticks, which costs no pattern data (unlike `row_fit`).
- *M2177:* Acou Bass2 at keys 63–84 (133 notes, one zone at key 68), first suspected: spectrum within a few dB of Munt; at keys 76–84 1–4 dB below it over the first 100 ms. Not the fault heard.
- *M2208:* "out of place seeming tones under the pipe organs".

## Dry renders (the default since 2026-11-22; trial `dry-per-song` before)
**Promoted 2026-11-22** by the user's decision after hearing the trial on MI153/160/162 (below): `dry_render = true` is in every game's `ntp.toml` `[defaults]` (MI1, MI2, Atlantis), so every variant (`inst-per-song`, `inst-shared`, `shot-per-song`, `slides-per-song`) samples dry, and the trial `dry-per-song` (folder `DRY.PER.SONG`) is gone. MI2 and Atlantis were never built dry before the promotion. The numbers below are the trial's, against the wet `inst-per-song`.

`dry-per-song` is `inst-per-song` with `dry_render = true`: every Munt render of the build (samples, and docsim2's references, which come from the same renders) is the LA32 output without the reverb's wet leak (`munt.render(..., dry=True)`, docs/mt32-rom.md "Dry renders"). The flag is in every cache key (`-dry` in the sample cache names and `ntpmod.doc_key`), so the dry sounds are priced on their own in `build/cache/docsim2.json`. Disk folder `DRY.PER.SONG`. Plan: `plans/midisynth-rom-pcm.md` stage 0b.
- **Built for three songs only** (`just testdisk "160 162 153" "inst-per-song dry-per-song"`, 2 min 50 s; `build/monkey/test/`, `MI.TEST.PO`). The full variant has not been built.
- **What changed** (`inst-per-song` → `dry-per-song`):

  | song | DOC pages | sample bytes | tracks / oscillators | steals | `.NTP` |
  |---|---|---|---|---|---|
  | MI153 | 192 → 228 | 49096 → 58304 | 13/26 → 13/26 | 0 → 0 | 72904 → 82182 B |
  | MI160 | 234 → 232 | 58784 → 58144 | 19/31 → 18/31 | **302 → 20** | 147337 → 142086 B |
  | MI162 | 206 → 224 | 52296 → 56980 | 18/28 → 18/28 | 0 → 0 | 113133 → 117879 B |

  (After the steadiness fix below; before it MI160 read 17/30 tracks/oscillators, 58 steals, 138017 B, and MI162 226 pages, 18/30.) MI160 also drops one Claves hit (no oscillator), where `inst-per-song` drops none.

- **Drums barely change.** NTP already cuts a drum where it falls below the 8-bit floor (`drum_floor_lsb = 1.5`: −38.5 dB re peak), above the leak (−41 to −49 dB), so drum blocks move by ±5% (MI160 Kick 3332 → 3188 B, MI162 Kick 1986 → 2018 B, Rim 962 → 1000 B) and their rates by up to about 6% (Conga 9852 → 10463 Hz, Bongo 9309 → 8779 Hz). The large drum changes of MIDI Synth's banks (docs/mt32-rom.md) don't happen here.
- **MI160's steals fall from 302 to 20,** and it needs 18 tracks instead of 19. Most likely the release envelopes: a released note's row gains follow its render's release, which now ends where the MT-32's does instead of in the leak, so tracks free sooner. Not traced note by note.
- **The Xylophone lost its one-shot to a steadiness bug, now fixed (2026-11-22), not to docsim2.** `is_steady` (`ntpsamples.py`) judges a sound by the trend of its dB level from 0.4 s to just before note-off. The dry Xylophone is digital silence by 0.4 s (wet: a reverb tail falling from −64 to −77 dB re peak), a flat line at the log's floor, so it read *steady*: no one-shot, a 512 B loop at 21146 Hz, and an inharmonic warning of +87 to +95 dB "over Munt" (noise against silence). A sound below the 8-bit floor (1.5 LSB, −38.5 dB re its peak) over the window's last 0.1 s is now decaying whatever the trend. Over every MI1 melodic sound at its key and ±12 (42 cases), wet decisions are unchanged and dry changes only the Xylophone (keys 76, 88); the `inst-per-song` MODs are byte-identical. Dry, the Xylophone is a one-shot again at 9642–9644 Hz (wet 9505–11468 Hz), with no inharmonic warning. Test: `test_a_sound_silent_before_its_sustain_is_not_steady`.
- **docsim2 against dry references: no artefact, measured.** The concern was its segment term, a difference relative to the reference's loudness per segment: against a late segment of digital silence, sound left there would score as a huge error. The three songs were built with every segment term logged (a fresh docsim2 cache, 6812 dry and 7142 wet scorings; the MODs equal the real build's). 306 dry scorings have a late reference (1.5 s on) of exactly zero; in 297 of them the scored sound is silent there too (one-shots end, released loops follow the dry release), and their largest late term is 0.004. No reference is near zero without being zero. So no floor is needed. (In both variants the late term is large, median 1.0 and p90 about 4, so it carries about 60 % of the segment score; that is docsim2's own behaviour, unexamined here.)
- **Other plan changes are the references' own,** not artefacts: Claves starts from −4.5 dB instead of −10.2 (a drum, scored over the whole hit); MI153 adds a raw 8192 B loop on Pipe Organ Lo (zone 45, +36 pages); MI160 splits Elec Organ 59/64 at 8192 B each (was 64 at 16384 B, 75 at 4096 B) and gives BottleBlow a 4096 B raw loop; MI162 takes a third Acou Bass zone. Whether they sound better is for the ear.
- *Cost on the IIgs:* none from the flag itself: sample data only. The plan's choices change the songs' oscillator counts (MI162 28 → 30, MI160 31 → 30) and tracks (MI160 19 → 17), within what `inst-per-song` already uses; unmeasured in GSSquared.
- **Heard 2026-11-22** (GSSquared, `MI.TEST.PO`, after the steadiness fix), user: "I think the dry version is better all around!" Not promoted yet.
- **Listened to:** `DRY.PER.SONG` against `INST.PER.SONG` on `MI.TEST.PO` (`just emu-test`): MI160 throughout (the steals, and the Xylophone from its first entry), MI162 (Xylophone, the drums), MI153 (the organ's low notes and its release into silence at the end).

## Layered sounds (MI1's `inst-per-song` since 2026-11-22; trial `layers-per-song` before)
**Promoted 2026-11-22** after the user heard the trial's MI162 ("Sounds great! Let's accept this trial."): `layers` is in `[modes.inst-per-song]` of MI1's `ntp.toml`, so `shot-per-song` (based on it) layers Ice Rain too, and the trial's mode and disk folder `LAYERS.PER.SONG` are gone. MI2 and Atlantis don't set it: no timbre of theirs has been checked for the pattern. The numbers below are the trial's.

Some MT-32 timbres can't be one NTP sample. Ice Rain (preset 41, MI162) is a decaying SAW/SQU pad (partials 1-2) plus partial 3: ROM PCM wave 106 (the Xylophone's data, looped, 4096 samples) at +31 semitones under a pitch envelope, a "rain" tone gliding 4234 → 2641 Hz over 2 s at key 96. Any loop freezes the glide. A one-shot that holds it costs 54 extra pages (16 KB) or 118 (32 KB), and `shot-per-song`'s planner didn't buy one in MI162 when this was written ("no cheaper upgrades free its pages"; with the layer it does now: an 8 KB pad one-shot, "Long one-shots" below).

`layers = [{ program, partial, bytes }]` (src/migs/ntplayers.py) plays such a timbre as two notes:
- **The pad:** the build's Munt renders the program with that partial muted (`ntplayers.layered_munt`: a timbre standing in for the preset, so `Munt.timbre` now answers for presets too). The pad is sampled, priced and planned by docsim2 as the sound itself, references included.
- **The layer:** the partial's ROM wave, stored whole as one loop starting at 0 (one oscillator: the converter rule), band-limited to `bytes` (1024 here: 4 pages). Each layered note puts a second note on a 1-oscillator track (`Arranger.place_layer`). Its rows take turns at a volume (`Cxx`, the RMS over two rows of the layer as Munt plays that note alone: velocity, held length and release) and a slide (`1xy`/`2xy`, aimed at the period the ROM pitch curve (`mt32tvp.pitch_curve`) wants where the next slide row starts). A cell holds one effect, so the two can't share a row. The note starts on the table note nearest the curve's start, and the first slide row corrects the rest. The layer's pages come out of the planner's budget before it plans.

Modelled offline on MI162's Ice Rain at key 96, held 3 s and scored like the planner (`docsim2.Scorer.note_db`, whose 512 B loop reproduces the log's +2.5 dB):

| | docsim2 | extra DOC pages |
|---|---|---|
| 512 B loop (`inst-per-song`) | +2.5 dB | |
| pad sample alone | +2.1 dB | |
| pad + layer, volume and slide every row (impossible in one cell) | −2.1 dB | +8 (2048 B) |
| pad + layer, alternating rows, 1024 B (built) | −1.8 dB | +4 |
| pad + layer, alternating rows, 512 B | −1.2 dB | +2; can't hold the rain's 4 kHz start, not used |
| 16 KB one-shot | −3.3 dB | +54 |
| 32 KB one-shot | −7.6 dB | +118 |

With Munt's own pad and the DOC's layer the mix scores −11.7 dB, so the pad's loop (it freezes the pair's ±5-cent beating) is what's left. Longer pad loops change nothing (the pad decays, so it gets no raw loop), and longer attacks buy at most 1.2 dB for 4-8 times the pages. Slides cost nothing measurable against an ideal glide (−0.7 dB both, in the first prototype); the period starts at 194 (key 96, 1024 B), where one unit is 9 cents.
- **Built** for MI1 (`config/games/monkey/ntp.toml` `[modes.layers-per-song]`, disk folder `LAYERS.PER.SONG`). Only MI162 plays Ice Rain, so the other 15 MODs are byte-identical to `inst-per-song`. MI162: 14 layered notes placed, none without a track; 20 tracks / 30 oscillators (`inst-per-song` 18/28); DOC 214 pages planned + 4 for the layer (`inst-per-song` 224); no drops or steals; `.NTP` 117879 → 122976 B. The planner gave the pad one zone (key 88, 512 B loop).
- **Previews:** `docrender` now plays `1xy`/`2xy` (period ± xy a tick after the first, clamped to NTP's table, 27-1814), so `wav/` has the glide.
- *Cost on the IIgs:* one more track while a layered note sounds, and a slide on every other row of it (NTP's `handle_slide_*`: a pointer add and a frequency write, on ticks 1-2 at speed 3). Unmeasured in GSSquared.
- **Not done:** the layer's velocity and release come from the render, not modelled separately; songs with a tempo map would place slides by the start tempo's row length (MI162 has none); in a shared set the option does nothing. No other timbre has been checked for the pattern yet (MI2, Atlantis).
- **Heard 2026-11-22** (GSSquared, MI162 in `LAYERS.PER.SONG` against `INST.PER.SONG` and `SHOT.PER.SONG`), user: "Sounds great!" Promoted the same day.

## Long one-shots (MI1's `inst-per-song` since 2026-11-29; trial `shot-per-song` before)
**Promoted 2026-11-29** after the user listened to the trial: "I think this is great. Let's promote it." The `long_shots` options are in `[modes.inst-per-song]` of MI1's `ntp.toml`, and its MODs, `.NTP` files and previews equal the trial's byte for byte. The trial's mode and disk folder `SHOT.PER.SONG` are gone. MI2 and Atlantis don't set it (not tried there). The playback CPU was modelled but not measured before the promotion (below). The numbers below are the trial's, against the old `inst-per-song`.

**MI2: promoted 2026-12-13** into `[modes.inst-per-song]` of MI2's `ntp.toml` by the user's decision ("they've already been accepted during the MI1 work"), without an MI2 listen; the MI2 trial `shot-per-song` (2026-12-11) and its disk folder are gone. **Fate of Atlantis: promoted the same day** (the user: "anything that's been accepted for mi1 can be accepted for the other two"), its trial mode gone, not heard there.

`long_shots = true` (`[modes.shot-per-song]` in MI1's `ntp.toml`, based on `inst-per-song`; added in `e73ad04`): the loop planner may buy a decaying sound a one-shot of 4–32 KB (`long_shot_max_bytes`) in place of its attack + loop. The shot is cut where the sound stays `long_shot_range_db` (50 dB) below its loudest, may go down to `long_shot_min_rate` (6 kHz) where the usual floor is `min_rate`, and is stored flat: its decay is played by `Cxx` rows (`ntpsong.write_envelope`, `shot_env`), so 8-bit steps don't eat the tail. docsim2 prices it with 0.15 s blocks through the decay (`docsim2_fine_weight = 1.0`). A purchase that doesn't fit may displace another (`singles_give_way`).

**What it bought (build of 2026-11-28, against `inst-per-song`; docsim2 dB, lower is closer to Munt):**

| song | sound | loop → shot | docsim2 | rate | DOC pages |
|---|---|---|---|---|---|
| MI150 | Marimba | 512 B → 32 KB | +10.2 → +7.5 | 9.2 → 8.0 kHz | 100 → 218 |
| MI152 | Marimba | 512 B → 8 KB | +10.3 → +8.7 | 12.4 → 6.3 kHz | 216 → 238 |
| MI154 | Marimba | 512 B → 8 KB | +9.6 → +8.7 | 18.5 → 6.3 kHz | 206 → 228 |
| MI158 | Marimba | 512 B → 16 KB | +9.0 → +8.5 | 18.5 → 6.3 kHz | 218 → 240 |
| MI160 | Xylophone | 512 B → 4 KB | +6.6 → +0.2 | 9.6 → 10.5 kHz | 232 → 240 |
| MI162 | Xylophone | 512 B → 4 KB | +2.5 → +0.3 | 9.6 → 10.5 kHz | 214 → 228 |
| MI162 | Ice Rain (the pad; its layer as before) | 512 B → 8 KB | +7.6 → +5.1 | 21.3 → 6.3 kHz | (same song) |
| MI166 | Acou Bass 36 | 512 B → 16 KB | +1.2 → +0.1 | 16.7 → 6.3 kHz | 92 → 222 |
| MI166 | Marimba | 512 B → 16 KB | +8.7 → +3.9 | 11.0 → 6.3 kHz | |
| MI166 | Taiko | 512 B → 8 KB | +24.8 → +10.2 | 16.7 → 6.3 kHz | |

The other 9 songs' MODs are byte for byte `inst-per-song`'s. (MI160's and MI162's Xylophone was already a short one-shot in `inst-per-song`; "loop" there is the planner's 512 B candidate.) What the shots displaced: MI158's Elec Organ 59 loop 16 → 8 KB (−3.3 → −2.9 dB), MI162's BottleBlow 64 loop 8 → 4 KB (−17.7 → −17.4 dB). Notes, steals and timing are unchanged except MI152 (steals 4 → 0) and MI160 (drops 1 → 2).

**The doubt:** most shots sit at 6.3 kHz, the floor the option allows, where the loops played at 11–18.5 kHz. That is a 3.2 kHz band limit on Marimba, bass and Taiko. docsim2 rates the whole decay above the brightness the low rate loses; only listening can say which matters.

**Cost on the IIgs.** The DOC plays a long shot like any sample, so the CPU cost comes from tracks and rows. `Cxx` cells per song: within ±5 % (MI160 8758 → 8970, MI162 2998 → 3143, the rest ±1 %), all on tick 0. Tracks rise where a long shot holds its track longer: MI150 14 → 17, MI166 10 → 12, MI152 17 → 18, the rest unchanged. By the tick model in "Release slides" (cycles ∝ tracks), that's +21 % player cycles in MI150, +20 % in MI166 and +6 % in MI152. Those songs are far from the busiest: MI160 (18 tracks) and MI162 (20) are unchanged, so the peak doesn't rise. Modelled, not measured in GSSquared. `.NTP` sizes rise with the samples (MI150 +118 pages, about 30 KB).

**To listen to** (`SHOT.PER.SONG` against `INST.PER.SONG` on `MI.NTP.PO`, or the `wav/` previews of the two variants):
- MI166: Taiko, Marimba and the bass together, the largest modelled gain;
- MI150: Marimba as a 32 KB shot;
- MI162: Ice Rain's pad (with its layer) and the Xylophone;
- MI152 or MI158: Marimba at 6.3 kHz, where the loop played at 12–18.5 kHz. Listen for a duller tone.

Heard 2026-11-29 (the whole trial, not song by song): "I think this is great."

## Sampled at the median velocity (MI1's `inst-per-song` since 2026-11-29; trial `vel-per-song` before)
**Promoted 2026-11-29** after the user listened to the trial: "it's better! let's promote it". `median_velocity = true` is in `[modes.inst-per-song]` of MI1's `ntp.toml`, and its MODs, `.NTP` files and previews equal the trial's byte for byte. The trial's mode and disk folder `VEL.PER.SONG` are gone. MI2 and Atlantis don't set it (not tried there). The playback CPU wasn't measured (about the same by its cells and tracks, below). The numbers below are the trial's, against the old `inst-per-song`.

**MI2: promoted 2026-12-13** into `[modes.inst-per-song]` of MI2's `ntp.toml` by the user's decision ("they've already been accepted during the MI1 work"), without an MI2 listen; the MI2 trial `vel-per-song` (2026-12-11) and its disk folder are gone. **Fate of Atlantis: promoted the same day** (the user: "anything that's been accepted for mi1 can be accepted for the other two"), its trial mode gone, not heard there.

`median_velocity = true`: each melodic program is rendered at its median note-on velocity in the song (`ntpsamples.median_velocities`), not at 100. That covers its samples, docsim2's references and every other render that names no velocity (`cached_render`, `sample_velocity`). It is MIDI Synth's R4a (`rom_median_velocity`, promoted there the same day; plans/midisynth-rom-all.md R4). Why: MI1 plays mostly at 48–80. On the MT-32 the TVF cutoff, the TVA's times and the partials' balance follow velocity, so a note at 60 is darker and shaped differently from a sample taken at 100.
- **Levels stay true.** A sample's velocity gains (`vel_g`) are measured relative to the velocity it was rendered at (`velocity_response(ref_vel=...)`), so `level` × the gain is still each note's MT-32 peak. The CC7 curve stays measured at 100. Drums and Ice Rain's layer are left as they were: the rhythm part isn't a program, and the layer renders each note at its own velocity already.
- **The cache** (`build/cache/docsim2.json`, `docsim.json`) names such a sound with `@v` and the velocity (`ntpmod.doc_key`).
- **The velocities** (MI1, per program and song, in the build log's `sampled at median velocities` line): 29 to 100, most between 48 and 91.

**Measured** (2026-11-29). The two builds' own docsim2 scores can't be compared: their references differ. The evaluation-only setting `median_velocity = "refs"` keeps the samples at 100 and moves only docsim2's references to the median velocity. Each zone was then scored at the same loop size (the build log's `loop sizes` line) against those same references, the samples at 100 against the samples at the median. Over 458 zone-and-size pairs in 16 songs: median −0.1 dB, 84 more than 1 dB closer to Munt, 11 more than 1 dB further.

| sound | pairs | median change | closer / further by > 1 dB |
|---|---|---|---|
| Trombone | 22 | −4.9 dB | 12 / 0 |
| Syn Brass4 | 8 | −4.1 | 8 / 0 |
| French Horn | 16 | −3.5 | 15 / 0 |
| Panpipes | 27 | −1.5 | 19 / 1 |
| Fantasy | 3 | −1.0 | 1 / 1 |
| Strings | 11 | −0.7 | 4 / 0 |
| Trombone 1 | 8 | −0.7 | 3 / 0 |
| Elec Organ, Pipe Organ, Vibes, Sax, Elec Bass1 | | 0.0 | 0 / 0 |
| Taiko | 5 | +0.2 | 1 / 2 |
| Xylophone | 4 | +0.4 | 0 / 1 |

So it's the brass that changes: a softer note on the MT-32 is a duller, rounder brass than a sample struck at 100 makes it. Those references are at each sound's median velocity, not at each note's own, so the notes far from the median aren't measured.

**Everything else:** notes and drops unchanged. Steals MI152 0 → 5, the rest unchanged. Tracks MI150 17 → 18, MI152 18 → 17. DOC pages over the 16 songs 3680 → 3624. **Cost on the IIgs:** `Cxx` cells within ±8 % per song (MI167 2590 → 2400, MI150 2967 → 3025), all on tick 0, and the same tracks bar one in MI150. So the playback cost is about the same; not measured in GSSquared.

**To listen to** (`VEL.PER.SONG` against `INST.PER.SONG` on `MI.NTP.PO`, or the previews in `build/monkey/ntp/<variant>/wav/`):
- MI150 and MI151 (Trombone);
- MI165 (Syn Brass4, Trombone);
- MI167 and MI168 (French Horn);
- MI151, MI152 or MI160 (Panpipes).

Heard 2026-11-29 (the whole trial, not song by song): "it's better!"

## Build options: tradeoffs (2026-11-08)
What each option buys and costs, as measured. **Playback CPU on the IIgs is one of the costs** (rule since 2026-11-17): an option that adds per-tick work (a higher tick rate, more tracks, effects that run every tick) says what it adds, measured or marked unmeasured, and is measured before promotion. Sizes are totals over all 16 songs. Pattern data is 256 B per track per 64-row pattern, so allocation options change it through the track count; sample options change the sample data. Where a cost hasn't been measured, the entry says so.

**Levels on the real IIgs**
- **`doc_volume = "measured"`** (trial variant `inst-real-gs` = `inst-per-song` + this, 2026-11-15; **the default for every build of every game since 2026-11-16**, the user's decision: `[defaults]` of each game's `ntp.toml`, and `inst-real-gs` is removed. The songs are made for the real machine; an emulator build is a trial mode with `doc_volume = "linear"`, which is still the code's fallback when a config doesn't say). The real DOC's volume isn't linear (docs/es5503.md): measured on the user's IIgs, quiet volumes come out 10–30 dB below linear, and MOD 1–6 (DOC 3–23) are all but silent. Every emulator is linear. This rewrites every volume the MOD writer emits, the samples' default volumes and each `Cxx`, through the measured curve (`config/doc-volume.toml`, written by `just doc-curve` from the recording in `measurements/docsweep/`) (`src/migs/docvolume.py`: the MOD volume whose measured level is nearest to the linear one, roughly m → 7 + m × 57/64; never the curve's non-monotonic foot). Planning (steals, releases, levels) is unchanged. *Gains:* on a real IIgs, quiet parts play at the MT-32's level instead of vanishing (user report: MI160 Panpipes, MI159 Chorale, MI162 melodies "almost inaudible"). *Costs:* in emulators and desktop previews the quiet parts come out too loud (MOD 1 plays as 7, about +17 dB); MOD 1 can only reach −38.9 dB (wanted −36.1); `.NTP` size unchanged. *Not modelled:* the neighbour effect (a loud oscillator in the slot before adds about 5–10 to a quiet one's volume). Heard on the user's real IIgs (reported 2026-11-16, the `inst-real-gs` build): "They sound great".

**Sample sets**
- **`samples = "per-song"` vs `"shared"`.** *Per-song:* each `.NTP` carries only its own sounds, and free DOC RAM grows steady sounds into long raw loops (better sustains; per-song Elec Organ's 8192 B loop holds its rotary wobble). *Shared:* one bank for every song, byte-identical in each file, so a game could keep it resident (only with a custom NTP loader that keeps the instruments in DOC RAM between songs; whether that loading speed is worth building one is open, 2026-11-13); every sound gets a 512 B loop, and four attacks are shortened to fit (below). *Size:* per-song 1101 KB of `.NTP`, shared 1376 KB, because every shared file carries the whole ~54 KB bank; with a resident bank a game loads only header + patterns per song (shared patterns 516 KB). *Polyphony:* about the same (shared drops 2, audible steals 180; per-song 3, 280).
- **`ntp_attack_bytes` (shared: Elec Organ, Sax, Acou Bass, Vibes at 1016 B).** Keeps the 16-page sound-effect reserve in the shared bank (−16 pages), at the least measured cost: log-spectral distance vs Munt over the first 0.6 s changes −0.28…+0.06 dB.
- **`pitch_bend = true`** (trial `bend-per-song`, MI2, 2026-12-13; not heard). *Gains:* bent notes (MI2 133's Elec Gtr 2, 153, 211) follow the MIDI wheel to within about 2-5 cents mean at row ends ("Pitch bend"). *Costs:* a bent note starts on the nearest semitone to the wheel; slide cells (73 in 133) take free effect cells first, so a volume step on a slide's row waits for the next free row (64 such rows in 133); per-tick slide work on those tracks, **unmeasured** on the 65816.
- **`release_rows = "mean"`** (default since 2026-11-12). A release row plays the release's mean gain over the row, so fast releases (Elec Org 2, Accordion: -20 dB in 10 ms) no longer hold full volume for a row. *Gains:* closer balance to the MT-32 (M2101, energy vs the drums: Accordion +8.1 -> +5.0 dB) and fewer steals (MI160 387 -> 300). *Cost:* none in size. Heard as "both a fidelity improvement and a stealing improvement".
- **`row_fit = "short-notes"`** (off; per song if needed). Rows halve until the song's short notes fit. *Gains:* short notes stay short, timing error falls (MI153 12.7 -> 8.4 ms), more steals saved (MI160 -> 220). *Cost:* MI1's `.NTP` +17 % (1,436 -> 1,688 KB; MI153 +67 %). Heard as "a tiny bit better, but it doesn't pay for the inflated file size".
- **`reserve_pages = 16`.** 4 KB of DOC kept for game sound effects; it limits loop growth (per-song) and forces the shortened shared attacks.

**Sounds**
- **`one_shots`** (default on). A decaying sound that fades into 8-bit noise within its attack + loop budget is stored whole: only Xylophone qualifies. *Gains:* exactly in tune (was −1.0 cents), no loop of quantisation noise, 1 oscillator, frees its track when the sample ends (MI162 drops 8 → 0). *Cost:* none measured; shared bank 240 → 238 pages.
- **Loop-only Elec Organ** (trial `per-song-lo` / `shared-lo`; **rejected and removed 2026-11-09**, user: "I don't think they hold up"). *Gains:* 1 oscillator instead of 2: drops 11 → 1, audible steals 262 → 195, and with the track plan and one-shot routing 184 → 39 (shared). *Costs:* the attack is lost. Over the first 100 ms the tone is about 2 dB further from Munt, and the first 0.2–0.3 s is quieter: the 5.4 dB onset peak and the gain-1 handover are gone. **Listening: clearly audible and significantly quieter, much more so in shared.** *Size:* patterns +29…+30 KB (more 1-oscillator tracks), samples −16…−20 KB (no attack headers), `.NTP` +10…+13 KB; DOC −4 pages (shared 237 → 233). The converter rule it relied on (a loop starting at 0 takes 1 oscillator) stays modelled in `ntp_blocks` and track kinds.
- **`sync_loops = true`** (trial `move-per-song` = `vib-per-song` + this, 2026-11-16; in `inst-per-song` of MI1 and Fate of Atlantis since that day, of MI2 since 2026-11-17). Sounds with a periodic vibrato or level swing get raw loops of whole cycles, bought for all their zones together ("Loops that follow movement"). *Gains:* a moving sound keeps its movement in every zone or none (Atlantis 48's whistle: three zones for 54 pages), and the loops come round where the sound does. *Costs:* lower sample rates for short cycles (the whistle at 12.6 kHz, was 21 kHz); a sound whose set doesn't fit goes plain in every zone (Atlantis 48's strings). *Build time:* a 6 s render per zone and three per sound, cached. Sizes and steals: see the section. Heard 2026-11-16: "They all actually sound great!"
- **Tuning over the played keys** (2026-11-17, every build: `pitch_free_cents` 15, `pitch_cents_db` 2, `pitch_max_cents` 25; "Tuning over the played keys"). *Gains:* notes in tune where the period table is coarse (MI2 154's Marimba was 219 cents off, Atlantis 147's Clarinet 1 535). *Costs:* a sound played over a wide range may take another zone or a lower rate (MI2 154's Marimba, Atlantis 147's Clarinet 1: two zones). *Build time:* none measured.
- **`sets_take_zones = true`** (trial `zones-per-song`, 2026-11-17; in MI1's and MI2's `inst-per-song` since that day, Fate of Atlantis's since 2026-12-13 without a listen). A movement set that doesn't fit may take back other zones worth less ("Sets that take back zones"). *Gains:* MI165's and MI168's Trombone 1 move in both their zones; MI2 6 songs (Fantasy in 160 and 174, Pipe Org 1 in 208). *Costs:* 3–4 zones per changed song (MI168: Elec Organ, Acou Bass, French Horn one each). *Build time:* up to 8 re-plans of a song with a blocked set. Heard: the movement "really improves things", the zones not missed.
- **`docsim2_vib_weight`** (trial `vib-per-song`, 8.0, 2026-11-16; in `inst-per-song` of MI1 and Fate of Atlantis since that day, of MI2 since 2026-11-17; the code's default is 0). docsim2 adds a pitch-vibrato term (same section). By itself it moved one whistle zone of three in Atlantis 48; with `sync_loops` it ranks the loops that keep the movement.
- **`loop_budget = "docsim2"`** (trials `ds2-*`, 2026-11-13; removed 2026-11-18: now the only planner, the option is gone and a config setting it to anything else stops the build). Raw loops by measured value per page instead of usage per byte ("docsim 2.0 trials"). *Gains:* loops where the measure hears movement (MI160 organ 16 KB, MI163 Elec Organ 71 8 KB); brass drops raw loops it scores worse with. *Size:* `.NTP` 1401 → 1371 KB. *Polyphony:* steals 315 → 313. *Build time:* each candidate size is built (≈ 0.1 s) and scored (≈ 3 ms per key); cached in `build/cache/docsim2.json`. Heard 2026-11-13: MI159's organ tremolo and MI165's longer Shakuhachi loops good, MI153's drone flat at 512 B. Revised: the `live` term, `alone_weight`, `loop_time_after_attack`, `loop_exposure_cap_s = 20` ("Revision after listening"); 1383 KB, steals 313; MI153's drone keeps 16 KB.
- **`pitch_measure = "docsim2"`** (with `exposure_cap_s = 3`, `docsim2_mod_weight = 3`, `drum_value_weight = 0.5`; trials `ds2-pitch`, `ds2-merges`). Zones, keys, rates and drum sizes priced on docsim2 over the whole note. *Gains:* MI153's low pipe-organ zone moves to key 56 (buzz key 52: +16.3 → +12.2 dB over Munt); steals 313 → 283. *Costs:* MI160's organ loses its 16 KB loops to zone splits and drums. *Size:* 1361 KB. Heard 2026-11-13: losing MI160's organ loop is bad; MI163/MI167 the same as `ds2-loops`; MI159 better. Revised (+ `loops_take_zones`): MI160 keeps its 16 KB loop; 1372 KB, steals 283.
- **`merges = "priced"`** (`merge_max_cost_db = 1.0`; trial `ds2-merges`). Per-song merges by measured cost ("docsim 2.0 trials"). *Gains:* own samples where they differ (Syn Brass4, Elec Bass1, Violin 2, Ice Rain, BottleBlow), merges where they don't (Fretless 2, toms, Low Conga); steals 283 → 272. *Size:* unchanged (1361 KB). Heard 2026-11-13: MI165 "dramatically more faithful". Revised: steals 260, 1356 KB; *Costs:* own samples take pages without paying for them, so MI160's organ loop (just) and MI165's Shakuhachi loops lose out (open).
- **`inharmonic_check`** (default on, log only, 2026-11-13). Flags played keys whose DOC playback has > `inharmonic_limit_db` (6) dB more inharmonic energy than Munt. *Cost:* two notes per steady sample per song; no output change.
- **`merges = false`** (trial `no-merges`, per-song, 2026-11-12). Every MT-32 program and rhythm key gets its own sample instead of sharing one through `mt32sounds.toml`'s `covers` ("Sound merges"). *Gains:* the songs' own timbres (MI165's synth brass: 2-4 kHz excess vs the MT-32 +3.1-3.9 -> +1.4-2.4 dB); steals 315 -> 299. *Costs:* the extra samples take DOC RAM from raw loops (MI159 Chorale, MI163 Elec Organ, MI165 Shakuhachi, MI167 French Horn lose theirs); `.NTP` +13 KB. Not possible in shared (31 slots full). *Listening:* not a win; the lost loops (MI160's organ) cost more than the timbres gained ("Sound merges").
- **`layers`** (MI1's `inst-per-song` since 2026-11-22, after the trial `layers-per-song` was heard: "Sounds great!"; "Layered sounds"). A timbre with a gliding PCM partial plays as a pad sample plus the partial's ROM loop on a second track, slid row by row. *Gains (modelled):* MI162's Ice Rain +2.5 → −1.8 dB (docsim2). *Costs:* 4 DOC pages; one more track while it sounds (MI162 18/28 → 20/30 tracks/oscillators); `.NTP` +5 KB (MI162). *CPU:* a slide on every other row of that track, unmeasured.
- **Song-sized one-shots** (rejected 2026-11-08): +100 KB of samples (+9 %) for no polyphony gain and little audible difference; see `docs/sample-construction.md`.
- **`drum_floor_lsb = 1.5`** (default since 2026-11-08; 0 = the old −46 dB length). Drums end at the 8-bit floor, with junk near the floor after the decay cut too (above). *Gains:* the kick, snare, bongo and mute conga drop to smaller DOC blocks: shared bank 237 → 220 pages (shared-lo 233 → 216); `.NTP` shared 1480 → 1376 KB (−7 %), per-song 1142 → 1101 KB. Per-song free DOC RAM goes to loop growth: MI167, the one song at its page limit, gets its Strings 16384 B raw loop back (was halved to 8192). The shared bank's freed pages are unused so far. A shorter drum also frees its track sooner. *Polyphony:* unchanged (drops and steals identical in all four variants). *Cost:* the last few dB of each tail (below 8-bit resolution); not yet listened to.
- **`tremolo`** (trial `shared-trem`, 2026-11-09; **rejected and removed**: the organ pumped, its wobble being tonal, and no measurement predicts which sounds are safe). Replayed the MT-32's chorus/beating level modulation in the per-row `Cxx` of sounds whose 512 B averaged loop is flat ("Tremolo trial" below). *Gains:* MI159's chords pulse as in Munt instead of holding still. *Size:* `.NTP` unchanged (fixed cells); deflated patterns 92 → 93 KB; DOC unchanged. *Polyphony:* audible steals 181 → 185 (the quietest-release choice moves). Not yet listened to.
- **`halt_before_delayed`** (default on). Halts a 2-oscillator track still sounding on the row before a delayed note (or moves the note onto a row when that row starts one). *Gains:* no tick-0 ghost of a still-sounding note (MI160 on the IIGS: 336 → 2 jumps over the song, the loud ones +24 to +35 dB). *Cost:* the old note ends up to a row early (release tails at −30 dB or below); moved notes shift 1–2 ticks (per-song MI160 5, MI167 19; MI167 mean timing error +0.6 ms). Patterns, samples and sizes otherwise unchanged ("Ghosts on still-sounding tracks").
- **`halt_released_loops`** (default on). Ends each release on a 2-oscillator track with a silent looped rest that replaces the loop. *Gains:* no ghost of the previous note before a delayed note, and delayed notes start their loop at the right volume ("Flicker"). *Cost:* one 512 B rest sample (2 pages) per set; per-song MI167 was at its page limit, so its Strings loop halved (16384 → 8192 B) until the drum trim freed pages.

**Sampling**
- **`median_velocity = true`** (MI1's `inst-per-song` since 2026-11-29, after the trial `vel-per-song` was heard: "it's better!"; "Sampled at the median velocity"). Each melodic sound sampled at its median velocity in the song, levels kept true. *Gains (docsim2 against Munt at the median velocity, same loop size):* Trombone −4.9 dB, Syn Brass4 −4.1, French Horn −3.5, Panpipes −1.5; 84 of 458 zone-and-size pairs over 1 dB closer, 11 over 1 dB further (Taiko, Xylophone slightly). *Costs:* MI152 steals 0 → 5; DOC pages 3680 → 3624 over the 16 songs. *CPU:* `Cxx` cells within ±8 % a song, tracks unchanged but MI150's (17 → 18); not measured. `median_velocity = "refs"` is evaluation only: the samples at 100, docsim2's references at the median.
- **`long_shots = true`** (MI1's `inst-per-song` since 2026-11-29, after the trial `shot-per-song` was heard: "I think this is great"; "Long one-shots"). A decaying sound may be one 4–32 KB one-shot, its decay in `Cxx` rows. *Gains (docsim2):* MI166 Taiko +24.8 → +10.2 dB, Marimba +8.7 → +3.9; Xylophone (MI160, MI162) to within +0.3; Marimba about 1 dB in MI150–158. *Costs:* DOC pages (MI150 100 → 218, MI166 92 → 222, others +8 to +22); most shots at 6.3 kHz (`long_shot_min_rate`), where the loops played at 11–18.5 kHz; MI158's organ and MI162's BottleBlow loops halved. *CPU:* `Cxx` cells within ±5 %; tracks MI150 14 → 17, MI166 10 → 12, MI152 17 → 18, so about +20 % player cycles in those songs, the busiest songs unchanged (modelled, not measured).
- **`dry_render = true`** (every game's default since 2026-11-22, after the trial `dry-per-song` was heard better on MI153/160/162; "Dry renders"; `false` gives the old reverb-leak samples). Samples and docsim2's references from Munt without the reverb's wet leak. *Gains (3 songs):* MI160 steals 302 → 20, tracks 19 → 18. *Costs:* MI153 +36 DOC pages and +13% `.NTP`, MI162 +18 pages, MI160 one Claves hit dropped. docsim2 prices fine against the dry references (measured); the Xylophone's lost one-shot was a steadiness bug, fixed 2026-11-22. *CPU:* none from the flag (sample data only).
- **`pitch_plan`** (default on since 2026-11-09, both modes; `pitch_plan = false` restores the configured keys, e.g. as a trial mode with a `base`). Each sound's sampled key(s), up to `pitch_max_zones` key zones (each needing ≥ `pitch_zone_gain_db`; a lone sample moves only for ≥ `pitch_move_gain_db`) and short-loop rate, from the notes played ("Sampled pitch and rate"). *Gains:* the DOC-vs-Munt measure −21.5 → −26.1 dB per-song, −21.3 → −22.9 shared. Listening: MI152 "way way better"; after the Panpipes and Pipe Organ fixes, "everything else I've listened to sounds good". *Costs:* per-song `.NTP` +168 KB (+14 %); per-song steals 275 → 433 (MI160); extra zones take DOC RAM before loop growth.
- **Hybrid planner** (default since 2026-11-09, both modes: `pitch_zones = "hybrid"`, `drum_fill_block = true`, `sample_budget = "value"`; the old planner is `"weighted"`, false, `"zones"`). Free zone boundaries with every played key counted; drums at the highest rate their block holds; zones and drum blocks bought from one DOC budget by dB × exposure per page down to `upgrade_min_db_per_page` (0.011) ("Hybrid key weights, drums and one value budget"). *Gains:* per-song pitch error better on both measures (coverage −24.3 → −25.2, weighted −26.0 → −26.2); drums −9.6 → −16.5/−21.6 dB (Kick) and similar; shared uses 17 idle pages on drums. Listening: "overall I think it sounds better"; with the 0.011 threshold, MI160's organ "Nailed it!". *Costs:* per-song raw loops fewer and shorter (several steady sounds lose theirs; MI160 Elec Organ kept by the threshold); more samples (+36 KB of `.NTP`).
- **Raw-loop rate** (`raw_loop_tune_cents = 1.0`, `raw_loop_max_rate_drop = 0.1`; all modes). Raw loops take the highest in-tune rate instead of the closest tuning. *Gains:* per-song −20.2 → −21.5 dB (Elec Organ −19.8 → −23.6, Shakuhachi −20.9 → −24.8). *Costs:* per-song `.NTP` 1116 → 1201 KB; steals 284 → 275 (fewer). `raw_loop_tune_cents = 0` restores the closest tuning.

**Envelope**
- **`env_max_rise_db = 1.5`** (default since 2026-11-09; 0 = off). Sustain rows rise at most 1.5 dB a row ("Smoother sustains", step 5). *Gains:* no pumping on beating sounds on the IIGS, where a volume step plays instantly: rises ≥ 2.5 dB MI168 41 → 5, MI167 50 → 4. *Costs:* French Horn and Strings lag their contour on fast rises (mean ≤ 0.65 dB per row); no other part over 0.1 dB. *Size, polyphony:* unchanged (notes, drops, steals identical). Not yet listened to.

**Allocation** (`convert_song`, "Track allocation" below)
- **Quietest-release steals** (always on). *Gains:* MI160 audible steals 612 → 244 (shared), cut volume median 9 → 0, p90 25 → 3. *Costs:* none; same tracks, same size.
- **`steal_protect = 2`.** Steals spare parts with ≤ 2 active notes (bass lines, solos, duets): such cuts in MI160 89 → 0, Acou Bass 47 → 11. *Cost:* chord voices take the cuts, slightly louder (p90 11 → 17, max 23 → 27). Size unchanged. Listening: "a great improvement".
- **`track_plan`** (default on). Per song, the 2-/1-oscillator split and the borrowing order with the least loss, then the fewest tracks. *Gains:* loop-only MI160 steals 195 → 81 (split); pattern data −2.5…−3.5 % everywhere at equal loss (shared 529 → 516 KB, per-song 527 → 516, loop-only 566 → 546; borrowing order). *Cost:* build time; the cap search alone took the 4-mode build from 52 to 58 s, and the borrowing-order search repeats it (not timed separately).
- **`melodic_one_shots = "any"`** (default). One-shots may use 1-oscillator tracks. *Gains:* MI160 shared drops 9 → 0, steals 244 → 167; loop-only 81 → 39. *Costs:* MI160 +1 track (+4.5 KB patterns); its loudest cut 27 → 29. Under first come (without the plan) it was worse: drops 16 → 31–77.
- **`drum_borrow = "last"`.** Drums open a 1-oscillator track while the budget allows, then borrow a free melodic one. Measured before the plan: "first" tied up melodic tracks (MI152 drops 1 → 14). The plan now tries both and keeps "first" where it loses nothing and saves tracks (5–9 songs per variant).

**Velocity of delayed notes**
- **`delay_snap_db = 4.0`** (default since 2026-11-08; remove it to keep every delay). A note needing an `EDx` micro-delay can't carry its velocity `Cxx` in the same cell, so it starts at the sample's default volume until the next row (median 1.6 dB off; shared: 1246 notes > 3 dB, 321 > 6 dB, worst 16.7 dB). When that start would be more than `delay_snap_db` off and the preceding cell can't carry the velocity, the note moves to the nearest row (one tick at speed 3, 18–51 ms) with its velocity in-cell. **Guard:** no move that would put the note on the same tick as another onset of its part, so flams, rolls and grace notes keep their spacing (unguarded, 112 moves collapsed onto a neighbour; guarded: 0 collapsed, 0 reordered). Shared sweep:

  | snap above | notes moved | left > 3 dB | left > 6 dB | mean timing error |
  |---|---|---|---|---|
  | off | 0 | 1246 | 321 | 7.7 ms |
  | 6 dB | 262 (2.2 %) | 985 | 62 | 8.1 ms |
  | **4 dB** | 699 (5.9 %) | 591 | 52 | 8.7 ms |
  | 3 dB | 1255 (10.5 %) | 189 | 52 | 9.6 ms |

  The 52 left above 6 dB are the guarded flams and rolls. Per-song at 4 dB moves only 237 notes (its default volumes are each song's own median, closer to its notes); timing error 7.67 → 8.07 ms. *Size:* unchanged (shared `.NTP` 1480 → 1479 KB). *Polyphony:* unchanged (shared drops 2 → 1, steals 180 → 181). **Listening (user): an improvement**; made the default.
- **`delay_snap_ms = 20`** (default since 2026-11-11; 0 = off; trialled as modes `per-song-snap20`, `per-song-snap30`). Snaps by distance rather than by level: a delayed note whose onset is within this many ms of its nearest row moves onto it with its velocity in-cell, however close the default volume is (`delay_snap_db` still moves the far-off ones at any distance). Same exclusions: a note whose velocity is the default (it gains nothing), one the cell before can carry, and the flam/roll guard. *Why ms:* at speed 3 a delayed note lies ½–1½ ticks from its row, and a tick is 18–51 ms depending on the song's tempo. The default-volume notes of per-song (`v:dflt`, 5,001) lie 15 / 18 / 24 / 34 / 43 ms from their row at the 10 / 25 / 50 / 75 / 90th percentiles; the build log prints this line for every variant. Per-song, all 16 songs:

  | `delay_snap_ms` | moved by it | delayed (`EDx`) | velocity in-cell | default volume | mean timing error | ghost halts | drops / steals |
  |---|---|---|---|---|---|---|---|
  | 0 (default) | 0 | 5,856 | 6,045 | 5,001 | 8.09 ms | 548 | 1 / 398 |
  | 20 | 1,082 | 4,779 | 7,122 | 3,920 | 8.75 ms | 413 | 1 / 408 |
  | 30 | 2,430 | 3,530 | 8,370 | 2,768 | 10.57 ms | 225 | 2 / 309 |

  Of 11,902 notes. Notes within the threshold that stay delayed are guarded flams and rolls or already at the default volume. Most moved by song at 20 ms: MI160 408, MI163 225 (its 55 ms rows: mean timing error 4.6 → 7.1 ms), MI161 85, MI150 93; MI152, MI153 and MI167 (slow, 112–154 ms rows: ticks of 37–51 ms) hardly change. *Gains:* more notes start at their own velocity (`v:dflt` −22 % / −45 %) and fewer need a ghost halt. *Cost:* timing: each moved note shifts by up to the threshold, toward the grid (flattening the MT-32 performance's micro-timing). Patterns and samples unchanged in size. **Listening (user, 2026-11-11, IIGS):** "really good"; 20 ms preferred over 30; made the default.
- **`keep_volume_db`** (trial `per-song-keep3`, 2026-11-11; rejected and removed). A delayed note on a track still holding its sample at a volume within 3 dB of its own left out its instrument, so it played at the track's volume with its `EDx` kept and nothing halted (`ninjatrackerplus.s`: `setup_effect` writes a volume only when the cell names a sample; `check_play_note` plays `curr_sample` with control and frequency writes only). NTP keeps no per-note velocity, only each track's volume register, and most delayed notes find their track halted (the rest) or holding another sound: 412 notes kept at 3 dB (639 at any difference), default-volume starts 3,920 → 3,606, timing error 8.75 → 8.66 ms. Dropped as not worth a fourth placement rule and a melodic cell form not verified in a DOC log.

**Timing grid** (`rows_per_unit`, `speed`, `quantize`; full table in `plans/ntp-quantization.md`)
- **Current 2 rows per unit, speed 3:** 45.7 % of notes start at the default volume for 1–2 ticks (median 1.6 dB off), timing error 7.7 ms, patterns 527 KB (before the plan).
- **Finer rows** cure velocity loss (6 rows/unit: 0 %) but cost 2.8× the pattern data. **Row packing** (1 row/unit, speed 6) halves it (295 KB) at the same velocity and timing, but more than doubles steals. **More ticks per row** (2, 6) halves timing error and loses more velocity (67 %). Quantization is on hold.

**Volume commands and size (measured 2026-11-09, shared, all songs).** NTP patterns are uncompressed fixed 4-byte cells (format above), so the per-row `Cxx` volume envelopes cost nothing in the `.NTP`: the size is set by tracks × patterns alone. Cells: 57 % empty, 28 % volume-only `Cxx`, 10 % note + `Cxx`, 4 % note + `EDx`, 0.5 % `Fxx`. They would cost under compression: patterns 505 KB raw, 92 KB deflated, **45 KB deflated without the volume-only cells**. So the envelopes are about half of any compressed music data, and they keep repeated sections from matching for pattern de-duplication. Their other cost is the single effect column (see "Velocity of delayed notes").

**Current totals:**

| variant | `.NTP` total | patterns | samples + header | largest |
|---|---|---|---|---|
| per-song | 1101 KB | 516 KB | 585 KB | MI160 132 KB |
| shared | 1376 KB | 516 KB | 860 KB | MI160 134 KB |

## Tremolo trial (`shared-trem`, 2026-11-09; rejected and removed)
User report: in Munt's MI159 the main chords have a slight tremolo. **It isn't in the MIDI:** MI159 has one CC7 and one CC10 per channel at the start, and no modulation, aftertouch, pitch bend or SysEx. **It's the patches:** Elec Org 2 (channel 3, the chords) and Chorale (channel 4) pulse by themselves while held.

**Measured (Munt, 8 s holds, 2026-11-09):** the modulation is quasi-periodic beating, not an LFO. Its period changes erratically with key, and the autocorrelation peak is only 0.4–0.7:

| sound | swing p5–p95, 35 ms smoothing | 70 ms | period by key (50…79) |
|---|---|---|---|
| Elec Org 2 | 8.9–10.8 dB | 6.5–10.0 dB | 0.28–1.35 s |
| Chorale | 4.5–5.3 dB | 3.8–5.0 dB | 0.19–1.04 s |

The organ also has sharp 20–40 ms dips (−11 dB) that no row rate can follow. **What we kept, MI159 loops:** per-song raw loops 9.4 dB (organ, 8192 B) and 6.4 dB (Chorale, 16384 B); shared 512 B averaged loops 0.0 dB. That flatness is by design, since a short raw slice of the wobble looped at 15 Hz ("Tremolo from short raw loops").

**Trial (removed):** `tremolo` (sound names, per mode) recorded a trace for each key in the sound's range: dB of the 35 ms-smoothed envelope minus the 0.8 s contour (`tremolo_traces`), per 10 ms, faded in over 0.2–0.5 s. `env_at` multiplies each loop row by the trace of the nearest key, averaged over the row. So every chord voice pulses with its own key's pattern, as on the MT-32, and notes longer than the 8 s trace replay it from 1 s. It applies only to averaged (≤ `loop_bytes`) loops: raw loops already carry the motion. MI159's organ rows went from a held 4 to moving between 2 and 8. Those low volumes step by 1–2.5 dB, so the motion is coarse. The trace overshoots a pure sine's swing by about 1 dB, because the 0.8 s contour isn't a whole number of periods.

**First listening (user, 2026-11-09): little difference in shared MI159.** Why, measured:
- MI159's organ chords (channel 3) are staccato: 144 notes, median 0.21 s, none over 0.5 s. They're over before the trace fades in, and before one wobble period (0.3–1.3 s). Only 44 organ cells changed. In 0.2 s the MT-32 shows at most one of its sharp dips, which rows can't carry.
- Chorale (channel 4: median 1.6 s, p90 3.2 s) does carry it: 554 cells changed, at its gentler 4–5 dB.
- The one long organ note, a 40 s drone (channel 2, key 62), **faded to volume 1 after 2 s in every mode**. That was a bug, below.

**Second listening (user, 2026-11-09):** the per-song organ "sounds really good" with the contour fix. The shared-trem organ has "a slightly off-putting mmmlllleeemmmlleemm sort of quality", worse than the flat shared one; audible in MI160. **Why, measured** (Munt, key 62, 8 s, STFT band levels over 0.8–7.5 s, p5–p95 swing):

| band | Elec Org 2 | Chorale |
|---|---|---|
| overall | 10.1 dB | 5.6 dB |
| 0–500 Hz | 2.5 | 7.0 |
| 500–1000 Hz | 16.6 | 7.5 |
| 1–2 kHz | 11.4 | 10.4 |
| 2–4 kHz | 5.1 | 5.4 |
| 4–8 kHz | 1.6 | 2.2 |

The organ's fundamental hardly moves. Its 2nd–5th harmonics come and go (detuned copies beating), so the wobble is a change of tone, a slow wah, not of loudness. A `Cxx` tremolo on a fixed-tone loop moves the fundamental too, which is a pumping "mlem". Raw loops (per-song) record the tone change itself.

**No general gate, so the trial was removed (2026-11-09).** The aim: decide per sound from a measurement, not from names, since the pipeline should serve other soundtracks too (user). The candidate was a "level share": the energy-weighted fraction of the band-level motion (6 octave bands, 0.8 s contour removed) that the overall level explains. It ranks the sounds the wrong way: Elec Organ 0.77 (rejected by ear) is above Shakuhachi 0.59, Chorale 0.53, Strings 0.51 and Fantasy 0.40. What sounds wrong is the fundamental being dragged along: it's quiet in energy terms but carries the pitch. The underlying limit is general: a `Cxx` tremolo on a fixed-tone loop changes loudness where the instrument changes tone. Only a raw loop carries that motion. Raw loops are already chosen by measurement, with no names: `is_steady`, the `raw_loop_ok` gate and usage-based growth.

**Bug found: steady contours drooped at the sampled note-off (fixed 2026-11-09).** A sound's row contour comes from a 2 s render (`hold_seconds`). Its 0.8 s smoothing window reached past note-off into the release and pulled the last 0.4 s down: at 1.95 s, Elec Organ −14.5 dB, Strings −9.3, Chorale −4.0. Envelopes hold their last value, so **every steady note held past ~1.7 s played 4–14 dB too quiet** from then on, in every mode. The loop-only trial's quietness and MI153's quiet long organ notes may partly be this. **Fix:** `sustain_contour` smooths only the held part, up to onset + hold − 20 ms (smf2wav drops leading silence: `docs/iigs-midisynth.md`). The tremolo traces end there too; reaching 0.5 s into the release had given the drone a +14 dB spike at 7.3 s. **Effect:** the MI159 drone holds 4 (shared) instead of fading to 1. Per-song-and-instrument summed level rises up to +1.2 dB (MI153 Pipe Organ, MI159 Elec Organ/Chorale, MI165 Trombone/Shakuhachi, MI167 Strings); single long notes rise up to 14 dB. Polyphony: audible steals shared 181 → 184, per-song 282 → 284; drops unchanged.

## Sampled pitch and rate (`pitch_plan`, 2026-11-09; default on)
User report: the organ chords in MI152 are "pretty aliased" and dark. Each sound was sampled at one key from `config/games/monkey/mt32sounds.toml` (Elec Organ: 60). Per-song MI152 plays it at keys 37–67 (median 50), and 43 % of its notes lie an octave or more below 60. A sample played n semitones below its key runs at rate × 2^(−n/12): at key 37 the stored 8.3 kHz bandwidth comes out at 2.2 kHz (dark), and the DOC's drop-sample stepping leaves images of the spectrum in the audible band (grit).

**Measure (`docsim.py`).** For a sample of key k at rate r playing key n: the Munt render of k, resampled to r and rounded to 8 bits, is stepped through at the DOC rate (26 320 Hz: NTP enables all 32 oscillators, `$E1 = $3E`), without interpolation. The output is compared with Munt's render of n: time-averaged spectra (0.03–0.6 s), A-weighted to 12 kHz, level-normalised. Harmonics are compared as magnitudes, and the energy between them (images, noise) as a total. The result is a distortion-to-signal ratio in dB. Time averaging keeps modulation out: two renders of a wobbling organ differ in its phase, not in quality (frame-by-frame comparison scored a perfect key-60 sample at −14 dB instead of −25). Results are cached in `build/cache/docsim.json`. Floor (each note sampled at its own key, 16.7 kHz, 8 bits): −24 to −27 dB for the organ.

**A successor measure (2026-11-13, proposed):** `docs/similarity-measures.md` compares this measure with psychoacoustic ones against listening verdicts. This one misses sustain harshness (its 0.6 s window) and prefers short loops to raw ones (it averages the movement away); docsim 2.0 is the proposal (`plans/docsim2.md`).

**Planner (`pitchplan.py`).** The weights are the note-seconds per key over the songs that use the sound: one song for per-song, all songs for shared. Candidates are every key in the played range, at the rates its E′+ 512 B loop allows: whole cycles dividing 512, so the rate is the key's frequency times a power of two, within `min_rate`–`max_rate`. A candidate must also reach its zone's keys within the 72-note period table. For 1 to `pitch_max_zones` zones, the best contiguous split of the played keys and the best candidate per zone are found exactly by dynamic programming. Extra zones go in, largest gain first, while one gains ≥ `pitch_zone_gain_db` (1.0 dB) on its sound's mean and fits the DOC pages and the 31 MOD slots. Loops grow afterwards into what is left. Zones become key splits like `config/games/monkey/ntp.toml`'s (sample names carry the sampled key, e.g. "Elec Organ 49").

**MI152 Elec Organ (per-song notes, measure in dB):**

| sample(s) | 16.7 kHz | 22 kHz | 26.3 kHz |
|---|---|---|---|
| key 60 (configured) | −18.4 | −19.0 | −20.4 |
| key 52 | −21.6 | −22.8 | −23.8 |
| best 1 zone | | −23.5 (key 49) | −24.1 (key 55) |
| best 2 zones | | −25.5 (49 / 61) | −25.7 (43 / 55) |

Per note, key 60 played at keys 38–45 scores −8 to −10 dB in harmonics and −17 to −20 dB between them, against −27 to −29 near 60. A nearer key fixes both.

**Rate above 22 kHz: dropped.** It adds 0.2–0.6 dB once keys are planned (table above), and costs the raw loops: an 8192 B loop at 25 kHz repeats 3 times a second and fails `raw_loop_ok`, so steady sounds lose their wobble. The user: "the only reason I was interested in higher sample rate was for quality". The plan's rate applies to short (512 B) loops only (`rate_window`); raw loops choose their own rate in the config window. Rate does matter for bright sounds: a 16 kHz sample's content at 7 kHz leaves an image at 16 − 7 = 9 kHz (synthetic tone: −17 dB at its own key, −50 dB at 26.3 kHz); the organ has little energy up there.

**Raw-loop rate (`raw_loop_tune_cents`, `raw_loop_max_rate_drop`; all modes, 2026-11-09).** A raw loop holds any whole number of cycles, so `best_tuning` found a near-exact tuning somewhere in 9–22 kHz and took the first: per-song Elec Organ played at **9165 Hz** in every song (8192 B, 0.89 s), Panpipes at 14 903 Hz, Shakuhachi 11 154, Chorale 10 981. The attack is stored at the loop's rate, so this costs the whole note. Measured on Panpipes (key 72, keys 74–81, `sus.py`: the built sample through the DOC, early = 0.03–0.6 s, sustain = 0.6–1.8 s): 512 B at 16.8 kHz −26.6 / −26.4 dB; 16384 B at 14.9 kHz −24.8 / −25.5; the same loop at 20.6 kHz −27.6 / −28.8. Rule now (`_raw_tuning`): the **highest rate tuned within 1 cent**; if the loop isn't clean there (`raw_loop_ok`), the highest so tuned at which it repeats at most `raw_loop_slow_hz`; and never more than 10 % below the short loop's rate. Without that floor the slow-repeat fallback put Sax (MI163) at 8192 B / 16.3 kHz: −20.3 dB early against the short loop's −21.7 at 18.9 kHz. Elec Organ's 8192 B wobble loop now plays at 15.7 kHz (−6 %), its 16384 B at 21.4 kHz. The measure prefers the short loop to most raw loops (Elec Organ key 60: 512 B −22.7 dB, 16384 B −20.6): it averages over time, so it can't hear the wobble they exist for. It therefore sets their rate, not whether they are used.

**Raw loops join their attack in phase (all modes, 2026-11-09).** A loop starts at a rising zero crossing; the attack ends wherever `attack_bytes / rate` falls in the cycle. Raw loops picked the crossing best correlated with the attack's tail, but when the tail ends half a cycle off, every crossing is anti-phase: Panpipes 16384 B at 21 770 Hz scored −0.97 at best, and the crossfade dipped 13.6 dB for a few milliseconds on every note (Trombone 16384 B: 6.5 dB; Elec Organ 8192 B: 3.0). Which songs it hit depended on the rate, so changing the rate moved the dip around: this was the "transition from attack to sustain slightly misaligned". Raw loops now use E′+'s `join_aligned`: the attack's source start moves up to one period earlier (pre-onset silence) so that it ends in phase. Join dips are now 0.6–2.3 dB (one-cycle windows; the sound's own movement). Test: `test_raw_loop_joins_its_attack_in_phase` (the old join failed it with 2.7–5.1 dB dips).

**Key moves need a gain (`pitch_move_gain_db = 0.5`).** User report (MI154): Panpipes "rougher … a long loop that it doesn't really benefit from, and the transition from attack to sustain slightly misaligned". The plan had moved it from key 72 to 74 for 0.0 dB. The measure covers the first 0.6 s, not the loop that a new key and rate get: at key 74 its raw loop shrank 16384 → 8192 B at 11.6 kHz with a 2.8 dB level pump at 1.4 Hz (0.6 dB at key 72), and the attack's last 256 bytes sat 0.7 dB below the loop (0.1 at key 72). A single sample now leaves its configured key only for ≥ 0.5 dB.

**One-shots stay one-shots.** The measure can't see polyphony. Xylophone is a one-shot at key 76 (one oscillator per note); the plan first moved it to key 63 at 19.9 kHz, where its decay no longer fits the 2 KB block, so it looped, and MI160 dropped 13 notes (was 1) with 413 steals (was 261). Now a sound that is a one-shot at its configured key may only take keys where it still is one, at the one-shot's rate (`ntp_shot_rate` → `one_shot_tuning`).

**Results (measure, note-seconds weighted, dB; main before this work → now):**

| sound | per-song | per-song-pitch | shared-pitch |
|---|---|---|---|
| Elec Organ | −19.8 → −23.6 | −27.5 | −25.0 |
| French Horn | −17.3 → −18.0 | −24.7 | −18.6 |
| Pipe Organ (all three) | −12.7 | −27.2 | −20.5 |
| Shakuhachi | −20.9 → −24.8 | −28.2 | −23.8 |
| Chorale | −19.9 → −21.8 | −26.4 | |
| Panpipes | −21.6 → −23.0 | −26.1 | |
| **all** | **−20.2 → −21.5** | **−26.1** | **−22.9** (shared −21.3) |

Main per-song gains come from the raw-loop rate alone; shared and shared-pitch have no raw loops and don't change with it. Shared has no free MOD slot (31 samples), so it only moves keys; per-song adds zones (MI160: 21 samples, 3 for Acou Bass). *Size (`.NTP` total):* per-song 1116 → 1201 KB (raw loops at higher rates are longer), per-song-pitch 1369 KB, shared 1376 KB, shared-pitch 1370 KB. *Polyphony (drops / steals):* per-song 3 / 284 → 3 / 275; shared 1 / 184; per-song-pitch 1 / 433 (MI160 415); shared-pitch 1 / 105. *Build time:* the first run measures every candidate (≈ 7 ms a note); later runs read the cache. Listening (per-song-pitch): MI152 "sounds way way better"; with the Panpipes (MI154) and Pipe Organ (MI153) fixes, "everything else I've listened to sounds good". It was then made the default for both modes; the trial modes `per-song-pitch` / `shared-pitch` (the names used in the measurements above) became `per-song` / `shared`.

**A planned rate with no tuning (2026-11-12).** The plan picks a short loop's rate for the sampled key's nominal pitch, and the build tunes within +-3 % of it (`rate_window`). E′+ loops need a whole number of periods dividing the loop. A sound that measures well off its key's pitch can leave none: Fate of Atlantis's Triangle (program 121) is 361 Hz at key 65, 58 cents sharp, which gives 16.07-17.07 periods in 512 B. The build then tunes it in the config's whole window (`_tune_loop`), as for an unplanned sound, rather than failing. Test: `test_a_planned_rate_with_no_whole_cycle_tuning_falls_back_to_the_config_window`.

### Tuning over the played keys (2026-11-17; every build)
User report (MI2 177, DOC renders): "The pitches on M2177 are wildly off … very evident in the first 7 seconds … both MOD renders have it. The Munt render does not." Measured per note, ReggaeBass played 25–35 cents flat through the opening; the organ beside it was within a few cents.

**The table is uneven at the top.** NTP plays every note from its whole-number period: the DOC frequency is computed from the period (`make_tables.php`: `round(32 * (7093789.2 / (period * 2)) / 1645)`), so a note plays exactly as coarsely as its period is rounded. Against equal temperament the 16 finetune tables are within 5 cents per step for periods over ~200, and up to 30–52 cents off in their top two octaves (periods 28–110). Our own tests: `tests/test_tuning.py`.

**Three faults, each measured:**
- *The planner's fallback ignored the table's reach.* When a key move wasn't worth `pitch_move_gain_db`, the planner kept the configured key at its highest loop rate without the reach test the candidates have. MI2 177's ReggaeBass kept key 38 at 18 795 Hz for keys 29–72; there key 72 needs period 26.6, past the table's 27. The build then had to put the base note one lower and took the closest tuning there: −30 cents, for every note. Now the fallback uses only rates that reach every played key.
- *`best_tuning` made the base note exact, not the notes played.* A base note in the coarse part of the table put every other note off by its rounding error. It now picks the tuning with the least RMS error over all the keys the sample plays (`range_offsets`: a note's error is the base's plus a fixed table offset, so this costs two sums per candidate). One-shots, whose rate is free, are centred on their keys the same way. `raw_loop_tune_cents` and `sync_loop_tune_cents` are now measured from the best the table allows over those keys, not from exact.
- *The planner didn't price notes it couldn't play in tune.* A sample played far above its key needs small periods. Each cent past `pitch_free_cents` (15) now adds `pitch_cents_db` (2 dB) to that key's error, and a key more than `pitch_max_cents` (25) off adds 100 dB, short notes included, so such a sound gets another zone or a better key. At 5 cents free the penalty reshuffled zones in all 16 MI1 songs over errors near the limit of hearing; at 15 MI1's loops hardly move.
- *The planner priced a tuning the build doesn't use* (found by the meter in the full MI2 build, 2026-11-17: 28 notes over 20 cents in four songs, two sounds past the 25-cent limit). The planner tuned each candidate at its own key alone and from the key's nominal pitch; the build tunes over every key the zone plays, from the pitch it measures on the render. MI2 222's ReggaeBass (keys 26–67 from key 34) measures 12 cents flat, which moved its rate 14 917 → 14 814 Hz, and the RMS fit over 26–67 chose another finetune: the plan saw its top keys at most 21 cents off, the build played keys 66–67 at 29–33. Now the tuning penalty is a cost of the whole zone (`pitchplan.plan`'s `span_cost`): the planner tunes each candidate over the zone's keys as the build does, from the measured pitch (`audio.refine_period`, as `build_melodic`), within 3 % of its rate, and prices each played key's cents from that. It is asked best-first, only of candidates that could still win (penalties are never negative, so the plan is still the cheapest); `range_offsets` is kept by key range relative to the base key, so a tuning costs 0.1 ms. Not modelled: raw and sync loops (their own lengths and windows), one-shots' centred rate (`one_shot_tuning`: priced as a loop's), and `loop_notes` (a sub-octave cycle). The meter checks what is built.

**The build reports it** (`ntpmod.tuning_report`): a `tuning` line per song with the notes more than 10 and 20 cents off and the sounds that have them, computed from each sample's rate, finetune and base note as NTP will play them (`note_cents`). Meters that guessed each loop's cycle from the MOD were wrong by tens of cents for loops whose strongest partial isn't the fundamental; this one isn't a guess.

**Notes more than 20 cents off** (the old code with only the meter added reproduces the shipped Atlantis MODs byte for byte):

| song | before | after | worst before → after |
|---|---|---|---|
| MI1, all 16 songs | 28 | 0 | Marimba 27–28 cents (MI150, MI152), Acou Bass 23, Vibes 23 → BottleBlow 19 |
| MI2 154 | 633 of 2214 | 1 | Marimba **219** cents → 18 (two zones, 48 and 76) |
| MI2 177 | 23 of 794 | 0 | ReggaeBass 22 → 13 (key 48) |
| Atlantis 147 | 325 of 1345 | 0 | Clarinet 1 **535** cents (keys 45–101 from key 63) → 12 (two zones, 56 and 85); Str Sect 3 41 → 17 |
| Atlantis 1 | 229 of 1439 | 107 | Triangle 48 → 48: not fixed |
| MI2, all 97 songs, zone-aware pricing | 28 | 1 | ReggaeBass 33 (M2222), Acou Bass2 29 (M2115), Pizzicato 21 (M2212) → Shakuhachi 21 (M2154); over 10 cents 557 → 364; build time 396 → 380 s |

MI1's notes more than 10 cents off: 341 → 85. *Open:* Atlantis 1's Triangle (keys 26–83 from keys 27 and 38) scores −90 to −100 dB in the pitch measure, so that measure isn't comparing it; possibly the MT-32's Triangle doesn't follow the key, which would make any transposition wrong. *Not yet measured:* the rest of MI2 and Fate of Atlantis (a log check of their shipped plans found mistuned loop zones in MI2 154, 177 and Atlantis 1, 147; one-shots weren't covered by it). *Heard* (2026-11-17, DOC renders): MI2 177 before the fix, ReggaeBass 25–35 cents flat through the opening, "wildly off … very evident in the first 7 seconds"; MI1 152, 150, 151 and 161 before and after (Marimba 27–28 cents on 6–16 high notes → at most 13; Elec Organ 58 notes about 13 cents → none over 10): "almost imperceptible". A whole bass line far off is plain; a few notes near the limit, or many at 10–15 cents, in a full mix are not.

### The ROM's pitch per key (a check, 2026-11-29; no build change)
NTP transposes a zone's sample in equal-tempered semitones (period table plus the sample's finetune). The MT-32 doesn't quite: the LA32 truncates a PCM partial's step to 8 fraction bits, so its pitch per key wanders off equal temperament, flat at the slow steps (docs/mt32-rom.md; MIDI Synth's R0 check, docs/iigs-midisynth.md "ROM checks"). `tools/ntp_rom_pitch.py` compares each PCM partial's LA32 pitch at every played key with an equal-tempered transposition from the nearest zone's sampled key. Zones are taken from the MOD's sample names, and only partials that track the key a semitone a step are counted (wave 54's breaths and Ice Rain's glide are left out). Over MI1's `inst-per-song` (cents, weighted by notes): 8082 notes of PCM partials, 1881 more than 5 c off, 511 more than 10 c. The period table's own error comes on top (the build's "tuning" line).

| sound | partial | zones | notes | median | p90 | worst |
|---|---|---|---|---|---|---|
| Xylophone | p1, PCM 34 | 1 | 494 | 8.4 | 15.4 | +28.4 (key 62, MI160) |
| Trombone 2 | p1, PCM 23 | 3 | 243 | 1.9 | 15.6 | −21.5 (key 58, MI150) |
| Fretless 2 | p1, PCM 36 | 3 | 106 | 1.9 | 13.2 | −19.4 (key 32, MI162) |
| Pipe Org 2 | p2, PCM 50 | 1 | 195 | 5.3 | 12.9 | +26.9 (key 36, MI153) |
| Marimba | p3, PCM 51 | 1–2 | 1349 | 3.9 | 10.9 | +38.9 (key 36, MI150) |
| Marimba | p1, PCM 32 | 1–2 | 1349 | 4.4 | 9.0 | +16.7 (key 38, MI150) |
| Elec Org 2 | p1, PCM 22 | 2–3 | 2623 | 0.6 | 3.9 | +19.4 (key 38, MI152) |

Zones already halve most of MIDI Synth's errors, because a zone is sampled nearer the keys it plays (Trombone 2's median falls from 7.8 c in MIDI Synth's one slot to 1.9 c). What's left is in sounds with one zone. The Xylophone is all PCM, so the whole note is off: half its notes are more than 8 c off the MT-32. NTP can't retune a single note cheaply: `E5x` sets the finetune of the whole instrument, and a slide costs a track's ticks. The ways in are the planner's own: count the ROM's pitch in `pitch_plan`'s zone and tuning choice, or offer the Xylophone and Pipe Org 2 a second zone. Not tried; not heard as out of tune.

### Even zones (trial `per-song-even` / `shared-even`, 2026-11-09; replaced by the hybrid trial and removed)
**User report:** the sampled keys for the pipe organ are "not super evenly distributed".
- Per-song MI153 Pipe Organ had 52–75 → key 74, 76–83 → 76, 84–91 → 88: key 52 played from a sample 22 semitones above it, while two samples sat 2 semitones apart.
- Across the 42 multi-zone per-song sounds: MI162 Shakuhachi had samples at 63 and 64; MI163 Acou Bass played 41–54 from key 40; MI160 Panpipes had zones 38–45 and 66–84.
- **Cause:** `pitchplan.plan` minimises the *note-seconds-weighted* error, so samples gather where notes are held longest.

**Trial rule (`pitchplan.even_plans`):**
- zones of equal width across the sound's played range (per song, or every song's union for shared);
- each zone takes the key and rate with the lowest docsim error averaged over **every key in the zone, played or not**;
- the zone count and `pitch_move_gain_db` use the same equal-weight mean;
- shared still has one sample per sound (no free MOD slot), with its key now chosen for the whole range.

**Up or down?**
- **Practitioner advice:** small shifts, root mid-zone ([Sound On Sound](https://www.soundonsound.com/sound-advice/q-how-can-get-my-multisampled-synths-sound-more-even), [Polyphone forum](https://www.polyphone.io/en/forum/help/283-advice-on-how-to-lay-out-key-ranges-to-samples)). It disagrees on direction ([Elektronauts](https://www.elektronauts.com/t/making-sample-banks-of-your-analog-synths/149168?page=2): lower usually works better); no controlled study was found.
- **On the DOC the measure is asymmetric the other way.** Mean extra error vs the sampled key, from `build/cache/docsim.json` (averaged over whatever key/rate pairs were measured, so indicative):

  | Sound | 6 semitones down | 6 up | 12 down | 12 up |
  |---|---|---|---|---|
  | Elec Organ | +7.1 | +0.7 | +12.3 | +3.1 |
  | Strings | +8.0 | −0.4 | +12.2 | +3.0 |
  | Panpipes | +5.1 | +0.6 | +9.4 | +3.8 |
  | Trombone | +8.1 | +2.5 | +12.9 | +6.9 |
  | Pipe Org 2 | +9.8 | +8.1 | +15.1 | +15.4 |

- **Why:** a sample played below its key loses bandwidth with it, and drop-sample stepping leaves images. The planner doesn't snap to the nearest sample; the measure places each key in its zone.

**Results** (both planners scored on the same two measures, dB, lower is better):

| | Coverage (every key once) | Note-time weighted |
|---|---|---|
| per-song → per-song-even, 62 sounds | −24.28 → −25.00 | −26.00 → −25.28 |
| shared → shared-even, 16 sounds | −20.43 → −20.71 | −23.65 → −22.95 |

- **Zones changed:** 48 of 62 per-song sounds and 8 of 16 shared ones.
- **Biggest coverage gains:**
  - MI167 Elec Organ 46–72:64 → 46–59:49 | 60–72:64 (−21.5 → −26.8);
  - MI168 Elec Organ (−22.0 → −26.4);
  - MI163 Acou Bass (−16.7 → −20.6, three zones);
  - MI160 Panpipes (−18.3 → −21.6);
  - MI153 Pipe Organ 52–65:60 | 66–78:73 | 79–91:86 (−21.6 → −24.1; held notes −26.1 → −23.8).
- **Biggest held-note losses:**
  - MI162 Shakuhachi (−29.7 → −24.7);
  - MI153 Pipe Organ Lo (−28.8 → −25.0);
  - MI151 Panpipes (−26.0 → −22.9);
  - shared Strings 70 → 64 (−28.0 → −24.3, coverage unchanged).
- **Side effect:** unplayed keys count. MI153 Pipe Organ Lo2 gets three samples for keys 36–38, one of them for key 37, which the song never plays.
- **Cost:**
  - per-song samples 118 → 126, DOC pages +98 in total; no raw loop lost;
  - steals per-song MI152 11 → 24, MI160 414 → 263 (+1 drop), MI151 3 → 1;
  - shared MI160 92 → 131, MI151 0 → 2.
- `per-song` / `shared` stay byte-identical (the default is `pitch_zones = "weighted"`).
- **Side fix:** `_raw_tuning` treats a raw-loop size with no whole number of periods in its rate window as no fit. Even zones sampled Pipe Organ Lo2 at 37, a 34.4 Hz two-period cycle, and `best_tuning` raised.
- Not listened to: replaced by the hybrid trial below. Equal widths were too rigid. Against the weighted plan, 13 per-song sounds were better on both measures, 15 worse on both, and 17 traded one for the other; where played keys cluster or leave gaps, a fixed cut splits a cluster or spends a zone on a gap.

### Hybrid key weights, drums and one value budget (trial `per-song-hybrid` / `shared-hybrid`, 2026-11-09; default since 2026-11-09)
**Pitch plan (`pitch_zones = "hybrid"`, `ntpmod.key_weights`).**
- The weighted plan's free zone boundaries (`pitchplan.plan`) are kept. Each played key weighs `pitch_key_share` (0.5) of an equal share per played key plus the rest by note seconds.
- Every played key pulls on the zones, long notes pull harder, and unplayed keys never count.
- MI153 Pipe Organ: 52–75: 74 | 76–83: 76 | 84–91: 88 → 52–67: 60 | 69–80: 74 | 81–91: 88. Pipe Organ Lo2: 36 | 38 (no sample for the unplayed 37).

**Drums were "pretty crunchy" (user, 2026-11-09).**
- **The rate rule:** `drum_rate` follows where 95 % of the energy lies, and for drums that is mostly bass. Seven of the 14 drums were stored at 5872 Hz:
  - Kick, Tom, Claves, Bongo, Mute Conga, Conga and Timbale;
  - their Nyquist is 2.9 kHz, so Kick's click (99 % of its energy lies below 3.1 kHz) and Timbale's ring (below 5.1 kHz) were cut;
  - drop-sample playback at 26.3 kHz leaves images around 5.9 and 11.7 kHz.
- **Half-empty blocks:** several drums left half their block unused (Kick 788 B of a 1 KB block). Cabasa and Quijada were held down by their configured bytes.
- **Measure:** `docsim.drum_error_db`, the A-weighted distortion of the DOC playing the stored drum (8-bit, drop-sample, at its offset for each covered key) against Munt, over 39 ms frames across the hit, level-free.
- **Error by rate, dB / DOC pages, to the 8-bit floor:**

  | Drum | 5.9 kHz | 11 kHz | 14 kHz | 26.3 kHz |
  |---|---|---|---|---|
  | Kick | −9.6 / 4 | −15.5 / 8 | −16.6 / 8 | −23.2 / 16 |
  | Snare | −3.8 / 4 | −13.1 / 8 | −13.4 / 8 | −21.4 / 16 |
  | Closed Hat | −0.3 / 2 | −3.4 / 4 | −4.5 / 8 | −11.8 / 8 |
  | Claves | −4.6 / 2 | −13.0 / 4 | −14.4 / 4 | −23.3 / 8 |

- **Fix (`drum_fill_block`):** a drum takes the highest period-table rate at which the whole drum still fits the block it occupies (or the one the budget gives it, `ntp_bytes`).
  - **Free gains:** Kick −12.0 dB in its 4 pages; Snare −13.7 dB in 8; Bongo −12.1 dB in 1.
  - **`drum_steps`:** each doubling up to the top rate. Tom gains 0.2 dB at 16 pages and 3.8 more at 32.

**One budget (`sample_budget = "value"`, `ntpmod._value_budget`).**
- Extra zones (an attack + short loop and a MOD slot) and bigger drum blocks compete for DOC pages, the best value per page first, down to `upgrade_min_db_per_page` (0.01).
- **Value** = dB gained × the sound's share of the set's exposure, each note or hit counted up to 0.6 s (what both measures see).
- A drum may jump to any larger block.
- What is left grows loops, as before.
- Example, MI160:
  - zones for Elec Organ (+2.8 dB, 0.076/page) and Panpipes (+5.7 dB);
  - drums Mute Conga 2 → 4 pages (−15.7 → −22.5 dB), Kick 4 → 8 → 16 (−12.0 → −21.6 dB), Conga, Claves and Bongo;
  - Marimba and Acou Bass zones after them.
- Shared (no free slot): only drums. Kick, Mute Conga, Conga, Claves and Bongo use 17 pages that were idle (221 → 238 of 240).

**Results** (`per-song` / `shared` byte-identical):
- **Pitch plan** (the two measures of "Even zones"): per-song coverage −24.28 → −25.15 dB and note-time weighted −26.00 → −26.17, both better.
  - 32 of 62 sounds better or equal on both, 3 worse on both (MI160 Fantasy and Shakuhachi, MI167 Trombone: low exposure, so they lost zones to drums), 5 trades;
  - shared −20.43 → −20.57 and −23.65 → −23.52 (French Horn traded, Trombone slightly worse).
- **Polyphony:** steals MI160 414 → 372, MI152 11 → 17, MI151 3 → 2, MI168 2 → 1; shared unchanged; no drops.
- **The cost: long loops.** The measure can't price them, and zones and drums now take pages first.
  - Per-song raw loops: 26 × 16 KB + 6 × 8 KB → 12 × 16 KB + 14 × 8 KB.
  - Lost entirely: MI162 Shakuhachi (both), MI167, MI159 and MI152 (key 49) Elec Organ, MI168 Trombone, MI151 Panpipes.
  - Halved: e.g. MI160 Elec Organ, MI153 Pipe Organ 60.
  - Per-song samples 215 → 248, `.NTP` 1341 → 1377 KB.
- **Listening (2026-11-09):** "overall I think it sounds better", but "the organ is noticeably not as good on 160": its Elec Organ 64 16 KB loop had gone to 512 B, the 49 zone getting 8 KB.
- **Threshold 0.01 → 0.011:** the lowest that gives it back; scanned on MI160 at 0.011 / 0.014 / 0.017 / 0.024 / 0.028 / 0.040. Only the last upgrade drops there: a 3rd Acou Bass zone, 0.010/page.
  - Over all songs: MI160 Elec Organ 64 back to 16384r (steals 372 → 378);
  - MI167 Elec Organ's 3rd zone (+0.6 dB) gives way to an 8 KB French Horn loop;
  - MI163 Sax loses its 2nd zone (+2.5 dB, little played);
  - MI151 Rim and MI161 Mute Conga keep their filled block instead of a doubling (+1.5, +1.6 dB);
  - shared-hybrid unchanged.
- **Default (2026-11-09).** After listening ("Nailed it!"), `pitch_zones = "hybrid"`, `sample_budget = "value"` and `drum_fill_block = true` became the defaults for both modes, and the trial modes became `per-song` / `shared`. The measurements above name them `per-song-hybrid` / `shared-hybrid`; the old planner is a commented `[modes.per-song-weighted]` example in `config/games/monkey/ntp.toml`.

### Attacks sized to their measured length (trial `attack-per-song` / `attack-shared`, 2026-11-10; rejected and removed 2026-11-11)
**Question (user):** are attack blocks sized to the attack they hold, and do they use all their RAM?

**How attacks are stored:**
- Every looped sound gets a fixed attack block: 2040 B (a 2 KB block with the 8 stopper bytes), or 1016 B where `ntp_attack_bytes` says so.
- The block is always full. The attack is cut to exactly that many bytes at the sound's rate, so the rate only sets how long it lasts (2040 B: 97 ms at 21 kHz, 213 ms at 9.6 kHz).
- Loops and attacks are separate power-of-two blocks in swap mode.

**Measured** (every built looped sample, `loopbuild.settle`'s attack end against what its attack holds):

| | shared | per-song (16 songs) |
|---|---|---|
| attacks cut short | 7 of 15 | 55 of 145 |
| attack pages now | 96 | 1128 |
| pages to hold every whole attack at its rate | 408 | 5365 |

- Most attacks are far shorter than their blocks: Acou Bass 10–52 ms, Marimba 14–43, Taiko 15, organs and Strings 35–44.
- A few steady sounds settle slowly, plausibly the MT-32's filter sweeps: French Horn 1.0–1.1 s, Chorale 1.2–1.3 s, Trombone 162 ms (key 52) rising to 1.6 s (key 72).
- `settle` is unreliable on wobble and beating: Elec Organ measures 46 ms at key 64 but 1731 ms at 63 and 2364 ms at 71.

**Trial rule** (a pass before the value budget):
1. Each attack became the smallest of 504/1016/2040 B holding `settle`'s end plus the 4-cycle crossfade, at most `attack_bytes`. 248 B was excluded: GSSquared starts swap loops up to 255 samples early.
2. A change was kept only if `loopbuild.attack_error_db` (spectral shape vs Munt, first 0.5 s) worsened by at most 0.1 dB.
3. Freed pages went to the budget and loop growth; zones were priced by the blocks their own fitted attacks added.
4. Where a block held more than the attack, a short loop's rate rose to the highest whole-cycle rate that still fit.

**Results:**
- *per-song:*
  - 18 attacks changed: 14 shrank 2040 → 1016 B, and 4 MI153 organ attacks grew 1016 → 2040 B (attack error 3.6–4.8 → 2.7–4.2 dB).
  - DOC use fell 4–20 pages in 7 songs. MI161 and MI162 spent it on 8 KB raw loops.
  - Losses: MI153's grown attacks cost Pipe Organ Lo2 its second zone and Pipe Organ Lo 48 its raw loop, and MI160 lost a Panpipes zone. Steals rose 398 → 408.
- *shared:*
  - Five 1016 B attacks grew back to 2040 B (Sax 1.03 → 0.61 dB), for +12 pages.
  - Those pages came out of the drums: Mute Conga, Conga and Claves lost their upgrades. Steals rose 103 → 111.
- *Step 4 never fired at `max_rate` = 22 kHz.* With its cap raised to the DOC's 26 320 Hz, it fired once (per-song MI153 Pipe Organ Lo 43, 12 557 → 25 114 Hz) with attack error unchanged (3.59 dB). Why:
  - E′+ needs whole samples per cycle in a power-of-two loop, so a key's rates are an octave apart and the only step is doubling.
  - Only rates below 13.2 kHz can double.
  - Short attacks had just been moved into blocks with no room to double, and long ones don't fit twice the bytes.

**Why not kept:** the user heard no difference ("the difference is inaudible"). Shrink-only would have dropped only step 4 and the growth (about 20 of 290 lines). It would have kept the pass, the budget plumbing and the cross-pass interactions. Pricing growth inside the value budget would have added a third measure and an onset-weighted exposure, on top of the budget's existing assumption that dB on different measures are equal.

**Kept:** `play`, `to_bytes` and `attack_error_db` moved from `looplab.py` to `loopbuild.py`, so the build can use them without the lab. `DOC_RATE` now lives in `docram.py` (2026-11-11), the one definition every module imports.

**Rate limits, for reference:**
- The DOC's useful ceiling is its output rate, 894 886 / 34 = 26 320 Hz with all 32 oscillators enabled. Above it, the oscillator skips bytes and aliases.
- `max_rate` = 22 kHz for melodic samples is ours ("Rate above 22 kHz: dropped", above).
- Drums go to 26 kHz (`drum_max_rate`).

## Track allocation (`convert_song`; current rules, 2026-11-07)
NTP has no voice allocation: each MOD track owns its oscillators for the whole song (`determine_osc_per_track`). So `convert_song` assigns every note to a track itself, once, in onset order.

**One note per key, as on the MT-32 (`read_notes`, 2026-11-09).** User report: MI153 has "major polyphony problems … many notes are just not making it", although it's a single organ part, never more than 8 notes at once. Checked first: the MOD holds all 197 notes (no drops or steals, 13 tracks), and a DOC register log in GSSquared (all 32 oscillators about every 17 ms, `gs2client` state blob) shows NTP starting every one of them, row for row as in the MOD.
- **The cause was in reading the MIDI.** MI153 strikes 21 keys again while they're still held (no sustain pedal: the song sends only CC7 and CC10). Every other song together does it 5 times (MI160: 3, MI166: 2). `read_notes` paired note-offs first-in-first-out per key. So a re-struck key became two overlapping notes, and the second lasted until the *later* note-off.
- **What the MT-32 does:** MT-32 patches in single-assign mode (assign modes POLY1 and POLY2) abort a key's sounding poly when the key is struck again (Munt `Part::playPoly` → `abortFirstPoly(key)`). A note-off releases the first sounding poly of its key, and a note-off with none sounding does nothing (`Part::stopNote`).
- **Measured through Munt** (on 1.0 s, re-struck 2.0 s, offs 3.0 s and 4.5 s). Pipe Org 2 (program 13), program 9 and program 104 are all quiet from 3.0 s on, while a single note held to 4.5 s keeps sounding. Pipe Org 2's level between 2 and 3 s is the single note's (−31 dB), not two notes'.
- **Rule now:** one note per channel and key. Striking a sounding key ends the old note at the new onset. The next note-off ends the new note, and a stray note-off is ignored. A key struck twice at the same tick plays once.
- **Effect:**
  - MI153: notes 197 → 195, and Pipe Organ note time 225 → 206 s (19 s of notes that went on sounding after the MT-32 had ended them). The loop plan moved one 16 KB loop from key 88 to Pipe Organ Lo key 50.
  - MI160: 2727 → 2726 notes, steals 415 → 414 (shared 94 → 92).
  - Every other song is identical, in both modes.

**Track types and budget.** A track's type is fixed when it is created:
- **melodic** (2 oscillators): plays looped samples (attack header + loop, in swap mode);
- **drum** (1 oscillator): plays one-shots only.

Tracks are created on demand while the oscillators used stay within `oscillators` (31: the DOC's 32 minus NTP's timer). Melodic one-shots (Xylophone) and loop-only sounds need 1 oscillator. With `melodic_one_shots = "any"` (default since 2026-11-08), one-shots take the drum path below: a free 1-oscillator track first, else a free melodic one. Under first come that starved the percussion (MI160: 16 → 31–77 dropped notes), because Xylophone hits fixed tracks as 1-oscillator; the track plan now bounds them (MI160 shared: drops 9 → 0, audible steals 244 → 167, 17 → 18 tracks). `"melodic"` keeps them on 2-oscillator tracks.

**Busy.** A track is *busy* through the last row it needs:
- **looped notes:** the note row, the envelope `Cxx` rows up to note-off, and the release ramp (`release_max`, 0.3 s) down to volume 0;
- **melodic one-shots:** until their sample ends, or their note-off plus release if that comes first;
- **drums:** only their note row, or the next row if it carries a delayed note's velocity fix. A new hit may land on a drum track whose last sample is still ringing: it cuts it, as on a drum machine.

A track is *free* at row r when it isn't busy and its cell there is empty.

**Choosing a track for a note, in order:**
1. **A free track of the note's type.** Prefer one whose last sample is the same, then the lowest index.
2. **A new track of that type,** if the budget allows.
3. **Drums only: a free melodic track** (`drum_borrow = "last"`). A 2-oscillator track can play a one-shot, and the track keeps its type. Before this, MI167's early melodic passages created 15 melodic tracks and left a single drum track, so it dropped 82 percussion notes at a peak demand of only 28 of 31 oscillators.
   - Borrowing *before* opening a new drum track (`"first"`) ties up melodic tracks needed later: MI152 went 1 → 14 drops.

   | | dropped notes, never → last → first | steals |
   |---|---|---|
   | per-song total | 105 → **13** → 27 | 877 → 880 → 855 |
   | shared total | 105 → **11** → 22 | 726 → 729 → 706 |

   12 of 16 songs are byte-identical to before. MI167 82 → 0, MI151 4 → 0, MI150 1 → 0, MI160 16 → 9–11.
4. **Steal:** a track of the same type that is only releasing (note-off passed). Take a silent one first, then one from a large part (below), then the **quietest** at this row (its latest `Cxx`), then the one nearest the end of its release, then the earliest note-off. Delete its remaining release rows and play the new note there. Steals are abrupt on the DOC, which has no declick (open item).
   - *Changed 2026-11-08* from "the earliest note-off". Measured, that cut audible tails even when another candidate had already ramped to 0 and held only its final silence row (true in 71–82 % of steals in MI151, MI152, MI160). Volume of the stolen release at the cut, shared MI160: median 9 → **0**, p90 25 → **3**, max 55 → **23**; 90 % of cuts are now ≤ 2 of 64. Pattern size unchanged.
   - The build log's `steal` counts only audible cuts (volume > 0); `st.vol` is the loudest cut in the song.
   - **Spare small parts** (`steal_protect = 2`, 2026-11-08): among audible releases, prefer one whose part (MIDI channel) has more than 2 notes active (held or releasing, the victim included). A chord loses one voice of many; a bass line or a solo/duet keeps its tail. Order: silent release → part > `steal_protect` → quietest → nearest its end → earliest note-off. Shared MI160, audible cuts:

     | | parts of 1–2 notes | Acou Bass | Panpipes | Fantasy | Elec Organ | Marimba | p90 / max cut volume |
     |---|---|---|---|---|---|---|---|
     | quietest only (0) | 89 | 47 | 39 | 11 | 120 | 21 | 11 / 23 |
     | **spare ≤ 2 (2)** | **0** | 11 | 22 | 0 | 138 | 46 | 17 / 27 |

     The cost moves to chord voices, cut slightly louder. The 11 bass cuts left are a fast line whose overlapping tails make 3+ active notes. Counting only *held* notes (plus the victim) was worse (Acou Bass 16, 78 cuts left on small parts): chord voices release together, so a releasing chord stops counting as large exactly when its tails are the ones to take.
5. **Drop** the note. The build log lists drops per sound (`MInnn dropped (no oscillator): ...`).

**Track plan** (`plan_tracks`, `track_plan = true`, 2026-11-08). A track's type is fixed when it is created, so first come lets a song's early notes fix the 2-/1-oscillator split for the whole song. The planner instead caps the melodic tracks at M (`melodic_tracks`; the 1-oscillator tracks get the remaining `oscillators − 2M`) and picks M by cost = 64 × dropped notes + the summed MOD volume of the audible steals. It walks from the first-come count while the cost falls (the cost has one valley per song, measured over M = 0–15). Ties go to fewer tracks (less pattern data), and first come stays if nothing beats it. Songs with no loss skip the cap search. The whole search runs for both drum-path borrowing orders (`drum_borrow` "last" and "first"), and the plan keeps the least loss, then the fewest tracks: at equal loss, reusing idle 2-oscillator tracks often needs fewer tracks. Measured over all songs, same loss everywhere: pattern data shared 529 → 516 KB, per-song 527 → 516, loop-only 566 → 546; "first" wins in 5–9 songs per variant. The `plan` column adds `f` when "first" was chosen. Under a cap, a drum that finds no free track may open one of the planned melodic tracks the song hasn't created yet (otherwise caps dropped early drums). The build log's `plan` column is the chosen M (`-`: first come).

| | first come → planned |
|---|---|
| shared / per-song | first come was already optimal: 14 melodic + 3 drum tracks in MI160, MI152 and MI151 (every other split costs more). MI168 3 → 2 steals; MI166 the same result on one track fewer. The other 14 songs are byte-identical. |
| shared-lo, MI160 | loop-only organ notes had opened 11 1-oscillator tracks and left 10 melodic: audible steals 195 → **81**, loudest cut 30 → 27 (M = 12) |
| per-song-lo | MI160 196 → **105**; MI152 2 → 0 |
| + one-shots on either track type | MI160: shared 244 → **167** steals, 9 → **0** drops (M = 13); per-song 344 → 260, 11 → 1; shared-lo 81 → **39**; per-song-lo 105 → 59 |

**What a note writes on its track:**
- **Note cell:** note, instrument and `Cxx` velocity. If the note needs a micro-delay, `EDx` takes the effect column instead; velocity handling for those is described in the pipeline section.
- **Looped notes:** envelope `Cxx` rows, then a release ramp. Where it reaches 0, `C00` plus the silent `rest` one-shot, which stops the loop's oscillators. Otherwise NTP would bring the loop back on the next delayed note (see "Ghosts").

**After allocation:**
- **Track order:** all melodic tracks are emitted before the drum tracks. Ninjaforce's converter assigns oscillators first-fit, pairs on even oscillators, and interleaving strands odd oscillators (see "Ninjaforce converter: oscillator assignment bug"). `ntp_oscillators` replays its assignment, and the build fails if it wouldn't fit.
- **Minimum:** at least 2 tracks (3 in a looping song, whose row 0 also holds the `D00`).
- **Control commands:** speed and tempo go in row 0; the song's end (`Bxx`, `D00`, `F00`) is in "Song ends and loops".

**What the numbers mean:** `trk` and `osc` in the build log are the tracks and oscillators used. Overload remains where demand really exceeds 31: MI160 peaks at 44 oscillators, over budget for 9.6 % of the song, measured with notes ringing to note-off plus release. That's where its steals and 9–11 dropped Claves come from. Loop-only (1-oscillator) organ samples would cut that to 2.3 %; that's a proposal, not built.

### Loop-only sounds (trial `per-song-lo` / `shared-lo`, 2026-11-08; rejected and removed 2026-11-09)
The trial's `loop_only` (sound names, per mode) dropped a sound's attack header, so it needs **1 oscillator** instead of 2. Ninjaforce's converter gives a looped MOD sample 1 oscillator when its loop starts at 0 and its length is a power of two (`modinstrument::get_instrument_type`, `ntpinstrument::get_osc_count`, `ntpconverter_lib.php:49`, `:337`). Such notes go on the 1-oscillator (drum) tracks; the envelope rows follow the contour from the onset. Loops are planned with the attack in place and the attack is removed afterwards, so the loop is byte-identical to the base mode and only the attack differs. The freed attack pages stay free (shared 237 → 233 pages).

**What the attack contributes,** measured against Munt over the first 300 ms (10 ms frames; tone distance = log-spectral distance after level-normalising each frame, 0–8 kHz; the 0–100 ms figure for attack + loop is the baseline):

| sound | rise to −3 dB | tone 0–100 ms, attack + loop → loop-only | 100–300 ms |
|---|---|---|---|
| Elec Organ | 10 ms | 6.6 → 8.8 dB | 8.1 → 8.1 |
| Trombone | 20 ms | 6.3 → 8.7 | 6.3 → 6.3 |
| Sax | 30 ms | 7.5 → 9.3 | 7.1 → 7.1 |
| Pipe Organ | 40 ms | 7.0 → 9.7 | 6.8 → 7.0 |
| Chorale | 80 ms | 2.1 → 13.6 | 11.0 → 10.9 |
| Panpipes | 30 ms | 0.9 → 26.6 | 15.2 → 16.9 |

Panpipes, Chorale and Strings (190 ms swell) are out. Elec Organ also starts 5.4 dB above its sustain for about 50 ms, which a loop-only note loses.

**Elec Organ loop-only, all songs:** drops 11 → 1 (shared) and 13 → 1 (per-song); audible steals 262 → 195 and 368 → 198; MI160 drops 9–11 → 0; loudest cut 27 → 30.

**Listening (user, 2026-11-08):** the change is clearly audible, much more so in the shared version (its 512 B averaged loop has none of the per-song raw loop's movement, so the missing attack stands out). It also sounds **significantly quieter**. Kept as a trial; undecided.

**Why quieter (measured, shared Elec Organ):** the loop-only envelope is right (the contour is a steady −4 dB re the loop from the onset; the 0.8 s smoothing isn't pulled down by pre-onset silence). What's lost is the normal note's louder onset:

| | 0–60 ms | 60–300 ms | after 0.3 s |
|---|---|---|---|
| attack + loop | raw attack, with its +5.4 dB onset peak | loop at gain 1, easing to the contour (−4 dB) over `handover_s` (150 ms) | −4…−5 dB |
| loop-only | first row (85 ms) at 0 dB, then −4 dB | −4 dB | same |

Onsets dominate perceived loudness. Possible fix if the trial is kept: copy the normal onset shape, i.e. hold gain 1 through the equivalent handover and lift the first row toward the attack's peak (MOD volume has headroom below 64).
