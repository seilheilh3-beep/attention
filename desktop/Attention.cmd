@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B start.py --window
) else (
    where py.exe >nul 2>&1
    if errorlevel 1 (
        python -B start.py --window
    ) else (
        py -3 -B start.py --window
    )
)
if errorlevel 1 pause
