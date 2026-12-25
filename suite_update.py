"""Setwing's own updater: one download that updates the suite, Segue, fxbox and QueSet together.

Live safety comes first. Nothing here ever stops a tool:

* Checking is one small question to GitHub, at start and every few hours.
* Nothing is downloaded until Max presses Update in the suite's window.
* The new version is installed only while fxbox, Segue and QueSet are all closed (and Serato
  too). If any of them is running, the download waits, and installs the next time Setwing opens
  with nothing running (after a restart, say). Setwing never closes a tool to make room.

Installing runs this build's setup (Setwing-Dev-Setup.exe or Setwing-Beta-Setup.exe) from the release silently over this copy (same folder), which
then opens Setwing again. On a Mac a few lines of shell put the new Setwing.app in the old one's
place instead (mac.py), from the download for this kind of Mac. The download is checked against the size and SHA-256 that GitHub
publishes for it before it is ever run.

Standard library only, like djsuite.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

import edition
import mac

REPO = "setwingg/DJ-Suite"
API = "https://api.github.com"
# Each build only ever looks at its own setup, so a Dev build never reaches testers and a Beta never
# replaces Dev. Dev's releases are GitHub pre-releases tagged dev-v0.6.0; Beta's are the normal ones,
# v0.6.0. DJ Suite (the name before Setwing) up to 0.5.4 looks for DJ-Suite-Setup.exe in the latest normal
# release: no release
# has that name any more, so those copies stay as they are.
SETUPS = {"dev": "Setwing-Dev-Setup.exe", "beta": "Setwing-Beta-Setup.exe"}
DEV_TAG = "dev-v"
DOWNLOADS = ("Setwing-*Setup-*", "Setwing-*-mac-*", "DJ-Suite-*Setup-*")  # in the updates folder; the second from before the new name
CHECK_EVERY = 6 * 3600  # seconds between two looks for a new version
FIRST_CHECK = 20.0  # seconds after the suite opens: never slow the start down
MAX_SETUP = 1_500_000_000  # bytes; anything bigger isn't ours


def mac_setup(build: str) -> str:
    """The download for this kind of Mac: arm64 (Apple chip) or x86_64 (Intel)."""
    return f"Setwing-{build.title()}-mac-{platform.machine()}.dmg"


def plain(tag: str) -> str:
    """The version in a release's tag: "0.6.0" for v0.6.0 and dev-v0.6.0."""
    return tag.removeprefix("dev-").lstrip("vV")


def version_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", plain(v).split("-")[0]))


def newer(a: str, b: str) -> bool:
    """Is version a newer than version b?"""
    return version_tuple(a) > version_tuple(b)


