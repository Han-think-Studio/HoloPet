"""웹 채팅 화면 서버 (FastAPI). 실행: python -m livechat.web  →  http://127.0.0.1:8765

- 대화: POST /api/chat  (응답은 SSE 스트림: token / audio / emotion / stage / done)
- 상태: GET /api/state, 설정 변경: POST /api/config
- 캐릭터셋 규격: [자세 × 의상 5단계] 2차원 매트릭스 + 4모음·반눈 립싱크 + 성인·체위 2.5D 리듬 스탠스 지원
"""
import atexit
import base64
import json
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .app import ROOT, Bot, load_config
from .llm import LLMError

if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

app = FastAPI()
app.mount("/img", StaticFiles(directory=str(ROOT / "images")), name="img")
if (ROOT / "web" / "vendor").is_dir():
    app.mount("/vendor", StaticFiles(directory=str(ROOT / "web" / "vendor")), name="vendor")
if (ROOT / "web" / "js").is_dir():
    app.mount("/js", StaticFiles(directory=str(ROOT / "web" / "js")), name="js")
WEB = ROOT / "web"

_lock = threading.Lock()
_events: "queue.Queue | None" = None
cfg = load_config()
tts_engine = cfg["tts"].get("engine", "qwentts")
cfg["tts"]["enabled"] = False
_web = cfg.get("web", {})
if _web.get("backend"):
    cfg["backend"] = _web["backend"]
import os as _os
_env_char = (_os.environ.get("LIVECHAT_CHAR") or "").strip()
bot = Bot(cfg, _env_char or _web.get("character") or None)
web_tts = None
tts_on = True
_llama_proc: "subprocess.Popen | None" = None


def _llm_alive(endpoint: str) -> bool:
    try:
        urllib.request.urlopen(endpoint.rstrip("/") + "/models", timeout=1.5).read()
        return True
    except Exception:
        return False


def _stop_llama_server():
    global _llama_proc
    if _llama_proc is not None:
        try:
            _llama_proc.terminate()
            _llama_proc.wait(timeout=3)
        except Exception:
            try:
                _llama_proc.kill()
            except Exception:
                pass
        _llama_proc = None


atexit.register(_stop_llama_server)


