@echo off
rem QueSet launcher: sets up its own Python environment the first time, then starts the app.
setlocal
set "VENV=%LOCALAPPDATA%\QueSet\venv"
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")

if not exist "%VENV%\Scripts\pythonw.exe" (
    echo First run: setting up QueSet. This takes a minute or two...
    %PY% -m venv "%VENV%"
    if errorlevel 1 (
        echo.
        echo Python was not found. Install Python 3.11 or newer from https://www.python.org/downloads/
        echo and tick "Add python.exe to PATH" in the installer, then run this file again.
        pause
        exit /b 1
    )
    "%VENV%\Scripts\python.exe" -m pip install --upgrade pip
    "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Installing the libraries failed. Check your internet connection and try again.
        rmdir /s /q "%VENV%"
        pause
        exit /b 1
    )
)
start "" "%VENV%\Scripts\pythonw.exe" main.py %*
