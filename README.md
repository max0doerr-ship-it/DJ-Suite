# DJ Suite

Segue, fxbox and QueSet in one window, with four tabs:

| Tab | Shows | Tool |
|---|---|---|
| Live | what mixes well after the track you loaded | Segue |
| Sets | sets made on the set builder | Segue |
| FX | Serato's effects and stems from the LPD8 | fxbox |
| Cues | QueSet's track list, waveform and pads: analyze, fix and write cues right in the tab | QueSet |

**Install.** Download `DJ-Suite-Setup.exe` from the latest release and double-click it. It installs DJ Suite
for you (no admin password) into `%LOCALAPPDATA%\Programs\DJ Suite`, puts DJ Suite in the Start menu and on the
Desktop, and sets up the Python parts fxbox needs. DJ Suite runs on Python, which fxbox and Segue already use;
if it isn't there, the setup offers to install it. Windows may say "Windows protected your PC" the first time
(the setup isn't signed): press **More info**, then **Run anyway**. Without installing: unzip
`DJ-Suite-windows.zip` and double-click `DJ Suite.bat`.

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
| (top) | the suite window: `djsuite.py`, `shell.html`, its updater `suite_update.py` | 0.4.1 | `DJ Suite.bat` |
| `segue/` | Segue (live mix suggestions, set builder) | 1.6.4 | `python -m ai_dj` in `segue` |
| `fxbox/` | fxbox (Serato FX and stems from the LPD8) | 4.33 | `fxbox hub.bat` in `fxbox` |
| `queset/` | QueSet (phrase hotcues) | bug check 3 | `queset\run_queset.bat`, or `queset\dist\QueSet\QueSet.exe` once built |

The suite starts and shows these copies. A copy it finds somewhere else (an older fxbox on the Desktop,
a QueSet.exe you picked) is only used when DJ Suite's own copy isn't there. The first time DJ Suite's
fxbox starts, it copies `settings.json` from the fxbox you used before; that old folder is left as it was.

**Updates.** DJ Suite updates as one app. Segue's, fxbox's and QueSet's own updaters switch themselves
off inside DJ Suite, so nothing is ever pulled in from the old `AI-DJ`, `fxbox` or `queset` repos. Those
repos are left as they were and keep working for the stand-alone apps.

**Releases.** When `main` gets a new `VERSION` in `djsuite.py`, GitHub Actions tests every part, builds
QueSet.exe and publishes `DJ-Suite-Setup.exe` (built from `installer/dj-suite.iss` with Inno Setup) and
`DJ-Suite-windows.zip` (the same `DJ Suite` folder). So merging a version bump into `main` is shipping.

**Updating.** DJ Suite looks for a new release when it opens and every six hours (one small question to
GitHub). When there is one, a strip under the tabs says so; it hides while Serato is open. Nothing is
downloaded until you press **Update**. The download is checked against GitHub's size and SHA-256 before it
ever runs. It installs only while fxbox, Segue and QueSet are all closed (and Serato): DJ Suite never closes
a tool to update. If something is running, it waits and installs the next time you open DJ Suite with
nothing running (after a restart, say), then opens DJ Suite again by itself. The setup itself also refuses
to install over a running tool, and never closes programs. A git checkout never updates itself.

Settings (picked folders, QueSet.exe, the autostart switch) and a log are in `%APPDATA%\DJ Suite`.

**Tests** (all run on every pull request, Windows and Linux):

- suite: `python -m pytest tests` (SUITE tests, the updater included)
- setup (Windows): build with Inno Setup (`iscc installer\dj-suite.iss`), then `installer\test-installer.ps1 -Setup dist\DJ-Suite-Setup.exe`
- Segue: `cd segue` then `python -m unittest discover -s tests -t .` (259 tests)
- fxbox: `cd fxbox` then `python tests.py` (55 tests)
- QueSet: `cd queset` then `python -m pytest tests` (153 tests; needs its requirements and Tk)

**Changes.** 0.4.1: QueSet is a real tab (its page runs inside the Cues tab, like Segue and fxbox); its
own window still opens from there for watched folders and Compare with my cues.
0.4.0: one-click setup (`DJ-Suite-Setup.exe`) and an Update button that never interrupts a set.
0.3.1: much lighter on CPU while the window is open (Segue's and fxbox's pages stop redrawing all the time).
0.3.0: Segue, fxbox and QueSet all live in this repo and ship as one DJ Suite download.
0.2.0: heavy bug check, lighter on CPU, cleaner window. 0.1.1: bug check of the suite itself.
