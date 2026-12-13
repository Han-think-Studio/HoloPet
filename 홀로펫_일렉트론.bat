@echo off
chcp 65001 >nul
cd /d "%~dp0"
set CHAR_ID=%~1
if "%CHAR_ID%"=="" set CHAR_ID=luna_fox
echo ==== Electron Transparent Click-Through Holo Pet (%CHAR_ID%) ====
electron_pet\node_modules\electron\dist\electron.exe electron_pet --lite --char "%CHAR_ID%"
pause
