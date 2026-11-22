@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
call _python.bat || exit /b 1
%PY% check_setup.py
pause
