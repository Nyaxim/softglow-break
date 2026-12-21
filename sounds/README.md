# Bundled sounds

Every `.wav` file in this folder is offered by the installer as "Include extra sounds
from the author" (ticked by default). When included, it appears in
Settings → Sound in both lists (break start and break end); the file name becomes
the label.

* `name.wav` — used for both the start and the end of a break.
* `name_start.wav` + `name_end.wav` — one sound with different start and end cues.

Requirements: uncompressed WAV (PCM, 8/16/24/32-bit), up to 8 MB. Short cues
(1–3 s) work best. Loudness is normalized to the built-in sounds, then the volume
slider applies.

Make sure you have the right to redistribute every sound you put here
(your own recordings, CC0 or a compatible licence).

## Your own sounds without rebuilding

Put WAV files into `%APPDATA%\SoftglowBreak\sounds` (Settings → Sound → *My sounds →
Open folder*). They work exactly like the files here, take priority on equal names,
and are never touched by updates or uninstalling — unlike this folder, which is part
of the program files and is replaced on every update (or removed if the installer
option is unticked).
