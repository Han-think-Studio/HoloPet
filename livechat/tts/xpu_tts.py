"""Intel Arc XPU 기반 로컬 커스텀 보이스 TTS 클라이언트 (CosyVoice 2 0.5B & GPT-SoVITS v4 48kHz).

구조:
- 메인 앱(Python 3.12 / FastAPI)과 분리된 `.venv_tts_xpu` 전용 로컬 데몬(`tools/xpu_tts_server.py`, 기본 포트 8092)과 HTTP로 통신.
- 감정 태그(`current_emotion`: idle/smile/tease/pout/surprise/seductive)를 서버로 함께 전달하여:
  1) `voices/packs/<char>/pack.json` 보이스팩이 있으면 감정별 최적 레퍼런스 wav 자동 스위칭
  2) CosyVoice 2 의 경우 한국어 감정·연기 지시문(instruct2) 동시 적용
  3) GPT-SoVITS v4 의 경우 네이티브 48,000Hz 고해상도 보컬 합성 그대로 재생/전송
"""
from __future__ import annotations

import base64
import io
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
import winsound
from pathlib import Path

import numpy as np

from .base import TTS

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
import voice_lab as vl  # noqa: E402


def load_pronounce(path: Path) -> list:
    if not path.exists():
        return []
    d = json.loads(path.read_text(encoding="utf-8")).get("replace", {})
    return sorted(d.items(), key=lambda kv: -len(kv[0]))


