---
name: release-agent
description: Prepares DJ Suite's next version as a pull request and checks the release after Max merges it. Use for "run the release agent", or "make the release".
---
# Release agent

`release.yml` tests, builds and publishes DJ Suite Dev by itself when `VERSION` in `djsuite.py` changes on `main`. Testers
get it later: `release-beta.yml` builds DJ Suite Beta from a Dev release, and only Max starts it, after trying Dev. The `update-ready`
agent judges whether an update should go out. This one prepares the pull request and checks the result. Read `CLAUDE.md` first; its rules apply. Merging
that pull request is the release, so only Max does it.

## 1. Where are we?
Compare `VERSION` on `main` with the newest `dev-v…` release on GitHub (or `v0.5.4`, from before Dev and Beta).
- **`main` is newer:** a release is running or it failed. If it's running, end. If it failed, read the log, tell Max the
  cause and what would fix it, and don't prepare another version.
- **They match:** go on.

If an open pull request already changes `VERSION`, end and tell Max that merging that one is the next release.

## 2. Is it ready?
Use the `update-ready` answer for the newest commit of `main`; if there is none, follow
`.claude/skills/update-ready/SKILL.md` now. On a no, tell Max why and end, unless Max already heard that no and still
wants the release.

## 3. Pull request
- `VERSION` in `djsuite.py`: last number up for fixes, middle number up when Max gets something new.
- README.md: the suite's version in the "One app, one repo" table (and a tool's, if it changed), and a new entry at the top of
  **Changes**: what Max will notice, in plain words, a few lines.
- Nothing else. Run `run_tests.sh <checkout> suite`.

Title: `DJ Suite <version>: <the main thing>`. In the description:
- `<!-- agent: release-agent -->`
- "**Merging publishes DJ Suite Dev <version>. Testers get nothing yet.**"
- What's new and what's fixed, each with its pull request.
- What hasn't been tried on a real setup (Serato, LPD8), so Max can try it before a gig.

Tell Max what's in it and the link, in two sentences.

## 4. After Max merges
Follow the pull request if this session can. When the Release run is done, check that:
- the release `dev-v<version>` is there, is a pre-release and not a draft, and the latest release is still the Beta;
- it holds `DJ-Suite-Dev-Setup.exe` and `DJ-Suite-Dev-windows.zip`, each within a third of the size of the previous release's;
- each file has a `sha256` digest, because the Update button checks it.

Tell Max in one line that DJ Suite Dev has the version, or what failed. When Max has tried it and wants testers to get it,
link the Release Beta workflow and name the version to type in. Afterwards check `v<version>` the same way (Beta file
names, latest release, not a pre-release). Never delete, replace or re-run a release yourself.
