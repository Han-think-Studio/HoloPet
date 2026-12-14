"""두 펫 대화: 같은 언어 모델 하나로 두 캐릭터가 번갈아 말한다.

- 메인 펫: 지금 화면의 bot (사용자 기억·기록 그대로)
- 짝꿍 펫: 같은 설정의 복사본으로 만든 Bot. 음성은 끄고(브라우저 음성으로 대신),
  자기 평소 기억은 읽기만 하고 저장하지 않으며, 사용자 장기기록도 남기지 않는다.
- 차례는 순서대로 하나씩 (언어 모델을 동시에 두 번 부르지 않음 → 작은 PC에서도 안전)
"""
from __future__ import annotations

import copy
from typing import Callable, Iterator

from .app import Bot

MAX_ROUNDS = 3


def make_partner(cfg: dict, key: str) -> Bot:
    c = copy.deepcopy(cfg)
    c.setdefault("tts", {})["enabled"] = False
    c.setdefault("memory", {})["save"] = False
    c.setdefault("records", {})["enabled"] = False
    return Bot(c, key)


def plan(main: Bot, partner: Bot, user_text: str, rounds: int) -> Iterator[tuple[Bot, str, bool]]:
    """(누가, 무엇을 듣고 말하나, 사용자 말인가) 차례를 만든다. 앞 차례 답은 send()로 받는다."""
    rounds = max(1, min(MAX_ROUNDS, int(rounds or 1)))
    mn, pn, un = main.char.name, partner.char.name, main.char.user_name
    if user_text:
        last = yield (main, user_text, True)
        partner.hear(un, user_text)
    else:
        last = yield (main, f"(옆에 {pn}가 놀러 와 있다. {pn}에게 먼저 짧게 말을 걸어.)", False)
    for i in range(rounds):
        cue = f"{mn}: {last}\n({un}도 옆에서 듣고 있다. {mn}의 말에 너답게 짧게 반응해.)"
        last = yield (partner, cue, False)
        if i == rounds - 1:
            main.hear(pn, last)
            break
        last = yield (main, f"{pn}: {last}\n({pn}의 말에 짧게 반응해.)", False)


def run(main: Bot, partner: Bot, user_text: str, rounds: int,
        on_turn: Callable[[Bot, bool], None], on_done_turn: Callable[[Bot, str], None]) -> None:
    g = plan(main, partner, user_text, rounds)
    who, text, is_user = next(g)
    while True:
        on_turn(who, who is main)
        reply = who.reply(text, record=is_user)
        on_done_turn(who, reply)
        try:
            who, text, is_user = g.send(reply)
        except StopIteration:
            break
