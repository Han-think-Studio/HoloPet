"""키워드 기반 로어북: 대화에 키워드가 나오면 관련 지식만 프롬프트에 삽입."""
import json
from pathlib import Path


class Lorebook:
    def __init__(self, path: Path | None):
        self.entries = []
        if path and Path(path).exists():
            d = json.loads(Path(path).read_text(encoding="utf-8"))
            self.entries = d.get("entries", [])

    def select(self, recent_text: str, budget_chars: int) -> str:
        text = recent_text.lower()
        hits = []
        for e in self.entries:
            if e.get("constant") or any(k.lower() in text for k in e.get("keys", [])):
                hits.append(e)
        hits.sort(key=lambda e: (not e.get("constant", False), -e.get("priority", 0)))
        out, used = [], 0
        for e in hits:
            c = e.get("content", "").strip()
            if not c or used + len(c) > budget_chars:
                continue
            out.append(f"- {c}")
            used += len(c)
        return "\n".join(out)
