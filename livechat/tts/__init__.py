from .base import TTS, NullTTS


def make_tts(engine: str, voice_cfg: dict, engine_cfg: dict | None = None) -> TTS:
    engine_cfg = engine_cfg or {}
    if engine == "qwentts":
        from .qwentts import QwenTTS
        return QwenTTS(voice_cfg.get("qwentts", voice_cfg), engine_cfg.get("qwentts", {}))
    if engine in ("cosyvoice", "gptsovits"):
        from .xpu_tts import XpuTTS
        v_sub = voice_cfg.get(engine) or voice_cfg.get("qwentts") or voice_cfg
        e_sub = {**engine_cfg.get("xpu", {}), **engine_cfg.get(engine, {})}
        return XpuTTS(engine, v_sub, e_sub)
    if engine == "sapi":
        from .sapi import SapiTTS
        return SapiTTS(voice_cfg.get("sapi", voice_cfg))
    return NullTTS()
