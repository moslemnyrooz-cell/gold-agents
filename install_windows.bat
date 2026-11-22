@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === تثبيت فريق إيجنتز الذهب ===
call _python.bat || exit /b 1
echo نسخة Python المستخدمة:
%PY% --version
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
%PY% -m pip install MetaTrader5
if not exist config.yaml copy config.example.yaml config.yaml
echo.
echo تم. الخطوة التالية: شغّل check_setup.bat
pause
