"""HoloPet 웹판 (영어). 두 가지 모드:
  local  (기본 배포판): 내 PC 에서만 열리는 1인용. 초대·한도 없음, 내 PC 의 llama-server(:1234) 와 Kokoro 음성.
  invite (호스팅 미리보기): 초대 링크 전용, 가입 없음, 링크별·전체 하루 한도.

실행:  python -m uvicorn webapp.server:app --host 127.0.0.1 --port 8780
설정은 환경변수 또는 저장소 맨 위 .env 파일 (HOLOPET_* 줄만 읽음). .env.web.example 참고.

흐름: 초대 링크(/i/<토큰>) → 쿠키 2개(초대 토큰, 익명 기기 ID) → 나이 확인 → 대화.
대화는 스트리밍 없이 JSON 한 번으로 주고받는다 (Cloudflare 무료 빠른 터널이 SSE를 지원하지 않음).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from livechat.body import BodyState  # noqa: E402
from livechat.records import RecordStore, keywords_of  # noqa: E402
from webapp.llm_adapter import LLMError, make_llm  # noqa: E402
from webapp.safety import AI_NOTICE, CRISIS_REPLY, check_reply, is_crisis  # noqa: E402
from webapp.store import WebStore  # noqa: E402
from webapp import tts_en  # noqa: E402
from livechat.skins import load_theme  # noqa: E402


# ---------------- 설정 ----------------
def _load_dotenv(path: Path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k.startswith("HOLOPET_") and k not in os.environ:
            os.environ[k] = v


_load_dotenv(ROOT / ".env")


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


class Cfg:
    def __init__(self):
        self.mode = _env("HOLOPET_MODE", "invite").strip().lower()
        if self.mode not in ("local", "invite"):
            self.mode = "invite"
        local = self.mode == "local"
        self.base_url = _env("HOLOPET_LLM_BASE_URL", "http://127.0.0.1:1234/v1" if local else "mock")
        self.api_key = _env("HOLOPET_LLM_API_KEY", "")
        self.model = _env("HOLOPET_LLM_MODEL", "")
        self.timeout = float(_env("HOLOPET_LLM_TIMEOUT", "60"))
        self.max_tokens = int(_env("HOLOPET_MAX_TOKENS", "180"))
        self.global_cap = int(_env("HOLOPET_GLOBAL_DAILY_CAP", "1000000" if local else "200"))
        self.default_cap = int(_env("HOLOPET_DEFAULT_INVITE_CAP", "30"))
        self.min_age = int(_env("HOLOPET_MIN_AGE", "13"))
        self.min_gap = float(_env("HOLOPET_MIN_SECONDS_BETWEEN", "0.5" if local else "1.5"))
        self.tts = _env("HOLOPET_TTS", "auto" if local else "off").strip().lower()  # auto | kokoro | off
        self.extract_every = int(_env("HOLOPET_EXTRACT_EVERY", "6"))
        self.data = Path(_env("HOLOPET_WEB_DATA", str(ROOT / "data" / "web")))


cfg = Cfg()
store = WebStore(cfg.data)
llm = make_llm(cfg.base_url, cfg.api_key, cfg.model, cfg.timeout)

CHAR_DIR = Path(__file__).resolve().parent / "characters_en"
CHARS: dict[str, dict] = {}
MODEL_OF: dict[str, str] = {}   # 캐릭터 키 → 3D 모델을 가져올 images/<키> (스킨 팩 look_from 이면 빌린 키)
for _p in sorted(CHAR_DIR.glob("*.json")):
    try:
        _d = json.loads(_p.read_text(encoding="utf-8")).get("data", {})
    except (OSError, ValueError) as _e:
        print(f"[web] 캐릭터 카드 건너뜀 {_p.name}: {_e}", flush=True)
        continue
    if not all(_d.get(f) for f in ("name", "first_mes")):
        continue
    for _f in ("system_prompt", "description", "personality", "scenario", "mes_example"):
        _d.setdefault(_f, "")
    _mk = _d.get("extensions", {}).get("images_from") or _p.stem
    if re.match(r"^[a-z][a-z0-9_]{1,31}$", _mk) and (ROOT / "images" / _mk / "model_pet_rigged.glb").is_file():
        CHARS[_p.stem] = _d
        MODEL_OF[_p.stem] = _mk
VOICES = tts_en.load_voice_map(ROOT)
TTS = tts_en.KokoroTTS(ROOT) if cfg.tts in ("auto", "kokoro") else None

MOODS = {"smile": "smile", "tease": "tease", "pout": "pout", "surprise": "surprise", "calm": "idle"}
_TAG = re.compile(r"^\s*\[(\w+)\]\s*")
_REMEMBER = re.compile(r"(?i)^\s*remember(?: that)?\s*[:,]?\s+(.{3,200})$")
_NICK = re.compile(r"^[A-Za-z0-9 ._'-]{1,24}$")
_FACT_LINE = re.compile(r"^[A-Za-z][^|]{3,118}$")
NOTICE_EVERY = 3 * 3600  # 3시간마다 'AI입니다' 안내 다시

app = FastAPI(title="HoloPet web", docs_url=None, redoc_url=None, openapi_url=None)
WEB = ROOT / "web"
app.mount("/vendor", StaticFiles(directory=str(WEB / "vendor")), name="vendor")
app.mount("/js", StaticFiles(directory=str(WEB / "js")), name="js")

_last_msg: dict[str, float] = {}
_bodies: dict[str, BodyState] = {}
_extracting: set[str] = set()
_mem_lock = threading.Lock()


@app.middleware("http")
async def _headers(request: Request, call_next):
    if cfg.mode == "local":  # 내 PC 전용: 다른 기기에서 들어오면 막는다
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
            return JSONResponse({"detail": "HoloPet runs only on this computer."}, status_code=403)
    resp = await call_next(request)
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"  # 비공개 서비스: 검색에 안 잡히게
    resp.headers["Referrer-Policy"] = "no-referrer"  # 초대 토큰이 다른 사이트로 새지 않게
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


# ---------------- 신원(초대+기기) ----------------
def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


LOCAL_INV = {"id": "localpc000000", "name": "this computer", "daily_cap": 1_000_000}
LOCAL_DEV = "localdevice00000000"


def _who(request: Request, need_age: bool = True) -> tuple[dict, str, dict]:
    if cfg.mode == "local":
        inv, dev = LOCAL_INV, LOCAL_DEV
    else:
        inv = store.check_invite(request.cookies.get("hp_inv"))
        dev = request.cookies.get("hp_dev") or ""
    if not inv or not re.match(r"^[A-Za-z0-9_-]{16,64}$", dev):
        raise HTTPException(401, "This preview is invite-only. Please open your invite link again.")
    meta = store.device_meta(inv["id"], dev)
    if meta.get("blocked"):
        raise HTTPException(403, f"Sorry, HoloPet is only for people {cfg.min_age} or older.")
    if need_age and not meta.get("age_ok"):
        raise HTTPException(428, "age check needed")
    return inv, dev, meta


def _cap(inv: dict) -> int:
    return int(inv.get("daily_cap") or cfg.default_cap)


# ---------------- 페이지 ----------------
LANDING = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HoloPet</title><body style="font-family:system-ui;background:#111827;color:#e5e7eb;display:grid;place-items:center;height:100vh;margin:0">
<div style="max-width:420px;text-align:center"><h1>HoloPet</h1><p>This is a private, invite-only preview.</p>
<p>If you received an invite link, please open it again.</p><p><a style="color:#93c5fd" href="/privacy">Privacy</a></p></div></body></html>"""


