#!/bin/bash
# Double-click (macOS) or run ./run_mac_linux.command to start the Situs Asset Converter.
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "First start: setting up Python environment, this takes a few minutes..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python -m situs_assets "$@"
