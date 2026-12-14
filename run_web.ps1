# HoloPet 웹판(영어, 초대 링크 전용) 켜기.  사용:  .\run_web.ps1
# 설정은 .env (없으면 .env.web.example 을 복사해서 테스트 모드로 시작)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "[확인 필요] .venv 가 없습니다. 먼저 .\install_holopet.ps1 을 실행하세요." -ForegroundColor Yellow; exit 1 }
if (-not (Test-Path ".env")) {
    Copy-Item ".env.web.example" ".env"
    Write-Host "[안내] .env 를 만들었습니다 (테스트 모드). 진짜 모델을 쓰려면 .env 를 메모장으로 고치세요." -ForegroundColor Cyan
}
$port = 8780
Write-Host "웹판 시작: http://127.0.0.1:$port  (끄려면 Ctrl+C)" -ForegroundColor Green
Write-Host "초대 링크 만들기 (새 창에서):  .\.venv\Scripts\python.exe tools\invite.py create `"이름`" --cap 30"
& $py -m uvicorn webapp.server:app --host 127.0.0.1 --port $port
