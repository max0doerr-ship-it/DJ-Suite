# Setwing

**Two builds, one codebase.** They install side by side, each with its own folder, settings, icon and updates:

| | Setwing Beta | Setwing Dev |
|---|---|---|
| For | testers | development: it can break at any time |
| Looks | the normal logo, "Beta" next to the name | a red icon and a red DEV badge |
| FX tab | "Coming later" (its code isn't in the download) | everything |
| Release | `v0.6.0`, the latest release | `dev-v0.6.0`, a pre-release |

They use the same ports, so one runs at a time: opening one while the other is open says so and stops nothing. The first
time either opens, it copies the settings, sets, recaps and cue history of the plain "DJ Suite" (0.5.4 and before) and
leaves that one as it was. That older app stays installed and working, but gets no more updates; it can be uninstalled.
`edition.py` tells the builds apart. What follows is about both, where it doesn't say otherwise.

Segue, fxbox and QueSet in one app, `Setwing.exe`, with four tabs:

| Tab | Shows | Tool |
|---|---|---|
| Live | what mixes well after the track you loaded | Segue |
| Sets | sets made on the set builder | Segue |
| FX | Serato's effects and stems from the LPD8 | fxbox |
| Cues | QueSet's track list, waveform and pads: analyze, fix and write cues right in the tab | QueSet |

**Install.** Download `Setwing-Beta-Setup.exe` from the latest release and double-click it. It installs Setwing
for you (no admin password) into `%LOCALAPPDATA%\Programs\Setwing Beta` and puts Setwing in the Start menu and on
the Desktop, with its logo. Nothing else is needed: Setwing.exe carries everything fxbox, Segue and QueSet
need (no Python to install). Windows may say "Windows protected your PC" the first time (the setup isn't
signed): press **More info**, then **Run anyway**. Without installing: unzip `Setwing-Beta-windows.zip` and
double-click `Setwing.exe`.

**On a Mac.** `installer/build-mac.sh dev|beta` makes `Setwing-Dev-mac-arm64.dmg` (Apple chip) or `-x86_64` (Intel) on
a Mac of that kind; needs macOS 14 or newer. The tests build and try all of them (`installer/test_mac.py`) and keep them under
Artifacts. Each Setwing Dev release gets them too; testers only when Max ticks it in **Release Beta** or starts **Release Mac Beta** (Mac only, a pre-release), because nobody has
tried them with real Serato or a real LPD8 yet. The app isn't signed with an Apple developer account, so the first time macOS
wants **Open Anyway** (`installer/mac-first-time.txt`). It does what it does on Windows, and FX makes its own MIDI port without
loopMIDI. The pop-out doesn't open with Serato by itself (its button works), and its strip and see-through are Windows only.
Find, load, Clear and Add to Prepare press Serato's keys, so they need Setwing turned on under System Settings > Privacy &
Security > **Accessibility**; without an Apple developer account macOS forgets that with every update (remove Setwing there, add
it again). An update replaces the app only once everything of Setwing and Serato has closed, and puts the old one back if
anything goes wrong (`install.log` in the `updates` folder says what).
Settings are in `~/Library/Application Support/DJ Suite Dev` or `Setwing Beta`; the parts run from `app` in there, because an
app on a Mac can't change itself (`mac.py`).

**One app.** Setwing opens one window of its own (Windows' WebView2, the engine Windows apps use; no
browser) and runs fxbox, Segue and QueSet inside it, out of sight: nothing else opens, and they show up in
Task Manager under Setwing. Opening Setwing again while it's open brings its window to the front.

**Live safety.** Inside Setwing each tool is a helper of its own, so one crashing never takes another down.
A tool that crashes starts again by itself, in a couple of seconds (up to three times in ten minutes; then
its tab says so). A healthy tool is never stopped. Closing the window closes the tools with it; while
Serato is open Setwing asks first, since closing fxbox cuts Serato's pads and effects. QueSet still
writing cues (or waiting for Serato to close to write them) finishes first, then closes by itself. If Setwing
itself crashes, the tools keep running and the next Setwing picks them up.

**Ports.** fxbox 8765, Segue 8766 (Segue 1.6 and newer; before that it also used 8765, and its "quit the
old copy" message could stop fxbox), QueSet's page 8767, the set builder on your
phone 8768 (only once it is turned on), the suite 8770.

**Live in front of Serato.** When Serato opens, Live also opens in its own small window that stays in front of
Serato, and closes with it. Closed by hand, it stays closed until **Pop out** (top right on Live and Sets) or the next
Serato. The switch is in Live's settings. It is only a window: Segue and the other parts never notice.

**Serato timing.** Serato only looks for MIDI ports when it starts, so fxbox has to be running before
Serato opens. If Serato is open and fxbox isn't, the suite says so. QueSet writes cues to files once
Serato closes.

**When something goes wrong.** If a tool closes right after starting, its tab says where to look. If
another program sits on a tool's port, the tab says so and the suite leaves it alone. If the suite itself
stops, its window says so and reconnects by itself; fxbox and Segue are not affected. A tool the suite
started that is still loading (Segue reads the whole Serato library first) is never started a second time,
however long it takes.

## One app, one repo

Setwing is its own project, and this repo (`DJ-Suite`) is the one home for all of it:

| Folder | What | Version | Runs on its own with |
|---|---|---|---|
| (top) | the suite: `djsuite.py`, `shell.html`, its updater `suite_update.py`; `Setwing.exe` (built from `djsuite_exe.py` by `installer/dj-suite.spec`) | 0.6.3 | `python djsuite.py` |
| `segue/` | Segue (live mix suggestions, set builder) | 1.7.1 | `python -m ai_dj` in `segue` |
| `fxbox/` | fxbox (Serato FX and stems from the LPD8) | 4.35 | `fxbox hub.bat` in `fxbox` |
| `queset/` | QueSet (phrase hotcues) | bug check 3 | `queset\run_queset.bat`, or `queset\dist\QueSet\QueSet.exe` once built |

Setwing.exe runs these folders' code as it is: it acts as Python for the tools (`Setwing.exe -m ai_dj`,
`Setwing.exe hub.py`, `Setwing.exe main.py --web`), with the libraries they use built in. Those libraries are
listed in `installer/exe_imports.py`, which `python installer/exe_deps.py` writes from the tools' own imports
(the tests fail when it's out of date). From a git checkout, `python djsuite.py` runs the same suite on your
Python. The suite starts and shows these copies. A copy it finds somewhere else (an older fxbox on the Desktop,
a QueSet.exe you picked) is only used when Setwing's own copy isn't there. The first time Setwing's
fxbox starts, it copies `settings.json` from the fxbox you used before; that old folder is left as it was.

**Updates.** Setwing updates as one app. Segue's, fxbox's and QueSet's own updaters switch themselves
off inside Setwing, so nothing is ever pulled in from the old `AI-DJ`, `fxbox` or `queset` repos. Those
repos are left as they were and keep working for the stand-alone apps.

**Releases.** When `main` gets a new `VERSION` in `djsuite.py`, GitHub Actions tests every part, builds
Setwing.exe (and tries it, `installer/test-exe.ps1`) and publishes Setwing Dev: `Setwing-Dev-Setup.exe` (built from `installer/dj-suite.iss` with Inno Setup) and
`Setwing-Dev-windows.zip` (the same folder). So merging a version bump into `main` ships it to Dev, and only to Dev.
Once that version has been tried, **Actions > Release Beta > Run workflow** with its number builds Setwing Beta from the
same code and gives it to testers. Beta never gets a version Dev didn't have.

**Updating.** Setwing looks for a new release when it opens and every six hours (one small question to
GitHub). When there is one, a strip under the tabs says so; it hides while Serato is open. Nothing is
downloaded until you press **Update**. The download is checked against GitHub's size and SHA-256 before it
ever runs. **Install now** closes fxbox, Segue and QueSet (like closing Setwing does), installs, and opens
Setwing again by itself. It never does that while Serato is open, nor while QueSet is writing cues. The
setup itself refuses to install over a running tool, and never closes programs. A git checkout never
updates itself.

Settings (picked folders, the autostart switch) and a log are in `%APPDATA%\DJ Suite Dev` or `%APPDATA%\Setwing Beta` (QueSet's too, in `QueSet` there); each tool's errors
inside Setwing.exe are in `logs` there.

**Crash reports.** Setwing asks once if it may send a report when
something crashes; the logo's menu changes the answer. A report has the kind of error, the places in Setwing's own
code, the versions of Setwing and Windows, whether Serato was open, and a random number for the tester. Never a track's
name, a folder, an error's free text or a log. Reports wait in `crash-reports` in that same folder and go out in the
background while Serato is closed, the same crash once a day. They go to the address in
`SENTRY_DSN` (`crash_reports.py`); empty it to turn all of this off.

**Feedback.** The Feedback button opens a Google form in the browser. Setwing itself sends nothing for it.

**Tests** (all run on every pull request, Windows, Mac and Linux):

- suite: `python -m pytest tests` (SUITE tests, the updater included)
- Setwing.exe (Windows): `installer\build.ps1 -Edition dev` or `beta` (builds the exe and stages `out\Setwing`), then `installer\test-exe.ps1 -App "out\Setwing"`
- Setwing.app (Mac): `installer/build-mac.sh dev` or `beta`, then `python installer/test_mac.py dist-mac/*.dmg` (on a throwaway Mac: it uses the real settings folders)
- setup (Windows): `iscc /DEdition=Dev "/DStage=%CD%\out\Setwing" installer\dj-suite.iss` (or `Beta`), then `installer\test-installer.ps1 -Setup dist\Setwing-Dev-Setup.exe`
- Segue: `cd segue` then `python -m unittest discover -s tests -t .` (259 tests)
- fxbox: `cd fxbox` then `python tests.py` (55 tests)
- QueSet: `cd queset` then `python -m pytest tests` (153 tests; needs its requirements and Tk)

**Changes.** 0.6.3: building sets on a phone works, and the Feedback button opens a form in the browser.
0.6.2: Live opens in its own small window in front of Serato again, when Serato opens.
0.6.1 (0.6.0 and 0.6.1 were test builds only): the app is called Setwing now, not DJ Suite, and there are two builds that install side by side, Setwing Dev and Setwing Beta (FX comes later there). Both can send
crash reports, after a yes, and have a Feedback button.
0.5.4: bug fixes. Cues land on the beat, with Serato 5's own grid where a track has one (analyze and write
older tracks again to move their cues). FX: a tapped tempo no longer jumps while Link is on, and an effect no longer
stays stuck when the MIDI port drops out. Sets: changing the set you're playing keeps following it, and a set always
finishes. A full disk or a damaged file no longer stops a tab, and other websites can't press DJ Suite's buttons.
0.5.1: a darker, two-click installer; Sets can put a set into Serato's Prepare panel (Segue 1.7.0); and nothing to launch. Every tab's part starts when DJ Suite opens (Cues too, and it no
longer closes itself when idle); the "Start tools with the suite" switch and the Start buttons are gone. A
tab that is getting ready says so in DJ Suite's own words, and a part that stops for any reason comes back
by itself. Inside DJ Suite the parts no longer show their own names, headers, Quit button or Live/Sets
buttons, and tabs stay loaded (a hidden one rests), so switching tabs is instant.
0.5.0: one app. DJ Suite.exe with the logo opens its own window (no browser) and runs fxbox,
Segue and QueSet inside itself, with nothing else to install or open. A crashed tool restarts by itself.
Closing DJ Suite closes the tools too (asks first while Serato is open). Update closes them itself. The old
launchers (`DJ Suite.bat`, fxbox's and QueSet's .bat files) are gone from the install; each tool's code still
runs on its own from a git checkout.
0.4.1: QueSet is a real tab (its page runs inside the Cues tab, like Segue and fxbox); its
own window still opens from there for watched folders and Compare with my cues.
0.4.0: one-click setup (`DJ-Suite-Setup.exe`) and an Update button that never interrupts a set.
0.3.1: much lighter on CPU while the window is open (Segue's and fxbox's pages stop redrawing all the time).
0.3.0: Segue, fxbox and QueSet all live in this repo and ship as one DJ Suite download.
0.2.0: heavy bug check, lighter on CPU, cleaner window. 0.1.1: bug check of the suite itself.
