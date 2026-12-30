@echo off
rem Saves the current Lua file as baseline without sending anything.
setlocal
cd /d "%~dp0.."

if exist ".venv\Scripts\python.exe" (
    set "PYTHON=.venv\Scripts\python.exe"
) else (
    set "PYTHON=python"
)

"%PYTHON%" watcher.py --baseline %*
pause
endlocal
