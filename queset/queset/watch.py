"""Watching folders and SoundCloud playlists for new tracks, so they get cued without anyone adding them by hand.

Only tracks that show up after a folder or playlist starts being watched count as new: when you start watching, the
tracks already there are noted and left alone. A file is reported once it has stopped growing (a download in
progress is not a track yet), and a SoundCloud track once Serato has analyzed it (QueSet needs Serato's waveform).
What has been seen is kept in %APPDATA%\\QueSet\\watch.json, so a restart doesn't report everything again.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .audio import SUPPORTED_EXTENSIONS

SETTLE_SECONDS = 5.0      # a file must be this old (and the same size as last scan) before it counts


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def audio_files(folder: str) -> list[str]:
    """Every track in a folder and its subfolders (no macOS "._" leftovers)."""
    found = []
    for dirpath, _, names in os.walk(folder):
        for n in names:
            if Path(n).suffix.lower() in SUPPORTED_EXTENSIONS and not n.startswith("._"):
                found.append(os.path.join(dirpath, n))
    return found


class WatchState:
    def __init__(self, path: Path):
        self.path = path
        self.folders: dict[str, set[str]] = {}       # watched folder -> tracks already seen there
        self.playlists: dict[str, set[str]] = {}     # watched playlist -> SoundCloud ids already seen
        self._growing: dict[str, int] = {}          # file -> size at the last scan, until it stops growing
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.folders = {k: set(v) for k, v in data.get("folders", {}).items()}
            self.playlists = {k: set(v) for k, v in data.get("playlists", {}).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"folders": {k: sorted(v) for k, v in self.folders.items()},
                                   "playlists": {k: sorted(v) for k, v in self.playlists.items()}}),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------------------------------------ folders
    def baseline_folder(self, folder: str) -> int:
        """Start watching: what is in the folder now is not new. Returns how many tracks are there."""
        files = audio_files(folder) if os.path.isdir(folder) else []
        self.folders[_norm(folder)] = {_norm(f) for f in files}
        return len(files)

    def forget(self, folders: list[str], playlists: list[str]) -> None:
        """Stop remembering folders and playlists that aren't watched any more."""
        keep_f = {_norm(f) for f in folders}
        self.folders = {k: v for k, v in self.folders.items() if k in keep_f}
        self.playlists = {k: v for k, v in self.playlists.items() if k in playlists}

    def scan_folders(self, folders: list[str], now: float | None = None) -> list[str]:
        """New, finished tracks in the watched folders (each reported once). Unplugged folders are skipped."""
        now = time.time() if now is None else now
        new = []
        for folder in folders:
            key = _norm(folder)
            if not os.path.isdir(folder):
                continue
            if key not in self.folders:          # watched before QueSet kept track: start from today
                self.baseline_folder(folder)
                continue
            seen = self.folders[key]
            for f in audio_files(folder):
                nf = _norm(f)
                if nf in seen:
                    continue
                try:
                    st = os.stat(f)
                except OSError:
                    continue
                if self._growing.get(nf) == st.st_size and now - st.st_mtime >= SETTLE_SECONDS and st.st_size > 0:
                    seen.add(nf)
                    self._growing.pop(nf, None)
                    new.append(f)
                else:
                    self._growing[nf] = st.st_size
        return new

    # ------------------------------------------------------------------------------------------------ SoundCloud
    def scan_playlists(self, watched: list[str], playlists: list[tuple[str, list[str]]],
                       analyzed: set[str]) -> list[str]:
        """SoundCloud ids new in the watched playlists that Serato has analyzed (each reported once). A track
        Serato hasn't analyzed yet stays unseen, so it is reported once Serato gets to it."""
        new = []
        by_name = dict(playlists)
        for name in watched:
            ids = by_name.get(name)
            if ids is None:
                continue
            if name not in self.playlists:
                self.playlists[name] = set(ids)
                continue
            seen = self.playlists[name]
            for i in ids:
                if i not in seen and i in analyzed:
                    seen.add(i)
                    new.append(i)
        return new


def set_autostart(on: bool) -> bool:
    """Windows: open QueSet (minimized) when you sign in. Only for the installed .exe. True if it was set."""
    from . import is_queset_exe
    if os.name != "nt" or not is_queset_exe():  # not Python, nor QueSet's code inside DJ Suite.exe
        return False
    import winreg
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                         winreg.KEY_SET_VALUE)
    try:
        if on:
            winreg.SetValueEx(key, "QueSet", 0, winreg.REG_SZ, f'"{sys.executable}" --minimized')
        else:
            try:
                winreg.DeleteValue(key, "QueSet")
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(key)
    return True
