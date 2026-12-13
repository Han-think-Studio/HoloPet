"""qwentts.cpp tts-server 기반 TTS (목소리 고정 복제, 문장 단위 파이프라인).

흐름: speak(문장) → [생성 스레드] 발음사전 → tts-server(/v1/audio/speech, pcm)
      → 속도 보정 → [재생 스레드] 임시 WAV를 winsound로 재생.
다음 문장 생성과 현재 문장 재생이 겹쳐서 돌아가 지연이 줄어듦.
"""
import base64
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import winsound
from pathlib import Path

import numpy as np

from .base import TTS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import voice_lab as vl  # noqa: E402

SR = 24000

# 신경망 고유 운율 보존 샘플링: 인위적 피치변조(포먼트 왜곡)나 강제 속도평탄화(WSOLA) 대신
# Talker(거시 억양·호흡)와 Sub-talker(미세 음색·숨결) 샘플링 온도 및 감정별 .spk+.rvq ICL로 자연스러운 인간 톤 구현
EMOTION_SAMPLING = {
    "idle":      {"temp": 0.86, "sub_temp": 0.78, "max_pause": 0.48, "presence_delta":  0.0},
    "smile":     {"temp": 0.92, "sub_temp": 0.80, "max_pause": 0.46, "presence_delta":  0.5},
    "tease":     {"temp": 0.94, "sub_temp": 0.80, "max_pause": 0.46, "presence_delta":  0.6},
    "pout":      {"temp": 0.90, "sub_temp": 0.78, "max_pause": 0.58, "presence_delta":  0.2},
    "surprise":  {"temp": 0.95, "sub_temp": 0.82, "max_pause": 0.44, "presence_delta":  0.8},
    "seductive": {"temp": 0.82, "sub_temp": 0.74, "max_pause": 0.68, "presence_delta": -0.4},
}


def load_pronounce(path: Path) -> list:
    if not path.exists():
        return []
    d = json.loads(path.read_text(encoding="utf-8")).get("replace", {})
    return sorted(d.items(), key=lambda kv: -len(kv[0]))


