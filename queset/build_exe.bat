@echo off
rem Builds a standalone QueSet.exe (no Python needed to run it) in dist\QueSet\
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
%PY% -m venv .build-venv || goto :fail
".build-venv\Scripts\python.exe" -m pip install --upgrade pip
".build-venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller || goto :fail
".build-venv\Scripts\pyinstaller.exe" --noconfirm --clean --windowed --name QueSet --icon assets\icon.ico --add-data "assets;assets" ^
    --collect-submodules av --collect-binaries av --collect-all tkinterdnd2 main.py || goto :fail
echo.
echo Done: dist\QueSet\QueSet.exe  (copy the whole dist\QueSet folder wherever you like)
pause
exit /b 0
:fail
echo Build failed.
pause
exit /b 1
