---
name: release-agent
description: Prepares DJ Suite's next version as a pull request and checks the release after Max merges it. Use for "run the release agent", "make a release", or its scheduled run.
---
# Release agent

`release.yml` tests, builds and publishes by itself when `VERSION` in `djsuite.py` changes on `main`. This agent decides what
goes in the next version, prepares the pull request and checks the result. Read `CLAUDE.md` first; its rules apply. Merging
that pull request is the release, so only Max does it.

## 1. Where are we?
Compare `VERSION` on `main` with the latest GitHub release.
- **`main` is newer:** a release is running or it failed. If it's running, end. If it failed, read the log, tell Max the
  cause and what would fix it, and don't prepare another version.
- **They match:** list the commits on `main` since that release's tag. Ignore changes that don't reach the app: tests,
  `.github`, `.claude`, `CLAUDE.md`, and README text. None left: nothing to release, end.

If an open pull request already changes `VERSION`, end and tell Max that merging that one is the next release.

## 2. Is it ready?
All checks on the newest commit of `main` must be green. Name open pull requests with a "fix first" from the PR tester only if
their problem is already on `main`. If something on `main` puts a live set at risk, tell Max instead of preparing a release.

## 3. Pull request
- `VERSION` in `djsuite.py`: last number up for fixes, middle number up when Max gets something new.
- README.md: the suite's version in the "One app, one repo" table (and a tool's, if it changed), and a new entry at the top of
  **Changes**: what Max will notice, in plain words, a few lines.
- Nothing else. Run `run_tests.sh <checkout> suite`.

Title: `DJ Suite <version>: <the main thing>`. In the description:
- `<!-- agent: release-agent -->`
- "**Merging publishes <version>.**"
- What's new and what's fixed, each with its pull request.
- What hasn't been tried on a real setup (Serato, LPD8), so Max can try it before a gig.

Tell Max what's in it and the link, in two sentences.

## 4. After Max merges
Follow the pull request if this session can. When the Release run is done, check that:
- the release `v<version>` is the latest one, and not a draft;
- it holds `DJ-Suite-Setup.exe` and `DJ-Suite-windows.zip`, each within a third of the size of the previous release's;
- each file has a `sha256` digest, because the Update button checks it.

Tell Max in one line that the version is out, or what failed. Never delete, replace or re-run a release yourself.
