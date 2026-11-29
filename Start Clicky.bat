@echo off
rem Launches Clicky silently (no console window) with Administrator rights,
rem which the global Ctrl hotkey needs. Windows will show a UAC prompt.
cd /d "%~dp0"
powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath 'pythonw.exe' -ArgumentList '\"%~dp0main.py\"' -WorkingDirectory '%~dp0.' -Verb RunAs"
