"""Windows SAPI TTS (설치 불필요). PowerShell 작업자 프로세스 하나를 띄워 문장을 순서대로 읽음.

voice_cfg:
  voice   - 음성 이름 일부 (예: "Heami")
  rate    - 속도 -10 ~ 10
  volume  - 0 ~ 100
  pitch   - SSML 음높이 (예: "+10%", "-5%", "high", "default")
"""
import base64
import subprocess
from pathlib import Path

from .base import TTS

_WORKER = Path(__file__).with_name("sapi_worker.ps1")


class SapiTTS(TTS):
    def __init__(self, voice_cfg: dict):
        self.cfg = voice_cfg
        self.proc = None
        self._start()

    def _start(self):
        c = self.cfg
        self.proc = subprocess.Popen(
            [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_WORKER),
                "-Voice", str(c.get("voice", "Heami")),
                "-Rate", str(c.get("rate", 0)),
                "-Volume", str(c.get("volume", 100)),
                "-Pitch", str(c.get("pitch", "default")),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _send(self, line: str):
        if self.proc is None or self.proc.poll() is not None:
            self._start()
        try:
            self.proc.stdin.write((line + "\n").encode("ascii"))
            self.proc.stdin.flush()
        except OSError:
            self.proc = None

    def speak(self, text: str):
        if text:
            # 인코딩 문제를 피하려고 base64로 전달
            self._send("S " + base64.b64encode(text.encode("utf-8")).decode("ascii"))

    def stop(self):
        self._send("X")

    def close(self):
        if self.proc and self.proc.poll() is None:
            self._send("Q")
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
