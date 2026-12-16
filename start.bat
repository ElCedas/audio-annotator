@echo off
rem Opens the annotator. You can also drop a folder of sounds on this file.
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0annotator.py" %*
if errorlevel 1 pause
