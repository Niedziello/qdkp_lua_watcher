@echo off
setlocal
cd /d "%~dp0.."

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" watcher.py %*
) else if exist ".venv\Scripts\python.exe" (
    start "" ".venv\Scripts\python.exe" watcher.py %*
) else (
    start "" pythonw watcher.py %*
)
endlocal
