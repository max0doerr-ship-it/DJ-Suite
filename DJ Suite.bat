@echo off
rem Opens the DJ Suite: Segue, fxbox and QueSet in one window.
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw djsuite.py & exit /b)
where pyw >nul 2>nul && (start "" pyw djsuite.py & exit /b)
start "" python djsuite.py
