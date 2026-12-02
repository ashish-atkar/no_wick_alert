@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Run the setup commands in README.md first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" main.py
pause
