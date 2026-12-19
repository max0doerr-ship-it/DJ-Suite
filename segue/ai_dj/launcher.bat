@echo off
setlocal EnableDelayedExpansion
title Segue
rem Starts Segue. Lives next to the ai_dj folder as "Start Segue.bat".
cd /d "%~dp0"

rem ---- 1. Find Python 3.10 or newer, or install it -------------------------------
call :findpython
if not defined PYEXE (
    echo.
    echo  Python isn't installed yet. Installing it now ^(one time only, about 2 minutes^)...
    echo.
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
    call :findpython
)
if not defined PYEXE (
    echo  Downloading Python from python.org instead...
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
      "$f = Join-Path $env:TEMP 'python-3.12-setup.exe';" ^
      "Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.7/python-3.12.7-amd64.exe' -OutFile $f;" ^
      "Start-Process $f -ArgumentList '/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1' -Wait"
    call :findpython
)
if not defined PYEXE (
    echo.
    echo  Sorry, Python couldn't be installed automatically.
    echo  Install it from https://www.python.org/downloads/ then double-click this file again.
    echo.
    pause
    exit /b 1
)

rem ---- 2. The floating-window add-on (first run only) ----------------------------
"%PYEXE%" -c "import webview" 2>nul
if errorlevel 1 (
    echo  Setting up the floating window ^(first run only^)...
    "%PYEXE%" -m pip install --user --quiet --disable-pip-version-check pywebview
)

rem ---- 3. Start the panel without a console window --------------------------------
set "PYW=%PYEXE:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PYEXE%"
rem Desktop and Start menu shortcuts that open Segue directly, with its icon, ready to pin.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ai_dj\shortcuts.ps1" -Python "%PYW%" -App "%~dp0." >nul 2>&1
start "" "%PYW%" -m ai_dj
exit /b 0

:findpython
set "PYEXE="
for %%C in (py python) do (
    if not defined PYEXE (
        for /f "delims=" %%P in ('%%C -c "import sys; print(sys.executable if sys.version_info >= (3, 10) else str())" 2^>nul') do set "PYEXE=%%P"
    )
)
if not defined PYEXE (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
        if exist "%%D\python.exe" set "PYEXE=%%D\python.exe"
    )
)
rem The Microsoft Store "python" stub prints nothing useful; only accept a real file.
if defined PYEXE if not exist "!PYEXE!" set "PYEXE="
exit /b 0
