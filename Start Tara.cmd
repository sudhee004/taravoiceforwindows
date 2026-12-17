@echo off
setlocal
cd /d "%~dp0Tara\app"
set "TMP=%~dp0.tmp"
set "TEMP=%TMP%"
if not exist "%~dp0.tara-runtime\Scripts\pythonw.exe" (
  echo Tara's local desktop runtime is missing. See Tara Guide.md.
  pause
  exit /b 1
)
start "" "%~dp0.tara-runtime\Scripts\pythonw.exe" -E -B "%~dp0Tara\app\window.py"
