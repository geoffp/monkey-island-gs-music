# MIDI Synth: two notes in one voice (trials `share-layers`, `share-chords`, `drop-doubled`, `share-all`)

Started 2026-11-29 (the user: "let's put together some ideas on how to improve polyphony for 160", then "let's do 1,
2 and 3 ... a generalized heuristic that can work for any song, not instrument-specific", and "make separate
switches, and identify good songs to listen to to hear each effect").

## Why

MIDI Synth has 7 voices, each two generators (ERS 14-23). With `thin` (msthin) MI1 never steals, but MI160 loses
591 of its 2727 notes in `hybrid-real` (Elec Org 2 326, Marimba 205, drums 49, BottleBlow 11), and 228 of the
dropped pitched notes take a pitch out of the harmony (no other held note sounds its pitch class). What MI160 plays
at those moments (its thinner inputs, captured from msbank, 2026-11-28):
- Xylophone and Panpipes start the same note together 161 times (Panpipes has 175 onsets, Xylophone 212); the
  Xylophone is always about 18 velocity steps softer.
- Elec Org 2 and Marimba start a unison together 112 times; the organ plays 129 three-note chords (25 shapes, the
  most common 0-5-9 and 0-5-8).
- Of the 542 dropped pitched notes, 133 had a unison held elsewhere and 207 an octave; 202 had their pitch class held
  by nothing.

A sound in one generator leaves a voice's other generator free, and each oscillator has its own tuning, so one
voice can play two notes struck together.

## The switches (all on top of `hybrid-real`)

1. **`share_layers`** (msbank `--share-layers`, src/migs/msshare.py): notes of two parts struck together (within
   20 ms, lengths within 0.1 s or 20%) share one voice on a slot of their own: generator 1 the first part's sound,
   generator 2 the second's, tuned to its interval. Any parts and any interval, in any song.
2. **`drop_doubled`** (msbank `--drop-doubled`, msthin rule D): when the thinner must take a note, one whose pitch
   class other held notes already sound goes first; a new note that is doubled is dropped rather than end one that
   isn't; a new pitch ends a doubled held note (not a lead's, a line's or a drum's) rather than be dropped.
3. **`share_chords`** (msbank `--share-chords`, msshare.py): two notes of one part's chord share one voice the same
   way, generator 2 tuned to the interval.

Shared by 1 and 3 (msshare):
- A pair is shared only when the song is busy: at least 7 notes held at once while it sounds. A quiet passage keeps
  both voices and the full sound.
- Each sound needs a one-generator form: a sound already in one generator is used as it is (no DOC RAM); a
  two-generator sound (`pairs`) gets its `single` design sampled as well (msbank `build(singles=...)`, a second pass),
  which costs DOC RAM and gives up the pair's own beating in the shared notes only. If its waves don't fit, the least
  used single form is left out.
