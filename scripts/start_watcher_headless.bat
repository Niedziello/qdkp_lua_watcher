@echo off
setlocal
cd /d "%~dp0.."

if exist ".venv\Scripts\python.exe" (
    set "PYTHON=.venv\Scripts\python.exe"
) else (
    set "PYTHON=python"
)

echo Starting QDKP Lua Watcher in headless mode...
echo Directory: %CD%
"%PYTHON%" watcher.py --headless %*

if errorlevel 1 (
    echo.
    echo Watcher exited with an error. Press any key to close.
    pause
)
endlocal
