@echo off
setlocal
cd /d "%~dp0.."

if exist ".venv\Scripts\python.exe" (
    set "PYTHON=.venv\Scripts\python.exe"
) else (
    set "PYTHON=python"
)

echo Installing build dependencies...
"%PYTHON%" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 exit /b 1

echo Building QDKP_lua_watcher.exe...
"%PYTHON%" -m PyInstaller --noconfirm --clean QDKP_lua_watcher.spec
if errorlevel 1 exit /b 1

echo.
echo Built: dist\QDKP_lua_watcher.exe
dir /b dist\QDKP_lua_watcher.exe
endlocal
