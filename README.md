# DJ Suite

Segue, fxbox and QueSet in one window, with four tabs:

| Tab | Shows | Tool |
|---|---|---|
| Live | what mixes well after the track you loaded | Segue |
| Sets | sets made on the set builder | Segue |
| FX | Serato's effects and stems from the LPD8 | fxbox |
| Cues | QueSet's track list, waveform and pads: analyze, fix and write cues right in the tab | QueSet |

Double-click `DJ Suite.bat` (needs Python, which fxbox and Segue already use).

**Live safety.** Every tool keeps running as its own program. The suite only shows them, and starts one
that isn't running (with "Start tools with the suite" on). It never stops one: closing the suite, or the
suite crashing, leaves fxbox, Segue and QueSet running, and one tool crashing doesn't touch the others.
QueSet starts the first time you open the Cues tab (it isn't needed mid-gig), not with the suite.

**Ports.** fxbox 8765, Segue 8766 (Segue 1.6 and newer; before that it also used 8765, and its "quit the
old copy" message could stop fxbox), QueSet's page 8767, the suite 8770.

**Serato timing.** Serato only looks for MIDI ports when it starts, so fxbox has to be running before
Serato opens. If Serato is open and fxbox isn't, the suite says so. QueSet writes cues to files once
Serato closes.

**When something goes wrong.** If a tool closes right after starting, its tab says where to look. If
another program sits on a tool's port, the tab says so and the suite leaves it alone. If the suite itself
stops, its window says so and reconnects by itself; fxbox and Segue are not affected. A tool the suite
started that is still loading (Segue reads the whole Serato library first) is never started a second time,
however long it takes.

## One app, one repo

DJ Suite is its own project, and this repo (`DJ-Suite`) is the one home for all of it:

| Folder | What | Version | Runs on its own with |
|---|---|---|---|
| (top) | the suite window: `djsuite.py`, `shell.html` | 0.3.0 | `DJ Suite.bat` |
| `segue/` | Segue (live mix suggestions, set builder) | 1.6.3 | `python -m ai_dj` in `segue` |
| `fxbox/` | fxbox (Serato FX and stems from the LPD8) | 4.32 | `fxbox hub.bat` in `fxbox` |
| `queset/` | QueSet (phrase hotcues) | bug check 3 | `queset\run_queset.bat`, or `queset\dist\QueSet\QueSet.exe` once built |

The suite starts and shows these copies. A copy it finds somewhere else (an older fxbox on the Desktop,
a QueSet.exe you picked) is only used when DJ Suite's own copy isn't there. The first time DJ Suite's
fxbox starts, it copies `settings.json` from the fxbox you used before; that old folder is left as it was.

**Updates.** DJ Suite updates as one app. Segue's, fxbox's and QueSet's own updaters switch themselves
off inside DJ Suite, so nothing is ever pulled in from the old `AI-DJ`, `fxbox` or `queset` repos. Those
repos are left as they were and keep working for the stand-alone apps.

**Releases.** When `main` gets a new `VERSION` in `djsuite.py`, GitHub Actions tests every part, builds
QueSet.exe and publishes `DJ-Suite-windows.zip` (the whole `DJ Suite` folder). So merging a version bump
into `main` is shipping. There's no one-click updater for the suite yet: download the new zip.

Settings (picked folders, QueSet.exe, the autostart switch) and a log are in `%APPDATA%\DJ Suite`.

**Tests** (all run on every pull request, Windows and Linux):

- suite: `python -m pytest tests` (49 tests)
- Segue: `cd segue` then `python -m unittest discover -s tests -t .` (259 tests)
- fxbox: `cd fxbox` then `python tests.py` (54 tests)
- QueSet: `cd queset` then `python -m pytest tests` (153 tests; needs its requirements and Tk)

**Changes.** Next: QueSet is a real tab (its page runs inside the Cues tab, like Segue and fxbox); its
own window still opens from there for watched folders and Compare with my cues. 0.3.0: Segue, fxbox and QueSet all live in this repo and ship as one DJ Suite download.
0.2.0: heavy bug check, lighter on CPU, cleaner window. 0.1.1: bug check of the suite itself.
