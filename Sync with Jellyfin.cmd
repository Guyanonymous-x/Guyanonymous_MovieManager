@echo off
rem Bring the catalog up to date with Jellyfin. Add --full to re-read everything.
cd /d "%~dp0"
python -m gmm.sync %*
pause
