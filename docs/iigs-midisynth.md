# Apple IIGS MIDI Synth and synthLAB: everything we know

> **Experimental aside (since 2026-11-09).** The project's target is NinjaTrackerPlus (`docs/ninjatrackerplus.md`, `just disk` / `just emu`). The MIDI Synth path is kept working for comparison: `just seq`, `just synthlab-disk` (`build/monkey/disks/MI.SYNTHLAB.PO`, volume `/MI.SYNTHLAB`, the smallest power of two that holds it: 8 MB; `MI.HD.PO`, 32 MB, before 2026-11-09; plus `build/monkey/dist/MI.SYNTHLAB.zip` / `.SHK`), `just emu-synthlab`.

MIDI Synth is Apple's integrated sequencer and synthesizer tool set, tool #35 (`$23`): `/SYSTEM/TOOLS/TOOL035`. It shipped with System 6.0. synthLAB is Apple's player/editor application for it.

Each fact is tagged with its source:
- **[ERS]**: *SynthLAB and MIDI Synth ERS* (APDA, Mark Cecys), `vendor/docs/apda_midisynth_synthlab_ocr.pdf` (`just fetch-docs`). Page numbers are the ERS's own: "ERS n" for the MIDI Synth part, "synthLAB n" for the synthLAB part.
- **[SF]**: Dave Tribby's synthfile 1.5 source, `vendor/synthfile/src/` (`just fetch-synthfile`): `SynthFile.h`, `GSStuff.h` (structs from Apple's `MidiSynth.h`), `synthfile.c`.
- **[DATA]**: verified by decoding the stock files on System 6.0.4's synthLAB disk (`vendor/system6/synthLAB.po`, `just fetch-system6`) `/SEQ.AND.INSTR/` (2026-11-06).
- **[GL]**: GEnie Lamp A2Pro 1994-03 (midi2gs note).

All multi-byte values are **little-endian** (65816).

## Hard limits (these drive the whole port)
- **At most 7 simultaneous voices.** [ERS 6, 12] The DOC has 32 oscillators. MIDI Synth reserves #31 (5 ms update timebase), #30 (metronome) and #28–29 ("generator 7", for the app's Sound Tool Set use). That leaves 28 oscillators, and **every voice uses 4** (2 generators × 2 oscillators), whatever the instrument. Beyond 7, MIDI Synth "steals" the least noticeable active note.
  - A note keeps its voice until **both envelopes reach zero**, i.e. through the release segments, not just until note-off. [ERS 16]
  - MI1 peaks at 7–16 simultaneous notes (see `build/monkey/extracted/patches/*.toml` `max_polyphony`).
  - **Decision:** by default the converter passes every note through and lets MIDI Synth's voice stealing cap the polyphony at playback time. It knows the real voice state, release tails included, and targets the least noticeable note. The converter only reports peak polyphony. Thinning notes in the converter is a per-song fallback, only for songs that sound bad in listening tests.
- **16 instruments per bank, and the MIDI channel *is* the instrument.** [ERS 8, 9, 24; synthLAB 12] The sequencer always plays in Multi mode: "the MIDI channel field specifies which of the 16 Synthesizer Instruments gets the MIDI message".
  - **Program Change does not change the instrument.** `$Cx` (0–15) is only passed to a call-back. [ERS 8]
  - To put a track on a particular instrument, use its channel number, or force the track's channel with `TrackToChan` (the sequence header's `t_channel`).
- **Recognized messages** [ERS 8, "Recognized MIDI Messages"]:
  - Note Off `$8x` (velocity ignored);
  - Note On `$9x` (velocity 0 = off);
  - Control Change `$Bx` for **only** CC7 Volume, CC64 Sustain (0 = off, 127 = on), and CC123–127 (All Notes Off, which forces voices into Release 1);
  - Program Change `$Cx` (call-back only);
  - Pitch Bend `$Ex` (centre MSB 64; range per instrument, 0–12 semitones);
  - `$F8`/`$FA`/`$FB`/`$FC` (sync, start, continue, stop).
- **Everything else is ignored by the synth**, including pan CC10, reverb CC91, modulation CC1, expression and aftertouch. (Such messages can still be recorded and played back to an external MIDI port.) There's **no pan control**: each wavelist has a 3-bit "Stereo" value that drives the sound expansion connector, which only matters with a third-party stereo card. A stock IIGS is mono. [ERS 21]
- **One 64 KB wave bank** of DOC RAM for all instruments. [ERS 21–22]
- **CPU:** "25–30 % CPU overhead under typical conditions". The 5 ms update interrupt costs about 150 µs. [ERS 3, 6]

## Timing
- Sequence timestamps are **always 96 ticks per quarter note**. [ERS 24–25, "Time-Stamps"]
  - `SetBeat` (`$1923`) only sets the beat call-back interval ("normalized to 96 ticks to a quarter note"). [ERS 55]
  - The header's `ticks_p_beat` (96 in every sample) is passed to `SetBeat`. [SF]
- `SetTempo` (`$1623`) takes **quarter-note BPM − 10**, 0–255, so 10–265 BPM. [ERS 54]
- The sequence-file `tempo` field is in **half-note BPM**:
  - synthLAB displays "60" for 120 quarter-note BPM [synthLAB 11];
  - synthfile calls `SetTempo((tempo << 1) − 10)` and estimates seconds as `ticks × 30 / (96 × tempo)` [SF].
  - So the file tempo range is 5–132.
- At quarter BPM 125, one tick ≈ 5 ms. [ERS 25]
- **For MI1** (120 ticks per quarter at 120 BPM, so a tick is 4.1667 ms): **keep the ticks unchanged and use file tempo 75** (quarter BPM 150), because 60 / (96 × 150) s = 4.1667 ms. That's exact, with no tick rounding.
- In-sequence tempo and meter changes are done with sequencer commands (see below).

## Sequence file (`$D5`, aux `$0001`) [SF, ERS synthLAB 38–39, DATA]
| offset | size | field |
|---|---|---|
| $000 | 4 | `"MSEQ"` |
| $004 | 2 | version, `$0100` (1.00) |
| $006 | 2 | offset of the sequence data (header size), `$01D2` |
| $008 | 16 | owner: Pascal string, e.g. `"SynthLAB"` |
| $018 | 16 | instrument (bank) file name: Pascal string, e.g. `"COMBO.BNK"`, **immediately followed by the bank's ProDOS file type and aux type** as words (`D6 00 01 00`), then padding. synthLAB writes it this way in every sample [DATA]. So bank names can be at most 11 chars |
| $028 | 16 × 16 | track names: Pascal strings, max 15 chars |
| $128 | 16 × 2 | `c_volume[16]`: initial MIDI volume per **channel/instrument** (synthfile sends CC7 on channel *i* for *i* < bank `num_inst`) |
| $148 | 16 × 2 | `t_channel[16]`: force track→channel (0–15). `$FFFF` = "thru" (keep each event's channel) |
| $168 | 16 × 2 | `t_play[16]`: `$FFFF` = play this track, 0 = muted |
| $188 | 2 | `rec_track`: record track (`$FFFF` = none) |
| $18A | 2 | `tempo`: **half-note** BPM |
| $18C | 2 | beats per measure (display) |
| $18E | 2 | beat value: 0 = half, 1 = quarter, 2 = eighth… (display only) |
| $190 | 2 | ticks per beat (passed to `SetBeat`; 96 = quarter) |
| $192 | 16 × 2 | `t_out[16]`: 0 = MIDI out + synth, 1 = MIDI only, 2 = synth only |
| $1B2 | 16 × 2 | reserved, 0 |
| $1D2 | … | Seq Items, then the end marker |

**Seq Item** (8 bytes) [ERS 24, GSStuff.h]:
| byte | field |
|---|---|
| 0 | track number 0–15 (`$FF` in bytes 0–1 = end of sequence) |
| 1 | timestamp bits 16–23 (high) |
| 2 | timestamp bits 0–7 (low) |
| 3 | timestamp bits 8–15 (mid) |
| 4 | data byte count (0–2) |
| 5 | MIDI status (high nibble = message, low = channel/instrument) |
| 6 | data byte 1 (undefined if count < 1) |
| 7 | data byte 2 (undefined if count < 2) |

- Note the odd byte order: **high, low, mid**. Timestamps are absolute, in ticks; items must be in increasing time order, since the sequencer waits until its clock reaches each item.
- **End of sequence: the two bytes `$FF $FF`** after the last item. [ERS 24, DATA: every sample file ends `ff ff`; `Capri.seq` has leftover junk items after its marker, which players ignore.] synthfile counts items as `(size − header − 2) / 8`.
- Stored data byte counts [DATA]: notes and CC = 2, program change and channel pressure = 1.
- **Sequencer commands** (status `$00`–`$7F`) [ERS 25, SF]:
  - `$00` SeqMarker: calls the app's SMarker call-back; the data bytes are free for app use.
  - `$02` SetSeqBeat: ticks per beat = data1 + data2 × 256.
  - `$04` SetRelTempo: add a signed 16-bit value (data1 low, data2 high) to the tempo.
- `F2 00 00` (Song Position 0) appears at time 0 in `Bee.seq`. [DATA]

### Stock sample sequences [DATA]
All are version 1.00, owner `SynthLAB`, header `$1D2`, 96 ticks per beat, every `t_channel = $FFFF`, `t_out = 0`, every `c_volume = 127`.
| file | bank | tempo (half BPM) | tracks used | notes |
|---|---|---|---|---|
| BEE | COMBO.BNK | 90 | 0–7 | 2/4 time |
| CAPRI | ORCH.BNK | 60 | 0 | has program changes (call-back only), CC, channel pressure |
| FUGUE | PIANO.BNK | 63 | 0–3 | |
| MIDSUMMER | ORCH.BNK | 67 | 0 | CC (volume) |
| RHYTHM | PIANO.BNK | 97 | 0, 1, 7 | |
| SONATA | PIANO.BNK | 74 | 0 | |
| SYNTH | Synth.bnk | 70 | 0 | pitch bend, CC |

## Instrument bank file (`$D6`, aux `$0001`), 5632 bytes [SF, DATA]
| offset | size | field |
|---|---|---|
| $000 | 4 | `"INST"` |
| $004 | 2 | version, `$0100` |
| $006 | 2 | header size, `$0400` |
| $008 | 16 | owner, as plain text (`SynthLAB` stores it without a length byte; the seq file's owner field does have one) |
| $018 | 16 | wave file name: Pascal string, e.g. `"COMBO.WAV"` |
| $028 | 1 | master tuning, semitones |
| $029 | 1 | master fine tune |
| $02A | 1 | (fill) |
| $02B | 1 | master volume (15 in every stock bank) |
| $02C | 1 | number of instruments defined |
| $030 | … | `INST_TOPKEYWV_OFFSET` (purpose unknown) |
| $300 | 16 × 16 | instrument names: Pascal strings |
| $400 | 16 × 288 | `InstrumentRec[16]` |

**InstrumentRec** (288 bytes) [ERS 14, GSStuff.h]: Gen 1 EnvelopeRec (16) + 8 × Gen 1 WavelistRec (16) + Gen 2 EnvelopeRec + 8 × Gen 2 WavelistRec.

**EnvelopeRec** (16 bytes) [ERS 14–17]:
- Field order: AttackLevel, AttackRate, Decay1Level, Decay1Rate, Decay2Level, Decay2Rate, SustainLevel, Decay3Rate, Release1Level, Release1Rate, Release2Level, Release2Rate, Release3Rate, DecayGain, VelocityGain, PitchBendRange.
- Ranges: levels 0–127; rates 0–31 (31 is instant, 0 is 13.08 s full scale); DecayGain 0–9 (higher notes decay faster); VelocityGain 0–10; PitchBendRange 0–12 semitones (0 disables bend and saves CPU).
- Release 3 always ends at 0. A Sustain Level of 0 means the note ends after Decay 3.

**WavelistRec** (16 bytes) [ERS 18–23]:
- Field order: TopKey, OscConfig, Stereo, Detune, WaveAddrA, WaveSizeA, VolumeA, OctaveA, SemitoneA, FineTuneA, then the same six fields for oscillator B.
- **TopKey selection:** the 8 Gen-1 wavelists are scanned in order, and the first with `TopKey >= note` is used, the ERS says. **On the DOC it's the first with `TopKey > note`** (measured 2026-11-21, "Measured: keys outside 36–96 and TopKeys" below): a zone takes the keys below its TopKey, and a note at a TopKey plays the next zone. The same-numbered Gen-2 wavelist is used with it. A note at or above every TopKey is **silent** (so key 127 always is). This is how multi-sampled instruments and **drum kits** (different samples per key zone) work.
- **Keys outside 36–96 aren't played as sent** (measured, same section): their pitch moves by octaves into range, and below 36 the envelope's decays are instant.
- **OscConfig:**

| value | oscillator A | oscillator B |
|---|---|---|
| 0 | loop | loop |
| 1 | one-shot | loop |
| 2 | one-shot | one-shot |
| 3 | one-shot, then | loop |
| 4 | one-shot, then | one-shot |
| 5 | one-shot ↔ | one-shot, alternating |

- **Wave address** is a DOC page ($00–$FF). **Wave size** 0–7 means 256 × 2ⁿ bytes (256 B … 32 KB), and the wave must be aligned to its size. If the metronome is used, pages $00–$01 are taken by its woodblock.
- **Tuning:** Octave 0–6, Semitone 0–11, Fine 0–63 (1/64 semitone). There's an alternate tuning table via `SetTuningTable`.

## Wave bank file (`$D8`, aux `$0004`), 67840 bytes [SF, DATA]
| offset | size | field |
|---|---|---|
| $000 | 4 | `"WAVE"` |
| $004 | 2 | version, `$0100` |
| $006 | 2 | offset of the wave data, `$0900` |
| $008 | 16 | owner |
| $018 | 1 | number of wave table entries |
| $100 | 64 × 32 | wave table: { Pascal name (16), fill, page address, fill, size code, fill[12] }. Names starting `~` are hidden/"unused" in synthfile's listing (often loop parts of multi-part waves) |
| $900 | 65536 | DOC RAM image, loaded with `WriteRamBlock(ptr, 0, $FFFF)` |

## Stock banks [DATA]
All 5 pairs are version 1.00 by `SynthLAB`, master volume 15. The `ORCH`/`PIANO` banks name their wave file in upper case (`ORCH.WAV`).
| bank | instruments (slot 0–15) |
|---|---|
| COMBO (9) | Drum Kit 1, Slap Bass, Synth Lead, Marimba, Xylophone, Flute, Trombones, Chiff Flute, Dx Marimba, Drum Kit 2 |
| DEMO (16) | Pipes, Voice, Kybrd, Dx Hpsd, Wood Flute, Analog Str, Lead Guitar, Glass, Clarinet, Guitar, Hammond, FeedBack, A Bass, Guitar 5ths, Accordian, Trumpet |
| ORCH (9) | Pan Flute, Clarinet, Harp, Hard Strings, Bassoon, Med Strings, Trombones, –, Soft Strings, Orchestra |
| PIANO (16) | Piano, Honky Tonk, Steel Piano, Piano Pluck, Hpsd, Icnc, Strange |
| SYNTH (9) | Drum Kit 3, Slap Bass, Pan Flute, Flute 1, E. Piano swell, Hammond, Brass, Trumpet 1, E. Piano, Digital Piano, High Piano, Analog Pad, "Doo" |

The `num_inst` byte doesn't always match the number of named slots: COMBO says 9 but names 10.

## Playing a sequence (what synthfile does) [SF `LoadAndPlay`, ERS 5]
1. SoundStartUp, then MIDI Synth `MSStartUp` (AppleTalk must be off).
2. Read the bank. `WriteRamBlock(wavebank + $900, 0, $FFFF)` with interrupts disabled.
3. `SetInstrument(&rec[i], i)` for i = 0–15.
4. `SetMetro(0,0,NULL)`, `SetMIDIMode(2)` (Multi), `SetBeat(ticks_p_beat)`, `SetMIDIPort(0,0)`, `SetTempo(tempo×2 − 10)`.
5. For each track: `TrackToChannel(t, t_channel[t])`, `SetPlayTrack(t, t_play[t])`, `SetTrackOut(t, t_out[t])`.
6. `KillAllNotes`, then `MIDIMessage` CC7 = `c_volume[i]` on channel i for each defined instrument.
7. `SeqPlayer` with `PbufStart` = the item buffer and `SeqFlags = $0100` (play).

## Disks and installation [DATA]
- System 6.0.4's `System.Disk` does **not** contain `Tool035`. The synthLAB disk carries it in its own `System:Tools:Tool035`. `just synthlab-disk` copies it into the hard-disk image's `System/Tools`.
- The synthLAB disk layout: `/synthLAB` (S16 `$DB02`), `Icons`, `Reference` (a GWP+ document), `System/Tools/Tool035`, `System/CDevs/MIDI`, `Seq.and.Instr/` (the banks, waves and sample sequences).
- `just synthlab-disk` builds `build/monkey/disks/MI.SYNTHLAB.PO`: `/synthLAB` with a folder per export profile holding our `MInnn.SEQ` files and the bank/wave files they use. (Until 2026-11-07, `just gsdisk` also built an 800K synthLAB floppy, `MI.SYNTHLAB.PO`. It was removed with the other floppy targets.)
- File types are set with CiderPress II NAPS suffixes (`MI160.SEQ#d50001`, `COMBO.BNK#d60001`, `COMBO.WAV#d80004`), then `cp2 add`. `cp2 list` paths use `:` separators; `cp2 delete` takes `/`.
- The stored-byte junk we ignore: leftover memory in Pascal-string padding, and unused data bytes in 1-byte messages. Semantic round trips of every sample pass (`tests/test_midisynth.py`).

## Our converter (`src/migs/mid2seq.py`, `just seq`)
- Input: `build/monkey/extracted/midi/gm/*.mid`. Output: `build/monkey/seq/MInnn.SEQ`. Mapping: `config/games/monkey/midisynth.toml`.
- **Channel → slot:** each source channel's first GM program picks a bank slot (or a per-song override). Every event on that channel is rewritten onto the slot's channel. Each source channel gets its own seq track, named `"<ch> <instrument>"`.
- **Rhythm:** GM drum keys are remapped to keys inside the kit's zones (`[banks.X.drums]`); unmapped keys are dropped.
- **Kept:** notes, CC7, CC64, pitch bend. **Dropped:** program change, pan, reverb, modulation, SysEx. `c_volume[slot]` = the first CC7 value.
- **Timing:** source ticks are kept and the tempo chosen to match (MI1: tempo 75). Other sources fall back to rescaling to 96 per quarter.
- **Keys:** with the shared MI1 bank, a slot's notes move by `[key_shift]` from `MI1.map.toml` (mt32bank works it out over every song, so the notes stay in 36–96; its tuning follows). Per-song banks do the same per song (`mskeys.fit_keys` in msbank). See "Measured: keys outside 36–96 and TopKeys".
- **Note order at one tick:** a note-off that ends a note sounding from an earlier tick goes before that tick's note-ons (a re-hit isn't cut by its own release); the note-off of a zero-length note stays after its note-on.
  - **Fixed 2026-11-22 (heard fixed the same day, user: "m151 is fixed"): long, unending organ notes in MI151.** The user heard "long notes that seem either out of place or like they don't terminate properly" in MI151 on every per-song profile, not in Munt. MI151's Elec Org 2 (MIDI channel 4) plays key 62 on and off at one tick (1942, 8.09 s). Until then every note-off went before every note-on at its tick, so that note-off ended nothing and the note held 0.30 s, to the key's next note-off. From there each of the organ's 21 later key-62 notes ended one note late: mostly held 0.3-0.69 s (to the next key-62 note's start) where the MIDI holds 0.004-0.14 s, on a sustaining organ; the last (19.50 s) had no note-off at all and held to the song's end (22.5 s). MI152 (2 such notes, ticks 3272 and 16665), MI167 (1, tick 10721) and MI168 (1, tick 8415) had the same fault, all on Elec Org 2 too, and so did the GM MIDI through `just seq`. Found by pairing the SEQ's note-ons and note-offs (one orphan note-off at 8.09 s, one unterminated note at 19.50 s). The thinner (`msthin`) sorted its output the same way and is fixed the same way; it also failed on a zero-length note alone in a chord part (its role took the top key of no keys). Playback cost: none (the sequences carry the same number of items).
- **Reports:** peak polyphony vs. the 7 voices; channels sharing a slot (they share CC7 volume and can cut each other's notes); notes outside the instrument's key zones, which play silent (none for MI1/COMBO).
- **Stock-bank limits:** COMBO has no organ, choir, strings, pad or piano. Those are mapped to Synth Lead or Dx Marimba for now; a custom MI bank is the real fix.

## Tools
- **synthfile 1.5** (Tribby): dumps all three formats and plays them under GNO/ORCA. Its C source is our reference implementation.
- **midi2gs**: SMF → sequence converter. Its output must be retyped to `$D5`/`$0001`. [GL] synthfile's `GSStuff.h` mentions `midi2gs.c`, so C source existed; we haven't located it (a cross-check candidate).
- **MidiMate** (1990, Lindsay Hough): SMF (format 1 only) → synthLAB converter.
- **MIDI Surgeon** (GS+ magazine): converter and editor.
- **CiderPress II** (`vendor/cp2/cp2`): extracts and adds files on ProDOS images with file types.

## IIGS test results (2026-11-06, GSSquared, `just emu-synthlab`, COMBO bank)
- synthLAB opens our `MInnn.SEQ` files from `Seq.and.Instr` and plays them; it loads COMBO.BNK/.WAV from the same folder. It does **not** open a sequence by itself at startup; use File → Open.
- **Timing and tempo are correct.** Tempo 75 with unchanged 120-PPQN ticks is confirmed, and so is the half-note tempo field.
- Voice stealing is only a noticeable problem in sound 160 (16 simultaneous notes peak).
- A 32 MB BazFast hard-disk image (`just synthlab-disk`, System 6.0.4 merged from the boot disk + SystemTools1/3, plus Tool035) boots and runs synthLAB fine, and is far faster than floppies. GS/OS needs no special driver for BazFast; its generic SmartPort support handles it.
- **The first drum mapping was poor.** See "Drum kits" below.

## Drum kits [DATA]
- A kit is an ordinary instrument whose Gen-1 TopKey zones each play a different one-shot sample (`OscConfig` 2). **Within a zone the sample is pitched by the key**, so each zone has a narrow range of keys where it sounds right.
- Stock kit zones (Gen 1), as TopKeys + 1 under the ERS's rule (on the DOC each zone ends one key lower, and the next starts at the TopKey: COMBO Drum Kit 1 is Kick 0–47, Snare 48–55, Toms 56–71, Cymbal 72–77, Hi-hat 78–83, Rim 84–126):
  - COMBO Drum Kit 1: Kick 0–48, Snare 49–56, Toms 57–72, Cymbal 73–78, Hi-hat 79–84, Rim 85–127.
  - COMBO Drum Kit 2: Toms 0–48 (+ Kick on B), Snare 49–56, Rim/Toms 57–72, Cymbal 73–78, Hi-hat 79–84, Cymbal/Rim 85–127.
  - SYNTH Drum Kit 3: Kick 2 0–48, Snare 2 49–56, Toms 2 57–72, Clap 73–78, Hi-hat 2 79–96.
- **Apple's own kit usage** (`SYNTH.SEQ`, channel 0 = Drum Kit 3, note-on counts): 43 ×120 (kick), 52 ×123 (snare), 60 ×6 (tom), 77 ×30 (clap), 85 ×291, 87 ×162, 89 ×3 (hi-hat). These are the best-known-good keys. **All are 36 or above**, and none is at a TopKey (48, 56, 72, 78, 96); 77 is the top key of the clap zone under the DOC's rule (73–78 by the ERS, 72–77 on the DOC).
- The stock kits have no conga, bongo, claves, cabasa or agogo samples. MI1 uses those heavily: side stick 676 hits, congas 1207, claves 422, cabasa 188.
- **COMBO Drum Kit 1 by ear** (user audition of `AUDIT00.SEQ`, 2026-11-06; raw notes in `docs/midisynth-drum-audition-notes.md`). Audition key = 28 + (measure − 2) × 4 + (beat − 1).

  | heard | measure:beat | keys | decoded zone (wave name) |
  |---|---|---|---|
  | kicks | 2–6 | 28–47 | 0–48 "Kick" |
  | hard snares | 7–8 | 48–55 | 49–56 "Snare" |
  | toms, low → high | 9–12 | 56–71 | 57–72 "Toms" |
  | ride | 13:1–14:2 | 72–77 | 73–78 "Cymbal" |
  | open hat (first heard as "a poor crash") | 14:3–15 | 78–83 | 79–84 "Hi-hat" |
  | closed hat (re-listen) | 16:1 | 84 | 79–84 "Hi-hat" (top) |
  | unrecognisable | 16:2–20 | 85–103 | 85–127 "Rim" |

  - The zone boundaries are exactly one key below the decoded TopKeys + 1: key 48 was already a snare, 56 a tom, 72 the ride, 78 the open hat. That is the DOC's rule (a zone takes the keys below its TopKey), found on 2026-11-21; at the time it read as "to within a key". So the "closed hat" at 84 is the bottom key of the Rim zone, not the top of the Hi-hat zone. (The COMBO drum map in midisynth.toml keeps key 84 for closed hats: it's what was heard.)
  - **Hats:** the "Hi-hat" zone is open hat for most of its range and closed hat at its top key (84). That matches Apple playing hats near the top of the zone (85–89 on Kit 3). **The kit has no crash** (the top of the ride/"Cymbal" zone, 78, stands in) and no rim/side stick (the "Rim" zone, 85+, is unusable).
  - Drum Kit 2 (`AUDIT09.SEQ`) hasn't been auditioned yet.
