@echo off
rem Stops the manuscript studio that listens on 127.0.0.1:8642 (only that port, nothing else).
set FOUND=
for /f "tokens=5" %%p in ('netstat -ano -p tcp ^| findstr /c:"127.0.0.1:8642 " ^| findstr LISTENING') do (
  taskkill /PID %%p /F >nul 2>&1
  set FOUND=1
)
if defined FOUND (echo Studio stopped.) else (echo Studio was not running.)
timeout /t 2 >nul
