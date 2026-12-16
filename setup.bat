@echo off
rem One-time setup: makes a Python environment in .venv and installs the packages.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo Python was not found. Install Python 3.10 or newer from python.org, then run this again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo The packages could not be installed. See the messages above.
  pause
  exit /b 1
)
echo.
echo Done. Double-click start.bat to open the annotator.
pause
