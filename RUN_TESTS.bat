@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title SMART POLICING SYSTEM - tests
if exist ".venv\Scripts\python.exe" goto :deps
call "INSTALL_DEPENDENCIES.bat" /auto
if errorlevel 1 goto :failed

:deps
echo  Installing test packages from requirements-dev.txt ...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "requirements-dev.txt"
if errorlevel 1 goto :failed
echo  Installing the Playwright Chromium browser used by the browser tests ...
".venv\Scripts\python.exe" -m playwright install chromium
echo.
rem Extra arguments are passed to pytest, e.g.  RUN_TESTS.bat tests\test_hotspots.py -x
".venv\Scripts\python.exe" -m pytest -q %*
set "RESULT=%ERRORLEVEL%"
echo.
echo  Optional live Ollama tests: set SPS_LIVE_OLLAMA_URL=http://127.0.0.1:11434 and run
echo  ".venv\Scripts\python.exe" -m pytest tests\live -s
pause
exit /b %RESULT%

:failed
echo  [ERROR] Test setup failed. See the message above.
pause
exit /b 1
