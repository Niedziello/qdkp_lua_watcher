@echo off
rem Prints the payload that would be sent, does not send or modify state.
setlocal
cd /d "%~dp0.."

if exist ".venv\Scripts\python.exe" (
    set "PYTHON=.venv\Scripts\python.exe"
) else (
    set "PYTHON=python"
)

"%PYTHON%" watcher.py --dry-run %*
pause
endlocal