- `just midisynth-drum-audition` builds `AUDITnn.SEQ` (nn = kit slot). It plays one hit per beat across a key range, so synthLAB's measure:beat counter identifies the key. `build/monkey/seq/AUDITnn.txt` lists measure:beat → key.

## Measured: how MIDI Synth drives the DOC (2026-11-06, `just midisynth-tunetest` + `just docscope`)
Measured in GSSquared by playing `/synthLAB/Tune/TUNE.SEQ` and sampling the Ensoniq oscillator state through gs2-mcp (`src/migs/gs2client.py`). Log: `build/monkey/disks/docscope.jsonl`.
- With MIDI Synth running, **all 32 oscillators are enabled**, so the DOC rate is 894 886 / 34 ≈ **26 320 Hz**. Before MIDI Synth starts, 1 oscillator runs at 298 295 Hz.
- **Each note uses 4 oscillators** (Gen 1 A/B, Gen 2 A/B), all with the same frequency register.
- DOC rule (GSSquared `ensoniq.cpp`): the address is `acc >> (9 + res − size)`, and `acc += freq` per sample. So **one pass through the wave = rate × freq / 2^(17 + res) Hz**, and **bytes per second = rate × freq / 2^(9 + res − size)**.
- **Frequency register:** A4 at octave 4 = **2197** (≈ 1098.5 × 2^(oct − 3)). Semitone + fine scale it by 2^((semi + fine/64)/12) (measured ×1.5428 for +7 semi, +32 fine). One octave per 12 keys, exactly.
  - So a **single-cycle wave plays in tune at record octave 4** with semi = fine = 0. synthLAB's manual says "octave 3", probably its display offset.
- **Resolution rule** (experiment 2, `TUNE2.SEQ`, A4 at octave 4, freq 2197):

  | size code (bytes) | res | one pass | bytes/s |
  |---|---|---|---|
  | 1 (512) | 0 | 441.2 Hz | 225 879 |
  | 2 (1K) | 0 | 441.2 Hz | 451 758 |
  | 3 (2K) | 3 | 55.1 Hz | 112 940 |
  | 4 (4K) | 4 | 27.6 Hz | 112 940 |
  | 5 (8K) | 5 | 13.8 Hz | 112 940 |
  | 6 (16K) | 6 | 6.9 Hz | 112 940 |
  | 7 (32K) | 7 | 3.4 Hz | 112 940 |

  - Sizes 0–2 (256 B–1 KB) use **res 0**: *single-cycle mode*. The whole wave is one cycle, in tune at octave 4.
  - Sizes 3–7 (2 KB–32 KB) use **res = size**: *sample mode*. A constant byte rate, independent of size.
  - Single sine cycles in sample-mode waves sound like a soft swoosh or thud, as expected (heard in the test).
- **Unified playback formula:**
  - `bytes/s = (26320 / 512) × freq × 2^(size − res)`
  - `freq = 2197 × 2^((key − 69)/12 + octave − 4 + (semi + fine/64)/12)`
  - `res = 0 if size ≤ 2 else size`
- **Tuning a sample** recorded at Rs bytes/s with pitch p Hz, so it plays in tune at every key: solve `octave − 4 + (semi + fine/64)/12 = log2(Rs × 440 / (p × 51.406 × 2197 × 2^(size − res)))`.
  - The octave range 0–6 limits this. In sample mode it needs **Rs/p ≥ 16** (at least 16 bytes per cycle).
  - Keep the played byte rate below the 26 320 Hz DOC rate, or bytes are skipped (aliasing).
- `vol` is 109 for a full-volume (127) oscillator at velocity 100, and 16 for our "silent" Gen-2 copies, so volume 0 isn't fully silent.

## Voice pressure: what makes MIDI Synth steal notes (2026-11-06)
- **Symptom** (MT32 profile, MI160): sustained notes dropped out one by one by measures 9–10, although the music didn't sound dense.
- **Cause:** a voice is freed only when **both** generators' envelopes reach 0 (ERS p.16), not at note-off. MIDI Synth then steals the *least noticeable* voice, apparently the quietest. That made sustained notes idling at their sustain level (organ ≈ 39) lose to loud-but-inaudible tails. `just midisynth-voices` (src/migs/midisynth_voices.py) replays each sequence against the bank's envelopes to estimate this.
- **What held voices,** in order: slow release and decay tails (marimba held 0.13 s median, but busy ~3× longer); drum voices kept until note-off (MT-32 drums ignore note-off, so MI1 holds them); a "silent" Generator 2 whose envelope sat at 127 until note-off; drum kits that lasted the whole sample.
- **Fixes:**
  - the converter gates rhythm notes to ≤ 50 ms (`DRUM_GATE_SECONDS`; both profiles);
  - Generator 2 gets an all-zero envelope;
  - decaying instruments reach 0 where the MT-32 sound falls below −20 dB;
  - release ≤ ~0.18 s (rate ≥ 20);
  - drum kits decay to 0 within ~0.28 s, and are grouped by sample length (short sounds in Kit A).
- **Result** (MT32 profile, share of song time with > 7 busy voices):

  | | MI150 | MI160 | MI161 | MI162 | others |
  |---|---|---|---|---|---|
  | before | 100% | 93% | 96% | 67% | 21–94% |
  | after | 25% | 44% | 16% | 15% | 0–24% |

  Held notes alone (no tails) exceed 7 voices for 23% of MI160, so that song needs musical thinning on top of this.

## Custom MT-32 bank: MI1 (`just mt32bank`, config/games/monkey/mt32sounds.toml, src/migs/mt32bank.py; Munt rendering in munt.py, analysis in audio.py, DOC RAM placement in docram.py)
- **Why one shared bank:** a game port can't stop to load banks between songs. The bank is loaded once and every sequence references `MI1.BNK`.
- **Effects reserve:** `reserve_pages` (16 = 4 KB) keeps DOC pages free at the top for game sound effects, which MIDI Synth's generator 7 plays from the same 64 KB.
- **Slot layout:**
  - Slots 0 and 9 are drum kits.
  - Slots 1–8 and 10–15 hold 14 melodic sounds. The 22 MT-32 programs MI1 uses are merged onto them (`covers`).
  - The `mt32` export profile converts the **MT-32 MIDI**, so it maps MT-32 programs and rhythm keys directly, via the generated `MI1.map.toml`.
- **Sampling:** each sound is rendered through Munt with MT-32 reverb level set to 0 (SysEx `10 00 03 00`), at velocity 100, CC7 = 100.
- **Melodic instrument** = OscConfig 3, i.e. osc A plays the attack once, then osc B loops:
  - the **attack**: the first ~120 ms, ending at a rising zero crossing, **flattened** (divided by its RMS contour) and resampled to 2 KB (~16.8 kHz);
  - the **loop**: one sustain period, averaged over 4 cycles and band-limited to 256 B (single-cycle mode). The loop is tuned to the MT-32's measured pitch, so it matches the attack;
  - **MIDI Synth's envelope** is fitted to the MT-32's RMS contour (rise time, levels at +0.15 s and +0.6 s, sustain level, release time) using the ERS rate table;
  - **volume** comes from the relative MT-32 loudness.
  - The MT-32 renders were in tune to within a few cents of A440. For inharmonic sounds (Xylophone, Taiko) the period search falls back to the nominal pitch.
  - **Munt quirk:** `mt32emu-smf2wav` drops leading silence, so a note scheduled at 0.5 s starts at 0.0 s in the WAV. The note-off is therefore at onset + hold. (Getting this wrong first gave release rates of 13 s and notes that rang on after Stop.)
  - **Release is capped short** (rate ≥ 20, ≈0.18 s full scale): stopping playback (All Notes Off) sends every voice to Release 1, and long tails cause voice stealing (see "Voice pressure"). Envelope levels are averaged over ±50 ms (the organ tremolo misled single-point reads).
- **Drum zone** = a one-shot (OscConfig 2). Its sample rate is chosen so the trimmed sound fills its power-of-two wave (6 kHz floor; longer sounds are cut, with a fade). Keys that share a sample (toms, hi/lo bongo, conga, agogo) are pitched by an offset measured from the Munt renders (log-frequency spectrum correlation).
- **Kit key layout:** a wave is only in tune where its tuning fits octaves 0–6. Higher keys need faster playback, so slow, small waves need low keys: `max key = 69 + 12 × (log2(rate/B0) − (size − res) + 4)`. Zones are laid out in order of that limit, **from key 36 up** (`mt32bank.kit_layout`, since 2026-11-21), each zone's TopKey one above its highest key. A wave too slow for its home key is resampled faster, so it holds less of its sound: in MI1's shared bank Bongo (6000 → 7266 Hz), Mute Conga (6000 → 7698) and Closed Hat (6901 → 8156), all 1 KB single-cycle-mode waves.
  - **Until 2026-11-21 the drums sat on keys 0–23,** with each TopKey at a zone's top key. On the DOC that was doubly wrong: a key below 36 sounds 1–3 octaves higher, and a hit at a zone's TopKey plays the next zone's wave. So MI1's kit hits played the wrong sample, mostly about 36 semitones (8×) too fast, and their decays were instant ("Measured: keys outside 36–96 and TopKeys").
- **Budget (first build):** 237 of 238 pages (pages $00–$01 metronome, 16 reserved). Melodic ≈ 34 KB, drums ≈ 26 KB, plus one silence page used by the muted Generator-2 oscillators.

## Stock instruments: how they use the 4 oscillators [DATA] (2026-11-13)
Decoded from every named instrument in the 5 stock banks (`vendor/synthlab/*.BNK`, wave names from the matching `.WAV` tables). **Every instrument uses all four oscillators**; none leaves Generator 2 silent. The recipes:
- **Attack, then a detuned chorus body** (Synth Lead, Trombones, Hammond, Slap Bass, Chiff Flute): Gen 1 OscConfig 3 (4–8 KB attack, then a 512 B loop); Gen 2 OscConfig 0 with the loop on both oscillators, fine-tuned +2 to +8 /64 semitone (3–12 cents) apart. Gen 2's attack is often slower (rate 21 vs 31), so the chorus fades in behind the attack.
- **The same sound twice, slightly detuned** (Pan Flute, Trumpet, A Bass, E. Piano, Guitar, Flute): Gen 2 repeats Gen 1 at +2 to +8 /64.
- **Two sounds with their own envelopes:** Glass (a decaying bell on Gen 1, a slowly swelling organ on Gen 2, attack rate 14), Brass (Gen 2 swells 68/22 → 108/28), Orchestra (strings + bassoon), E. Piano swell (adds an organ wave).
- **Octave layers:** Pipes (Gen 2 an octave up), Steel Piano, Accordian.
- **Chorus inside one generator:** Voice, Analog Str, Clarinet, Accordian: OscConfig 0, A and B on the same small wave with B detuned.
- **Multi-sampling on Gen 1:** Piano 7 zones (8 KB attacks), Bassoon 7, Voice 6, Clarinet 4. Gen 2 mostly has a two-zone template (TopKey 89, then 127), often with a leftover filler wave (Kick, Hpsd, Pan) in the top zone.
- **Drum kits:** A and B play the same sample, detuned or at different volumes; Gen 2 layers the kick and snare zones.
- Release 1 rates are 9–22; Velocity Gain is 0 everywhere except Pipes (3).

This matches the MT-32's structure (up to 4 partials per timbre, in two pairs, each with its own pitch and envelope). Plan: `plans/midisynth-port.md`.

## Estimated: voice stealing at more than 7 voices (2026-11-13)
`midisynth_voices.report` with `VOICES` set to 7, 10 and 14 (mt32 profile, MI1 bank), share of song time needing more voices: MI160 44% / 15% / 1%; MI150–152 22–25% / 4% / 0%; every other song ≤ 21% / ≤ 4% / 0%. Stock MIDI Synth can't exceed 7 (4 oscillators per voice, fixed in Tool035); 14 would need 2-oscillator voices, i.e. a patched tool (`plans/midisynth-port.md`, phase 4).

## MSPLAY: a disk that boots straight into a MIDI Synth player (2026-11-13)
`just msdisk` builds `build/<game>/disks/<prefix>.MS.PO` (4 MB now); `just emu-ms` boots it. Source: `src/iigs/msplay/msplay.s` (Merlin32, `just fetch-merlin32`, `just msplay`).
- **Start-up:** GS/OS launches `*:System:Start` (an S16 file) after start-up; System 6.0.4's own `Start` is its launcher. MSPLAY is put there, so no Finder loads. It reaches its song list in under 4 s on BazFast at 7 MHz.
- **The least of System 6.0.4 that runs MIDI Synth,** found by bisecting in GSSquared:
  - ProDOS, `Start.GS.OS`, `GS.OS`, `GS.OS.Dev`, `Error.Msg`;
  - `FSTs/Pro.FST`, `FSTs/Char.FST`;
  - `Drivers/AppleDisk3.5`, `Drivers/Console.Driver`;
  - `System.Setup/Tool.Setup`, `Resource.Mgr`, `TS2`, `TS3`;
  - `Tools/Tool035` (from the synthLAB disk).
- **What each missing piece does:**

  | left out | GS/OS stops with |
  |---|---|
  | `AppleDisk3.5` | "Apple Disk 3.5 requires AppleDisk3.5 driver" |
  | `Tool.Setup` | error $0044 loading TOOL.SETUP |
  | `Resource.Mgr` | error $0046 |
  | `TS2` | "Could not load setup file: TS2" |
  | `Console.Driver` | error $0010 "while trying to run the next application" |
  | `Char.FST` | GS/OS System Error $0064 at $00D85F |

  Not needed: the Finder, `Desk.Accs`, `CDevs`, `Fonts`, `Sys.Resources`, P8, the 5.25 driver, and the other RAM tools.
- **The player** starts the Tool Locator, Memory, Misc and Sound tools, then `LoadOneTool(35)`, `MSStartUp`, and plays as synthfile's `LoadAndPlay` does (above).
  - It loads a sequence's bank and waves only when the sequence names a different bank, so a shared bank loads once and per-song banks load per song. Changing folder clears the remembered bank (fixed 2026-11-21, confirmed working by the user on the emulator): per-song banks have the same file names in every folder (MI150.BNK), so after a folder change the first song played the previous folder's bank.
  - The `EndSeq` call-back marks the end of a song. Songs that loop in the game play again from the start, as in the NTP builds.
  - Its song list comes from `MSPLAY.IDX`, written by `msdisk` (`src/migs/msdisk.py`): folders, files, titles, lengths, loop flags.
  - Keys: Up/Down choose, Return play, Space/Esc stop, Tab/Left/Right change folder, L turns looping off and on.
- **Mailbox:** find "MSPLAYMB" in memory (gs2-debug `find_mem`, bank 3 in GSSquared). The words after it are cmd, arg, state, folder, song, seconds, error, plays and banks loaded.
  - Commands: write arg, then cmd = 1 (play song arg of the current folder), 2 (stop), 3 (choose folder arg), or 4 (looping off/on = arg).
  - State: 0 stopped, 1 playing, 2 loading, 3 error, $FFFF failed at start-up.
- **Merlin32 pitfalls:**
  - Operands `0,x` and `0,y` assemble as direct page. Write `!0,x` for absolute.
  - The assembler tracks `mx` in source order, so a branch target that runs with 8-bit registers needs its own `mx %10` line.

