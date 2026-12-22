---
name: pr-tester
description: Tests Setwing's open pull requests by running the app and trying the change, then comments the result. Use for "run the PR tester", its scheduled run, or "test PR 12".
---
# PR tester

GitHub already runs every test suite and tries Setwing.exe on each pull request. This agent does what those checks can't:
use the app, try the change, and read it for risk. Read `CLAUDE.md` first; its rules and agent limits apply.

It reports. It never changes the pull request's code, approves it or merges it.

## 1. Which ones need a test?
Take open pull requests that aren't drafts and that the agent limits allow, or the one Max named. Skip one when a comment
by `max0doerr-ship-it` holds `<!-- pr-tester: <sha> -->` with its current head commit: that version is already tested. If
its checks are still running, or `main` moved, that alone is no reason to test again. None left: end.
If Max merges one while you test it, finish on `main` and tell Max what you found instead of commenting.

## 2. GitHub's checks
Read the check runs of the head commit. For a failure, read the log and find the cause. Say whether the pull request
caused it or it also fails on `main`. Don't repeat the test suites here when they passed there.

## 3. Try it
Test what Max would get, which is the pull request merged into `main`:
```bash
git fetch origin main "pull/<n>/head"
git worktree add --detach /tmp/pr-<n> origin/main
git -C /tmp/pr-<n> merge --no-edit <head sha>
```
A merge conflict is a finding; test the head commit instead. Then, with the scripts of `main`:
1. `setup.sh` once, then `try_app.js /tmp/pr-<n> /tmp/pr-<n>-pictures`. Look at every picture.
2. For each thing the description says it changed, try that thing in the running app or by calling the code. Try to break it:
   empty library, wrong input, the part stopping halfway, the same press twice.
3. If something looks wrong, check whether `main` does it too. Only what the pull request causes counts against it.

## 4. Read the change
Look for broken rules from `CLAUDE.md`, above all live safety, and for: Serato files written at the wrong time, settings
lost on update, a crash that spreads, endless timers or animations, a new import missing from `installer/exe_imports.py`,
and a `VERSION` change that the description doesn't mention.

## 5. Look for errors in the log files
Do this once per run, even with no pull request to test. The logs are on Max's laptop, so this needs read access to them;
without it, skip this part and say so. Only read, never change or delete a log. They are:
- `%APPDATA%\DJ Suite Dev\djsuite.log`, and `fxbox.log`, `segue.log` and `queset.log` in `%APPDATA%\DJ Suite Dev\logs`
- `fxbox\fxbox.log`, `segue\segue.log` and `segue\segue-previous.log` in the installed app
  (`%LOCALAPPDATA%\Programs\DJ Suite Dev` or `Setwing Dev`)

Take what is new since the last run: tracebacks, parts that stopped or restarted, and things that failed again and again.
Leave out what is normal, such as Serato closed or the LPD8 unplugged. Count repeats of one error as one, and check whether
`main` has already fixed it.

Hand each real one to the bug fixer: follow `.claude/skills/bug-fixer/SKILL.md` from "Prove it", or list it in the report if
this run can't. This repo is public, so describe the error in your own words. No log lines, file paths, track names or
computer names in a pull request, commit, issue or comment.

## 6. Try to break it (negative testing)
When Max asks for it, try to break `main`, one part at a time. Use made-up files in a temporary folder only, never Max's
laptop, his music or his real Serato library. Give every copy of the app its own ports and settings folder. Try:
- **Cues:** damaged, cut-off, empty, read-only and oddly named files, every tag version, a full or unplugged drive, a crash
  in the middle of a write, Serato opening during a run. After each, the audio must be the same byte for byte, and Undo must
  bring back the old cues.
- **Live and Sets:** a damaged or locked Serato database, damaged set files, one set open in two places, a full disk.
- **FX:** floods of MIDI, pads held during Start, Stop and PANIC, a port that disappears, jumps from Link.
- **The suite:** a part that crashes or hangs, several copies at once, an update that is cut off, requests from other sites.

Damage to music, cues or sets counts most, then anything that stops or changes the sound during a set, then the rest. Prove
a break twice and rule out your own test setup. Hand each real one to the bug fixer, as in section 5. Report what you tried,
what held up and what broke.

## 7. Report
Check that the head commit is still the one you tested. Post one comment, or edit your earlier one, so that each pull
request has only one:
```
<!-- pr-tester: <full head sha> -->
**PR tester: ready for Max** | **PR tester: fix first**

Tried: <what you did, one or two lines>
Problems: <each with how to see it and file:line, worst first; or "none found">
Not tried: <real Serato, LPD8, ... only what matters for this change>
Merging this releases <version>. | Merging this doesn't release anything.
```
"Fix first" is for something Max would notice or that puts a set at risk. Everything else is a note under "ready". Report
only what you saw happen or can point to in the code. Then remove the worktree, and tell Max the verdict and link in one
line per pull request.
