@echo off
title ClipFactory UPDATE
cd /d "%~dp0"
set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
echo Getting the newest ClipFactory version...
echo (Your .env, secrets, config\config.yaml and data are never touched.)
echo.
where git >nul 2>&1
if errorlevel 1 (echo [!] Git is not installed. Install it: winget install -e --id Git.Git  & pause & exit /b 1)
git pull --ff-only
if errorlevel 1 (echo [!] Update failed. If you edited code files, ask your AI assistant to fix the git conflict. & pause & exit /b 1)
".venv\Scripts\python.exe" -m pip install -r requirements.txt -c constraints.txt -q
".venv\Scripts\python.exe" -m pip install -e . -q
echo.
echo [OK] Updated. Close the "ClipFactory (keep this window open)" window and start run_night.bat again.
pause
