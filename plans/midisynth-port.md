# Bringing the NTP advancements to MIDI Synth

Status: plan, 2026-11-13. Nothing built yet. MIDI Synth is still the experimental aside
(CLAUDE.md); this plan is what it would take to make it a fair second target.

## What we know going in

- **Oscillators are per voice (per note), not per instrument.** Every MIDI Synth note takes 4
  of the DOC's 32 oscillators (2 generators × oscillators A/B), whatever the instrument uses.
  Four oscillators are MIDI Synth's own (#28–31), so 28 / 4 = **7 voices** (ERS 6, 12; measured
  with `just docscope`, docs/iigs-midisynth.md).
- **Our MI1 bank wastes half of each voice.** Generator 2 is a silent copy (one silence page),
  but MIDI Synth still allocates its two oscillators.
- **14 voices would almost end voice stealing.** `midisynth_voices.report` on the current mt32
  sequences and MI1 bank, share of song time needing more voices than the limit (2026-11-13):

  | song | peak | > 7 | > 10 | > 14 |
  |---|---|---|---|---|
  | MI160 | 18 | 44% | 15% | 1% |
  | MI150 / 151 / 152 | 14–15 | 22–25% | 4% | 0% |
  | MI159 | 10 | 21% | 0% | 0% |
  | MI168 / 161 / 154 | 13–14 | 15–17% | 2–3% | 0% |
  | the other 9 | 7–16 | 0–15% | 0–4% | 0% |

- **A 2-oscillator voice keeps attack → loop.** OscConfig 3 (A one-shot, then B loops) is the
  DOC's swap mode on an oscillator pair inside one generator. Only generator 2 would go.
- **But stock MIDI Synth can't do it.** Voices are fixed at 4 oscillators inside Tool035
  (29 842 bytes, from the synthLAB disk). Any change is a patch to Apple's tool.

### How Apple's stock instruments use the 4 oscillators

Decoded from the 5 stock banks (`vendor/synthlab/*.BNK`; recorded in docs/iigs-midisynth.md,
"Stock instruments: how they use the 4 oscillators"). Every instrument uses all four.
The recipes:

1. **Attack, then a detuned chorus body** (the most common, e.g. Synth Lead, Trombones,
   Hammond, Slap Bass). Gen 1 is OscConfig 3: a 4–8 KB attack, then a 512 B loop. Gen 2 is
   OscConfig 0: the same loop on both oscillators, detuned by +2 to +8 /64 semitone (3–12 cents).
   Gen 2 often has a slower attack (rate 21 against 31), so the chorus fades in behind the attack.
2. **The same sound twice, slightly detuned** (Pan Flute, Trumpet, A Bass, E. Piano, Guitar).
   Gen 2 copies Gen 1 at +2 to +8 /64. That gives slow beating, with no extra DOC RAM.
3. **Two different sounds with their own envelopes.** Glass is a decaying bell (Gen 1) under a
   slowly swelling organ (Gen 2, attack rate 14). Brass's Gen 2 swells (68/22 → 108/28). Orchestra
   layers strings and bassoon. E. Piano swell adds an organ wave.
4. **Octave layers.** Pipes has Gen 2 an octave up; Steel Piano and Accordion layer octaves.
5. **A chorus inside one generator.** Voice, Analog Str, Clarinet and Accordion use OscConfig 0,
   with A and B on the same small wave and B detuned.
6. **Multi-sampling uses Gen 1's 8 zones.** Piano has 7 zones (8 KB attacks), Bassoon 7,
   Voice 6, Clarinet 4. Gen 2 usually has a two-zone template (top 89, then top 127), sometimes
   with leftover filler waves. Gen 2's zones follow Gen 1's by index (ERS 18–23).
7. **Drum kits:** A and B play the same sample, slightly detuned or at a different volume
   (a fattening flam). Gen 2 adds a layer on the kick and snare zones.

**Why this matters for the MT-32.** An MT-32 timbre is up to 4 partials in two pairs. Each
partial has its own pitch, detune and amplitude envelope (TVA), and the classic LA sound is a
PCM attack partial over a synthesised sustain partial. That is recipe 1 and 3. Our own
findings already point there:
- MT-32 tones' partials are detuned and chorused (docs/sample-construction.md).
- Slow "swells" are really deep beating between detuned partials (the same doc).
- Handovers from attack to loop fail where the spectrum keeps decaying (Acou Bass, Marimba,
  Pipe Organ Lo: backlog).

