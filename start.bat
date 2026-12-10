@echo off
setlocal
cd /d "%~dp0"

python -c "import sys; sys.exit(sys.version_info.major != 3)" >nul 2>&1
if not errorlevel 1 (
    python -m backend.launch_app
    exit /b
)

py -3 -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo Python 3 was not found. Install Python 3 and add it to PATH.
    exit /b 1
)
py -3 -m backend.launch_app
exit /b
