@echo off
rem Runs the test with the Python inside the installed DJ Suite. Installs nothing.
set "APP=%LOCALAPPDATA%\Programs\DJ Suite\DJ Suite.exe"
if not exist "%APP%" (
  echo Couldn't find DJ Suite in "%APP%".
  echo This test needs DJ Suite 0.5.0 or newer. Nothing was changed.
  pause
  exit /b 1
)
start "" "%APP%" "%~dp0loopback_test.py" %*
