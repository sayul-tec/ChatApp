@echo off
title ChatApp Tunnel - permanent link
REM Keeps the PERMANENT tunnel open (stable address, no account needed).
REM Your friends' app connects to the fixed address:
REM   https://2kgu4falq6bnehly336awymn64.srv.us
REM Keep this window open while you want friends to be able to connect.
if exist "%~dp0send_to_friends\ChatAppClient" (
  > "%~dp0send_to_friends\ChatAppClient\server.txt" (
    echo https://2kgu4falq6bnehly336awymn64.srv.us
  )
)
:CYCLE
echo Starting permanent tunnel...
echo Your permanent link: https://2kgu4falq6bnehly336awymn64.srv.us
echo.
ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -o ServerAliveCountMax=3 srv.us -R 1:127.0.0.1:8000
echo.
echo Tunnel dropped - reconnecting in 5 seconds... (keep this window open)
timeout /t 5 /nobreak >nul
goto CYCLE
