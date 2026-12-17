# DJ Suite

Segue, fxbox and QueSet in one window, with four tabs:

| Tab | Shows | Tool |
|---|---|---|
| Live | what mixes well after the track you loaded | Segue |
| Sets | sets made on the set builder | Segue |
| FX | Serato's effects and stems from the LPD8 | fxbox |
| Cues | opens QueSet in its own window | QueSet |

Double-click `DJ Suite.bat` (needs Python, which fxbox and Segue already use).

**Live safety.** Every tool keeps running as its own program. The suite only shows them, and starts one
that isn't running (with "Start tools with the suite" on). It never stops one: closing the suite, or the
suite crashing, leaves fxbox and Segue running, and one tool crashing doesn't touch the others.

**Ports.** fxbox 8765, Segue 8766 (Segue 1.6 and newer; before that it also used 8765, and its "quit the
old copy" message could stop fxbox), the suite 8770.

**Serato timing.** Serato only looks for MIDI ports when it starts, so fxbox has to be running before
Serato opens. If Serato is open and fxbox isn't, the suite says so. QueSet writes cues to files once
Serato closes.

Settings (picked folders, QueSet.exe, the autostart switch) and a log are in `%APPDATA%\DJ Suite`.
Tests: `python -m pytest tests`.

Segue and fxbox live in their own repos (`AI-DJ`, `fxbox`). QueSet's code is in the `queset` folder here
(it still runs on its own: `queset\run_queset.bat`, tests: `python -m pytest queset/tests`).
