@echo off
rem HoloPet launcher (English release). Double-click to start.
cd /d "%~dp0"
set "PY="
if exist "runtime\python\python.exe" set "PY=runtime\python\python.exe"
if not defined PY if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  echo Python was not found. Please download the HoloPet release zip, which includes Python.
  pause
  exit /b 1
)
%PY% -X utf8 -m webapp.launcher %*
if errorlevel 1 pause
