"""새 펫 캐릭터 뼈대 만들기 (코드 수정 없이 캐릭터 추가).

예)
  python tools/new_character.py mint_rabbit --name 민트 --species 토끼 --look-from chloe_cat
  python tools/new_character.py mint_rabbit --name 민트 --species 토끼 --personality "느긋하고 다정함" --call-user 주인님

만드는 파일 (이미 있으면 건드리지 않음, --force 로 덮어쓰기):
  characters/<키>.json         카드 (SFW 기본값, 나중에 직접 다듬기)
  lorebooks/<키>.json          캐릭터 설정 3개 + 공용 세계관 항목
  voices/<키>.json             목소리 설정 (--voice-from 캐릭터 것을 복사, 없으면 생략)
그림은 복사하지 않고 카드에 images_from 으로 빌려 쓴다. images/<키>/ 폴더를 만들면 자동으로 자기 그림을 쓴다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


def write_json(p: Path, data: dict, force: bool) -> str:
    if p.exists() and not force:
        return f"  [그대로] {p.relative_to(ROOT)} (이미 있음)"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return f"  [만듦]   {p.relative_to(ROOT)}"


def shared_world(src_key: str) -> list[dict]:
    p = ROOT / "lorebooks" / f"{src_key}.json"
    if not p.exists():
        return []
    d = json.loads(p.read_text(encoding="utf-8"))
    return [e for e in d.get("entries", []) if "{{char}}" not in e.get("content", "")]


def main() -> int:
    ap = argparse.ArgumentParser(description="새 펫 캐릭터 뼈대 만들기")
    ap.add_argument("key", help="영문 소문자 키 (예: mint_rabbit)")
    ap.add_argument("--name", required=True, help="부를 이름 (예: 민트)")
    ap.add_argument("--species", default="수인", help="종족 (예: 토끼, 여우)")
    ap.add_argument("--age", default="성인", help="나이 표기 (예: 24세). 성인만 허용")
    ap.add_argument("--personality", default="다정하고 호기심이 많으며 장난을 조금 좋아한다")
    ap.add_argument("--call-user", default="", help="사용자 호칭 (비우면 이름)")
    ap.add_argument("--look-from", default="luna_fox", help="그림을 빌려 올 캐릭터 키")
    ap.add_argument("--voice-from", default="", help="목소리 설정을 복사할 캐릭터 키")
    ap.add_argument("--force", action="store_true", help="이미 있는 파일 덮어쓰기")
    a = ap.parse_args()

    if not KEY_RE.match(a.key):
        print("키는 영문 소문자로 시작하고 소문자·숫자·_ 만 2~32자로 써 주세요. 예: mint_rabbit")
        return 2
    if not (ROOT / "images" / a.look_from).is_dir():
        print(f"--look-from '{a.look_from}' 그림 폴더(images/{a.look_from})가 없습니다.")
        return 2

    tts = {"sapi": {"voice": "Heami", "rate": 0, "volume": 100, "pitch": "default"}}
    out = []
    if a.voice_from:
        vsrc = ROOT / "voices" / f"{a.voice_from}.json"
        if vsrc.exists():
            v = json.loads(vsrc.read_text(encoding="utf-8"))
            v["_note"] = f"{a.voice_from} 목소리 설정 복사본 ('{a.name}'용, 나중에 바꾸기)"
            out.append(write_json(ROOT / "voices" / f"{a.key}.json", v, a.force))
            for eng in ("qwentts", "cosyvoice", "gptsovits"):
                tts[eng] = {"preset": f"voices/{a.key}.json", "name": a.key}
        else:
            print(f"  [안내] voices/{a.voice_from}.json 이 없어 목소리는 기본(윈도우 음성)만 씁니다.")

    card = {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {
            "name": a.name,
            "description": f"{a.age} {a.species} 수인. 별빛 숲 길드 라운지에서 {{{{user}}}}와 함께 지내는 펫 파트너. 귀와 꼬리에 기분이 그대로 드러난다.",
            "personality": a.personality,
            "scenario": f"{a.name}의 공간에서 {{{{user}}}}와 편하게 이야기하는 시간.",
            "first_mes": f"[웃음] *꼬리를 살랑이며 반갑게 다가온다.* 왔구나! 오늘은 무슨 이야기 할까?",
            "mes_example": (
                "<START>\n{{user}}: 오늘 좀 피곤해.\n"
                f"{{{{char}}}}: [기본] *귀를 살짝 내리고 옆에 앉는다.* 많이 힘들었구나. 따뜻한 차 한 잔 줄까?"
            ),
            "system_prompt": (
                "{{char}}는 {{user}}에게 친근한 반말을 쓴다. 2~4문장으로 짧게 답하고, "
                "행동은 *별표* 안에 짧게 쓴다. 귀와 꼬리로 기분을 드러낸다."
            ),
            "creator_notes": f"new_character.py 로 만든 뼈대 ({a.key})",
            "tags": [a.name, a.species],
            "extensions": {
                "livechat": {
                    "lorebook": a.key,
                    "max_reply_sentences": 4,
                    "call_user": a.call_user,
                    "images_from": a.look_from,
                    "tts": tts,
                    "mode": "roleplay",
                }
            },
        },
    }
    out.insert(0, write_json(ROOT / "characters" / f"{a.key}.json", card, a.force))

    lore = {
        "name": a.key,
        "entries": [
            {"keys": ["꼬리", "귀"], "content": f"{{{{char}}}}의 {a.species} 꼬리와 귀는 기분에 따라 솔직하게 움직인다.", "priority": 6},
            {"keys": ["취미", "좋아하", "심심"], "content": "{{char}}는 산책과 따뜻한 차 마시기를 좋아한다.", "priority": 4},
            {"keys": ["직업", "하는 일"], "content": "{{char}}는 길드 라운지에서 손님을 맞고 작은 일을 돕는다.", "priority": 4},
        ] + shared_world(a.look_from),
    }
    out.insert(1, write_json(ROOT / "lorebooks" / f"{a.key}.json", lore, a.force))

    print("\n".join(out))
    print(f"\n다음: python tools/check_character.py {a.key}   (점검)")
    print(f"켜기: 홀로펫_캐릭터.bat {a.key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
