@echo off
rem Save a copy of every poster while the drives are on, so posters still show when a drive is off.
cd /d "%~dp0"
python -m gmm.posters %*
pause
