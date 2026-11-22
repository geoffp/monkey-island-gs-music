# Template for the NTP disk's README.TXT (`just disk` fills it in: src/migs/diskreadme.py).
# Lines starting with "#" are dropped. Fields come from the build: {songs} (songs per
# variant folder), {first} and {last} (their file names), {gaps} (SenseiPlay's placeholder
# files). [[...]] is left out when a field in it is empty. A paragraph with a field is
# re-wrapped to 70 columns once filled in. The rest is written by hand: keep the variant
# folders in step with the justfile's ntp_modes. ProDOS text: plain 7-bit ASCII.
THE SECRET OF MONKEY ISLAND - MT-32 SOUNDTRACK FOR THE APPLE IIGS
=================================================================

The Roland MT-32 soundtrack of The Secret of Monkey Island, sampled
from the MT-32 and arranged as NinjaTrackerPlus songs for the IIGS's
Ensoniq DOC. The disk boots into SenseiPlay; the songs are in /SONGS.

/SONGS holds the same {songs} songs built in several ways:

INST.PER.SONG  Each song carries its own instrument samples, chosen
               for the notes that song plays, with all of the sound
               RAM to itself. The best-sounding set: listen to these.

INST.SHARED    Every song uses one common set of instrument samples,
               identical in every file. A game could then load the
               instruments into sound RAM once and only each song's
               notes after that, but only with a player that keeps
               them there between songs; whether that is worth it is
               still open. The sound RAM is split among the
               instruments of all the songs, so samples are shorter
               and coarser.

SHOT.PER.SONG  As INST.PER.SONG, but a decaying sound whose tone
               changes as it fades may be stored whole, as one long
               sample, instead of an attack and a loop. A trial.

LAYERS.PER.SONG As INST.PER.SONG, but Ice Rain plays as two notes:
               its pad as a sample, and the falling "rain" tone as
               a short loop slid down in pitch row by row. A trial.

These files' volumes are set for a real IIGS. The real sound chip
plays quiet volumes far quieter than emulators do, so soft parts
nearly vanish; the volumes here are raised to bring them back to the
levels the MT-32 played them at. In an emulator, the soft parts come
out too loud.

The instruments are sampled from the MT-32 without the faint reverb
its recordings otherwise carry, so drum and note tails end where
the instrument does.

Songs that loop in the game loop here too, from the start, for as
long as they play; the others play once and stop.

The file names ({first} to {last}) are the game's sound numbers.[[  {gaps}
is a placeholder that SenseiPlay appears to need in long folders;
ignore it.]]
