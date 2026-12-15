@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import tkinter, httpx, dotenv" >nul 2>&1
if errorlevel 1 (
    if not exist ".venv\Scripts\python.exe" python -m venv .venv
    if not exist ".venv\Scripts\python.exe" goto failed
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
    set "PY=.venv\Scripts\python.exe"
)
"%PY%" app.py || goto failed
exit /b 0
:failed
echo Please check Python 3.12, tkinter and network access for pip.
pause
exit /b 1
