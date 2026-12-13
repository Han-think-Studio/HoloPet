"""LM Studio (OpenAI 호환) 클라이언트. 표준 라이브러리만 사용."""
import json
import urllib.request
import urllib.error


class LLMError(RuntimeError):
    pass


class LMStudioClient:
    def __init__(self, endpoint: str, timeout: float = 300, api_key: str = ""):
        self.endpoint = endpoint.rstrip("/")
        self.timeout = timeout
        self.api_key = (api_key or "").strip()

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json; charset=utf-8"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def list_models(self) -> list[str]:
        req = urllib.request.Request(self.endpoint + "/models", headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                d = json.loads(resp.read().decode("utf-8"))
            return [m["id"] for m in (d.get("data") or []) if isinstance(m, dict) and m.get("id")]
        except Exception as e:
            raise LLMError(f"LLM 서버 연결 실패 ({self.endpoint}): {e}") from e

    def _request(self, body: dict):
        req = urllib.request.Request(
            self.endpoint + "/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:300]
            raise LLMError(f"LLM 서버 오류 {e.code} (모델 {body.get('model')}): {detail}") from e
        except urllib.error.URLError as e:
            raise LLMError(
                f"LLM 서버 연결 실패 ({self.endpoint}). 서버가 켜져 있는지 확인하세요: {e}"
            ) from e

    @staticmethod
    def _body(model_cfg: dict, messages: list, stream: bool) -> dict:
        body = {
            "model": model_cfg["model"],
            "messages": messages,
            "stream": stream,
        }
        for k in ("max_tokens", "temperature", "top_p", "repeat_penalty", "presence_penalty", "frequency_penalty", "stop"):
            if k in model_cfg:
                body[k] = model_cfg[k]
        return body

    def stream(self, model_cfg: dict, messages: list):
        """토큰(문자열 조각)을 하나씩 yield."""
        resp = self._request(self._body(model_cfg, messages, True))
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                piece = choices[0].get("delta", {}).get("content")
                if piece:
                    yield piece

    def complete(self, model_cfg: dict, messages: list) -> str:
        resp = self._request(self._body(model_cfg, messages, False))
        with resp:
            d = json.loads(resp.read().decode("utf-8"))
        return d["choices"][0]["message"]["content"] or ""


def prepare_messages(system: str, messages: list, merge_system: bool) -> list:
    """merge_system=True면 system을 첫 user 메시지 앞에 합침 (Gemma 등 대비)."""
    if not merge_system:
        return [{"role": "system", "content": system}] + messages
    out = [dict(m) for m in messages]
    for m in out:
        if m["role"] == "user":
            m["content"] = f"{system}\n\n---\n\n{m['content']}"
            break
    else:
        out.insert(0, {"role": "user", "content": system})
    # 역할이 user/assistant 번갈아 나오도록 연속된 같은 역할 합치기
    merged = []
    for m in out:
        if merged and merged[-1]["role"] == m["role"]:
            merged[-1]["content"] += "\n\n" + m["content"]
        else:
            merged.append(m)
    if merged and merged[0]["role"] == "assistant":
        merged.insert(0, {"role": "user", "content": "(대화 시작)"})
    return merged
