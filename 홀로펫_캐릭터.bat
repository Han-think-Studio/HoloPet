@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
set "CHAR=%~1"
if "%CHAR%"=="" (
  echo 캐릭터 목록:
  for %%f in (characters\*.json) do echo   %%~nf| findstr /v /c:"_visual"
  set /p CHAR=켤 캐릭터 키를 입력하세요: 
)
"%PY%" -X utf8 tools\check_character.py %CHAR%
if errorlevel 1 ( pause & exit /b 1 )
"%PY%" -X utf8 tools\desktop_pet.py --lite --char %CHAR%
pause
