"""최근 대화 + 요약 기억. 오래된 턴은 helper 모델이 백그라운드로 요약."""
import json
import threading
from pathlib import Path


class Memory:
    def __init__(self, path: Path, history_turns: int, chunk_turns: int, save: bool = True):
        self.path = Path(path)
        self.history_turns = history_turns
        self.chunk_turns = chunk_turns
        self.save_enabled = save
        self.summary = ""
        self.messages: list[dict] = []
        self._lock = threading.Lock()
        self._busy = False
        if save and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self.summary = d.get("summary", "")
                self.messages = d.get("messages", [])
            except (OSError, json.JSONDecodeError):
                pass

    def add(self, role: str, content: str):
        with self._lock:
            self.messages.append({"role": role, "content": content})

    def snapshot(self):
        with self._lock:
            return self.summary, list(self.messages)

    def recent_user_text(self, n: int = 2) -> str:
        with self._lock:
            msgs = self.messages[-(n * 2 + 1):]
        return " ".join(m["content"] for m in msgs)

    def reset(self):
        with self._lock:
            self.summary, self.messages = "", []
        self.save()

    def save(self):
        if not self.save_enabled:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            data = {"summary": self.summary, "messages": self.messages}
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def maybe_compress(self, summarize_fn, char_name: str, user_name: str):
        """턴이 넘치면 오래된 부분을 요약 (백그라운드). summarize_fn(prev_summary, text)->str"""
        with self._lock:
            limit = self.history_turns * 2
            if self._busy or len(self.messages) <= limit:
                return
            n = self.chunk_turns * 2
            old = self.messages[:n]
            self._busy = True

        def work():
            try:
                text = "\n".join(
                    f"{user_name if m['role'] == 'user' else char_name}: {m['content']}" for m in old
                )
                new_summary = summarize_fn(self.summary, text).strip()
                with self._lock:
                    if new_summary:
                        self.summary = new_summary
                    # 요약에 반영된 앞부분만 제거
                    if self.messages[:n] == old:
                        self.messages = self.messages[n:]
                self.save()
            except Exception as e:  # 요약 실패해도 대화는 계속
                print(f"\n[기억 요약 실패: {e}]")
            finally:
                with self._lock:
                    self._busy = False

        threading.Thread(target=work, daemon=True).start()
