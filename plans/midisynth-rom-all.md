# Everything MIDI Synth can take from the MT-32 ROM (after `hybrid-real`)

Status: plan, 2026-11-23. The user, after `hybrid-real` won: "Let's form a plan to take and use all of what we can take, starting with what you suggest." It follows plans/midisynth-rom-pcm.md (stages 0–2a done, 2b dropped; its findings and measurements hold, and aren't repeated here) and that plan's "Left after `hybrid-real`" section.

## Resume here (2026-11-29)
- **In `hybrid-real` now**, each stage heard and promoted by the user:
  - R1 `rom_oneshots`;
  - R2 `rom_tails` + `rom_whole_loops` and `rom_quiet_layers`;
  - R3 `rom_key_zones` (promoted 71e5da5);
  - R1b `rom_loop_layers` (promoted 2026-11-28: "a neutral change; if it's conceptually more accurate, let's keep it").
  - R4a `rom_median_velocity` (promoted 2026-11-29: "Yeah, it's a keeper.").
- **R0 is done** (cfbfe5e).
- **No trial is open.** R4a `rom_median_velocity` was promoted into `hybrid-real` 2026-11-29 ("159 sounds much better now!", "165 also improved.", "Yeah, it's a keeper."; docs/iigs-midisynth.md "Each sound at its median velocity"). `MI.MS.PO` holds `HYBRID.REAL`, `SHARED.BANK` and `STOCK`.
- **R1b is done.** Fantasy (MI160) plays wave 51 whole in generator 2 (`rom_loop_layers`). Ice Rain is refused because its PCM 106 glides. BottleBlow and Sax 1 came through `rom_quiet_layers`, and Violin 2's bow is inaudible alone.
- **R4 is split (2026-11-29) after its band count** (section R4 below): R4a, each sound sampled at its median velocity, is promoted. **R4b** (slot copies for what R4a leaves: mainly Marimba and Pipe Org 2 by key) is **set aside** (the user, 2026-11-29: "Let's set R4B aside."); if it's taken up, recount first against the promoted bank. R5 depends on it (a kit per velocity band) and is wanted only if the drums sound short; R6 (NTP: R0's checks, and the ROM's pitch per key for `pitch_plan`) is not done.
- **Session trailers:** removed 2026-11-28 from every commit on `main` and the branch (189, with `git filter-branch --msg-filter`; trees, authors and dates unchanged; three commit messages that cite other commits remapped to the new IDs; tags v1.1 and v1.2 moved to their rewritten commits, v1.0 unchanged). `midisynth-port` was merged into `main` by fast-forward first. Backups: `backup/origin-main-before-rewrite`, `backup/main-local-before-rewrite`, `backup/midisynth-port-before-trailer-rewrite`, tags `backup/v1.*-before-rewrite`.
- **GSSquared PR #257** (stereo-hold fix for the pan flips) was merged upstream 2026-11-26. No release has it yet (v1.1.0, 2026-11-20, is the latest), so `fetch-gssquared` stays pinned until one does.
- **Steal check note:** GSSquared's `state_get` can time out partway through `just midisynth-stealcheck`. If it does, rerun just the missing runs with `uv run midisynth-stealcheck run --only … --only-songs …`, then run `analyse`.

The section below is the state when the plan was written (2026-11-23).

## Where things stand
`hybrid-real` is MI1's only per-song profile. Per sound it takes from the ROM:
- **TVA envelopes** (`mt32tva`, `rom_envelope`): every generator, at the slot's key and a median velocity.
- **Partial separation:** a generator is rendered from Munt with the other partials muted (`mt32rom.with_partials`). The design per sound (`msbank.hybrid_parts`) chooses `pairs` (partials 1–2 and 3–4), split per partial when a timbre has only two, or `single` (all four in generator 1, copied to generator 2 for the pan).
- **Wave 50's exact loop** (Pipe Org 2, `rom_loops`).
- **The attacks of PCM + synth generators** (`rom_attacks`, OscConfig 1): Elec Org 2 (PCM 22), Marimba (32), Panpipes (28). Osc A is **Munt's render of the PCM partial alone**, flattened by the synth partial's ROM envelope; osc B is the synth partial's loop.

**The sound's source stays Munt.** The ROM tells us what each partial is, how long it lasts, where it loops, its pitch and its envelopes. The waveform comes from Munt playing that partial alone, dry. Munt includes the LA32's step truncation (−26 c at Trombone 2's key 46), its interpolation and its aliasing, which our reference already has. `la32pcm` (our emulation, 36–52 dB SNR against Munt, with the pitch envelope since stage 0) is used only where Munt can't give the data: a PCM wave longer than a render is worth, or a key and velocity grid too dense to render. This is open question 1 of the old plan, answered "match Munt" by default; R0 keeps it open as a check.

## The stages (each a trial profile on top of `hybrid-real`; nothing promoted without listening)
Every stage: a preflight (a seconds-long invariant check, then one song, then all; memory "Preflight before slow runs"), per-slot scores against Munt (`score_db`, first 0.3 s and the whole note), DOC pages per song (`docmap --midisynth`), `midisynth-stealcheck` on the songs it touches, and a write-up in docs/iigs-midisynth.md with the cost on the IIgs (unmeasured costs written down as unmeasured).

### R0: checks before anything is heard (no audible change)
- `la32pcm` against Munt for every PCM partial R1–R3 will use, at the keys MI1 plays, with the TVP on (the stage 0 suite, `uv run la32pcm`, extended by `game_cases`). This bounds where `la32pcm` could stand in for Munt. **Done 2026-11-24:** 58 partials, SNR 51.2–401.8 dB (median 76.2), none below the 35 dB gate; as recorded in docs/mt32-rom.md "LA32 PCM emulation" on 2026-11-22. The lowest are the loops R2 uses (Marimba p3 wave 51 51.2 dB, Vibe 1 p1 wave 53 56.4, the wave 54 breaths 58–61).
- **Done 2026-11-24** (both below: docs/iigs-midisynth.md "ROM checks: one-shot ends and pitch per key"). One-shot ends: all 39 trimmed attacks agree with `la32pcm` to the sample and end before the ROM does. Pitch: the step truncation makes PCM partials go flat at low keys, so a transposed sample is off by a median of 1–8 c per sound and up to 56 c (Panpipes p1, key 38). That's for R3's zones to carry as tuning, where the PCM partial has a generator to itself.
- **The one-shots' true ends** from the ROM wave table and the TVA (Xylophone: 2,795 of 4,096 samples used). A check that each trimmed attack ends where the ROM says, within a 160-sample window (`msrompcm.trimmed_length`). Shared with NTP (R7).
- **The pitch per key** the ROM predicts (pitch word, s2 stretch, the 1/256 step truncation) against each slot's MIDI Synth tuning: an error table per sound and key, in cents. MIDI Synth's fine step is 1.56 c, so anything over about 1 c is a real error to fix in tuning.

### R1: PCM partials alone in a generator (`rom_oneshots`) — start here
**Built 2026-11-24** as the trial profile `rom-oneshots` (folder `Rom.Oneshots`). The results and what was found are in docs/iigs-midisynth.md "ROM one-shots": 15 generators, including Xylophone, Violin 2 and Taiko. Its levels follow Munt's balance, because the sampled parts were 5–9 dB too quiet. Single zones only: zones weren't needed by the grit bound except for Fretless 2 (0.55). Shakuhachi was moved to R2. **Heard 2026-11-24** ("These all sound as good or better") and promoted into `hybrid-real` the same day.
Stage 2a only handles a generator mixing one PCM one-shot with one synth partial (`msrompcm.attack_pair`). These PCM partials are still sampled as an ordinary attack plus loop:

| sound | songs | generator | partials |
|---|---|---|---|
| Trombone 2 | MI150, 151 | gen 1 (split pairs) | PCM 23 one-shot alone |
| Fretless 2 | MI162 | gen 1 (split pairs) | PCM 36, 8K one-shot, 32 % of the sound, pitch envelope |
| Trombone 1, Fr Horn 1 | MI163, 165, 167, 168 | gen 2 | PCM 23 one-shot alone (partial 3) |
| Vibe 1 | MI161, 162 | gen 2 | PCM 33 one-shot alone (partial 3) |
| Shakuhachi | MI165 | gen 1 | PCM 49 one-shot + PCM 54 noise loop, all PCM |

- **Build:** the generator plays the one-shot whole (OscConfig 2: A once, no B), or, where the generator also holds a looped PCM partial (Shakuhachi's breath), A the one-shot and B that loop (OscConfig 1).
  - The one-shot is Munt's render of the PCM partial alone, from its onset to its ROM end, with the TVP's pitch envelope in it. Fretless 2's swoop and the trombone attack's pitch both stay in the data.
  - The envelope holds at 127 until note-off, then takes the ROM release, as the TVA is in the render. A note-off before the one-shot ends releases it as the MT-32 does.
  - **Stored rate by the grit and alias bounds** (old plan, finding 3): 0.8–1.2 stored samples per DOC sample over the zone's keys. Where a slot's key range is too wide for one copy, use **zones**: up to 8 per generator, each its own copy, its own rate and tuning. Every copy is a power of two at most 8 KB (PCM 23 lasts up to 1.1 s at low keys: a stored rate near 7 kHz there keeps it under 8 KB).
- **Measure:** score against `hybrid-real` (attack 0.3 s, whole note); pages per song (expect +4 to +16 KB per sound); voice time. A one-shot that ends before the note leaves its generator's envelope holding at 127, so the voice frees only when the other generator's envelope ends, as now.
- **Cost on the IIgs:** none new. The same oscillators, OscConfig 2 or 1 instead of 3, and no new per-tick work. DOC RAM goes up.
- **Listen:** MI150 and MI151 (Trombone 2), MI162 (Fretless 2, Vibe 1), MI165 (Trombone 1, Shakuhachi), MI167 and MI168 (Fr Horn 1).

### R1b: `single` sounds with a PCM partial
The design per sound built Violin 2 (MI161), Sax 1 (MI163), BottleBlow (MI160, 162, 163) and Fantasy (MI160) as `single`: the whole sound in generator 1, copied to generator 2 so MIDI Synth pans it as the MT-32 does. To give their PCM partials R1's treatment, generator 2 would carry the PCM partial instead:
- generator 1, the render with the PCM partial muted;
- generator 2, R1's one-shot (Violin 2's PCM 46, BottleBlow's PCM 29, Sax 1's PCM 30 + 31) or R2's loop (Fantasy's wave 51).

That loses the in-between pan: each generator sits on one side or in the centre. So R1b is a trial of its own, after R1 is heard, and only for sounds whose PCM partial is audible on its own (Sax 1's PCM 30, 17 %; Fantasy's wave 51, 11 %; BottleBlow's PCM 29, 8 %; Violin 2's bow is 0 %, so leave it out).

**Built 2026-11-28** as the trial profile `rom-loop-layers` (folder `Rom.LoopLayers`, `rom_loop_layers`; docs/iigs-midisynth.md "Whole ROM loops in their own generator"). Fantasy is pairs on one side, with wave 51 whole in generator 2: whole-note docsim2 −2.40 → −3.14 dB, DOC RAM 181 → 213 pages, and no notes dropped in GSSquared. Ice Rain's PCM 106 is refused because its 816.5 c glide would freeze in a loop. **Heard and promoted into `hybrid-real` 2026-11-28** ("a neutral change; if it's conceptually more accurate, let's keep it"). Fantasy is about 22 dB under MI160's mix, on the MT-32 too.

### R2: ROM loops that have no short period, played whole (`rom_whole_loops`)
**Built 2026-11-24, partly,** as two trials, `rom-tails` and `rom-whole-loops` (docs/iigs-midisynth.md "ROM tails and whole ROM loops"). Done: wave 51 whole for Marimba gen 2, the only MI1 generator it fits (Fantasy is `single`: R1b). Found on the way: Marimba's wood ended 40–60 ms in, cut by the −20 dB end rule, so the whole loop was inaudible without `rom_tails` (a generator fades to −40 dB when the other generator holds the voice anyway). **Heard 2026-11-24** ("I think ROM.WHOLELOOPS sounds fantastic") and promoted into `hybrid-real` with `rom_tails`. The rest, 2026-11-24 (docs/iigs-midisynth.md "ROM one-shots under quiet layers"): wave 53 and every wave 54 breath measured more than 30 dB under their sounds (−32 to −40 dB), so they get no loops. Instead the trial `rom-quiet-layers` (folder `Rom.QuietLayer`) leaves them out of a generator and plays its PCM one-shot as R1 does: Shakuhachi, plus BottleBlow and Sax 1 (part of R1b). **Heard and promoted into `hybrid-real` 2026-11-24** ("I think this is good").
On the LA32 a looped wave loops its whole power-of-two length, as a DOC wave does (old plan, finding 2). `rom_loop` only takes a loop with an exact short period (wave 50) and rejects the rest:
- **Wave 51** (2048 samples, 76 cycles; Marimba p3 in 8 songs, Fantasy p3 in MI160): one cycle loses 18 % of its energy, which is its slow change. Whole, at ×2–×4 (4–8 KB) for grit, per zone where the key range needs it.
- **Wave 53** (Vibe 1 p1, inharmonic, no period, MI161 and 162): whole, mixed with Vibe 1's square partial. That generator becomes OscConfig 0, A the ROM loop and B the synth partial's loop, both from the note-on.
- **Wave 54**, the noise breath layers (Panpipes p3, Chorale p3, Shakuhachi p2, BottleBlow p2, Pipe Org 2 p1). Their energy is about 0 %, and their keyfollow isn't 1 (0.125–1.5), which needs zones. Measure each one's level against its sound first; only those within about 30 dB of it are worth a wave.
- **Loop data:** Munt's render of the partial alone, cut at an exact multiple of the ROM loop's length in output samples. The loop length is in the table, and the step is known, so the cut is exact rather than searched.
- **Cost on the IIgs:** none new (OscConfig 0 or 3). DOC RAM: 4–8 KB per loop copy.

### R3: per-zone level by key (`rom_key_levels`)
**Built 2026-11-25** as the trial profile `rom-key-zones` (`rom_key_zones`, folder `Rom.KeyZones`), with R0's pitch per key in the same zones (docs/iigs-midisynth.md "Key zones with the ROM's level and pitch"). The level is set per oscillator, not per generator: a ROM attack's PCM partial and its synth loop follow different biases. **Heard and promoted into `hybrid-real` 2026-11-25** ("clearly as good or better. The difference just isn't huge").
The TVA's bias points and levels set a partial's level by key (`mt32tva._bias`, `basic_amp`); today they're taken at the slot's key only. MI1's widest slots (bass lines and leads over two or three octaves) play every key at the level of the slot key.
- Give each slot zones by key range, sharing the same waves, with each zone's wavelist volume set from `basic_amp` at the zone's centre key. Each generator gets its own volume, as the bias is per partial (a generator of a pair takes its partials' mean).
- `real_levels` puts each note's level in its velocity and sets each zone's loudest oscillator to 127. So the zone's level must go into the note's intended level, which `real_levels` computes from `register(vol, …)` per zone. That already reads the zone's oscillator volumes, so the bias flows through. Test it.
- **Cost:** none on the IIgs; no DOC RAM (the zones share waves). The bank grows by a few wavelists.

### R4: key and velocity response through slot copies (`rom_slot_bands`)
A MIDI Synth envelope belongs to a generator of an instrument, not to a zone, and `real_levels` uses the velocity for the level. Three ROM parameters therefore can't be expressed in one slot:
- the TVA **time key-follow**: higher notes' envelopes run faster;
- the TVA **velocity time sensitivity**;
- each partial's own **velocity sensitivity**: the attack partial louder or quieter than the body as velocity changes.

MIDI Synth has 16 slots and MI1's songs use 6–10, so a sound can have **copies**: the same waves, other envelopes and generator volumes, one per key band or velocity band. mid2seq then moves each note to its band's channel, with CC7 and pan copied to it.
- Choose bands where the ROM's numbers differ by more than a threshold (an envelope time 25 % apart, a generator balance 2 dB apart), at most the free slots.
- Note-ons by band, from the songs: which sounds cross bands at all.
- **Cost on the IIgs:** none per tick; the same voices. More slots in the bank. The thinner sees each copy as its own part, so a part's notes split across copies need the part to stay one part for its rules: `_roles` and `leads()` would group by sound, not by slot. Unmeasured.

- **Band count (2026-11-29;** per note of the 16 songs, the ROM TVA of each partial at its key and velocity against the bank's reference, `mt32tva.tva_points`/`basic_amp`). A note crosses when an envelope time (attack, fall to -10 dB, to -20 dB, held 1.5 s) differs by more than 25 % and 10 ms, or the balance of the timbre's two partial pairs moves by more than 2 dB with velocity (the key's balance is R3's). Against the bank's velocity 100, 2144 of 7915 pitched notes crossed (Marimba 1180 of 1349, Panpipes 277 of 402, Fr Horn 1 all 198, Vibe 1 189 of 234). MI1 plays mostly at velocities 48-80, so most of that is the reference, not a spread. Against each sound's median velocity in its song: 525 (Marimba 343: 163 by key, 224 by balance; Pipe Org 2 64, 52 by key; Vibe 1 44; Panpipes 35; Fr Horn 1 16; 13 sounds none). The first count, by peak dB difference of the shapes, flagged nearly every note: a few ms' shift of a fast attack is many dB.
- **So R4 is split:**
  - **R4a `rom_median_velocity`** (trial 2026-11-29): each sound's Munt renders, ROM envelopes and key-zone levels at its median velocity in the song (`song_spec` `velocity`), and its parts' loudness scaled back to velocity 100's (`msbank.at_velocity`, the ratio of two full renders' peak RMS), so the bank's volumes and `real_levels` still take a note's level from its velocity once. Munt's TVF follows velocity too, so the renders' brightness changes as well; the count above can't see that. Not for `stereo_render`'s slots (refused). MI160: Marimba's gen 2 (wood) about 3.6 dB down against gen 1, BottleBlow's breath one-shot about 3 dB down, Fantasy's gen 2 about 2 dB down; the song is raised 6.1 dB instead of 7.1. **Cost on the IIgs:** none (offline; the same bank layout and notes).
  - **R4b:** slot copies only for what is left over. Set aside 2026-11-29 (the user).

### R5: all-PCM sounds (old stage 3) and drums with velocity-dependent pitch
Xylophone, Taiko and the drums are already Munt renders of all-PCM timbres, dry, so a ROM build of them would equal what we have. What the ROM adds:
- **Kick and toms bend with velocity:** their pitch envelope has velocity sensitivity 1–3. One kit can't play two samples for one key, so this would take R4's slot copies (a kit per velocity band).
- **Xylophone's and the drums' true ends** (R0) as checks.

Do it only if the drums sound short of the MT-32 on the IIgs. The user hasn't said they do.

### R6: NTP
NTP plays one sample per note, so partial-level ROM data doesn't apply (old plan, finding 8). It gets R0's checks as `ntpsamples` assertions: one-shot ends, and the ROM-predicted pitch per key for `pitch_plan`. Its layers (`ntplayers`, Ice Rain) already play a ROM partial directly.

## Out of reach (not planned)
- **LFO vibrato:** MIDI Synth has no LFO, and the user declined a pitch-bend LFO on CPU grounds. A baked vibrato loop (whole cycles, as NTP's `sync_loops`) is possible for a long loop only, at 4–16 KB a loop: conceivable for Pipe Org 2 or Fretless 2 if they're heard as too static.
- **Synth partials and the TVF:** the ROM holds their parameters, not waves. Emulating them would rebuild Munt.
- **Ring modulation** (MI1: synth × synth only), **reverb**, **pitch envelopes on loops** (only a baked long loop keeps one).

## Order and decisions
R0 → R1 → (listen) → R2 → (listen) → R3 → R1b → R4 → R5 if wanted; R6 alongside R0.

Defaults taken here, to revisit if the user disagrees:
1. **The source is Munt's render of the partial alone,** with `la32pcm` only as a check or where Munt can't give the data.
2. **R1b's pan trade-off** is a trial of its own, not folded into R1.
