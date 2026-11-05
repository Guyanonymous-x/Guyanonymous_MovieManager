@echo off
rem Stops every running copy of the Movie Manager program.
echo Stopping Movie Manager...
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*gmm.server*' }; if ($p) { $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host ('  stopped process ' + $_.ProcessId) } } else { Write-Host '  none running' }"
pause
