@echo off
rem Manuscript studio for every paper folder next to this file: http://127.0.0.1:8642/
rem The server restarts itself when studio\studio.py changes (exit code 3).
title Manuscript Studio
cd /d "%~dp0"
rem Stop an earlier studio still listening on 127.0.0.1:8642 (only that port, nothing else).
for /f "tokens=5" %%p in ('netstat -ano -p tcp ^| findstr /c:"127.0.0.1:8642 " ^| findstr LISTENING') do (
  echo Stopping the earlier studio server, PID %%p
  taskkill /PID %%p /F >nul 2>&1
)
set STUDIO_SUPERVISED=1
:loop
python studio\studio.py %*
if %ERRORLEVEL%==3 goto loop
echo.
echo Studio stopped (exit code %ERRORLEVEL%).
if not defined STUDIO_HIDDEN pause
