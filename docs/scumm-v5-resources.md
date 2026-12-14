# SCUMM v5 resources (Monkey Island 2, Fate of Atlantis: DOS)

What the extractor needs from a v5 game's files: the sound directory and the sound blocks.
Code: `src/migs/scumm_v5.py`. Sources: ScummVM `ref/scummvm/engines/scumm/resource.cpp`
(`readIndexFile`, `readResTypeList`), `sound.cpp` (`readSoundResource`). Checked against
Monkey Island 2 (DOS, English: `monkey2.000` md5 `3686cf8f89e102ececf4366e1d2c8126`), 2026-11-11.

## Files
| file | contents |
|---|---|
| `<game>.000` | the index: directories, XOR 0x69 |
| `<game>.001` | the data: one `LECF` block, XOR 0x69 |

Both are runs of **blocks: a 4-char tag, then a `uint32 BE` size that includes the 8-byte
header** (v4 blocks are LE with 2-char tags: `scumm-v4-resources.md`).

## Index (`.000`)
Top-level blocks in order (MI2): `RNAM`, `MAXS`, `DROO`, `DSCR`, `DSOU`, `DCOS`, `DCHR`, `DOBJ`.
A directory (`DROO`, `DSCR`, `DSOU`, `DCOS`, `DCHR`) is `uint16 LE count`, then `count` room
bytes, then `count` `uint32 LE` offsets. Room 0 = unused entry. MI2's `DSOU` has 254 entries,
199 used.

`RNAM` (room names; ScummVM `resource.cpp`, `readIndexBlock`, pre-HE): per room a room byte,
then 9 bytes of name XOR 0xFF, NUL-padded; a room byte of 0 ends it. The names are the makers'
shorthand, cut to 9 characters: MI2 "woodtick", "le-dock", "maintenan"; Atlantis
"sop-theat", "a3-center". `scumm_v5.room_names` reads them.

**Song titles from rooms** (2026-12-13, 2026-12-14): a sound's `DSOU` room is where its data
is *stored*, which is usually but not always where it plays. `extract` titles an unnamed song
by the room it plays in ("MI2 101 woodtick", at most 17 characters; written to
`build/<game>/extracted/rooms.toml`, read after `song_names.toml`): its storage room, unless no
script stored in that room starts it while some room's own scripts (LSCR, ENCD, EXCD, object
VERB code) do; then the room whose own scripts start it most (`extract_music.label_by_room`).
Global scripts (`SCRP`) don't count for that: they run wherever they are called from. Every
song gets a room (MI2 97, Atlantis 113); 6 MI2 songs and 13 Atlantis songs move off their
storage room (MI2 107 "le-dock" → "scabb-isl", 119 → "back-mans", 108 "shore" → "campfire").
Two MI2 moves are doubtful: 201 → "largos" (the voodoo room sets the variable a swamp script
starts it from) and 194 → "le-tortur" (it is also in the Big Whoop tunnels' shuffle).

Rooms that hold many songs are not just packing space: MI2's "le-dock" songs 131-150 are a
medley that global script 141 queues at random onto markers of sound 130, started just before
`loadRoom 70`, so they play at the dock; "storage" 212-220 and "maintenan" 193-200 are picked
at random by global scripts 166 and 164 in the Big Whoop tunnels (rooms 88-93). No script
starts these by number, so they keep their storage room, which is right.

## Scripts (`scumm_v5_script.py`, 2026-12-14)
A linear decoder of v5 bytecode after ScummVM `script_v5.cpp` (opcode table `setupOpcodes`,
operands per `o5_*` handler). Checked on the data: every script block in MI2 (2144: 167 SCRP,
612 LSCR, 110 ENCD, 110 EXCD, 1145 VERB) and Atlantis (2806) decodes exactly to its end, and
every jump target (MI2 17,328, Atlantis 25,669) and VERB entry lands on an instruction.
- `LSCR`: script number byte, then code. `ENCD`/`EXCD`: code. `OBCD` holds `CDHD` (object
  id at +0, uint16 LE) and `VERB`: (verb byte, uint16 LE offset from the VERB block's start)
  entries ending in 0, then code. `SCRP` numbers come from the index's `DSCR`.
- Sound starts: `startSound`/`startMusic` (MI2 uses only startSound) and iMUSE through
  `soundKludge` (`sound.cpp` `soundKludge` → `imuse.cpp` `doCommand_internal`): `a[0]` =
  param << 8 | cmd; `[8, snd]` starts `snd`; `[0x10F, 8, snd]` queues that start for the
  marker set by `[0x10E, snd2, marker]` (the MI2 medley); `[-1]` runs the queue now.
- Variable starts are few (MI2 14, Atlantis 1); each sets its variable from a constant or
  `getRandomNr` arithmetic a few instructions earlier.

## Data (`.001`)
- `LECF` holds a `LOFF` block, then one `LFLF` per room.
- `LOFF`: a count byte, then `(uint8 room, uint32 LE offset)` per room. The offset is where
  the room's `ROOM` block starts (inside its `LFLF`).
- **A resource is at `LOFF[room] + directory offset`** (MI2: every used sound resolves).

## Sound blocks
A sound is a `SOUN` block. In MI2 it holds a `SOU ` container whose children are one per
driver: `ROL ` (MT-32), `ADL ` (AdLib), `SPK ` (PC speaker), `SBL ` (Sound Blaster digitised),
and in other releases `GMD `, `AMI `, `MAC `, `TOWS`.
- **The children's size fields exclude their 8-byte header** (`readSoundResource`:
  `size = readUint32BE() + 8`); the `SOUN` and `SOU ` sizes include it.
- ScummVM picks one child per output device by priority; for a native MT-32 it is `ROL `
  (priority 5).
- MI2: 142 of the 199 sounds have a `ROL ` part (most also `ADL `, many `SPK `); 19 are
  AdLib only, 3 Sound Blaster only, 1 PC speaker only. Two `SOUN` blocks hold an empty `SOU `
  (size 0), which the reader treats as having no parts.
- A `ROL ` part is iMUSE MIDI: `imuse-format.md`.