@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    if cfg.mode == "local" or store.check_invite(request.cookies.get("hp_inv")):
        return RedirectResponse("/app", status_code=303)
    return HTMLResponse(LANDING)


@app.get("/i/{token}")
def accept_invite(token: str, request: Request):
    if cfg.mode == "local":
        return RedirectResponse("/app", status_code=303)
    inv = store.check_invite(token)
    if not inv:
        return HTMLResponse(LANDING, status_code=404)
    resp = RedirectResponse("/app", status_code=303)  # 주소창에서 토큰을 바로 지움
    kw = dict(max_age=365 * 86400, httponly=True, samesite="lax", secure=_secure(request))
    resp.set_cookie("hp_inv", token, **kw)
    if not re.match(r"^[A-Za-z0-9_-]{16,64}$", request.cookies.get("hp_dev") or ""):
        resp.set_cookie("hp_dev", secrets.token_urlsafe(16), **kw)
    return resp


@app.get("/app")
def app_page(request: Request):
    if cfg.mode != "local" and not store.check_invite(request.cookies.get("hp_inv")):
        return RedirectResponse("/", status_code=303)
    return FileResponse(WEB / "app_en.html", headers={"Cache-Control": "no-store"})


@app.get("/privacy")
def privacy():
    return FileResponse(WEB / "privacy_en.html")


