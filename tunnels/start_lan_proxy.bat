@echo off
rem Starts the LAN proxy on 0.0.0.0:8001 -> 127.0.0.1:8000.
rem Python 3.14's pythonw.exe already has a Public inbound firewall rule.
set "PY=%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe"
if not exist "%PY%" (
  echo Python 3.14 pythonw.exe was not found at "%PY%".
  pause
  exit /b 1
)
start "" "%PY%" "%~dp0lan_proxy.py"
