# HoloPet 설치 스크립트 (Windows PowerShell 5.1 / PowerShell 7 모두 동작)
# 사용: HoloPet 폴더에서  powershell -ExecutionPolicy Bypass -File .\install_holopet.ps1
# 옵션:
#   -SkipLlama        llama.cpp(Vulkan) 서버 내려받기 건너뜀
#   -StarterModel     models\llm 에 GGUF가 하나도 없을 때 작은 시작용 모델(Gemma-3 1B Q4)을 내려받음
#   -SkipSmoke        마지막 동작 점검 건너뜀
param(
    [switch]$SkipLlama,
    [switch]$StarterModel,
    [switch]$SkipSmoke
)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$Report = New-Object System.Collections.ArrayList

function Step($name, $ok, $info) {
    [void]$Report.Add([pscustomobject]@{ "단계" = $name; "결과" = $(if ($ok) { "OK" } else { "확인 필요" }); "내용" = $info })
    $color = "Green"; if (-not $ok) { $color = "Yellow" }
    Write-Host ("  [{0}] {1}  {2}" -f $(if ($ok) { "OK" } else { "!!" }), $name, $info) -ForegroundColor $color
}

function Retry([scriptblock]$Action, [int]$Times = 3, [string]$What = "작업") {
    for ($i = 1; $i -le $Times; $i++) {
        try { & $Action; return $true }
        catch {
            Write-Host ("    {0} 실패 ({1}/{2}): {3}" -f $What, $i, $Times, $_.Exception.Message) -ForegroundColor DarkYellow
            Start-Sleep -Seconds (2 * $i)
        }
    }
    return $false
}

Write-Host "==== HoloPet 설치 시작: $Root ====" -ForegroundColor Cyan

# 1) 파이썬 찾기 (3.10 ~ 3.13)
$PyCmd = $null
foreach ($cand in @(@("py", "-3.12"), @("py", "-3.11"), @("py", "-3.13"), @("python"))) {
    try {
        $exe = $cand[0]; $args0 = @(); if ($cand.Count -gt 1) { $args0 = $cand[1..($cand.Count - 1)] }
        $v = & $exe @args0 -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $v) {
            $parts = $v.Trim().Split("."); $minor = [int]$parts[1]
            if ([int]$parts[0] -eq 3 -and $minor -ge 10 -and $minor -le 13) { $PyCmd = $cand; $PyVer = $v.Trim(); break }
        }
    } catch {}
}
if (-not $PyCmd) {
    Step "파이썬" $false "3.10~3.13 이 없어요. https://www.python.org 에서 3.12 설치 후 다시 실행하세요."
    exit 1
}
Step "파이썬" $true ("{0} ({1})" -f ($PyCmd -join " "), $PyVer)

# 2) 가상환경 + 패키지
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    $exe = $PyCmd[0]; $args0 = @(); if ($PyCmd.Count -gt 1) { $args0 = $PyCmd[1..($PyCmd.Count - 1)] }
    & $exe @args0 -m venv .venv
}
Step "가상환경(.venv)" (Test-Path $VenvPy) $VenvPy
$ok = Retry -What "pip 설치" -Action {
    & $VenvPy -m pip install --upgrade pip -q
    & $VenvPy -m pip install -r requirements.txt -q
    if ($LASTEXITCODE -ne 0) { throw "pip 종료 코드 $LASTEXITCODE" }
}
Step "파이썬 패키지" $ok "requirements.txt"
$impOk = $false
try { & $VenvPy -c "import fastapi, uvicorn, numpy, faster_whisper" 2>$null; $impOk = ($LASTEXITCODE -eq 0) } catch { $impOk = $false }
Step "패키지 불러오기 확인" $impOk "fastapi, uvicorn, numpy, faster_whisper"

# 3) Electron (투명 펫 창)
$npm = Get-Command npm -ErrorAction SilentlyContinue
if ($npm) {
    $ok = Retry -What "npm install" -Action {
        Push-Location (Join-Path $Root "electron_pet")
        try { npm install --no-audit --no-fund --loglevel=error; if ($LASTEXITCODE -ne 0) { throw "npm 종료 코드 $LASTEXITCODE" } }
        finally { Pop-Location }
    }
    $electronExe = Join-Path $Root "electron_pet\node_modules\electron\dist\electron.exe"
    Step "Electron 투명 펫" (Test-Path $electronExe) $electronExe
} else {
    Step "Electron 투명 펫" $false "Node.js(npm)가 없어요. https://nodejs.org LTS 설치 후 다시 실행하면 붙어요. (루나펫.bat 등 PyQt 펫은 없이도 됨)"
}

