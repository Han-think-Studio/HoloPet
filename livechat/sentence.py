"""스트리밍 토큰을 문장 단위로 끊기 (TTS를 첫 문장부터 바로 시작하기 위함)."""
import re

# 문장 끝: . ! ? … ~ 와 줄바꿈. 숫자 사이 점(3.5)은 제외.
_END = re.compile(r"(?<!\d)[.!?…~]+[\"'”’)]*\s|\n+")


class SentenceSplitter:
    def __init__(self, min_len: int = 6, first_comma: bool = True, first_comma_min: int = 4):
        self.buf = ""
        self.min_len = min_len
        self.first_comma = first_comma      # 첫 조각은 쉼표에서 바로 내보내 말을 빨리 시작
        self.first_comma_min = first_comma_min
        self.emitted = 0

    def feed(self, piece: str):
        self.buf += piece
        out = []
        if self.first_comma and self.emitted == 0:
            i = self.buf.find(", ")
            if i == -1:
                i = self.buf.find(",")
                i = i if i != -1 and i < len(self.buf) - 1 else -1
            end_m = _END.search(self.buf)
            if i != -1 and (not end_m or i < end_m.start()) and len(self.buf[:i].strip()) >= self.first_comma_min:
                out.append(self.buf[: i + 1].strip())
                self.buf = self.buf[i + 1:]
                self.emitted += 1
        while True:
            m = _END.search(self.buf)
            if not m:
                break
            end = m.end()
            cand = self.buf[:end].strip()
            if len(cand) < self.min_len and "\n" not in m.group(0):
                # 너무 짧은 조각("응.")은 다음 문장과 붙여서 TTS 끊김 줄이기
                nxt = _END.search(self.buf, end)
                if not nxt:
                    break
                end = nxt.end()
                cand = self.buf[:end].strip()
            self.buf = self.buf[end:]
            if cand:
                out.append(cand)
                self.emitted += 1
        return out

    def flush(self):
        rest = self.buf.strip()
        self.buf = ""
        return [rest] if rest else []
