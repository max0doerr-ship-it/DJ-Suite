"""Moves installs from before the rename ("AI DJ") over to "Segue".

Installs of v0.1.0 and v0.2.0 live in %LOCALAPPDATA%\\AI DJ with an "AI DJ" desktop shortcut.
When one of them updates itself to this version, this copies the app (and the update key)
to %LOCALAPPDATA%\\Segue, swaps the desktop shortcut for a Segue one, starts the Segue copy
and lets the old one exit. The Segue copy deletes the old folder on its next start.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "Segue"
OLD_NAME = "AI DJ"
APP_DIR = Path(__file__).resolve().parent.parent
_SKIP = shutil.ignore_patterns("ai_dj.old", "*.update", "*.log", "__pycache__", "Start AI DJ.bat")


def _shortcut_script(app: Path) -> str:
    def ps(s: str) -> str:
        return "'" + str(s).replace("'", "''") + "'"

    return (
        "$d = [Environment]::GetFolderPath('Desktop');"
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d {ps(NAME + '.lnk')}));"
        f"$s.TargetPath = {ps(app / ('Start ' + NAME + '.bat'))};"
        f"$s.WorkingDirectory = {ps(app)};"
        f"$s.IconLocation = {ps(app / 'ai_dj' / 'icon.ico')};"
        "$s.WindowStyle = 7; $s.Save();"
        f"Remove-Item (Join-Path $d {ps(OLD_NAME + '.lnk')}) -ErrorAction SilentlyContinue"
    )


def move_old_install(app_dir: Path = APP_DIR, run=subprocess.run, popen=subprocess.Popen) -> bool:
    """True if this copy was the old install and the Segue copy has been started instead."""
    if app_dir.name != OLD_NAME or (app_dir / ".git").exists():
        return False
    dest = app_dir.parent / NAME
    shutil.copytree(app_dir, dest, ignore=_SKIP, dirs_exist_ok=True)
    launcher = dest / f"Start {NAME}.bat"
    if not launcher.exists():
        shutil.copy2(dest / "ai_dj" / "launcher.bat", launcher)
    if platform.system() == "Windows":
        run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _shortcut_script(dest)],
            check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
        popen([str(pyw), "-m", "ai_dj"], cwd=dest,
              creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    else:
        popen([sys.executable, "-m", "ai_dj"], cwd=dest)
    print(f"Moved to {dest}")
    return True


def remove_old_install(app_dir: Path = APP_DIR) -> None:
    """Run from the Segue copy: delete the leftover pre-rename folder, if any."""
    old = app_dir.parent / OLD_NAME
    if app_dir.name == NAME and not (app_dir / ".git").exists() and (old / "ai_dj").is_dir():
        shutil.rmtree(old, ignore_errors=True)
