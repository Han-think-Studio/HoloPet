@echo off
rem Downloads the free pet brain (language model), the North American English voices and the GPU model server.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_models.ps1" %*
pause
