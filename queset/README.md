# QueSet

Automatic, phrase-aware hotcues for **Serato DJ Pro** on Windows. QueSet listens to each track, finds the beat grid
and the 8-bar phrases, works out the song structure, and writes named, color-coded hotcues into the file, where
Serato reads them.

| Pad color | Name | Where it goes |
|---|---|---|
| Green | Intro | first downbeat of the track |
| Amber | Build | start of the build-up into a drop (snare rolls, risers) |
| Red | Drop 1, Drop 2 | where the full energy comes in |
| Blue | Breakdown | kick and bass drop out |
| Yellow | Groove | kick returns after a breakdown, before the drop |
| Cyan | Bar 17, Bar 81… | spare pads: phrase starts, spread through the track |

QueSet also adds two **saved loops** (8 bars by default, set in Settings): one on the intro and one on the outro
(where the track winds down), for long mixes. The outro gets only the loop, no hotcue, so the pads go to the
parts you jump to. They go in Serato's saved-loop slots, not on the hotcue pads, and any loops you saved yourself
are kept. Loops are written to files only; SoundCloud tracks get cues but no loops yet.

All cues sit on a downbeat at the start of a phrase. Names and colors can be changed in **Cue names & colors…**.
Serato DJ Pro has 8 hotcue pads. If a track has more sections than that, the most useful ones are kept
(intro, drops, builds, breakdowns), and the pads are filled left to right in time order.

**Fixing cues before you write:** drag a flag on the waveform (it snaps to bars, Shift snaps to beats), or click
it and nudge it with ←/→. Right-click a flag to retype, rename or delete it, or right-click an empty spot to add a
cue of any type. Names renumber themselves (Drop 1, Drop 2…), the intro and outro loops follow their cues, and
Ctrl+Z undoes.

**Serato DJ Pro 5 beat grids:** Serato 5 can give a track several tempo markers. QueSet reads all of them: for
SoundCloud tracks the sections are found on Serato's grid, tempo changes included; for files every cue and loop
lands on a beat of Serato's grid. If a grid is in a layout QueSet doesn't know, the track says so instead of
quietly drifting.

## What works with what

* **Files on your computer or USB**: MP3, WAV, AIFF, FLAC, M4A (AAC/ALAC). In WAV files the cues go in an ID3 tag chunk inside the file.
* **SoundCloud / TIDAL / Beatport streams: not supported.** There is no audio file to analyze or tag;
  Serato keeps streamed tracks' cues inside its own database. Download or buy the tracks you want cued.
* Made for 4/4 dance music with a steady tempo (house, tech house, techno, EDM). Tracks with tempo changes,
  live drums or no clear kick will get less accurate cues.

## Running it

