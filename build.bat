@echo off
REM Always run from this script's own folder, no matter how it was launched
REM (e.g. "Run as administrator" otherwise defaults to System32).
cd /d "%~dp0"

REM One-time build: creates a standalone obs_remote_hotkeys.exe
REM You need Python installed just for this build step. After it finishes,
REM the .exe in the "dist" folder runs on its own — no Python required.

echo Creating virtual environment...
python -m venv build_env

echo Installing build dependencies...
build_env\Scripts\pip install -r requirements.txt

echo Building executable...
build_env\Scripts\pyinstaller --onefile --windowed --name obs_remote_hotkeys obs_remote_hotkeys_gui.py

echo.
echo Done. Your app is at: dist\obs_remote_hotkeys.exe
echo Copy config.ini into the "dist" folder next to it before running.
pause
