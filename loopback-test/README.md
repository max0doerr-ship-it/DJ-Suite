# Loopback test

Can Windows 11's built-in MIDI loopback carry fxbox to Serato and back, without loopMIDI's driver?
This runs a copy of the installed fxbox over the loopback and writes down what goes each way. It
changes nothing in DJ Suite. It's a test, not part of the app: don't merge it into a release.

**Before** (needs an OK: it installs Microsoft's preview MIDI tools, about 280 MB, one Windows prompt)

1. Install `Windows.MIDI.Services.Tools...-x64.exe` from https://github.com/microsoft/MIDI/releases
2. `midi loopback create --root-name "DJ Suite Loopback"` (lasts until the MIDI service restarts)

**The test**, about 5 minutes

1. Close DJ Suite and Serato. Run `Start loopback test.bat`. An fxbox window opens.
2. Open Serato. In Setup > MIDI turn on **DJ Suite Loopback (B)** and leave **(A)** off. Tick
   **Enable output lighting**, pick the **fxbox** preset, press **Load**.
3. Play a track. Try a few effect pads (PROGRAM + pad 1), then stem pads (PROGRAM + pad 2).
4. Close Serato, open it again, and press a stem pad twice.

`work/report.txt` then says whether Serato answered the pads with lights, before and after the
restart. Only a person can say whether it sounded right.

Why (A) stays off: Serato sends its lights into B and they come out of A. If Serato listened to A as
well, it would hear its own lights as button presses.

**Undo:** quit the test fxbox, delete this folder, turn the loopback off in Serato's Setup > MIDI,
uninstall Windows MIDI Services Tools in Settings > Apps, and restart the laptop.
