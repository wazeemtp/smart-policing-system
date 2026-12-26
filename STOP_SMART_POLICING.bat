@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto :not_installed
".venv\Scripts\python.exe" "run.py" --stop
echo.
pause
exit /b 0

:not_installed
echo  The application has not been installed yet - nothing to stop.
pause
exit /b 1
