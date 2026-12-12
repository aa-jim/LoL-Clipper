@echo off
rem Always-on match archiver. Launched by the "LoL-Editor Match Archiver"
rem scheduled task at logon; also safe to double-click.
rem Logs to .cache\logs\archive.log (no console window under pythonw).
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\pythonw.exe" (
  echo Missing .venv\Scripts\pythonw.exe - create the venv first.
  exit /b 1
)
".venv\Scripts\pythonw.exe" "scripts\archive_matches.py" --watch --interval 120 --quiet
