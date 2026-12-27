@echo off
title Instagram connect (Meta system-user token)
cd /d "%~dp0"
set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo ClipFactory is not installed yet. Double-click SETUP.bat first.
  pause
  exit /b 1
)
set PYTHONUTF8=1
"%~dp0.venv\Scripts\python.exe" "%~dp0ig_connect.py"
pause
