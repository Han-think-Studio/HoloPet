"""Claude API 백엔드 (공식 anthropic SDK). LMStudioClient와 같은 모양(stream/complete)으로 씀.

API 키는 코드나 config에 넣지 않음: 환경변수 ANTHROPIC_API_KEY (또는 `ant auth login`)에서 자동으로 읽음.
"""
from .llm import LLMError

try:
    import anthropic
except ImportError:  # 패키지가 없어도 로컬 모드는 동작해야 함
    anthropic = None

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _split_system(messages: list):
    """prepare_messages 결과에서 system을 떼어내고, user로 시작·역할 교대가 되게 정리."""
    system, rest = "", []
    for m in messages:
        if m["role"] == "system" and not rest:
            system = m["content"]
            continue
        role = "assistant" if m["role"] == "assistant" else "user"
        if rest and rest[-1]["role"] == role:
            rest[-1]["content"] += "\n\n" + m["content"]
        else:
            rest.append({"role": role, "content": m["content"]})
    if not rest or rest[0]["role"] != "user":
        rest.insert(0, {"role": "user", "content": "(대화 시작)"})
    return system, rest


class ClaudeClient:
    def __init__(self):
        if anthropic is None:
            raise LLMError("anthropic 패키지가 없습니다. 설치: python -m pip install anthropic")
        try:
            self.client = anthropic.Anthropic()
        except Exception as e:
            raise LLMError(f"Claude 클라이언트 생성 실패 (API 키 확인: 환경변수 ANTHROPIC_API_KEY): {e}") from e
        self.last_usage = None
        self.last_stop = None

    def _params(self, cfg: dict, messages: list) -> dict:
        system, msgs = _split_system(messages)
        p = {
            "model": cfg.get("model", "claude-opus-5-5"),
            "max_tokens": cfg.get("max_tokens", 2048),
            "messages": msgs,
            "output_config": {"effort": cfg.get("effort", "low")},
            # 캐릭터 설정 등 앞부분이 매번 같으므로 자동 캐싱 → 비용 절약
            "cache_control": {"type": "ephemeral"},
        }
        if system:
            p["system"] = system
        if cfg.get("fallbacks"):
            # 안전 분류기가 거절하면 서버가 다른 모델로 자동 재시도
            p["betas"] = [FALLBACK_BETA]
            p["fallbacks"] = cfg["fallbacks"]
        return p

    def _api(self, p: dict):
        return self.client.beta.messages if "betas" in p else self.client.messages

    @staticmethod
    def _wrap(e: Exception) -> LLMError:
        if anthropic and isinstance(e, anthropic.AuthenticationError):
            return LLMError("Claude API 키가 잘못됐거나 없습니다 (ANTHROPIC_API_KEY).")
        if anthropic and isinstance(e, anthropic.RateLimitError):
            return LLMError("Claude API 사용량 한도에 걸렸습니다. 잠시 뒤 다시 시도하세요.")
        if anthropic and isinstance(e, anthropic.APIStatusError):
            return LLMError(f"Claude API 오류 {e.status_code}: {e.message}")
        if anthropic and isinstance(e, anthropic.APIConnectionError):
            return LLMError("Claude API에 연결할 수 없습니다 (인터넷 확인).")
        return LLMError(f"Claude 오류: {e}")

    def stream(self, cfg: dict, messages: list):
        p = self._params(cfg, messages)
        try:
            with self._api(p).stream(**p) as s:
                for text in s.text_stream:
                    yield text
                final = s.get_final_message()
        except LLMError:
            raise
        except Exception as e:
            raise self._wrap(e) from e
        self.last_usage = final.usage
        self.last_stop = final.stop_reason
        if final.stop_reason == "refusal":
            yield "\n(이 요청은 Claude가 답변을 거절했습니다.)"

    def complete(self, cfg: dict, messages: list) -> str:
        p = self._params(cfg, messages)
        try:
            r = self._api(p).create(**p)
        except Exception as e:
            raise self._wrap(e) from e
        self.last_usage = r.usage
        if r.stop_reason == "refusal":
            return ""
        return "".join(b.text for b in r.content if b.type == "text")
