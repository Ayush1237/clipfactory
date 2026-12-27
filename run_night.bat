@echo off
title ClipFactory (keep this window open)
echo ClipFactory by Sky Developers - running. Keep this window open.
cd /d "%~dp0"
set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
set PYTHONUTF8=1
rem single instance: daemon.lock is held by the running copy
:loop
if exist "data\UPDATING" (echo Update in progress, waiting... & timeout /t 15 >nul & goto loop)
".venv\Scripts\python.exe" -m clipfactory.cli daemon
if %errorlevel%==3 (echo Another ClipFactory window is already running. Closing this one. & timeout /t 8 >nul & exit /b)
echo Restarting in 20s...
timeout /t 20 >nul
goto loop
