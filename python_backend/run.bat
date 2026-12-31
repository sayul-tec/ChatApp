@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
  echo Creating virtual environment...
  python -m venv venv
  if errorlevel 1 exit /b 1
)

call "venv\Scripts\activate.bat"
if errorlevel 1 exit /b 1

echo Installing requirements...
python -m pip install -r requirements.txt --quiet
if errorlevel 1 exit /b 1

REM Private values live in .env (ignored by Git) or the OS environment.
REM Never place mail, API-explorer, or application secrets in this script or command arguments.
if exist ".env" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\scripts\protect_secret.ps1" -Path "%~dp0.env" >nul
  if errorlevel 1 (
    echo ERROR: Could not restrict permissions on .env. Refusing to start.
    exit /b 1
  )
)

REM The launcher validates configuration and database schema, refuses duplicate
REM local instances, prints only sanitized errors, and binds the configured
REM host/port (safe default 127.0.0.1:8000). No LAN proxy or public tunnel is
REM started automatically; those require explicit operator configuration.
python -m app.launcher
set "RC=%ERRORLEVEL%"
endlocal & exit /b %RC%