Generator 2 can model the second partial pair directly: its own envelope, and its own detune.
- **Crossfade handover.** Gen 1 plays the attack with a decaying envelope; Gen 2 plays the loop
  with the sustain envelope and a matching rise. This replaces the hard switch at the loop point.
- **Detuned layers for beating** (organ tremolo, strings, Elec Organ's wobble). These need no
  16 KB raw loop: two copies of a short loop, detuned, at no RAM cost.

The custom timbres' partial data is already parsed (`imuse.Timbre`, 246 bytes: common + 4
partials). The preset timbres are in the control ROM the user supplies.

So there is a real trade-off. Either 7 voices that use Gen 2 for fidelity, or 14 voices with
Gen 1 only. It is measurable, and the listening decides.

## What carries over from NTP

| NTP advancement | MIDI Synth form | Notes |
|---|---|---|
| Munt sampling, attack detection, E′+ short loops, raw long loops (loopbuild.py, ntpsamples.py) | Gen 1 attack + loop (OscConfig 3) | Today's bank uses the old method: a fixed 120 ms attack resampled to 2 KB, and a 256 B single cycle averaged over 4 cycles. Direct reuse. |
| docsim2 planner: loops, zones and drums priced against Munt per DOC page, exposure (`Alone`), take-backs | the bank's 64 KB | One shared bank is the inst-shared problem, which docsim2 doesn't plan yet (plans/docsim2.md). |
| Pitch plan (zones, rate choice, sub-octave fix) | Gen 1's 8 TopKey zones | Reach differs: octave 0–6, and at least 16 bytes per cycle in sample mode (docs/iigs-midisynth.md). It needs a MIDI Synth reach function. |
| Drum merges: identical renders, same sound at another pitch, best key | kit zones, pitched by key | Worth more here: 2 kits × 8 zones for every rhythm key MI1 uses. Toms as one zone across three keys is exactly the kit model. |
| Priced merges (`covers` per song) | 14 melodic slots | Per-song banks would relax it (see the questions below). |
| Per-row volume envelope from measured loudness | MIDI Synth's 8-stage envelope per generator | Fit it to Munt's contour by docsim2 error, not the current three-point fit. |
| Velocity placement from measured loudness | VelocityGain 0–10 + CC7 | Fit the gain to Munt's velocity response. |
| Selective stealing (chord inner notes before bass and lead) | converter-side thinning to the voice limit | MIDI Synth's own "least noticeable" steal stays as the backstop. Today the converter only reports. |
| Short releases, halting before delayed notes | release caps (already), early note-off | The voice is held until both envelopes reach 0. |
| DOC RAM treemap (docmap.py) | the bank's wave layout | From the WAV header's wave table. One map, or one per bank. |
| Side-by-side variant folders, test disk, listening verdicts | the player volume (below) | The workflow that made NTP fast. |
| Tracker timing (grid, EDx, tempo dithering) | not needed | MIDI Synth plays MIDI ticks exactly (tempo 75). |

## Phases

### 1. A volume that boots into a controllable player (first: everything after uses it)

MIDI Synth is a GS/OS tool set (Tool035, loaded with `LoadOneTool`), so the volume boots GS/OS,
not ProDOS 8, and launches our player instead of the Finder.
- **Toolchain:** Merlin32 (Brutal Deluxe, open source, writes OMF S16 files), built or fetched
  by a pinned `just fetch-merlin32`, for Linux and macOS. We write our own small toolbox-call
  macros (`ldx #call; jsl $E10000`).
- **Player (`src/iigs/msplay/`):**
  - starts Sound Tools and MIDI Synth;
  - lists the folders on the volume (one per variant) and their `.SEQ` files on the text screen;
  - keys: arrows choose, Return plays, Space stops, Tab changes folder, Esc quits;
  - loads a bank only when the next sequence names a different one, so a shared bank loads
    once and per-song banks load per song (the timing is visible);
  - repeats songs that loop in the game, like the NTP builds;
  - does what synthfile's `LoadAndPlay` does (docs/iigs-midisynth.md).
- **A mailbox at a fixed address** for `gs2-debug`: a command word (play n, stop) and status
  (state, elapsed ticks, current song). Scripted runs can then play a song and read the DOC
  state (docscope) without keystrokes.
