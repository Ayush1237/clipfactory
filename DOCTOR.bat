@echo off
title ClipFactory doctor
cd /d "%~dp0"
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m clipfactory.cli doctor --fix
pause