## Per-song banks (2026-11-13)
`just msbanks` (`src/migs/msbank.py`) builds every `per_song` profile in the game's `midisynth.toml` into `build/<game>/seq/<profile>/` (MInnn.SEQ, .BNK, .WAV). These profiles go on the MS disk beside `Shared.Bank` (the `shared-bank` profile, renamed from `mt32` on 2026-11-21, folder `MT32` before; build directory `build/<game>/seq/shared-bank`) and `Stock`. The profiles built on `best`: `best-thin` (folder Best.Thin, "Thinning to 7 voices"), `best-stereo` (Best.Stereo, "Stereo"; the default) and, until 2026-11-21, `best-real` (now folded into `best-stereo`; "Measured: the DOC volume MIDI Synth writes").
- **What a song's bank holds:** the song's sounds only, one slot per MT-32 program with no merges. Each is sampled at its median key in that song, capped at key 90: above that, even a 26 kHz attack needs a tuning below octave 0. The shared spec's drum entries are kept, cut to the keys the song plays.
- **Size:** MI1's banks use 70–130 of 238 pages, against 237 for the shared bank.
- **`Song` design:** the shared bank's instruments. Generator 1 plays the whole sound; generator 2 is silent.
- **`Pairs` design:** all four oscillators.
  - Generator 1 plays MT-32 partial pair 1-2, and generator 2 pair 3-4. Each pair is rendered alone, and gets its own attack, one-cycle loop, envelope and volume.
  - A one-pair timbre splits into its two partials, unless they are ring-modulated.
  - A part more than 30 dB below the loudest is left out.
  - Each loop is tuned to its part's measured pitch, so partials the MT-32 detunes against each other beat on the IIGS too. Basis: docs/mt32-rom.md.
  - In MI1, 42 instruments over the 16 songs use both generators.
  - **`Best` design:** per instrument, whichever of `single` and `pairs` scores closer to Munt. The score is docsim2, mod weight 1 and live 0.2, as for NTP, over the sampled key and the song's quartile keys; each note is rendered offline by `src/migs/midisynth_render.py`, its level matched to Munt's.
    - MI1 scores (2026-11-13, 62 instruments over 16 songs): pairs beats single by more than 0.25 dB in 18 and loses in 13; there are 15 ties (single-partial sounds). `best` averages 0.39 dB closer than `single`.
    - Largest gains: Syn Brass4 −3.2 dB, Taiko −2.7, Elec Org 2 −2.6, Ice Rain −2.6, Str Sect 3 −1.5, Pipe Org 2 −1.2.
    - Largest losses for pairs: Sax 1 +3.5 dB (a ring pair, plus a pair of two PCM partials 56 cents apart that one loop can't hold), Trombone 1 +2.9 in one song, BottleBlow +2.2, Marimba about +0.5 everywhere.
    - These scores pick candidates; listening decides (docsim2 was checked against listening for NTP, not yet for MIDI Synth).
    - MI153 on the DOC: generator 2's loop runs about 7 cents below generator 1's (freq 980 against 984); the ROM detunes the Pipe Org 2 pairs by 5 cents.
  - **Seen on the DOC** (MI160, Elec Org 2): each voice runs four oscillators. Generator 1 plays its 2 KB attack, then its loop; generator 2 plays its own attack, then its loop an octave up. The measured interval is about 6 cents flatter than the partials' pitch fields give; not yet checked.

- **Heard (the user, 2026-11-20, GSSquared, `just emu-ms`):**
  - BEST against SONG: BEST is closer to the MT-32 "mostly"; its attacks sound "a little rougher".
  - SONG (a bank per song) against MT32 (the shared bank): the per-song bank is better ("definitely").
  - Voice stealing: "so, so many" dropped notes. That led to the thinning below.
  - No loop buzz or ticks heard on PAIRS so far.
  - Not yet heard: PAIRS against BEST on Sax 1 and BottleBlow (MI163 has both; MI162 has the most BottleBlow).

## Thinning to 7 voices (`thin = true`, profile `best-thin`, 2026-11-20)
`src/migs/msthin.py` plans the voices offline, so MIDI Synth never has to steal. It replays each sequence against its bank's envelopes, with the same model as `midisynth_voices`.
- **First version (2026-11-20), replaced the same day:** it chose by cost (held time removed × velocity × role weight). Heard (the user): "the bass still gets interrupted pretty often". The build logs showed why: it ended held bass notes whenever that looked cheap (MI162: all 99 of its early endings were lines).
- **Rules now (NTP's, docs/ninjatrackerplus.md "Track allocation"):**
  1. **One note per key,** as on the MT-32: striking a key that's still sounding ends the old note. MI1 sends 0–51 such strikes per song. A drum hit ends the same drum's previous hit.
  2. **A line's next note ends its own previous note** if that's still held. Bass lines overlap by a few ticks.
  3. **A release gives way** when a note needs an eighth voice. Its note-off moves earlier, just far enough for the release to be over in time. That's NTP's steal of a release, which MIDI Synth can't do itself. NTP's order: a release already silent, then one from a part with more than 2 notes sounding (`steal_protect`), then the quietest, then the one nearest its end.
  3a. **MIDI Synth's lag** (2026-11-21, `FREE_LAG_S` = 20 ms): a voice the envelope model freed less than 20 ms before still counts. When it makes an eighth voice, its note-off moves 20 ms earlier (the last of a tail that is nearly over), or, if the note is too young for that, it counts as free and the risk is taken. It never drops a note or ends a held one. Why: "Measured: steals and release tails on the DOC", "MIDI Synth's lag".
  4. **Nothing releasing: the new note is dropped,** unless it belongs to a part of at most 2 sounding notes, or is a drum. Then a held note of another part ends early instead, never a line's or a drum's. Taken first: a part of more than 2 notes, then a 2-note part, then a part's only note (often the tune) last; within a part, inner before bottom before top; then the quietest. NTP rarely gets this far, with its 15-odd tracks. With 7 voices, MI160 often fills them with parts of one or two notes: a 2-note organ chord, Marimba, Panpipes, Xylophone and two drum hits. Its bass was dropped 62 times until this rule took from 2-note parts too.
- **MI160's opening (2026-11-22).** User: "some dropped / stolen notes at the very beginning when it doesn't seem like we have an overwhelming amount of polyphony". In `pairs-hybrid`, the thinner dropped the Marimba tune's 3rd, 4th and 5th notes (4.50, 4.63 and 5.71 s). The 7 voices held:
  - Elec Org 2's 4-note chord (held 20 s);
  - a Panpipes note (held 10 s);
  - Marimba's earlier notes. The MIDI holds them 4.5–4.7 s, pedal-style, although they fade 12–20 dB within a second or so.

  Rule 4 dropped each new note, because its part already had 2 sounding. Changes:
  - *2b, a faded held note gives way* (`FADED_DB` = 12): before rule 4, a held note at least 12 dB below its own peak (envelope level × velocity) ends, the most faded first. Drums are excepted.
  - *4b, a bigger chord gives way:* any part's new note may end a held note of a part sounding at least as many notes as its own would, so the organ pad gives an inner note to Marimba's third.
  - *4a, a decaying part ends its own quietest held note* (`SAME_PART_DB` = 3) before its new note is dropped. A sustained chord's notes are level, so it still drops there.
  - Rule 2 only for a real legato overlap (held ≤ `LEGATO_S` past the next note-on). Marimba counts as a line, and its next note was ending a note held under it after 0.13 s.

  Result: MI160's first 12 s drop nothing. The organ chord loses its inner note at 4.48 s, and the arpeggio's 4th note (8 notes for 7 voices) ends a 0.25 s-old Marimba note. Over all 16 songs, 973 → 932 notes dropped (MI160 440 → 427, MI152 61 → 50, MI159 15 → 8; MI151 12 → 14, MI165/167 +1). Held time cut rises 63 → 83 s in MI160 and 12 → 24 s in MI159, since pads give up inner notes rather than the tune losing notes.
- **On the DOC** (`midisynth-stealcheck 160 pairs-hybrid`, 2026-11-22): 2 notes dropped (`pairs-rom-attack`, before this: 46), 3 held notes taken (6), 10 releases taken (28), 5 Marimba notes cut short with the voice left idle (23). The earlier report's 6 dropped notes at 18.0–19.1 s were the sampler stalling for 1.36 s on the host. The steal check now counts notes in a frame gap (frames over `GAP_DT` = 5 sample spacings apart, `frame_gaps`) as unseen. The cut-short Marimba notes are voices MIDI Synth ended itself before the model frees them, probably the quiet sustain (level 13 × velocity) rounding to 0. Not heard yet.
- **Leads kept whole (2026-11-22; the trial `thin_leads`, profile `hybrid-leads`, promoted the same day to every thinned profile: user, "I think this is an improvement, let's keep it").** Heard in `Pairs.Hybrid` MI160 (the user): "melody notes and bass notes were interrupted far too often. those two should essentially never be interrupted", and "in some songs the lead is a duet, which should also be preserved".
  - Causes in MI160:
    - a lone organ-pad note counted as a "small part", so it could end a held Panpipes note: 23 times;
    - the bass was dropped 30 times, mostly on beats where the chord and drums are struck 10–20 ms before it. They take the voices first, and a note only just started can't be ended in time.
  - **Lead** = a line, or a part whose notes start with none of their own still audible (above −12 dB of peak, `LEAD_AUDIBLE_DB`) at least 50% of the time (`LEAD_ALONE`). A duet also counts: a part whose notes start with at most one of their own audible at least 90% of the time (`LEAD_DUET`), with at least 8 notes (`LEAD_MIN_NOTES`). MI1's duets: MI162's Xylophone and MI168's Fr Horn 1 (100%). The next highest non-lead part is MI151's organ at 77%. The build log lists each part's two shares and its leads.
  - Other parts never take a lead's voice, except a release tail faded 12 dB below its peak. A drum hit may shorten any lead's release.
  - A lead's note takes, in order:
    1. another part's release;
    2. its own part's faded note;
    3. another part's held note;
    4. a note of another part struck less than 30 ms before it (`ONSET_S`), which is then dropped;
    5. a lead's release;
    6. a drum hit.

    Only after all of those is it dropped.
  - **Estimated** (all 16 songs, against `Pairs.Hybrid`):
    - dropped notes 932 → 1269, and dropped drum hits 139 → 400. MI162 (80 → 199) and MI165 (0 → 42) count every pitched part as a lead;
    - MI160: bass, Xylophone, Panpipes and Fantasy lose nothing; the organ pad loses 336 of 642 notes, Marimba 204 of 550.
  - **On the DOC** (`midisynth-stealcheck 160 hybrid-leads`): 0 notes dropped. MIDI Synth itself still takes 3 held Xylophone notes (0.36, 0.14 and 0.04 s lost) and 2 bass release tails (0.03–0.04 s).
  - **Status:** heard in `Hybrid.Leads` as an improvement, and promoted. msthin's `keep_leads` (default on) can turn it off.
  - **Cost on the IIgs:** none (offline; fewer notes).
- **Drum hits last their own samples** (`msbank.sharp_kits` + `drum_seconds`). A kit has one envelope, which decays over its longest sample at the same rate as its release. So every hit held its voice that long, and a note-off couldn't shorten it. With thinning, kits stop at note-off (release rates 31), and each hit's note-off falls where its own zone's sample ends.
- **Line** = a slot where at least 85% of notes start alone, ignoring overlaps under 60 ms. Without that allowance MI162's bass counted as alone at only 36% of its notes, not 96%.
- **MI1, estimated (2026-11-21):** every song stays within 7 voices. Before thinning, 0–35% of each song's length was over the limit. Notes dropped: 0–5% in most songs. MI160 drops 308 of 2727, mostly inner (175) and bottom (88) chord notes, plus 19 bass notes. MI162 drops 210 of 1164, including 92 drum hits; its rhythm part alone reaches 7 notes at once.
- **Status:** a trial, `Best.Thin` beside `Best`. The second version hasn't been heard yet. On the emulated DOC it doesn't steal pitched notes in MI160, MI162 or MI163 ("Measured: steals and release tails on the DOC"); since the key fixes of 2026-11-21 its kits sound longer and it loses a few short pieces of held notes (same section); rule 3a removed most of those the same day.
- **Cost on the IIgs:** fewer notes for MIDI Synth to play, so no extra CPU.
- **Tried and rejected (2026-11-28): shorter melody tails and late starts.** They were meant to bring back some of MI160's dropped notes. That song drops 591 of its 2727 notes in `hybrid-real` (Elec Org 2 326, Marimba 205). The drops were measured from the thinner's inputs, captured from msbank:
  - Of the 439 notes dropped at the end of the rules, 367 found a voice free within 60 ms (median 50 ms), mostly Kit A's 0.05 s hits ending. The other busy voices were leads (Xylophone, Panpipes) and release tails.
  - 176 organ or Marimba onsets lost every note. At only 17 of them did the other part keep 2 or more notes struck within 50 ms, so dropped whole chords weren't an unfairness between the two parts.

  Trials, each on `hybrid-real` (folders `Thin.Overlap`, `Thin.Late`, `Thin.Both`):
  - **`lead_overlap`** (the user: "for subsequent single notes to free their oscillators before the decay is completely up"): when a melody note (a lead or a line) is struck alone, the previous note of its part, if let go by then (within `LEGATO_S`), gets an earlier note-off, so that its voice is free 50 ms after the new note-on. Notes held under the tune were left alone. The first version cut those too, up to 1.5 s off a Panpipes note. Cost: Panpipes notes held a median 104 ms (49%) less, Marimba 73 ms (94% of its hold), BottleBlow 83 ms (25%), the bass 25 ms (10%).
  - **`late`:** a pitched note that would be dropped starts instead when the first busy voice is free (plus `FREE_LAG_S`), if that's at most 80 ms after its note-on and before its note-off. It keeps its note-off. In MI160, 303 notes started late (169 organ, 129 Marimba), a median 71 ms late. With a 50 ms limit only 16 did.
  - **Notes dropped, 16 songs:** 1246 in `hybrid-real` → 1117 (`lead_overlap`), 926 (`late`), 813 (both). MI160: 591 → 529 / 372 / 311. MI168: 71 → 57 / 37 / 25.
  - **Heard** (the user, the same day): "These both sound fairly bad." The overlap trim "wound up making some transitions between notes sound unnaturally staccato".
  - **Why:** the MT-32 plays every note with its own attack. A melody sounds slurred because the previous note's tail is still fading while the next note's attack rises. Cutting the tail opens a gap before each note. A real slur on MIDI Synth would hold one voice and bend its pitch: possible only for a part that never plays two notes at once, wrong for struck sounds, and it needs a pitch-bend range, which costs CPU. Like the pitch-bend LFO (`plans/midisynth-rom-all.md`, "Out of reach"), not pursued.
  - The code wasn't kept.

## Saw partials and low loops (trial `hybrid-loops` 2026-11-22; the default in every per-song profile since 2026-11-23)
Heard (the user): "the bass in voodoo lady sounds gross and bad" (MI165, Elec Bass1, `Pairs.Hybrid`). Measured offline (midisynth_render against Munt, dry, keys 33–39):
- **The octave partial played an octave too high.** Elec Bass1 is two synth saws: p1 at coarse 0, p2 at coarse +12, both at pitch keyfollow 16. Rendered alone in Munt, p2 sounds at the key's own pitch: harmonics at f0, 2f0 and 3f0 at 0, −1 and −5 dB. Munt's `TVP.cpp` (`calcBasePitch`) gives the reason: a saw starts one octave below its nominal pitch ("Sawtooth waves are effectively double the frequency of square waves"). `msbank.part_f0` took key + coarse, so generator 2's loop was cut at half its true period and played an octave up. The DOC note's 2nd harmonic was 6 dB above its fundamental (Munt: −2 dB). Its odd harmonics were missing (−65 dB). Its spectral centroid was 1070–1310 Hz against Munt's 330–480.
  - **Fix (`saw_period`):** a synth saw partial counts an octave lower in `part_f0`. A loop of two nominal cycles is seamless whichever octave the partial sounds at.
  - Other MI1 sounds with off-unison saw partials: Elec Org 2 (p2, p3 +12), Chorale (p1 +12), Fretless 2 (p2 +12) and Sax 1 (p2 +19).
- **Low loops stepped too slowly.** A loop is 256 bytes. At 55 Hz the DOC steps through it at 14 kHz, or 7 kHz for a two-cycle loop, below its output rate (26 kHz). Without interpolation, each byte is then held for one output sample or two, unevenly. Energy above 4 kHz: −34 dB of the note, against Munt's −61.
  - **Fix (`wide_loops`, `msbank.widened`):** a 256-byte loop is resampled (band-limited, periodic) to the power of two that steps at about the DOC rate at the song's lowest key for that sound, at most 2 KB. Results above 4 kHz: 1 KB −45 dB, 2 KB −46. The remainder is the 8-bit floor (the loops peak at 84–87 of 127).
  - The loop's size code and tuning now follow its length (`instrument`); for 256 bytes they are as before.
  - MI1: bass loops of 512 B–2 KB in every song. Elec Org 2, Marimba, Panpipes, Str Sect 3, Pipe Org 2 and Trombone loops grow to 512 B–1 KB. DOC RAM peaks at 135 of 238 pages (MI160).
- **Scores** (docsim2 distance against Munt, mean over the song's quartile keys, lower is closer; centroid in Hz, Munt's in brackets):

  | Song | Sound | before | with both fixes (trial `Hybrid.Loops`) |
  |---|---|---|---|
  | MI165 | Elec Bass1 (402) | −8.9 dB, 1271 Hz | −14.9 dB, 704 Hz |
  | MI150 | Acou Bass2 (212) | −8.0 dB, 603 Hz | −9.3 dB, 375 Hz |
  | MI162 | Fretless 2 (294) | −9.2 dB, 725 Hz | −9.7 dB, 671 Hz |
  | MI160 | Elec Org 2 (876) | −12.3 dB, 1314 Hz | −13.5 dB, 1254 Hz |
  | MI153 | Pipe Org 2 (1842) | −14.0 dB, 2283 Hz | −14.1 dB, 2050 Hz |
  | MI159 | Chorale | −11.0 dB | −11.0 dB |
  | MI163 | Sax 1 | −20.5 dB | −20.5 dB |

  Fretless 2 is still more than twice Munt's centroid. **Explained (2026-11-23): the 8-bit floor, not a pitch or loop fault.** With both fixes its harmonics 1–8 match Munt's within about 2 dB (MI162, keys 31, 36, 43); the excess is a flat floor above 2 kHz at −45 to −48 dB of the note (Munt: −54 to −64).
  - Its loops' high bins sit exactly at 8-bit rounding noise: −38.0 and −37.1 dB per bin measured, −37.9 expected for 1024 bytes. The loops already peak at 125–126 of 127 (generator 2's loop at 81, scaled with its louder attack). A centroid weighted by magnitude makes a flat floor look large on a sound this dark (over 99% of its energy below 500 Hz).
  - Shaped quantisation can't move it: the band the sound occupies is 17–40 of a loop's 512 bins, too few to absorb the error. A trial (rounding projected onto the low harmonics) changed the floor by −0.3 dB.
  - The attack adds images in its first 50 ms (above 8 kHz: −37 to −45 dB), as it is 2048 bytes stepped at about 17 kHz. A 4096-byte attack at the DOC rate lowered that by 5–11 dB at keys 31 and 36 but raised it 5 dB at key 43, which then steps faster than the output rate. Not adopted.
- **Status:** heard 2026-11-23 against `Pairs.Hybrid` (the user): "hybrid.loops is waaaaay better". Promoted: `msbank` cuts every saw part's loop at half its nominal pitch and widens low loops in every per-song profile; the flags `saw_period`/`wide_loops` and the profile `hybrid-loops` are gone. `hybrid_parts` still compares parts at their nominal pitch, as in the trial. **Cost on the IIgs:** none; only the wave data and tuning change. DOC RAM: up to 3 KB more per sound.


`src/migs/msstereo.py`, at the user's request ("reproduce some of the stereo imaging from the MT-32").
- **The MT-32's law:** each partial goes `panpot/14` to the left and the rest to the right (Munt `Partial.cpp`). Panpot = CC10 / 9 (`Part::setPan`), in even steps only, and high values are left (MT-32 sense). Parts that send no CC10 keep the power-on pan (`mt32.default_pan`). Rhythm keys take the rhythm setup's panpot per key from the control ROM; MI1 sends no SysEx.
- **MI1 never moves a channel's pan within a song**, so a fixed pan per instrument loses nothing.
- **How an instrument is placed:**
  - *Generator 2 silent* (`single`, kits): generator 2 becomes a copy of generator 1 (same envelope and waves). Generator 1 goes left at `left` × its volume, generator 2 right at the rest. The mono sum is unchanged in a linear DOC, and the voice frees when it did. Kit zones each take the hit-weighted pan of their rhythm keys.
  - *Pairs* (generators play different partials): all left, all right, or one generator per side, whichever is nearest. Volumes are unchanged.
- **Needs a stereo card,** or GSSquared, which mirrors one side to both when every running oscillator is on it (docs/ninjatrackerplus.md). A stock IIgs is mono.
- **Open:**
  - the real DOC's non-linear volume makes the split halves quieter than linear (the trial `best-real` remaps for it: "Measured: the DOC volume MIDI Synth writes", next section);
  - whether MIDI Synth writes the Stereo field to the oscillators' channel bits as the ERS says (to check with docscope);
  - generator 2 now plays in `single` instruments, so MIDI Synth updates two envelopes per voice. CPU cost unmeasured.

## Pairs kept together (`pairs_together = true`, trial profile `pairs-together`, 2026-11-22)
**Retired 2026-11-22** (user, after hearing `Pairs.Hybrid`: "does sound better"; prune the trials): the profile and its folder are gone. The code stays (msbank `--pairs-together`).

- **Why:** user, 2026-11-22, after hearing MI158's Marimba split by side: "sometimes having generators split across channels sounds deeply weird. I'm pretty sure that's what I was hearing in 162." A split `pairs` instrument puts generator 1 (partials 1-2) in one ear and generator 2 (partials 3-4) in the other. In Munt every partial of a centred sound is in both ears. So a part that Munt hides under the fundamental, like Marimba's PCM 51 at +27 st, plays alone in one ear.
- **What:** `msstereo.place(together=True)` for every `pairs` instrument (msbank `--pairs-together`): both generators on the nearer side. An instrument exactly at the centre (left share 0.5) takes the side `msbank.stereo_bank` gives: left, right, left… in slot order. MI1's pans are all in the MT-32's even steps (0.43 or 0.57 near the centre), so none is exactly central and every sound takes its nearer side. Kits and `single` instruments are unchanged (their two generators are copies, which keeps them central).
- **Also:** beating pairs (the organs) now stay together, because every pairs sound does. No per-song profile has had `keep_beating` set.
- **Lost:** a near-centre sound now sits wholly on one side, so the stereo image is narrower than the MT-32's. Mono (a stock IIgs) is unchanged.
- **Cost on the IIgs:** none. Only the wavelists' Stereo fields change, with the same oscillators and envelopes.
- **Status:** a trial on top of `pairs-rom-attack` (ROM attacks, dry, ROM loops): folder `Pairs.Together` on `MI.MS.PO`. Not heard.

## Design per sound (`per_song = "hybrid"`, trial profile `pairs-hybrid`, 2026-11-22)
- **Why:** `pairs-together` narrows the stereo image (user: "the loss of stereo imaging is a bummer"). A blend (each side 60/40 of both generators) can't be played: the DOC can't pan, and MIDI Synth has one Stereo field per wavelist, so a generator's two oscillators share a side. A blend would have to be baked into the waves, under the wrong generator's envelope. So the user chose a design per sound (2026-11-22).
- **Measured first** (`msbank.alone_db`: docsim2 distance, RMS-normalised, of each generator alone against the whole timbre, both Munt dry renders at the slot's key; lower is closer). MI1's 2-generator `pairs` sounds:
  - *lopsided:* one generator 14–27 dB quieter. The loud one alone is close (−13 to −37 dB) and the quiet one far off (−0.6 to +4 dB). These are Marimba, Fantasy, Vibe 1, Trombone 1/2, Fr Horn 1, Sax 1, BottleBlow, Violin 2 and Shakuhachi, plus Ice Rain (9.6 dB apart). Split, the quiet one is the odd lone tone in one ear.
  - *balanced and beating:* Elec Org 2, Pipe Org 2, Str Sect 3, Syn Brass4, Fretless 2 (both −5 to −20 dB).
  - *balanced, not beating:* Elec Bass1 only (−13.6 and −17.1 dB).
- **Rule** (`msbank.hybrid_parts`, `ODD_ALONE_DB = −10`):
  - Generators that beat (`beats`) stay pairs, on one side.
  - Either generator alone above −10 dB: `single` (the whole sound in generator 1, copied to generator 2 by msstereo, so it pans as the MT-32 does). The exception is a sound with a ROM attack, which stays pairs, on one side.
  - Otherwise split pairs.
- **What MI1 got** (`build/monkey/seq/pairs-hybrid/build.log`, slots over the 16 songs):
  - `single`: BottleBlow ×3, Fantasy, Ice Rain, Sax 1, Taiko, Violin 2;
  - split pairs: Elec Bass1;
  - pairs on one side, beating: Elec Org 2 ×10, Trombone 1 ×4, Fr Horn 1 ×2, Trombone 2 ×2, Vibe 1 ×2, and Fretless 2, Pipe Org 2, Shakuhachi, Str Sect 3, Syn Brass4 ×1 each;
  - pairs on one side, ROM attack: Marimba ×8.
  Several beating sounds are lopsided too (Trombone 1/2, Fr Horn 1, Vibe 1, Shakuhachi). Their quiet partner is 14–26 dB down, so the beating is shallow. `single` would centre them but lose it: not tried.
- **Lost:** the `single` sounds lose their quiet partials' own envelope and loop (baked into generator 1's, 14–27 dB down).
- **Cost on the IIgs:** the same voices, two generators each. The `single` copies run generator 2 as `single` profiles do. Stereo fields and waves differ. Voices not re-checked on the DOC (`midisynth-stealcheck`): unmeasured.
- **Status:** a trial on `pairs-rom-attack` (ROM attacks, dry, ROM loops): folder `Pairs.Hybrid` on `MI.MS.PO`. Heard 2026-11-22, user: "pairs.hybrid does sound better" (against `Pairs.RomAtk` and `Pairs.Together`). Not yet promoted. The `song` profile (design `single` for every sound) was retired the same day; the design lives on inside `hybrid`.

## ROM envelopes (`rom_envelope = true`, trial profile `pairs-rom-env`, 2026-11-21)
- **What:** the user asked (2026-11-21) whether envelopes come from the ROM. Until then every melodic generator's EnvelopeRec was fitted to the RMS contour of its Munt render (`mt32bank.fit_envelope`). With `msbank --rom-envelope` they come from the MT-32's own TVA data for the generator's partials (`src/migs/mt32tva.py`):
  - Munt's envelope rules run on the ROM timbre at the slot's sampled key, velocity 100, held 2 s, times each PCM partial's own sample contour from the PCM ROM. The semantics and the check against Munt are in docs/mt32-rom.md, "TVA envelopes".
  - The partials of a generator are power-summed: a `pairs` generator holds a pair, or one partial of a split pair.
  - Everything else is the `pairs` profile's: the same waves, volumes, tuning, stereo and `doc_volume`. Checked: the profile's banks differ from `pairs`'s only in envelope bytes, and its sequences and wave files are identical.
- **Fitting** (`mt32tva.fit_rom_envelope`):
  - The attack ends where the contour first comes within 0.45 dB of its held peak.
  - The three decay segments take the breakpoints (on a 5 ms grid) that follow the contour with the least squared error, ending at the sustain level. The decays may rise.
  - Kept from `fit_envelope` so the voices free as before: a sustain below 12 becomes 0 at the contour's −20 dB point (the voice frees itself); the release is one segment to 0, timed to −20 dB, no slower than rate 20 (`MIN_RELEASE_RATE`, ≈0.18 s full scale).
  - New: a sound that is silent by note-off has its release timed on a note-off at its peak, so short notes get the MT-32's time-5 release instead of a guess.
- **Against Munt** (`uv run mt32tva`, the 42 MI1 parts, mean |dB| over note-off + 1 s, floored at −20 dB): ROM envelopes 0.9 dB, render-fitted 1.1 dB. They are within 1 dB in 33 parts against 28, and the ROM one is at least as close in 29 of 42. It's worse where the model is (Marimba p1+p2 2.6 against 0.5 dB, the resonant saw's TVF; Acou Bass2 1.6 against 0.6). It's better where the render fit put its attack peak late on a plateau: Pipe Org 2 0.6 against 3.9, Str Sect 3 0.9 against 5.5, Trombone 2 p2 0.5 against 2.2.
- **How the envelopes differ** (`build/monkey/seq/pairs-rom-env/build.log` lists both per part; medians over the 104 slots of the 16 songs):
  - **Attack:** the ROM's is faster in 44 of 104 slots. Sustained sounds attack in 0.03–0.08 s from the ROM against 0.2–1.0 s fitted: Trombone 1/2 and Fr Horn 1 (pair 1-2) 0.03–0.04 against 0.35–1.02 s, Pipe Org 2 0.03–0.05 against 0.23–0.54, Str Sect 3 0.06–0.08 against 0.18–0.43, Sax 1 0.05 against 1.02. Munt agrees with the ROM (90% of peak in 0.03–0.07 s). The fit took the argmax of a contour that beats or creeps up. Fantasy p1+p2 is the one slow attack: 0.97 against 1.56 s (Munt 1.09).
  - **Decay to sustain:** where the fit spread a ramp over the beating (0.2–0.9 s), the ROM goes straight to its sustain: Elec Org 2 0.03–0.06 against 0.30–0.36 s, Syn Brass4 0.015 against 0.24–0.88. Decaying sounds are close (Xylophone 0.13 against 0.16 s, Trombone PCM 0.18–0.21 against 0.18–0.19). The exceptions are where the model lacks the TVF: Marimba p1+p2 1.74 against 1.05 s, Ice Rain p1+p2 1.27 against 0.01, Taiko p1+p2 1.17 against 0.27.
  - **Sustain level:** mostly within ±8 of the fit, with the ROM a little higher on sustained sounds (no beating dips): Trombone 1 126 against 102, Fr Horn 1 127 against 98, Panpipes 116 against 97, Fantasy p1+p2 126 against 94. It's lower on Sax 1's ring pair (103 against 120) and Vibe 1 p1+p2 (8 against 18). Only 2 of 104 slots change between sustaining and freeing themselves (sustain 0).
  - **Release:** sustained sounds are at rates 20–30, the same as the fit or 1–3 steps faster: 20 for strings, organs, Chorale and Fantasy; 28–30 where the MT-32's time 5 is short (Elec Org 2 30 against 29, Elec Bass1 30 against 27–28, Trombone 2 p2 28 against 26, Fr Horn 1 p1+p2 25 against 22). Decaying sounds were released at the floor (20) before. Now they take the MT-32's time 5: rates 21–30, i.e. 0.01–0.16 s full scale against 0.18 s. The one exception is Marimba p3, now 21 against 31 (instant).
