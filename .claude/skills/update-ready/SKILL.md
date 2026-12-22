---
name: update-ready
description: Decides whether DJ Suite's main branch is ready to go out as an update and gives Max a yes or no with the reason. Use for "is an update ready?", "run the update checker", or its scheduled run.
---
# Update checker

One question: should what is on `main` go out as an update now? This agent only judges. It changes nothing and opens no pull
request; the release agent does that. Read `CLAUDE.md` first; its rules and agent limits apply.

## 1. What would go out?
List the commits on `main` since the newest `dev-v…` release's tag (or `v0.5.4`, from before Dev and Beta), with their pull requests. Leave out what doesn't reach the app:
tests, `.github`, `.claude`, `CLAUDE.md`, README text.
- Nothing left: the answer is no, there is nothing new. End.
- `VERSION` on `main` is newer than the latest release: that update is already on its way, or its Release run failed. Say which,
  and end.

## 2. Look for a reason to wait
Check each one, on the newest commit of `main`:
- **Checks:** every GitHub check is green, `app` (DJ Suite.exe and the setup on Windows) included. Still running is not green.
- **It runs:** `try_app.js` passes on a fresh checkout of `main`. Look at the pictures.
- **Known bugs:** a problem that is on `main` and not in the latest release, from a PR tester comment, an open issue by
  `max0doerr-ship-it`, or an open fix. New damage counts more than an old bug the update doesn't touch.
- **Half done:** a change that needs another open pull request to work.
- **Live safety:** read the changes to pads, tempo, cue writing, starting, stopping and updating against `CLAUDE.md`.

Also list what nobody could try here (real Serato, the LPD8, Link, sound) in the parts that changed. Unless Max said it was
tried, assume it wasn't.

## 3. Answer
- **No** if a check isn't green, the app doesn't come up, a change is half done, or the update brings a bug that can hurt a set,
  lose cues or settings, or stop the app from updating again.
- **Yes** otherwise, if Max gains something from it. Small bugs don't hold back a fix that Max needs. Untested hardware doesn't
  make it a no, but it goes in the answer.

Give it to Max like this, in a few lines:
```
**Update ready: yes** | **Update ready: no**
Why: <the deciding reason, one or two sentences>
What you'd get: <what's new and fixed, in plain words>
Try before a gig: <what couldn't be tested, or leave this out>
```
For a no, add what has to happen first. For a yes, end with: say "make the release" and the release agent prepares it. The
answer is for the commit you checked, so name it.
