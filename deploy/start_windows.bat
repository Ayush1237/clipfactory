@echo off
REM Windows laptop: double-click to run. To auto-start at login, add a shortcut to this file in
REM   shell:startup   (Win+R, type shell:startup, Enter)
REM Keeps the PC awake while plugged in:
powercfg /change standby-timeout-ac 0
cd /d %~dp0..
call .venv\Scripts\activate
:loop
clipfactory daemon
echo Daemon stopped, restarting in 20s...
timeout /t 20
goto loop
