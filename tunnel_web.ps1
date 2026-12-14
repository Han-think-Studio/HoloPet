# 내 PC의 웹판을 인터넷 주소로 잠깐 열기 (Cloudflare 빠른 터널, 무료·계정 없음, 테스트용).
# 사용:  (run_web.ps1 을 켠 뒤, 새 창에서)  .\tunnel_web.ps1
# 주의: 주소는 켤 때마다 바뀌고, 이 창을 닫으면 끊깁니다. 정식 운영용이 아닙니다.
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$cf = Get-Command cloudflared -ErrorAction SilentlyContinue
if (-not $cf) {
    $local = Join-Path $PSScriptRoot "bin\cloudflared.exe"
    if (Test-Path $local) { $cf = $local }
    else {
        Write-Host "[확인 필요] cloudflared 가 없습니다. 아래 중 하나로 설치하세요:" -ForegroundColor Yellow
        Write-Host "  winget install --id Cloudflare.cloudflared"
        Write-Host "  (또는 cloudflared.exe 를 받아서 $PSScriptRoot\bin\ 에 넣기)"
        exit 1
    }
} else { $cf = $cf.Source }
try { Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8780/healthz" -TimeoutSec 5 | Out-Null }
catch { Write-Host "[확인 필요] 웹판이 꺼져 있습니다. 먼저 다른 창에서 .\run_web.ps1" -ForegroundColor Yellow; exit 1 }
Write-Host "터널을 엽니다. 아래 로그에 나오는 https://....trycloudflare.com 주소를 .env 의 HOLOPET_PUBLIC_URL 에 넣고" -ForegroundColor Green
Write-Host "초대 링크를 만들 때:  .\.venv\Scripts\python.exe tools\invite.py create `"이름`" --base https://....trycloudflare.com"
& $cf tunnel --url http://127.0.0.1:8780
