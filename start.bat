@echo off
setlocal
cd /d "%~dp0"
python -m backend.run_server
exit /b
