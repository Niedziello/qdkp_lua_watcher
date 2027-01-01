@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    start "" ".venv\Scripts\pythonw.exe" launcher.py
) else (
    start "" pythonw launcher.py
)
