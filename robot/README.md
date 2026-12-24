# The robot DJ

Uses the installed Setwing on Windows the way a person does: real mouse, real keyboard, and only what's on screen
to go by. Like Playwright, but for the whole app, with Windows' own message boxes and file windows. It finds what
unit tests can't, such as a click that comes too early or a build that installs but doesn't open.

GitHub runs it on every pull request (the `robot` job in `.github/workflows/tests.yml`), on the setup built from that
pull request. The job's page shows which scenarios passed. Its `robot-report` downloads have a picture of every step:
unzip it and open `index.html`.

| File | What it is |
|---|---|
| `scenarios.py` | what the DJ does and should see: first night, Setwing before Serato, a gig, Live's own window, controller buttons, planning a set, pads, cues, things going wrong, updating, going back, and coming from the older DJ Suite |
| `dj.py` | the DJ's hands and eyes: windows, clicks, a virtual LPD8, touching Serato |
| `fake_serato.py` | a stand-in Serato: same window name, keys, database, Link beat and MIDI port |
| `run.py` | runs the scenarios, each on a fresh Setwing, and writes the report |
| `prepare.ps1` | gets a GitHub Windows machine ready (loopMIDI's driver, a full-size screen, Edge) |

The setup's file name says which build it is: Setwing Dev or Setwing Beta. Beta has no FX, so its FX scenarios are left
out. Both are also installed next to the older DJ Suite (0.5.4 and 0.4.1), which has to keep working.

It only runs on GitHub's machines. It clears Serato's library and Setwing's data between scenarios, so `run.py`
refuses to start anywhere else. Don't take that check out.

## Adding a scenario

Write one for each bug a person had to find. A scenario is a function in `scenarios.py`, listed in `ALL`:

```python
with dj.step("Press Plan a set"):
    dj.app.click("Plan a set", "Button")
    dj.app.sees("The set builder opened")
```

`sees` waits for the words to show up. Raise `Failed("...")` for anything else that's wrong. Use `carry_on=True` for a
step the rest doesn't depend on.

## What it can't tell

- **Real Serato.** The stand-in does what was seen on Serato DJ Pro 5.x. If real Serato does something else, the robot
  still passes. Then change `fake_serato.py` first, so the scenario fails, and fix Setwing after.
- **Sound,** and whether Serato's effects and stems react to fxbox's preset.
- **The real LPD8:** its lights, and pulling its cable. Closing the virtual LPD8 leaves it on the list that fxbox sees,
  so the robot can't try that.
- **The GRV6, SoundCloud and Windows 11.** GitHub's machine runs Windows Server.
- **The Feedback form.** The robot opens it, and must never send it.
- **Pressing Update.** The robot installs the new setup over the last release. The button's download is in
  `tests/test_update.py`.

loopMIDI is free for private, non-commercial use. It's downloaded for each run and isn't part of this repo.
