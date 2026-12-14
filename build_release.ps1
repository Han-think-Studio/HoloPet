# HoloPet - build the Windows portable release zip (run on Windows, from the repo folder)
#   powershell -ExecutionPolicy Bypass -File .\build_release.ps1
# Result: dist\HoloPet-v<VERSION>-win64.zip  (+ .sha256.txt)
# The zip has: the app (only files committed to git), its own Python, the GPU model server (llama.cpp, MIT).
# It does NOT have: models, voices engine, your chats, .env, private characters. Users run Get-Models.bat once.
# Options:
#   -NoLlama     don't bundle llama.cpp (Get-Models.bat downloads it instead)
#   -PyVersion   embeddable Python version (default 3.12.10, the last 3.12 with Windows downloads)
param(
    [switch]$NoLlama,
    [string]$PyVersion = "3.12.10"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$UA = @{ "User-Agent" = "holopet-build" }

function Say($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Fail($m) { Write-Host "BUILD FAIL: $m" -ForegroundColor Red; exit 1 }
function Retry([scriptblock]$Action, [int]$Times = 3, [string]$What = "step") {
    for ($i = 1; $i -le $Times; $i++) {
        try { & $Action; return }
        catch {
            Write-Host ("    {0} failed ({1}/{2}): {3}" -f $What, $i, $Times, $_.Exception.Message) -ForegroundColor DarkYellow
            if ($i -eq $Times) { throw }
            Start-Sleep -Seconds (3 * $i)
        }
    }
}

# 0) checks
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "git is not installed" }
$Version = (Get-Content -Raw (Join-Path $Root "VERSION")).Trim()
if ($Version -notmatch '^\d+\.\d+\.\d+$') { Fail "VERSION file must look like 0.1.0" }
$dirty = git status --porcelain
if ($dirty) { Write-Host "  Note: you have uncommitted changes. Only committed files go into the zip." -ForegroundColor Yellow }
$Name = "HoloPet-v$Version-win64"
$Dist = Join-Path $Root "dist"
$Cache = Join-Path $Dist "cache"
$Stage = Join-Path $Dist $Name
New-Item -ItemType Directory -Force -Path $Cache | Out-Null
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }

# 1) app files = exactly what is committed (minus export-ignore in .gitattributes)
Say "Copying committed files (git archive)"
$src = Join-Path $Cache "src.zip"
git archive --format=zip -o $src HEAD
if ($LASTEXITCODE -ne 0) { Fail "git archive failed" }
Expand-Archive -Path $src -DestinationPath $Stage -Force
Remove-Item $src -Force

# 2) embeddable Python
Say "Adding Python $PyVersion (embeddable)"
$pyZip = Join-Path $Cache "python-$PyVersion-embed-amd64.zip"
if (-not (Test-Path $pyZip)) {
    Retry -What "Python download" -Action {
        Invoke-WebRequest -Uri "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-amd64.zip" -OutFile $pyZip -UseBasicParsing -Headers $UA
    }
}
$PyDir = Join-Path $Stage "runtime\python"
Expand-Archive -Path $pyZip -DestinationPath $PyDir -Force
$pth = Get-ChildItem -Path $PyDir -Filter "python*._pth" | Select-Object -First 1
if (-not $pth) { Fail "python ._pth file not found" }
$lines = Get-Content $pth.FullName | ForEach-Object { if ($_ -match '^#\s*import site') { "import site" } else { $_ } }
$lines += "..\.."    # HoloPet folder, so 'python -m webapp.launcher' finds the app
Set-Content -Path $pth.FullName -Value $lines -Encoding ASCII
$Py = Join-Path $PyDir "python.exe"

$getPip = Join-Path $Cache "get-pip.py"
if (-not (Test-Path $getPip)) {
    Retry -What "get-pip download" -Action { Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getPip -UseBasicParsing -Headers $UA }
}
Say "Installing packages (requirements-release.txt)"
& $Py $getPip --no-warn-script-location -q
if ($LASTEXITCODE -ne 0) { Fail "pip bootstrap failed" }
Retry -What "pip install" -Action {
    & $Py -m pip install --no-warn-script-location --disable-pip-version-check -q -r (Join-Path $Stage "requirements-release.txt")
    if ($LASTEXITCODE -ne 0) { throw "pip exit $LASTEXITCODE" }
}
Get-ChildItem -Path $PyDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# 3) llama.cpp Vulkan server (MIT)
if (-not $NoLlama) {
    Say "Adding llama.cpp (Vulkan) model server"
    Retry -What "llama.cpp download" -Action {
        $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest" -Headers $UA
        $asset = $rel.assets | Where-Object { $_.name -match "bin-win-vulkan-x64\.zip$" } | Select-Object -First 1
        if (-not $asset) { throw "no Windows Vulkan build in $($rel.tag_name)" }
        $zip = Join-Path $Cache $asset.name
        if (-not (Test-Path $zip)) { Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zip -UseBasicParsing -Headers $UA }
        $tmp = Join-Path $Cache "llama_x"
        if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $found = Get-ChildItem -Path $tmp -Recurse -Filter "llama-server.exe" | Select-Object -First 1
        if (-not $found) { throw "llama-server.exe not in the zip" }
        New-Item -ItemType Directory -Force -Path (Join-Path $Stage "bin\llama") | Out-Null
        Copy-Item -Path (Join-Path $found.DirectoryName "*") -Destination (Join-Path $Stage "bin\llama") -Recurse -Force
        Remove-Item -Recurse -Force $tmp
        Set-Content -Path (Join-Path $Stage "bin\llama\VERSION.txt") -Value ("llama.cpp " + $rel.tag_name + " (MIT) https://github.com/ggml-org/llama.cpp") -Encoding ASCII
    }
}

# 4) checks inside the built folder
Say "Checking the release folder"
& $Py -X utf8 (Join-Path $Stage "tools\check_release.py") $Stage --import-test
if ($LASTEXITCODE -ne 0) { Fail "release check failed (see FAIL lines above)" }

# 5) zip + checksum
Say "Zipping"
$zipOut = Join-Path $Dist "$Name.zip"
if (Test-Path $zipOut) { Remove-Item -Force $zipOut }
Compress-Archive -Path $Stage -DestinationPath $zipOut -CompressionLevel Optimal
$hash = (Get-FileHash -Algorithm SHA256 $zipOut).Hash.ToLower()
Set-Content -Path "$zipOut.sha256.txt" -Value "$hash  $Name.zip" -Encoding ASCII
$mb = [math]::Round((Get-Item $zipOut).Length / 1MB, 1)
Write-Host ""
Write-Host "BUILD OK  $zipOut  ($mb MB)" -ForegroundColor Green
Write-Host "SHA256    $hash"
Write-Host "Test it:  unzip it somewhere else, run Get-Models.bat, then Start-HoloPet.bat"
