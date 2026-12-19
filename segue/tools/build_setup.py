"""Builds the Windows downloads into dist/:

- Segue-Setup.cmd: one file that unpacks the app to %LOCALAPPDATA%\\Segue, installs Python if
  needed, adds a desktop shortcut and starts the panel.
  It's the only file a release carries: the built-in updater reads the app out of it too.

Run: python3 tools/build_setup.py"""

import base64
import io
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "Segue"

HEADER = r'''@echo off
setlocal
title Segue setup
echo.
echo  Setting up Segue...
set "SELF=%~f0"
set "DEST=%LOCALAPPDATA%"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop'; $log = Join-Path $env:DEST 'Segue-setup.log';" ^
  "try {" ^
  "$t = [IO.File]::ReadAllText($env:SELF);" ^
  "$i = $t.LastIndexOf('::' + 'PAYLOAD::'); if ($i -lt 0) { throw 'The setup file is incomplete. Please download it again.' };" ^
  "$b = [Convert]::FromBase64String((($t.Substring($i + 11)) -replace '\s', ''));" ^
  "$z = Join-Path $env:TEMP 'segue.zip'; [IO.File]::WriteAllBytes($z, $b);" ^
  "Expand-Archive -Path $z -DestinationPath $env:DEST -Force; Remove-Item $z;" ^
  "try { $d = [Environment]::GetFolderPath('Desktop');" ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Segue.lnk'));" ^
  "$s.TargetPath = Join-Path $env:DEST 'Segue\Start Segue.bat'; $s.WorkingDirectory = Join-Path $env:DEST 'Segue';" ^
  "$s.WindowStyle = 7; $s.IconLocation = Join-Path $env:DEST 'Segue\ai_dj\icon.ico'; $s.Save();" ^
  "$old = Join-Path $d 'AI DJ.lnk'; if (Test-Path $old) { Remove-Item $old }" ^
  "} catch { Write-Host (' No desktop shortcut made: ' + $_.Exception.Message) };" ^
  "} catch {" ^
  "$m = $_.Exception.Message; Write-Host ''; Write-Host (' Problem: ' + $m);" ^
  "Set-Content -Path $log -Value ((Get-Date).ToString() + ' ' + $m + [Environment]::NewLine + ($_ | Out-String)) -ErrorAction SilentlyContinue;" ^
  "exit 1 };" ^
  "exit 0"
if errorlevel 1 (
    echo.
    echo  Sorry, Segue couldn't be set up. Please send Claude a photo of this window,
    echo  or the file Segue-setup.log from %LOCALAPPDATA%
    pause
    exit /b 1
)
call "%LOCALAPPDATA%\Segue\Start Segue.bat"
exit /b %errorlevel%
'''


def app_zip(top: str) -> bytes:
    """The app as a zip whose top folder is `top`."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(ROOT / "README.md", f"{top}/README.md")
        z.write(ROOT / "CHANGELOG.md", f"{top}/CHANGELOG.md")
        z.write(ROOT / "CHANGELOG.md", f"{top}/ai_dj/CHANGELOG.md")
        z.write(ROOT / "ai_dj" / "launcher.bat", f"{top}/Start {NAME}.bat")
        for f in sorted((ROOT / "ai_dj").glob("*.*")):
            if f.suffix == ".pyc" or f.name.startswith("."):
                continue
            z.write(f, f"{top}/ai_dj/{f.name}")
    return buf.getvalue()


def build() -> Path:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    payload_zip = app_zip(NAME)
    b64 = base64.b64encode(payload_zip).decode()
    payload = "\n".join(b64[i : i + 76] for i in range(0, len(b64), 76))
    out = dist / f"{NAME}-Setup.cmd"
    text = HEADER + "::PAYLOAD::\n" + payload + "\n"
    out.write_bytes(text.replace("\n", "\r\n").encode("ascii"))
    return out


if __name__ == "__main__":
    print(build())
