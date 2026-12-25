"""What Setwing needs on a Mac that Windows does another way.

Setwing.app must never change itself: macOS may run it from a read-only place, and an update replaces
all of it. Segue and fxbox keep their settings, sets and logs next to their code, so on a Mac the
parts run from a copy in Setwing's own folder in ~/Library/Application Support (its "app" folder),
brought up to date when a newer Setwing opens. What the parts saved there is never touched.

Standard library only, and no imports from the suite: edition.py needs it before anything else.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

MAC = sys.platform == "darwin"
PACKED = MAC and bool(getattr(sys, "frozen", False))  # running as Setwing.app
STAMP = "installed.json"  # in the parts' folder: which build it came from, and the files it brought
BUILD_ID = "build.txt"  # in the packed folder, written by installer/build-mac.sh


def packed_dir() -> Path:
    """Setwing's own files inside Setwing.app (Contents/MacOS/Setwing -> Contents/Resources/setwing)."""
    return Path(sys.executable).resolve().parent.parent / "Resources" / "setwing"


def _build(packed: Path) -> str:
    try:
        return (packed / BUILD_ID).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _installed(dst: Path) -> dict:
    try:
        d = json.loads((dst / STAMP).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def bring_parts(packed: Path, dst: Path) -> int:
    """Copy the parts' code out of Setwing.app, if this build's isn't there yet. Files the parts made
    themselves stay, and so does a drum sound that was changed; code an older build had and this one
    doesn't goes. Returns how many files were written. Raises OSError when the disk doesn't let it."""
    build, was = _build(packed), _installed(dst)
    if build and was.get("build") == build:
        return 0
    files = sorted(str(f.relative_to(packed)) for f in packed.rglob("*") if f.is_file())
    n = 0
    for rel in files:
        to = dst / rel
        if "samples" in Path(rel).parts and to.exists():
            continue
        to.parent.mkdir(parents=True, exist_ok=True)
        tmp = to.with_name(to.name + ".new")
        shutil.copyfile(packed / rel, tmp)
        os.replace(tmp, to)  # never half a file
        n += 1
    for rel in set(map(str, was.get("files") or [])) - set(files):
        if ".." not in Path(rel).parts and not Path(rel).is_absolute():
            (dst / rel).unlink(missing_ok=True)
    tmp = dst / (STAMP + ".new")
    tmp.write_text(json.dumps({"build": build, "files": files}), encoding="utf-8")
    os.replace(tmp, dst / STAMP)  # last: a copy that stopped halfway is done again next time
    return n


def program_names() -> set[str]:
    """Lower-case names of the running programs ("serato dj pro"). Empty when it can't tell."""
    try:
        out = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    lines = out.decode("utf-8", "replace").splitlines()
    return {line.strip().rsplit("/", 1)[-1].lower() for line in lines if line.strip()}


def _osascript(lines: list[str], *args: str, timeout: float | None = None) -> str | None:
    """Run a few lines of AppleScript. Texts go in as arguments, never into the script."""
    cmd = ["/usr/bin/osascript"]
    for line in ["on run argv", *lines, "end run"]:
        cmd += ["-e", line]
    try:
        r = subprocess.run([*cmd, *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def tell(title: str, text: str) -> None:
    _osascript(["activate", "display alert (item 1 of argv) message (item 2 of argv) as warning"], title, text)


def ask_yes_no(title: str, text: str) -> bool:
    """A Yes/No box. No when it can't be shown: it asks before something that can cut a set."""
    out = _osascript(["activate", 'display alert (item 1 of argv) message (item 2 of argv) as warning '
                      'buttons {"No", "Yes"} default button "Yes" cancel button "No"'], title, text)
    return out is not None and "Yes" in out


def pick_folder(prompt: str) -> str:
    return _osascript(["activate", "POSIX path of (choose folder with prompt (item 1 of argv))"], prompt) or ""


_quitting = None  # kept, or macOS forgets it


def when_quitting(do) -> None:
    """Cmd+Q, Quit in the Dock and logging off end the program on the spot: nothing after the window's
    loop runs. This is the last moment before that. Closing the window with its button doesn't come here."""
    global _quitting
    try:
        from AppKit import NSApplicationWillTerminateNotification
        from Foundation import NSNotificationCenter
    except ImportError:
        return
    _quitting = NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
        NSApplicationWillTerminateNotification, None, None, lambda _note: do())


def app_folder() -> Path | None:
    """The Setwing.app this runs from."""
    app = Path(sys.executable).resolve().parent.parent.parent
    return app if PACKED and app.suffix == ".app" else None


# Puts the new Setwing.app where the old one was, once nothing runs from the old one any more. The new
# one is copied and checked next to it first, so the old one is only ever moved aside for a moment, and
# comes back if anything goes wrong. Setwing opens again either way.
UPDATE = r'''
dmg="$1"; app="$2"; setwing="$3"
say() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }
running() { kill -0 "$setwing" 2>/dev/null || /bin/ps -axo comm= | /usr/bin/grep -Fq -- "$app/Contents/"; }
for _ in $(seq 120); do running || break; sleep 0.5; done
if running; then say "Setwing is still running: nothing changed"; exec /usr/bin/open "$app"; fi
work="$(mktemp -d "$(dirname "$app")/.setwing-update.XXXXXX")" || { say "can't write next to $app"; exec /usr/bin/open -n "$app" --args --after-update; }
finish() {
  [ -d "$app" ] || /bin/mv "$work/old.app" "$app"
  /usr/bin/hdiutil detach "$work/disk" -force >/dev/null 2>&1
  [ -d "$app" ] && /bin/rm -rf "$work"
  /usr/bin/open -n "$app" --args --after-update
}
trap finish EXIT
fail() { say "not updated: $*"; exit 1; }
id() { /usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$1/Contents/Info.plist" 2>/dev/null; }
mkdir "$work/disk"
/usr/bin/hdiutil attach "$dmg" -nobrowse -readonly -noautoopen -mountpoint "$work/disk" >/dev/null || fail "can't open the download"
for new in "$work/disk"/*.app; do break; done
[ -d "$new" ] && [ -n "$(id "$new")" ] && [ "$(id "$new")" = "$(id "$app")" ] || fail "the download isn't this Setwing"
/usr/bin/ditto "$new" "$work/new.app" || fail "can't copy it"
/usr/bin/codesign --verify --deep --strict "$work/new.app" || fail "the copy isn't whole"
/bin/mv "$app" "$work/old.app" || fail "can't move the old one"
/bin/mv "$work/new.app" "$app" || fail "can't put the new one there"
say "updated"
'''


def cant_replace(app: Path | None) -> str:
    """Why Setwing.app can't be replaced where it is, or ""."""
    if app is None:
        return "This copy doesn't run as an app, so it can't update itself."
    if "/AppTranslocation/" in app.as_posix() or app.as_posix().startswith("/Volumes/"):
        return "Move Setwing to your Applications folder first, then open it from there to update."
    if not (os.access(app.parent, os.W_OK) and os.access(app, os.W_OK)):
        return f"Setwing can't write to {app.parent}, so it can't update itself there."
    return ""


def install_update(dmg: Path, app: Path, log: Path) -> None:
    """Start replacing app with the one in dmg. It waits until Setwing has closed."""
    with open(log, "ab") as out:
        subprocess.Popen(["/bin/bash", "-c", UPDATE, "setwing-update", str(dmg), str(app), str(os.getpid())], stdin=subprocess.DEVNULL,
                         stdout=out, stderr=out, cwd="/", start_new_session=True, close_fds=True)
