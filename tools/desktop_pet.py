"""채힌아 데스크톱 100% 완전 투명 홀로 펫 런처 (PyQt6-WebEngine 기반).

- 배경 0% 완전 투명 (WA_TranslucentBackground + QWebEnginePage transparent)
- 테두리 없음(Frameless) + 항상 위(WindowStaysOnTopHint) + 드래그 이동
- 마이크 권한 자동 허용 (MediaAudioCapture) -> 로컬 faster-whisper 한국어 전사 바로 동작
- LiveChat 서버(8765) 미실행 시 자동 기동 및 종료 시 자동 정리
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POS_FILE = ROOT / "tools" / ".pet_pos.json"
PORT = 8765
BASE_URL = f"http://127.0.0.1:{PORT}"


def _server_up() -> bool:
    try:
        urllib.request.urlopen(f"{BASE_URL}/api/state", timeout=1.5).read()
        return True
    except Exception:
        return False


def _ensure_server(char_id: str = "", lite: bool = False) -> subprocess.Popen | None:
    if _server_up():
        return None
    env = os.environ.copy()
    if char_id:
        env["LIVECHAT_CHAR"] = char_id
    if lite:
        env["LIVECHAT_CONFIG"] = "config_pet_lite.json"
    proc = subprocess.Popen(
        [sys.executable, "-m", "livechat.web", "--port", str(PORT), "--no-browser"],
        cwd=str(ROOT),
        env=env,
    )
    for _ in range(240):
        if _server_up():
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    return proc


def main():
    ap = argparse.ArgumentParser(description="Transparent Desktop Holo Pet Launcher")
    ap.add_argument("--char", default="", help="Character ID to load (e.g. chaehina, luna_fox)")
    ap.add_argument("--lite", action="store_true", help="Use standalone zero-LM-Studio lite models (Qwen3-1.7B + Qwen3-TTS 0.6B)")
    args, qt_argv = ap.parse_known_args()

    from PyQt6.QtCore import QEvent, QPoint, Qt, QUrl
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

    mode_lbl = "초경량 독립형 (Gemma-4-E2B 무검열 + Qwen3-TTS 0.6B · LM Studio 불필요)" if args.lite else "기본형"
    print(f"==== 데스크톱 완전 투명 홀로 펫 시작 중... [{mode_lbl}] ====")
    srv = _ensure_server(char_id=args.char, lite=args.lite)
    if not _server_up():
        print("[오류] LiveChat 서버(8765)를 시작하지 못했습니다.")
        sys.exit(1)

    app = QApplication([sys.argv[0]] + qt_argv)
    signal.signal(signal.SIGINT, lambda *_: app.quit())

    class PetPage(QWebEnginePage):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.setBackgroundColor(Qt.GlobalColor.transparent)
            self.featurePermissionRequested.connect(self._on_perm)
            self.renderProcessTerminated.connect(
                lambda st, code: print(f"[WebEngine 종료] status={st} code={code}", flush=True)
            )

        def javaScriptConsoleMessage(self, level, msg, line, src):
            if "3D" in msg or "WebGL" in msg or "Error" in msg or "error" in msg:
                print(f"[JS:{line}] {msg}", flush=True)

        def _on_perm(self, origin, feature):
            self.setFeaturePermission(origin, feature, QWebEnginePage.PermissionPolicy.PermissionGrantedByUser)

        def createWindow(self, _wtype):
            webbrowser.open(BASE_URL)
            return None

    class PetWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("ChaeHinaPet")
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
            self.resize(310, 470)

            screen = app.primaryScreen().availableGeometry()
            # 기본 위치: 화면 중앙 살짝 오른쪽 (구석에 박히지 않게), 이전 드래그 위치가 있으면 복원
            def_x = screen.x() + int((screen.width() - self.width()) * 0.68)
            def_y = screen.y() + int((screen.height() - self.height()) * 0.48)
            try:
                if POS_FILE.is_file():
                    p = json.loads(POS_FILE.read_text(encoding="utf-8"))
                    px, py = int(p["x"]), int(p["y"])
                    if screen.left() - 80 <= px <= screen.right() - 80 and screen.top() <= py <= screen.bottom() - 80:
                        def_x, def_y = px, py
            except Exception:
                pass
            self.move(def_x, def_y)

            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            self.view = QWebEngineView(self)
            self.page = PetPage(self.view)
            self.page.windowCloseRequested.connect(app.quit)
            self.view.setPage(self.page)
            self.view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.view.setStyleSheet("background: transparent;")
            self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
            self.view.load(QUrl(f"{BASE_URL}/?pet=1"))
            lay.addWidget(self.view)

            self._drag_pos: QPoint | None = None
            self.view.installEventFilter(self)
            app.installEventFilter(self)

        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.LeftButton:
                # 하단 입력바(48px)를 제외한 캐릭터 영역 드래그 시 창 이동
                local = self.mapFromGlobal(ev.globalPosition().toPoint())
                if 0 <= local.x() <= self.width() and 0 <= local.y() < self.height() - 54:
                    self._drag_pos = ev.globalPosition().toPoint() - self.frameGeometry().topLeft()
            elif ev.type() == QEvent.Type.MouseMove and self._drag_pos is not None:
                if ev.buttons() & Qt.MouseButton.LeftButton:
                    self.move(ev.globalPosition().toPoint() - self._drag_pos)
            elif ev.type() == QEvent.Type.MouseButtonRelease:
                if self._drag_pos is not None:
                    try:
                        POS_FILE.write_text(json.dumps({"x": self.x(), "y": self.y()}), encoding="utf-8")
                    except Exception:
                        pass
                self._drag_pos = None
            return super().eventFilter(obj, ev)

    win = PetWindow()
    win.show()
    try:
        app.exec()
    except KeyboardInterrupt:
        pass
    finally:
        print("==== 홀로 펫 & 백엔드 서버(LLM·TTS) 정리 중... ====")
        try:
            urllib.request.urlopen(
                urllib.request.Request(f"{BASE_URL}/api/shutdown", method="POST"),
                timeout=2,
            )
        except Exception:
            pass
        if srv is not None:
            try:
                srv.wait(timeout=3)
            except Exception:
                try:
                    srv.terminate()
                except Exception:
                    pass
        print("==== 깔끔하게 종료되었습니다! ====")


if __name__ == "__main__":
    main()
