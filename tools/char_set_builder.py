"""캐릭터셋 메타 읽기 (공개 저장소용 최소 구현).

livechat/web.py 의 sprite_set() 이 이 모듈의 함수 5개를 부른다.
원래 쓰던 캐릭터 제작소 버전이 없어도 서버가 켜지도록,
characters/<id>_visual.json 에 적힌 목록을 그대로 돌려주고
비어 있으면 안전한 기본값을 돌려준다.
"""
from __future__ import annotations

DEFAULT_OUTFITS = [{"id": "signature", "label": "시그니처 의상", "group": "daily"}]
DEFAULT_STANCES = [{"id": "stand", "label": "서기", "has_outfits": True}]


def _items(value) -> list[dict]:
    """list 또는 {"stages": [...]} 형태를 [{"id":..}, ...] 로 맞춤. id 없는 항목은 버림."""
    if isinstance(value, dict):
        value = value.get("stages") or value.get("items") or []
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, dict) and v.get("id")]


def outfit_stages_for(vv: dict) -> list[dict]:
    out = []
    for o in _items((vv or {}).get("outfit_stages")):
        out.append({"id": o["id"], "label": o.get("label", o["id"]), "group": o.get("group", "daily")})
    return out or [dict(o) for o in DEFAULT_OUTFITS]


def stances_for(vv: dict) -> list[dict]:
    out = [dict(s) for s in DEFAULT_STANCES]
    seen = {"stand"}
    for s in _items((vv or {}).get("stances")):
        if s["id"] in seen:
            continue
        seen.add(s["id"])
        out.append({"id": s["id"], "label": s.get("label", s["id"]), "has_outfits": bool(s.get("has_outfits", False))})
    return out


def adult_stances_for(vv: dict) -> list[dict]:
    return [{k: a.get(k) for k in ("id", "label", "stage", "rhythm") if k in a} for a in _items((vv or {}).get("adult_stances"))]


def custom_slots_for(vv: dict) -> list[dict]:
    return [{k: c.get(k) for k in ("id", "label", "rhythm", "cutout") if k in c} for c in _items((vv or {}).get("custom_slots"))]


def foregrounds_for(vv: dict) -> list[dict]:
    src = (vv or {}).get("foregrounds")
    if src is None:
        src = ((vv or {}).get("pack") or {}).get("foregrounds")
    return [{k: f.get(k) for k in ("id", "label", "stance_bind", "spot") if k in f} for f in _items(src)]