@app.get("/model/{key}.glb")
def model(key: str, request: Request):
    _who(request, need_age=False)
    if key not in CHARS:
        raise HTTPException(404)
    return FileResponse(ROOT / "images" / MODEL_OF[key] / "model_pet_rigged.glb", media_type="model/gltf-binary")


# ---------------- API ----------------
@app.get("/api/me")
def me(request: Request):
    inv, dev, meta = _who(request, need_age=False)
    return {"invite": inv["name"], "age_ok": bool(meta.get("age_ok")), "min_age": cfg.min_age,
            "nickname": meta.get("nickname", ""), "remaining": store.remaining(inv["id"], _cap(inv)),
            "daily_cap": _cap(inv), "ai_notice": AI_NOTICE, "llm": "test mode" if llm.name == "mock" else "live",
            "mode": cfg.mode, "tts_server": bool(TTS and TTS.available()),
            "chars": [{"key": k, "name": d["name"], "first_mes": _fill(d["first_mes"], d, meta),
                       "model": f"/model/{k}.glb", "theme": load_theme(ROOT, k),
                       "voice": tts_en.browser_voice(VOICES, k, d)} for k, d in CHARS.items()]}


@app.post("/api/age")
async def age(request: Request):
    inv, dev, meta = _who(request, need_age=False)
    body = await request.json()
    ok = body.get("old_enough") is True
    store.set_device_meta(inv["id"], dev, age_ok=ok, blocked=not ok,
                          age_checked=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    if not ok:
        raise HTTPException(403, f"Sorry, HoloPet is only for people {cfg.min_age} or older.")
    return {"ok": True}


@app.post("/api/profile")
async def profile(request: Request):
    inv, dev, _ = _who(request)
    nick = str((await request.json()).get("nickname", "")).strip()
    if nick and not _NICK.match(nick):
        raise HTTPException(400, "Use up to 24 letters, numbers or spaces.")
    store.set_device_meta(inv["id"], dev, nickname=nick)
    return {"ok": True, "nickname": nick}


def _records(inv_id: str, dev: str, key: str) -> RecordStore:
    return RecordStore(store.device_dir(inv_id, dev) / key)


def _fill(text: str, card: dict, meta: dict) -> str:
    return (text or "").replace("{{char}}", card["name"]).replace("{{user}}", meta.get("nickname") or "friend")


def _lore(card: dict, recent: str) -> str:
    low = recent.lower()
    hits = [e["content"] for e in card.get("character_book", {}).get("entries", [])
            if any(k.lower() in low for k in e.get("keys", []))]
    return "\n".join(f"- {h}" for h in hits[:4])


def _messages(card: dict, meta: dict, rs: RecordStore, text: str) -> list:
    turns = rs.recent_turns(8)
    recent = " ".join(t["text"] for t in turns[-4:]) + " " + text
    sys_parts = [card["system_prompt"], card["description"], f"Personality: {card['personality']}",
                 f"Scenario: {card['scenario']}"]
    lore = _lore(card, recent)
    if lore:
        sys_parts.append("World notes:\n" + lore)
    facts = rs.select(recent, budget_chars=500)
    if facts:
        sys_parts.append("Things you remember about {{user}}:\n" + facts)
    sys_parts.append("Example:\n" + card["mes_example"].replace("<START>\n", ""))
    msgs = [{"role": "system", "content": _fill("\n\n".join(sys_parts), card, meta)}]
    for t in turns:
        msgs.append({"role": "user" if t["role"] == "user" else "assistant", "content": t["text"]})
    msgs.append({"role": "user", "content": text})
    return msgs


def _body(dev: str, key: str) -> BodyState:
    with _mem_lock:
        b = _bodies.get(dev + key)
        if b is None:
            b = _bodies[dev + key] = BodyState(key)
        return b


def _extract_bg(inv: dict, dev: str, key: str, card: dict, meta: dict):
    """사용자 턴이 extract_every 번 쌓이면 뒤에서 사실을 뽑는다 (한도 1회 소비, 형식 검증·재시도)."""
    tag = dev + key
    rs = _records(inv["id"], dev, key)
    n_user = sum(1 for t in rs.recent_turns(10_000) if t["role"] == "user")
    if cfg.extract_every <= 0 or n_user == 0 or n_user % cfg.extract_every:
        return
    with _mem_lock:
        if tag in _extracting:
            return
        _extracting.add(tag)

    def work():
        try:
            ok, _, _ = store.try_spend(inv["id"], _cap(inv), cfg.global_cap)
            if not ok:
                return
            convo = "\n".join(f"{'User' if t['role'] == 'user' else card['name']}: {t['text']}"
                              for t in rs.recent_turns(cfg.extract_every * 2))
            known = "\n".join(f"- {f['text']}" for f in rs.facts[-15:]) or "(none)"
            prompts = [
                "FACT EXTRACTION. From the chat below, list lasting facts about the user (name, likes, dislikes, plans). "
                "One per line as 'fact sentence | keyword, keyword'. At most 3 lines. Skip facts already known. "
                "If nothing new, write NONE.\n\nKnown:\n" + known,
                "FACT EXTRACTION. Output only lines like: The user likes chamomile tea | chamomile, tea\n"
                "At most 3 lines, no other words. If nothing, write NONE.",
            ]
            for p in prompts:
                try:
                    raw = llm.complete([{"role": "system", "content": p}, {"role": "user", "content": convo}], 120)
                except LLMError:
                    continue
                lines = [ln.strip().lstrip("-*• ").strip() for ln in raw.splitlines() if ln.strip()]
                if lines and lines[0].upper().startswith("NONE"):
                    break
                good = 0
                for ln in lines[:3]:
                    fact, _, keys = ln.partition("|")
                    fact = fact.strip()
                    if not _FACT_LINE.match(fact):
                        continue
                    ks = [k.strip().lower() for k in keys.split(",") if 1 < len(k.strip()) <= 20][:5]
                    rs.add_fact(fact, ks or keywords_of(fact), source="auto")
                    good += 1
                if good:
                    break
        finally:
            with _mem_lock:
                _extracting.discard(tag)

    threading.Thread(target=work, daemon=True).start()


@app.post("/api/chat")
async def chat(request: Request):
    inv, dev, meta = _who(request)
    body = await request.json()
    key = str(body.get("char", ""))
    text = str(body.get("text", "")).strip()
    if key not in CHARS:
        raise HTTPException(400, "Unknown character.")
    if not text or len(text) > 500:
        raise HTTPException(400, "Please write 1 to 500 characters.")
    now = time.time()
    with _mem_lock:
        if now - _last_msg.get(dev, 0) < cfg.min_gap:
            raise HTTPException(429, "Slow down a little, please.")
        _last_msg[dev] = now
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_chat_sync, inv, dev, meta, key, text)


