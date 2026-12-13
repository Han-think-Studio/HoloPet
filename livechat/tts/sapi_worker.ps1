param(
    [string]$Voice = "Heami",
    [int]$Rate = 0,
    [int]$Volume = 100,
    [string]$Pitch = "default"
)
# stdin 한 줄 = 명령. "S <base64 utf8 text>" 읽기, "X" 중지, "Q" 종료
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$match = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Name -like "*$Voice*" } | Select-Object -First 1
if ($match) { $synth.SelectVoice($match.VoiceInfo.Name) }
$synth.Rate = [Math]::Max(-10, [Math]::Min(10, $Rate))
$synth.Volume = [Math]::Max(0, [Math]::Min(100, $Volume))
$culture = $synth.Voice.Culture.Name

function Escape-Xml([string]$s) { [System.Security.SecurityElement]::Escape($s) }

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if ($line -eq "Q") { break }
    if ($line -eq "X") { $synth.SpeakAsyncCancelAll(); continue }
    if ($line.StartsWith("S ")) {
        $text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line.Substring(2)))
        $ssml = "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='$culture'>" +
                "<prosody pitch='$Pitch'>" + (Escape-Xml $text) + "</prosody></speak>"
        try { [void]$synth.SpeakSsmlAsync($ssml) } catch { [void]$synth.SpeakAsync($text) }
    }
}
$synth.SpeakAsyncCancelAll()
$synth.Dispose()
