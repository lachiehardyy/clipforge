@echo off
setlocal
cd /d "%~dp0"
title ClipForge
set PY=
where python >nul 2>nul && set PY=python
if "%PY%"=="" (where py >nul 2>nul && set PY=py -3)
if "%PY%"=="" (
  echo.
  echo Python is not installed yet.
  echo Install it from python.org and tick "Add Python to PATH" on the first screen.
  echo Then double-click start.bat again.
  echo.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Setting up ClipForge for the first time. This takes a few minutes...
  %PY% -m venv .venv
  if errorlevel 1 (echo Could not create the environment. & pause & exit /b 1)
)
if not exist ".venv\installed.flag" (
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (echo Install failed. Check your internet connection and run this again. & pause & exit /b 1)
  echo ok> ".venv\installed.flag"
)
".venv\Scripts\python.exe" app.py
pause
