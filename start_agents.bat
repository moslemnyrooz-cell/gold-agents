@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
call _python.bat || exit /b 1
echo === فريق إيجنتز الذهب يعمل — لا تغلق هذه النافذة ===
%PY% run.py --loop
pause
