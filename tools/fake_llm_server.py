"""점검용 가짜 언어 모델 서버 (OpenAI 호환, 표준 라이브러리만 사용).

실제 GGUF 없이도 대화 흐름(서버 → 스트리밍 → 화면)을 확인하려고 씀.
실행: python tools/fake_llm_server.py --port 18234
"""
from __future__ import annotations

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPLY = "[웃음] *꼬리를 살랑 흔든다.* 어서 와, 자기! 오늘은 허브차 우려뒀어. 같이 마실래?"
SUMMARY = "- 사용자는 허브차를 좋아한다."
FACTS = "- 사용자는 캐모마일 차를 좋아한다 | 캐모마일, 차"
DUMP = os.environ.get("FAKE_LLM_DUMP", "")  # 마지막 대화 요청을 이 파일에 저장 (점검용)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 조용히
        pass

    def _json(self, code: int, obj: dict):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"data": [{"id": "fake-model"}]})
        if self.path.startswith("/health"):
            return self._json(200, {"status": "ok"})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._json(404, {"error": "not found"})
        msgs = body.get("messages") or []
        joined = "\n".join(m.get("content") or "" for m in msgs)
        if body.get("stream") and DUMP:
            with open(DUMP, "w", encoding="utf-8") as fp:
                json.dump(msgs, fp, ensure_ascii=False)
        if not body.get("stream") and "오래 기억할 사실" in joined:
            text = FACTS
        elif not body.get("stream") and "요약" in joined:
            text = SUMMARY
        else:
            text = REPLY
        if not body.get("stream"):
            return self._json(200, {"choices": [{"message": {"role": "assistant", "content": text}}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(text), 4):
            chunk = {"choices": [{"delta": {"content": text[i:i + 4]}}]}
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
            time.sleep(0.01)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18234)
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"fake LLM on http://127.0.0.1:{a.port}/v1", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
