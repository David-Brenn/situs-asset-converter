@echo off
rem Double-click to start the Situs Asset Converter (creates a local Python environment on first run).
cd /d "%~dp0"

if exist .venv\Scripts\pythonw.exe goto :run

echo First start: setting up Python environment, this takes a few minutes...

rem Find a real Python 3 (the Microsoft Store "python" stub does not count).
set "PY="
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto :found
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto :found

echo.
echo ERROR: Python 3.10 or newer was not found.
echo Install it, then run this file again. For example:
echo     winget install Python.Python.3.12
echo or download it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
echo.
pause
exit /b 1

:found
if exist .venv rmdir /s /q .venv
%PY% -m venv .venv || goto :fail
.venv\Scripts\python -m pip install --upgrade pip || goto :fail
.venv\Scripts\python -m pip install -r requirements.txt || goto :fail

:run
start "" .venv\Scripts\pythonw -m situs_assets %*
exit /b 0

:fail
echo.
echo ERROR: Setting up the Python environment failed, see the messages above.
rmdir /s /q .venv 2>nul
pause
exit /b 1
