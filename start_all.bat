@echo off
REM Start both the backend server and the Qt client.
setlocal

echo Starting ChatApp backend...
start "ChatApp Backend" cmd /c "cd /d %~dp0python_backend && run.bat"

echo Waiting for server to come up...
timeout /t 8 /nobreak >nul

echo Starting ChatApp client...
start "" "%~dp0cpp_frontend\build\ChatAppClient.exe"

endlocal