def _ensure_llama_server():
    """외부 LLM 서버(LM Studio 등)가 꺼져 있으면 Vulkan llama-server.exe를 자동 기동하고 준비될 때까지 대기."""
    global _llama_proc
    if bot.backend != "lmstudio":
        return
    ep = cfg.get("endpoint", "http://127.0.0.1:1234/v1")
    if _llm_alive(ep):
        print(f"      LLM 서버 이미 실행 중 ({ep})")
        return
    ls = cfg.get("llama_server") or {}
    if not ls.get("auto_start"):
        return
    def _resolve_path(raw: str) -> Path:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = ROOT / p
        return p

    exe = _resolve_path(ls.get("exe", "bin/llama/llama-server.exe"))
    if not exe.is_file():
        local_exe = ROOT / "bin" / "llama" / "llama-server.exe"
        if local_exe.is_file():
            exe = local_exe
        else:
            cands = sorted(Path.home().glob(".lmstudio/extensions/backends/*vulkan*/llama-server.exe"))
            if cands:
                exe = cands[-1]
    model_path = _resolve_path(ls.get("model_path", ""))
    if not model_path.is_file():
        # 설정의 GGUF가 없으면 models/llm 안의 첫 GGUF로 대체 (새로 받은 폴더 대비)
        ggufs = sorted((ROOT / "models" / "llm").glob("*.gguf")) if (ROOT / "models" / "llm").is_dir() else []
        if ggufs:
            print(f"      [안내] 설정의 모델 파일이 없어 {ggufs[0].name} 으로 대신 켭니다")
            model_path = ggufs[0]
    if not exe.is_file() or not model_path.is_file():
        print(f"      [안내] llama-server 또는 GGUF 경로 없음: {exe} / {model_path}")
        return
    port = int(ls.get("port", 1234))
    ctx = int(ls.get("ctx_size", 8192))
    ngl = int(ls.get("n_gpu_layers", 99))
    alias = ls.get("alias") or bot.chat_cfg.get("model") or model_path.stem
    cmd = [
        str(exe),
        "-m", str(model_path),
        "--alias", str(alias),
        "--host", "127.0.0.1",
        "--port", str(port),
        "-c", str(ctx),
        "-ngl", str(ngl),
        "--reasoning", "off",
        "--reasoning-budget", "0",
    ]
    print(f"      [Vulkan llama.cpp 자동 기동 중...] {model_path.name} (포트 {port})")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    _llama_proc = subprocess.Popen(
        cmd,
        cwd=str(exe.parent),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    health_url = f"http://127.0.0.1:{port}/health"
    for _ in range(180):
        if _llama_proc.poll() is not None:
            print(f"      [오류] llama-server가 예기치 않게 종료됨 (code={_llama_proc.returncode})")
            _llama_proc = None
            return
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as r:
                if r.status == 200:
                    print("      Vulkan llama.cpp 준비 완료!")
                    return
        except Exception:
            pass
        if _llm_alive(ep):
            print("      Vulkan llama.cpp 준비 완료!")
            return
        time.sleep(0.5)
    print("      [경고] llama-server 준비 대기 시간 초과")

TTS_ENGINES = [
    {"id": "qwentts", "label": "Qwen3 1.7B (Vulkan)"},
    {"id": "cosyvoice", "label": "CosyVoice 2 (XPU)"},
    {"id": "gptsovits", "label": "GPT-SoVITS v4 48kHz (XPU)"},
]


def _available_tts_engines() -> list:
    """설치된 엔진만 보여줌. XPU 엔진은 보조 서버 스크립트가 있어야 선택지에 나옴."""
    xpu_cfg = cfg["tts"].get("xpu", {})
    xpu_ok = (ROOT / xpu_cfg.get("server_script", "tools/xpu_tts_server.py")).is_file()
    return [e for e in TTS_ENGINES if e["id"] == "qwentts" or xpu_ok]


def _emit(kind, **data):
    if _events is not None:
        _events.put({"t": kind, **data})


def _make_tts():
    global web_tts
    if web_tts:
        web_tts.close()
        web_tts = None
    if not tts_on:
        return
    try:
        sink = lambda wav: _emit("audio", b64=base64.b64encode(wav).decode("ascii"))  # noqa: E731
        if tts_engine in ("cosyvoice", "gptsovits"):
            from .tts.web_sink import WebXpuTTS
            v_sub = bot.char.tts.get(tts_engine) or bot.char.tts.get("qwentts", {})
            e_sub = {**cfg["tts"].get("xpu", {}), **cfg["tts"].get(tts_engine, {})}
            web_tts = WebXpuTTS(tts_engine, v_sub, e_sub, sink=sink)
        else:
            from .tts.web_sink import WebQwenTTS
            web_tts = WebQwenTTS(bot.char.tts.get("qwentts", {}), cfg["tts"].get("qwentts", {}), sink=sink)
    except Exception as e:
        print(f"[TTS({tts_engine}) 시작 실패: {e}] → 글자만 표시")
        web_tts = None


_emo_sent = {"v": False}


def _on_token(piece):
    if not _emo_sent["v"] and bot.last_emotion:
        _emo_sent["v"] = True
        _emit("emotion", v=bot.last_emotion)
    _emit("token", v=piece)


bot.on_token = _on_token


# ---------- 캐릭터셋 로더 ([자세 × 의상] 매트릭스 + 성인·체위 스탠스 완벽 호환) ----------
def sprite_set(key: str) -> dict:
    import char_set_builder as csb

    base = ROOT / "images" / key
    sp = base / "sprites"
    url = lambda p: "/img/" + p.relative_to(ROOT / "images").as_posix()  # noqa: E731
    ver = lambda p: url(p) + f"?v={int(p.stat().st_mtime)}"  # noqa: E731

    vis_path = ROOT / "characters" / f"{key}_visual.json"
    vv = json.loads(vis_path.read_text(encoding="utf-8")) if vis_path.exists() else {}
    pk = vv.get("pack") or {}
    bg_labels = {b["id"].split("_", 1)[-1]: b.get("label", "") for b in pk.get("backgrounds", []) if b.get("id")}
    prop_labels = {p["id"]: p.get("label", "") for p in pk.get("props", []) if p.get("id")}

    shared = ROOT / "images" / "_shared"
    bg_dir = base / "backgrounds" if (base / "backgrounds").exists() and any((base / "backgrounds").glob("*.png")) else shared / "backgrounds"
    bgs = {p.stem.split("_", 1)[1] if "_" in p.stem else p.stem: ver(p) for p in sorted(bg_dir.glob("*.png"))} if bg_dir.exists() else {}

    prop_dir = sp / "props" if (sp / "props").exists() and any((sp / "props").glob("*.png")) else shared / "sprites" / "props"
    props = {p.stem: ver(p) for p in sorted(prop_dir.glob("*.png"))} if prop_dir.exists() else {}

    hd = base / "head"
    sp_mat = sp / "matrix"
    fullbody = None

    # 신규 정식 캐릭터셋(sprites/matrix/ 또는 sprites/02_full_body.png) 탐색
    default_body = (sp_mat / "stand__signature.png") if (sp_mat / "stand__signature.png").exists() else (sp / Path(pk.get("base", "02_full_body.png")).name)
    default_bm = (sp_mat / "stand__signature_bm.png") if (sp_mat / "stand__signature_bm.png").exists() else (sp / "_bodymask.png")

    if default_body.is_file() and (hd / "_rig.json").exists() and (hd / "_masks.png").exists() and default_bm.is_file():
        main_rig = json.loads((hd / "_rig.json").read_text(encoding="utf-8"))

        # 1) [자세 × 의상] 2차원 매트릭스 구성
        matrix: dict[str, dict[str, dict]] = {}
        avail_outfits = set()
        avail_stances = set()
        if sp_mat.exists():
            for png in sorted(sp_mat.glob("*.png")):
                if png.name.endswith("_bm.png") or "__" not in png.stem:
                    continue
                st_id, of_id = png.stem.split("__", 1)
                bm = sp_mat / f"{png.stem}_bm.png"
                matrix.setdefault(st_id, {})[of_id] = {
                    "body": ver(png),
                    "bodymask": ver(bm if bm.exists() else default_bm),
                }
                avail_stances.add(st_id)
                avail_outfits.add(of_id)
        if "stand" not in matrix:
            matrix["stand"] = {"signature": {"body": ver(default_body), "bodymask": ver(default_bm)}}
            avail_stances.add("stand")
            avail_outfits.add("signature")

        char_outfits = csb.outfit_stages_for(vv)
        char_stances = csb.stances_for(vv)
        outfit_defs = [{"id": o["id"], "label": o["label"]} for o in char_outfits if o["id"] in avail_outfits or o["id"] == "signature"]
        stance_defs = {}
        sp_st_root = sp / "stances"
        for s in char_stances:
            sid = s["id"]
            if sid not in avail_stances and sid != "stand":
                continue
            if sid == "stand":
                stance_defs[sid] = {"label": s["label"], "has_outfits": True, "rig": main_rig, "headmask": ver(hd / "_masks.png"), "base": None, "mouth": {}}
            else:
                sd = sp_st_root / sid
                srig = json.loads((sd / "_rig.json").read_text(encoding="utf-8")) if (sd / "_rig.json").exists() else main_rig
                shm = ver(sd / "_masks.png") if (sd / "_masks.png").exists() else None
                sbase = ver(sd / "base.png") if (sd / "base.png").exists() else None
                smouth = {mp.stem.split("_", 1)[1]: ver(mp) for mp in sorted((sd / "mouth").glob("*.png"))} if (sd / "mouth").exists() else {}
                stance_defs[sid] = {
                    "label": s["label"],
                    "has_outfits": s["has_outfits"],
                    "rig": srig,
                    "headmask": shm,
                    "base": sbase,
                    "mouth": smouth,
                }

        # 2) 성인·체위 + 자유 커스텀 스탠스 목록
        adult_defs = {}
        ad_meta = {a["id"]: a for a in csb.adult_stances_for(vv)}
        if (base / "adult").exists():
            for ap in sorted((base / "adult").glob("*.png")):
                aid = ap.stem
                am = ad_meta.get(aid, {})
                adult_defs[aid] = {
                    "label": am.get("label", "🔥 " + aid),
                    "stage": am.get("stage", "sex"),
                    "rhythm": float(am.get("rhythm", 0.75)),
                    "body": ver(ap),
                    "bodymask": ver(default_bm),
                }
        cu_meta = {c["id"]: c for c in csb.custom_slots_for(vv)}
        if (base / "custom").exists():
            for cp in sorted((base / "custom").glob("*.png")):
                cid = cp.stem
                cm = cu_meta.get(cid, {})
                sp_cp = sp / "custom" / cp.name
                sp_bm = sp / "custom" / f"{cid}_bm.png"
                use_cut = bool(cm.get("cutout", True)) and sp_cp.exists()
                adult_defs[f"custom__{cid}"] = {
                    "label": "🎨 " + cm.get("label", cid),
                    "stage": "custom",
                    "rhythm": float(cm.get("rhythm", 0.0)),
                    "full_scene": not use_cut,
                    "body": ver(sp_cp if use_cut else cp),
                    "bodymask": ver(sp_bm if (use_cut and sp_bm.exists()) else default_bm),
                }

        idle_map = {p.stem[2:]: ver(p) for p in sorted((hd / "idle").glob("i_*.png"))} if (hd / "idle").exists() else {}
        if not idle_map and (hd / "base.png").exists():
            idle_map["neutral"] = ver(hd / "base.png")

        fullbody = {
            "body": ver(default_body),
            "rig": main_rig,
            "headmask": ver(hd / "_masks.png"),
            "bodymask": ver(default_bm),
            "expression": {p.stem.split("_", 1)[1]: ver(p) for p in sorted((hd / "expression").glob("*.png"))} if (hd / "expression").exists() else {},
            "mouth": {p.stem.split("_", 1)[1]: ver(p) for p in sorted((hd / "mouth").glob("*.png"))} if (hd / "mouth").exists() else {},
            "idles": idle_map,
            "talk": {},
            "matrix": matrix,
            "outfit_defs": outfit_defs,
            "stances": stance_defs,
            "adults": adult_defs,
        }

    fg_defs = {}
    fg_meta = {f["id"]: f for f in csb.foregrounds_for(vv)}
    sp_fg_dir = sp / "foregrounds"
    if sp_fg_dir.exists():
        for fp in sorted(sp_fg_dir.glob("*.png")):
            fm = fg_meta.get(fp.stem, {})
            fg_defs[fp.stem] = {
                "url": ver(fp),
                "label": fm.get("label", fp.stem),
                "stance_bind": fm.get("stance_bind", ""),
                "spot": fm.get("spot", "left:0;right:0;bottom:0;width:100%;height:25%"),
            }

    vid_defs = {}
    vid_dir = base / "videos"
    if vid_dir.exists():
        for vp in sorted(list(vid_dir.glob("*.mp4")) + list(vid_dir.glob("*.webm"))):
            vid_defs[vp.stem] = {"url": ver(vp), "label": "🎬 " + vp.stem}

    idle_fallback = ver(base / "master" / "portrait.png") if (base / "master" / "portrait.png").exists() else (fullbody["body"] if fullbody else None)
    return {
        "idle": idle_fallback,
        "expression": {}, "mouth": {},
        "backgrounds": bgs, "bg_labels": bg_labels,
        "foregrounds": fg_defs,
        "videos": vid_defs,
        "talk": {}, "idles": {},
        "props": props, "prop_labels": prop_labels,
        "masks": None, "rig": None,
        "fullbody": fullbody,
    }


# ---------- 감정 & 무대·의상·성인체위 자동 연출 ----------
EMO_RULES = [
    ("pout", r"질투|흥[.!, ~]|삐졌|섭섭|서운|누구야|다른 여자|보지 마|치[.! ]|짜증|귀 빨개|얼굴 빨개|크르릉"),
    ("surprise", r"어머|깜짝|정말\?|진짜\?|뭐\?|헉|놀랐|갑자기 왜|미쳤어\?|히익|파르르"),
    ("seductive", r"가까이|옆에 누워|안아|키스|입술|오늘 밤|만져|속삭|참기 힘들|안 보낼 거|셔터 내|위층|침대|숨결|뜨거|벗|넣|하아|으응|골골|음냐"),
    ("tease", r"귀엽|놀리|장난|윙크|후훗|흐음|날강도|부려먹|입만 살|피식|비웃|약올|콩~|냐하"),
    ("smile", r"좋아|고마워|행복|ㅎㅎ|하하|다행|반가|웃|맥주 까|잘했어|살랑"),
]

STAGE_RULES = [
    # 일상 공간·자세 전환 + 귀/꼬리 쓰다듬기 밀착 반응 (현재 입힌 의상 단계는 그대로 유지!)
    ({"bg": "repair_shop", "stance": "lean_workbench"}, r"기판|납땜|인두기|드라이버|작업대|수리|회로|카운터|공방|귀 쓰다듬|귀 만|귀 뒤|꼬리 쓰다듬|꼬리 만|턱 밑|쓰담쓰담"),
    ({"bg": "repair_shop", "stance": "sit_sofa", "prop_on": "beer_can"}, r"맥주|소파|앉아서 쉬|한잔|허브차|차 한잔|테이블에 앉"),
    ({"bg": "loft_bedroom", "stance": "lie_bed", "tint": "night"}, r"2층|위층|다락|침대에 누|옆에 누워|자고 가|침실"),
    ({"bg": "neon_alley", "rain": True, "tint": "night"}, r"골목|셔터 밖|비 오는 거리|우산|거리로 나|산책"),
    ({"bg": "cyber_bar", "tint": "night"}, r"바에 가|술집|칵테일|지하 바|라운지|발코니|테라스|옥상|별빛"),
    # 의상 단계 전환 (현재 자세 위에서 그대로 의상만 바뀜!)
    ({"outfit": "casual_loft"}, r"편한 옷|탱크탑|잠옷|실내복"),
    ({"outfit": "sheer_shirt"}, r"셔츠만|와이셔츠|시스루|비치는 셔츠"),
    ({"outfit": "lingerie_harness"}, r"하네스|레이스 속옷|란제리"),
    ({"outfit": "nude"}, r"다 벗|알몸|전부 벗|실오라기|완전 탈의"),
    # 성인·체위 라이브 스탠스 자동 연동
    ({"adult": "adult_02_kiss_lap", "bg": "loft_bedroom", "tint": "night"}, r"무릎 위에 앉아 키스|깊게 키스|혀를 섞"),
    ({"adult": "adult_03_finger_lick"}, r"손가락 핥|손가락 빨"),
    ({"adult": "adult_04_shaft_lick"}, r"기둥을 핥|끝을 핥|고환"),
    ({"adult": "adult_05_blowjob_pov"}, r"입으로 해|펠라|빨아줘|삼켜"),
    ({"adult": "adult_06_paizuri"}, r"가슴으로 끼|파이즈리|가슴 사이에"),
    ({"adult": "adult_07_missionary_wrist", "bg": "loft_bedroom", "tint": "night"}, r"정상위|손목 잡|위에서 덮|눕혀놓고"),
    ({"adult": "adult_08_cowgirl", "bg": "loft_bedroom", "tint": "night"}, r"기승위|네가 위로|위에 올라타|허리 흔들"),
    ({"adult": "adult_09_bear_prone", "bg": "loft_bedroom", "tint": "night"}, r"뒤로 돌아|엎드려|후배위|엉덩이 들|곰자세"),
    ({"adult": "adult_10_spoon", "bg": "loft_bedroom", "tint": "night"}, r"뒤에서 껴안고|옆으로 누워서 넣|스푼"),
    ({"adult": "adult_11_afterglow", "bg": "loft_bedroom", "tint": "night"}, r"사정했|끝나고 지쳐|여운|땀 닦"),
]


def guess_emotion(text: str) -> str:
    for emo, pat in EMO_RULES:
        if re.search(pat, text):
            return emo
    return "smile"


def _resolve_char_bg(semantic_bg: str, char_key: str) -> str | None:
    """채힌아는 기존 배경 ID를 그대로 쓰고, 2호·3호 신규 캐릭터(퍼리/수인 등)는 실제 보유한 배경 ID로 자동 매핑."""
    bg_dir = ROOT / "images" / char_key / "backgrounds"
    if not bg_dir.exists():
        return semantic_bg
    avail = [p.stem.split("_", 1)[1] if "_" in p.stem else p.stem for p in sorted(bg_dir.glob("*.png"))]
    if not avail or semantic_bg in avail:
        return semantic_bg
    hints = {
        "repair_shop": ("guild", "atelier", "work", "studio", "cafe", "pilates"),
        "loft_bedroom": ("bed", "attic", "cabin", "room"),
        "neon_alley": ("street", "alley", "village", "river"),
        "cyber_bar": ("lounge", "bar", "balcony", "rooftop", "bath"),
    }.get(semantic_bg, ())
    for h in hints:
        for a in avail:
            if h in a:
                return a
    return avail[0]


def guess_stage(user_text: str, reply_text: str) -> dict:
    combined = f"{user_text} {reply_text}"
    out = {}
    for cue, pat in STAGE_RULES:
        if re.search(pat, combined):
            out.update(cue)
    if "bg" in out:
        mapped = _resolve_char_bg(out["bg"], _ik())
        if mapped:
            out["bg"] = mapped
    return out


def _ik() -> str:
    """지금 캐릭터의 그림 폴더 키. 자기 폴더가 없으면 카드의 images_from을 쓴다."""
    k = bot.char.key
    if (ROOT / "images" / k).is_dir() or not getattr(bot.char, "images_from", ""):
        return k
    return bot.char.images_from


# ---------- API ----------
@app.get("/")
def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/state")
def state():
    chars = sorted(p.stem for p in (ROOT / "characters").glob("*.json")
                   if not p.stem.endswith("_visual") and "custom" not in p.stem and not p.stem.startswith("_"))
    first = bot.char.fill(bot.char.first_mes) if bot.char.first_mes else ""
    _m3d_dir = ROOT / "images" / _ik() / "motions"
    _m2d_dir = ROOT / "images" / _ik() / "motions_2d"
    motions_3d = {p.stem: f"/img/{_ik()}/motions/{p.name}" for p in sorted(_m3d_dir.glob("*.glb"))} if _m3d_dir.is_dir() else {}
    motions_2d = {p.stem: f"/img/{_ik()}/motions_2d/{p.name}" for p in sorted(_m2d_dir.glob("*.webm"))} if _m2d_dir.is_dir() else {}
    return {"char": bot.char.key, "name": bot.char.name, "chars": chars, "backend": bot.backend,
            "endpoint": bot.cfg.get("endpoint", "http://127.0.0.1:1234/v1"),
            "api_key_set": bool(bot.cfg.get("api_key")),
            "pause_sec": float(bot.cfg.get("speech", {}).get("pause_sec", 0.52)),
            "model": bot.chat_cfg["model"], "tts": tts_on and web_tts is not None,
            "tts_engine": tts_engine, "tts_engines": _available_tts_engines(),
            "tts_browser_fallback": bool(tts_on and web_tts is None and cfg["tts"].get("browser_fallback", True)),
            "first_mes": first, "user": bot.char.user_name, "sprites": sprite_set(_ik()),
            "has_3d": (ROOT / "images" / _ik() / "model.glb").is_file() or bool(motions_3d),
            "model_3d": f"/img/{_ik()}/model.glb",
            "model_3d_pet": f"/img/{_ik()}/model_pet.glb" if (ROOT / "images" / _ik() / "model_pet.glb").is_file() else f"/img/{_ik()}/model.glb",
            "model_3d_rig": f"/img/{_ik()}/model_pet_rigged.glb" if (ROOT / "images" / _ik() / "model_pet_rigged.glb").is_file() else None,
            "motions_3d": motions_3d,
            "motions_2d": motions_2d,
            "body": bot.body.payload()}


@app.get("/api/records")
def records_list():
    """레코드 장기기억: 지금 캐릭터가 기억하는 사실 목록과 기록 개수."""
    r = bot.records
    return {"char": bot.char.key, "enabled": r.enabled, "turns": r.turn_count,
            "facts": [{"id": f.get("id"), "text": f.get("text"), "keys": f.get("keys", []),
                       "source": f.get("source"), "ts": f.get("ts")} for f in r.facts]}


@app.post("/api/llm/test")
async def llm_test(req: Request):
    from .llm import LMStudioClient
    body = await req.json()
    ep = str(body.get("endpoint") or bot.cfg.get("endpoint", "")).strip().rstrip("/")
    key = str(body.get("api_key") or bot.cfg.get("api_key", "")).strip()
    if not ep:
        return JSONResponse({"error": "Endpoint URL을 입력하세요."}, status_code=400)
    try:
        models = LMStudioClient(ep, api_key=key).list_models()
        return {"ok": True, "endpoint": ep, "models": models}
    except LLMError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


def _persist_cfg_patch(patch: dict):
    cp = ROOT / "config.json"
    if not cp.exists():
        return
    try:
        disk = json.loads(cp.read_text(encoding="utf-8"))
        for k, v in patch.items():
            if isinstance(v, dict) and isinstance(disk.get(k), dict):
                disk[k].update(v)
            else:
                disk[k] = v
        cp.write_text(json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


@app.post("/api/config")
async def config(req: Request):
    global tts_on, tts_engine
    body = await req.json()
    with _lock:
        try:
            disk_patch = {}
            if "endpoint" in body and str(body["endpoint"]).strip():
                ep = str(body["endpoint"]).strip().rstrip("/")
                bot.cfg["endpoint"] = ep
                disk_patch["endpoint"] = ep
            if "api_key" in body and body["api_key"] is not None:
                key = str(body["api_key"]).strip()
                bot.cfg["api_key"] = key
                disk_patch["api_key"] = key
            if "model" in body and str(body["model"]).strip():
                mdl = str(body["model"]).strip()
                bot.cfg.setdefault("chat", {})["model"] = mdl
                bot.cfg.setdefault("helper", {})["model"] = mdl
                if bot.backend != "claude":
                    bot.chat_cfg["model"] = mdl
                    bot.helper_cfg["model"] = mdl
                disk_patch["chat"] = {"model": mdl}
                disk_patch["helper"] = {"model": mdl}
            if "pause_sec" in body:
                ps = max(0.05, min(2.0, float(body["pause_sec"])))
                bot.cfg.setdefault("speech", {})["pause_sec"] = ps
                disk_patch["speech"] = {"pause_sec": ps}
            if "backend" in body:
                bot.set_backend(body["backend"])
                disk_patch["backend"] = body["backend"]
                disk_patch["web"] = {"backend": body["backend"]}
            elif ("endpoint" in body or "api_key" in body) and bot.backend != "claude":
                bot.set_backend("lmstudio")
            if disk_patch:
                _persist_cfg_patch(disk_patch)
            need_remake_tts = False
            if "char" in body and body["char"] != bot.char.key:
                bot.load_character(body["char"])
                need_remake_tts = True
            if "tts_engine" in body and body["tts_engine"] in ("qwentts", "cosyvoice", "gptsovits"):
                if body["tts_engine"] != tts_engine:
                    tts_engine = body["tts_engine"]
                    bot.cfg.setdefault("tts", {})["engine"] = tts_engine
                    _persist_cfg_patch({"tts": {"engine": tts_engine}})
                    need_remake_tts = True
            if "tts" in body and bool(body["tts"]) != tts_on:
                tts_on = bool(body["tts"])
                need_remake_tts = True
            if need_remake_tts:
                _make_tts()
            if body.get("reset"):
                bot.memory.reset()
        except (LLMError, FileNotFoundError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
    return state()


@app.post("/api/chat")
async def chat(req: Request):
    text = (await req.json()).get("text", "").strip()
    if not text:
        return JSONResponse({"error": "빈 입력"}, status_code=400)

    def gen():
        global _events
        if not _lock.acquire(timeout=1):
            yield f"data: {json.dumps({'t': 'error', 'v': '이전 대답을 만드는 중이에요'}, ensure_ascii=False)}\n\n"
            return
        q: queue.Queue = queue.Queue()
        _events = q
        done = threading.Event()

        def work():
            try:
                orig = bot.tts
                bot.tts = web_tts
                reply = bot.reply(text)
                bot.tts = orig
                emo = bot.last_emotion or guess_emotion(reply)
                if not _emo_sent["v"]:
                    q.put({"t": "emotion", "v": emo})
                q.put({"t": "body", "v": bot.body.update(emo, reply)})
                stage_cue = guess_stage(text, reply)
                if stage_cue:
                    q.put({"t": "stage", "v": stage_cue})
                if web_tts:
                    web_tts.wait_idle(timeout=180)
            except LLMError as e:
                q.put({"t": "error", "v": str(e)})
            except Exception as e:
                q.put({"t": "error", "v": f"오류: {e}"})
            finally:
                q.put({"t": "done", "stats": bot.last_stats})
                done.set()

        if web_tts:
            web_tts.stop()
        _emo_sent["v"] = False
        threading.Thread(target=work, daemon=True).start()
        try:
            while True:
                ev = q.get()
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                if ev["t"] == "done":
                    break
        finally:
            _events = None
            _lock.release()

    return StreamingResponse(gen(), media_type="text/event-stream")


# ---------- 두 펫 대화 (같은 언어 모델로 번갈아) ----------
_partner = {"bot": None}


def _get_partner(key: str):
    from .duo import make_partner
    p = _partner["bot"]
    if p is None or p.char.key != key:
        if p is not None:
            p.close()
        p = _partner["bot"] = make_partner(cfg, key)
    return p


@app.post("/api/duo")
async def duo(req: Request):
    body = await req.json()
    text = (body.get("text") or "").strip()
    key = (body.get("partner") or "").strip()
    rounds = int(body.get("rounds") or 1)
    if not key or key == bot.char.key:
        return JSONResponse({"error": "다른 캐릭터를 짝꿍으로 골라 주세요"}, status_code=400)

    def gen():
        global _events
        if not _lock.acquire(timeout=1):
            yield f"data: {json.dumps({'t': 'error', 'v': '이전 대답을 만드는 중이에요'}, ensure_ascii=False)}\n\n"
            return
        q: queue.Queue = queue.Queue()
        _events = q

        def work():
            from .duo import run
            try:
                partner = _get_partner(key)
                partner.on_token = lambda piece: q.put({"t": "token", "v": piece})

                def on_turn(who, is_main):
                    _emo_sent["v"] = not is_main  # 짝꿍 차례엔 메인 표정 이벤트를 막음
                    q.put({"t": "turn", "who": who.char.key, "name": who.char.name, "main": is_main})
                    if is_main and web_tts:
                        web_tts.stop()

                def on_done(who, reply):
                    emo = who.last_emotion or guess_emotion(reply)
                    is_main = who is bot
                    q.put({"t": "emotion", "v": emo, "who": who.char.key, "main": is_main})
                    q.put({"t": "body", "v": who.body.update(emo, reply), "who": who.char.key, "main": is_main})
                    q.put({"t": "turn_end", "who": who.char.key, "main": is_main})
                    if is_main and web_tts:
                        web_tts.wait_idle(timeout=180)

                orig = bot.tts
                bot.tts = web_tts
                try:
                    run(bot, partner, text, rounds, on_turn, on_done)
                finally:
                    bot.tts = orig
            except LLMError as e:
                q.put({"t": "error", "v": str(e)})
            except FileNotFoundError as e:
                q.put({"t": "error", "v": f"짝꿍 캐릭터를 못 찾았어요: {e}"})
            except Exception as e:
                q.put({"t": "error", "v": f"오류: {e}"})
            finally:
                q.put({"t": "done", "stats": bot.last_stats})

        if web_tts:
            web_tts.stop()
        threading.Thread(target=work, daemon=True).start()
        try:
            while True:
                ev = q.get()
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                if ev["t"] == "done":
                    break
        finally:
            _events = None
            _lock.release()

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/stt")
async def stt_transcribe(req: Request):
    """브라우저 AudioContext에서 직접 캡처한 16kHz float32 PCM을 로컬 faster-whisper(CPU int8, 한국어)로 오프라인 전사 (ffmpeg/PyAV 불필요)."""
    import numpy as np
    data = await req.body()
    if not data or len(data) < 3200:
        return JSONResponse({"error": "녹음된 음성이 너무 짧습니다."}, status_code=400)
    try:
        stt_cfg = bot.cfg.get("stt") or {}
        if not hasattr(stt_transcribe, "_model"):
            from faster_whisper import WhisperModel
            mdl_name = str(stt_cfg.get("model") or "large-v3-turbo")
            fb_name = str(stt_cfg.get("fallback_model") or "small")
            try:
                print(f"[STT] faster-whisper ({mdl_name}) 로드 중...", flush=True)
                stt_transcribe._model = WhisperModel(mdl_name, device="cpu", compute_type="int8")
                print(f"[STT] faster-whisper ({mdl_name}) 준비됨", flush=True)
            except Exception as e:
                print(f"[STT] {mdl_name} 로드 실패({e}) → {fb_name} 폴백", flush=True)
                stt_transcribe._model = WhisperModel(fb_name, device="cpu", compute_type="int8")
        # 4바이트 정렬 후 float32 16kHz 모노 배열로 바로 전달
        n = (len(data) // 4) * 4
        audio = np.frombuffer(data[:n], dtype=np.float32).copy()
        base_prompt = str(stt_cfg.get("initial_prompt") or "")
        cname = getattr(bot.char, "name", "") or ""
        prompt = f"{cname}, {base_prompt}" if (cname and cname not in base_prompt) else (base_prompt or cname)
        beam = int(stt_cfg.get("beam_size", 5))
        segs, _ = stt_transcribe._model.transcribe(
            audio,
            language="ko",
            beam_size=beam,
            initial_prompt=prompt or None,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 350},
            condition_on_previous_text=False,
        )
        text = " ".join(s.text.strip() for s in segs if s.text.strip()).strip()
        return {"ok": True, "text": text}
    except Exception as e:
        return JSONResponse({"error": f"로컬 전사 오류: {e}"}, status_code=500)


@app.post("/api/shutdown")
def shutdown():
    import os
    def _bye():
        import time
        time.sleep(0.5)
        try:
            if web_tts:
                web_tts.close()
            bot.close()
            _stop_llama_server()
        finally:
            os._exit(0)
    threading.Thread(target=_bye, daemon=True).start()
    return {"ok": True}


def _open_when_ready(url: str):
    import time
    import urllib.request
    import webbrowser
    for _ in range(120):
        try:
            urllib.request.urlopen(url + "api/state", timeout=2).read()
            break
        except Exception:
            time.sleep(0.5)
    else:
        print("[서버 응답 없음 — 브라우저를 열지 않았어요]")
        return
    print("준비 완료! 브라우저를 엽니다.")
    webbrowser.open(url)


def main():
    import uvicorn
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8765
    url = f"http://127.0.0.1:{port}/"
    print(f"[1/3] 캐릭터·대화 모델 준비 중: {bot.char.name} · {bot.backend} · {bot.chat_cfg['model']}")
    _ensure_llama_server()
    global tts_on
    if "--no-tts" in sys.argv:
        tts_on = False
        print("[2/3] 음성 없이 시작 (--no-tts)")
    else:
        print("[2/3] 음성(TTS) 준비 중... (처음엔 10~30초)")
        _make_tts()
        print("      음성 준비됨" if web_tts else "      음성 없이 시작 (글자만)")
    print("[3/3] 화면 서버 시작 중...")
    if "--no-browser" not in sys.argv:
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()
    else:
        print(f"주소: {url}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
