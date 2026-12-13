@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==== Standalone Personal Holo Pet (Zero LM Studio / Gemma-4-E2B Uncensored + Qwen3-TTS 0.6B) ====
if "%~1"=="" (
  python -X utf8 tools\desktop_pet.py --lite
) else (
  python -X utf8 tools\desktop_pet.py --lite --char "%~1"
)
pause
