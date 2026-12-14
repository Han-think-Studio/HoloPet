# HoloPet 점검 스크립트
# 사용: HoloPet 폴더에서  powershell -ExecutionPolicy Bypass -File .\check_holopet.ps1 [-Real] [-Char luna_fox]
#   기본  : 가짜 언어 모델로 서버·화면·3D·로어북·대화 흐름 점검 (실제 모델 불필요)
#   -Real : 실제 언어 모델(설정의 llama-server 또는 LM Studio)로 대화까지 점검
param([switch]$Real, [string]$Char = "luna_fox")
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$fail = 0
foreach ($i in 1..2) {
    $a = @("-X", "utf8", "tools\smoke_test.py", "--char", $Char)
    if ($Real) { $a += "--real" }
    & $py @a
    if ($LASTEXITCODE -eq 0) { $fail = 0; break }
    $fail = $LASTEXITCODE
    if ($i -lt 2) { Write-Host "  한 번 더 시도합니다..." -ForegroundColor DarkYellow; Start-Sleep -Seconds 3 }
}
if ($fail -eq 0) { Write-Host "점검 통과" -ForegroundColor Green } else { Write-Host "점검 실패: 위 [XX] 줄과 로그 폴더를 확인하세요" -ForegroundColor Red }
exit $fail