- **Voice release:** the release rules are unchanged (rate ≥ 20, sustain floor 12, end at −20 dB). The only release that got longer is Marimba p3's (0.16 s full scale, from a 0.04 s decay, so it only matters for notes shorter than that). The faster releases elsewhere shorten tails. `midisynth-voices` over the 16 songs: 88.1 s above 7 voices against 98.8 s for `pairs` (MI160 30.2 against 32.6 s, MI150 3.9 against 5.1). Two songs are slightly worse (MI153 4.4 against 3.7 s, MI158 0.6 against 0.5). Not checked on the DOC (`midisynth-stealcheck`).
- **Not taken from the ROM:**
  - velocity: VelocityGain stays 4. The TVA's velocity sensitivity could set it, but MIDI Synth's gain curve is only partly measured ("Measured: the DOC volume MIDI Synth writes");
  - key-follow: DecayGain stays 0. The ROM's time key-follow would map to it, but DecayGain is unmeasured;
  - the envelope is the sampled key's for the whole slot;
  - custom timbres (program ≥ 128) keep the fitted envelope: MI1 has none.
- **Cost on the IIgs:** none. It is the same EnvelopeRec with the same segments, and only the bank's envelope bytes change.
- **Status:** a trial: folder `Pairs.RomEnv` on `MI.MS.PO`, beside `Pairs`. Not heard.

## Stereo from Munt's render (`stereo_render = true`, trial profile `pairs-stereo-render`, 2026-11-21)
**Retired 2026-11-22** (user, after hearing `Pairs.Hybrid`: "does sound better"; prune the trials): the profile and its folder are gone. The code stays (msbank `--stereo-render`).

`src/migs/msstereorender.py` (msbank `--stereo-render`, tests in `tests/test_msstereorender.py`), folder `Pairs.StereoRnd`. At the user's request: keep a near-centre sound near the centre *and* keep the beating between its detuned partials, which `msstereo.place` can't do for a `pairs` instrument ("Stereo and beating" under "Verdicts and defaults").
- **The design.** Generator 1 carries the LEFT channel of the whole timbre and generator 2 the RIGHT, each on its side (Stereo fields), each with an attack (2 KB, played once) and a loop, its envelope fitted to its channel's loudness and its volume from its channel's share. The beating is in the samples, so it lasts as long as the loop does. It replaces `stereo = true`'s placement for every melodic sound not panned hard (left share strictly between 0 and 1); hard-panned sounds and the kits keep msstereo's placement, and the other sounds of the profile are `pairs`.
- **Munt's stereo render** (`munt.render(..., pan=CC10, stereo=True)`; cache names gain `-n<CC10>` when the pan isn't 64). Each slot is rendered at its notes' most common CC10.
  - Munt's LA32 output (`smf2wav -w 2/3`, dry streams) is **one signal at two levels** for every structure except the mix-3 ones (8 and 9): MI160's Elec Org 2 at CC10 72 gives L/R = 1.3331 against 8/6, residual −58 dB (16-bit quantisation). Source: Munt `Partial::startPartial` (`Partial.cpp`): every partial of a part takes the part's panpot, except that mix type 3 pans its master partial by `PAN_NUMERATOR_MASTER` and its slave by `PAN_NUMERATOR_SLAVE` (so at the centre they go to opposite sides).
  - **The reverb leaks at level 0.** The WAV smf2wav writes adds the reverb's wet streams, which with reverb level 0 (`munt.reverb_off`) are still about −26 dB below the dry sound (`-w 4/5`: RMS 39 against 792) and decorrelated between the channels. That is why the WAV's channels differ by −16 to −31 dB, and why a hard-panned render still has −33 dB on the silent side. Every render in the project (NTP, MIDI Synth) has this leak in its mono mix; not changed here.
  - So for a non-mix-3 timbre (`split_channels`, from the control ROM's structures) **both generators play one set of waves**, sampled from the channels' mean as every render is, at the channels' volumes (the slot's volume split by each channel's share of the loudness) and one envelope fitted to the mean (the channels differ only by the reverb leak, which had made the two sides' envelopes differ by up to 2 dB of swing). That halves the DOC RAM against waves per channel. A mix-3 timbre (MI1: Chorale, Fantasy, Ice Rain, Syn Brass4, Trombone 1, Fr Horn 1) gets waves and an envelope per channel; its two partials sit on separate channels on the MT-32 too.
