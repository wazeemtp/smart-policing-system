@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title SMART POLICING SYSTEM - Install dependencies
echo.
echo  SMART POLICING SYSTEM - dependency setup
echo  ========================================
echo  Folder: "%CD%"
echo.

set "PYCMD="
call :find_python
if not defined PYCMD goto :no_python

echo  Using Python command: %PYCMD%
%PYCMD% -c "import sys; print('  Python version', sys.version.split()[0])"

if exist ".venv\Scripts\python.exe" goto :have_venv
echo  Creating a private virtual environment in ".venv" ...
%PYCMD% -m venv ".venv"
if errorlevel 1 goto :venv_failed

:have_venv
".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 goto :venv_broken

echo  Installing packages from requirements.txt - an internet connection is needed the first time ...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "requirements.txt"
if errorlevel 1 goto :pip_failed
copy /y "requirements.txt" ".venv\requirements.installed" >nul

echo  Initialising the database ...
".venv\Scripts\python.exe" "run.py" --check
if errorlevel 1 goto :check_failed

echo.
echo  Setup complete. Start the application with START_SMART_POLICING.bat
echo.
if /i not "%~1"=="/auto" pause
exit /b 0

:find_python
rem Prefer the Python launcher with a supported version; fall back to "python" on PATH.
for %%V in (3.13 3.12 3.11 3.14) do (
  if not defined PYCMD (
    py -%%V -c "import sys" >nul 2>&1 && set "PYCMD=py -%%V"
  )
)
if defined PYCMD exit /b 0
python -c "import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 11) else 1)" >nul 2>&1 && set "PYCMD=python"
exit /b 0

:no_python
echo  [ERROR] Python 3.11, 3.12 or 3.13 was not found.
echo.
echo  1. Download Python 3.12 or 3.13 - Windows installer 64-bit - from
echo     https://www.python.org/downloads/windows/
echo  2. In the installer, tick "Add python.exe to PATH" and keep "py launcher" selected.
echo  3. Close this window and double-click START_SMART_POLICING.bat again.
echo.
echo  Note: the "python" command that opens the Microsoft Store is only a shortcut, not Python.
echo.
pause
exit /b 1

:venv_failed
echo  [ERROR] Could not create the virtual environment in "%CD%\.venv".
echo  Make sure this folder is not read-only, for example not inside "Program Files" or a ZIP preview.
echo  Extract the ZIP to a normal folder such as Documents or Desktop and try again.
pause
exit /b 1

:venv_broken
echo  [ERROR] The existing ".venv" folder is unusable, for example created by another Python version.
echo  Delete the ".venv" folder inside "%CD%" and run INSTALL_DEPENDENCIES.bat again.
pause
exit /b 1

:pip_failed
echo  [ERROR] Package installation failed. Check the internet connection, proxy or firewall rules
echo  for pypi.org, then run INSTALL_DEPENDENCIES.bat again.
pause
exit /b 1

:check_failed
echo  [ERROR] The application could not initialise its database. See the message above.
pause
exit /b 1
