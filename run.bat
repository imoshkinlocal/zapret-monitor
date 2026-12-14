@echo off
setlocal
cd /d "%~dp0"

where pythonw.exe >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw.exe "%~dp0app.py" %*
    exit /b 0
)

python "%~dp0app.py" %*
if errorlevel 1 pause
