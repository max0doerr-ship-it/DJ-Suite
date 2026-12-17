"""Self-update: on launch, fetch the newest release from GitHub and install it over this copy.

A public repo needs no key. If the repo is private, downloads need a read-only GitHub key,
which the user pastes once in the panel's settings; it's kept in `update-key.txt`. A release is
just `Segue-Setup.cmd`; the app zip (`Segue/ai_dj/...`) is base64 after its `::PAYLOAD::` line.
Releases up to v0.8.0 carried that zip separately as `segue-app.zip`, which is still accepted.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import __version__

REPO = "max0doerr-ship-it/ai-dj"
ASSETS = ("Segue-Setup.cmd", "segue-app.zip")  # first one found wins
PAYLOAD = b"::PAYLOAD::"
APP_DIR = Path(__file__).resolve().parent.parent
KEY_FILE = APP_DIR / "update-key.txt"

# What the last check found, shown in the panel: up_to_date, updated, needs_key, offline, off,
# suite (this copy is part of DJ Suite, which updates all its tools together)
status: dict = {"state": "off", "version": __version__}


def _token() -> str:
    if os.environ.get("AI_DJ_TOKEN"):
        return os.environ["AI_DJ_TOKEN"].strip()
    try:
        return KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def save_key(key: str) -> None:
    tmp = KEY_FILE.with_name(KEY_FILE.name + ".tmp")
    tmp.write_text(key.strip(), encoding="utf-8")
    os.replace(tmp, KEY_FILE)


def _payload_version(top: Path) -> str:
    """The version inside a download, which is what actually gets installed."""
    m = re.search(r"""__version__\s*=\s*["']([^"']+)""", (top / "ai_dj" / "__init__.py").read_text(encoding="utf-8"))
    if not m:
        raise ValueError("release zip has no version")
    return m.group(1)


def _clear_old(old: Path) -> None:
    """Out of the way for this update. A file in the last old copy can be held open (by the
    virus scanner, say), and then the folder can't go and the update would fail every time:
    move it aside instead and try removing it again on a later start."""
    for left in old.parent.glob(old.name + "-*"):
        shutil.rmtree(left, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    if old.exists():
        old.rename(old.with_name(f"{old.name}-{int(time.time())}"))


class _KeyStaysOnGitHub(urllib.request.HTTPRedirectHandler):
    """A release download redirects from api.github.com to a signed storage link. The key
    must not follow it there: it's GitHub's, and storage refuses a request that has both."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            new.remove_header("Authorization")
        return new


_opener = urllib.request.build_opener(_KeyStaysOnGitHub)


def _get(url: str, accept: str) -> bytes:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "segue"})
    token = _token()
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with _opener.open(req, timeout=8) as r:
        return r.read()


def _app_zip(name: str, data: bytes) -> bytes:
    """The app zip inside a release download."""
    if name.endswith(".cmd"):
        return base64.b64decode(b"".join(data[data.rindex(PAYLOAD) + len(PAYLOAD):].split()))
    return data


def _version_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.lstrip("v").split(".") if p.isdigit())


def in_dj_suite() -> bool:
    """This copy is the one inside DJ Suite (the DJ-Suite repo's segue folder, next to djsuite.py).
    DJ Suite updates Segue together with fxbox and QueSet, so Segue mustn't install releases from
    the stand-alone Segue repo over it."""
    return (APP_DIR.parent / "djsuite.py").is_file()


def check_and_update() -> bool:
    """Returns True if a newer version was installed (the caller should restart)."""
    if in_dj_suite():
        status.update(state="suite")
        return False
    if not REPO or (APP_DIR / ".git").exists():  # never overwrite a developer checkout
        status.update(state="off")
        return False
    try:
        rel = json.loads(_get(f"https://api.github.com/repos/{REPO}/releases/latest", "application/vnd.github+json"))
    except urllib.error.HTTPError as exc:
        # GitHub also says 403 when an address asks too often without a key: that's not the key.
        limited = exc.code == 403 and (exc.headers or {}).get("X-RateLimit-Remaining") == "0"
        status.update(state="needs_key" if exc.code in (401, 403, 404) and not limited else "offline", detail=str(exc))
        print(f"Update check failed: {exc}")
        return False
    except Exception as exc:  # offline: just run what we have
        status.update(state="offline", detail=str(exc))
        print(f"Update check skipped: {exc}")
        return False
    if _version_tuple(rel["tag_name"]) <= _version_tuple(__version__):
        status.update(state="up_to_date")
        return False
    try:
        asset = next(a for n in ASSETS for a in rel["assets"] if a["name"] == n)
        data = _app_zip(asset["name"], _get(asset["url"], "application/octet-stream"))
        staging = APP_DIR.parent / f"{APP_DIR.name}.update"
        shutil.rmtree(staging, ignore_errors=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(staging)
        top = next((d for d in staging.iterdir() if (d / "ai_dj" / "app.py").exists()), None)
        if top is None:
            raise ValueError("release zip has no app")
        new_pkg = top / "ai_dj"
        got = _payload_version(top)
        if _version_tuple(got) <= _version_tuple(__version__):  # a release tagged wrong: don't loop
            shutil.rmtree(staging, ignore_errors=True)
            status.update(state="up_to_date")
            return False
        _clear_old(APP_DIR / "ai_dj.old")
        (APP_DIR / "ai_dj").rename(APP_DIR / "ai_dj.old")
        try:
            shutil.move(str(new_pkg), str(APP_DIR / "ai_dj"))
        except Exception:
            # Put this version back, or the next start would find no app at all.
            shutil.rmtree(APP_DIR / "ai_dj", ignore_errors=True)
            (APP_DIR / "ai_dj.old").rename(APP_DIR / "ai_dj")
            raise
        for extra in ("README.md", "CHANGELOG.md", "Start Segue.bat"):
            try:  # the new version is in already: a file that won't copy mustn't undo that
                if (top / extra).exists():
                    shutil.copy2(top / extra, APP_DIR / extra)
            except OSError as exc:
                print(f"Update: couldn't copy {extra}: {exc}")
        shutil.rmtree(staging, ignore_errors=True)
    except Exception as exc:
        status.update(state="failed", detail=str(exc))
        print(f"Update failed, keeping this version: {exc}")
        return False
    status.update(state="updated", version=got)
    print(f"Updated to {rel['tag_name']}")
    return True


def restart() -> None:
    if os.name == "nt":
        # Windows' execv doesn't quote arguments, so a Python under a folder with a space
        # (C:\Users\Jane Doe\...) would start the wrong thing. Start a fresh copy instead.
        import subprocess

        subprocess.Popen([sys.executable, "-m", "ai_dj", *sys.argv[1:]], cwd=str(APP_DIR),
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        sys.stdout.flush()
        os._exit(0)
    os.execv(sys.executable, [sys.executable, "-m", "ai_dj", *sys.argv[1:]])
