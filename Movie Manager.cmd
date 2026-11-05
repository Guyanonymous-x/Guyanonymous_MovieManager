@echo off
rem Start Guyanonymous Movie Manager and open it in your browser.
cd /d "%~dp0"
title Guyanonymous Movie Manager
if not exist "config.json" (
  echo config.json is missing. Copy config.example.json to config.json and fill it in.
  pause
  exit /b 1
)
if not exist "data\catalog.db" (
  echo First run: reading your library from Jellyfin. This can take several minutes.
  python -m gmm.sync
)
start "" /min cmd /c "timeout /t 2 /nobreak >nul & start http://localhost:8765"
python -m gmm.server
pause
