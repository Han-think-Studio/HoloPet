"""HoloPet desktop launcher (English release).

  python -m webapp.launcher            # start local model + app, open a window
  python -m webapp.launcher --no-llm   # app only (uses a running model on :1234, or test mode)

What it does, in order:
  1. Uses a model server already running on 127.0.0.1:<llm-port> (llama-server, LM Studio, Ollama's OpenAI port...).
  2. Otherwise starts bin/llama/llama-server(.exe) with the first GGUF in models/llm/.
  3. If neither exists, opens in test mode (canned replies) and tells you to run Get Models.
  4. Serves the app on 127.0.0.1 only and opens it in an Edge app window (or your default browser).
"""
from __future__ import annotations

import argparse
import atexit
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_proc: subprocess.Popen | None = None


def _get(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 (local only)
            return 200 <= r.status < 300
    except Exception:  # noqa: BLE001
        return False


def find_llama() -> Path | None:
    names = ["llama-server.exe", "llama-server"]
    for n in names:
        p = ROOT / "bin" / "llama" / n
        if p.is_file():
            return p
    w = shutil.which("llama-server")
    return Path(w) if w else None


def find_model() -> Path | None:
    d = ROOT / "models" / "llm"
    ggufs = sorted(d.glob("*.gguf")) if d.is_dir() else []
    ggufs = [g for g in ggufs if "mmproj" not in g.name.lower()]
    return ggufs[0] if ggufs else None


def start_llm(port: int, ctx: int, ngl: int, log=print) -> str:
    """Returns 'running', 'started' or 'none'."""
    global _proc
    base = f"http://127.0.0.1:{port}"
    if _get(base + "/v1/models") or _get(base + "/health"):
        log(f"  Model server already running on port {port}. Using it.")
        return "running"
    exe, model = find_llama(), find_model()
    if not exe or not model:
        log("  No local model yet. Opening in TEST MODE (canned replies).")
        log("  To get a real pet brain, run 'Get Models.bat' once, then start HoloPet again.")
        return "none"
    log(f"  Starting local model: {model.name}")
    cmd = [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(port), "-c", str(ctx), "-ngl", str(ngl)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    logdir = ROOT / "data" / "logs"
    logdir.mkdir(parents=True, exist_ok=True)
    out = open(logdir / "llama-server.log", "ab")  # noqa: SIM115
    _proc = subprocess.Popen(cmd, cwd=str(exe.parent), stdout=out, stderr=subprocess.STDOUT, creationflags=flags)
    atexit.register(stop_llm)
    for i in range(360):
        if _proc.poll() is not None:
            log(f"  The model server stopped (code {_proc.returncode}). See data/logs/llama-server.log")
            _proc = None
            return "none"
        if _get(base + "/health"):
            log("  Model ready.")
            return "started"
        if i and i % 20 == 0:
            log("  ...still loading the model")
        time.sleep(0.5)
    log("  The model is taking too long to load. Opening anyway; replies may fail until it's ready.")
    return "started"


def stop_llm():
    global _proc
    if _proc is not None and _proc.poll() is None:
        _proc.terminate()
        try:
            _proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _proc.kill()
    _proc = None


def find_edge() -> Path | None:
    if os.name != "nt":
        return None
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.is_file():
                return p
    return None


def open_window(url: str, log=print):
    edge = find_edge()
    if edge:
        prof = ROOT / "data" / "edge_profile"
        prof.mkdir(parents=True, exist_ok=True)
        subprocess.Popen([str(edge), f"--app={url}", "--window-size=1100,760", f"--user-data-dir={prof}",
                          "--no-first-run", "--no-default-browser-check"])
        log("  Opened HoloPet in an Edge app window.")
    else:
        webbrowser.open(url)
        log(f"  Opened {url} in your browser.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Start HoloPet on this computer")
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--llm-port", type=int, default=1234)
    ap.add_argument("--ctx", type=int, default=4096)
    ap.add_argument("--ngl", type=int, default=99, help="GPU layers for llama-server (0 = CPU only)")
    ap.add_argument("--no-llm", action="store_true", help="don't start a model server")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)

    print("==== HoloPet ====")
    os.environ.setdefault("HOLOPET_MODE", "local")
    state = "none" if a.no_llm else start_llm(a.llm_port, a.ctx, a.ngl)
    if a.no_llm:
        state = "running" if _get(f"http://127.0.0.1:{a.llm_port}/v1/models") else "none"
    if state == "none" and "HOLOPET_LLM_BASE_URL" not in os.environ:
        os.environ["HOLOPET_LLM_BASE_URL"] = "mock"
    elif "HOLOPET_LLM_BASE_URL" not in os.environ:
        os.environ["HOLOPET_LLM_BASE_URL"] = f"http://127.0.0.1:{a.llm_port}/v1"

    import uvicorn
    from webapp.server import app, TTS  # noqa: F401  (reads the env above)
    print("  Voice: " + ("local North American English voices (Kokoro)" if TTS and TTS.available()
                         else "browser voice (run 'Get Models.bat' for better voices)"))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=a.port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    url = f"http://127.0.0.1:{a.port}/app"
    for _ in range(100):
        if _get(f"http://127.0.0.1:{a.port}/healthz"):
            break
        time.sleep(0.1)
    else:
        print("  The app didn't start. Is another HoloPet already open? (port %d)" % a.port)
        stop_llm()
        return 1
    print(f"  HoloPet is running at {url}")
    if not a.no_browser:
        open_window(url)
    print("  Keep this window open. Press Ctrl+C (or close it) to quit.")
    try:
        while th.is_alive():
            th.join(0.5)
    except KeyboardInterrupt:
        print("\n  Bye!")
        server.should_exit = True
        th.join(5)
    finally:
        stop_llm()
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.exit(main())
