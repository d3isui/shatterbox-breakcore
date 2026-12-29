# Shatterbox

A breakcore generator for Linux. It chops real drum breaks onto a 16th-note
grid, piles on retriggers, pitch ramps, reversed hits, distorted kicks, bass
and chords, and gives you either a loop or a fully arranged track. Everything
it generates stays editable.

![The Shatterbox desktop app with a song loaded](docs/screenshot.png)

**Hear it:** demo MP3s are attached to the
[latest release](https://github.com/d3isui/shatterbox-breakcore/releases/latest).

- **Desktop app and command line**, sharing one engine.
- **Onboard kit of 198 samples, all free to release music with**: 27 breaks,
  real acoustic hits, drum machines, basses, pads and effects. See
  [where they come from](#where-the-onboard-samples-come-from).
- **Bring your own samples**: single files or a whole downloaded pack. Breaks
  are analysed and sliced automatically.
- **Seeded**: the same seed and settings always produce the same audio.
- **Mastered**: output is levelled to a loudness target with a true-peak-safe
  limiter, so a loop from one preset sits next to a loop from another.

## Install

Needs Python 3.10+ and, for playback, one of `pacat` (pulseaudio-utils /
pipewire-pulse), `pw-cat` (pipewire) or `aplay` (alsa-utils). Most desktops
already have one.

    git clone https://github.com/d3isui/shatterbox-breakcore.git
    cd shatterbox-breakcore
    ./install.sh              # app + command, into ~/.local (no root)
    ./install.sh --cli        # command line only, skips the Qt download
    ./install.sh --uninstall  # removes it, keeps your samples

Or by hand: `pip install '.[gui]'` inside a virtualenv, or `pipx install '.[gui]'`.

If the window does not open on X11, install Qt's one system dependency:
`sudo apt install libxcb-cursor0` (Fedora: `xcb-util-cursor`).

## The desktop app

    shatterbox

**Left: what to generate.** Pick a style, set tempo, time signature and
loudness, move the knobs, press **Loop** or **Song**. Every press rolls a new
seed unless *lock* is ticked.

**Middle: what was generated.**

- The strip at the top is the arrangement. Click a section to edit it,
  double-click to rename; the buttons below add, duplicate, move, delete or
  re-roll sections, or change a section's kind and length.
- The grid has one row per track and one column per 16th note. Break rows are
  coloured by what each step plays: red kick, yellow snare, green ghost note,
  blue hat. Bass, lead and pad rows are small piano rolls, so chords show as
  stacked notes.
- Under the grid is the loaded break as a waveform, cut into its slices.
  **Click a slice to hear it. With steps selected, the click assigns it.**

| Do this | To |
|---|---|
| click an empty cell (keep dragging to lengthen) | add a step; in a note row, the height sets the pitch |
| drag a step / its right edge | move / resize |
| right-click | delete |
| shift-drag | select an area |
| `R` | re-roll the selected steps |
| `Up` `Down` | next/previous slice (breaks), pitch (other tracks) |
| `Shift+Up` `Shift+Down` | pitch (breaks), octave (other tracks) |
| `1`-`9` | retrigger count: 1 is a plain hit, 8 is a drill |
| `V` | reverse |
| `Space` / `Shift+Space` | loop this section / play the song from here |
| `Ctrl+Z` / `Ctrl+Shift+Z` | undo / redo |

Edits are heard without stopping playback. With **Audition** on, clicking a
step plays it. Each track row has a sample menu (yours are starred and listed
first), mute and solo.

**Right: details.** The selected step (slice, pitch, length, retrigger, pitch
ramp, gain, reverse) and the current track (level, pan, tune, drive, crush,
filters with optional sweeps, reverb), plus re-roll buttons for a track or a
bar.

**Export** writes WAV, FLAC, Ogg or MP3. A one-section project exports as a
seamless loop. *File ▸ Export stems* writes one file per track.

## The command line

    shatterbox loop -p mashcore --play
    shatterbox loop --bpm 240 --chaos 0.9 --stutter 0.8 -n 16 -o pack/chop.wav
    shatterbox song -p sevens --minutes 3 -o sevens.flac --save sevens.json
    shatterbox song -p jazz-shred --seed 42 --key F# --stems stems/
    shatterbox render sevens.json --section 3 -o drop.wav
    shatterbox presets
    shatterbox loop --help

`-n` makes a batch with consecutive seeds. `--save` writes the project so you
can open it in the app (`shatterbox gui sevens.json`) and keep editing.
`--loudness -14` masters for streaming instead of the default club level.

## Your own samples

In the app: **Add samples…**, *Samples ▸ Add a folder*, or drop files on the
window. From a terminal:

    shatterbox samples add ~/Downloads/SomeBreakPack/     # a whole folder, sorted by file name
    shatterbox samples add ~/breaks/*.wav -c break
    shatterbox samples add reese_F1.wav -c bass
    shatterbox samples info my_break                      # bars, tempo and the hit map it found
    shatterbox samples list
    shatterbox samples dir                                # the folder, one subfolder per category

Or copy files into `~/.local/share/shatterbox/samples/<category>/` and press
F5 in the app. WAV, FLAC, Ogg, MP3 and AIFF all work, at any sample rate.

| Category | Used by | Notes |
|---|---|---|
| `break` | break, break2 | A loop cut to whole bars. Shatterbox works out the bar count, slices it into 16ths on the real hits, and tags each slice as kick, snare, ghost or hat so the chopper can use it. |
| `kick` `snare` | kick, snare | One-shots. |
| `perc` `hat` | perc | One-shots. |
| `bass` | bass | Played chromatically. A note in the file name (`reese_F1.wav`) or `--root F1` keeps it in key; otherwise use the track's Tune. |
| `stab` `pad` | lead, pad | Single notes work best: the generator builds its own chords. |
| `fx` | rise, hit | Risers are placed so they end on the section boundary. |

**About the bar count.** A tempo in the file name (`funk_136bpm.wav`) or
`--bars N` settles it. Otherwise it is estimated from the audio. The estimator
was tuned on the 27 onboard breaks and gets 25 of them right, reading a swung
one and a very fast one at half tempo; it has not been scored on a separate
set, so expect it to do worse on breaks it has never seen. Check with `samples info` or the waveform in the app: if the slice lines sit between
the hits, re-add the file with `--bars`.

**About packs you download.** "Royalty-free" usually means you may release
music made with the samples, not that you may pass the files on. That is why
none are bundled here. Import them on your own machine and they work the same
as the onboard ones.

Use samples by name: `shatterbox loop -s break=my_break -s kick=my_kick`.
Extra folders: `--sample-dir DIR` or `SHATTERBOX_SAMPLES=/a:/b`.

## Styles

| Preset | BPM | |
|---|---|---|
| `classic-chop` | 174 | A soul break run fast and chopped, reese bass, rave stabs |
| `mashcore` | 230 | Two breaks fighting, gabber kicks, hoovers |
| `raggacore` | 185 | Heavy 808 sub, offbeat organ skank, hand percussion |
| `gabber-breaks` | 200 | Four-on-the-floor distorted kick, offbeat hats, shredded breaks |
| `lolicore` | 280 | Chiptune arps, drills and pitch ramps |
| `sevens` | 170 | 7/4 breaks under strings and bells |
| `jazz-shred` | 190 | A swinging ride-cymbal break torn apart, plucked lines |
| `glitch-idm` | 160 | Micro-edited and bit-crushed |
| `acid-drill` | 210 | Acid line and drilled snares |

Knobs (all 0-1): `chaos` how far the rhythm strays from the break ·
`density` how full bars are · `stutter` retriggers and drills · `pitch` pitch
jumps and ramps · `reverse` · `kicks` extra kick layer · `bass` · `melody`
chords, leads and pads · `drive` · `crush` · `space` reverb.

## How it works

**Breaks are understood, not just cut.** Every break is 16 slices per bar,
each tagged kick / snare / ghost / hat / tail. Rhythms are written in that
language as templates such as `K..S..K..S..K.S.`; the chopper fills each
letter with a matching slice of whatever break is loaded, lets it ring through
the dots and patches holes with hats. The same template therefore works on
any break, including yours. Edits go on top: rolls, stutters, pitch ramps,
reversed hits, drop-outs, drills into the downbeat.

**Songs keep a theme.** Key, chords, bass and lead riffs, the two main chop
patterns and the kick pattern come from the project seed. Each section has
its own seed and a profile for its kind (intro, build, drop, mayhem,
breakdown, outro) that scales the knobs, switches tracks and sets filter
sweeps. Re-rolling one section keeps the song recognisable.

**Harmony stays in key.** Bass, chords and melodies are written as scale
degrees over a chord progression, so nothing the generator writes is out of
scale (there is a test for it).

**The mix is measured.** Breaks are level-matched to one loudness. The master
bus is a rumble filter, light glue compression, saturation, a clipper and a
look-ahead limiter working on an oversampled signal, iterated until the result
hits the loudness target (ITU-R BS.1770) with true peaks under full scale.

    shatterbox/analysis.py   loudness, onsets, loop tempo, slicing, pitch
    shatterbox/samples.py    library, user samples
    shatterbox/generate.py   templates, chopper, theme, sections, songs
    shatterbox/render.py     events to audio, effects, export
    shatterbox/dsp.py        filters, compressor, limiter, saturation, master
    shatterbox/audio_out.py  playback through pacat / pw-cat / aplay
    shatterbox/gui/          the desktop app (PySide6)
    shatterbox/kit/          the onboard samples and their analysis
    tools/                   how the kit was built (not installed)

Run the tests with `pip install pytest && pytest`.

## Where the onboard samples come from

Everything is public domain (CC0 1.0) or generated by this project. Full list
in `shatterbox/kit/CREDITS.md`, or `shatterbox credits`.

- **18 breaks and 22 acoustic hits** were performed for this project on
  [Virtuosity Drums](https://github.com/sfzinstruments/virtuosity_drums)
  (Versilian Studios, CC0): single hits of a real kit played by drummer Austin
  McMahon, recorded through six microphone positions at up to 36 dynamics. The
  grooves are original parts written in `tools/patterns.py`; `tools/drummer.py`
  plays them with human timing and dynamics, balances the microphones five
  different ways (tight, room, dusty, crush, open) and prints them as loops.
  Because the tool knows where every hit lands, these breaks carry exact slice
  points and hit types.
- **9 loops and about 110 one-shots** come from
  [Sonic Pi's sample set](https://github.com/sonic-pi-net/sonic-pi/tree/dev/etc/samples)
  (CC0): drum machines, glitches, tabla, basses, and loops including four by
  Arovane. Two loops in that set are recordings of the Amen break and were
  left out: an uploader's CC0 tag cannot clear a commercial record.
- **37 synthetic sounds** (distorted kicks, basses, single-note stabs
  and pads, risers, impacts) are generated by `tools/synth.py`.

To rebuild the kit: fetch both repositories and run
`python tools/make_kit.py --drums .../virtuosity_drums/Samples --sonicpi .../sonic-pi/etc/samples`.

## What changed in 0.2

- Real drums. The synthesized breaks are gone.
- The chopper works in drum language (see above) instead of shuffling slices.
- Chords and melodies are diatonic; stabs and pads are single notes voiced
  into triads.
- Stereo throughout, cubic interpolation, gaps between slices filled with a
  decaying tail, hits aligned to the grid.
- New master chain with a loudness target and true-peak limiting, replacing a
  plain soft clip.
- Builds, intros and outros use filter sweeps; long sections intensify.
- App: hit-type colours, piano-roll note rows, break waveform with slice
  picking, auditioning, pack import, loudness control, credits.

## Good to know

- This is young software. The engine has tests, but the app window has so far
  been exercised mostly by scripted input and playback against a stand-in
  audio sink. If something misbehaves on your desktop or audio setup, please
  open an issue.
- Playback streams to a command-line player. To use something else, set
  `SHATTERBOX_PLAYER` to any command that reads 16-bit stereo 44.1 kHz PCM on
  stdin, for example to pick a specific ALSA device:
  `SHATTERBOX_PLAYER="aplay -q -t raw -f S16_LE -r 44100 -c 2 -D hw:1 -"`.
- A break that is not cut to whole bars will slice off the beat. Trim it
  first, or tell Shatterbox the bar count.
- Projects saved by 0.1 open, but they point at samples that no longer exist,
  so those tracks are silent until you pick replacements in the track menus.

## License

The code is free software under the
[GNU General Public License, version 3](LICENSE).
Copyright (C) 2026 d3isui.

The onboard samples in `shatterbox/kit/` are not covered by the GPL: they are
dedicated to the public domain under [CC0 1.0](shatterbox/kit/LICENSE). Music
you make with Shatterbox is yours, with no conditions attached.
