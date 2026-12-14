"""몸 상태 엔진: 감정 태그 + *행동 지문* → 꼬리·귀·호흡 값.

기획서의 sync_metadata(emotion_weights / body_triggers) 형식을 그대로 쓰되,
작은 모델이 숫자를 직접 뽑게 하지 않고 규칙으로 계산한다 (형식이 깨질 일이 없음).
값은 턴마다 이전 값과 보간(Lerp)해서 모션이 튀지 않게 한다.
"""
from __future__ import annotations

import re
import time

PROTOCOL_VERSION = "1.0"

# 감정별 기본 자세: (꼬리 흔들림 0~1, 귀 세움 0~1, 호흡 bpm)
EMO_BASE = {
    "idle":      (0.20, 0.50, 14.0),
    "smile":     (0.75, 0.70, 16.0),
    "tease":     (0.55, 0.75, 15.0),
    "pout":      (0.10, 0.20, 18.0),
    "surprise":  (0.30, 1.00, 22.0),
    "seductive": (0.35, 0.60, 12.0),
}
EMO_WEIGHTS = {
    "idle":      {"affection": 0.4, "excitement": 0.2, "calm": 0.8},
    "smile":     {"affection": 0.8, "excitement": 0.5, "calm": 0.6},
    "tease":     {"affection": 0.6, "excitement": 0.6, "calm": 0.4},
    "pout":      {"affection": 0.4, "excitement": 0.3, "calm": 0.2},
    "surprise":  {"affection": 0.4, "excitement": 0.9, "calm": 0.1},
    "seductive": {"affection": 0.9, "excitement": 0.5, "calm": 0.5},
}

# *행동 지문* 규칙: (패턴, 꼬리 변화, 귀 변화, 호흡 변화)
ACTION_RULES = [
    (r"꼬리.{0,6}(살랑|흔들|탁탁|붕붕|휘휘)|살랑", +0.30, 0.0, 0.0),
    (r"꼬리.{0,6}(감추|말아|내리|축)", -0.35, -0.10, 0.0),
    (r"귀.{0,6}(쫑긋|세우|번쩍)|쫑긋", 0.0, +0.30, 0.0),
    (r"귀.{0,6}(처지|눕|접|내려)|시무룩|축 처", -0.20, -0.40, 0.0),
    (r"파르르|두근|헉|숨이 가빠|깜짝", +0.05, +0.15, +4.0),
    (r"하아|한숨|나른|느긋|눈을 감", 0.0, -0.05, -3.0),
    (r"골골|가르랑|그르릉", +0.10, 0.0, -2.0),
    (r"폴짝|펄쩍|깡충|환호", +0.25, +0.20, +3.0),
    # 영어 행동 지문 (웹 영어판)
    (r"(?i)tail.{0,12}(wag|swish|sway|flick)|wags", +0.30, 0.0, 0.0),
    (r"(?i)tail.{0,12}(tuck|droop|curl|lower)", -0.35, -0.10, 0.0),
    (r"(?i)ears?.{0,10}(perk|prick|twitch|stand)", 0.0, +0.30, 0.0),
    (r"(?i)ears?.{0,10}(droop|flatten|fold|lower)|sulk", -0.20, -0.40, 0.0),
    (r"(?i)gasp|startle|flinch|heart (races|pounds)", +0.05, +0.15, +4.0),
    (r"(?i)sigh|yawn|relax|closes? (her|his|their) eyes|stretches", 0.0, -0.05, -3.0),
    (r"(?i)purr|rumble", +0.10, 0.0, -2.0),
    (r"(?i)hops?|bounces?|jumps?|cheers?", +0.25, +0.20, +3.0),
]
_ACT = re.compile(r"\*([^*]{1,80})\*")


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def target_from(emotion: str | None, text: str) -> tuple[float, float, float]:
    tail, ear, bpm = EMO_BASE.get(emotion or "idle", EMO_BASE["idle"])
    acts = " ".join(_ACT.findall(text or "")) or (text or "")
    for pat, dt, de, db in ACTION_RULES:
        if re.search(pat, acts):
            tail, ear, bpm = tail + dt, ear + de, bpm + db
    return clamp(tail, 0.0, 1.0), clamp(ear, 0.0, 1.0), clamp(bpm, 8.0, 30.0)


class BodyState:
    def __init__(self, persona_id: str, alpha: float = 0.6):
        self.persona_id = persona_id
        self.alpha = alpha  # 새 목표 쪽으로 얼마나 옮길지 (0~1)
        self.tail, self.ear, self.bpm = EMO_BASE["idle"]
        self.emotion = "idle"
        self.lamport = 0  # 두 마리 대화 등에서 순서 판단용 논리 시계

    def update(self, emotion: str | None, text: str) -> dict:
        tt, te, tb = target_from(emotion, text)
        a = self.alpha
        self.tail += (tt - self.tail) * a
        self.ear += (te - self.ear) * a
        self.bpm += (tb - self.bpm) * a
        self.emotion = emotion or "idle"
        self.lamport += 1
        return self.payload()

    def payload(self) -> dict:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "timestamp_ms": int(time.time() * 1000),
            "lamport": self.lamport,
            "sender_persona_id": self.persona_id,
            "emotion": self.emotion,
            "emotion_weights": EMO_WEIGHTS.get(self.emotion, EMO_WEIGHTS["idle"]),
            "body_triggers": {
                "tail_wag_speed": round(self.tail, 3),
                "ear_perk": round(self.ear, 3),
                "breathing_rate_bpm": round(self.bpm, 1),
            },
        }
