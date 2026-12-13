"""프리셋 워크스테이션 서버 (FastAPI, 포트 8770). 실행: python -m livechat.presets_server  →  http://127.0.0.1:8770

챗봇 서버와 별개 (LM Studio 없이도 켜짐). 이미지 생성은 ComfyUI(127.0.0.1:8188)를 쓴다.
- 항목·캐릭터 목록: GET /api/p/catalog?adult=0|1
- 생성 큐: POST /api/p/jobs, GET /api/p/queue, POST /api/p/queue/clear
- 갤러리: GET /api/p/gallery, GET /api/p/img/<캐릭터>/<파일>, POST /api/p/delete (휴지통 폴더로 이동)
- ComfyUI: GET /api/p/comfy, POST /api/p/comfy/start, /stop
"""
import itertools
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import preset_compose as pc  # noqa: E402

PORT = 8770
COMFY_DIR = Path(r"E:\AI_PROJECT\ComfyUI")
COMFY_PY = COMFY_DIR / ".venv_xpu_rebuilt_20260815" / "Scripts" / "python.exe"
TRASH = ROOT / "images" / "_trash_presets"
REVIEWS = ROOT / "presets" / "item_reviews.json"
app = FastAPI()
SETS = ROOT / "presets" / "sets"

_jobs: list = []
_lock = threading.Lock()
_worker = {"t": None, "stop": False}
_comfy = {"proc": None}
_items_cache: dict = {}
_auto = {"stop": False}
PENDING = ROOT / "presets" / "pending_jobs.json"


def items(adult):
    k = bool(adult)
    if k not in _items_cache or time.time() - _items_cache[k][0] > 30:
        _items_cache[k] = (time.time(), pc.load_items(k))
    d = _items_cache[k][1]
    if not k:
        d = {t: {i: it for i, it in v.items() if it.get("_rating") != "adult"} for t, v in d.items()}
    return d


def comfy_up():
    try:
        urllib.request.urlopen("http://127.0.0.1:8188/system_stats", timeout=1.5)
        return True
    except Exception:  # noqa: BLE001
        return False


def characters():
    out = [{"key": pc.GENERIC, "name": "중립 인물(항목 시험용)", "preset": True}]
    for f in sorted((ROOT / "characters").glob("*_visual.json")):
        key = f.stem.replace("_visual", "")
        v = json.loads(f.read_text(encoding="utf-8"))
        out.append({"key": key, "name": v.get("name", key), "preset": "preset_identity" in v})
    return out


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "presets.html", headers={"Cache-Control": "no-store"})