def decode_wav_bytes(raw: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(raw), "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        ch = w.getnchannels()
        pcm = w.readframes(n)
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


class XpuTTS(TTS):
    def __init__(self, mode: str, voice_cfg: dict, engine_cfg: dict):
        self.mode = mode  # "cosyvoice" | "gptsovits"
        self.engine = engine_cfg or {}
        self.port = int(self.engine.get("port", 8092))
        self.base = f"http://127.0.0.1:{self.port}"
        preset_rel = voice_cfg.get("preset", "voices/chaehina.json")
        preset_path = Path(preset_rel) if Path(preset_rel).is_absolute() else (ROOT / preset_rel)
        self.preset = json.loads(preset_path.read_text(encoding="utf-8"))
        self.voice_name = voice_cfg.get("name", preset_path.stem)
        self.pron = load_pronounce(ROOT / self.engine.get("pronounce", "voices/pronounce.json"))
        self.current_emotion: str | None = "idle"
        self.proc: subprocess.Popen | None = None
        self._gen_q: queue.Queue = queue.Queue()
        self._play_q: queue.Queue = queue.Queue()
        self._epoch = 0
        self._pending = 0
        self._lock = threading.Lock()
        self._tmpdir = Path(tempfile.mkdtemp(prefix=f"livechat_{self.mode}_"))
        self.last_latency = None

        self._ensure_server()
        self._register_voice()
        if self.engine.get("warmup", True):
            self._warmup()

        threading.Thread(target=self._gen_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    # ---------- HTTP ----------
    def _get(self, path: str, timeout: float = 3.0) -> bytes:
        return urllib.request.urlopen(self.base + path, timeout=timeout).read()

    def _post(self, path: str, body: dict, timeout: float = 180.0):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        return urllib.request.urlopen(req, timeout=timeout)

    def _alive(self) -> bool:
        try:
            self._get("/health", timeout=2.0)
            return True
        except Exception:
            return False

    def _ensure_server(self):
        if not self._alive():
            py_exe = ROOT / self.engine.get("python_exe", ".venv_tts_xpu/Scripts/python.exe")
            srv_py = ROOT / self.engine.get("server_script", "tools/xpu_tts_server.py")
            if not py_exe.exists():
                raise FileNotFoundError(f"XPU TTS 가상환경이 없습니다: {py_exe}")
            cmd = [
                str(py_exe), "-X", "utf8", str(srv_py),
                "--host", "127.0.0.1", "--port", str(self.port),
                "--preload", self.mode,
            ]
            log_path = self._tmpdir / "xpu-tts-server.log"
            log_f = open(log_path, "wb")
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(ROOT),
                stdout=log_f,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            print(f"[XPU TTS ({self.mode}) 서버 시작 중...]", end="", flush=True)
            for _ in range(180):
                if self._alive():
                    print(" 준비됨", flush=True)
                    break
                if self.proc.poll() is not None:
                    tail = log_path.read_text(encoding="utf-8", errors="replace")[-800:]
                    raise RuntimeError(f"xpu_tts_server 종료됨:\n{tail}")
                time.sleep(0.5)
            else:
                raise RuntimeError(f"xpu_tts_server 응답 시간 초과: {log_path}")
        else:
            # 이미 떠 있으면 선택한 엔진으로 스위치/프리로드 요청
            self._post("/v1/engine/select", {"engine": self.mode}, timeout=180.0).read()

    def _register_voice(self):
        p = self.preset
        ref_rel = p.get("ref_wav", "voices/chaehina_ref_short.wav")
        ref_wav = Path(ref_rel) if Path(ref_rel).is_absolute() else (ROOT / ref_rel)
        pack_json = ROOT / "voices" / "packs" / self.voice_name / "pack.json"
        body = {
            "name": self.voice_name,
            "ref_wav": str(ref_wav.resolve()),
            "ref_text": p.get("ref_text", ""),
            "lang": p.get("lang", "korean"),
            "pack_json": str(pack_json.resolve()) if pack_json.exists() else "",
            "sovits_gpt_Switch": p.get("sovits_gpt_weights", ""),
            "sovits_sovits_Switch": p.get("sovits_weights", ""),
        }
        self._post("/v1/audio/voices", body, timeout=120.0).read()

    # ---------- 합성 ----------
    def _prep_text(self, text: str) -> str:
        for a, b in self.pron:
            text = text.replace(a, b)
        return text.strip()

    def _synth(self, text: str, emotion: str | None = None) -> tuple[np.ndarray, int]:
        body = {
            "engine": self.mode,
            "voice": self.voice_name,
            "input": text,
            "emotion": emotion or "idle",
            "language": self.preset.get("lang", "korean"),
            "speed": float(self.preset.get("final_speed", 1.0)),
        }
        with self._post("/v1/audio/speech", body, timeout=180.0) as r:
            raw = r.read()
        return decode_wav_bytes(raw)

    def _post_fx(self, x: np.ndarray, sr: int, text: str) -> tuple[np.ndarray, int]:
        p = self.preset
        x = vl.trim_pauses(x, sr, p.get("max_pause", 0.28), 0.04)
        if p.get("semitones"):
            x = vl.pitch_shift(x, sr, p["semitones"])
        if p.get("presence"):
            x = vl.presence(x, sr, p.get("presence", 0))
        return x, sr

    def _warmup(self):
        try:
            self._synth("어, 왔냐.", emotion="idle")
        except Exception as e:
            print(f"[XPU TTS 워밍업 건너뜀: {e}]", flush=True)

    def _done(self):
        with self._lock:
            self._pending = max(0, self._pending - 1)

    def _gen_loop(self):
        while True:
            epoch, text, emo, t_in = self._gen_q.get()
            if epoch != self._epoch:
                self._done()
                continue
            try:
                spoken = self._prep_text(text)
                if spoken:
                    raw_x, sr = self._synth(spoken, emotion=emo)
                    x, sr = self._post_fx(raw_x, sr, spoken)
                else:
                    x, sr = None, 24000
            except Exception as e:
                print(f"\n[XPU TTS({self.mode}) 오류: {e}]", flush=True)
                x, sr = None, 24000
            if x is None or epoch != self._epoch:
                self._done()
                continue
            self._play_q.put((epoch, x, sr, t_in))

    def _play_loop(self):
        n = 0
        while True:
            epoch, x, sr, t_in = self._play_q.get()
            if epoch != self._epoch:
                self._done()
                continue
            n += 1
            f = self._tmpdir / f"play{n % 4}.wav"
            vl.save(str(f), x, sr)
            if self.last_latency is None:
                self.last_latency = time.perf_counter() - t_in
            winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC)
            end = time.perf_counter() + len(x) / sr
            while time.perf_counter() < end:
                if epoch != self._epoch:
                    winsound.PlaySound(None, 0)
                    break
                time.sleep(0.02)
            self._done()

    # ---------- 공개 인터페이스 ----------
    def speak(self, text: str):
        if text and text.strip():
            with self._lock:
                if self._pending == 0:
                    self.last_latency = None
                self._pending += 1
            self._gen_q.put((self._epoch, text, self.current_emotion or "idle", time.perf_counter()))

    def stop(self):
        self._epoch += 1
        self.last_latency = None
        winsound.PlaySound(None, 0)

    def wait_idle(self, timeout: float = 120.0):
        t = time.perf_counter() + timeout
        time.sleep(0.25)
        while time.perf_counter() < t and self._pending > 0:
            time.sleep(0.1)
        time.sleep(0.15)

    def close(self):
        self.stop()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
