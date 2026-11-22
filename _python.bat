@echo off
rem يختار نسخة Python المناسبة للمشروع (3.13) ويثبتها تلقائيًا إذا غير موجودة.
set "PY="
py -3.13 --version >nul 2>&1 && set "PY=py -3.13"
if not defined PY (
  echo تثبيت Python 3.13 ... انتظر قليلًا
  py install 3.13
  py -3.13 --version >nul 2>&1 && set "PY=py -3.13"
)
if not defined PY (
  python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo لم أجد Python. ثبته من python.org ثم أعد المحاولة.
  pause
  exit /b 1
)
