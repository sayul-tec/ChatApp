@echo off
setlocal
cd /d %~dp0
if exist "python_backend\venv\Scripts\python.exe" (
  "python_backend\venv\Scripts\python.exe" backup_chatapp.py %*
) else (
  python backup_chatapp.py %*
)
endlocal
