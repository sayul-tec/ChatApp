@echo off
rem Starts the reconnecting srv.us permanent tunnel loop in the background.
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0srvus.ps1"
