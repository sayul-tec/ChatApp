@echo off
title ChatApp - Go Online
REM One click: starts the backend server AND the permanent tunnel.
cd /d "%~dp0"

echo Starting the ChatApp backend...
start "ChatApp Backend" cmd /c "%~dp0python_backend\run.bat"
timeout /t 6 /nobreak >nul

echo Starting the permanent tunnel...
start "ChatApp Tunnel" cmd /c "%~dp0start_tunnel.bat"

echo.
echo ============================================================
echo   ChatApp is going online!
echo.
echo   Two windows are now running:
echo    - "ChatApp Backend"  = the server
echo    - "ChatApp Tunnel"   = the permanent link
echo.
echo   Keep both windows open while friends are chatting.
echo   Friends connect automatically at:
echo     https://2kgu4falq6bnehly336awymn64.srv.us
echo ============================================================
timeout /t 10
