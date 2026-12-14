"""캐릭터 점검기: 파일이 다 있는지, 없으면 무엇으로 대신하는지 알려 준다.

  python tools/check_character.py            # 전체
  python tools/check_character.py luna_fox   # 하나만
끝 줄이 'CHAR OK' 면 켜는 데 문제 없음. 'CHAR FAIL' 이면 [필수] 줄을 고치면 된다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8")), ""
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def check(key: str) -> tuple[bool, list[str]]:
    lines, ok = [], True

    def must(cond, msg, detail=""):
        nonlocal ok
        ok &= bool(cond)
        lines.append(f"  [{'OK ' if cond else '필수'}] {msg}" + (f"  ({detail})" if detail else ""))

    def opt(cond, msg, fallback):
        lines.append(f"  [{'OK ' if cond else '선택'}] {msg}" + ("" if cond else f"  → 없으면: {fallback}"))

    cp = ROOT / "characters" / f"{key}.json"
    card, err = load(cp) if cp.exists() else (None, "파일 없음")
    must(card is not None, f"카드 characters/{key}.json", err)
    if card is None:
        return False, lines
    d = card.get("data", card)
    ext = d.get("extensions", {}).get("livechat", {})
    must(bool(d.get("name")), "카드 이름(name)")
    must(bool(d.get("first_mes")), "첫 인사(first_mes)")
    opt(bool(d.get("system_prompt") or d.get("personality")), "말투/성격", "기본 말투로 대화")

    lb = ext.get("lorebook") or key
    lp = ROOT / "lorebooks" / f"{lb}.json"
    lore, err = load(lp) if lp.exists() else (None, "")
    if lp.exists():
        must(lore is not None and isinstance(lore.get("entries"), list), f"로어북 lorebooks/{lb}.json", err)
        if lore:
            bad = [i for i, e in enumerate(lore["entries"]) if not e.get("keys") or not e.get("content")]
            must(not bad, "로어북 항목마다 keys·content", f"빠진 항목 {bad}" if bad else f"{len(lore['entries'])}개")
    else:
        opt(False, f"로어북 lorebooks/{lb}.json", "세계관 설정 없이 대화")

    img_key = key if (ROOT / "images" / key).is_dir() else ext.get("images_from", "")
    ib = ROOT / "images" / img_key if img_key else None
    if img_key and img_key != key:
        lines.append(f"  [빌림] 그림은 '{img_key}' 것을 씀 (images/{key}/ 를 만들면 자기 그림)")
    must(ib is not None and ib.is_dir(), "그림 폴더 images/<키>/ 또는 images_from", "" if ib is not None and ib.is_dir() else "둘 다 없음")
    if ib is not None and ib.is_dir():
        full = any((ib / p).is_file() for p in ("sprites/02_full_body.png", "02_full_body.png", "sprites/matrix/stand__signature.png"))
        must(full, "전신 그림 02_full_body.png")
        rig = (ib / "head" / "_rig.json").is_file() and (ib / "head" / "_masks.png").is_file()
        opt(rig, "얼굴 리그(head/_rig.json·_masks.png)", "표정·입모양 없이 전신 그림만 숨쉬기")
        opt((ib / "model_pet.glb").is_file() or (ib / "model.glb").is_file(), "3D 모델 model_pet.glb", "3D 보기 버튼 꺼짐")

    th = ROOT / "themes" / f"{key}.json"
    if th.exists():
        sys.path.insert(0, str(ROOT))
        from livechat.skins import load_theme
        must(load_theme(ROOT, key) is not None, f"화면 색 themes/{key}.json (#rrggbb)")
    en = ROOT / "webapp" / "characters_en" / f"{key}.json"
    opt(en.exists(), f"영어 카드 webapp/characters_en/{key}.json", "영어 배포판에는 안 나옴")

    vis = ROOT / "characters" / f"{key}_visual.json"
    opt(vis.exists(), f"그림 생성 설정 characters/{key}_visual.json", "의상·자세 목록은 기본값(서기)만")

    tts = ext.get("tts", {})
    presets = {v.get("preset") for v in tts.values() if isinstance(v, dict) and v.get("preset")}
    for pr in sorted(presets):
        vp = ROOT / pr
        v, _ = load(vp) if vp.exists() else (None, "")
        opt(v is not None, f"목소리 설정 {pr}", "윈도우 기본 음성 또는 브라우저 음성")
        if v and v.get("ref_wav"):
            opt((ROOT / v["ref_wav"]).is_file(), f"참고 음성 {v['ref_wav']}", "목소리 복제 엔진 대신 기본 음성")
    if not presets:
        opt(False, "목소리 설정", "윈도우 기본 음성 또는 브라우저 음성")
    return ok, lines


def main() -> int:
    keys = sys.argv[1:] or sorted(
        p.stem for p in (ROOT / "characters").glob("*.json")
        if not p.stem.endswith("_visual") and "custom" not in p.stem and not p.stem.startswith("_"))
    all_ok = True
    for k in keys:
        ok, lines = check(k)
        all_ok &= ok
        print(f"■ {k}")
        print("\n".join(lines))
    print("CHAR OK" if all_ok else "CHAR FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
