"""HoloPet 동작 점검 (실제 모델 없이).

1) 가짜 언어 모델 서버를 켜고
2) 임시 설정으로 화면 서버(livechat.web)를 음성 없이 켠 뒤
3) /api/state, 3D 라이브러리, 캐릭터 3D 모델, /api/chat 스트리밍을 차례로 확인하고
4) 레코드 장기기억이 서버를 껐다 켠 뒤에도 프롬프트에 다시 들어가는지 확인한다.
사용자 설정 파일과 대화 기억 파일은 건드리지 않는다.

실행: python tools/smoke_test.py [--char luna_fox] [--real]
  --real  : 가짜 대신 config_pet_lite.json 의 실제 언어 모델 주소로 대화까지 시험
결과: 마지막 줄에 SMOKE OK 또는 SMOKE FAIL
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAKE_PORT = 18234
WEB_PORT = 18765


def get(url: str, timeout: float = 3):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def wait_ok(url: str, secs: float, proc: subprocess.Popen | None = None) -> bool:
    end = time.time() + secs
    while time.time() < end:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            if get(url, 2)[0] == 200:
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def chat(text: str, timeout: float, path: str = "/api/chat", **extra) -> list[dict]:
    req = urllib.request.Request(
        f"http://127.0.0.1:{WEB_PORT}{path}",
        data=json.dumps({"text": text, **extra}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    events = []
    with urllib.request.urlopen(req, timeout=timeout) as r:
        buf = ""
        for raw in r:
            buf += raw.decode("utf-8", errors="replace")
            while "\n\n" in buf:
                part, buf = buf.split("\n\n", 1)
                if part.startswith("data: "):
                    events.append(json.loads(part[6:]))
    return events


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--char", default="luna_fox")
    ap.add_argument("--real", action="store_true")
    a = ap.parse_args()

    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, info: str = ""):
        results.append((name, ok, info))
        print(f"  [{'OK ' if ok else 'XX '}] {name}" + (f"  ({info})" if info else ""), flush=True)

    base = json.loads((ROOT / "config_pet_lite.json").read_text(encoding="utf-8"))
    cfg = json.loads(json.dumps(base))
    if not a.real:
        cfg["endpoint"] = f"http://127.0.0.1:{FAKE_PORT}/v1"
        cfg["llama_server"] = {**cfg.get("llama_server", {}), "auto_start": False}
    cfg["character"] = a.char
    cfg.setdefault("web", {})["character"] = a.char
    cfg["memory"] = {**cfg.get("memory", {}), "save": False}
    cfg.setdefault("tts", {})["enabled"] = False

    tmp = Path(tempfile.mkdtemp(prefix="holopet_smoke_"))
    cfg["records"] = {"enabled": True, "dir": str(tmp / "records"), "extract_every_turns": 1, "budget_chars": 400, "top_k": 5}
    dump = tmp / "last_request.json"
    cfg_path = tmp / "config_smoke.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    procs: list[subprocess.Popen] = []
    log = open(tmp / "web.log", "w", encoding="utf-8")
    env = {**os.environ, "LIVECHAT_CONFIG": str(cfg_path), "LIVECHAT_CHAR": a.char, "PYTHONUTF8": "1",
           "FAKE_LLM_DUMP": str(dump)}

    def start_web() -> bool:
        web = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "livechat.web", "--port", str(WEB_PORT), "--no-browser", "--no-tts"],
                               cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
        procs.append(web)
        return wait_ok(f"http://127.0.0.1:{WEB_PORT}/api/state", 120 if a.real else 40, web)

    def stop_web():
        try:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{WEB_PORT}/api/shutdown", method="POST"), timeout=2)
        except Exception:
            pass
        end = time.time() + 10
        while time.time() < end:
            try:
                get(f"http://127.0.0.1:{WEB_PORT}/api/state", 1)
                time.sleep(0.3)
            except Exception:
                break

    try:
        if not a.real:
            procs.append(subprocess.Popen([sys.executable, str(ROOT / "tools" / "fake_llm_server.py"), "--port", str(FAKE_PORT)],
                                          env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            check("가짜 언어 모델 서버", wait_ok(f"http://127.0.0.1:{FAKE_PORT}/v1/models", 15, procs[-1]))
        up = start_web()
        check("화면 서버 켜짐 (/api/state)", up, "" if up else f"로그: {tmp / 'web.log'}")
        if not up:
            return finish(results, tmp)

        st = json.loads(get(f"http://127.0.0.1:{WEB_PORT}/api/state")[1])
        check("캐릭터 로드", st.get("char") == a.char, f"{st.get('char')} / {st.get('name')}")
        check("캐릭터 목록", len(st.get("chars", [])) >= 1, ", ".join(st.get("chars", [])))
        fb = (st.get("sprites") or {}).get("fullbody")
        check("2D 전신·표정 세트", bool(fb and fb.get("expression") and fb.get("mouth")),
              f"표정 {len((fb or {}).get('expression', {}))} · 입모양 {len((fb or {}).get('mouth', {}))}")
        check("음성 대체 경로 신호", isinstance(st.get("tts_browser_fallback"), bool))

        code, body = get(f"http://127.0.0.1:{WEB_PORT}/vendor/three.min.js")
        check("3D 라이브러리 three.js", code == 200 and len(body) > 100000, f"{len(body)//1024} KB")
        code, body = get(f"http://127.0.0.1:{WEB_PORT}/vendor/GLTFLoader.js")
        check("3D 모델 로더 GLTFLoader", code == 200 and b"GLTFLoader" in body)
        if st.get("has_3d"):
            code, body = get(f"http://127.0.0.1:{WEB_PORT}{st['model_3d_pet']}")
            check("캐릭터 3D 모델 파일", code == 200 and body[:4] == b"glTF", f"{len(body)//1024} KB")
            code, body = get(f"http://127.0.0.1:{WEB_PORT}/js/pet3d_rig.js")
            check("3D 뼈대 애니메이션 스크립트", code == 200 and b"HoloRig" in body)
            if st.get("model_3d_rig"):
                code, body = get(f"http://127.0.0.1:{WEB_PORT}{st['model_3d_rig']}")
                check("뼈대 붙은 3D 모델", code == 200 and body[:4] == b"glTF" and b'"skins"' in body[:20000],
                      f"{len(body)//1024} KB")

        lb = ROOT / "lorebooks" / f"{a.char}.json"
        n = len(json.loads(lb.read_text(encoding="utf-8")).get("entries", [])) if lb.exists() else 0
        check("로어북", n > 0, f"{n}개 항목")

        try:
            evs = chat("안녕! 오늘 꼬리 기분 어때? 허브차 있어?", 300 if a.real else 30)
        except Exception as e:
            evs = []
            check("대화 스트리밍", False, str(e))
        if evs:
            toks = "".join(e.get("v", "") for e in evs if e.get("t") == "token")
            errs = [e.get("v") for e in evs if e.get("t") == "error"]
            emo = [e.get("v") for e in evs if e.get("t") == "emotion"]
            check("대화 스트리밍 (글자 조각)", bool(toks) and not errs, (toks[:40] + "…") if toks else "; ".join(map(str, errs)))
            check("감정 태그 → 표정", bool(emo), ", ".join(map(str, emo)))
            body = [e.get("v") for e in evs if e.get("t") == "body"]
            bt = (body[-1] or {}).get("body_triggers", {}) if body else {}
            check("몸 상태 신호 (꼬리·귀·호흡)", {"tail_wag_speed", "ear_perk", "breathing_rate_bpm"} <= set(bt),
                  ", ".join(f"{k}={v}" for k, v in bt.items()))
            check("응답 끝 신호", any(e.get("t") == "done" for e in evs))

        # ---- 레코드 장기기억 ----
        try:
            chat("기억해: 내 생일은 3월 14일이야", 300 if a.real else 30)
            time.sleep(3 if a.real else 1.5)  # 백그라운드 사실 뽑기 대기
            rec = json.loads(get(f"http://127.0.0.1:{WEB_PORT}/api/records")[1])
            facts = rec.get("facts", [])
            check("기억해 명령 → 사실 저장", any(f.get("source") == "user" and "3월 14일" in f.get("text", "") for f in facts),
                  f"사실 {len(facts)}개 · 턴 {rec.get('turns')}")
            if not a.real:
                check("대화에서 사실 자동 추출(재시도·검증)", any(f.get("source") == "auto" for f in facts),
                      ", ".join(f.get("text", "") for f in facts if f.get("source") == "auto"))
            stop_web()
            check("서버 다시 켜기", start_web())
            chat("내 생일 언제인지 알아?", 300 if a.real else 30)
            if not a.real:
                sent = dump.read_text(encoding="utf-8") if dump.exists() else ""
                check("다시 켠 뒤 기억이 프롬프트에 들어감", "3월 14일" in sent)
            rec2 = json.loads(get(f"http://127.0.0.1:{WEB_PORT}/api/records")[1])
            check("기록이 재시작 후에도 남음", rec2.get("turns", 0) >= rec.get("turns", 0) + 2, f"턴 {rec2.get('turns')}")
        except Exception as e:
            check("레코드 장기기억", False, str(e))

        # ---- 두 펫 대화 ----
        try:
            st = json.loads(get(f"http://127.0.0.1:{WEB_PORT}/api/state")[1])
            others = [c for c in st.get("chars", []) if c != st.get("char")]
            if not others:
                check("두 펫 대화", False, "짝꿍으로 고를 다른 캐릭터가 없음")
            else:
                before = json.loads(get(f"http://127.0.0.1:{WEB_PORT}/api/records")[1]).get("turns", 0)
                evs = chat("둘이 인사해 봐", 300 if a.real else 30, path="/api/duo", partner=others[0], rounds=2)
                turns = [e for e in evs if e.get("t") == "turn"]
                errs = [e.get("v") for e in evs if e.get("t") == "error"]
                names = " → ".join(t.get("name", "?") for t in turns)
                check("두 펫 대화 (차례 4번: 메인→짝꿍→메인→짝꿍)",
                      len(turns) == 4 and [t["main"] for t in turns] == [True, False, True, False] and not errs,
                      names or "; ".join(map(str, errs)))
                check("두 펫 대화 글자 조각", sum(1 for e in evs if e.get("t") == "token") > 4)
                time.sleep(0.5)
                after = json.loads(get(f"http://127.0.0.1:{WEB_PORT}/api/records")[1]).get("turns", 0)
                check("펫끼리 말은 사용자 기록에 안 섞임", after == before + 2, f"턴 {before} → {after}")
        except Exception as e:
            check("두 펫 대화", False, str(e))
    finally:
        stop_web()
        for p in procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except Exception:
                    p.kill()
        log.close()
    return finish(results, tmp)


def finish(results, tmp: Path) -> int:
    bad = [r for r in results if not r[1]]
    print(f"\n임시 폴더(로그): {tmp}")
    print("SMOKE OK" if not bad else f"SMOKE FAIL ({len(bad)}개 실패)")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