def _chat_sync(inv: dict, dev: str, meta: dict, key: str, text: str) -> dict:
    card = CHARS[key]
    rs = _records(inv["id"], dev, key)
    out = {"notice": None, "crisis": False}
    last_notice = float(meta.get("last_notice", 0))
    if time.time() - last_notice > NOTICE_EVERY:
        out["notice"] = AI_NOTICE
        store.set_device_meta(inv["id"], dev, last_notice=time.time())

    if is_crisis(text):  # 모델을 부르지 않고 정해진 안내만 (기록에도 남기지 않음)
        b = _body(dev, key).update("idle", "")
        return {**out, "reply": CRISIS_REPLY, "emotion": "idle", "body": b, "crisis": True,
                "remaining": store.remaining(inv["id"], _cap(inv))}

    m = _REMEMBER.match(text)
    if m:  # '기억해' 명령은 모델 없이 바로 저장 (한도 안 씀)
        added = rs.add_fact(m.group(1).strip().rstrip("."), source="user")
        reply = "*nods, ears perking up* Got it, I'll remember that." if added else "*tilts head* I already remember that one!"
        rs.append_turn("user", text)
        rs.append_turn("assistant", reply)
        b = _body(dev, key).update("smile", reply)
        return {**out, "reply": reply, "emotion": "smile", "body": b,
                "remaining": store.remaining(inv["id"], _cap(inv))}

    ok, why, remaining = store.try_spend(inv["id"], _cap(inv), cfg.global_cap)
    if not ok:
        msg = ("HoloPet has reached today's chat limit for everyone. Please come back tomorrow."
               if why == "global" else "You've used today's chats for this invite. Please come back tomorrow.")
        raise HTTPException(429, msg)
    try:
        raw = llm.complete(_messages(card, meta, rs, text), cfg.max_tokens)
    except LLMError as e:
        print(f"[web] LLM 오류: {e}", flush=True)
        store.refund(inv["id"])  # 실패한 건 한도에서 되돌림
        if cfg.mode == "local":
            raise HTTPException(502, "Your pet can't reach its brain (the local model). "
                                     "Run 'Get Models.bat' once, then restart HoloPet.")
        raise HTTPException(502, "Your pet is napping right now. Please try again in a minute.")
    mt = _TAG.match(raw)
    mood = MOODS.get(mt.group(1).lower(), "idle") if mt else "idle"
    reply = check_reply(_TAG.sub("", raw, count=1).strip()) or "*tilts head*"
    crisis = reply is CRISIS_REPLY
    if not crisis:
        rs.append_turn("user", text)
        rs.append_turn("assistant", reply)
        _extract_bg(inv, dev, key, card, meta)
    b = _body(dev, key).update(mood, reply)
    return {**out, "reply": reply, "emotion": mood, "body": b, "crisis": crisis, "remaining": remaining}


