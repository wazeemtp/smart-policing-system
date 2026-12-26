@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title SMART POLICING SYSTEM

if not exist ".venv\Scripts\python.exe" goto :install
fc /b "requirements.txt" ".venv\requirements.installed" >nul 2>&1
if errorlevel 1 goto :install
goto :run

:install
echo  First start or updated requirements: installing dependencies ...
call "%~dp0INSTALL_DEPENDENCIES.bat" /auto
if errorlevel 1 goto :failed

:run
rem run.py opens the browser, avoids duplicate servers and picks a free port if 8000 is taken.
".venv\Scripts\python.exe" "run.py" %*
if errorlevel 1 goto :failed
exit /b 0

:failed
echo.
echo  SMART POLICING SYSTEM could not start. Read the message above.
echo  Common fixes: run INSTALL_DEPENDENCIES.bat again, check the internet connection for the
echo  first installation, or see the Troubleshooting section in README_FIRST.txt.
echo.
pause
exit /b 1
