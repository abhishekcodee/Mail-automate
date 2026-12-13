@echo off
title Email Automation System
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
  echo Creating virtual environment and installing requirements...
  python -m venv venv || goto :error
  venv\Scripts\python -m pip install --upgrade pip
  venv\Scripts\pip install -r requirements.txt || goto :error
)
if not exist .env (
  copy .env.example .env >nul
  echo A .env file was created. Set your MySQL password in it, then run start.bat again.
  notepad .env
  pause
  exit /b
)
venv\Scripts\python app.py
pause
exit /b
:error
echo Setup failed. Make sure Python 3.10+ is installed and on PATH.
pause