@app.get("/api/history")
def history(request: Request, char: str):
    inv, dev, _ = _who(request)
    if char not in CHARS:
        raise HTTPException(400)
    return {"turns": [{"role": t["role"], "text": t["text"]} for t in _records(inv["id"], dev, char).recent_turns(30)]}


@app.get("/api/memory")
def memory(request: Request):
    inv, dev, _ = _who(request)
    out = {}
    for k in CHARS:
        d = store.device_dir(inv["id"], dev) / k
        if d.exists():
            out[k] = [f["text"] for f in RecordStore(d).facts]
    return {"facts": out}


@app.delete("/api/memory")
def forget(request: Request):
    inv, dev, _ = _who(request)
    store.wipe_device(inv["id"], dev)
    with _mem_lock:
        for k in list(_bodies):
            if k.startswith(dev):
                del _bodies[k]
    return {"ok": True}


@app.post("/api/tts")
async def tts(request: Request):
    _who(request)
    if not (TTS and TTS.available()):
        raise HTTPException(404, "No local voice engine. The browser voice is used instead.")
    body = await request.json()
    key = str(body.get("char", ""))
    if key not in CHARS:
        raise HTTPException(400, "Unknown character.")
    text = tts_en.speakable(str(body.get("text", "")))
    if not text:
        raise HTTPException(400, "Nothing to say.")
    from starlette.concurrency import run_in_threadpool
    v = tts_en.kokoro_voice(VOICES, key, CHARS[key])
    try:
        wav = await run_in_threadpool(TTS.synth, text, v["voice"], v["speed"])
    except Exception as e:  # noqa: BLE001
        print(f"[web] 음성 오류: {e}", flush=True)
        raise HTTPException(503, "The voice engine had a problem. The browser voice is used instead.")
    from fastapi.responses import Response
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/healthz")
def healthz():
    return JSONResponse({"ok": True, "mode": cfg.mode, "chars": list(CHARS),
                         "llm": "mock" if llm.name == "mock" else "live",
                         "tts": "kokoro" if (TTS and TTS.available()) else "browser"})
