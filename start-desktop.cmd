@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Set up the Python virtual environment first. See docs\DESKTOP.md.
    pause
    exit /b 1
)
if not exist "apps\desktop\node_modules\.bin\tauri.cmd" (
    echo Run npm --prefix apps\desktop ci first.
    pause
    exit /b 1
)
where cargo.exe >nul 2>&1
if errorlevel 1 (
    echo Cargo is not on PATH. Install Rust stable and open a new terminal.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" scripts\prepare-desktop.py
if errorlevel 1 exit /b 1
call npm --prefix apps\desktop run tauri -- dev
if errorlevel 1 pause
