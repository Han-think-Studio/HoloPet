r"""사용자 PC 환경 자동 진단기 (GitHub 배포 후 첫 실행용).

RAM, GPU(NVIDIA / Intel Arc / AMD / CPU), Python, Node.js, 필수 모델 파일 상태를 1초 만에 점검하고
해당 PC에 딱 맞는 공식 권장 모델(Gemma-4-E2B-it / Gemma-3-1B-it)과 실행 모드를 안내합니다.
"""
from __future__ import annotations

import ctypes
import platform
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def get_ram_gb() -> float:
    try:
        class MEM(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        m = MEM()
        m.dwLength = ctypes.sizeof(MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return round(m.ullTotalPhys / (1024 ** 3), 1)
    except Exception:
        return 0.0


def get_gpus() -> list[str]:
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"],
            capture_output=True, text=True, timeout=5,
        )
        return [l.strip() for l in r.stdout.splitlines() if l.strip()]
    except Exception:
        return []


def main():
    ram = get_ram_gb()
    gpus = get_gpus()
    has_node = bool(shutil.which("node"))
    has_llama = (ROOT / "bin" / "llama" / "llama-server.exe").is_file()
    has_tts_exe = (ROOT / "vendor" / "qwentts.cpp" / "build" / "tts-server.exe").is_file()
    llm_files = list((ROOT / "models" / "llm").glob("*.gguf")) if (ROOT / "models" / "llm").is_dir() else []
    tts_files = list((ROOT / "models" / "tts" / "qwen3_mini").glob("*.gguf")) if (ROOT / "models" / "tts" / "qwen3_mini").is_dir() else []
    pets = [k for k in ("luna_fox", "lycaon_wolf", "chloe_cat", "baekho_tiger") if (ROOT / "characters" / f"{k}.json").is_file()]

    print("==== HoloPet v0.1 환경 자동 진단 ====")
    print(f"  OS      : {platform.system()} {platform.release()} ({platform.machine()})")
    print(f"  RAM     : {ram} GB")
    print(f"  GPU     : {', '.join(gpus) if gpus else '감지 안 됨 (CPU 모드)'}")
    print(f"  Node.js : {'OK' if has_node else '미설치 (Electron 실행에 필요)'}")
    print(f"  런타임  : llama-server={'OK' if has_llama else '없음'} / tts-server={'OK' if has_tts_exe else '없음'}")
    print(f"  LLM 모델: {', '.join(p.name for p in llm_files) if llm_files else '미설치'}")
    print(f"  TTS 모델: {len(tts_files)}개 준비됨")
    print(f"  배포 펫 : {', '.join(pets)} ({len(pets)}/4종)")
    print("-" * 42)
    if ram >= 14:
        print("  [권장 구성] Google 공식 Gemma-4-E2B-it (Q4, ~3.2GB) + Qwen3-TTS 0.6B (Vulkan/GPU 가속)")
    else:
        print("  [권장 구성] 초경량 Google 공식 Gemma-3-1B-it (Q4, ~0.8GB) + Qwen3-TTS 0.6B (저사양 최적화)")
    print("  [실행 방법] 홀로펫_일렉트론.bat luna_fox  (또는 lycaon_wolf / chloe_cat / baekho_tiger)")


if __name__ == "__main__":
    main()
