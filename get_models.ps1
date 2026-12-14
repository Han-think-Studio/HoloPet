# HoloPet - Get Models (English release)
# Downloads, into this folder only:
#   1) llama.cpp Vulkan server   -> bin\llama\           (MIT license, runs on Intel/AMD/NVIDIA GPUs)
#   2) a free language model      -> models\llm\          (Gemma 3, Google's Gemma terms)
#   3) Kokoro voices (US English) -> models\tts\kokoro\   (Apache-2.0) + the kokoro-onnx Python package
# Options:  -Size small|better   -SkipLlama  -SkipModel  -SkipVoice
param(
    [ValidateSet("small", "better", "")][string]$Size = "",
    [switch]$SkipLlama,
    [switch]$SkipModel,
    [switch]$SkipVoice
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$UA = @{ "User-Agent" = "holopet-get-models" }
$Report = New-Object System.Collections.ArrayList

function Step($name, $ok, $info) {
    [void]$Report.Add([pscustomobject]@{ Step = $name; Result = $(if ($ok) { "OK" } else { "CHECK" }); Info = $info })
    $c = "Green"; if (-not $ok) { $c = "Yellow" }
    Write-Host ("  [{0}] {1}  {2}" -f $(if ($ok) { "OK" } else { "!!" }), $name, $info) -ForegroundColor $c
}
function Retry([scriptblock]$Action, [int]$Times = 3, [string]$What = "download") {
    for ($i = 1; $i -le $Times; $i++) {
        try { & $Action; return $true }
        catch {
            Write-Host ("    {0} failed ({1}/{2}): {3}" -f $What, $i, $Times, $_.Exception.Message) -ForegroundColor DarkYellow
            Start-Sleep -Seconds (3 * $i)
        }
    }
    return $false
}
function Download($Url, $Out) {
    $part = "$Out.part"
    Invoke-WebRequest -Uri $Url -OutFile $part -UseBasicParsing -Headers $UA
    if ((Get-Item $part).Length -lt 1024) { throw "file too small: $Url" }
    Move-Item -Force $part $Out
}

# Python that runs HoloPet
$Py = $null
foreach ($c in @("runtime\python\python.exe", ".venv\Scripts\python.exe")) { if (Test-Path (Join-Path $Root $c)) { $Py = Join-Path $Root $c; break } }

Write-Host "==== HoloPet: Get Models ====" -ForegroundColor Cyan

# 1) llama.cpp server
$LlamaExe = Join-Path $Root "bin\llama\llama-server.exe"
if (Test-Path $LlamaExe) { Step "Model server" $true "already here" }
elseif ($SkipLlama) { Step "Model server" $false "skipped (LM Studio or another server on port 1234 also works)" }
else {
    $ok = Retry -What "llama.cpp" -Action {
        $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest" -Headers $UA
        $asset = $rel.assets | Where-Object { $_.name -match "bin-win-vulkan-x64\.zip$" } | Select-Object -First 1
        if (-not $asset) { throw "no Windows Vulkan build in $($rel.tag_name)" }
        $zip = Join-Path $env:TEMP $asset.name
        Download $asset.browser_download_url $zip
        $tmp = Join-Path $env:TEMP ("llama_" + [guid]::NewGuid().ToString("N"))
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $found = Get-ChildItem -Path $tmp -Recurse -Filter "llama-server.exe" | Select-Object -First 1
        if (-not $found) { throw "llama-server.exe not in the zip" }
        New-Item -ItemType Directory -Force -Path (Join-Path $Root "bin\llama") | Out-Null
        Copy-Item -Path (Join-Path $found.DirectoryName "*") -Destination (Join-Path $Root "bin\llama") -Recurse -Force
        Remove-Item $zip, $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    Step "Model server" ($ok -and (Test-Path $LlamaExe)) "bin\llama\llama-server.exe"
}

# 2) language model
$LlmDir = Join-Path $Root "models\llm"
New-Item -ItemType Directory -Force -Path $LlmDir | Out-Null
$have = @(Get-ChildItem -Path $LlmDir -Filter "*.gguf" -ErrorAction SilentlyContinue)
if ($have.Count -gt 0) { Step "Language model" $true ("already here: " + $have[0].Name) }
elseif ($SkipModel) { Step "Language model" $false "skipped" }
else {
    if (-not $Size) {
        Write-Host ""
        Write-Host "  Which pet brain?" -ForegroundColor Cyan
        Write-Host "    1) small  - Gemma 3 1B, about 0.8 GB, fine for most laptops"
        Write-Host "    2) better - Gemma 3 4B, about 2.5 GB, smarter, needs 8 GB+ RAM"
        $ans = Read-Host "  Type 1 or 2 (Enter = 1)"
        $Size = $(if ($ans -eq "2") { "better" } else { "small" })
    }
    $repo = $(if ($Size -eq "better") { "ggml-org/gemma-3-4b-it-GGUF" } else { "ggml-org/gemma-3-1b-it-GGUF" })
    $ok = Retry -What "language model" -Times 2 -Action {
        $info = Invoke-RestMethod -Uri "https://huggingface.co/api/models/$repo" -Headers $UA
        $file = ($info.siblings | Where-Object { $_.rfilename -match "Q4_K_M\.gguf$" } | Select-Object -First 1).rfilename
        if (-not $file) { $file = ($info.siblings | Where-Object { $_.rfilename -match "\.gguf$" -and $_.rfilename -notmatch "mmproj" } | Select-Object -First 1).rfilename }
        if (-not $file) { throw "no GGUF in $repo" }
        Write-Host "    downloading $file (this can take a while)..."
        Download "https://huggingface.co/$repo/resolve/main/$file" (Join-Path $LlmDir $file)
    }
    $have = @(Get-ChildItem -Path $LlmDir -Filter "*.gguf" -ErrorAction SilentlyContinue)
    Step "Language model" ($ok -and $have.Count -gt 0) $(if ($have.Count) { $have[0].Name } else { $repo })
}

# 3) Kokoro voices (North American English)
$KDir = Join-Path $Root "models\tts\kokoro"
New-Item -ItemType Directory -Force -Path $KDir | Out-Null
if ($SkipVoice) { Step "Voices" $false "skipped (the browser voice is used)" }
else {
    $base = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
    foreach ($f in @("kokoro-v1.0.int8.onnx", "voices-v1.0.bin")) {
        $out = Join-Path $KDir $f
        if (Test-Path $out) { continue }
        $ok = Retry -What $f -Action { Download "$base/$f" $out }
        if (-not $ok) { Step "Voice file $f" $false "download failed" }
    }
    $files = (Test-Path (Join-Path $KDir "kokoro-v1.0.int8.onnx")) -and (Test-Path (Join-Path $KDir "voices-v1.0.bin"))
    Step "Voice files" $files "models\tts\kokoro"
    if ($Py) {
        $ok = Retry -What "kokoro-onnx package" -Times 2 -Action {
            & $Py -m pip install --disable-pip-version-check -q "kokoro-onnx>=0.4,<1"
            if ($LASTEXITCODE -ne 0) { throw "pip exit $LASTEXITCODE" }
        }
        $test = $false
        if ($ok -and $files) {
            & $Py -X utf8 -c "import sys; sys.path.insert(0, r'$Root'); from webapp.tts_en import KokoroTTS; t=KokoroTTS(r'$Root'); w=t.synth('Hi, I am your new pet!', 'af_heart', 1.0); print(len(w))" 2>$null
            $test = ($LASTEXITCODE -eq 0)
        }
        Step "Voice engine" $test $(if ($test) { "test sentence spoken OK" } else { "not working; the browser voice is used instead" })
    } else {
        Step "Voice engine" $false "no runtime\python found; the browser voice is used instead"
    }
}

Write-Host "`n==== Summary ====" -ForegroundColor Cyan
$Report | Format-Table -AutoSize | Out-String -Width 200 | Write-Host
Write-Host "Now double-click Start-HoloPet.bat" -ForegroundColor Cyan