- **Disk:** a minimal System 6.0.4 (GS/OS, Sound and MIDI Synth tools; no Finder) plus
  Tool035. How GS/OS picks the startup program in System 6 needs to be checked against the
  GS/OS reference first. `just msdisk`, `just emu-ms`, `just ms-testdisk "154 152"` (the
  counterpart of `testdisk`). The synthLAB disk stays for editing banks.
- **Tests:** the disk's file list and types, and the player's song-table layout. `just smoke`
  checks that Merlin32 runs.

### 2. Port the bank builder to the NTP sample pipeline

As new export profiles beside `mt32`, each its own folder on the disk:
- **`mt32-loops`:** the NTP attacks and E′+ / raw loops, through the existing slot layout;
- **`mt32-ds2`:** docsim2 plans the bank (loops, zones up to 8, drums), plus drum merges and the
  kit layout. It also gets the treemap and a "Build options: tradeoffs" entry.

Verified by the voice estimate, the treemap, and listening.

### 3. Generator 2 for fidelity (7 voices)

- Read each MI1 timbre's partial structure (custom timbres from SysEx, presets from the control
  ROM): PCM vs synth partials, pairs, detune, and each TVA.
- Trial profiles:
  - **`gen2-xfade`:** the attack on Gen 1 with a decay envelope, and the loop on Gen 2 with the
    sustain envelope.
  - **`gen2-detune`:** detuned loop copies where the MT-32 partials beat.
- Scoring needs an offline MIDI Synth renderer: DOC playback plus both envelopes, so docsim2 can
  compare it with Munt. The NTP scorer's DOC model is the starting point.

### 4. Two oscillators per voice (14 voices): a research spike, behind a gate

- **Gate:** phase 1 exists, and a rendered comparison with the Gen 2 trials shows what it would
  cost.
- **Approach:** find the voice allocator in Tool035 with `gs2-debug`. Break on DOC register
  writes at note-on, trace back to the oscillator choice, and map the per-voice tables. Then
  disassemble the OMF segment around them.
- **The patch:** 14 voices, oscillator pairs 2n/2n+1, generator 2 skipped. It is expected to cost
  about the same CPU: 14 generator envelopes, as now (7 × 2), and 28 oscillators to update.
- **Licensing:** the patch ships as a byte diff that the build applies to the Tool035 that
  `fetch-system6` downloads. The patched tool is never committed. `build/` is never published
  anyway.
- **Stop if** the allocator's tables are spread through the code, or the patch breaks synthLAB's
  editing. Then record what was learned.

### 5. Arrangement

- Converter-side thinning to the voice limit (7 or 14), using NTP's choice order: inner chord
  notes before bass and lead, and releases before held notes.
- Velocity and volume from measured loudness.

## Questions for the user

- **One shared bank, or a bank per song?** CLAUDE.md keeps one shared MIDI Synth bank because
  "a game can't load banks between songs". For NTP that question is now open (per-song is the
  default, and the shared set needs a custom loader). Per-song banks give each song 64 KB and
  16 slots, and the player measures the load time. Recommendation: build both, as with NTP.
- **Priorities:** phases 1 → 2 → 3 in order, with phase 4 when the gate is met?

## Tabled 2026-11-14 (branch `midisynth-port`)
The user tabled this work before listening. Everything below is committed on the branch `midisynth-port`, not on `main`.

### What was done (2026-11-13, unsupervised)
Details are in docs/iigs-midisynth.md ("MSPLAY", "Per-song banks") and docs/mt32-rom.md.
- **Phase 1, the player:**
  - `just fetch-merlin32`, `just msplay`, `just msdisk`, `just emu-ms`;
  - MSPLAY (`src/iigs/msplay/msplay.s`) boots a minimal System 6.0.4 to the song list in under 4 s;
  - keys: arrows choose, Return plays, Space stops, Tab changes folder, L toggles looping;
  - it can be driven from gs2-debug through the "MSPLAYMB" mailbox; tested that way in GSSquared.
