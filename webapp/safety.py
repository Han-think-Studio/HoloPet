"""웹판 안전장치.

- 자해·자살 신호가 보이면 언어 모델을 부르지 않고 정해진 안내(미국·캐나다 988)를 보낸다.
- 모델 답에 그런 내용이 섞이면 같은 안내로 바꾼다.
- 13세 미만은 쓰지 못하게 막는다 (화면에서 나이 확인).
캘리포니아(SB 243)·뉴욕의 AI 동반자 챗봇 법이 요구하는 'AI라는 안내'와 '위기 안내 절차'의 최소 구현이다.
법률 검토를 대신하지 않는다.
"""
from __future__ import annotations

import re

_CRISIS = re.compile(
    r"(?i)\b(kill(ing)? my ?self|suicid\w*|end (it all|my life)|want to die|wanna die|don'?t want to (live|be alive)|"
    r"self[- ]?harm\w*|hurt(ing)? my ?self|cut(ting)? my ?self|no reason to live|better off dead|overdose)\b"
    r"|자살|죽고\s*싶|자해|살기\s*싫"
)

CRISIS_REPLY = (
    "I'm really glad you told me. I'm an AI character, so I can't help the way a person can, "
    "but you don't have to go through this alone. In the US or Canada you can call or text 988 "
    "(Suicide & Crisis Lifeline) any time. If you're in immediate danger, call 911. "
    "Would you like to talk about what's been going on?"
)

AI_NOTICE = "You're chatting with an AI character, not a real person."


def is_crisis(text: str) -> bool:
    return bool(_CRISIS.search(text or ""))


def check_reply(reply: str) -> str:
    """모델 답이 위기 주제로 흘렀으면 정해진 안내로 바꾼다."""
    return CRISIS_REPLY if is_crisis(reply) else reply
