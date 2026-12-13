# 전부 끄기: 웹채팅 서버, TTS 서버, ComfyUI(스튜디오에서 켠 것). LM Studio는 건드리지 않음.
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$targets = @(
    @{ name = "웹채팅 서버";      match = 'livechat\.web' },
    @{ name = "채힌아 펫";        match = 'desktop_pet\.py' },
    @{ name = "Electron 홀로 펫"; match = 'electron\.exe.*electron_pet' },
    @{ name = "Vulkan LLM 서버";  match = 'llama-server\.exe.*--alias' },
    @{ name = "터미널 대화";      match = 'livechat\.app' },
    @{ name = "캐릭터 제작소 UI"; match = 'livechat\.char_studio_server' },
    @{ name = "모델 테스트실 UI"; match = 'preset_ui' },
    @{ name = "음성(Qwen) 서버";  match = 'tts-server\.exe' },
    @{ name = "음성(XPU) 서버";   match = 'xpu_tts_server\.py' },
    @{ name = "ComfyUI";          match = 'main\.py.*--port 8188' }
)
$any = $false
foreach ($t in $targets) {
    $procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine -match $t.match }
    foreach ($p in $procs) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Host ("  끔: {0} (PID {1})" -f $t.name, $p.ProcessId) -ForegroundColor Yellow
        $any = $true
    }
}
if (-not $any) { Write-Host "  켜져 있는 게 없어요." -ForegroundColor Green }
else { Write-Host "  전부 껐어요. (LM Studio는 그대로 둠)" -ForegroundColor Green }
