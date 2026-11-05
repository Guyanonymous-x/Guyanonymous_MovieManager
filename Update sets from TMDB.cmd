@echo off
rem Optional: needs a free TMDB API key in config.json. Learns every film in each TMDB collection.
cd /d "%~dp0"
python -m gmm.tmdb %*
pause