# 4) llama.cpp Vulkan 서버 (Intel Arc / AMD / NVIDIA 공통)
$LlamaExe = Join-Path $Root "bin\llama\llama-server.exe"
$lmsExe = Get-ChildItem -Path (Join-Path $env:USERPROFILE ".lmstudio\extensions\backends") -Recurse -Filter "llama-server.exe" -ErrorAction SilentlyContinue | Where-Object { $_.FullName -match "vulkan" } | Select-Object -First 1
if (Test-Path $LlamaExe) {
    Step "llama-server" $true $LlamaExe
} elseif ($lmsExe) {
    Step "llama-server" $true ("LM Studio 것 사용: " + $lmsExe.FullName)
} elseif ($SkipLlama) {
    Step "llama-server" $false "건너뜀(-SkipLlama). LM Studio를 켜 두면 그쪽으로 연결돼요."
} else {
    $ok = Retry -What "llama.cpp 내려받기" -Action {
        $rel = Invoke-RestMethod -ErrorAction Stop -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest" -Headers @{ "User-Agent" = "holopet-installer" }
        $asset = $rel.assets | Where-Object { $_.name -match "bin-win-vulkan-x64\.zip$" } | Select-Object -First 1
        if (-not $asset) { throw "Vulkan 윈도우용 파일을 릴리스에서 못 찾음 ($($rel.tag_name))" }
        $zip = Join-Path $env:TEMP $asset.name
        Invoke-WebRequest -ErrorAction Stop -Uri $asset.browser_download_url -OutFile $zip -UseBasicParsing
        $tmp = Join-Path $env:TEMP ("llama_" + [guid]::NewGuid().ToString("N"))
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $found = Get-ChildItem -Path $tmp -Recurse -Filter "llama-server.exe" | Select-Object -First 1
        if (-not $found) { throw "압축 안에 llama-server.exe 없음" }
        New-Item -ItemType Directory -Force -Path (Join-Path $Root "bin\llama") | Out-Null
        Copy-Item -Path (Join-Path $found.DirectoryName "*") -Destination (Join-Path $Root "bin\llama") -Recurse -Force
        Remove-Item $zip -Force -ErrorAction SilentlyContinue
        Write-Host ("    llama.cpp {0} 설치" -f $rel.tag_name)
    }
    Step "llama-server" ($ok -and (Test-Path $LlamaExe)) $LlamaExe
}

# 5) 언어 모델(GGUF)
$LlmDir = Join-Path $Root "models\llm"
New-Item -ItemType Directory -Force -Path $LlmDir | Out-Null
$ggufs = @(Get-ChildItem -Path $LlmDir -Filter "*.gguf" -ErrorAction SilentlyContinue)
if ($ggufs.Count -eq 0 -and $StarterModel) {
    $ok = Retry -What "시작용 모델 내려받기" -Action {
        $repo = "ggml-org/gemma-3-1b-it-GGUF"
        $info = Invoke-RestMethod -ErrorAction Stop -Uri "https://huggingface.co/api/models/$repo" -Headers @{ "User-Agent" = "holopet-installer" }
        $file = ($info.siblings | Where-Object { $_.rfilename -match "Q4_K_M\.gguf$" } | Select-Object -First 1).rfilename
        if (-not $file) { $file = ($info.siblings | Where-Object { $_.rfilename -match "\.gguf$" } | Select-Object -First 1).rfilename }
        if (-not $file) { throw "$repo 에서 GGUF 파일을 못 찾음" }
        Invoke-WebRequest -ErrorAction Stop -Uri "https://huggingface.co/$repo/resolve/main/$file" -OutFile (Join-Path $LlmDir $file) -UseBasicParsing
    } -Times 2
    $ggufs = @(Get-ChildItem -Path $LlmDir -Filter "*.gguf" -ErrorAction SilentlyContinue)
}
$cfg = Get-Content -Raw -Encoding UTF8 (Join-Path $Root "config_pet_lite.json") | ConvertFrom-Json
$cfgModel = Join-Path $Root $cfg.llama_server.model_path
if (Test-Path $cfgModel) {
    Step "언어 모델" $true ("설정 모델: " + (Split-Path -Leaf $cfgModel))
} elseif ($ggufs.Count -gt 0) {
    Step "언어 모델" $true ("설정 모델이 없어 대신 씀: " + $ggufs[0].Name)
} else {
    Step "언어 모델" $false "models\llm 에 GGUF가 없어요. 갖고 있는 GGUF를 넣거나 -StarterModel 로 다시 실행하세요. LM Studio 서버(1234)가 켜져 있으면 그걸 써요."
}

# 6) 음성(TTS) 서버
$qwenExe = Join-Path $Root $cfg.tts.qwentts.server_exe
if (Test-Path $qwenExe) { Step "Qwen3-TTS 음성 서버" $true $qwenExe }
else { Step "Qwen3-TTS 음성 서버" $false "없음 → 윈도우 기본 음성(한국어)으로 대신 읽어요." }
$xpuSrv = Join-Path $Root "tools\xpu_tts_server.py"
if (Test-Path $xpuSrv) { Step "XPU 음성 서버(CosyVoice/SoVITS)" $true $xpuSrv }
else { Step "XPU 음성 서버(CosyVoice/SoVITS)" $false "없음 → 메뉴에서 숨김 처리됨" }
$koVoice = $false
try {
    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $koVoice = @($synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq "ko-KR" }).Count -gt 0
} catch {}
Step "윈도우 한국어 음성" $koVoice $(if ($koVoice) { "있음" } else { "설정 > 시간 및 언어 > 음성 에서 한국어 음성을 추가하면 기본 음성이 한국어로 읽어요." })

# 7) 동작 점검
if (-not $SkipSmoke) {
    Write-Host "`n==== 동작 점검 (가짜 언어 모델로 대화 한 번) ====" -ForegroundColor Cyan
    & $VenvPy -X utf8 tools\smoke_test.py
    Step "동작 점검" ($LASTEXITCODE -eq 0) "tools\smoke_test.py"
}

Write-Host "`n==== 결과 요약 ====" -ForegroundColor Cyan
$Report | Format-Table -AutoSize | Out-String -Width 200 | Write-Host
Write-Host "실행: .\홀로펫_일렉트론.bat luna_fox   (또는 lycaon_wolf / chloe_cat / baekho_tiger)" -ForegroundColor Cyan