- **The ROM investigation:**
  - `src/migs/mt32rom.py` reads preset timbres exactly (−168 dB against Munt's preset);
  - an MT-32 timbre is the sum of its two partial pairs (−47 to −55 dB);
  - MI1's timbres detune partials ±3–6 cents.
- **Bank per song, stock MIDI Synth** (`just msbanks`, `src/migs/msbank.py`), three designs:
  - `single` (folder SONG): one slot per program; generator 1 plays the whole sound;
  - `pairs` (PAIRS): generator *n* plays MT-32 pair *n*, each with its own envelope and tuning;
  - `best` (BEST): per instrument, whichever of the two scores closer to Munt.
- **The disk** `build/monkey/disks/MI.MS.PO` (8 MB) has the folders BEST, MT32 (the shared MI1 bank), PAIRS, SONG and STOCK.
- **Seen on the DOC:** pairs instruments run all four oscillators, with generator 2 detuned against generator 1.
- **`src/migs/midisynth_render.py`:** an offline MIDI Synth note renderer, so docsim2 can score designs against Munt.
- **Scores (docsim2, 62 instruments):**
  - pairs is closer by more than 0.25 dB in 18, further in 13, tied in 15;
  - best averages 0.39 dB closer than single.
  These only pick candidates; nobody has listened yet.

### Resumed 2026-11-20
- `main` merged in (`6a96a73`). Fixes: `msbank` calls `docsim2.amp_db` (renamed on main), and `just msbanks` takes a build slot (`slotpool.py`). 379 tests pass.
- `just msdisk` rebuilt `MI.MS.PO` (8 MB). Booted in GSSquared at 7 MHz: the song list appeared, and MI150 played from BEST with its own bank.
- Still waiting for the listening tests below. Two ideas come after them, as further designs beside `pairs`:
  - **split pairs:** give a pair's two partials a generator each when their envelopes or pitches differ (17 of MI1's 22 timbres have a pair whose two amp envelopes differ);
  - **filtered zones:** synth partials as single-cycle waves filtered per key zone, with a bright one-shot handing over to a darker loop (`OscConfig` 3) for the filter sweep (18 of 22 timbres sweep their filter).

### 2026-11-21
- Trial profile `best-real` (Best.Real): `best-stereo` with the bank volumes remapped through the measured DOC volume curve (`doc_volume = true`). The register MIDI Synth writes was measured in GSSquared: docs/iigs-midisynth.md, "Measured: the DOC volume MIDI Synth writes". Not heard.

### Listening tests needed (the ground truth; record verdicts in the listening-verdicts memory)
How: `just msdisk` (if `build/` is gone), then `just emu-ms`. Tab changes folder. Compare each song against its Munt render (`just mt32-wav`) as the reference.

1. **Does a bank per song beat the shared bank at all?** SONG against MT32, on a few songs (MI150, MI153, MI160). If not, the per-song work isn't worth a game port's bank loading.
2. **Best against Song**, the main question. Where pairs scored best:
   - MI153: Church Organ (Pipe Org 2). Listen for the beating between the generators. Is it the MT-32's chorus, or too fast or too slow?
   - MI160: Elec Org 2;
   - songs with Str Sect 3, Syn Brass4, Taiko and Ice Rain (each song's programs are in `build/monkey/extracted/patches/<song>.toml`).
3. **Where pairs should lose:** Sax 1 and BottleBlow on PAIRS, against BEST, which keeps single for them. This checks that the score's direction matches the ear.
4. **Voice stealing:** MI160 is over 7 voices 44% of the time. Do pairs make dropped notes more noticeable?
5. **Loop clicks:** pairs loops are one cycle of each part. Listen for buzz or ticks on sustained notes.

The outcome decides the next step:
- Best wins: make it the MIDI Synth default and go on to the next ideas below.
- No difference: keep `single`; the simpler bank.
- Pairs worse everywhere: the scoring misjudges detuning, so revisit `score_db` before trying anything else.

### Next ideas
- Loops longer than one cycle: per-song banks use 70–130 of 238 pages, so NTP's E′+ and raw loops fit.
- Multi-zone pitch plans: Gen 1 has 8 TopKey zones.
- PCM attack partials taken straight from the PCM ROM (decoded, not yet used).
- Pairs whose two partials are far apart in pitch (Sax 1's 56 cents): give each partial a generator, and drop the other pair if it's quieter.
- Partials with half keyfollow (BottleBlow p2, kf 7): a part that can't follow the key needs zones.
- Converter-side thinning to 7 voices, as NTP chooses which notes to drop.
- Check the ~6-cent difference between the generators' measured interval and the ROM's partial pitches (MI160 Elec Org 2).
