"""Self-update from GitHub Releases (Windows .exe build only).

The repo is private, so this needs a GitHub token (fine-grained, read-only access to the repo's contents), which
the user pastes into Updates… and which is kept in %APPDATA%\\QueSet\\github_token.txt, never in the build.

On launch the app checks the repo's latest release in the background. A newer build is downloaded and unpacked to
%LOCALAPPDATA%\\QueSet\\update. When the app closes, a small script waits for it to exit, copies the new files over
the install folder and cleans up, so the next launch runs the new version.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = "max0doerr-ship-it/queset"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "QueSet-windows.zip"

try:
    from ._build import BUILD  # written by the release workflow
except ImportError:
    BUILD = 0


def in_dj_suite(exe_dir: Path | None = None) -> bool:
    """This QueSet.exe sits inside DJ Suite (DJ Suite/queset/dist/QueSet/QueSet.exe, next to
    djsuite.py a few folders up). DJ Suite updates QueSet together with Segue and fxbox, so this
    copy must never install builds from the stand-alone QueSet repo."""
    here = (exe_dir or install_dir()).resolve()
    return any((p / "djsuite.py").is_file() for p in [here, *list(here.parents)[:4]])


def is_installed_build() -> bool:
    return bool(getattr(sys, "frozen", False)) and os.name == "nt" and not in_dj_suite()


def install_dir() -> Path:
    return Path(sys.executable).resolve().parent


def _stage_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "QueSet" / "update"
    return base


def token_file() -> Path:
    base = os.environ.get("APPDATA")
    folder = Path(base) / "QueSet" if base else Path.home() / ".queset"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "github_token.txt"


def get_token() -> str:
    try:
        return token_file().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def set_token(token: str) -> None:
    token_file().write_text(token.strip(), encoding="utf-8")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _get(url: str, accept: str = "application/vnd.github+json"):
    """GET with the user's token. Redirects (asset downloads go to a signed storage URL) are followed without it."""
    headers = {"Accept": accept, "User-Agent": "QueSet-updater", "X-GitHub-Api-Version": "2022-11-28"}
    token = get_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        return opener.open(urllib.request.Request(url, headers=headers), timeout=30)
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
            plain = urllib.request.Request(exc.headers["Location"], headers={"User-Agent": "QueSet-updater"})
            return urllib.request.urlopen(plain, timeout=60)
        raise


def latest_release() -> tuple[int, str] | None:
    """(build number, zip download URL) of the newest release, or None."""
    with _get(API) as r:
        rel = json.load(r)
    tag = rel.get("tag_name", "")
    if not tag.startswith("build-"):
        return None
    asset = next((a for a in rel.get("assets", []) if a.get("name") == ASSET), None)
    if asset is None:
        return None
    # the API URL works for private repos (with the token); browser_download_url doesn't
    return int(tag.split("-", 1)[1]), asset["url"]


def log(msg: str) -> None:
    try:
        path = _stage_dir().parent / "update.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _ready_build(stage: Path) -> int:
    builds = [int(p.name.split("-", 1)[1]) for p in stage.glob("ready-*") if p.name.split("-", 1)[1].isdigit()]
    return max(builds, default=0)


def check_and_download(progress=None) -> int | None:
    """Downloads and unpacks a newer build if there is one. Returns its build number, or None.

    `progress(text)` is called with status updates for the window.
    """
    say = progress or (lambda text: None)
    if not is_installed_build():
        return None
    if not get_token():
        say("Updates off: add a GitHub token under Updates.")
        return None
    say("Checking for updates…")
    found = latest_release()
    if not found or found[0] <= BUILD:
        say(f"Up to date (build {BUILD}).")
        log(f"check: running {BUILD}, latest {found[0] if found else '?'}")
        return None
    build, url = found
    stage = _stage_dir()
    if _ready_build(stage) == build:
        say(f"Build {build} is ready. It installs when you close QueSet.")
        return build
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True, exist_ok=True)
    zpath = stage / ASSET
    log(f"download: build {build}")
    with _get(url, "application/octet-stream") as r, open(zpath, "wb") as out:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                say(f"Downloading build {build}… {done * 100 // total}%")
    say(f"Unpacking build {build}…")
    with zipfile.ZipFile(zpath) as z:
        z.extractall(stage / "files")
    zpath.unlink()
    if not (stage / "files" / "QueSet" / "QueSet.exe").exists():
        shutil.rmtree(stage, ignore_errors=True)
        log("download: zip had no QueSet.exe")
        say("The update download was incomplete. It will retry next time.")
        return None
    (stage / f"ready-{build}").mkdir()
    log(f"download: build {build} ready")
    say(f"Build {build} downloaded. It installs when you close QueSet.")
    return build


def pending_update() -> Path | None:
    """The unpacked newer build waiting to be installed, if any."""
    stage = _stage_dir()
    if not is_installed_build() or not stage.exists():
        return None
    ready = _ready_build(stage)
    files = stage / "files" / "QueSet"
    if ready <= BUILD:
        if ready:   # already installed (or older): clean up
            shutil.rmtree(stage, ignore_errors=True)
        return None
    return files if (files / "QueSet.exe").exists() else None


def apply_on_exit(relaunch: bool = False) -> bool:
    """Starts the script that copies the downloaded build over this one once this process has exited.

    With `relaunch`, it starts the new QueSet when it's done."""
    files = pending_update()
    if files is None:
        return False
    stage = _stage_dir()
    logfile = stage.parent / "update.log"
    script = stage.parent / "install-update.ps1"

    def q(path) -> str:      # PowerShell single-quoted string
        return "'" + str(path).replace("'", "''") + "'"

    script.write_text(
        f"$log = {q(logfile)}\r\n"
        "function Log($m) { Add-Content -LiteralPath $log -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss ') + $m) }\r\n"
        f"Wait-Process -Id {os.getpid()} -Timeout 90 -ErrorAction SilentlyContinue\r\n"
        "Start-Sleep -Seconds 1\r\n"
        f"& robocopy.exe {q(files)} {q(install_dir())} /E /IS /IT /R:10 /W:1 /NFL /NDL /NJH /NP | Out-Null\r\n"
        "if ($LASTEXITCODE -ge 8) { Log \"install: robocopy failed ($LASTEXITCODE), will retry next close\"; exit 1 }\r\n"
        "Log 'install: done'\r\n"
        # Windows caches an exe's icon by path: refresh it so the new icon shows
        "Start-Process -FilePath \"$env:SystemRoot\\System32\\ie4uinit.exe\" -ArgumentList '-show' "
        "-WindowStyle Hidden -ErrorAction SilentlyContinue\r\n"
        f"Remove-Item -LiteralPath {q(stage)} -Recurse -Force -ErrorAction SilentlyContinue\r\n"
        + (f"Start-Process -FilePath {q(install_dir() / Path(sys.executable).name)}\r\n" if relaunch else ""),
        encoding="utf-8-sig",
    )
    log(f"install: scheduled {files} -> {install_dir()} (pid {os.getpid()})")
    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-WindowStyle", "Hidden", "-File", str(script)]
    no_window, new_group, breakaway = 0x08000000, 0x00000200, 0x01000000
    kwargs = dict(close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                  cwd=str(stage.parent))
    try:
        # leave any job object the app runs in, so closing the app doesn't take the installer with it
        subprocess.Popen(cmd, creationflags=no_window | new_group | breakaway, **kwargs)
    except OSError:
        subprocess.Popen(cmd, creationflags=no_window | new_group, **kwargs)
    return True
