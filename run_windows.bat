@echo off
rem Double-click to start the Situs Asset Converter (creates a local Python environment on first run).
cd /d "%~dp0"
if not exist .venv (
  echo First start: setting up Python environment, this takes a few minutes...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
start "" .venv\Scripts\pythonw -m situs_assets %*
