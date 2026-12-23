---
name: bug-fixer
description: Finds and fixes one real bug in DJ Suite and opens a pull request. Use for "run the bug fixer", its scheduled run, or a hunt for bugs in one part of DJ Suite.
---
# Bug fixer

One run is at most one bug fix pull request. Read `CLAUDE.md` first; its rules and agent limits apply.

## 1. Is there room?
List the open pull requests. If one has `<!-- agent: bug-fixer -->` in its description, don't start another. If its
checks fail or the PR tester found a problem, fix that on its branch when this session can push there. Otherwise end:
it is waiting for Max. This keeps Max's review pile at one.

## 2. Pick the bug
Take the first of these that has something:
1. A failing `Tests` or `Release` run on the newest commit of `main`.
2. A problem the PR tester found on `main` or in the log files.
3. The oldest open issue by `max0doerr-ship-it` that describes a bug and has no pull request.
4. A hunt in one part. The part changes from run to run:
   ```bash
   parts=(suite segue fxbox queset); echo "${parts[$(( $(date +%s) / 172800 % 4 ))]}"
   ```
   `suite` includes the updater and `installer/`. If Max named a part, use that. Look first at what changed since the last
   release, then at what would hurt during a gig: hangs, crashes, lost cues or settings, wrong track or tempo, a tab
   that never comes up, CPU use that grows.

Skip anything in a file that another open pull request changes.

## 3. Prove it
Reproduce the bug by running the code, then write a test that fails because of it. If you can't reproduce it, it is not a
bug you can fix: mention it to Max only if it could hurt a gig. A hunt that finds nothing real is a good result. Stop
after a reasonable look, and don't fill the gap with style changes or guesses.

## 4. Fix it
- Make the smallest change that fixes the cause. The new test passes now.
- Run `python installer/exe_deps.py` if any import changed, and commit what it writes.
- Don't change `VERSION` or a tool's version. The release agent does that.
- If the fix changes what happens during a live set, or there are several fair ways to do it, ask Max before building it.
- Run all four test suites once with `run_tests.sh`, then `try_app.js` if the app or a page changed.

## 5. Pull request
Title: `Fix: ` and what Max would have noticed. In the description:
- `<!-- agent: bug-fixer -->`
- What went wrong and when, the cause, and the fix, a line or two each.
- What was tested, and what wasn't.
- "Merging doesn't release anything; it goes out with the next version."

Tell Max the bug and the link in two sentences. List other real bugs you proved but didn't fix, one line each.
