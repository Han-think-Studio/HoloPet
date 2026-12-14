"""웹판 언어 모델 연결부.

OpenAI 호환 /chat/completions 하나로 다음을 모두 쓴다 (주소·키·모델 이름만 바꾸면 됨):
- 내 PC의 llama-server / LM Studio / Ollama  (돈 0원)
- 무료 등급이 있는 API (Groq, Google Gemini 의 OpenAI 호환 주소 등)
- 나중에 유료 API
HOLOPET_LLM_BASE_URL=mock 이면 가짜 모델로 돌아간다 (테스트·화면 확인용, 돈 0원).
"""
from __future__ import annotations

import json
import random
import re
import time
import urllib.error
import urllib.request


class LLMError(RuntimeError):
    pass


class MockLLM:
    """네트워크 없이 형식만 맞는 답을 돌려주는 가짜 모델."""
    name = "mock"

    def complete(self, messages: list, max_tokens: int = 200) -> str:
        last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        sysmsg = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
        if "FACT EXTRACTION" in sysmsg:
            m = re.search(r"(?i)\bi (?:really )?(?:like|love|enjoy) ([a-z][a-z \-]{2,30})", last)
            return f"The user likes {m.group(1).strip()} | {m.group(1).split()[0]}" if m else "NONE"
        mood = random.Random(len(last)).choice(["smile", "tease", "surprise", "calm"])
        return f"[{mood}] *wags tail* (test reply) You said: {last[:80]}"


class OpenAICompatLLM:
    """표준 라이브러리만 쓰는 OpenAI 호환 클라이언트. 429·5xx·연결 오류는 다시 시도한다."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 60, retries: int = 2,
                 extra: dict | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = (api_key or "").strip()
        self.model = model
        self.timeout = timeout
        self.retries = retries
        self.extra = extra or {}
        self.name = f"{self.base_url} · {model}"

    def complete(self, messages: list, max_tokens: int = 200) -> str:
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens,
                "temperature": 0.8, "stream": False, **self.extra}
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        last_err = None
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(self.base_url + "/chat/completions", data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    d = json.loads(r.read().decode("utf-8"))
                msg = (d.get("choices") or [{}])[0].get("message") or {}
                text = (msg.get("content") or "").strip()
                if not text:
                    raise LLMError("빈 답")
                return text
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", errors="replace")[:200]
                last_err = LLMError(f"HTTP {e.code}: {detail}")
                if e.code not in (429, 500, 502, 503, 504):
                    break  # 키 오류(401) 같은 건 다시 해도 같음
            except (urllib.error.URLError, TimeoutError, LLMError, json.JSONDecodeError) as e:
                last_err = e if isinstance(e, LLMError) else LLMError(str(e))
            time.sleep(min(8.0, 1.5 * (2 ** attempt)))
        raise LLMError(f"언어 모델 호출 실패 ({self.name}): {last_err}")


def make_llm(base_url: str, api_key: str, model: str, timeout: float = 60):
    if not base_url or base_url.strip().lower() == "mock":
        return MockLLM()
    return OpenAICompatLLM(base_url, api_key, model or "local", timeout=timeout)