class QwenTTS(TTS):
    def __init__(self, voice_cfg: dict, engine_cfg: dict):
        self.engine = engine_cfg
        self.port = engine_cfg.get("port", 8091)
        self.base = f"http://127.0.0.1:{self.port}"
        preset_path = ROOT / voice_cfg.get("preset", "voices/haru.json")
        self.preset = json.loads(preset_path.read_text(encoding="utf-8"))
        self.voice_name = voice_cfg.get("name", preset_path.stem)
        self.pron = load_pronounce(ROOT / engine_cfg.get("pronounce", "voices/pronounce.json"))
        self.current_emotion: str = "idle"
        self._emo_voices: dict[str, str] = {}
        self.proc = None
        self._gen_q: queue.Queue = queue.Queue()
        self._play_q: queue.Queue = queue.Queue()
        self._epoch = 0  # stop() 때 증가 → 이전 문장들 폐기
        self._pending = 0
        self._lock = threading.Lock()
        self._tmpdir = Path(tempfile.mkdtemp(prefix="livechat_tts_"))
        self._ensure_server()
        self._register_voice()
        self._warmup()
        self.last_latency = None
        self.stream = engine_cfg.get("stream", True)
        if self.stream:
            from .waveout import WaveOutPlayer
            self.player = WaveOutPlayer(SR)
            self._rtf = float(engine_cfg.get("rtf_init", 1.3))  # 생성시간/오디오길이 추정치 (자동 갱신)
            threading.Thread(target=self._stream_loop, daemon=True).start()
        else:
            threading.Thread(target=self._gen_loop, daemon=True).start()
            threading.Thread(target=self._play_loop, daemon=True).start()

    # ---------- 서버 ----------
    def _get(self, path, timeout=2):
        return urllib.request.urlopen(self.base + path, timeout=timeout).read()

    def _post(self, path, body, timeout=120):
        req = urllib.request.Request(self.base + path, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(req, timeout=timeout)

    def _alive(self):
        try:
            self._get("/health")
            return True
        except Exception:
            return False

    def _ensure_server(self):
        if self._alive():
            return
        e = self.engine
        exe = ROOT / e.get("server_exe", "vendor/qwentts.cpp/build/tts-server.exe")
        raw_models = e.get("models_dir", "~/.lmstudio/models/serveurperso/Qwen3-TTS-GGUF")
        models = Path(os.path.expanduser(raw_models))
        if not models.is_absolute():
            models = ROOT / models
        cmd = [str(exe), "--model", str(models / e.get("talker", "qwen-talker-1.7b-base-Q8_0.gguf")),
               "--codec", str(models / e.get("codec", "qwen-tokenizer-12hz-Q8_0.gguf")),
               "--lang", self.preset.get("lang", "korean"), "--port", str(self.port), "--host", "127.0.0.1"]
        log = open(self._tmpdir / "tts-server.log", "wb")
        self.proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        print("[TTS 서버 시작 중...]", end="", flush=True)
        for _ in range(120):
            if self._alive():
                print(" 준비됨")
                return
            if self.proc.poll() is not None:
                break
            time.sleep(0.5)
        raise RuntimeError(f"tts-server 시작 실패. 로그: {self._tmpdir / 'tts-server.log'}")

    def _register_voice(self):
        p = self.preset
        ref_wav = ROOT / p["ref_wav"]
        body = {"name": self.voice_name, "ref_text": p["ref_text"],
                "wav_b64": base64.b64encode(ref_wav.read_bytes()).decode("ascii")}
        self._post("/v1/audio/voices", body, timeout=120).read()
        # 멀티 감정 보이스팩(voices/packs/<voice_name>/pack.json) 로드:
        # master_spk(.spk 화자 고정 벡터) + 감정별 .rvq(신경망 운율·숨소리 코드) 지원으로 음색 이탈 0% + 진짜 인간 감정 억양 구현!
        self._emo_voices = {}
        pack_json = ROOT / "voices" / "packs" / self.voice_name / "pack.json"
        if pack_json.exists():
            try:
                pack = json.loads(pack_json.read_text(encoding="utf-8"))
                emo_refs = pack.get("emotion_refs") or {}
                master_spk_b64 = None
                if pack.get("master_spk") and (ROOT / pack["master_spk"]).exists():
                    master_spk_b64 = base64.b64encode((ROOT / pack["master_spk"]).read_bytes()).decode("ascii")
                registered_by_key: dict[str, str] = {}
                for emo, meta in emo_refs.items():
                    if not meta:
                        continue
                    vname = f"{self.voice_name}__{emo}"
                    rtxt = meta.get("text") or p["ref_text"]
                    rvq_rel = meta.get("rvq")
                    wav_rel = meta.get("wav")
                    if master_spk_b64 and rvq_rel and (ROOT / rvq_rel).exists():
                        rpath = ROOT / rvq_rel
                        ckey = f"rvq:{rpath.resolve()}"
                        if ckey in registered_by_key:
                            self._emo_voices[emo] = registered_by_key[ckey]
                            continue
                        ebody = {
                            "name": vname,
                            "ref_text": rtxt,
                            "spk_b64": master_spk_b64,
                            "rvq_b64": base64.b64encode(rpath.read_bytes()).decode("ascii"),
                        }
                        self._post("/v1/audio/voices", ebody, timeout=120).read()
                        registered_by_key[ckey] = vname
                        self._emo_voices[emo] = vname
                    elif wav_rel and (ROOT / wav_rel).exists():
                        wpath = ROOT / wav_rel
                        ckey = f"wav:{wpath.resolve()}"
                        if ckey in registered_by_key:
                            self._emo_voices[emo] = registered_by_key[ckey]
                            continue
                        ebody = {
                            "name": vname,
                            "ref_text": rtxt,
                            "wav_b64": base64.b64encode(wpath.read_bytes()).decode("ascii"),
                        }
                        self._post("/v1/audio/voices", ebody, timeout=120).read()
                        registered_by_key[ckey] = vname
                        self._emo_voices[emo] = vname
                if self._emo_voices:
                    mode_tag = "화자고정 .spk+.rvq" if master_spk_b64 else "WAV"
                    print(f"[QwenTTS 감정 보이스팩 로드됨 ({mode_tag}): {', '.join(sorted(self._emo_voices))}]", flush=True)
            except Exception as e:
                print(f"[QwenTTS 보이스팩 로드 건너뜀: {e}]", flush=True)

    # ---------- 생성 ----------
    def _prep_text(self, text: str) -> str:
        for a, b in self.pron:
            text = text.replace(a, b)
        return text.strip()

    def _body(self, text: str, emotion: str = "idle") -> dict:
        p = self.preset
        emo = emotion if emotion in EMOTION_SAMPLING else "idle"
        es = EMOTION_SAMPLING[emo]
        vname = self._emo_voices.get(emo, self.voice_name)
        body = {
            "model": "qwen3-tts",
            "input": text,
            "voice": vname,
            "language": p.get("lang", "korean"),
            "response_format": "pcm",
            "seed": int(p.get("seed", -1)),  # -1: 매 문장 자연스러운 인간 미세 억양 변화
            "temperature": float(es["temp"]),
            "subtalker_temperature": float(p.get("sub_temp", es["sub_temp"])),
            "repetition_penalty": float(p.get("rep_pen", 1.06)),
        }
        if emo != "idle":
            body["subtalker_temperature"] = float(es["sub_temp"])
        for k in ("top_k", "top_p"):
            if k in p:
                body[k] = p[k]
        return body

    # ---------- 스트리밍 (생성되는 대로 바로 재생) ----------
    def _mark_latency(self, t_in):
        if self.last_latency is None:
            self.last_latency = time.perf_counter() - t_in

    def _stream_loop(self):
        import re
        chunk_bytes = int(SR * 0.1) * 2          # 0.1초 단위로 받기
        gap = np.zeros(int(SR * 0.12), np.int16).tobytes()  # 문장 사이 짧은 쉼
        while True:
            epoch, text, emo, t_in = self._gen_q.get()
            spoken = self._prep_text(text) if epoch == self._epoch else ""
            if not spoken:
                self._done()
                continue
            # 선버퍼: 생성이 실시간보다 느리면(RTF>1) 끊기지 않게 그만큼 모아뒀다가 재생
            syl = len(re.findall(r"[가-힣]", spoken)) or max(1, len(spoken) // 2)
            est = syl / self.preset.get("sps", 6.1)
            prebuf = min(2.0, max(0.25, est * (1 - 1 / self._rtf))) if self._rtf > 1 else 0.25
            idle = self.player.queued_seconds() < 0.05
            hold = idle
            if hold:
                self.player.pause()
            written, lead, t0 = 0.0, True, time.perf_counter()
            try:
                with self._post("/v1/audio/speech", self._body(spoken, emo)) as r:
                    while epoch == self._epoch:
                        chunk = r.read(chunk_bytes)
                        if not chunk:
                            break
                        if len(chunk) % 2:
                            chunk = chunk[:-1]
                        if lead:  # 앞쪽 무음 건너뛰기
                            a = np.frombuffer(chunk, np.int16)
                            if a.size and np.abs(a).max() < 600:
                                continue
                            lead = False
                            if not idle:
                                self.player.write(gap)
                        self.player.write(chunk)
                        written += len(chunk) / (2 * SR)
                        if hold and written >= prebuf:
                            self.player.resume()
                            hold = False
                            self._mark_latency(t_in)
                        elif not hold and written > 0:
                            self._mark_latency(t_in)
            except Exception as e:
                print(f"\n[TTS 오류: {e}]")
            if hold:
                self.player.resume()
                if written > 0:
                    self._mark_latency(t_in)
            gen_t = time.perf_counter() - t0
            if written > 0.3 and epoch == self._epoch:
                self._rtf = 0.6 * self._rtf + 0.4 * (gen_t / written)
            self._done()

    def _synth(self, text: str, emotion: str = "idle") -> np.ndarray:
        with self._post("/v1/audio/speech", self._body(text, emotion)) as r:
            raw = r.read()
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

    def _post_fx(self, x: np.ndarray, text: str, emotion: str = "idle") -> np.ndarray:
        p = self.preset
        emo = emotion if emotion in EMOTION_SAMPLING else "idle"
        es = EMOTION_SAMPLING[emo]
        # 숨소리·한숨(breath_safe=True)과 말줄임표(...) 여운을 살리되 비정상 긴 정적만 정리
        max_p = max(float(p.get("max_pause", 0.48)), es["max_pause"])
        x = vl.trim_pauses(x, SR, max_p, 0.05, breath_safe=True)
        # preserve_prosody=True(기본)면 신경망이 만든 느린 속삭임·망설임·빠른 장난 템포를 WSOLA로 짓누르지 않음!
        if not p.get("preserve_prosody", True) and p.get("sps"):
            import re
            syl = len(re.findall(r"[가-힣]", text))
            sec = vl.speech_seconds(x, SR)
            if syl and sec:
                speed = p["sps"] * sec / syl
                if p.get("only_speed_up", True):
                    speed = max(1.0, speed)
                speed = float(np.clip(speed, 0.85, 1.32))
                if abs(speed - 1.0) > 0.04:
                    x = vl.wsola(x, speed, SR)
        # 고정 semitones가 명시된 프리셋(마법사 하이톤 등)만 피치 이동, 기본(0)은 포먼트 왜곡 0%!
        semi = float(p.get("semitones", 0))
        if abs(semi) > 0.05:
            x = vl.pitch_shift(x, SR, semi)
        pres = float(p.get("presence", 0)) + es["presence_delta"]
        return vl.presence(x, SR, pres)

    def _done(self):
        with self._lock:
            self._pending = max(0, self._pending - 1)

    def _warmup(self):
        """첫 요청 때 GPU 셰이더 준비로 느린 걸 시작할 때 미리 처리."""
        try:
            self._synth("네.", "idle")
        except Exception:
            pass

    def _gen_loop(self):
        while True:
            epoch, text, emo, t_in = self._gen_q.get()
            if epoch != self._epoch:
                self._done()
                continue
            try:
                spoken = self._prep_text(text)
                x = self._post_fx(self._synth(spoken, emo), spoken, emo) if spoken else None
            except Exception as e:
                print(f"\n[TTS 오류: {e}]")
                x = None
            if x is None or epoch != self._epoch:
                self._done()
                continue
            self._play_q.put((epoch, x, t_in))

    # ---------- 재생 ----------
    def _play_loop(self):
        n = 0
        while True:
            epoch, x, t_in = self._play_q.get()
            if epoch != self._epoch:
                self._done()
                continue
            n += 1
            f = self._tmpdir / f"play{n % 4}.wav"
            vl.save(str(f), x, SR)
            if self.last_latency is None:
                self.last_latency = time.perf_counter() - t_in
            winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC)
            end = time.perf_counter() + len(x) / SR
            while time.perf_counter() < end:
                if epoch != self._epoch:
                    winsound.PlaySound(None, 0)
                    break
                time.sleep(0.02)
            self._done()

    # ---------- 인터페이스 ----------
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
        if self.stream:
            self.player.reset()
        else:
            winsound.PlaySound(None, 0)

    def wait_idle(self, timeout=120):
        """테스트용: 큐가 다 재생될 때까지 대기."""
        t = time.perf_counter() + timeout
        time.sleep(0.3)
        while time.perf_counter() < t and (
                self._pending > 0 or (self.stream and self.player.queued_seconds() > 0.01)):
            time.sleep(0.1)
        time.sleep(0.2)

    def close(self):
        self.stop()
        if self.stream:
            self.player.close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
