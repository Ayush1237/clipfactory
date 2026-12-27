@echo off
setlocal EnableDelayedExpansion
title ClipFactory SETUP
cd /d "%~dp0"
set PYTHONUTF8=1
rem  SETUP.bat        = for people: asks before starting the GO wizard
rem  SETUP.bat /auto  = for AI assistants (Antigravity, Claude Code): never waits for a key press
set "AUTO="
if /i "%~1"=="/auto" set "AUTO=1"
if /i "%~1"=="--auto" set "AUTO=1"
rem tools installed by winget during this run are not on PATH yet: add their folders now (no restart needed)
set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"

echo.
echo  ==============================================================
echo    ClipFactory SETUP  -  by Sky Developers
echo    Instagram: @mashiya.1237
echo    One time, about 10-15 minutes.
echo    Keep this window open. Internet needed.
echo  ==============================================================
echo.

rem ---------- 1. Python 3.11 / 3.12 / 3.13 ----------
call :findpy
if not defined PY (
  echo [1/5] Python 3.12 not found. Installing it now...
  winget install -e --id Python.Python.3.12 --scope user --silent --accept-source-agreements --accept-package-agreements
  call :findpy
)
if not defined PY (
  echo [!] Python could not be installed automatically.
  echo     Install Python 3.12 from https://www.python.org/downloads/ - tick "Add python.exe to PATH" - then run SETUP.bat again.
  goto :fail
)
echo [1/5] Python OK  (!PY!)

rem ---------- 2. ffmpeg ----------
where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo [2/5] ffmpeg not found. Installing it now...
  winget install -e --id Gyan.FFmpeg --silent --accept-source-agreements --accept-package-agreements
)
where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo [!] ffmpeg could not be installed automatically.
  echo     Run:  winget install -e --id Gyan.FFmpeg   then run SETUP.bat again.
  goto :fail
)
echo [2/5] ffmpeg OK

rem ---------- 3. private Python environment ----------
if not exist ".venv\Scripts\python.exe" (
  echo [3/5] Creating the .venv folder...
  !PY! -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo [!] Could not create .venv. Open an issue on github.com/Ayush1237/clipfactory with a screenshot.
  goto :fail
)
echo [3/5] .venv OK

rem ---------- 4. libraries ----------
echo [4/5] Installing libraries - first time takes 5-10 minutes...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q --disable-pip-version-check
".venv\Scripts\python.exe" -m pip install -r requirements.txt -c constraints.txt -q --disable-pip-version-check
if errorlevel 1 (
  echo [!] Library install failed. Check the internet connection and run SETUP.bat again.
  goto :fail
)
".venv\Scripts\python.exe" -m pip install -e . -q --disable-pip-version-check
echo [4/5] Libraries OK

rem ---------- 5. your settings files ----------
if not exist ".env" copy ".env.example" ".env" >nul
if not exist "secrets" mkdir secrets
".venv\Scripts\python.exe" -m clipfactory.cli init-db >nul 2>&1
echo [5/5] Settings file ready (.env). The next step creates config\config.yaml.

echo.
echo  ==============================================================
echo    SETUP DONE.  Next: connecting your accounts.
echo  ==============================================================
if defined AUTO (
  echo NEXT: .venv\Scripts\python agent_setup.py status
  exit /b 0
)
echo.
choice /c YN /m "Start the GO wizard now"
if errorlevel 2 (echo Later: double-click GO.bat. & pause & exit /b 0)
".venv\Scripts\python.exe" GO.py
pause
exit /b 0

:fail
if not defined AUTO pause
exit /b 1

:findpy
set "PY="
for %%V in (3.12 3.11 3.13) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; raise SystemExit(0 if (3,11)<=sys.version_info[:2]<(3,14) else 1)" >nul 2>&1 && set "PY=python"
)
exit /b 0
