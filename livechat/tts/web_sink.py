"""웹 화면용 TTS: 문장 음성을 스피커 대신 브라우저로 보냄 (24kHz / 48kHz 네이티브 WAV 바이트 콜백)."""
import io
import wave

import numpy as np

from .qwentts import QwenTTS, SR
from .xpu_tts import XpuTTS


def to_wav_bytes(x: np.ndarray, sr: int = SR) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


class WebQwenTTS(QwenTTS):
    """QwenTTS와 같은 목소리·후처리. 재생만 브라우저로 넘김."""

    def __init__(self, voice_cfg: dict, engine_cfg: dict, sink):
        self.sink = sink
        cfg = dict(engine_cfg)
        cfg["stream"] = False  # 문장 완성 후 보정한 음성을 보냄 (품질 우선)
        super().__init__(voice_cfg, cfg)

    def _play_loop(self):
        while True:
            epoch, x, t_in = self._play_q.get()
            if epoch == self._epoch:
                try:
                    self.sink(to_wav_bytes(x, SR))
                except Exception as e:
                    print(f"[웹 음성 전송 실패: {e}]")
            self._done()

    def stop(self):
        self._epoch += 1
        self.last_latency = None


class WebXpuTTS(XpuTTS):
    """CosyVoice 2 (24kHz) / GPT-SoVITS v4 (48kHz) 네이티브 해상도 음성을 브라우저로 전달."""

    def __init__(self, mode: str, voice_cfg: dict, engine_cfg: dict, sink):
        self.sink = sink
        super().__init__(mode, voice_cfg, engine_cfg)

    def _play_loop(self):
        while True:
            epoch, x, sr, t_in = self._play_q.get()
            if epoch == self._epoch:
                try:
                    if self.last_latency is None:
                        import time
                        self.last_latency = time.perf_counter() - t_in
                    self.sink(to_wav_bytes(x, sr))
                except Exception as e:
                    print(f"[웹 XPU 음성 전송 실패: {e}]")
            self._done()

    def stop(self):
        self._epoch += 1
        self.last_latency = None
