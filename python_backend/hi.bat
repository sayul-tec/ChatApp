@echo off
:loop
echo Starting Python script...
python watch_registrations.py
echo Script stopped or crashed. Restarting in 3 seconds...
timeout /t 3 /nobreak >nul
goto loop