class Updater:
    """What the update bar shows, and the three things it can do: check, download, install.

    state: off (a developer checkout), idle, checking, up_to_date, offline,
    available, downloading, ready (downloaded and checked), installing, failed.
    """

    def __init__(self, here: Path, version: str, app_dir: Path,
                 busy: Callable[[bool], str], api: str = API, windows: bool | None = None,
                 log: Callable[[str], None] = print, build: str = edition.EDITION,
                 mac_app: Path | None = None):
        self.build = build
        self.mac_app = mac_app  # on a Mac: the Setwing.app to replace
        self.setup = mac_setup(build) if mac_app else SETUPS[build]
        self.here = Path(here)
        self.version = version
        self.dir = Path(app_dir) / "updates"
        self.busy = busy  # busy(thorough) -> "" when nothing is running, else what is
        self.api = api.rstrip("/")
        self.windows = os.name == "nt" if windows is None else windows
        self.log = log
        self.lock = threading.Lock()
        self.state = "idle"
        self.latest = ""  # newest version on GitHub, "0.4.0"
        self.page = ""  # its release page, for "What's new"
        self.message = ""
        self.done = 0  # bytes downloaded so far
        self.size = 0
        self._asset: dict = {}
        self.checked_at = 0.0
        self.downloads_from = "https://github.com/"  # release files come from here, nowhere else
        why_off = self.off_reason()
        if why_off:
            self.state, self.message = "off", why_off
        else:
            pend = self.pending()  # downloaded last time and not installed yet
            if pend:
                self.state, self.latest = "ready", pend[0]

    # ------------------------------------------------------------ when it can't update at all

    def off_reason(self) -> str:
        if (self.here / ".git").exists():
            return "This is a developer copy (a git checkout): it never updates itself."
        if not self.windows and not self.mac_app:
            return "Updates install on Windows and Mac only."
        return ""

    def writable(self) -> bool:
        if self.mac_app:
            return not mac.cant_replace(self.mac_app)
        try:
            probe = self.here / ".djsuite-write-test"
            probe.write_bytes(b"")
            probe.unlink()
            return True
        except OSError:
            return False

    # ------------------------------------------------------------ status for the window

    def status(self) -> dict:
        d = {"state": self.state, "version": self.version, "latest": self.latest, "page": self.page,
             "message": self.message,
             "progress": int(100 * self.done / self.size) if self.size and self.state == "downloading" else 0}
        if self.state == "ready":
            d["blocked"] = self.busy(False)  # the cheap look: ports and program names
        return d

    # ------------------------------------------------------------ GitHub

    def _get(self, url: str, accept: str = "application/vnd.github+json", timeout: float = 10):
        req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "dj-suite"})
        return urllib.request.urlopen(req, timeout=timeout)

    def _newest(self) -> dict:
        """This build's newest release on GitHub ({} when it has none yet)."""
        if self.build != "dev":
            with self._get(f"{self.api}/repos/{REPO}/releases/latest") as r:  # never a pre-release
                return json.loads(r.read(2_000_000))
        with self._get(f"{self.api}/repos/{REPO}/releases?per_page=30") as r:
            rels = json.loads(r.read(5_000_000))
        mine = [x for x in rels if str(x.get("tag_name") or "").startswith(DEV_TAG) and not x.get("draft")]
        return max(mine, key=lambda x: version_tuple(x["tag_name"]), default={})

    def check(self) -> dict:
        """Ask GitHub for the newest release. Never downloads anything."""
        if self.state in ("off", "downloading", "installing"):
            return self.status()
        if self.state == "ready" and self.latest and newer(self.latest, self.version):
            return self.status()  # already downloaded: nothing newer to say
        prev = self.state
        self.state = "checking"
        try:
            rel = self._newest()
            tag = str(rel.get("tag_name") or "")
            asset = next((a for a in rel.get("assets") or [] if a.get("name") == self.setup), None)
            self.checked_at = time.time()
            if not tag or not newer(tag, self.version) or not asset:
                self.state, self.message = "up_to_date", ""
                self.latest = plain(tag)
                return self.status()
            self.latest, self.page, self._asset = plain(tag), str(rel.get("html_url") or ""), asset
            self.size = int(asset.get("size") or 0)
            if self.ready_file():
                self.state, self.message = "ready", ""
            else:
                self.state, self.message = "available", ""
            self.log(f"update: {self.latest} is out (this is {self.version})")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            # Offline, or GitHub busy: keep what we knew, and say nothing loud about it
            self.state = prev if prev in ("available", "ready") else "offline"
            self.message = ""
            self.log(f"update check: {exc}")
        return self.status()

    # ------------------------------------------------------------ download

    def _file(self, version: str | None = None) -> Path:
        name = Path(self.setup)
        return self.dir / f"{name.stem}-{version or self.latest}{name.suffix}"

    def _downloads(self) -> list[Path]:
        return [f for pattern in DOWNLOADS for f in self.dir.glob(pattern)]

    def _expected_sha(self) -> str:
        d = str(self._asset.get("digest") or "")
        return d.split(":", 1)[1].lower() if d.lower().startswith("sha256:") else ""

    def ready_file(self) -> Path | None:
        """The downloaded setup for the newest version, if it's all there and checks out."""
        pend = self.pending()
        if pend and pend[0] == self.latest:
            return pend[1]
        return None

    def download(self) -> dict:
        """Max pressed Update: fetch the setup in the background."""
        with self.lock:
            if self.state not in ("available", "failed") or not self._asset:
                return self.status()
            self.state, self.message, self.done = "downloading", "", 0
        threading.Thread(target=self._download, daemon=True, name="update-download").start()
        return self.status()

    def _download(self) -> None:
        target = self._file()
        part = target.with_name(target.name + ".part")
        try:
            if not 0 < self.size <= MAX_SETUP:
                raise ValueError(f"unexpected size {self.size}")
            url = str(self._asset.get("browser_download_url") or "")
            if not url.startswith(self.downloads_from):
                raise ValueError("the download isn't on github.com")
            self.dir.mkdir(parents=True, exist_ok=True)
            for old in self._downloads():  # older downloads and broken halves
                try:
                    old.unlink()
                except OSError:
                    pass
            h = hashlib.sha256()
            with self._get(url, "application/octet-stream", timeout=30) as r, open(part, "wb") as f:
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    self.done += len(chunk)
                    if self.done > self.size:
                        raise ValueError("the download is bigger than GitHub said")
                    h.update(chunk)
                    f.write(chunk)
                    time.sleep(0.002)  # gentle on the connection and the disk
            if self.done != self.size:
                raise ValueError(f"the download stopped early ({self.done} of {self.size} bytes)")
            want = self._expected_sha()
            if want and h.hexdigest() != want:
                raise ValueError("the download doesn't match GitHub's checksum")
            os.replace(part, target)
            self._save_pending(target, h.hexdigest())
            self.state, self.message = "ready", ""
            self.log(f"update: downloaded {self.latest} ({self.done} bytes)")
        except Exception as exc:
            try:
                part.unlink()
            except OSError:
                pass
            self.state, self.message = "failed", f"Couldn't download the update: {exc}"
            self.log(f"update download: {exc}")

    def _save_pending(self, file: Path, sha: str) -> None:
        tmp = self.dir / "pending.json.tmp"
        tmp.write_text(json.dumps({"version": self.latest, "file": file.name, "sha256": sha}), encoding="utf-8")
        os.replace(tmp, self.dir / "pending.json")

    def pending(self) -> tuple[str, Path] | None:
        """A downloaded, still-intact setup newer than this copy: (version, file)."""
        try:
            d = json.loads((self.dir / "pending.json").read_text(encoding="utf-8"))
            ver, f = str(d["version"]), self.dir / Path(str(d["file"])).name
            if not newer(ver, self.version):
                self.clear()  # installed already (or older): tidy up
                return None
            h = hashlib.sha256()
            with open(f, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != str(d.get("sha256", "")).lower():
                self.clear()
                return None
            return ver, f
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def clear(self) -> None:
        for f in self._downloads() + [self.dir / "pending.json"]:
            try:
                f.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------ install

    def install(self, pythonw: str, thorough: bool = True) -> dict:
        """Run the downloaded setup over this copy, if nothing is running. The caller then
        closes the suite (only the suite: no tool is running, or this refuses)."""
        with self.lock:
            if self.state == "off":
                return {"ok": False, "message": self.message}
            pend = self.pending()
            if not pend:
                return {"ok": False, "message": "There's no downloaded update to install."}
            reason = self.busy(thorough)
            if reason:
                return {"ok": False, "message": f"{reason} Setwing never closes your tools: it updates once "
                                                "they're closed, or the next time you open it with nothing running."}
            if self.mac_app and (why := mac.cant_replace(self.mac_app)):
                return {"ok": False, "message": why}
            if not self.writable():
                return {"ok": False, "message": f"Setwing can't write to its folder ({self.here}), so it "
                                                f"can't update itself here. Run {self.setup} from the release page."}
            ver, exe = pend
            cmd = [str(exe), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCLOSEAPPLICATIONS",
                   f"/DIR={self.here}", f"/PYTHONW={pythonw}", "/RELAUNCH=1",
                   f"/LOG={self.dir / 'install.log'}"]
            try:
                if self.mac_app:
                    mac.install_update(exe, self.mac_app, self.dir / "install.log")
                    return self._installing(ver)
                kw: dict = dict(cwd=str(self.dir), close_fds=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if os.name == "nt":
                    kw["creationflags"] = 0x8 | 0x200  # detached, own group: it outlives the suite
                subprocess.Popen(cmd, **kw)
            except OSError as exc:
                return {"ok": False, "message": f"Couldn't start the update: {exc}"}
            return self._installing(ver)

    def _installing(self, ver: str) -> dict:
        self.state, self.message = "installing", ""
        self.log(f"update: installing {ver} into {self.mac_app or self.here}")
        return {"ok": True, "message": f"Installing Setwing {ver}. It opens again by itself in a minute."}

    # ------------------------------------------------------------ in the background

    def run_forever(self, stop: threading.Event) -> None:
        if self.state == "off":
            return
        if stop.wait(FIRST_CHECK):
            return
        while True:
            try:
                self.check()
            except Exception as exc:  # never let the update thread take anything down
                self.log(f"update check: {exc}")
            if stop.wait(CHECK_EVERY):
                return
