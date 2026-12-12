@echo off
rem Install the always-on match archiver into the per-user Startup folder.
rem Runs at every logon, no admin rights and no Task Scheduler needed (schtasks
rem /SC ONLOGON is blocked on this machine: "Access is denied").
setlocal
set "DIR=%~dp0.."
set "PYW=%DIR%\.venv\Scripts\pythonw.exe"
set "SCRIPT=%DIR%\scripts\archive_matches.py"
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\LoL-Editor Match Archiver.lnk"

if not exist "%PYW%" (
  echo Missing "%PYW%" - create the venv first.
  exit /b 1
)
if not exist "%SCRIPT%" (
  echo Missing "%SCRIPT%"
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); $s.TargetPath = $env:PYW; $s.Arguments = $env:SCRIPT + ' --watch --interval 120 --quiet'; $s.WorkingDirectory = $env:DIR; $s.WindowStyle = 7; $s.Description = 'LoL-Editor match archiver (always on)'; $s.Save()"
if errorlevel 1 (
  echo Failed to create the Startup shortcut.
  exit /b 1
)

echo Installed: "%LNK%"
echo It starts automatically at logon. Starting it now...
start "" "%PYW%" "%SCRIPT%" --watch --interval 120 --quiet
echo Log: %DIR%\.cache\logs\archive.log