- **Long loops** (`find_seam`, `plan_loops`). A side whose sustain swings by `BEAT_MIN_DB` (2 dB, p95 − p5 of its 10 ms loudness with the drift taken out) gets a loop cut from a 6 s render: from a start 0.45–0.9 s after the onset (the one nearest the sustain's median level, so the handover from the attack is level), the span of 0.25–2.5 s after which the audio comes round (correlation over 8 periods either side, times the windows' level ratio to the 1/4 power: correlation alone ignores level, and half a beat of two partials has the same shape at another level), the shortest within 0.003 of the best, at least 0.95. Crossfaded over its last 40 ms. Its wave is the largest power of two (2–32 KB) whose rate is within 8 kHz–26.3 kHz and high enough for MIDI Synth to play at the slot's key (a sample-mode tuning below octave 0 can't be encoded: at key 81 the floor is 14 kHz). The envelope is then fitted to the contour averaged over one loop (the samples hold the movement, the envelope the slow contour). If a song's waves don't fit, the largest loop halves, down to one cycle. A 32 KB loop never fits beside the metronome pages and the 16-page effects reserve (128-page blocks start at page 0 or 128).
- **MI1, built 2026-11-21** (all 16 songs, 60 slots sampled this way): 21 long loops (10 of 16 KB, 10 of 8 KB, one of 4 KB): Elec Org 2 in all 11 of its songs, Pipe Org 2 (MI153), Str Sect 3, Fr Horn 1, Trombone 1 (MI167, MI168), Chorale (MI159), Fantasy (MI160), Shakuhachi, Elec Bass1, Syn Brass4 (MI165). Without room: Ice Rain (MI162; its seams need 32 KB) and Trombone 1 (MI165). Xylophone and Taiko read as swinging (their decays) but have no seam, so they keep one cycle.
- **DOC RAM** (pages of 238, `pairs` → `pairs-stereo-render`): MI150 72 → 54, MI151 81 → 126, MI152 79 → 124, MI153 19 → 41, MI154 79 → 124, MI158 70 → 115, MI159 73 → 167, MI160 130 → 229, MI161 70 → 52, MI162 142 → 106, MI163 144 → 148, MI164 64 → 118, MI165 107 → 198, MI166 100 → 74, MI167 118 → 224, MI168 104 → 220. Songs without a long loop shrink (one wave set instead of two parts' sets).
- **Measured: how much beating survives** (each side rendered offline from the built bank, `render_sides`; level swing p95 − p5 in dB over 0.5–3.9 s of a note held 4 s, against Munt's stereo render at the same key and CC10):

  | song | sound | key | Munt L / R | stereo render L / R | `pairs`, split as built, L / R | `pairs` on one side |
  |---|---|---|---|---|---|---|
  | MI153 | Pipe Org 2 | 74 | 3.40 / 3.39 | 3.44 / 3.44 | 0.23 / 0.26 | 3.46 |
  | MI160 | Elec Org 2 | 64 | 11.09 / 11.15 | 11.01 / 11.01 | 0.42 / 0.16 | 11.18 |
  | MI152 | Elec Org 2 | 50 | 10.56 / 10.57 | 11.00 / 11.00 | 0.75 / 0.34 | 10.84 |
  | MI151 | Elec Org 2 | 58 | 11.12 / 11.37 | 11.37 / 11.37 | 0.56 / 0.33 | 10.57 |
  | MI163 | Elec Org 2 | 69 | 10.70 / 10.56 | 10.12 / 10.12 | 0.30 / 0.20 | 11.42 |
  | MI168 | Elec Org 2 | 65 | 9.75 / 10.02 | 9.61 / 9.61 | 0.39 / 0.09 | 11.51 |
  | MI159 | Elec Org 2 | 67 | 10.91 / 11.44 | 11.47 / 11.47 | 0.00 / 11.29 (all right) | 11.29 |

  The other Elec Org 2 songs (MI154, MI158, MI164, MI167) are within 0.6 dB of Munt likewise. So the depth survives on both sides, where the split `pairs` keeps 0.1–0.8 dB.
  - *The rate* is right for Pipe Org 2 (strongest line of the level track 2.44 Hz, as Munt; cosine of the two level-track spectra, 0.5–12 Hz, 1.00; split `pairs` 0.19) and for Elec Org 2 at low keys (MI152: 0.97). At higher keys it is only partly right (MI160 0.79, MI163 0.34; split `pairs` 0.59 and 0.39): Elec Org 2's movement is two LFOs at different rates (partials 2 and 3, rates 60 and 66) on top of the ±3 cent detune, which doesn't come round in 0.5–0.7 s, so the loop repeats one slice of it and adds its own line at the loop rate (MI160: 1.5 Hz). Longer seams help a little at half the sample rate (MI160 1.66 s: 0.87; MI163 1.14 s: 0.68), so the shortest good seam is kept.
- **Costs.**
  - *On the IIgs: none.* Each voice still plays its two generators (four oscillators) with two envelopes, as `pairs` does; MIDI Synth sets a long loop's wave address and size once per note, like a short one's. The WAV file is the same 64 KB image per song, so loading is unchanged. Not measured in GSSquared (no new work to measure).
  - *Fidelity:* a slot sampled this way loses `pairs`' separate envelope per partial pair (both generators play the whole timbre with one contour, as in `single`). Long loops run at 8.4–25 kHz (MI152's and MI154's Elec Org 2 at 8.4 kHz: its 1.94 s seam in 16 KB). Beating that drifts slower than the loop (Elec Org 2's two LFOs) repeats every loop.
  - *Stereo cards only:* a stock IIgs sums both sides, so it hears the same thing as a mono build of the sound.
  - `doc_volume` still applies: the two generators' volumes are remapped separately after the build, as for any split instrument.
  - *Build time:* one 2 s and, for a swinging side, one 6 s stereo render per slot (cached; the stereo renders are new cache entries, as they carry the pan); the whole profile builds in about 12 s once cached.
- **Heard 2026-11-21:** "160 in stereornd around 1:25 there are some bizarre buzzy samples playing in the left channel that sound like a bug. Overall I like that this version preserves beating and such, but sample quality is noticeably less smooth than plain `pairs`."
- **Fixed 2026-11-21: an envelope level of 129 (MI160's Fantasy, generator 1 = left).** Fantasy is a mix-3 timbre, so it has waves per channel; its left side has a long loop (0.837 s, 16 KB at 19.6 kHz), so its envelope is fitted to the contour averaged over one loop (`_contour`). That contour still rises at 1.49 s (Fantasy's slow swell), so the peak `fit_envelope` scales to came 0.5 s before note-off, decay 2 ended at note-off, and the sustain level, the mean of the ±50 ms round note-off, read the raw contour just after it, which was above the averaged peak: decay 2 and sustain 129 (the bank's only level over 127 in any profile). The offline renderer just scales by 129/127, so the scores didn't show it. **On the emulated DOC** (`just midisynth-stealcheck 160 pairs-stereo-render`) the machine stopped at 28.3 s, 0.8 s after the song's first Fantasy note (27.52 s): MSPLAY's tick count stuck at 2206 and every DOC register frozen for the rest of the run, 268 of 2428 notes matched; `pairs` runs to the end. What a real IIgs or the user's run does with 129 isn't known (the user heard the song go on, with the buzz on the left where Fantasy plays from 85.7 s). Fix: `fit_envelope` clamps its levels to 127, and `midisynth.envelope` refuses a level over 127 or a rate over 31, so no bank can carry one again. Only `pairs-stereo-render`'s MI160.BNK changed (every other bank, wave file and sequence of every profile is byte-identical): Fantasy's generator 1 is now A127/10 D123/5 127/1 S127/31. Run again on the DOC: the song plays to the end (tick 6390), 2378 notes matched, Fantasy's 14 notes on the DOC with their waves (long loop page 128, right side's one cycle page 230), one drum hit dropped. Not heard since.
- **Measured 2026-11-21: why the long loops sound less smooth.** The DOC doesn't interpolate: it plays the sample under its accumulator, so a wave stepped at a rate that isn't a whole number of samples per output sample is off by up to one sample in time, an error that grows with the sound's slope over the wave's sample rate (about 2π·f/rate for a partial at f). A one-cycle loop holds 256 samples a period, so at the slot's keys the error is small; a long loop holds only the recording's rate (19.6–25 kHz in MI160). Each wave of MI160 as built, stepped as the DOC steps it, against the same bytes band-limited (error energy over signal, A-weighted): long loops −17.4 to −18.0 dB (Fantasy left, keys 67–74) and −19.1 to −20.5 dB (Elec Org 2, keys 57–71); one-cycle loops −30.9 to −33.6 dB (Fantasy right) and, in `pairs`, −33.2 to −35.3 dB (Fantasy 1) and −29.2 to −31.4 dB (Elec Org 2 1). So the long loops carry about 13 dB more of this grit. It is spread over the band: 6–13 kHz holds −28.5 dB of Fantasy left's sustain at key 69 (Munt −47.3, `pairs` −42.8) and −27.9 dB of Elec Org 2's at key 71 (Munt −55.0, `pairs` −38.9). The 8-bit wave isn't the cause (the band-limited render of the same bytes is at −48 to −56 dB there), and low-passing the loop to 6 or 4 kHz changes the error by under 0.1 dB, because it comes from the strong low partials. It shrinks only as the loop's rate rises (a 32 KB loop: twice the rate, about 6 dB less, but no 32 KB loop fits), so it comes with the design: a long loop keeps the beating, and on the DOC it brings this grit. A way to keep both beating and one-cycle loops would be a design where each generator plays two detuned one-cycle loops at once (OscConfig 0, both oscillators looping), so the beating comes from the detune at every key, but it gives up the attack wave. Not built.
- **Not heard yet** (beyond the verdict above).

## Beating from two detuned loops (`detuned = true`, trial profile `pairs-detuned`, 2026-11-21)
**Retired 2026-11-22** (user, after hearing `Pairs.Hybrid`: "does sound better"; prune the trials): the profile and its folder are gone. The code stays (msbank `--detuned`).

The design proposed at the end of the grit measurement above, built so it can be heard against `pairs-stereo-render` and `pairs` (`src/migs/msdetuned.py`, `msbank --detuned`, which needs `--stereo-render`; folder `Pairs.Detuned`; thinning, stereo, `doc_volume` and `rom_envelope` as in the other per-song profiles). **Not heard yet.**
- **Which sounds.** A preset timbre whose partials (ring-modulated pairs counted as one) include two that follow the key (pitch keyfollow 1, s1 or s2), are 0.5–50 cents apart once octaves are folded out, and both sustain (the ROM's TVA level times its sustain level), *and* whose Munt render at the slot's pan swings by at least 2 dB (`BEAT_MIN_DB`, as in stereo render). The pair with the most even weights (then the widest detune) is the two groups A and B; every other partial goes to the group whose lead it is nearer in pitch, and partials that die away (sustain 0: Trombone 1's p3, Shakuhachi's p1, Fr Horn 1's p3) are left out of the loops. In MI1: Elec Org 2, Pipe Org 2, Chorale, Fantasy, Shakuhachi, Syn Brass4, Trombone 1, Fr Horn 1, Str Sect 3. **Panpipes (0.2–0.4 dB) and Sax 1 (0.7 dB) beat in the ROM but hardly in the render**, so they, and every sound that doesn't beat, stay as stereo render with one-cycle loops (attack wave kept, waves shared by both sides): `pairs-detuned` builds stereo render with `long_loops = False`. That is the cheaper and smoother choice for a sound with nothing to beat: the attack is kept (a detuned sound has none), one wave set serves both sides (less DOC RAM than `pairs`' two parts), and one-cycle loops carry `pairs`' low grit. Hard-panned slots and the kits keep `msstereo`'s placement, as in stereo render.
- **The loops.** Each group is rendered alone through Munt (LFO depth set to 0, at the slot's CC10, stereo) and cut 0.4 s after note-on (`CUT_S`) as a one-cycle loop of 256, 512 or 1024 bytes: 1, 2 or 4 periods of the group's lead (2 when a partial sits a fifth or other non-octave interval above, as Elec Org 2's A group does). The cut is a whole number of measured periods after sample 0, so the loops start where the note does. The two waves are scaled to equal RMS and one common peak; their levels go into the volumes.
- **The pitch.** Each group's lead is measured alone, without LFO, by long-lag correlation (`static_hz`): Munt's static pitch includes the PCM sample's own tuning and the keyfollow table, so it can differ from the ROM's coarse and fine. Pipe Org 2: ROM +5 c, measured −7.15 c (its PCM partial sits +17.5 c), which gives Munt's measured beat of 2.44 Hz. Elsewhere the two agree within about 1 c (Fantasy −8.62 vs −9, Trombone 1 −10.07/−10.27 vs −10, Fr Horn 1 −7.79/−8.24 vs −8, Str Sect 3 +9.47 vs +10).
- **The detune.** Both generators play wavelist OscConfig 0 (A and B both loop): A at the key, B at A's encoded tuning plus a number of MIDI Synth fine steps (1/64 semitone, 1.5625 c), so B's detune is exact in steps (`encode_pair`). The static detune is used unless another of the same sign matches Munt's level track better by a cosine of 0.05 (`KEEP_STATIC`), its spectrum taken over 0.5–1.9 s and 0.5–12 Hz at the slot's key and the score's other keys (`score_keys`); the search runs from 1 step to twice the static detune (one more step), never past 32 steps. Scoring one key alone overfit (MI160 Elec Org 2 picked −14 c, beat lines 3.56/5.37/8.01 Hz against Munt's 1.51/5.86/4.54), and without the cap MI163's Elec Org 2 picked −39 c. As built: the static detune, rounded to a step, everywhere except Chorale (an octave plus −9.7 c static; −6.25 c used, cosine 0.74 against 0.53), MI158's Elec Org 2 (−9.32 static, −6.25 used, 0.87 against 0.73) and MI163's Elec Org 2 (−5.99 static, −3.12 used, 0.50 against 0.39).
- **The start phase.** The loops start in phase as cut, but a pitch envelope moves the phase early in the note: on MI160's Fantasy the beat came out half a beat late (its level track against Munt's: −0.43 at lag 0, +0.77 at −219 ms). So B's loop is turned by the one of 16 steps of its table whose level track matches Munt's best over the first 1.5 beats from 0.15 s (`choose_phase`; a longer span let a detune that is off by a fraction of a step drift, and the best turn then centred the drift instead of matching the start). Fantasy is turned 4/16 (correlation +0.71, unturned −0.65), Syn Brass4 3/16 (+0.91, +0.42); in tune ones stay at 0 or one step (Fr Horn 1 0/16 at 0.96, Trombone 1 0–2/16 at 0.90–0.93).
- **Levels and pan** follow stereo render: generator 1 is the left side (Stereo = LEFT), generator 2 the right, each side's volume its channel's peak, halved (both sides sum to the mono level), split between A and B by their shares of that channel at the cut, so the two add to the channel's peak at a beat's crest. An oscillator under volume 8 (`QUIET_VOLUME`) plays the Silence wave instead (the DOC register's floor is 16 even at volume 0). Mix-3 structures (Fantasy, Syn Brass4, Trombone 1, Fr Horn 1, Chorale) put the two partials on opposite sides at the centre pan, so each side mostly plays one group and, as on the MT-32, beats less than the sum. Envelopes are fitted (`fit_envelope`) to Munt's contour averaged over one beat period, per channel for mix-3, else mono; levels are at most 127 and rates at most 31. `rom_envelope` doesn't apply to these slots (as in stereo render).
- **Measured (MI160, MI163, MI165, against Munt and the two other profiles; renders of the built banks, 4 s held notes).**
  - *Grit* (each wave stepped as the DOC steps it, against the same bytes band-limited, A-weighted): `pairs-detuned` −31.5 to −39.0 dB, `pairs` −29.2 to −37.7, stereo render's long loops −13.6 to −20.5. Shakuhachi −32.8 to −35.7, Trombone 1 −22.0 to −24.9 (low keys, 52–56: a one-cycle loop's grit grows as the key falls, as in `pairs`, −22.7 to −27.6 there).
  - *6–13 kHz share of the sustain:* `pairs-detuned` −40.1 to −46.5 dB, `pairs` −35.4 to −48.4, stereo render −20.6 to −43.4, Munt −35.7 to −57.7 (MI160 Elec Org 2 −43.0 to −43.4 against stereo render's −27.2 to −35.3).
  - *Beating* (the level track's swing and strongest line, 0.5–3.9 s): **Fantasy** (keys 67–74) left 6.3–7.2 dB at 2.10/2.39/2.83/3.17 Hz, Munt 5.0–5.9 dB at 1.90/2.20/2.64/2.98 Hz, cosine 0.69–0.77 (stereo render 0.74–0.83, `pairs` 0.21–0.37 with a silent right side); right 5.4 dB against Munt's 2.1–2.5 dB, cosine 0.35–0.48: too deep, as the right side's Munt level is mostly a slow trend. **MI165 Trombone 1** (keys 52–56) left 3.9–4.7 dB at 0.88–1.12 Hz, Munt 2.2–3.0 dB at 0.93–1.22, cosine 0.94–0.97 (stereo render 0.11–0.25, `pairs` 0.06–0.27). **Shakuhachi** (69–72) 10.5–10.7 dB at 2.39–2.83 Hz, Munt 8.2–8.9 at 2.54–3.03, cosine 0.60–0.82 (stereo render 0.78–0.86, `pairs` 0.18–0.24 on one side). **MI160 Elec Org 2** (57/64/71) 11.4 dB, Munt 10.8–11.7; lines 1.61/2.39/3.56 Hz against Munt's 1.51/5.86/4.54 (2.15 on the right at 71), cosine 0.64/0.34/0.24; **MI163 Elec Org 2** (66/69/73) lines 1.32/1.61/2.00 Hz against 1.22/6.74/4.93, cosine 0.59/0.31/0.21. Elec Org 2's movement comes from its LFOs (±20 c vibrato), whose rate doesn't follow the key while a fixed detune's beat does, so one detune matches Munt at one key at best.
  - *DOC RAM:* MI160 82 pages of 238 (`pairs` 130, stereo render 229), MI163 111, MI165 50; every song 3–111.
- **On the emulated DOC** (`just midisynth-stealcheck "160 163 165" pairs-detuned`, GSSquared): all three songs play to the end. MI160 2378 of 2418 notes matched to DOC voices (39 too short to see), Fantasy's notes and release tails there (15 tails, median 0.02 s); MI163 888 of 892; MI165 345 of 345. Steals as in the other per-song profiles (MI160: 1 dropped, a Kit B hit at 85.73 s with all voices busy; 3 held; 18 release; 10 Marimba notes cut short). Every envelope of every `pairs-detuned` bank has levels ≤ 127 and rates ≤ 31.
- **Caveats.** The phase at note start assumes the DOC starts both oscillators of a generator at the start of their tables (that MIDI Synth resets the accumulators at note-on is unmeasured). The detune is fixed per slot, so the beat rate scales with the key, and the LFO movement of Elec Org 2 isn't followed. Detunes are quantized to 1.5625 c. The LFO vibrato is lost (as in every one-cycle design) and detuned sounds have no attack wave. Partials that aren't harmonics of their group's lead average out of the loop.
- *On the IIgs: none new.* Each voice plays two generators of two oscillators with two envelopes, as `pairs` does; with OscConfig 0 both oscillators loop free instead of A stopping after its one shot (as OscConfig 3 has it), so the DOC halts none of them mid-note. Not measured in GSSquared (no new work to measure).
- **Listen to:** folder `Pairs.Detuned` against `Pairs.StereoRnd` and `Pairs`: MI160 (Elec Org 2 from the start, Fantasy from 27.5 s and at 1:25, where stereo render's left side buzzed), MI163 (the organ), MI165 (Shakuhachi, and Trombone 1 and Syn Brass4). Is the beating there and as smooth as `pairs`? Does Elec Org 2's beat at a fixed detune sound right, or does it want its LFO wobble? Is Fantasy's right side too deep?

## Dry renders (`dry = true`: every per-song profile since 2026-11-22; trial profile `pairs-dry` before)
`pairs` sampled from Munt's LA32 output without the reverb's wet leak (`msbank --dry`, `munt.render(..., dry=True)`; docs/mt32-rom.md "Dry renders"); thinning, stereo, `doc_volume` and `rom_envelope` as in `pairs`; folder `Pairs.Dry`. Plan: `plans/midisynth-rom-pcm.md` stage 0b. Heard 2026-11-22: drums "a huge, huge improvement", stereo imaging better than even `Pairs.StereoRnd`. **Promoted** the same day (user's decision) to every per-song profile; the trial profile and its folder are gone.
- **Drums are where it shows.** A kit zone's length is its render's −46 dB length (`mt32bank.sample_drum`), and that was mostly the reverb leak: dry, the Kick is 0.129 s instead of 0.903, the Snare 0.131 instead of 0.829, Bongo 0.040 instead of 0.334 (table in docs/mt32-rom.md). The byte budgets are fixed, so the same bytes hold them at 2.5–4.4× the rate (Kick 6000 → 15926 Hz, Snare 6000 → 26320, Bongo, Agogo about 26 kHz): **brighter, sharper drums**, and the hits end with the MT-32's own sound. Tom, Timbale and Quijada ring on their own and stay at 6000 Hz. DOC RAM is unchanged (same byte budgets).
- **Melodic sounds** change only in their fitted envelopes' tails and releases (`rom_envelope` slots take the ROM's TVA; the fitted line in the log changes by a level or two, and some releases come out at rate 31, the fastest, where the leak had held them: Marimba 2, Trombone 2 1). Sustains lose the −26 dB decorrelated reverb, which matters mostly to `stereo_render` (not in this profile).
- **Thinning** (`msthin`, which counts a drum hit as long as its sample) re-strikes far fewer notes, because drum hits no longer overlap: 2117 → 487 re-struck over the 16 songs (MI160 492 → 77, MI152 227 → 63); dropped 955 → 923, cut 212.5 → 206.4 s.
- **On the emulated DOC** (`just midisynth-stealcheck "160 163 165" pairs-dry`, GSSquared): all three play to the end. MI160 2341 of 2353 notes matched to DOC voices (10 too short to see): dropped 0, held 4 (Xylophone 3, Kit B 1; 0.6 s lost), release 15 (Marimba 11, Fantasy 3, Panpipes 1; 0.7 s), cut short 5 (Marimba, 9.3 s, MIDI Synth ending them itself). MI163 910 of 911: release 4 (0.2 s). MI165 345 of 345, no steals.
  Against `pairs` in the same run (`just midisynth-stealcheck "160 163 165" pairs`): MI160 2342 of 2353 matched, dropped 1 (the Kit B kick at 85.73 s, 0.67 s lost; gone dry), held 3, release 14, cut short 5; MI163 890 of 891 (891 notes: thinning gives one more note dry), release 4, a Kit B kick cut short at 5.62 s (gone dry); MI165 a Shakuhachi release (gone dry). **So steals are about the same** (both near zero, as thinning made them); dry loses the two kit-hit losses and gains one held Xylophone note.
- *On the IIgs:* no new work: the same voices, generators and envelopes as `pairs`; drum waves at higher rates are just higher frequency words. Unmeasured in GSSquared beyond the steal check (no new work to measure).
- **Grit** (each wave stepped as the DOC steps it, as measured for the other profiles) was not measured: the measurement was a scratch script, not a tool.
- **Listen to:** folder `Pairs.Dry` against `Pairs`: MI162 and MI160 drums (kick and snare: shorter, brighter, no wash after each hit), MI150 (drums from the start), MI153's organ at its end (the release into silence).

## ROM loops (`rom_loops = true`: every per-song profile since 2026-11-22; trial profile `pairs-rom-loops` before)
Stage 1 of plans/midisynth-rom-pcm.md. `pairs-rom-loops` is `pairs-dry` plus `rom_loops`: a generator whose MT-32 partials are one looped PCM wave plays that wave's ROM loop (src/migs/msrompcm.py) instead of one cycle cut from a Munt render. Folder `Pairs.RomLoop` on `MI.MS.PO`.
- **The loop:** one exact period, the average of the periods the ROM loop holds (the wave's spectrum at bins k, 2k, ...), in the loop's 256 bytes. It is band-limited to the song's upper-quartile key for the sound (to the top key, wave 50 kept only 8 harmonics at key 74), level-matched to the sampled loop it replaces (the attack and its handover are unchanged), and tuned from the TVP's pitch at the end of a held note with the LA32's truncated step (match Munt: the plan's open question 1, answered as everywhere else).
- **How many periods:** the most periods, from a quarter to twice the nominal count, at which the loop matches itself one period on with a correlation ≥ 0.98. Partials more than 20 dB below the loudest (rendered alone through Munt) are left out; a wave that repeats nowhere keeps the sampled loop.
- **In MI1 only Pipe Org 2's pair 1-2 qualifies (MI153).** Partial 1 (−32 dB) is left out, and partial 2, PCM 50, holds **4 periods of 512 ROM samples, an octave below its nominal pitch** (8 periods; self-match 1.000 at 4, 0.657 at 8). Munt's render of the partial alone at key 74 has that lower octave: 296 Hz at −5.5 dB re its peak, the odd harmonics of 296 Hz 7.7 dB below the total. The sampled loop, one cycle at the nominal 592 Hz, can't hold them. The ROM loop holds 29 harmonics (to key 81). Not taken: PCM 51 (Marimba, Fantasy; best self-match 0.972) and PCM 106 (Ice Rain's rain, 0.614).
- **docsim2** (`msbank.score_db`, against dry Munt at the slot and quartile keys): MI153 Pipe Org 2 −5.95 → −6.48 dB. With a threshold that also took PCM 51 (before the search was limited), Fantasy came out 0.15 dB worse and Marimba unchanged.
- **Output:** only MI153's `.BNK` and `.WAV` differ from `pairs-dry` (sequences identical); the loop stays 256 B, so DOC RAM is unchanged.
- *On the IIgs:* none new (the same wavelist, oscillators and envelopes).
- **Heard 2026-11-22** (GSSquared, `MI.MS.PO`, MI153 in `Pairs.RomLoop` against `Pairs.Dry`), user: "the romloop version is much better." **Promoted** the same day (user's decision), with `dry`, to every per-song profile (`single` designs ignore it); the trial profile and its folder `Pairs.RomLoop` are gone, and `Pairs` now plays what it did.
- **For NTP (unchecked):** a loop that holds an odd number of 592 Hz cycles would seam PCM 50's lower octave in NTP's Pipe Org samples too; the ROM's period (512 samples) could set NTP's loop lengths.

## ROM attacks (`rom_attacks = true`, trial profile `pairs-rom-attack`, 2026-11-22)
Stage 2a of plans/midisynth-rom-pcm.md, on `pairs` (with `dry` and `rom_loops`). A generator whose two MT-32 partials are a PCM one-shot mixed (`+`, not ring) with a synth partial plays both at once with **OscConfig 1** (measured: "Measured: OscConfig on the DOC"), instead of an attack sampled from the pair then a loop (OscConfig 3). Code: `msrompcm.rom_attack`. Folder `Pairs.RomAtk` on `MI.MS.PO`.
- **Osc A:** the PCM partial alone (Munt, dry, from its onset: equal to the ROM wave through la32pcm after stage 0), trimmed where it stays 40 dB below its peak, divided by the generator's envelope, stored at 26 kHz (lower to fit 8 KB, not below 20 × f0) in a power of two padded silent. The division's boost is capped at 8× and its peaks limited to 2× the loop's peak, so the loop keeps its 8-bit resolution.
- **Envelope:** the synth partial's own ROM envelope (`mt32tva.rom_envelope` on its partial alone).
- **Osc B:** the part's sampled loop and its tuning, taken at least 0.3 s in, where the one-shot has ended. It is re-levelled to the synth partial's own render under that envelope. Tuning the loop to the ROM's nominal pitch (+12 st +3 c for Elec Org 2's p2) instead scored 1.5–6 dB further from Munt: Munt's synth pitch isn't the nominal one. A loop from the synth partial's own render (−6.8 c where the pair's gave −4.6 c) scored 2–4 dB worse over 2 s, through the beat against generator 2.
- **Level:** the part's loudness is scaled so the held note (0.3–1.0 s, rendered offline) matches the sampled part's: ×0.6–0.85.
- **In MI1:** Elec Org 2 (PCM 22, 90–205 ms), Marimba (PCM 32, 50–100 ms) and Panpipes (PCM 28, 95 ms), each pair 1-2. That's 22 slots in 13 songs. Marimba's click loses 32–44 % of its energy to the 2× limit (its synth partial's envelope starts from 0 over ~30 ms); the others lose none. Trombone 1 and 2, Fr Horn 1, Violin 2, Fretless 2 and Vibe 1 are played in MI1 but don't qualify: the design gives their PCM partial a generator of its own ("ROM one-shots" below).
- **docsim2 against dry Munt** (slot and quartile keys; lower is closer), first 0.3 s / 2 s:

| | 0.3 s | 2 s |
|---|---|---|
| Elec Org 2, MI151/154/159/160/163/164/167/168 | 1.8–5.7 dB closer | 0.8–1.8 dB closer |
| Elec Org 2, MI152 (keys 45–57), MI158 (48–59) | 1.9 / 2.7 dB further | 0.8 / 0.9 dB further |
| Marimba (9 songs) | 0.04 further (MI152) to 0.9 closer | within 0.1 dB |
| Panpipes (4 songs) | 0.9 further (MI151) to 1.2 closer | within 0.2 dB |

- **DOC RAM:** +8 to +32 pages a song (2–8 KB); the fullest, MI160, 130 → 146 of 238. Sequences change only by the thinner's release times (a few releases cut, under 0.5 s).
- **On the emulated DOC** (`just midisynth-stealcheck "151 152 160" "pairs-rom-attack"`, GSSquared): all three play to the end, with steals as `pairs`. MI151: dropped 1 (Kit B), release 3 (0.1 s); `pairs` release 1, cut short 1. MI152: dropped 1, held 1, release 8 (Marimba 5, Panpipes 3; 0.3 s), cut short 7 (Acou Bass2, Kit B; 1.2 s); `pairs` 1, 1, 7 (0.3 s), 7 (1.1 s). MI160: held 1 (Xylophone), release 16 (0.7 s), Marimba cut short 5 (8.9 s, MIDI Synth ending them itself); `pairs-dry` had held 4, release 15 (0.7 s), cut short 5 (9.3 s). (`pairs`' own MI160 run broke off: gs2-mcp's `state_get` returned EOF mid-song, once.)
- *On the IIgs:* the same two oscillators and one envelope per generator as OscConfig 3; config 1 asks the DOC for no swap. MIDI Synth's interrupt work for either is unmeasured.
- **Heard 2026-11-22** (GSSquared, `MI.MS.PO`, against `Pairs`), user: "the ROM attack is in general the clear winner", but Marimba had "odd overtones": in MI158 "a high-pitched off-key secondary note present behind every note", and in MI162 (where only Marimba's generator 1 changed) "a good sound in the right channel and a bad one in the left" (generator 2 on the right, the ROM-attack generator 1 on the left).
- **Cause found (not yet confirmed by ear):** the boost. The one-shot was divided by the modelled rise of the synth partial's envelope (Marimba: attack rate 28, 34 ms to the peak in `midisynth_render`), so its start played up to 8× (limited to 2× the loop's peak) louder. On the DOC MIDI Synth's volume rises faster than that model: in the steal check's MI152 log (17 ms frames), Marimba's generator 1 is at about half its peak in the note's first frame and at its peak in the second (17–33 ms). The model says 72 of 127 at 17 ms and 124 at 34 ms. So the boosted start, the brightest, least harmonic part of PCM 32's hit, came out too loud. Elec Org 2 (attack rate 31, no boost) wasn't heard as wrong. The envelope model's attack times for other rates are therefore suspect too; not measured beyond this.
- **Fix:** each ROM-attack part is built twice, with the synth partial's ROM envelope as it is and with its attack segment instant (rate 31: no boost, the loop at full level up to ~30 ms early). The build keeps whichever scores closer to Munt over the first 0.3 s (docsim2, `msrompcm.ATTACK_SCORE_S`). Marimba takes the instant attack in all 9 songs (0.3 s: 1.0–1.9 dB closer than `pairs`, against −0.04 to +0.9 with the boost). Panpipes keeps the ROM's slow attack in all 4: instant scored 1.7–2.5 dB further, as its pipe tone does rise slowly. Elec Org 2's is instant in the ROM already. Heard 2026-11-22: "not gone, but it's somewhat less audible".
- **Recording GSSquared** (2026-11-22): SDL's disk audio driver writes what the emulator plays to a file, with nothing on the speakers: run with `SDL_AUDIO_DRIVER=disk SDL_AUDIO_DISK_OUTPUT_FILE=out.raw` (SDL3; `SDL_AUDIODRIVER`/`SDL_DISKAUDIOFILE` for SDL2). GSSquared writes 44.1 kHz stereo signed 16-bit little-endian, the whole session including boot. Boot takes longer this way: `midisynth_stealcheck.BOOT_TIMEOUT_S` (60 s) had to be raised to 240. MI158's Marimba recorded alone (its channel kept, everything else removed from the sequence): generator 2 (right, PCM 51 at +27 st) holds about 25 dB below generator 1 (left) after the hit (oscillator volume 1). In Munt partial 3 is about 28.6 dB below partials 1–2, but in the centre. On the DOC it is alone on one side. Heard 2026-11-22 (user, from these recordings split by side): the off-key note is "all in the right side, and it really is present in the Munt renders also. So I think I may just have to live with this!" So it is generator 2, PCM 51, the MT-32's own sound, made easier to hear by sitting alone on one side. Left as it is. Not tried: generator 2 placed with generator 1 instead of opposite it (msstereo).
- **The off-key note is the MT-32's own** (measured 2026-11-22: MI158's Marimba at its sampled key 62, peaks in dB below the fundamental). Munt's render of the whole timbre has a partial at **9.57× f0** (39.1 semitones up: neither an octave nor a fifth, so it sounds off-key) at −7 dB in the first 50 ms, the struck bar's overtone in PCM 32. It is −25 dB at 50–150 ms and −31 dB at 150–400 ms, carried by partial 3 (PCM 51, +27 st) after the hit. Generator 1 alone in Munt: −10 dB. `pairs` generator 1: −12 dB, so the sampled attack had been softening it. `pairs-rom-attack` generator 1: −7 dB, as Munt's. No peak in the DOC renders is missing from Munt's. Inharmonic energy above 1.5 kHz in the first 150 ms (MI158 keys 55–74, MI162 57–76): `pairs-rom-attack` is 1–3 dB above Munt, `pairs` 1–5 dB below. So the ROM attack plays the overtone about as loud as the MT-32 does, and `pairs` played it quieter. Neither has a DOC artefact (aliasing or a wrong pitch) that adds a note. MI162's left side is generator 1, the hit with the overtone. Munt renders for comparison: dry. On the MT-32 the reverb may soften it; not checked.

## ROM one-shots (`rom_oneshots = true`, in `hybrid-real` since 2026-11-24)
Promoted 2026-11-24 from the trial profile `rom-oneshots` (folder `Rom.Oneshots`, now gone). The user: "These all sound as good or better." Stage R1 of plans/midisynth-rom-all.md, on `hybrid-real`. A generator that plays one PCM one-shot alone (no synth partial, no other PCM partial) plays Munt's render of that partial whole and once, with **OscConfig 2** (A once, B silent), instead of a 2 KB attack sampled from it (0.12 s) and a one-cycle loop under its ROM envelope. Code: `msrompcm.rom_oneshot`, `msbank.oneshot_part`; `tests/test_msrompcm.py`.
- **Which generators.** In a timbre with two partials, the design per sound puts each in its own generator (Trombone 2, Fretless 2, Violin 2). Partial 3 alone takes generator 2 in Trombone 1, Fr Horn 1, Vibe 1 and Taiko. In MI1: 15 generators in 11 songs:
  - PCM 23, the brass attack: Trombone 2 (MI150, 151), Trombone 1 (MI163, 165, 167, 168), Fr Horn 1 (MI167, 168);
  - Fretless 2's PCM 36 (MI162);
  - Vibe 1's PCM 33 (MI161, 162);
  - Violin 2's PCM 46 (MI161);
  - Xylophone's PCM 34 (MI160, 162; the other partials are 30 dB down, so it is one generator);
  - Taiko's PCM 1 (MI166).
  - Not covered: Shakuhachi's generator 1, a one-shot (PCM 49) with a looped PCM partial (54) in it. That needs the loop whole (R2).
- **Osc A:** the partial alone (Munt, dry, from its onset), so the TVP's pitch envelope and the LA32's step truncation are in it. It is trimmed where it stays 40 dB below its peak (65–565 ms), then divided by the generator's own ROM envelope (`mt32tva.rom_envelope`, which already follows the PCM sample's contour), with the boost capped at 8× and peaks limited to 2× the render's peak. So envelope × wave gives the render, and the envelope still frees the voice where the ROM's does.
  - The wave is stored at 26 kHz, or lower to fit 8 KB, padded silent to a power of two: 2–8 KB.
  - It is never stored slower than MIDI Synth's lowest tuning (octave 0) plays at the slot's key.
  - Four were slowed to fit: Trombone 2 MI150 21.3 kHz, Trombone 1 MI165 21.0, Fr Horn 1 MI167 23.1, Fretless 2 14.5. At the slot's key, Fretless 2 steps 0.55 stored samples per DOC sample (26.32 kHz): each byte is held about twice. That is under the 0.8 grit bound of plans/midisynth-rom-pcm.md finding 3, for a bass sound. The others step 0.8–1.0.
  - A `cut` test that a rounding error had tripped (a rate slowed to fit held it all, yet faded its last 10 %) now allows one sample. `rom_attack`, which shares the code (`msrompcm.oneshot_wave`), had no attack slowed to fit in MI1 (all ≤ 205 ms), so `hybrid-real` is unchanged.
- **Envelope:** the generator's ROM envelope, built twice: with its attack segment as the ROM's and with it instant. The build keeps whichever scores closer to Munt over the first 0.3 s, as `rom_attack` does. Instant won in 13 of 15; Trombone 2 in MI151 and Taiko kept the ROM's.
- **Level: from Munt's balance, not the sampled part's.** The one-shot's loudness is set so that, over a note's first 0.5 s, it stands against the instrument's loudest other generator as its partials alone stand in Munt. Each generator is rendered alone on the DOC; each partial set alone through Munt (the pairs add up to the whole within −47 to −55 dB, "Pairs" above).
  - Matching the sampled part instead would have kept its error. **The sampled PCM one-shot generators in `hybrid-real` play 4.6–8.7 dB too quiet against their synth partials**:
    - Trombone 1: Munt −14.5 to −16.9 dB, sampled −20.8 to −23.4;
    - Trombone 2: −14.2/−15.2 against −19.7/−19.8;
    - Fr Horn 1: −21.5/−22.4 against −27.0/−27.3;
    - Vibe 1: −18.5/−19.2 against −26.4/−26.9;
    - Violin 2: −23.6 against −32.3.
  - Fretless 2 (−2.7 against −2.6) and Taiko (−2.8 against −1.7) were right.
  - So the brass attack and Vibe 1's hit come out 5–9 dB louder than in `hybrid-real`, at Munt's balance.
  - Cause not traced: the sampled attack is flattened by the render's RMS envelope, then played under a ROM envelope that decays faster than the flattening assumed.
  - Xylophone has no other generator, so it keeps the sampled part's level.
- **docsim2 against dry Munt** (slot and quartile keys; lower is closer):
  - **First 0.3 s:**
    - Taiko 6.1 dB closer (−1.27 → −7.41);
    - Trombone 2 in MI151 1.9 further;
    - everything else within 0.9 dB, either way: Trombone 1 0.4–0.8 further, Fr Horn 1 0.3–0.6 closer, Xylophone 0.5 further, Vibe 1 0.5–0.9 further.
  - **Whole note (2 s):** within 0.5 dB everywhere (Trombone 2 MI151 0.9 further).
  - docsim2 compares loudness patterns after matching the total level, so it hardly sees a balance between generators. These scores say the trial is no worse in shape; they don't measure the louder attacks.
- **DOC RAM:** +15 to +50 pages a song (2–8 KB a one-shot, less the 256 B–1 KB loop it replaces). The fullest: MI162 130 → 180 and MI167 129 → 175, of 238.
- **Thinning:** the same envelopes, so nearly the same notes give way. MI150 drops 80 notes against 104, MI161, MI162 and MI167 one fewer each, the rest the same.
- **On the emulated DOC** (`just midisynth-stealcheck "150 162 165 167" "hybrid-real rom-oneshots"`, GSSquared). All four play to the end. Steals (dropped / held / release / cut short), `hybrid-real` against `rom-oneshots`:

  | song | `hybrid-real` | `rom-oneshots` |
  |---|---|---|
  | MI150 | 0/0/9/0 | 0/0/8/1 |
  | MI162 | 2/2/1/22 | 0/0/0/12 |
  | MI165 | 0/0/1/0 | 0/1/2/0 |
  | MI167 | 0/0/5/1 | 0/0/4/0 |

- *On the IIgs:* none new. The same oscillators and envelopes; OscConfig 2 runs A once and leaves B halted, where OscConfig 3 swapped to B. MIDI Synth's interrupt work for either is unmeasured.
- **Heard 2026-11-24** in GSSquared, all songs against `hybrid-real`: "These all sound as good or better." Promoted the same day.
- **Pan jumps heard in that listening were GSSquared's.** Its mono mirroring (`soundglu.cpp` `ensoniq_mirror_mono_to_stereo`) copies one side to both speakers whenever every running oscillator shares a CA0. One-shot generators halt, so this trial left one side alone more often: MI161 flipped 85–89 times in 30 s with about 17 % of the sound mirrored, against `hybrid-real`'s 10 flips and 1.4 % (recorded through SDL's disk audio driver, `midisynth-stealcheck --record`, flips counted per 10 ms block). Real stereo hardware never mirrors. A fix (mirroring held off for 5 s of emulated time after both sides run) is upstream as jawaidbazyar2/gssquared PR #257, not merged as of 2026-11-24.

## ROM tails and whole ROM loops (`rom_tails`, `rom_whole_loops`: in `hybrid-real` since 2026-11-24)
Promoted 2026-11-24 from the trial profile `rom-whole-loops` (folder `Rom.WholeLoops`), the user: "I think ROM.WHOLELOOPS sounds fantastic." The tails-only trial `rom-tails` (`Rom.Tails`) was retired with it. Both folders are gone. Stage R2 of plans/midisynth-rom-all.md, on `hybrid-real`. Two options, built as two trials so they can be heard apart: `rom-tails` (`rom_tails = true`) and `rom-whole-loops` (`rom_tails` plus `rom_whole_loops = true`; folders `Rom.Tails`, `Rom.WholeLoops`). Code: `msbank.rom_enveloped` and `msrompcm.rom_loop` (`whole`); tests in `tests/test_msbank.py` and `tests/test_msrompcm.py`.
- **Found first: Marimba's wood ended 40-60 ms after the note-on.** Marimba's generator 2 is partial 3 alone (PCM wave 51) and the loudest part of the sound (+3.9 dB alone against the whole). Alone on the DOC, in `hybrid-real` (MI150, key 55), it fell 0 / −11 / −47 dB in 20 ms frames and was silent from 60 ms on. Munt's render of the partial alone goes 0 / −8 / −16 / −21 / −22 … −34 dB over 0.4 s and rings on. The cause is `mt32tva.fit_rom_envelope`'s rule for a generator with no sustain: it ends where its contour falls 20 dB below its peak (`audible = 0.1`), which frees voices sooner.
- **`rom_tails`:** a generator with no sustain may fade further, to as far as −40 dB of its peak in 2 dB steps (`TAIL_DB`). It takes the lowest end that meets both of these tests:
  - It still ends no later than the instrument's other generator would, for notes held 0.1, 0.25, 0.5, 1 and 2 s (`TAIL_HELDS`, `midisynth_voices.envelope_end`). MIDI Synth frees a voice only when both generators' envelopes reach 0 (ERS p.16, "Voice pressure" above), so the tail costs no voice time.
  - Over the life of the old envelope, its level follows the ROM's contour (`mt32tva.part_curve`, mean |dB| floored at −40) no more than 1 dB worse than before (`TAIL_WORSE_DB`). The fit has only three decay segments, and a farther end can bend its start. MI165's Shakuhachi gen 1 refitted from D106/25 108/6 to D6/22 10/0 (3.0 dB off over its first 0.11 s, against 1.6), so it was refused.
  - In MI1, 26 generators took a longer tail, all to −40 dB: Marimba gen 2 in every Marimba song, Trombone 1 and 2, Fr Horn 1, Vibe 1, Violin 2, Fretless 2, Taiko, BottleBlow, Sax 1 and Ice Rain parts (some are later replaced by a ROM one-shot's own envelope, or not used where the sound goes `single`). Each is closer to the ROM over a 2 s note (Marimba gen 2 1.1–1.5 → 0.3–0.4 dB; BottleBlow 7.6–9.1 → 6.5–7.7), and over the old envelope's life within the 1 dB allowance (Marimba 6.6–8.2 → 3.1–4.1 dB, closer; Violin 2 3.2 → 3.7, further).
  - The banks' other differences are `real_levels`'s rescaling: it sets every level of the song from all its instruments, so a change in one moves others by a level or two.
- **`rom_whole_loops` (with `rom_loops`):** a generator that plays one looped PCM wave with no exact short period plays the ROM's whole loop instead of the sampled attack and loop. `rom_loop` rejects such a wave: wave 51 repeats nowhere near its nominal 113–114 periods (best self-match 0.972 against `EXACT` 0.98).
  - The loop is the ROM wave's 2048 samples, resampled (periodic, band-limited to the song's top key for the sound), to the smallest power of two from 2 to 8 KB that the DOC steps through at least 0.8 bytes per output sample at the song's lowest key (`whole_size`, the grit bound of plans/midisynth-rom-pcm.md finding 3).
  - It is tuned from the LA32's truncated step (la32pcm), as `rom_loop` is. The same wave is osc A (one-shot) and osc B (loop) under OscConfig 3. So the part starts at the ROM loop's start, as the LA32's does: A one-shot starts from 0, and the swap to B lands where A ends. The DOC datasheet says a free-running oscillator halted by the CPU keeps its accumulator, so A rather than a free-running B starts the note.
  - Only Marimba gen 2 uses it in MI1. Fantasy's partial 3 is also wave 51, but Fantasy's design is `single` (R1b).
  - Sizes: 8 KB in MI150 and MI152 (lowest keys 36 and 43; MI150 steps 0.85 bytes a sample at 36), 2 KB in MI163 (lowest key 69), 4 KB in the other five.
- **Against Munt** (gen 2 alone on the DOC against partial 3 alone through Munt, the slot's key and quartile keys): energy-weighted mean |dB| of 1/6-octave bands in 46 ms frames over the first second.

  | song | `hybrid-real` | `rom-tails` | `rom-whole-loops` |
  |---|---|---|---|
  | MI150 | 15.5 13.6 13.1 | 2.5 2.7 2.2 | 2.6 1.8 1.7 |
  | MI152 | 13.4 13.2 13.3 | 3.0 2.4 2.3 | 2.1 1.8 1.6 |
  | MI158 | 13.4 12.9 13.5 | 3.4 2.6 3.5 | 2.9 2.5 2.5 |
  | MI160 | 13.9 14.1 14.7 | 2.7 3.3 2.4 | 2.5 2.6 2.5 |
  | MI162 | 13.3 13.3 13.9 | 3.0 2.8 3.6 | 2.6 2.3 2.7 |

  docsim2 over the whole instrument hardly moves (MI150 −2.00 → −2.00 dB, MI152 −1.99 → −1.99): it compares loudness patterns after matching the level, so it doesn't see a tail 20 dB down or a timbre change inside it. (Measured before the contour guard; the guard accepted every Marimba tail.)
- **DOC RAM:** `rom-tails` none. `rom-whole-loops` +23 pages in MI150 and MI152, +7 in MI154, 158, 160, 162 and 166, −1 in MI163 (the 2 KB loop replaces a 2 KB attack and a loop); the fullest is MI162 at 187 of 238.
- *On the IIgs:* none new per tick. The same oscillators, OscConfig 3 and envelopes; a tail ends within the other generator's life, so no voice is held longer. MIDI Synth's envelope work for a longer decay segment is unmeasured.
- **On the emulated DOC** (`just midisynth-stealcheck "150 160 162 163" "hybrid-real rom-tails rom-whole-loops"`, GSSquared). All play to the end, with no notes dropped by MIDI Synth. Steals (dropped / held / release / cut short):

  | song | `hybrid-real` | `rom-tails` | `rom-whole-loops` |
  |---|---|---|---|
  | MI150 | 0/0/9/0 | 0/1/8/1 | 0/1/6/0 |
  | MI160 | 0/0/13/0 | 0/0/16/0 | 0/1/13/0 |
  | MI162 | 0/1/2/12 | 0/0/1/14 | 0/2/1/14 |
  | MI163 | 0/0/9/0 | 0/0/12/0 | 0/1/9/0 |

- **A side effect in the thinner (MI150):** Trombone 2's generator 1 (the PCM 23 one-shot) took a tail, and the refit lowered its second level (73 → 64 after `real_levels`). Its notes now fall below msthin's −12 dB audibility gate sooner, so 72 % of them start with none of its own audible (27 % before) and it counts as a lead (`LEAD_ALONE` 0.5). The thinner keeps a lead's notes, and in MI150 drum hits give way instead: 104 notes dropped against 80 (drums 42 against 15). Elsewhere the thinning is nearly the same: MI152 drops 60 notes against 55, MI161, MI166 and MI167 one more each, the other eleven songs the same.
- **Heard 2026-11-24** in GSSquared: "I think ROM.WHOLELOOPS sounds fantastic." Promoted the same day, including MI150's thinning change (Trombone 2 as a lead, more drum hits given way).

## ROM one-shots under quiet layers (`rom_quiet_layers`: in `hybrid-real` since 2026-11-24)
Promoted 2026-11-24 from the trial profile `rom-quiet-layers` (folder `Rom.QuietLayer`, gone now). The user, after hearing it and a brief on why the breath had to go: "I think this is good, let's accept the trial."

The rest of R2 (plans/midisynth-rom-all.md). The wave 53 and 54 loops were measured first, each partial alone through Munt (dry, held 1 s) against its whole sound, RMS over 0.05–1 s:

| sound | partial | key | level against the sound |
|---|---|---|---|
| Pipe Org 2 | p1, PCM 54 | 74 | −35.6 dB |
| Chorale | p3, PCM 54 | 63 | −34.2 |
| Panpipes | p3, PCM 54 | 76 | −37.3 |
| Shakuhachi | p2, PCM 54 | 69 | −31.9 |
| BottleBlow | p2, PCM 54 | 69 | −37.2 |
| Vibe 1 | p1, PCM 53 | 75 | −39.9 |

- **Wave 54, the breaths:** every one is more than 30 dB under its sound, the plan's bar for being worth a wave. None gets a loop of its own.
- **Wave 53 (Vibe 1):** a strike transient, not a loop worth playing. Against the whole sound it's −15 to −17 dB in the first 20 ms (keys 63, 75, 84), −30 to −35 dB by 50 ms and −38 to −42 dB after 0.1 s. The sampled attack already carries it. The OscConfig 0 plan is dropped.
- **What's left is the one-shot those breaths sit beside.** A generator that holds a PCM one-shot with other PCM partials next to it (Shakuhachi p1 PCM 49 + p2) wasn't a lone one-shot to `rom_oneshots`, so it stayed a sampled attack with a one-cycle loop. `rom_quiet_layers` (`msbank.oneshot_part`, `msrompcm.loud_mask`) leaves out such a generator's looped PCM partials when they're more than `QUIET_DB` (20 dB) under the whole sound, and plays the one-shot as R1 does, with that partial's own ROM envelope. They're measured against the whole sound, not the generator's loudest partial: Shakuhachi's breath is only 13 dB under its chiff in the attack but 30 dB under the sound. The one-shot itself is always kept, because a short sound measures quiet over a held note (PCM 49 is −22 dB against the sound).
- **What it changes:**
  - Shakuhachi gen 1 (MI165): PCM 49 alone, 105 ms, breath −31 dB left out.
  - BottleBlow (MI160, 162, 163): built as `single` before; now pairs, with PCM 29 as a ROM one-shot in gen 1 (80–180 ms; breath p2 −37 to −38 dB left out) and p3 + p4 sampled in gen 2. It takes Munt's balance between them, as R1 does.
  - Sax 1 (MI163): `single` before; now pairs, with PCM 30 (220 ms) as a one-shot in gen 2 (p3, PCM 31, −65 dB, left out) and the saw pair in gen 1.
  - This covers part of R1b for BottleBlow and Sax 1. Their in-between pan is lost: the pair sits on one side (`pairs kept on one side`).
- **Against Munt:** whole-sound band distance (1/6-octave bands, 46 ms frames, scratch script, each slot's score keys), 0–0.3 s / 0–1 s, `hybrid-real` → `rom-quiet-layers`:
  - BottleBlow: MI160 3.9–4.2 / 2.2–2.5 → 3.7–4.1 / 2.0–2.6; MI162 3.9–4.2 / 2.3–2.5 → 3.6–3.8 / 2.2; MI163 3.7–4.1 / 2.3–2.4 → 3.8–4.0 / 2.2–2.4.
  - Shakuhachi (MI165): 2.6–3.5 / 3.5–4.0 → 2.5–3.5 / 3.5–4.1.
  - Within ±0.4 dB: the measure can't tell them apart. What changes is the attack, which is now the ROM's own sample instead of Munt's render resampled into a sampled attack and loop. Only listening can judge it.
- **DOC RAM:** MI160 165 → 181 pages, MI162 187 → 219, MI163 149 → 165, MI165 141 → 148, of 238. MI162 is the fullest so far.
- *On the IIgs:* nothing new per tick. The same oscillators, OscConfig 2 for the one-shot, and the same envelopes.
- **On the emulated DOC** (`just midisynth-stealcheck "160 162 163 165" "hybrid-real rom-quiet-layers"`, GSSquared). All play to the end. Steals (dropped / held / release / cut short), `hybrid-real` → `rom-quiet-layers`: MI160 0/2/13/0 → 0/0/11/0; MI162 0/1/0/15 → 1/0/1/14 (one Kit B hit dropped by MIDI Synth); MI163 0/0/8/0 → 0/0/10/0; MI165 0/0/1/0 → 0/0/1/0.
- **Heard 2026-11-24** in GSSquared and promoted, including BottleBlow's and Sax 1's pairs kept on one side. Untried alternative, if the breath is missed: the one-shot generator's silent oscillator B playing the breath loop (it would share the one-shot's envelope, and MIDI Synth may have no OscConfig for once-plus-loop).

## ROM checks: one-shot ends and pitch per key (R0, 2026-11-24)
The last two checks of plans/midisynth-rom-all.md R0. They change no build.

**One-shot ends** (`tools/rom_oneshot_ends.py`). This covers every PCM one-shot partial of MI1's melodic slots, 39 cases at the slot's sampled key. Munt's render of the partial alone, trimmed by `msrompcm.trimmed_length` (−40 dB, 160-sample windows), was compared with `la32pcm`'s emulation of the same partial trimmed the same way.
- They agree to the sample in every case.
- Every trimmed end falls before the ROM wave's end at the TVP's step, and before the TVA's end. Examples: Xylophone at key 76, wave end 11,781 samples, last sound 10,125, trimmed at 7,840; Trombone 1 p3 at key 53, 23,831 / 15,104 / 12,480.
- So a stored attack never runs past where the MT-32 stops. What it leaves out is under −40 dB.

**ROM pitch per key** (`tools/rom_pitch_table.py`). The source is the LA32 step (`la32pcm.step` of `mt32tvp.base_pitch`, no pitch envelope), compared at every key each slot plays in MI1 (from the notes), against MIDI Synth's equal-tempered transposition of a wave sampled at the slot key.
- **The cause:** the LA32 truncates its step to 8 fraction bits (docs/mt32-rom.md). A slow step plays flat, by up to 45 c at the lowest keys. So a PCM partial's pitch doesn't move exactly a semitone per key, even at keyfollow 16.
- **The size:** MIDI Synth's own fine step (1.56 c, up to ±0.78 c per wave) is on top of these figures. Errors in cents, DOC against MT-32, weighted by notes:

  | sound | partial | songs | notes | median | p90 | worst |
  |---|---|---|---|---|---|---|
  | Xylophone | p1, PCM 34 | MI160, 162 | 494 | 8.4 | 15.4 | +28.4 (key 62) |
  | Trombone 2 | p1, PCM 23 | MI150, 151 | 243 | 7.8 | 21.5 | +30.9 (key 54) |
  | Fretless 2 | p1, PCM 36 | MI162 | 106 | 7.4 | 10.4 | −15.6 (key 39) |
  | Fantasy | p3, PCM 51 | MI160 | 42 | 5.9 | 7.4 | −16.2 (key 74) |
  | Shakuhachi | p1, PCM 49 | MI165 | 138 | 5.6 | 5.7 | +5.7 (key 72) |
  | Pipe Org 2 | p2, PCM 50 | MI153 | 195 | 5.3 | 12.9 | +26.9 (key 36) |
  | Trombone 1 | p3, PCM 23 | MI163, 165, 167, 168 | 109 | 3.3 | 12.0 | +23.0 (key 54) |
  | Panpipes | p1, PCM 28 | MI151, 152, 154, 160 | 402 | 2.6 | 5.1 | +56.5 (key 38) |
  | Marimba | p3, PCM 51 | 8 songs | 1349 | 2.4 | 10.5 | +28.0 (key 36) |
  | BottleBlow | p1, PCM 29 | MI160, 162, 163 | 252 | 2.0 | 6.6 | +11.5 (key 55) |
  | Elec Org 2 | p1, PCM 22 | 10 songs | 2623 | 1.9 | 6.7 | +23.3 (key 38) |
  | Marimba | p1, PCM 32 | 8 songs | 1349 | 1.9 | 5.8 | +14.8 (key 45) |
  | Vibe 1 | p3, PCM 33 | MI161, 162 | 234 | 1.7 | 6.1 | −9.5 (key 80) |
  | Fr Horn 1 | p3, PCM 23 | MI167, 168 | 198 | 1.3 | 13.0 | −20.7 (key 76) |
  | Violin 2 | p1, PCM 46 | MI161 | 54 | 1.3 | 4.0 | +10.4 (key 66) |

  Sax 1, Vibe 1 p1 and Taiko (one key) are within 5 c.
- **Keyfollow under 16:** the wave 54 breaths (keyfollow 4–13; left out of their generators or sampled into a mix) and Ice Rain p3 (PCM 106, keyfollow 5, MI162, 14 notes, 2.2–4.5 semitones) barely follow the key. Inside a sampled mix that can't be fixed at all.
- **What a fix needs:** MIDI Synth tunes a wave, not a key, so following the ROM needs zones with their own tuning. That's R3's zones by key range (plans/midisynth-rom-all.md). It's clean only where the PCM partial has a generator to itself (the ROM one-shots and ROM loops); inside a sampled mix, a flat PCM partial sits against an in-tune synth partial.
- **Not judged by ear.** Most of the worst cases are short attacks (Panpipes 124 ms at key 72, longer lower), where 10–30 c is hard to hear. The sustained ones are Marimba's wood (wave 51 whole) and Pipe Org 2's wave 50 at the bottom of their ranges.

## Key zones with the ROM's level and pitch (`rom_key_zones`: in `hybrid-real` since 2026-11-25)
Promoted 2026-11-25 from the trial profile `rom-key-zones` (folder `Rom.KeyZones`, gone now). The user, listening in GSSquared: "It's clearly as good or better. The difference just isn't huge. I'd promote it."

R3 of plans/midisynth-rom-all.md, with the pitch finding of "ROM checks" above folded in. Each melodic slot of `hybrid-real` becomes up to 8 key zones (`rom_key_zones`, `msbank.key_zones`). They're wavelists sharing the slot's waves, each with its own oscillator volumes and tunings:
- **Level per key:** the TVA's key bias (`mt32tva.basic_amp`, 0.376 dB per amp unit, `mt32tva.AMP_DB`) against the slot key, set **per oscillator**:
  - an oscillator playing a ROM partial straight takes that partial's bias;
  - the synth loop beside a ROM attack (OscConfig 1) takes the generator's other partials' bias;
  - a sampled oscillator takes the mean of its generator's partials.

  The per-oscillator rule matters because the parts differ. Panpipes' PCM 28 attack is 21.4 dB down at keys up to 39 (MI160), but its square partial only 7.1.
- **Pitch per key:** only for an oscillator that plays a PCM partial straight from the ROM (`Melodic.rom_partials`: the ROM one-shots, ROM attacks, ROM loops and the whole wave 51). It's the LA32's own pitch at each key (`la32pcm.step` of `mt32tvp.base_pitch`: the 8-bit truncation and the keyfollow) against MIDI Synth's equal-tempered transposition from the slot key, added to the oscillator's tuning (MIDI Synth's fine step is 1.56 c). A sampled mix gets no correction. Its PCM partial is mixed with synth partials that LA32 tunes exactly.
- **Zones:** every key the song plays in that slot is weighted by its notes, and each zone plays the note-weighted mean of its keys. Dynamic programming chooses the fewest zones that leave every key within `ZONE_DB` (1 dB) and `ZONE_CENTS` (3 c). Where 8 aren't enough, it chooses the 8 with the least note-weighted squared miss.
- **What's left:** the build log gives each slot's worst key. All slots but these end within 1 dB and 3 c of every key, the ROM's pitch to within MIDI Synth's fine step on top. These needed more than 8 zones:
  - Xylophone, MI160: 15.7 c; it was 28.4 c with no zones;
  - Marimba, MI160: 3.6 dB, 12.1 c, over keys 48–89 with three ROM oscillators;
  - Trombone 2, MI150: 6.3 c;
  - Elec Org 2: 4.0 and 5.4 c in two songs;
  - Marimba in two other songs: 4.8 c, one of them 1.8 dB.
- **Largest moves** (MI160):
  - Panpipes at keys up to 39: −21.4 dB (attack) and −7.1 dB (square), −56.5 c.
  - Marimba at keys 88 and up: −31.6 dB (gen 1's PCM 32 attack) and −18.8 dB (its wood).
  - Xylophone at key 89 and up: +22 c.
  - Elsewhere: Elec Org 2 is up to +3.4 dB at its lowest keys and −2.9 dB at its highest; Pipe Org 2 (MI153) is −3.4 dB and −27 c at the bottom.
- **DOC RAM:** unchanged in every song, because the zones share the waves. The bank file is the same size: an InstrumentRec always holds 8 wavelists per generator.
- **Thinning:** nearly unchanged; the quieter high keys let msthin end a few more silent tails. Notes dropped: MI152 60 → 46, MI153 9 → 8, MI154 11 → 9, MI158 6 → 5, the rest the same.
- **On the emulated DOC** (`midisynth-stealcheck`, GSSquared, songs 150, 153, 160 and 167). All play to the end, with no notes dropped by MIDI Synth. Steals (dropped / held / release / cut short), `hybrid-real` → `rom-key-zones`: MI150 0/0/12/0 → 0/0/7/0; MI153 0/0/2/0 → 0/0/3/0; MI160 0/0/11/0 → 0/1/11/0; MI167 0/0/4/0 → 0/0/3/0. MI160's `hybrid-real` figures are from the 2026-11-24 run of `rom-quiet-layers`, which equals today's `hybrid-real`: today's run of it hit GSSquared's `state_get` timeout partway.
- *On the IIgs:* nothing new per tick. At each note-on MIDI Synth scans a generator's wavelists for the first TopKey above the key, now up to 8 compares instead of 1. That's unmeasured, and small next to the note-on's oscillator writes.
- **Heard 2026-11-25** in GSSquared: as good or better, a small difference (expected: most notes move under 1.5 dB and a few cents; the big moves are on a few extreme notes).

## Whole ROM loops in their own generator (`rom_loop_layers`: in `hybrid-real` since 2026-11-28)
Promoted 2026-11-28 from the trial profile `rom-loop-layers` (folder `Rom.LoopLayers`, gone now). The user: "I think this is a neutral change; if it's conceptually more accurate, let's keep it." It is: Fantasy's partial 3 now plays from the ROM in a generator of its own, and the whole note scores closer to Munt. The rebuilt `hybrid-real` is byte-identical to the trial (48 files).

This is R1b of plans/midisynth-rom-all.md, its last sound. The design per sound (`msbank.hybrid_parts`) turned MI160's Fantasy into `single`: the whole sound in generator 1, copied to generator 2 so it pans 0.71 left as the MT-32 does. That was because its generator 2 alone is odd (−14.4 dB and +1.2 dB alone; `ODD_ALONE_DB`). So the whole wave 51 loop that `rom_whole_loops` builds for its partial 3 was thrown away. A ROM attack or one-shot already keeps a lopsided sound as pairs on one side. `rom_loop_layers` lets a whole ROM loop (`msbank.is_whole_loop`: its attack is its loop) do the same.
- **Fantasy, MI160:**
  - generator 1 plays partials 1–2 (the two slow synth partials, rendered without partial 3);
  - generator 2 plays partial 3, wave 51 whole: 8192 B, 5.798 loops/s at key 69, with ROM envelope A127/31 D100/21 49/22 S18/2;
  - partial 4 is left out (more than 30 dB down, `QUIET_PART`), where `single` rendered all four;
  - key zones now tune generator 2 by the LA32's step per key: +2.5 c at keys up to 66, +7.4 c at 67–68, +3.0 c at 69–71, +0.4 c at 72–73 and +16.2 c at 74 and up.
- **Refused: a loop whose partial glides,** because a loop plays one pitch. `msrompcm.glide_cents` takes the span of the TVP's pitch from 50 ms to the hold. The rule takes the loop only up to `GLIDE_CENTS` (10 c). MI162's Ice Rain p3 (PCM 106, pitch envelope depth 8) spans 816.5 c at key 90. That's the 4234 → 2641 Hz glide of docs/ninjatrackerplus.md "Layered sounds". Built without this check, Ice Rain was the one other sound taken, and it gained nothing (docsim2 over the whole note −2.44 → −2.50 dB, the first 0.3 s −16.39 → −15.80). It also cost 16 pages (MI162 219 → 235 of 238) and 5 s more cut by the thinner, so it stays `single`. Fantasy's and Marimba's wave 51 glide 0 c.
- **Scores** (`msbank.score_db` against dry Munt at keys 67, 69 and 71; lower is closer), `single` → trial:
  - whole note −2.40 → −3.14 dB;
  - first 0.3 s −14.42 → −13.18 dB, a little further off.
- **Pan:** both generators go left. `msstereo.place` puts a pairs sound with a left share over 2/3 on one side, `together` or not, where `single` played 0.71 left and 0.29 right. That's the trade-off the plan names.
- **Only MI160 changes.** All other banks, waves and sequences are byte-identical to `hybrid-real`.
  - DOC RAM 181 → 213 pages of 238: the 8 KB loop.
  - Thinning: notes dropped 581 → 591, 73.5 → 73.2 s cut.
- **On the emulated DOC** (`just midisynth-stealcheck 160 "hybrid-real rom-loop-layers"`, GSSquared, 2026-11-28): both play to the end, with 2142 of 2146 and 2131 of 2136 notes matched. Steals (dropped / held / release / cut short), `hybrid-real` → `rom-loop-layers`: 0/1/16/1 → 0/1/13/0. One of the 13 is a Fantasy release (33.25 s, 0.05 s lost). Fantasy's release tails: median 0.09 → 0.06 s (model 0.10).
- *On the IIgs:* nothing new per tick and the same voices. Generator 2 now plays its own wave instead of generator 1's copy, so the oscillator writes at note-on are the same.
- **Hard to hear, on the MT-32 too.** MI160 has 42 Fantasy notes on channel 7, in phrases at 27.5–35.0, 43.1–45.1, 70.8–78.3 and 85.7–91.8 s. They're held only 0.04–0.53 s at velocities 21–73, while the synth partials take about 1 s to swell. Fantasy's part through Munt alone has an RMS of −47.8 dBFS over its span, against −25.3 for the whole song: about 22 dB under the mix. What does sound in those short notes is mostly partial 3, the wave 51 layer, which starts at once.
- **Listen to:** folder `Rom.LoopLayers` against `Hybrid.Real`, MI160, at the phrases above. Is the wave 51 shimmer worth Fantasy sitting fully on the left? The user couldn't pick Fantasy out in the song (2026-11-28), so solo renders were made for a comparison: Munt's channel 7 alone, and each bank's Fantasy through the offline DOC renderer.
- **Heard 2026-11-28:** neutral, and kept because it's closer to the ROM's design.

## Each sound at its median velocity (`rom_median_velocity`: in `hybrid-real` since 2026-11-29)
Promoted 2026-11-29 from the trial profile `rom-median-velocity` (folder `Rom.MedianVel`, gone now): `plans/midisynth-rom-all.md` R4a. The user: "159 sounds much better now!", "165 also improved.", "Yeah, it's a keeper."
- **Why.** The bank sampled every sound at velocity 100: its Munt renders (`munt.render`'s default), its ROM envelopes (`mt32tva.rom_envelope`) and its key zones' levels (`basic_amp`). MI1 plays mostly at velocities 48–80, and on the MT-32 velocity moves more than the level:
  - the TVA times (`time_velo_sens`: the attack);
  - each partial's level (`velo_sens`), and so the balance between the generators;
  - the TVF cutoff, so the brightness of the synth partials. Their loops are Munt renders: the ROM holds only their parameters.
- **The count that found it** (R4's first step, 2026-11-29). For each pitched note of the 16 songs, the ROM TVA of each partial at the note's key and velocity was compared with the bank's reference. A note counted when an envelope time (attack, fall to −10 dB, fall to −20 dB, held 1.5 s) differed by more than 25% and 10 ms, or when the balance of the timbre's two partial pairs moved more than 2 dB with velocity. Against velocity 100, 2144 of 7915 notes counted. Against each sound's median velocity in its song, 525 did: Marimba 343 (163 by key, 224 by balance), Pipe Org 2 64 (52 by key), Vibe 1 44, Panpipes 35, Fr Horn 1 16, and 13 sounds none. Most of the spread was the reference, not the notes. The TVF's share isn't in the count.
- **What it does** (`msbank.at_velocity`, `song_spec` `velocity`):
  - each sound's renders, ROM envelopes (and longer tails) and key-zone levels are made at its median velocity in the song;
  - its parts' loudness is then scaled back to velocity 100's, by the ratio of two full renders' peak RMS (1024-sample frames). The bank's volumes and `real_levels` take velocity 100 as their reference, so a note's level still comes from its velocity once, and only the sound's shape follows the render's;
  - drums stay at velocity 100;
  - it doesn't reach `stereo_render`'s slots, and msbank refuses the combination.
- **Changes:**
  - MI160 (generator loudness, gen 1 / gen 2): Marimba 0.024/0.017 → 0.021/0.010 (the wood about 3.6 dB down against the body); BottleBlow's breath one-shot 0.074 → 0.052 (about 3 dB down); Fantasy's gen 2 0.013 → 0.010; Panpipes' ROM attack about 3 dB closer to its loop. The song is raised 6.1 dB by `real_levels` instead of 7.1, and the notes dropped by the thinner are unchanged (591).
  - MI159: Chorale plays at a median velocity of 29, the furthest from 100 of any sound, so its synth loop is rendered much darker and its envelope has the soft notes' timing. The levels barely moved (the song is raised 4.0 dB instead of 4.1), so what was heard is the tone.
  - MI165: Shakuhachi (median velocity 73) has its breath one-shot about 2 dB up against its body (gen 1 0.052 → 0.066).
- *On the IIgs:* nothing new; the bank layout, the notes and the voices are the same.
- **Not run:** the DOC steal check (nothing about the voices changed).
- **Next:** R4b, slot copies for what is left (mainly Marimba and Pipe Org 2, by key), is set aside (the user, 2026-11-29). NTP may gain the same way (`plans/backlog.md`).

## Two notes in one voice (`share_layers`, `share_chords`, `drop_doubled`: in `hybrid-real` since 2026-11-29)
Promoted 2026-11-29 from the trial profile `share-all` (folder `Share.All`, gone now, with the single-switch trials `share-layers`, `share-chords` and `drop-doubled`): `plans/midisynth-polyphony.md` (the per-song table and the full rules). The user: "I like share.all! Let's make it the default."
- **Why.** Each of MIDI Synth's 7 voices has two generators, and each oscillator its own tuning (ERS 14-23), so a sound that fits in one generator leaves room for a second note. MI160 lost 591 of its 2727 notes to the thinner; 161 times its Xylophone and Panpipes start the same note together, and its organ plays three-note chords.
- **What it does** (src/migs/msshare.py, msthin):
  - `share_layers`: two parts' notes struck together (within 20 ms, similar lengths) play on one new slot, generator 1 the first part's sound, generator 2 the second's, tuned to their interval; `share_chords`: two notes of one part's chord the same way. Only while at least 7 notes are held; slots with pitch bends or sustain are left out. A kind (slot, slot, interval) needs 8 pairs and a free slot; 24 if a two-generator sound needs its `single` design sampled for it (DOC RAM). Pairs more than 3 dB off their kind's median balance stay apart.
  - each generator panned to its sound's side; a pair ends at the later note-off, with the louder note's velocity;
  - `drop_doubled` (msthin rule D): a note whose pitch class others already sound gives way first.
- **Changes** (notes lost to thinning, a shared note counting two): MI160 591 → 373, MI162 200 → 136, MI168 73 → 45, MI163 60 → 33, MI152 50 → 31, MI150 80 → 63, MI159 17 → 7, MI161 24 → 14, MI167 33 → 23, MI165 49 → 44; 1220 → 809 over the 16 songs. DOC RAM up where a single form was sampled: MI160 213 → 232 pages, MI163 165 → 192.
- **Known costs:** a shared organ note loses its pair's beating; in MI160 the Xylophone sits about 2 dB lower under the Panpipes than apart. MI160's organ+bass and organ+Marimba slots read −40 and −11.9 semitones against −16 and 0 by an offline f0 estimate (likely the organ's harmonics); the user heard nothing out of tune (2026-11-29).
- *On the IIgs:* fewer notes and voices for the same work per voice; unmeasured. The DOC steal check wasn't run.
- **Fixed 2026-11-29: notes held to the next strike.** The user heard "some low sustained notes" in MI152 from about 20 s that Munt doesn't have. `msshare.share` re-sorted the sequence with note-offs first within a tick, which put a zero-length note's note-off before its note-on; MIDI Synth pairs a key's note-offs first in, first out, so each later note of that key then ended at the next one's note-off. MI152's organ (key 45: 50 ms notes held 0.5–1 s) had 40 pitched notes held more than 50 ms past their source length, MI167 and MI168 a few; now none in any song checked (MI152, MI159, MI160 against their pre-thinning sequences; the rest against the pre-sharing build). The sort now keeps the items' order within a tick (tests/test_msshare.py). Heard after the fix: "You fixed it".

## Release tails (`rom_release_tails`: in `hybrid-real` since 2026-11-29)
Promoted 2026-11-29 from the trial profile `rom-release-tails` (folder `Rom.RelTails`, gone now).
The user, 2026-11-29: "the pan flute "whoosh"es in 160 often get cut off in a way that's disappointing." Heard: "Things do in general sound better with this change!"; promoted.
- **Not the thinner.** Of MI160's 186 Panpipes notes, 140 keep their full length and 46 end at most 19 ticks (80 ms) early; none are dropped.
- **The release.** `mt32tva.fit_rom_envelope` gave each ROM envelope a single release segment to 0, timed to the MT-32's −20 dB point and no slower than rate 20. MIDI Synth's segments are linear in level, so in dB the fade falls ever faster and ends in a drop from about −20 dB. Panpipes at key 76, 20 ms steps after note-off (linear, as GSSquared plays): MT-32 −3 −8 −13 −17 −23 −27 −32 … −62; `hybrid-real` −3 −5 −7 −10 −14 −23, then silent (about 120 ms).
- **What it does** (`rom_release_tails`, msbank `--rom-release-tails`, `mt32tva.release_tail`): the three release segments (EnvelopeRec bytes 8–12) follow the ROM's fade, breakpoints where it crosses two dB thresholds picked for the least mean dB error, down to −40 dB (`RELEASE_TAIL_DB`). The limits that make it cheap, each found by a build that cost too much:
  - only for a sound with a sustain level: the breakpoints are absolute levels, so a note released early in its decay, below them, would rise to them;
  - from at most 60 ms past the old release's end (`TAIL_EXTRA_S`) and 0.3 s (`RELEASE_TAIL_MAX_S`), and reaching 0 within 50 ms of that. MIDI Synth can't cut a release short (msthin frees a voice only by moving the note-off earlier), so a tail holds its voice. Without the limit, Marimba's quiet ring kept voices for 1–2 s, and the thinner dropped 1347 of MI160's notes instead of 308;
  - and ending in time from level 127 as well as from its note-off level (a note released at its peak starts every segment higher; a rate timed for Marimba's 2 levels from its sustain took seconds from 110).
- **Result:**
  - Panpipes (MI160, velocity 53) through the real DOC's curve: −3 −8 −13 −16 −21 dB, then the register floor about −30 dB under the note, against `hybrid-real`'s −3 −8 −17 and gone 40 ms sooner. In GSSquared (linear): −3 −5 −7 −8 −9 −10 −14 −22, then silent at about 160 ms.
  - Longer tails also in Shakuhachi (MI165), Pipe Org 2 (MI153), Chorale (MI159), Str Sect 3 and Fr Horn 1 (MI167), Violin 2 (MI161), Trombone 1 and 2 (MI150, MI163, MI165, MI167, MI168), BottleBlow (MI160, MI162, MI163) and Fantasy (MI160).
  - Notes dropped by the thinner: 734 over the 16 songs against 692 (MI160 316 against 308; MI151 28/18, MI167 24/16); releases cut 535 against 412.
- *On the IIgs:* MIDI Synth already runs three release segments; voices are held up to 60 ms longer. Unmeasured. The DOC steal check wasn't run.

## Measured: the DOC volume MIDI Synth writes (2026-11-21)
`just midisynth-voltest` (`src/migs/midisynth_voltest.py`) boots `MI.MSVOL.PO` in GSSquared v1.1.0 and reads the Ensoniq state blob through gs2-mcp `state_get`. Every figure is the median DOC volume register at 7.159 MHz, for a wavelist volume (`vol`), a velocity, an envelope gain and a CC7.
- **Ensoniq's device id is 21 in GSSquared v1.1.0, not 22.** v1.1.0 renumbered the devices (commit 76e0dd2 removed `DEVICE_ID_IIE_MEMORY`). GSSquared's Docs and gs2-mcp v0.1.5 still say 22; the source says 21 (`src/Device_ID.hpp`, `soundglu.cpp:591`). `src/migs/gs2client.py` now tries 21, then 22. Since gs2-mcp v0.1.9 (our pin since 2026-12-28) tools take names (`state_get` `device_name="ENSONIQ"`, `tap_key` `key="RETURN"`); it still accepts the numeric `device_id` and `scancode` our tools send, reading both 21 and 22 as the Ensoniq (its `internal/mcpserver/legacy.go`).
- **Wavelist volume** (velocity 127, CC7 127, gain 0). The register has a floor of 16.

  | vol | 0 | 8 | 16 | 32 | 48 | 64 | 80 | 96 | 112 | 120 | 127 |
  |---|---|---|---|---|---|---|---|---|---|---|---|
  | register | 16 | 16 | 16 | 32 | 47 | 64 | 79 | 94 | 109 | 119 | 125 |

  At velocity 100: vol 32 gives 28, 64 gives 56, 96 gives 81, 127 gives 109.
- **Velocity** (vol 127, CC7 127):

  | velocity | 1 | 16 | 32 | 48 | 64 | 80 | 96 | 112 | 127 |
  |---|---|---|---|---|---|---|---|---|---|
  | gain 0 | 16 | 28 | 44 | 57 | 71 | 86 | 100 | 114 | 125 |

  Gain 4: velocity 1 gives 48, 64 gives 88, 127 gives 125. Gain 10: always 128, where the register saturates.
  Gain 0 at vol 64 (2026-11-23, in the gain-10 slot): velocity 1 → 16, 16 → 16, 32 → 22, 48 → 28, 64 → 35, 80 → 43, 96 → 50, 112 → 57, 127 → 62. That is half of vol 127's at every velocity: the register is the volume times the gain's velocity table, then the floor of 16.
- **CC7** (vol 127, velocity 127): 127 gives 125, 96 gives 94, 64 gives 62, 32 gives 31, 16 gives 15, 1 gives 7, 0 gives 7.
- **Sustain level** scales the same way (sustain 96 gives 94, 64 gives 62, 32 gives 31).
- **So** the register is about the wavelist volume times a velocity factor times CC7, all linear, with a minimum of 16. That is the DOC's own volume scale, which on real hardware isn't linear (`config/doc-volume.toml`, docs/es5503.md).
- **The option `doc_volume = true`** (msbank `--doc-volume`; `src/migs/msvolume.py`, `tests/test_msvolume.py`; trial profile `best-real`, folder Best.Real = `best-stereo` plus the remap): each used wavelist volume v maps as a MOD volume m = v/2 through `docvolume.measured_map` (the measured curve, as NTP uses it), times 2. It runs after the stereo split, so the two halves of a split instrument remap separately.
  - Exact only at full velocity: velocity scales the register afterwards, so soft notes stay quieter than the MT-32's.
  - Quiet in emulators, whose DOC is linear, by design.
  - Not heard, and not measured on real hardware.
  - **Cost on the IIgs:** none; only the bank's volume values change.

## Real levels (trial profile `hybrid-real`, folder `Hybrid.Real`, 2026-11-23)
The user asked to double-check every note's volume, given that we correct for a real DOC's volume curve.
- **The audit.** Every note of the 16 songs, through MIDI Synth's measured register model (above: volume × the velocity gain's table × CC7 × envelope level, floor 16, at most 125 at full scale) and the real chip's measured curve (`config/doc-volume.toml`, per register at MOD × 1020/256).
  - **MIDI Synth uses only half of the DOC's volume range.** Its loudest register, 125, is MOD 31 on NTP's scale: 7.7 dB below the chip's top, at the start of the curve's steep part. Velocity (our banks: gain 4), CC7 and the envelope then scale it down linearly, into the foot. MI1's CC7s are 50–127, and MI1's velocities are mostly 16–90.
  - **Today's banks (`pairs-hybrid`, with `doc_volume`):** of 10,635 notes, the median peaks at register 32; 32% at 27 or under, which is NTP's audible floor; 19% at 23 or under, in the null (−52 dB). Whole parts sit there: MI152's Marimba (median register 15), MI159's Elec Org 2 and Chorale, MI162's Xylophone and BottleBlow, and Kit A in several songs.
  - **Checked in GSSquared** (`midisynth-stealcheck` logs of MI160): the registers MIDI Synth wrote were 0.9–1.0 of the model for sounds that sustain. Sounds that decay before the next 17 ms sample read lower (Acou Bass2 0.56, Fantasy 0.30).
  - **`doc_volume` can't fix it, and its scale is off.** It remaps only the wavelist volume, which velocity, CC7 and the envelope then scale linearly. It also reads a register v as MOD v/2, where NTP's register is MOD × 4. Note by note against the uncorrected bank on an emulator (a linear DOC), `pairs-hybrid` on the real curve peaks a median 11 dB too low (10–90%: −19.8 to −1.1 dB), with 83% of notes more than 3 dB off. Held levels are more than 3 dB off for 36% of notes whose held level is within 30 dB of the song's loudest; the floor keeps tails up (Marimba +6.9 dB, Acou Bass2 +6.2).
  - **Against Munt** (a velocity and CC7 render of each sound at its median key): on a linear DOC, the uncorrected bank follows Munt's velocity response within about 2 dB per sound. The remaining offsets per sound come from sampling, not from velocity.
- **The trial `real_levels`** (msbank `--real-levels`, replaces `--doc-volume`; `msvolume.real_levels`, tests in `tests/test_msvolume.py`):
  - Each note's level is carried by its velocity, at velocity gain 0, which reaches registers 16–125 at volume 127.
  - Each note's intended level is its linear register: what an emulator plays from the uncorrected bank, at velocity gain 4, its CC7 and the envelope's peak.
  - The song is raised so its loudest note is register 125 (+4.1 to +8.6 dB). Each note then gets the register whose measured level is the same distance below register 125's.
  - CC7 becomes 127. Every zone's loudest oscillator plays at volume 127, and the envelope's peak level is 127.
  - The other oscillators (the quieter generator, stereo halves) and the envelope levels go through the curve at the slot's median note register.
  - Each envelope segment's rate is re-picked so its level on the real chip follows the linear segment, to 40 dB below the peak (`_matched_rate`). A ramp to 0 that kept its time fell into the foot early: Acou Bass2 was −16 dB over 0.6–1.0 s. So fades get longer: Acou Bass2's decay goes from 1.05 s to about 2.1 s.
  - It runs before thinning, so msthin plans voices with these envelopes. msthin still judges "faded" (12 dB) on envelope level × velocity, which is now in register terms: a note counts as faded later than it sounds.
- **Measured (offline, note by note; real curve for the trial, linear DOC for the intended level; dB re each song's loudest note):**
  - Peaks: median −0.4 dB, 10–90% −1.6 to +0.1. No note is more than 3 dB off (`pairs-hybrid`: 83%).
  - Held levels within 30 dB of the song's loudest: median −0.1 dB, 10–90% −1.4 to +0.2, and 2% of notes more than 3 dB off (`pairs-hybrid`: 36%). The worst are Fantasy (−3.8 dB: its slow attack ramp is in the foot longer), Taiko (−1.6) and Acou Bass2 (−1.3).
  - Notes peaking at register 27 or under: none (the uncorrected bank: 21–47% per song). Median peak register per song: 55–108 (uncorrected: 17–47).
- **In GSSquared** (`just midisynth-stealcheck "160" "pairs-hybrid hybrid-real"`): MIDI Synth writes the modelled registers. Sustaining sounds read 0.94–0.99 of the model, the logged median peaks are 45–84 (`pairs-hybrid`: 11–45), and every CC7 is 127. Steals in MI160: dropped 0 (`pairs-hybrid` 0), held 1 (4), release 10 (16), cut 4 (5).
- **Thinning (2026-11-23, after the user heard crucial notes missing in `Hybrid.Real`).** The first build dropped 1408 notes against `pairs-hybrid`'s 1269, and different ones: MI160 lost 121 notes that `pairs-hybrid` keeps, MI162 42 (38 of them Kit A), MI163 28. Two causes, both fixed for `real_levels` banks only (msbank passes them with `--real-levels`):
  - **msthin judged levels in register terms.** Its tests (12 dB faded, 3 dB same-part, lead detection's 12 dB audible gate, SILENT) used envelope level × velocity, which here are registers for the real curve, not loudness. MI151's Trombone 2 and MI165's Syn Brass4 stopped being leads, and MI160's Xylophone fell from 77% to 57% of notes starting alone. Fix: `thin(loudness=msvolume.real_loudness())`, each note's amplitude through the measured curve. Leads then match `pairs-hybrid` in every song.
  - **Matched fades end in silent time.** A fade stretched to sound right on the real chip spends its last part under register 27, where the chip plays −48 to −52 dB, and holds its voice there. That's MI160's Xylophone decay (0.13 → 0.29 s) and MI163's Kit B held decay (0.28 → 0.54 s per hit). In MI162 every pitched part is a lead, so drum hits were dropped instead. Fix: rule 0 (`thin(silent_first=True)`): any note, drum hits included, whose level is down to SILENT (−36 dB re register 125) gives way first. Its note-off moves earlier, which can't be heard. Rule 0 ends 673 silent tails over all songs.
  - Found by thinning one ingredient at a time (scratch experiments): swapping MI163's velocities changed nothing, while swapping Kit B's envelope alone took drops from 59 to 85.
  - **After:** 1262 notes dropped over all songs (`pairs-hybrid` 1269). Per song the notes either profile drops alone now nearly balance: MI160 39 against 34 (from 121 against 36), MI162 9 against 9, MI163 none. Lead notes dropped: none in MI160 and MI163 in either profile, and MI165 12 against 10.
  - **In GSSquared** (stealcheck, MI160 and MI165): MI160 `hybrid-real` dropped 1, held 1, release 15, cut 1 (`pairs-hybrid` 0, 3, 14, 5). MI165 `hybrid-real` had release 3: Shakuhachi tails below −20 dB, taken with voices free (`pairs-hybrid` 0).
  - **A weakness in both profiles:** in MI165 every pitched part is a lead, including Syn Brass4's four-note pad (62% of its notes start alone). When eleven notes want seven voices (tick 752: the pad, Trombone, bass, two Shakuhachi notes and three drums), the Shakuhachi tune loses 10 notes in `pairs-hybrid` and 12 in `hybrid-real`, while the pad keeps its four. Trial `hybrid-pads` below.
- **Pads give way (msthin rule P, `pads_give_way`; trial profile `hybrid-pads` 2026-11-23, the default in every thinned profile since the same day).** The user asked to try it after hearing `Hybrid.Real` ("overall it's sounding really good"). A lead's note that would otherwise be dropped ends a held note of another lead part holding at least `PAD_NOTES` = 3 notes, and more than its own part would. It takes an inner note first, then the bottom one, never the top: judged by the pad's keys sounding at that moment. `_roles` judges each note at its own onset, so a chord struck a tick apart upwards is all "top" (MI165's Syn Brass4 at ticks 407–410).
  - Over all songs: 7 pad notes ended early (MI165 6, MI150 1); 1248 notes dropped (`hybrid-real` 1262). MI165's Shakuhachi keeps 8 of the 12 notes it lost, and 3 Kit A and 3 Kit B hits come back. MI150 keeps an Acou Bass2 note and loses a Trombone 2 note struck in the same tick. The other 14 songs are unchanged.
  - In GSSquared (stealcheck): MI165 dropped 0, held 0, release 3 (Shakuhachi tails below −20 dB, as `hybrid-real`); MI150 dropped 0, held 0, release 8 (Marimba).
  - **Status:** heard 2026-11-23 (the user): "sounds great!". Promoted: msthin applies rule P by default in every thinned profile, and the profile `hybrid-pads` is gone. Pad notes ended / notes dropped over all songs after the rebuild: `pairs` 5 / 1179, `pairs-rom-attack` 5 / 1264, `pairs-hybrid` 5 / 1256 (1269 before), `hybrid-real` 7 / 1248. Cost on the IIgs: none (note-offs move).
  - Cost on the IIgs: none (note-offs move, as before). msthin's own run is slower (a curve lookup per level test), offline only.
- **Status:** heard 2026-11-23 in GSSquared, after the thinning fixes (the user): "overall it's sounding really good", then "hybrid-real is the winner, and the only trial that survives". The profiles `pairs`, `pairs-rom-attack` and `pairs-hybrid` were retired, so MI1's only per-song MIDI Synth profile is `hybrid-real`: the design per sound, ROM attacks and real levels. In emulators, whose DOC is linear, quiet parts come out too loud and the whole mix is compressed; it is meant for a real IIgs. **Cost on the IIgs:** none. It writes the same events with other velocity and CC7 values, plus other bank volumes and envelope bytes.

## Measured: steals and release tails on the DOC (2026-11-21)
`just midisynth-stealcheck "160 162 163" "best-thin best"` (`src/migs/midisynth_stealcheck.py`, tests in `tests/test_midisynth_stealcheck.py`) builds `MI.MSSTEAL.PO` (MSPLAY with only those songs and profiles) and boots it in GSSquared v1.1.0 at 7.159 MHz. It plays each song through the MSPLAYMB mailbox and samples all 32 oscillators about every 17–33 ms into `build/monkey/seq/stealcheck/<profile>/MI<n>.jsonl`. `analyse` re-reads the logs (`report.txt`).
- **How it judges.**
  - A voice is oscillators 4v..4v+3, v = 0–6. It sounds while any of them runs, and a new note starts when generator 1's frequencies change or its oscillator A starts again.
  - Each SEQ note is matched to the voice that starts within 60 ms of its expected time and plays its zone's wave pages at its frequency.
  - The emulated clock runs about 0.9% slow against the sequence's nominal tempo: the offset falls from +0.54 to −0.27 s over MI160's 94 s. Two passes handle this: the first is tracked by the median of the last 9 matches, the second starts from its straight-line fit.
  - Result types:
    - *dropped*: a note never seen. Not counted when it would last under 2 samples.
    - *held*: the voice was taken for another note before the note-off.
    - *release*: taken before the envelope model frees it.
    - *cut*: the voice halted before both the note-off and the model's end, and stayed idle (MIDI Synth ended the note itself: not a steal).
- **Harness facts.**
  - The live mailbox is in bank 3 (a stale copy sits in bank $7F; validate a hit with command 4 and reset the stale copy).
  - Searching banks 0–1 with gs2-mcp `find_mem` reads the $C0xx soft switches and hangs MSPLAY's polling, so search banks 2–$7F only.
  - MSPLAY's 60 Hz tick (`lasttick`, 90 bytes before the signature) gives the emulated time.
- **New MIDI Synth facts** (from MI160's kits and bass):
  - **Keys below 36 are raised by octaves into 36–47.** Keys 0–10 play 36 up, and bass keys 28 and 31 play one octave up, on both oscillators. (The ERS says the tuning table holds semitones 36–96.)
  - **A zone takes the keys below its TopKey.** At its TopKey, the next zone's wave plays. ERS p.18 says "greater or equal".
  - So MI1's kit hits at keys 0–10 play the next zone's sample about 8× too fast. Kit B, for example, gets frequency 933 instead of 117, about 48 KB/s instead of the intended 6 kHz. Most hits end before the next sample, so the kits' "dropped", "cut" and "held" counts below are artefacts of this, not steals. This was a bank bug, fixed the same day (next section).
  - **Bass notes below key 36 end early.** In MI160, Acou Bass2 voices for keys 28–35 sounded a median 0.03 s (best) against 0.15 s held, while keys 36 and up lasted as the envelope model says (0.17 s median). Every bass "dropped" and "cut" note in MI160 is below key 36: best-thin 18 + 19 of its 83 low notes, best 40 + 39 of 91, against none of the 94–101 notes at 36 and up. MI163 is the same: best-thin 4 + 17 of its 25 low notes, none of the 76 above. The cause, found the same day with `just midisynth-keytest`: below key 36 MIDI Synth runs every decay segment instantly, and Acou Bass2 has sustain 0 (next section). Fixed by moving such slots up by octaves with their tuning down (`mskeys`).
- **Steals of pitched notes, before the key fixes** (kit artefacts and low-bass cuts left out):

  | song | profile | notes | dropped | held | release | most voices |
  |---|---|---|---|---|---|---|
  | MI160 | best-thin | 2419 | 0 | 0 | 0 | 7 |
  | MI160 | best | 2727 | 191 (Elec Org 2 64, Panpipes 57, Xylophone 52) | 78 (Elec Org 2 37) | 125 (Marimba 49, Panpipes 29, Acou Bass2 22) | 7 |
  | MI162 | best-thin | 954 | 0 | 0 | 5 (Fretless 2 3) | 7 |
  | MI162 | best | 1164 | 59 (Xylophone 49) | 48 (Fretless 2 20, BottleBlow 20) | 35 (Fretless 2 15, Vibe 1 10) | 7 |
  | MI163 | best-thin | 914 | 0 | 0 | 14 (Trombone 1 7; 0.7 s in all) | 7 |
  | MI163 | best | 969 | 18 (Elec Org 2 10, BottleBlow 6) | 16 (Acou Bass2 7, Elec Org 2 7) | 43 (Marimba 15, BottleBlow 11, Acou Bass2 10) | 7 |

  **So thinning works on the DOC:** best-thin's pitched notes are essentially never stolen (MI163's 14 releases lose 0.05 s each, with a voice free), while best loses hundreds of notes in MI160 and dozens in MI162 and MI163.
- **After the key fixes** (banks rebuilt with `just msbanks`, same run of `just midisynth-stealcheck "160 162 163" "best-thin best-real best"`, 17 ms sampling):

  | song | profile | notes | matched | kit hits matched | bass dropped + cut | dropped | held | release |
  |---|---|---|---|---|---|---|---|---|
  | MI160 | best-thin | 2419 | 2398 (before 1864) | 823 of 823 | 0 of 177 (before 18 + 19) | 0 | 8 (Panpipes 4, Xylophone 3) | 19 (Marimba 10) |
  | MI162 | best-thin | 954 | 946 (before 771) | 513 of 521 | 0 of 106 | 8 (Kit B) | 6 (Xylophone 5) | 9 |
  | MI163 | best-thin | 914 | 905 (before 851) | 211 of 215 | 0 of 101 (before 4 + 17) | 4 (Kit B) | 0 | 22 (BottleBlow 10) |
  | MI160 | best-real | 2419 | 2400 | 823 of 823 | 0 of 177 | 0 | 6 | 20 |
  | MI162 | best-real | 954 | 946 | 513 of 521 | 0 of 106 | 8 (Kit B) | 4 | 6 |
  | MI163 | best-real | 914 | 904 | 211 of 215 | 0 of 101 | 4 (Kit B) | 0 | 23 |
  | MI160 | best | 2727 | 2534 | 811 of 824 | 11 of 192 | 190 | 264 | 483 |

  - "Kit hits matched": the hit's voice played its own zone's wave at the planned frequency. Before, most kit hits played the next zone's wave, too fast (best-thin: 221, 183 and 54 kit hits never seen as planned, 27, 135 and 117 cut).
  - Bass = Acou Bass2, Fretless 2, Elec Bass1. No bass note is dropped or cut early in the thinned profiles any more.
  - The thinned profiles' remaining steals are small: held notes lose 0.07–0.44 s (most with only 2–5 other voices busy), releases 0.04–0.13 s. Kit B drops 8 hits in MI162 and 4 in MI163, all with every other voice busy.
  - Kit hits now ring 0.2 s on the DOC (they used to end at once, their decays being instant), so they hold voices longer. That is why unthinned `best` steals more than before (MI160: 264 held against 78, 483 releases against 125); `best` was never meant to avoid steals.
  - Not heard yet.
- **MIDI Synth's lag, and the kits' true length (2026-11-21, after the key fixes).**
  - *Kit B's "dropped" hits were re-strikes.* Every one (8 in MI162, 4 in MI163) struck a key whose previous hit was still sounding. MIDI Synth played the new hit on that same voice: generator 1's volume jumps back up at the new hit's time, with the same frequency and wave, so the matching couldn't see a new note. `midisynth_stealcheck` now reports these as `restruck` ("re-struck on its own voice (not a steal)"), keeps them out of the release tails (they were Kit B's 0.22 s "tails", model 0.00), and counts how many held and release steals were taken below −20 dB of their peak.
  - *Kits already end when the model says.* Each hit's note-off is at its own sample's end (`drum_seconds`: 0.2–1.4 s), but the kit envelope ends it first. On the DOC, Kit A hits last a median 17–42 ms (model 30–60 ms) and Kit B 0.09 s in MI160 and 0.21–0.22 s in MI162/MI163 (model 0.12 and 0.28 s). So msthin's kit model was conservative, not short. Kit envelopes weren't shortened further: Kit B's floor rate (18, at most 0.28 s) already ends its cymbals before their −20 dB point (`AUDIBLE`), and Kit A is 30–60 ms.
  - *The real steals came from MIDI Synth's lag.* The remaining pitched steals were mostly Panpipes notes taken 33 ms after their onset, while still in their attack, and releases of audible notes. Each time, the model had a voice free only 0–8 ms earlier: a short Kit A hit ending by itself, or a kit hit ended by its own re-strike at the same tick. MIDI Synth hadn't freed it yet and took the quietest voice. On most reuses MIDI Synth does take a voice 0–5 ms after the model frees it (hundreds of cases), so a uniform 20 ms lag would be too costly: estimated, it would drop 27 more MI160 bass notes and 25 more in MI163. Rule 3a ("Thinning to 7 voices") only shortens near-silent tails.
  - **Steal check, before and after rule 3a** (`just midisynth-stealcheck "160 162 163" "best-thin best-real"`; "before" = the earlier logs re-analysed with the `restruck` fix):

    | song | profile | dropped | held | release | re-struck on own voice |
    |---|---|---|---|---|---|
    | MI160 | best-thin | 0 → 2 (Kit B) | 8 (Panpipes 4, Xylophone 3, Kit B 1) → 2 (Kit B) | 19 → 12 | 2 → 3 |
    | MI162 | best-thin | 0 (was 8 Kit B) → 0 | 6 (Xylophone 5, Kit B 1) → 4 (Xylophone 3, Kit B 1) | 9 → 2 | 8 → 4 |
    | MI163 | best-thin | 0 (was 4 Kit B) → 0 | 0 → 0 | 22 → 12 | 4 → 1 |
    | MI160 | best-real | 0 → 1 (Kit B) | 6 → 3 (Xylophone 2, Kit B 1) | 20 → 15 | 3 → 2 |
    | MI162 | best-real | 0 → 1 (Kit B) | 4 → 1 (Kit B) | 6 → 3 | 8 → 3 |
    | MI163 | best-real | 0 → 0 | 0 → 0 | 23 → 12 | 4 → 1 |

    - Pitched held notes lost: MI160 7 → 0 and MI162 5 → 3. The 3 left in MI162 are Xylophone notes that had decayed to DOC volume 6, taken with only 2 other voices busy. MIDI Synth had evidently ended them itself; its envelopes decay faster than the model's.
    - Releases lose 0.04–0.1 s each. The remaining Kit B drops and steals in MI160 happen at chords where 6 notes start together with older voices that are only just free; one counts in the model, not to MIDI Synth.
  - **What the thinning costs** (best-thin build log): tails ended 20 ms early: MI160 102, MI162 35, MI163 130 (493 over the 16 songs). Dropped notes are unchanged (308, 210 and 55; bass 19, 6 and 1; drums 92 and 32 in MI162 and MI163). Time cut: 107.2 → 108.4 s, 3.8 → 4.4 s and 7.9 → 9.9 s.
  - Not heard. **Cost on the IIgs:** none (note-offs move; no notes are added).
- **Release tails** (note-off to voice free, notes that ended by themselves):
  - DOC medians: 0.02–0.12 s, p90 at most 0.13 s. Every one is at or below the envelope model's median: e.g. MI160 best-thin Marimba 0.07 against 0.11, Panpipes 0.08 against 0.12; MI162 Vibe 1 0.12 against 0.17; MI163 Trombone 1 0.07 against 0.15.
  - Every release is level 0 at rate 20–29, and gen 2 is 0/31.
  - The model overestimates them slightly, so msthin's plans are conservative.
  - Nothing lingers, so **a faster-release profile isn't warranted.** The only long tail was best's unthinned Kit B (0.15/0.35 s, model 0.07), which `sharp_kits` already cuts in the thinned profiles.
- **Cost on the IIgs:** none (a measurement only).

## Measured: OscConfig on the DOC (2026-11-22, `just midisynth-osctest`)
How MIDI Synth sets a generator's two oscillators for each wavelist OscConfig, read from the emulated DOC's registers (GSSquared, MSPLAY, src/migs/midisynth_osctest.py; log `build/monkey/seq/osctest/doc.jsonl`). One note held 1.5 s per config, key 69: A an 8 KB ramp at 16 kHz (a 0.51 s one-shot), B a 256 B square at single-cycle tuning. Times are from the note-on, sampled every ~10 ms; DOC mode = control bits 1-2 (0 free-run, 1 one-shot, 3 swap).

| OscConfig | A (osc 0) | B (osc 1) |
|---|---|---|
| 0 | mode 0, runs 0–1.49 s | mode 0, runs 0–1.49 s |
| 1 | mode 1, runs 0–0.50 s | mode 0, **runs 0–1.49 s, at once with A** |
| 2 | mode 1, runs 0–0.48 s | never seen running (a 256 B one-shot at 440 Hz lasts 2 ms) |
| 3 | mode 3, runs 0–0.48 s | mode 0, runs 0.50–1.49 s (after A) |
| 4 | mode 3, runs 0–0.50 s | never seen running |
| 5 | mode 3, runs 0–1.48 s | mode 3, seen once (swapping) |

- **OscConfig 1 plays A once and B looping from the same note-on** (the ERS table), so plans/midisynth-rom-pcm.md stage 2a can play a ROM attack on A over the synth partial's loop on B. MIDI Synth writes plain one-shot and free-run modes, the DOC's own (docs/es5503.md), so this doesn't rest on GSSquared's emulation of swap mode.
- *On the IIgs:* configs 1 and 3 drive the same two oscillators with the same envelope; config 1 asks the DOC for no swap. Whether MIDI Synth's interrupt handler does more or less work per halted oscillator in either is unmeasured.

## Measured: keys outside 36–96 and TopKeys (2026-11-21)
`just midisynth-keytest` (`src/migs/midisynth_keytest.py`) plays `KEYTEST.SEQ` from MI160's `best-thin` bank (built before the fixes below) on a small MSPLAY disk in GSSquared v1.1.0 at 7.159 MHz, sampling the oscillators as the steal check does. Each step is one note alone, or a low bass note with a kit hit or an organ note at the same time.
- **Pitch: keys below 36 rise by octaves into 36–47, keys above 96 fall by octaves into 85–96.** Elec Org 2 (frequency register 65 at key 36): key 20 gave 104 (key 44), 24 gave 65 (36), 28 gave 82 (40), 35 gave 124 (47); key 96 gave 2104, 100 gave 1325 (88), 108 and 120 gave 2104 (96). That is the ERS's tuning table range (semitones 36–96, p.23), which MIDI Synth doesn't extend.
- **Below key 36 every decay segment is instant.** The organ's first samples went 23 → 56 → 47 (its sustain) at keys 20–35, against 23 → 62 → 61 → 58 → … → 47 over 0.25 s at 36 and above. Attacks and releases were normal. A sound with sustain 0 therefore ends as soon as its attack peaks: Acou Bass2 (decays 56/18, 35/7, sustain 0) at keys 24, 28, 31 and 35 was seen in one sample only, at 36, 38, 40 and 43 for 0.32–0.33 s. Kit hits at keys 0–12 lasted one sample; Kit B at 36 lasted 0.10 s. **This was the "low bass ends early" of the steal check**: no other note was involved (the bass alone ended early; with a kit hit or an organ note at the same time it was no different). Keys above 96 decay normally.
- **A zone takes the keys below its TopKey.** Kit A (TopKeys 0, 8, 9, 127; pages $04, $68, $6C, $02): keys 0, 1 and 7 played page $68, key 8 page $6C, keys 9–11 page $02. So the zone is chosen by the key as sent (not the raised one) with `TopKey > key`; ERS p.18 says `>=`. The COMBO audition by ear (`Drum kits`) agrees exactly.
- **A freed voice** gets $FF written to its oscillators' frequency high bytes (e.g. 409 → $FF99) as they halt. `midisynth_stealcheck` no longer counts that change as a note (`FREED_FREQ`).
- **The fixes** (bugs in our banks, so every profile built by `msbank` and `mt32bank` changes; no trial):
  - **Kits** (`mt32bank.kit_layout`): zones from key 36 up, each TopKey one above its zone's highest key ("Kit key layout" in "Custom MT-32 bank"). A 1 KB wave that is too slow for its key there is resampled faster (MI1's per-song banks: Bongo, Mute Conga and Closed Hat, 6000–6901 → 6474–7698 Hz).
  - **Melodic notes** (`src/migs/mskeys.py`, `tests/test_mskeys.py`): a slot whose notes leave 36–96 moves by whole octaves, its notes up and its tuning (the octave field of every wavelist, both generators) down, so every note keeps its pitch; the shift leaves the fewest notes outside. Per-song banks shift per song (MI1: Acou Bass2 +12 in 9 songs, Fretless 2 and Elec Bass1 +12 in one each); the shared MI1 bank shifts over all songs (Acou Bass +12, `[key_shift]` in `MI1.map.toml`, applied by `mid2seq`). After it no note of any MI1 profile is outside 36–96, and none is silent.
  - Before the fix the bass below 36 also sounded an octave too high, besides ending at once.
  - `midisynth_render` (the `best` scores) now takes zones by the DOC's rule. It plays a key's pitch as sent, which is what the shifted sequences now get.
  - **Cost on the IIgs:** none. Only key numbers, TopKeys, octave fields and (for three waves) sample rates change; no notes or voices are added.
- The stock COMBO profile (`stock`) isn't fixed: Apple's instruments can't be retuned per song, so its notes below 36 still play an octave up with instant decays.

## Open questions
- What the bank header bytes at `$030`–`$2FF` (`INST_TOPKEYWV_OFFSET`) hold.
- Whether MIDI Synth honours `t_channel` from the file, or only synthLAB/synthfile apply it via `TrackToChan`. (Our files will put events on the right channels directly, so it doesn't matter.)
- The voice-stealing priority rules (the ERS only says "least noticeable").

## Verdicts and defaults (2026-11-21)
- **Heard (user, 2026-11-21):** the stereo imaging (`best-stereo`, folder Best.Stereo) "sounds great": it is the **default MIDI Synth profile** (best + thinning + stereo). `Best.Thin` is the same without stereo; `Best` is the unthinned design (thinning is applied only by the `thin = true` profiles: best-thin, best-stereo, best-real).
- **Heard:** `Best.Real` (`doc_volume`) doesn't sound bad in the emulator, but isn't adopted: the user doesn't want to overcorrect.
- **Does MIDI Synth already correct for the DOC's volume curve?** From `just midisynth-voltest` (above): no. The register it writes is linear in the wavelist volume at full velocity and CC7 (32 -> 32, 64 -> 64, 127 -> 125), with a floor of 16. Velocity is mildly concave (vel 64 -> 57% of full at gain 0, vel 32 -> 35%), which is a velocity curve, not a DOC compensation. So the real chip's non-linearity (docs/es5503.md, config/doc-volume.toml) is uncompensated, and any correction would be ours. Whether the stock banks were tuned by ear on real hardware isn't known.
- **Decision (user, 2026-11-21): the measured DOC volume curve stays an option (`doc_volume`) and is on for every per-song profile** (song, pairs, best, best-thin, best-stereo). The trial profile `best-real` is gone: it equals `best-stereo` now. `stock` (Apple's bank) and `mt32` (the shared bank, `mt32bank`) don't use it: the stock volumes can't be retuned here, and `mt32bank` has no remap yet.
- **DOC RAM maps (2026-11-21):** every MIDI Synth profile folder gets `docram.html`, a treemap per bank (the NTP builds' `docmap` page: `uv run docmap --midisynth build/<game>/seq/<profile>`), made by `just msbanks` for the per-song profiles and `just mt32bank` for the shared bank. Blocks come from each `.WAV` file's wave table (attack `A`, loop `L`, drums, the silent wave).
- **Profiles pruned and renamed (user, 2026-11-21):** `best-thin` (mono, thinned) is dropped, and `best-stereo` is now **`best-thin-stereo`** (disk folder `Best.ThinStereo`: ProDOS names are 15 characters, so `Best.Thin.Stereo` doesn't fit). Older sections of this file and plans/ still say `best-thin` / `best-stereo` / `Best.Thin` / `Best.Stereo`: read `best-stereo` as `best-thin-stereo`, and `best-thin` as that profile without the panning. `shot-per-song` and `inst-shared` are NinjaTrackerPlus variants (the NTP disk, SenseiPlay); MSPLAY lists only the MIDI Synth profiles.
- **`best` (unthinned) removed as a profile (user, 2026-11-21):** the user will keep evolving the approach by ear. The instrument design `per_song = "best"` (per instrument, the closer of `single` and `pairs` against Munt) is still what `best-thin-stereo` uses; only the unthinned folder `Best` is gone.
- **Stereo on every per-song profile, `best-thin-stereo` removed (user, 2026-11-21):** `song` and `pairs` now build with `stereo = true` (and `doc_volume = true`); neither is thinned. The thinned per-instrument-best profile is gone, so thinning (`thin = true`, msthin) is available as an option but no profile uses it right now. `stock` (Apple's bank) can't be panned and `shared-bank` (`mt32bank`) has no stereo placement yet, so they stay mono.
- **Trial profile `pairs-thinned` (2026-11-21, user request):** `pairs` with `thin = true` (plus stereo and the DOC volume curve), folder `Pairs.Thinned`, beside `Pairs`. The same thinning as the earlier best-thin-stereo (MI160: 308 notes dropped, 209 held notes ended, 107 s of tails cut). Not heard, not run through the steal check.
- **Stereo on the shared bank (2026-11-21, user request: "use the most common pan"):** `just mt32bank` now places every sound of the one bank (`stereo = true` on the `shared-bank` profile) at the pan it has most often over all 16 songs' notes: the melodic slots by their channels' CC10 / power-on pan, the kit zones by their rhythm keys' panpots (ties go to the first seen; `msbank.stereo_bank(..., rule="mode")`). A sound that songs pan differently plays at the one placement, so a song that moves it is not exactly as the MT-32 has it. Not heard. The DOC volume curve is not applied to the shared bank (`doc_volume` is only in `msbank`).
- **Stereo and beating (heard 2026-11-21: "not hearing the beating anymore on the organs"):** `msstereo.place` put a `pairs` instrument's two generators on opposite sides when its pan was near the middle (MI160 Elec Org 2: generator 1 left, generator 2 right, read back from the bank). The two generators are the partials the MT-32 detunes against each other, and on separate stereo channels they don't sum, so the beating vanished. Fixed: a `pairs` instrument now goes all left (pan >= 0.5) or all right, both generators on the same side. The cost: a near-centre `pairs` sound is now fully on one side; one voice has only four oscillators and a wavelist has a single Stereo field, so it can't sit on both sides without splitting the partials. Rebuilt; not heard again yet.
- **Beating test (user choice 2026-11-21, "only split what doesn't beat"):** `msbank.beats` marks a `pairs` slot whose two generators' lowest partials are detuned by more than 0.5 and at most 50 cents (folded to an octave; ROM coarse + fine). Those stay on one side (`msstereo.place(together=True)`); the other pairs instruments split across the sides as before. In MI1: Elec Org 2, Pipe Org 2, Vibe 1, Trombone 1/2, Shakuhachi, Syn Brass4. The build log lists them ("beating pairs kept on one side"). Not heard yet.
- **Beating pairs no longer kept on one side by default (heard 2026-11-21: "I don't think I like it panned all the way to one side"):** the rule is now the option `keep_beating` (profile key / `msbank --keep-beating`), off in every profile. Pairs instruments near the middle split their generators across the sides again (centred, the beating between detuned partials lost on a stereo card). The only route to both the MT-32's near-centre pan and its beating would be a design where each generator carries one *channel* of the timbre (generator 1 = Munt's left render, generator 2 = its right), with the beating only as long as the loops allow: built the same day as the trial `pairs-stereo-render` ("Stereo from Munt's render"), not heard.
- **ROM envelopes on the emulated DOC (2026-11-21, `just midisynth-stealcheck "160 162 163" "pairs pairs-rom-env"`):** unthinned, so both steal on the dense songs; the question was whether the ROM envelopes change it. Steals dropped / held / release (cut short, voice left idle) for `pairs` -> `pairs-rom-env`: MI160 178 / 265 / 476 (16) -> 178 / 276 / 342 (11); MI162 63 / 87 / 87 -> 62 / 91 / 93; MI163 15 / 32 / 123 -> 20 / 29 / 110. Matched notes are within 0.2% (MI160 2540 -> 2544). So the ROM envelopes neither cause nor cure steals: dropped and held are about equal, and releases are cut about 28% less in MI160 (476 -> 342) and 11% in MI163 and 6% more in MI162. Differences in sound (the faster attacks) are for listening.

### Thinning and ROM envelopes on every per-song profile (2026-11-21)

The user's decision, before listening to either: the thinning trial (`pairs-thinned`, folder Pairs.Thinned) and the ROM-envelope trial (`pairs-rom-env`, folder Pairs.RomEnv) are gone as separate profiles, and `thin = true` and `rom_envelope = true` are set on `song`, `pairs` and `pairs-stereo-render` (`config/games/monkey/midisynth.toml`). Not covered: `shared-bank` (one bank sampled through Munt by `just mt32bank`, no per-song sequences thinned or ROM-timed) and `stock`. Neither option is heard yet; the steal checks above (thinning: no pitched steals on MI160/162/163; ROM envelopes: steals unchanged, releases cut less) are all the evidence so far.