**Option A, the easy way (needs Python once):**
1. Install Python 3.11 or newer from [python.org](https://www.python.org/downloads/) and tick
   **"Add python.exe to PATH"** in the installer.
2. Double-click **`run_queset.bat`**. The first start takes a minute or two while it installs its libraries;
   after that it opens straight away.

**Option B, a standalone .exe:** double-click **`build_exe.bat`** (also needs Python). It makes
`dist\QueSet\QueSet.exe`, which runs on any Windows PC without Python. The included GitHub Actions workflow
builds the same .exe in the cloud if the code is in a GitHub repository.

## In DJ Suite (the Cues tab)

`QueSet --web` (or `python main.py --web`) runs QueSet as a page at http://127.0.0.1:8767/, which DJ Suite shows
in its Cues tab. Without `--no-browser` it opens in your browser, so it also works on its own. The page does what the
window does day to day: add folders, files and SoundCloud playlists, analyze, check the tracks that need a look, move,
rename, retype, add and delete cues on the waveform (same keys: drag, ←/→, Shift for beats, Del, Ctrl+Z, wheel to
zoom), listen from a cue, write (waiting for Serato to close if it's open) and Undo last write. Watched folders,
Compare with my cues and updates stay in the window (the open-window button at the top right of the page).

Both use the same code for analysis and writing, the same settings, cache, backups and "written" log. Only this
computer can reach the page. Idle, it lets go of its analysis processes after 3 minutes; with an empty list and
nobody looking it closes itself after 20 minutes. A list of tracks is never thrown away like that.

## Updates

The .exe checks GitHub for a newer build each time it starts and downloads it in the background. The
update is installed when you close QueSet, so the next time you open it you're on the new version. Because the
repository is private, paste a GitHub token under **Updates…** (fine-grained token, only the `queset` repo,
Contents: Read-only). It's stored in `%APPDATA%\QueSet\github_token.txt`, never in the app itself.

## Using it

1. **Add** a folder, files or SoundCloud playlists, or drag files and folders onto the window. A short tour
   shows the way the first time you open QueSet (Settings ▸ About ▸ Show the tour brings it back).
2. **Analyze all**, or click a track to preview it. Nothing is written yet.
3. Check the tracks marked **Needs a look** (orange). QueSet flags the ones it's unsure about: no drop found, no
   clear sections, no steady beat, an unusual tempo, no Serato beat grid yet, or a file it can't write to (an MP3
   named .flac, say). The reasons show above the pads. Fix the cues,
   or click **Looks fine**.
4. **Write all** (or select tracks and **Write selected**). Existing hotcues are replaced; saved loops, flips and
   the track color are kept. If Serato DJ Pro is open, QueSet offers to wait and writes the moment you close it.
5. Serato shows the new cues when it loads a track. If one still shows its old cues, select it and use
   **Rescan ID3 Tags** in the Files panel.

**Watching:** in Settings ▸ Watch, pick folders (your downloads, a USB stick) and SoundCloud playlists. While
QueSet is open, new tracks there are added, analyzed and, if QueSet is sure about them, written by themselves
(after Serato closes). Tracks that need a look wait for you, and tracks with your own hotcues are never
overwritten. SoundCloud tracks are picked up once Serato has analyzed them. "Open QueSet when Windows starts"
keeps it running minimized.

Every write is backed up. **Undo last write** puts the previous cues back. Backups live in
`%APPDATA%\QueSet\backups`.

There's also a command line mode: `QueSet.exe --cli "D:\Music"` prints the cues, and `--write` writes them.

### Keyboard shortcuts

| Key | Does |
|---|---|
| Ctrl+O | Add a folder |
| F5 | Analyze all (again: stop) |
| Ctrl+S | Write the selected tracks |
| Space | Stop listening / play again |
| Ctrl+F | Search the list |
| Delete | Remove the selected tracks from the list |
| Ctrl+, | Settings |

QueSet opens where you last closed it, at the same size.

## How it works

1. Decodes the audio (bundled FFmpeg) and builds a spectrogram.
2. Finds the tempo from the rhythm's autocorrelation, fits a constant beat grid over the whole track, then
   snaps it onto the kick drum's attack in the waveform (about 1 ms precision). Off-beat bass and open hats
   can't pull the grid onto the "and".
3. Picks the downbeat and the phrase start from where the music changes: new elements enter on phrase starts.
4. Scores every bar's energy (bass, mids, highs, loudness), labels each 8-bar phrase as full, mid or low,
   and turns the changes into Intro / Drop / Breakdown / Build / Outro. Builds are found from rising
   high-frequency energy in the 4–16 bars before a drop.
5. Writes Serato's `Serato Markers2` tag: ID3 for MP3/AIFF/WAV, Vorbis comments for FLAC, an MP4 atom for M4A.
   MP3 positions get Serato's 1152-sample decoder offset (about 26 ms at 44.1 kHz).

Tag format references: [Mixxx](https://github.com/mixxxdj/mixxx/blob/main/src/track/serato/markers2.cpp) and
[serato-tools](https://pypi.org/project/serato-tools/). The MP3 tag QueSet writes is byte-for-byte what
serato-tools writes for the same cues.

## Tests

`python -m pytest tests` checks detection on synthesized house/EDM tracks with known structure (5 tempos and
layouts), and tag round trips plus undo in all four file types.