def _load_reviews():
    if REVIEWS.exists():
        try:
            return json.loads(REVIEWS.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    return {"by_id": {}, "by_lora": {}}


@app.get("/api/p/catalog")
def catalog(adult: int = 0):
    it = items(adult)
    rv = _load_reviews()
    by_id, by_lora = rv.get("by_id", {}), rv.get("by_lora", {})
    types = {}
    for t, name in pc.TYPES.items():
        arr = []
        for i, x in it[t].items():
            ls = x.get("loras") or []
            rev = by_id.get(i) or (by_lora.get(Path(ls[0]["file"]).name) if len(ls) == 1 and ls[0].get("file") else None)
            arr.append({"id": i, "label": x.get("label", i), "prompt": x.get("prompt", ""), "rating": x.get("_rating", "sfw"),
                        "src": x.get("_src", ""), "additive": bool(x.get("additive")), "loras": ls, "review": rev})
        types[t] = {"name": name, "items": arr}
    return {"types": types, "chars": characters(), "comfy": comfy_up(), "defaults": pc.DEFAULTS}


def expand(body):
    """선택 → 작업 목록. mode: product(곱) / each(항목마다 한 장씩, 나머지는 기본값)."""
    sel, chars = body.get("sel", {}), body["chars"]
    it = items(body.get("adult"))
    seeds = [int(body.get("seed_base", 1000)) + n for n in range(int(body.get("seeds", 1)))]
    mode = body.get("mode", "product")
    additive = [i for i in sel.get("outfit", []) if it["outfit"].get(i, {}).get("additive")]
    main_sel = {t: [i for i in sel.get(t, []) if not (t == "outfit" and i in additive)] for t in pc.TYPES}
    combos = []
    if mode == "each":
        for t, ids in main_sel.items():
            for i in ids:
                combos.append({t: [i]})
        if not combos:
            combos = [{}]
    else:
        keys = [t for t in pc.TYPES if main_sel[t]]
        for vals in itertools.product(*[main_sel[t] for t in keys]):
            combos.append({t: [v] for t, v in zip(keys, vals)})
        if not combos:
            combos = [{}]
    jobs = []
    for ch in chars:
        for cb in combos:
            for sd in seeds:
                s = dict(cb)
                if additive:
                    s["outfit"] = (s.get("outfit") or pc.DEFAULTS["outfit"]) + additive
                jobs.append({"char": ch, "sel": s, "seed": sd})
    return jobs


@app.post("/api/p/jobs")
async def add_jobs(req: Request):
    body = await req.json()
    jobs = expand(body)
    mx = int(body.get("max", 200))
    if len(jobs) > mx:
        return JSONResponse({"error": f"{len(jobs)}장이라 한도 {mx}장을 넘어요. 선택을 줄이거나 한도를 올리세요."}, status_code=400)
    _enqueue(body, jobs)
    return {"added": len(jobs)}


def _enqueue(body, jobs):
    extra = {"prompt": body.get("extra_prompt", ""), "negative": body.get("extra_negative", "")}
    if body.get("size"):
        extra["size"] = body["size"]
    with _lock:
        for j in jobs:
            _jobs.append({**j, "id": len(_jobs) + 1, "status": "queued", "adult": bool(body.get("adult")), "extra": extra,
                          "strengths": body.get("strengths", {}), "file": "", "sec": 0, "error": ""})
    _ensure_worker()


def _run():
    seen_job = False
    while not _worker["stop"]:
        with _lock:
            job = next((j for j in _jobs if j["status"] == "queued"), None)
            if job:
                job["status"] = "running"
        if not job:
            if _auto["stop"] and seen_job:                 # 계획 실행 후 "끝나면 ComfyUI 끄기"
                _auto["stop"] = False
                try:
                    comfy_stop()
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(1)
            continue
        seen_job = True
        try:
            dst, info = pc.generate(job["char"], job["sel"], job["seed"], items(job["adult"]), job["extra"], job["strengths"])
            job["file"] = dst.name if dst else ""
            job["sec"] = info.get("sec", 0)
            job["status"] = "done" if dst else "error"
            job["error"] = "" if dst else "출력 없음"
        except Exception as e:  # noqa: BLE001
            job["status"], job["error"] = "error", str(e)[:200]
            if "ComfyUI" in str(e):
                with _lock:
                    for j in _jobs:
                        if j["status"] == "queued":
                            j["status"], j["error"] = "error", "ComfyUI 꺼짐 — 켠 뒤 다시 추가하세요"


def _ensure_worker():
    if not _worker["t"] or not _worker["t"].is_alive():
        _worker["stop"] = False
        _worker["t"] = threading.Thread(target=_run, daemon=True)
        _worker["t"].start()


@app.get("/api/p/queue")
def queue():
    with _lock:
        jobs = [{k: j[k] for k in ("id", "char", "sel", "seed", "status", "file", "sec", "error")} for j in _jobs[-300:]]
    cnt = {s: sum(1 for j in jobs if j["status"] == s) for s in ("queued", "running", "done", "error")}
    return {"jobs": jobs, "count": cnt, "comfy": comfy_up()}


def _set_path(sid):
    return SETS / (Path(sid).name + ".json")


@app.get("/api/p/sets")
def sets_list():
    SETS.mkdir(parents=True, exist_ok=True)
    out = []
    for f in sorted(SETS.glob("*.json"), key=lambda x: -x.stat().st_mtime):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            pass
    return {"sets": out}


@app.post("/api/p/sets")
async def sets_save(req: Request):
    b = await req.json()
    SETS.mkdir(parents=True, exist_ok=True)
    sid = "s%d" % int(time.time() * 1000)
    rec = {"id": sid, "name": (b.get("name") or sid)[:60], "sel": b.get("sel", {}), "mode": b.get("mode", "product"), "strengths": b.get("strengths", {}),
           "extra_prompt": b.get("extra_prompt", ""), "extra_negative": b.get("extra_negative", ""), "size": b.get("size"), "adult": bool(b.get("adult")), "created": int(time.time())}
    _set_path(sid).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


@app.post("/api/p/sets/delete")
async def sets_delete(req: Request):
    n = 0
    for sid in (await req.json()).get("ids", []):
        p = _set_path(sid)
        if p.exists():
            p.unlink()
            n += 1
    return {"deleted": n}


@app.post("/api/p/sets/apply")
async def sets_apply(req: Request):
    """세트 여러 개 × 캐릭터(또는 중립) × 시드 → 큐."""
    b = await req.json()
    total, extra_msgs = 0, []
    for sid in b.get("set_ids", []):
        p = _set_path(sid)
        if not p.exists():
            continue
        st = json.loads(p.read_text(encoding="utf-8"))
        body = {"chars": b.get("chars") or [pc.GENERIC], "sel": st["sel"], "mode": st.get("mode", "product"), "seeds": b.get("seeds", 1),
                "seed_base": b.get("seed_base", 1000), "max": 100000, "extra_prompt": st.get("extra_prompt", ""), "extra_negative": st.get("extra_negative", ""),
                "size": b.get("size") or st.get("size"), "adult": st.get("adult"), "strengths": st.get("strengths", {})}
        jobs = expand(body)
        if total + len(jobs) > int(b.get("max", 200)):
            return JSONResponse({"error": f"합계가 한도 {b.get('max', 200)}장을 넘어요 (세트 '{st['name']}'에서 중단)"}, status_code=400)
        _enqueue(body, jobs)
        total += len(jobs)
    return {"added": total}


def _done_keys():
    """이미 생성됐거나 휴지통으로 보낸 작업 키 집합 — 자동 실행을 다시 눌러도 중복 생성하지 않음."""
    done, done_loras = set(), set()
    dirs = list((ROOT / "images").glob("*/presets")) + ([TRASH] if TRASH.exists() else [])
    for d in dirs:
        for jp in d.glob("*.json"):
            try:
                m = json.loads(jp.read_text(encoding="utf-8"))
                sel = m.get("sel") or {}
                cs = tuple((k, tuple(v)) for k, v in sorted(sel.items()) if v)
                ch, sd, pr = m.get("char", ""), int(m.get("seed", 0)), m.get("profile", "")
                nt = "_notag" in m.get("file", "")
                tg = str((m.get("extra") or {}).get("tag", ""))
                done.add((ch, cs, sd, pr, nt, tg))
                done.add((ch, cs, sd, "", nt, tg))
                if ch == pc.GENERIC and not nt and sd == 1000 and "model" not in sel:
                    ls = [Path(l["name"]).name for l in m.get("loras", []) if Path(l["name"]).name != "ex_heels_v2.safetensors"]
                    if len(ls) == 1:
                        done_loras.add(ls[0])
            except Exception:  # noqa: BLE001
                pass
    return done, done_loras


def _job_done(done_pair, j, default_extra=None, it=None):
    done, done_loras = done_pair
    ex = {**(default_extra or {}), **(j.get("extra") or {})}
    sel = j.get("sel") or {}
    cs = tuple((k, tuple(v)) for k, v in sorted(sel.items()) if v)
    sd = int(j.get("seed", 0))
    tg = str(ex.get("tag", ""))
    if (j["char"], cs, sd, ex.get("profile", ""), bool(ex.get("notag")), tg) in done:
        return True
    if sd == 1000 and not tg and it and j["char"] == pc.GENERIC and not ex.get("notag") and len(sel) == 1 and "model" not in sel:
        t, ids = next(iter(sel.items()))
        if len(ids) == 1:
            ls = (it.get(t, {}).get(ids[0]) or {}).get("loras") or []
            if len(ls) == 1 and Path(ls[0].get("file", "")).name in done_loras:
                return True
    return False


def _build_retry_steps(it, done):
    """보관함 + 휴지통에서 '🔧 보정·재시도(fix)'로 표시된 항목들을 수집해 교정된 조건(seed=1200/2200)으로 큐 구성."""
    lora_to_cur: dict[str, tuple[str, str]] = {}
    unet_to_cur: dict[str, str] = {}
    for t, mp in it.items():
        for iid, x in mp.items():
            if t == "model" and x.get("unet"):
                unet_to_cur[Path(x["unet"]).name.lower()] = iid
            ls = x.get("loras") or []
            if len(ls) == 1 and ls[0].get("file"):
                fn = Path(ls[0]["file"]).name
                if fn not in lora_to_cur or x.get("_src") != "auto":
                    lora_to_cur[fn] = (t, iid)

    fix_outfits, fix_poses, fix_bases = {}, {}, {}
    dirs = list((ROOT / "images").glob("*/presets")) + ([TRASH] if TRASH.exists() else [])
    for d in dirs:
        for jp in sorted(d.glob("*.json")):
            try:
                m = json.loads(jp.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if m.get("verdict") != "fix":
                continue
            fname = m.get("file", jp.name)
            if "_notag" in fname and "[트리거 비교용]" in (m.get("note") or "") and not any(w in (m.get("note") or "") for w in ("추가 확인", "확인필요", "모호")):
                continue
            ch = m.get("char") or pc.GENERIC
            if ch != pc.GENERIC:
                continue
            sel = m.get("sel") or {}
            # 1) 본체 재확인
            if "model" in sel and set(sel.keys()) <= {"model", "outfit"} and set(sel.get("outfit", [])) <= {"signature", "heels_add"}:
                raw_mid = sel["model"][0]
                unet_fn = Path(m.get("unet") or "").name.lower()
                mid = raw_mid if raw_mid in it["model"] else unet_to_cur.get(unet_fn, "")
                if mid and mid in it["model"] and mid not in ("aio_turbo", "terra_turbo", "narnima_turbo", "duskrose_turbo", "overdose_28s", "turbo"):
                    fix_bases[mid] = m.get("note", "")
                continue
            # 2) 단일 LoRA/항목 매핑 (옛 a_... ID나 style→pose 이동 항목도 파일명 기준으로 최신 교정 항목으로 자동 연결)
            mapped = None
            for t in ("pose", "outfit", "background", "style", "body"):
                for iid in sel.get(t) or []:
                    if iid in ("signature", "heels_add", "studio"):
                        continue
                    if iid in it.get(t, {}):
                        mapped = (t, iid)
                        break
                if mapped:
                    break
            if not mapped:
                ls = [Path(l["name"]).name for l in m.get("loras", []) if Path(l["name"]).name != "ex_heels_v2.safetensors"]
                if len(ls) == 1 and ls[0] in lora_to_cur:
                    mapped = lora_to_cur[ls[0]]
            if not mapped:
                continue
            mt, miid = mapped
            tags = set(m.get("tags") or [])
            if mt == "pose":
                fix_poses[miid] = tags
            else:
                fix_outfits[(mt, miid)] = tags

    # 단계 A: 보정 의상·질감·배경 재도전 (살색옷 태그가 있던 의상은 유두/신체 디테일 보정 LoRA를 약하게 자동 동반)
    out_jobs = []
    for (mt, miid), tags in fix_outfits.items():
        sel_j: dict[str, list[str]] = {mt: [miid]}
        st_j: dict[str, float] = {}
        if "살색옷현상" in tags and "adult_body_nipple_detail" in it.get("body", {}) and mt == "outfit":
            sel_j["body"] = ["adult_body_nipple_detail"]
            st_j["adult_body_nipple_detail"] = 0.42
        if miid == "adult_style_oiled_skin" and "adult_outfit_vera_bra_panties" in it.get("outfit", {}):
            sel_j["outfit"] = ["adult_outfit_vera_bra_panties"]
        if miid == "adult_outfit_panties_around_one_leg":
            sel_j["background"] = ["bedroom_warm"]
        cand = {"char": pc.GENERIC, "sel": sel_j, "seed": 1200, "extra": {"tag": "r2"}, "strengths": st_j}
        if not _job_done(done, cand):
            out_jobs.append(cand)

    # 단계 B: 보정 성인·특수 포즈 재도전 + POV 8종 통합팩 분리 + 핀드 2종 분리
    pose_jobs = []
    POV8 = [
        ("missionary", "1boy, faceless male, pov, missionary position, lying on back on bed, legs apart, eye contact, vaginal penetration, uncensored"),
        ("cowgirl", "1boy, faceless male, pov, cowgirl position, girl on top, straddling, on bed, vaginal penetration, uncensored"),
        ("rev_cowgirl", "1boy, faceless male, pov, reverse cowgirl, girl on top, facing away, looking back, on bed, vaginal penetration, uncensored"),
        ("doggy", "1boy, faceless male, pov, doggystyle, all fours on bed, sex from behind, looking back, vaginal penetration, uncensored"),
        ("prone_bone", "1boy, faceless male, pov, prone bone, lying flat on stomach on bed, sex from behind, bed sheets, vaginal penetration, uncensored"),
        ("mating_press", "1boy, faceless male, pov, mating press, lying on back on bed, legs folded up, deep penetration, uncensored"),
        ("standing_behind", "1boy, faceless male, pov, standing sex from behind, leaning against wall, one leg up, vaginal penetration, uncensored"),
        ("spooning", "1boy, faceless male, pov, spooning sex, lying on side on bed, embracing from behind, vaginal penetration, uncensored"),
    ]
    for miid, tags in fix_poses.items():
        base_body = ["adult_body_realistic_pussy"] if ("살색옷현상" in tags and "adult_body_realistic_pussy" in it.get("body", {})) else []
        if miid == "adult_pose_pov_sex_pack":
            for sub_tag, sub_pr in POV8:
                sel_p = {"pose": [miid], "background": ["bedroom_warm"]}
                cand = {"char": pc.GENERIC, "sel": sel_p, "seed": 1200, "extra": {"tag": f"pov8_{sub_tag}", "prompt": sub_pr}, "strengths": {}}
                if not _job_done(done, cand):
                    pose_jobs.append(cand)
            continue
        if miid == "adult_pose_pinned_sex":
            for sub_tag, sub_pr in [
                ("prone", "prone bone, lying flat on stomach on bed"),
                ("doggy", "pinned doggystyle, all fours on bed, torso pressed down"),
            ]:
                cand = {"char": pc.GENERIC, "sel": {"pose": [miid], "background": ["bedroom_warm"]}, "seed": 1200,
                        "extra": {"tag": f"pin_{sub_tag}", "prompt": sub_pr}, "strengths": {}}
                if not _job_done(done, cand):
                    pose_jobs.append(cand)
            continue
        sel_p = {"pose": [miid]}
        st_p = {}
        if base_body:
            sel_p["body"] = base_body
            st_p[base_body[0]] = 0.42
        cand = {"char": pc.GENERIC, "sel": sel_p, "seed": 1200, "extra": {"tag": "r2"}, "strengths": st_p}
        if not _job_done(done, cand):
            pose_jobs.append(cand)

    # 단계 C: 보류/재확인 본체 실전 비교 (슬립 드레스 + 성인 란제리/탈의 2컷으로 최종 채택/화풍/탈락 결정)
    base_jobs = []
    for mid in fix_bases:
        shots = [("slip", {"model": [mid], "outfit": ["playful_slip"], "background": ["lounge_bar"], "pose": ["lean_close"]})]
        if "adult_outfit_vera_bra_panties" in it.get("outfit", {}):
            o_id = "state_nude" if ("hyperanima" in mid and "state_nude" in it["outfit"]) else "adult_outfit_vera_bra_panties"
            shots.append(("lingerie", {"model": [mid], "outfit": [o_id], "background": ["bedroom_warm"], "pose": ["lie_side"]}))
        for stg, sel_b in shots:
            cand = {"char": pc.GENERIC, "sel": sel_b, "seed": 1200, "extra": {"tag": f"bcheck_{stg}"}, "strengths": {}}
            if not _job_done(done, cand):
                base_jobs.append(cand)

    # 단계 D: 대표 캐릭터 얼굴·체형·유기적 조합 실전 검증 (교정된 지안·소피아 포함 6명 × 2조합)
    char_jobs = []
    test_chars = [c for c in ("seira", "seoa", "eva", "hayun", "jian", "sofia") if (ROOT / "characters" / f"{c}_visual.json").exists()]
    char_combos = [
        ("lounge", {"outfit": ["playful_slip"], "background": ["lounge_bar"], "pose": ["lean_close"], "expression": ["seductive"]}),
        ("train_fix", {"outfit": ["y2k_sweater"], "background": ["train"], "pose": ["sit_bench"], "expression": ["soft_smile"]}),
    ]
    if "adult_outfit_vera_bra_panties" in it.get("outfit", {}):
        char_combos.append(("bed_adult", {"outfit": ["adult_outfit_vera_bra_panties"], "background": ["bedroom_warm"], "pose": ["lie_side"], "expression": ["seductive"]}))
    for ch in test_chars:
        for ctag, csel in char_combos:
            cand = {"char": ch, "sel": csel, "seed": 2200, "extra": {"tag": f"cface_{ctag}"}, "strengths": {}}
            if not _job_done(done, cand):
                char_jobs.append(cand)

    return out_jobs, pose_jobs, base_jobs, char_jobs


def _build_r3_final_checks(it, done):
    """2차 검수에서 감독자가 직접 남긴 정밀 확인 요청(걸리버 방·기내 은밀 연출·라텍스 색변주·시스루 3종·딥쓰롯 분리·키스 남성체격·숏컷 곰자세 등) 전용 큐."""
    SPECS = [
        # 1) 단면 방(걸리버 해결 -> 원경 큰 방 안에 작은 인물 배치 2종)
        ({"background": ["adult_background_cutaway_rooms"], "outfit": ["playful_slip"]},
         {"tag": "r3_room_loft", "prompt": "wide angle isometric cutaway architectural view, spacious large two-story modern loft apartment, distant small full-body woman sitting on sofa inside the large room, detailed furniture, wide interior scale"},
         {"adult_background_cutaway_rooms": 0.72}),
        ({"background": ["adult_background_cutaway_rooms"], "outfit": ["denim_shorts"]},
         {"tag": "r3_room_cyber", "prompt": "wide shot cutaway diorama room, large spacious cyberpunk electronics workshop and bedroom interior, small figure standing inside large room, high ceiling, bookshelves and desks"},
         {"adult_background_cutaway_rooms": 0.72}),

        # 2) 비행기 객실(시트 간섭 제거 + 공개 장소 몰래 노출 2종)
        ({"background": ["adult_background_airplane_cabin"], "outfit": ["state_disheveled"]},
         {"tag": "r3_flight_flash", "prompt": "upper body, sitting properly inside dim night airplane window seat, seatbelt, secretly lifting her crop sweater to flash bare breasts, nipples, looking sideways nervously, shy blush, exhibitionism, uncensored"},
         {"adult_background_airplane_cabin": 0.45}),
        ({"background": ["adult_background_airplane_cabin"], "outfit": ["oring_dress"]},
         {"tag": "r3_flight_peek", "prompt": "sitting in airplane passenger seat at night, dim cabin, secretly pulling mini dress hem up and sliding panties aside under a jacket on her lap, flustered blush, secretive glance at viewer, uncensored"},
         {"adult_background_airplane_cabin": 0.45}),

        # 3) 디스토피아 미래(순수 배경 확인 1장 + 창밖 원경 1장)
        ({"background": ["adult_background_dystopian_future"]},
         {"tag": "r3_dystopia_bg", "prompt": "scenery, wide landscape, towering brutalist dystopian cyberpunk megastructures, neon smog, dark rain clouds, dramatic scale, tiny silhouette in foreground"},
         {"adult_background_dystopian_future": 0.85}),
        ({"background": ["adult_background_dystopian_future"], "outfit": ["playful_slip"], "pose": ["look_back"]},
         {"tag": "r3_dystopia_win", "prompt": "standing before a giant panoramic window overlooking a sprawling dark dystopian futuristic city skyline, neon fog"},
         {"adult_background_dystopian_future": 0.75}),

        # 4) 버클 라텍스 백리스 드레스 색상 변경 가능 여부(블랙 / 메탈릭 블루)
        ({"outfit": ["adult_outfit_latex_backless_dress"], "pose": ["look_back"]},
         {"tag": "r3_latex_black", "prompt": "glossy jet-black latex backless dress, black straps, multiple buckles", "negative": "red dress, red latex"},
         {"adult_outfit_latex_backless_dress": 0.6}),
        ({"outfit": ["adult_outfit_latex_backless_dress"], "pose": ["stand_hip"]},
         {"tag": "r3_latex_blue", "prompt": "glossy deep royal blue latex backless mini dress, silver buckles", "negative": "red dress, red latex"},
         {"adult_outfit_latex_backless_dress": 0.58}),

        # 5) 체스트 하네스(살색옷 제거 -> 완전 탈의 + 유두 디테일 결합)
        ({"outfit": ["state_nude", "adult_outfit_catzo_harness"], "body": ["adult_body_nipple_detail"]},
         {"tag": "r3_harness_nude", "prompt": "black leather chest harness straps over bare breasts, exposed nipples, black lace string panties, uncensored"},
         {"adult_outfit_catzo_harness": 0.65, "adult_body_nipple_detail": 0.45}),

        # 6) 젖은 비침 수영복(부분 밀착 어색함 개선 -> 전신 흠뻑 젖은 주름·물방울 강화)
        ({"outfit": ["adult_outfit_nuresuke_swimsuit"], "body": ["adult_body_nipple_detail"]},
         {"tag": "r3_wet_pool", "prompt": "completely drenched wet white swimsuit clinging translucent to skin, water droplets dripping down chest and thighs, wet hair, night poolside lighting, areola and nipples clearly visible through wet fabric, uncensored"},
         {"adult_outfit_nuresuke_swimsuit": 0.78, "adult_body_nipple_detail": 0.45}),

        # 7) 시스루 실루엣 — 다양한 의상 변주 3종 (셔츠 / 블랙 미니드레스 / 블라우스+스커트)
        ({"outfit": ["adult_outfit_see_through_silhouette"], "body": ["adult_body_nipple_detail"]},
         {"tag": "r3_sheer_shirt", "prompt": "wearing an oversized sheer translucent white button-up shirt, no bra, no panties, warm window backlighting showing body silhouette, nipples visible through shirt, uncensored", "negative": "long gown, floor-length dress, veil"},
         {"adult_outfit_see_through_silhouette": 0.55, "adult_body_nipple_detail": 0.42}),
        ({"outfit": ["adult_outfit_see_through_silhouette"], "body": ["adult_body_nipple_detail"]},
         {"tag": "r3_sheer_black", "prompt": "wearing a short sheer translucent black chiffon mini slip dress ending above knees, backlighting, no bra, black string panties visible, nipples visible, uncensored", "negative": "white dress, long gown"},
         {"adult_outfit_see_through_silhouette": 0.55, "adult_body_nipple_detail": 0.42}),
        ({"outfit": ["adult_outfit_see_through_silhouette"], "body": ["adult_body_nipple_detail"], "background": ["office"]},
         {"tag": "r3_sheer_office", "prompt": "wearing a sheer see-through ivory chiffon office blouse and tight black pencil miniskirt, lacy black bra faintly visible, sunset window backlighting"},
         {"adult_outfit_see_through_silhouette": 0.52, "adult_body_nipple_detail": 0.35}),

        # 8) 곰 자세 — 숏컷 헤어로 목·어깨·등 실루엣 가림 없이 확인
        ({"pose": ["adult_pose_bear_position"], "outfit": ["adult_outfit_vera_bra_panties"], "background": ["bedroom_warm"]},
         {"tag": "r3_bear_shorthair", "prompt": "short black pixie haircut, exposed neck and shoulders, bear position on bed, hands and feet on mattress with hips raised high, arched back, looking at viewer", "negative": "long hair"},
         {"adult_pose_bear_position": 0.68}),

        # 9) 남성 유두 애무 — 억지 정면 탈피 측면 구도 2종 (핥기 / 살짝 깨물기)
        ({"pose": ["adult_pose_lick_male_nipple"], "background": ["bedroom_warm"]},
         {"tag": "r3_nip_side_lick", "prompt": "side view, profile shot, 1girl leaning close against muscular male chest, tongue out licking man's nipple, eyes half-closed looking at his chest, natural side angle, uncensored", "negative": "looking at viewer"},
         {"adult_pose_lick_male_nipple": 0.45}),
        ({"pose": ["adult_pose_lick_male_nipple"], "background": ["bedroom_warm"]},
         {"tag": "r3_nip_side_bite", "prompt": "side view, close-up profile, 1girl playfully biting man's nipple gently with her lips and teeth, hand on his chest, seductive side glance, uncensored", "negative": "looking at viewer"},
         {"adult_pose_lick_male_nipple": 0.42}),

        # 10) 섹스 LoRA 구강 — 하이앵글 내려다보는 POV 구도로 교정
        ({"pose": ["adult_pose_sex_blowjob"], "background": ["bedroom_warm"]},
         {"tag": "r3_bj_pov_high", "prompt": "high angle pov looking down, 1girl kneeling between man's thighs, both hands holding shaft, penis in mouth, looking up at viewer with wet eyes, short black pixie hair, uncensored"},
         {"adult_pose_sex_blowjob": 0.62}),

        # 11) 허리 젖힌 키스 — 남성 실종 해결(짧은 머리·넓은 등 근육질 남성 명시)
        ({"pose": ["adult_pose_arched_back_kiss"], "background": ["bedroom_warm"]},
         {"tag": "r3_kiss_male_fix", "prompt": "side view on bed, 1boy muscular man with very short cropped black hair and broad shoulders, 1girl straddling his lap arching her back, deep passionate kiss, man's hands holding her waist, hetero vaginal sex, uncensored", "negative": "2girls, yuri, lesbian"},
         {"adult_pose_arched_back_kiss": 0.58}),

        # 12) 딥쓰로트 vs 핥기 완전 분리 2종
        ({"pose": ["adult_pose_licking_deepthroat"], "background": ["bedroom_warm"]},
         {"tag": "r3_deepthroat_only", "prompt": "side close-up view, 1boy lower torso, 1girl performing deepthroat only, penis pushed all the way deep into mouth, lips against man's pelvis, throat bulge, teary eyes, saliva, uncensored", "negative": "licking testicles"},
         {"adult_pose_licking_deepthroat": 0.6}),
        ({"pose": ["adult_pose_licking_deepthroat"], "background": ["bedroom_warm"]},
         {"tag": "r3_shaft_lick_only", "prompt": "close-up pov, 1boy lower torso, 1girl holding erect penis with both hands, tongue extended licking along the underside of penis shaft and testicles, mouth outside shaft, looking up, uncensored", "negative": "deepthroat"},
         {"adult_pose_licking_deepthroat": 0.58}),

        # 13) 팔 실종 방지 확인(HyperAnima Turbo + 양팔 명시 포즈 2종)
        ({"model": ["hyper_turbo"], "outfit": ["playful_slip"], "background": ["lounge_bar"], "pose": ["lean_close"]},
         {"tag": "r3_arm_check1", "prompt": "both forearms resting clearly on bar table, one hand touching chin, ten fingers clean"},
         {}),
        ({"model": ["hyper_turbo"], "outfit": ["adult_outfit_vera_bra_panties"], "background": ["bedroom_warm"], "pose": ["lie_side"]},
         {"tag": "r3_arm_check2", "prompt": "both arms clearly visible, propped on right elbow, left hand resting on thigh"},
         {}),
    ]
    jobs = []
    for sel_d, ex_d, str_d in SPECS:
        if not all(it.get(t, {}).get(x) for t, xs in sel_d.items() for x in xs):
            continue
        cand = {"char": pc.GENERIC, "sel": sel_d, "seed": 1300, "extra": ex_d, "strengths": str_d}
        if not _job_done(done, cand):
            jobs.append(cand)
    return jobs


def plan_steps(adult):
    """자동 실행 계획 단계들: 이미 뽑았거나 지운 항목은 자동으로 건너뜀."""
    it = items(adult)
    it_sfw = items(False)
    done = _done_keys()
    sfw = lambda t: [i for i, x in it_sfw[t].items() if x.get("_rating") != "adult"]  # noqa: E731
    steps = []

    r3_covered = set()
    if adult:
        r3_jobs = _build_r3_final_checks(it, done)
        for rj in r3_jobs:
            for xs in (rj.get("sel") or {}).values():
                r3_covered.update(xs)
        if r3_jobs:
            steps.append({"id": "r3_final", "name": f"🔬 [정식 전 최종 점검] 감독자 메모 반영 정밀 분리·변주 테스트 (남은 {len(r3_jobs)}장)",
                          "default": True, "adult": True, "jobs": r3_jobs, "extra": {}, "adult_job": True})

    out_jobs, pose_jobs, base_jobs, char_jobs = _build_retry_steps(it, done)
    out_jobs = [j for j in out_jobs if not any(x in r3_covered for xs in j["sel"].values() for x in xs)]
    pose_jobs = [j for j in pose_jobs if not any(x in r3_covered for xs in j["sel"].values() for x in xs)]
    base_jobs = [j for j in base_jobs if not any(x in r3_covered for xs in j["sel"].values() for x in xs)]
    if out_jobs:
        steps.append({"id": "r2_outfits", "name": f"🔧 [2차 재도전] 보정 의상·질감·배경 (휴지통 구제 포함, 남은 {len(out_jobs)}장)",
                      "default": True, "adult": bool(adult), "jobs": out_jobs, "extra": {}, "adult_job": bool(adult)})
    if adult and pose_jobs:
        steps.append({"id": "r2_poses", "name": f"🔧 [2차 재도전] 보정 성인 포즈 + POV 8종/핀드 분리 (휴지통 포함, 남은 {len(pose_jobs)}장)",
                      "default": True, "adult": True, "jobs": pose_jobs, "extra": {}, "adult_job": True})
    if char_jobs:
        steps.append({"id": "r2_chars", "name": f"👤 [실전 얼굴 검증] 캐릭터 6명(지안·소피아 교정본) × 유기적 조합 (남은 {len(char_jobs)}장)",
                      "default": True, "adult": bool(adult), "jobs": char_jobs, "extra": {}, "adult_job": bool(adult)})
    if base_jobs:
        steps.append({"id": "r2_bases", "name": f"🔍 [선택] 보류 본체 최종 탈락/화풍 판별 (모델당 2컷, 남은 {len(base_jobs)}장)",
                      "default": False, "adult": bool(adult), "jobs": base_jobs, "extra": {}, "adult_job": bool(adult)})

    unk = [i for i, x in it["model"].items() if x.get("_src") == "auto" and i.startswith("m_") and i not in ("m_turbo11", "m_aesthetic11")]
    ab = []
    for m in unk:
        for prof in ("anima_turbo", "anima_aesthetic"):
            cand = {"char": pc.GENERIC, "sel": {"model": [m]}, "seed": 1000, "extra": {"profile": prof}}
            if not _job_done(done, cand):
                ab.append(cand)
    if ab:
        steps.append({"id": "base_ab", "name": f"1차 본체 비교 미완료분 (남은 {len(ab)}장)", "default": True, "adult": False, "jobs": ab, "extra": {}})
    notag = [cand for t in ("style", "outfit", "background") for i in sfw(t)
             if it_sfw[t][i].get("prompt") and it_sfw[t][i].get("loras") and it_sfw[t][i].get("_src") == "auto"
             for cand in ({"char": pc.GENERIC, "sel": {t: [i]}, "seed": 1000, "extra": {"notag": True}},)
             if not _job_done(done, cand)]
    if notag:
        steps.append({"id": "notag", "name": f"1차 트리거 비교 미완료분 (남은 {len(notag)}장)", "default": False, "adult": False, "jobs": notag, "extra": {}})
    if adult:
        ad = []
        for t in ("outfit", "pose", "style", "body"):
            for i, x in it[t].items():
                if x.get("_rating") == "adult" and x.get("loras"):
                    cand = {"char": pc.GENERIC, "sel": {t: [i]}, "seed": 1000, "extra": {}}
                    if not _job_done(done, cand, it=it):
                        ad.append(cand)
        if ad:
            steps.append({"id": "adult_each", "name": f"1차 성인 단품 미완료분 (남은 {len(ad)}장)", "default": False, "adult": True, "jobs": ad, "extra": {}, "adult_job": True})
    return steps


@app.get("/api/p/plan")
def plan(adult: int = 0):
    SETS.mkdir(parents=True, exist_ok=True)
    out = [{"id": s["id"], "name": s["name"], "default": s["default"], "count": len(s["jobs"]), "adult": s["adult"]} for s in plan_steps(bool(adult))]
    nset = len(list(SETS.glob("*.json")))
    out.append({"id": "sets_all", "name": f"저장된 세트 전부 × 캐릭터 6명 (세트 {nset}개)", "default": False, "count": -1, "adult": False})
    return {"steps": out}


@app.post("/api/p/plan/run")
async def plan_run(req: Request):
    b = await req.json()
    adult = bool(b.get("adult"))
    ids, total = set(b.get("steps", [])), 0
    for st in plan_steps(adult):
        if st["id"] not in ids:
            continue
        for j in st["jobs"]:
            _enqueue_one(j, adult=st.get("adult_job", False))
            total += 1
    if "sets_all" in ids:
        chars = [c["key"] for c in characters() if c["preset"] and c["key"] != pc.GENERIC][:6]
        for sf in sorted(SETS.glob("*.json")):
            st = json.loads(sf.read_text(encoding="utf-8"))
            body = {"chars": chars, "sel": st["sel"], "mode": st.get("mode", "product"), "seeds": 1, "seed_base": 3000, "max": 10 ** 6,
                    "extra_prompt": st.get("extra_prompt", ""), "extra_negative": st.get("extra_negative", ""), "size": st.get("size"),
                    "adult": st.get("adult"), "strengths": st.get("strengths", {})}
            jobs = expand(body)
            _enqueue(body, jobs)
            total += len(jobs)
    _auto["stop"] = bool(b.get("auto_stop"))
    _ensure_worker()
    return {"added": total, "auto_stop": _auto["stop"]}


def _enqueue_one(j, adult=False):
    extra = {"prompt": "", "negative": "", **(j.get("extra") or {})}
    with _lock:
        _jobs.append({"char": j["char"], "sel": j["sel"], "seed": j["seed"], "id": len(_jobs) + 1, "status": "queued", "adult": adult, "extra": extra,
                      "strengths": dict(j.get("strengths") or {}), "file": "", "sec": 0, "error": ""})


@app.post("/api/p/queue/clear")
def queue_clear():
    with _lock:
        n = 0
        for j in _jobs:
            if j["status"] == "queued":
                j["status"], j["error"] = "error", "취소됨"
                n += 1
    return {"cancelled": n}


def _read_gallery_item(f: Path, ch_hint: str = "", is_trash: bool = False):
    meta = {"verdict": "", "tags": [], "note": "", "profile": "", "negative": ""}
    mp = f.with_suffix(".json")
    ch = ch_hint
    if mp.exists():
        try:
            m = json.loads(mp.read_text(encoding="utf-8"))
            ch = m.get("char") or ch
            meta = {
                "sel": m.get("sel") or {}, "seed": m.get("seed"), "sec": m.get("sec"),
                "profile": m.get("profile", ""), "unet": m.get("unet", ""),
                "prompt": m.get("prompt", "")[:900], "negative": m.get("negative", "")[:500],
                "loras": [f"{l['name'].split(chr(92))[-1]} ({l.get('strength', '')})" for l in m.get("loras", [])],
                "verdict": m.get("verdict", ""), "tags": m.get("tags") or [], "note": m.get("note", ""),
                "notag": "_notag" in m.get("file", f.name), "rtag": str((m.get("extra") or {}).get("tag", "")),
            }
        except Exception:  # noqa: BLE001
            pass
    if not ch:
        ch = f.name.split("__", 1)[0] if "__" in f.name else pc.GENERIC
    return {"char": ch, "file": f.name, "trash": is_trash, "mtime": int(f.stat().st_mtime), **meta}


@app.get("/api/p/gallery")
def gallery(chars: str = "", limit: int = 1000, trash: int = 0):
    out = []
    filt = set(chars.split(",")) if chars else set()
    if trash:
        if TRASH.exists():
            for f in TRASH.glob("*.png"):
                rec = _read_gallery_item(f, is_trash=True)
                if not filt or rec["char"] in filt:
                    out.append(rec)
    else:
        for d in (ROOT / "images").glob("*/presets"):
            ch = d.parent.name
            if filt and ch not in filt:
                continue
            for f in d.glob("*.png"):
                out.append(_read_gallery_item(f, ch_hint=ch, is_trash=False))
    out.sort(key=lambda x: -x["mtime"])
    trash_cnt = len(list(TRASH.glob("*.png"))) if TRASH.exists() else 0
    return {"items": out[:limit], "total": len(out), "trash_count": trash_cnt}


@app.post("/api/p/review")
async def save_review(req: Request):
    b = await req.json()
    fname = Path(b.get("file", "")).name
    is_trash = bool(b.get("trash"))
    ch = Path(b.get("char", pc.GENERIC)).name
    png = (TRASH / fname) if is_trash else (ROOT / "images" / ch / "presets" / fname)
    if not png.exists():
        return JSONResponse({"error": "이미지 파일을 찾을 수 없어요"}, status_code=404)
    jp = png.with_suffix(".json")
    m = {}
    if jp.exists():
        try:
            m = json.loads(jp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            m = {}
    verdict = str(b.get("verdict") or "").strip()
    tags = [str(x).strip() for x in (b.get("tags") or []) if str(x).strip()]
    note = str(b.get("note") or "").strip()[:500]
    m["verdict"] = verdict
    m["tags"] = tags
    m["note"] = note
    m["reviewed_by"] = "user"
    m["reviewed_at"] = int(time.time())
    jp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")

    # 단일 항목 시험 또는 본체 비교(model 포함)면 마스터 리뷰 대장(presets/item_reviews.json)에도 동기화
    rv = _load_reviews()
    by_id, by_lora = rv.setdefault("by_id", {}), rv.setdefault("by_lora", {})
    sel = m.get("sel") or {}
    rec = {"verdict": verdict, "tags": tags, "note": note, "profile": m.get("profile", ""), "file": fname, "trash": is_trash, "updated": m["reviewed_at"]}
    has_val = bool(verdict or tags or note)
    if (m.get("char") or ch) == pc.GENERIC and "_notag" not in fname:
        if "model" in sel and sel["model"]:
            mid = sel["model"][0]
            if has_val:
                by_id[mid] = rec
            elif list(sel.keys()) == ["model"]:
                by_id.pop(mid, None)
        else:
            non_add = [(t, i) for t, xs in sel.items() if t != "model" for i in xs if not (t == "outfit" and i in ("signature", "heels_add", "state_nude", "state_topless", "state_bottomless", "state_disheveled"))]
            if len(non_add) == 1:
                _, iid = non_add[0]
                if has_val:
                    by_id[iid] = rec
                else:
                    by_id.pop(iid, None)
            ls = [Path(l["name"]).name for l in m.get("loras", []) if Path(l["name"]).name != "ex_heels_v2.safetensors"]
            if len(ls) == 1:
                if has_val:
                    by_lora[ls[0]] = rec
                else:
                    by_lora.pop(ls[0], None)
    REVIEWS.parent.mkdir(parents=True, exist_ok=True)
    REVIEWS.write_text(json.dumps(rv, ensure_ascii=False, indent=1), encoding="utf-8")
    _items_cache.clear()
    return {"ok": True, "verdict": verdict, "tags": tags, "note": note}


@app.post("/api/p/restore")
async def restore(req: Request):
    body = await req.json()
    n = 0
    for x in body.get("items", []):
        fname = Path(x.get("file", "")).name
        if "__" in fname:
            ch, orig = fname.split("__", 1)
        else:
            ch, orig = Path(x.get("char", pc.GENERIC)).name, fname
        dst_dir = ROOT / "images" / ch / "presets"
        dst_dir.mkdir(parents=True, exist_ok=True)
        src_base = TRASH / fname
        dst_base = dst_dir / orig
        for sp, dp in ((src_base, dst_base), (src_base.with_suffix(".json"), dst_base.with_suffix(".json"))):
            if sp.exists():
                shutil.move(str(sp), str(dp))
                n += sp.suffix == ".png"
    return {"restored": n}


@app.get("/api/p/img/{char}/{name}")
def img(char: str, name: str):
    p = (TRASH / Path(name).name) if char == "_trash" else (ROOT / "images" / char / "presets" / Path(name).name)
    return FileResponse(p) if p.exists() else JSONResponse({"error": "없음"}, status_code=404)


@app.post("/api/p/delete")
async def delete(req: Request):
    body = await req.json()
    TRASH.mkdir(parents=True, exist_ok=True)
    n = 0
    for x in body.get("items", []):
        base = ROOT / "images" / Path(x["char"]).name / "presets" / Path(x["file"]).name
        for p in (base, base.with_suffix(".json")):
            if p.exists():
                shutil.move(str(p), str(TRASH / f"{x['char']}__{p.name}"))
                n += p.suffix == ".png"
    return {"deleted": n, "trash": str(TRASH)}


@app.get("/api/p/comfy")
def comfy_status():
    return {"up": comfy_up(), "mine": bool(_comfy["proc"] and _comfy["proc"].poll() is None)}


@app.post("/api/p/comfy/start")
def comfy_start():
    if comfy_up():
        return {"up": True}
    if _comfy["proc"] and _comfy["proc"].poll() is None:
        return {"starting": True}
    _comfy["proc"] = subprocess.Popen([str(COMFY_PY), "main.py", "--listen", "127.0.0.1", "--port", "8188", "--highvram", "--disable-smart-memory"],
                                      cwd=str(COMFY_DIR), stdout=open(os.environ.get("TEMP", ".") + "/comfyui_presets.log", "w"), stderr=subprocess.STDOUT)
    return {"starting": True}


@app.post("/api/p/comfy/stop")
def comfy_stop():
    p = _comfy["proc"]
    if p and p.poll() is None:
        p.terminate()
        return {"stopped": True}
    return {"stopped": False, "note": "이 화면에서 켠 ComfyUI만 끌 수 있어요 (다른 방법으로 켠 것은 전부끄기.bat)"}


@app.post("/api/shutdown")
def shutdown():
    _worker["stop"] = True
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return {"bye": True}


def main():
    import uvicorn
    threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}/")).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
