"""레코드 방식 장기기억.

- turns.jsonl : 모든 대화 턴을 한 줄씩 그대로 쌓음 (지우지 않는 원본 기록)
- facts.jsonl : 대화에서 뽑은 '오래 기억할 사실' (한 줄 = 사실 1개 + 찾기용 키워드)
- extract_log.jsonl : 사실 뽑기 시도 기록 (성공/재시도/실패) → 작은 모델 안정화 점검용

작은 모델이 한 번에 많은 걸 못 하므로:
1) 최근 몇 턴만 잘라서 helper 모델에 '사실 | 키워드' 형식으로 뽑게 하고
2) 형식 검증에 실패하면 더 엄격한 지시로 한 번 더 시도하고
3) 통과한 줄만 중복 없이 쌓는다.
대화할 때는 지금 말과 키워드·글자 겹침이 큰 사실 몇 개만 프롬프트에 넣는다.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

_HANGUL = re.compile(r"[가-힣]")
_TOKEN = re.compile(r"[가-힣A-Za-z0-9]{2,}")
# 키워드로 쓰기엔 너무 흔한 말
_STOP = {"그리고", "그래서", "하지만", "사용자", "캐릭터", "대화", "오늘", "지금", "정말", "진짜", "그냥", "있다", "한다",
         "했다", "좋아", "좋다", "에게", "에서", "으로", "이다", "자기", "우리", "너무", "조금", "많이"}
_JOSA = re.compile(r"(은|는|이|가|을|를|에|의|와|과|도|로|으로|에서|에게|한테|이야|야|이다|다|요)$")

REMEMBER_RE = re.compile(r"^\s*(?:기억해|기억해줘|기억해 줘|메모해|잊지 마)\s*[:：,.!]?\s*(.+)$")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _norm(text: str) -> str:
    return re.sub(r"[\s.,!?~…'\"]+", "", text)


def _bigrams(text: str) -> set[str]:
    s = _norm(text)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def keywords_of(text: str, limit: int = 6) -> list[str]:
    out = []
    for t in _TOKEN.findall(text):
        t = _JOSA.sub("", t)
        if len(t) < 2 or t in _STOP or t in out:
            continue
        out.append(t)
        if len(out) >= limit:
            break
    return out


def parse_fact_lines(raw: str) -> list[dict]:
    """helper 출력 → [{text, keys}] . 형식: '- 사실 | 키워드, 키워드'. 검증 통과한 줄만."""
    facts = []
    for line in (raw or "").splitlines():
        line = line.strip().lstrip("-*•·0123456789.) ").strip()
        if not line or line in ("없음", "(없음)"):
            continue
        text, _, keys = line.partition("|")
        text = text.strip().strip('"').strip()
        if not (4 <= len(text) <= 120) or not _HANGUL.search(text):
            continue
        ks = [k.strip() for k in re.split(r"[,，、/]", keys) if k.strip()]
        ks = [k for k in ks if 1 < len(k) <= 12][:6] or keywords_of(text)
        facts.append({"text": text, "keys": ks})
    return facts


class RecordStore:
    def __init__(self, folder: Path, enabled: bool = True):
        self.dir = Path(folder)
        self.enabled = enabled
        self._lock = threading.Lock()
        self._busy = False
        self.facts: list[dict] = []
        self._turn_count = 0
        if enabled:
            self.dir.mkdir(parents=True, exist_ok=True)
            self.facts = self._read("facts.jsonl")
            self._turn_count = sum(1 for _ in self._iter("turns.jsonl"))

    # ---------- 파일 ----------
    def _iter(self, name: str):
        p = self.dir / name
        if not p.exists():
            return
        with p.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue  # 깨진 줄은 건너뜀 (나머지 기록은 살림)

    def _read(self, name: str) -> list[dict]:
        return list(self._iter(name))

    def _append(self, name: str, obj: dict):
        if not self.enabled:
            return
        with (self.dir / name).open("a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    # ---------- 턴 ----------
    def append_turn(self, role: str, text: str):
        if not self.enabled or not text:
            return
        with self._lock:
            self._turn_count += 1
            n = self._turn_count
        self._append("turns.jsonl", {"n": n, "ts": _now(), "role": role, "text": text})

    def recent_turns(self, k: int) -> list[dict]:
        if not self.enabled:
            return []
        return self._read("turns.jsonl")[-k:]

    @property
    def turn_count(self) -> int:
        return self._turn_count

    # ---------- 사실 ----------
    def add_fact(self, text: str, keys: list[str] | None = None, source: str = "auto") -> bool:
        """중복(글자 겹침 80% 이상)이면 False."""
        text = (text or "").strip()
        if not self.enabled or not text:
            return False
        bg = _bigrams(text)
        with self._lock:
            for f in self.facts:
                fb = _bigrams(f["text"])
                if bg and fb and len(bg & fb) / max(1, min(len(bg), len(fb))) >= 0.8:
                    return False
            fact = {"id": len(self.facts) + 1, "ts": _now(), "text": text,
                    "keys": keys or keywords_of(text), "source": source}
            self.facts.append(fact)
        self._append("facts.jsonl", fact)
        return True

    def select(self, query: str, budget_chars: int = 400, top_k: int = 5) -> str:
        if not self.enabled or not self.facts or not query:
            return ""
        q = query.lower()
        qb = _bigrams(q)
        scored = []
        for i, f in enumerate(self.facts):
            key_hits = sum(1 for k in f.get("keys", []) if k and k.lower() in q)
            fb = _bigrams(f["text"].lower())
            overlap = len(qb & fb) / max(1, len(fb)) if fb else 0.0
            score = key_hits * 2 + overlap * 3 + (0.5 if f.get("source") == "user" else 0)
            if key_hits or overlap >= 0.25:
                scored.append((score, i, f))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        out, used = [], 0
        for _, _, f in scored[:top_k]:
            if used + len(f["text"]) > budget_chars:
                continue
            out.append(f"- {f['text']}")
            used += len(f["text"])
        return "\n".join(out)

    # ---------- 자동 추출 (백그라운드, 재시도·검증) ----------
    def maybe_extract(self, every_turns: int, complete_fn, char_name: str, user_name: str):
        """user 턴이 every_turns 번 쌓일 때마다 최근 턴에서 사실을 뽑는다. complete_fn(prompt)->str"""
        if not self.enabled or every_turns <= 0:
            return
        with self._lock:
            if self._busy or self._turn_count == 0 or self._turn_count % (every_turns * 2) != 0:
                return
            self._busy = True
        turns = self.recent_turns(every_turns * 2)

        def work():
            try:
                self.extract_now(turns, complete_fn, char_name, user_name)
            finally:
                with self._lock:
                    self._busy = False

        threading.Thread(target=work, daemon=True).start()

    def extract_now(self, turns: list[dict], complete_fn, char_name: str, user_name: str) -> int:
        convo = "\n".join(f"{user_name if t['role'] == 'user' else char_name}: {t['text']}" for t in turns)
        known = "\n".join(f"- {f['text']}" for f in self.facts[-15:]) or "(없음)"
        prompts = [
            (f"아래 대화에서 {user_name}에 대해 오래 기억할 사실(이름, 좋아하는 것, 싫어하는 것, 약속, 일정, 관계 변화)만 골라라.\n"
             f"한 줄에 하나씩 '- 사실 | 키워드, 키워드' 형식으로 3줄 이내로 쓴다. 이미 아는 사실은 쓰지 않는다. 없으면 '없음'만 쓴다.\n\n"
             f"[이미 아는 사실]\n{known}\n\n[대화]\n{convo}"),
            (f"형식을 꼭 지켜라. 예시:\n- {user_name}는 캐모마일 차를 좋아한다 | 캐모마일, 차\n"
             f"위 예시처럼 '- 문장 | 키워드, 키워드' 줄만 3줄 이내로 쓴다. 다른 말은 쓰지 않는다. 기억할 게 없으면 '없음'.\n\n[대화]\n{convo}"),
        ]
        added = 0
        for attempt, prompt in enumerate(prompts, 1):
            try:
                raw = complete_fn(prompt) or ""
            except Exception as e:  # 모델 오류도 기록만 하고 대화는 계속
                self._append("extract_log.jsonl", {"ts": _now(), "attempt": attempt, "ok": False, "error": str(e)[:200]})
                time.sleep(2)
                continue
            facts = parse_fact_lines(raw)
            said_none = raw.strip().strip("-").strip() in ("없음", "(없음)")
            for f in facts:
                if self.add_fact(f["text"], f["keys"], source="auto"):
                    added += 1
            ok = bool(facts) or said_none
            self._append("extract_log.jsonl", {"ts": _now(), "attempt": attempt, "ok": ok,
                                                "parsed": len(facts), "added": added, "raw": raw[:300]})
            if ok:
                break
        return added