- A kind is (first slot, second slot, interval); kinds are taken greedily, most pairs first, one free slot each
  (16 slots less the song's), while one has at least 8 pairs. Pairs whose level ratio is more than 3 dB off their
  kind's median stay apart (the shared slot carries one balance in its generator volumes; the note's velocity is the
  louder one's).
- Zones: each zone of the played keys is the pair (generator 1's zone at the key, generator 2's at the key plus the
  interval), merged down to 8.
- Stereo: each generator on its own sound's side (a centred one opposite the other; both centred: left and right).
- Slots with pitch bends or a sustain pedal are left out.
- msthin counts a shared note as its first part's note (`parents`), a lead if either part is one, and a shared chord
  note as two notes of its part, so roles and leads come out as in the unshared song (tests/test_msshare.py).

## Cost on the IIgs

None expected: fewer notes and voices, the same work per voice; unmeasured. DOC RAM: single forms only (MI160:
213 -> 232 pages of 238).

## Verdict

Promoted 2026-11-29: the user, "I like share.all! Let's make it the default." `hybrid-real` now has all three
switches; the single-switch trials are gone (heard only as part of `share-all`). MI160's organ+bass and organ+Marimba
slots, which an offline f0 estimate read off-pitch (below): the user heard nothing out of tune (2026-11-29).

## Results (built 2026-11-29, before the verdict)

`hybrid-real` is byte for byte unchanged. Notes lost to thinning per song (a shared note counts as two kept), and
DOC pages:

| song | notes | hybrid-real | share-layers | share-chords | drop-doubled | share-all |
|---|---|---|---|---|---|---|
| MI150 | 754 | 80 (133) | 80 (133) | 67 (142) | 77 (133) | 63 (142) |
| MI151 | 561 | 19 (123) | 19 | 19 | 18 | 18 |
| MI152 | 1360 | 50 (142) | 50 | 33 (152) | 48 | 31 (152) |
| MI153 | 197 | 6 | 6 | 6 | 6 | 6 |
| MI154 | 173 | 10 | 10 | 10 | 9 | 9 |
| MI158 | 375 | 6 | 6 | 6 | 5 | 5 |
| MI159 | 403 | 17 (82) | 17 | 7 (82) | 17 | 7 (82) |
| MI160 | 2727 | 591 (213) | 413 (232) | 496 (232) | 591 (213) | 373 (232) |
| MI161 | 516 | 24 (79) | 24 | 14 (88) | 23 | 14 (88) |
| MI162 | 1164 | 200 (219) | 200 | 136 (219) | 200 | 136 (219) |
| MI163 | 969 | 60 (165) | 48 (183) | 43 (174) | 60 | 33 (192) |
| MI164 | 362 | 0 | 0 | 0 | 0 | 0 |
| MI165 | 359 | 49 (148) | 49 | 44 (157) | 49 | 44 (157) |
| MI166 | 611 | 2 | 2 | 2 | 2 | 2 |
| MI167 | 708 | 33 (175) | 33 | 23 (184) | 33 | 23 (184) |
| MI168 | 665 | 73 (159) | 73 | 45 (168) | 73 | 45 (168) |

What was shared (`share-all`): MI160 Xylophone+Panpipes unison x125, Elec Org 2 fourths x104, Marimba thirds x43,
organ+bass -16 x34, Marimba+Xylophone x32, organ+Marimba x24, Xylophone +15 x8; MI162 Xylophone dyads x99; MI152
organ thirds x85; MI163 organ thirds x37, BottleBlow+Trombone unison x25, Sax thirds x10; MI168 organ thirds x46;
MI167 x28, MI150 Trombone 2 thirds x24, MI165 Shakuhachi x24, MI161 Vibe x24, MI159 Chorale x16.

Rule D (`drop-doubled`) changes which notes go more than how many: MI160 20 times, MI150 5, the others 0-2.

A kind that needs a single form sampled needs 24 pairs (`COSTLY_PAIRS`), not 8, and the build is redone with only
the single forms a kind used, so DOC RAM isn't spent on one for nothing (a first build spent 9-19 pages on single
forms for kinds of 8-17 pairs in MI150, MI152, MI162).

Offline checks of MI160's shared slots (scratchpad renders): the dyads play at their intervals (+5.00, +2.99, +4.99
st; unisons within 0.1 st). The Xylophone sits 18.7 dB under the Panpipes in the shared slot against 16.7 dB when
apart (instrument RMS times the velocity ratio): about 2 dB quieter. Not yet checked: the organ+bass and
organ+Marimba slots read -40 and -11.9 st against -16 and 0 (the f0 estimate on the organ may lock to a harmonic).

## What to listen to (`MI.MS.PO`, each folder against `HYBRID.REAL`)

- `SHARE.LAYERS`: MI160 (Xylophone with Panpipes, organ with Marimba and bass; 591 -> 413 lost), MI163 (BottleBlow
  with Trombone).
- `SHARE.CHORDS`: MI162 (Xylophone dyads, 200 -> 136), MI168 (organ thirds, 73 -> 45), MI159 (Chorale, 17 -> 7).
- `DROP.DOUBLED`: MI160 (20 notes kept that took a pitch from the harmony) and MI150; a small effect.
- `SHARE.ALL`: MI160 (591 -> 373) and MI163 (60 -> 33).

Caveats: the organ's shared notes lose its pair's beating; each generator of a shared slot is panned to its sound's
side; a shared pair ends at the later of its two note-offs.
