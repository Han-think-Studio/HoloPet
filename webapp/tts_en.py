"""북미 영어 음성: 로컬 Kokoro-82M(Apache-2.0, kokoro-onnx MIT) 이 있으면 서버에서 wav 를 만들고,
없으면 브라우저 음성(speechSynthesis)으로 대신한다. 캐릭터별 목소리는 webapp/voices_en.json,
스킨 팩은 영어 카드 extensions.voice_en 으로 덮어쓸 수 있다.

모델 파일 (Get Models 가 내려받음):  models/tts/kokoro/kokoro-v1.0.int8.onnx (또는 .fp16/.onnx) + voices-v1.0.bin
"""
from __future__ import annotations

import io
import json
import re
import threading
import wave
from pathlib import Path

KOKORO_VOICE_RE = re.compile(r"^[a-z]{2}_[a-z]{2,12}$")
MODEL_NAMES = ("kokoro-v1.0.int8.onnx", "kokoro-v1.0.fp16.onnx", "kokoro-v1.0.onnx")
_ACTION = re.compile(r"\*[^*]{0,200}\*")
_TAG = re.compile(r"\[(?:smile|tease|pout|surprise|calm|idle)\]", re.I)


def load_voice_map(root: Path) -> dict:
    p = Path(root) / "webapp" / "voices_en.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _entry(vmap: dict, key: str, card: dict) -> dict:
    base = dict(vmap.get("default") or {})
    base.update(vmap.get(key) or {})
    over = (card.get("extensions") or {}).get("voice_en")
    if isinstance(over, dict):
        base.update(over)
    return base


def kokoro_voice(vmap: dict, key: str, card: dict) -> dict:
    e = _entry(vmap, key, card)
    v = str(e.get("kokoro") or "af_heart")
    if not KOKORO_VOICE_RE.match(v):
        v = "af_heart"
    try:
        sp = min(1.5, max(0.6, float(e.get("speed", 1.0))))
    except (TypeError, ValueError):
        sp = 1.0
    return {"voice": v, "speed": sp}


def browser_voice(vmap: dict, key: str, card: dict) -> dict:
    b = _entry(vmap, key, card).get("browser") or {}
    prefer = [str(x)[:40] for x in (b.get("prefer") or []) if isinstance(x, str)][:8]

    def num(k, lo, hi):
        try:
            return min(hi, max(lo, float(b.get(k, 1.0))))
        except (TypeError, ValueError):
            return 1.0
    return {"lang": "en-US", "prefer": prefer, "pitch": num("pitch", 0.5, 1.6), "rate": num("rate", 0.6, 1.5)}


def speakable(text: str) -> str:
    """읽을 문장만: *행동* 과 [감정] 태그를 빼고 400자 안으로."""
    t = _TAG.sub("", _ACTION.sub(" ", text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:400]


class KokoroTTS:
    def __init__(self, root: Path):
        self.dir = Path(root) / "models" / "tts" / "kokoro"
        self._k = None
        self._lock = threading.Lock()
        self._err = ""

    def files(self):
        model = next((self.dir / n for n in MODEL_NAMES if (self.dir / n).is_file()), None)
        voices = self.dir / "voices-v1.0.bin"
        return model, (voices if voices.is_file() else None)

    def available(self) -> bool:
        if self._err:
            return False
        model, voices = self.files()
        if not (model and voices):
            return False
        try:
            import kokoro_onnx  # noqa: F401
        except Exception:  # noqa: BLE001
            return False
        return True

    def _load(self):
        if self._k is None:
            from kokoro_onnx import Kokoro
            model, voices = self.files()
            try:
                self._k = Kokoro(str(model), str(voices))
            except Exception as e:  # noqa: BLE001
                self._err = str(e)
                raise
        return self._k

    def synth(self, text: str, voice: str, speed: float = 1.0) -> bytes:
        import numpy as np
        with self._lock:  # onnxruntime 세션 하나를 차례로 씀
            k = self._load()
            audio, sr = k.create(text, voice=voice, speed=speed, lang="en-us")
        pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0) * 32767).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(sr))
            w.writeframes(pcm.tobytes())
        return buf.getvalue()
