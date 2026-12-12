@echo off
rem Remove the match archiver from the per-user Startup folder.
setlocal
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\LoL-Editor Match Archiver.lnk"
if exist "%LNK%" (
  del /f /q "%LNK%"
  echo Removed: "%LNK%"
) else (
  echo Not installed: "%LNK%"
)

rem Stop a running watcher (pythonw has no console, so match on its command line).
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*archive_matches.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Output ('stopped pid ' + $_.ProcessId) }"
