r"""Intel Arc XPU H3 3초 영상 -> 배경 0% 투명 WebM(VP9 Alpha) 홀로 펫 모션 루프 생성기.

특징:
- 경계(테두리) 기반 플러드필 + 부드러운 알파 페더링을 사용해,
  백호·흰고양이·여우의 내부 흰 털이 투명하게 뚫리지 않고 배경만 100% 깔끔히 제거!
- 생성 결과: images/<char>/motions_2d/<emotion>.webm (idle / smile / tease / pout / seductive)

사용:
  E:\AI_PROJECT\ComfyUI\.venv_xpu_rebuilt_20260815\Scripts\python.exe tools/make_2d_motion_loop.py luna_fox idle
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

EMOTION_MOTION_PROMPTS = {
    "idle": (
        "Static locked camera, solid flat uniform light grey studio background unchanged, "
        "character standing in place breathing gently, fluffy tail swaying smoothly side to side, "
        "subtle ear twitch, natural eye blink, soft hair and fur movement, seamless gentle idle loop"
    ),
    "smile": (
        "Static locked camera, solid flat uniform light grey studio background unchanged, "
        "character smiling warmly with happy eyes, raising one hand to wave cheerfully at viewer, "
        "head tilting playfully, fluffy tail wagging happily, lively joyful motion"
    ),
    "tease": (
        "Static locked camera, solid flat uniform light grey studio background unchanged, "
        "character giving a playful teasing smirk, leaning slightly forward with one hip tilted, "
        "fluffy tail curling mischievously, confident lively charm"
    ),
    "pout": (
        "Static locked camera, solid flat uniform light grey studio background unchanged, "
        "character crossing arms with a cute sulky pout, turning head slightly away then glancing back, "
        "ears flattening slightly, fluffy tail flicking impatiently"
    ),
    "seductive": (
        "Static locked camera, solid flat uniform light grey studio background unchanged, "
        "character giving a slow alluring half-lidded gaze, leaning closer toward viewer with gentle breathing, "
        "subtle shoulder sway, tail swaying slowly"
    ),
}


def _find_ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    p = Path(r"E:\AI_PROJECT\ComfyUI\.venv_xpu_rebuilt_20260815\Lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v9.0.2.exe")
    if p.is_file():
        return str(p)
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    raise FileNotFoundError("ffmpeg 실행 파일을 찾을 수 없습니다.")


def _keyout_frame_rgba(rgb: np.ndarray, bg_color: np.ndarray, tol: float = 24.0) -> Image.Image:
    """테두리 연결 영역(플러드필)만 배경으로 제거해 캐릭터 내부 흰 털/옷을 100% 보존."""
    h, w, _ = rgb.shape
    dist = np.linalg.norm(rgb.astype(np.float32) - bg_color[None, None, :], axis=-1)
    bg_cand = dist < tol

    # 다운샘플(1/2) 플러드필로 초고속 경계 배경 마스크 생성
    sh, sw = max(1, h // 2), max(1, w // 2)
    small = bg_cand[::2, ::2]
    vis = np.zeros((sh, sw), dtype=np.bool_)
    q = deque()
    for x in range(sw):
        if small[0, x]:
            vis[0, x] = True; q.append((0, x))
        if small[sh - 1, x]:
            vis[sh - 1, x] = True; q.append((sh - 1, x))
    for y in range(sh):
        if small[y, 0] and not vis[y, 0]:
            vis[y, 0] = True; q.append((y, 0))
        if small[y, sw - 1] and not vis[y, sw - 1]:
            vis[y, sw - 1] = True; q.append((y, sw - 1))
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < sh and 0 <= nx < sw and not vis[ny, nx] and small[ny, nx]:
                vis[ny, nx] = True
                q.append((ny, nx))

    fg_small = Image.fromarray(((~vis).astype(np.uint8) * 255), "L")
    fg_mask = fg_small.resize((w, h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(radius=1.2))
    alpha = np.array(fg_mask, dtype=np.uint8)
    # 배경과 매우 가까운 테두리 픽셀만 살짝 다듬기
    alpha = np.where((dist < tol * 0.72) & (alpha < 210), 0, alpha).astype(np.uint8)
    rgba = np.dstack([rgb, alpha])
    return Image.fromarray(rgba, "RGBA")


def mp4_to_alpha_webm(mp4_path: Path, out_webm: Path, fps: int = 16) -> Path:
    ffmpeg = _find_ffmpeg()
    out_webm.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="holo_2d_") as td:
        td_p = Path(td)
        raw_dir = td_p / "raw"
        rgba_dir = td_p / "rgba"
        raw_dir.mkdir(); rgba_dir.mkdir()
        subprocess.run(
            [ffmpeg, "-y", "-i", str(mp4_path), "-vf", f"fps={fps}", str(raw_dir / "f_%04d.png")],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        frames = sorted(raw_dir.glob("f_*.png"))
        if not frames:
            raise RuntimeError("MP4 프레임 추출 실패")
        # 첫 프레임 4개 코너의 중앙값을 기준 배경색으로 측정
        f0 = np.array(Image.open(frames[0]).convert("RGB"), dtype=np.float32)
        corners = np.concatenate([
            f0[:16, :16].reshape(-1, 3),
            f0[:16, -16:].reshape(-1, 3),
            f0[-16:, :16].reshape(-1, 3),
            f0[-16:, -16:].reshape(-1, 3),
        ], axis=0)
        bg_color = np.median(corners, axis=0)
        for idx, fp in enumerate(frames):
            rgb = np.array(Image.open(fp).convert("RGB"))
            im_rgba = _keyout_frame_rgba(rgb, bg_color)
            im_rgba.save(rgba_dir / f"a_{idx:04d}.png")
        subprocess.run(
            [
                ffmpeg, "-y", "-framerate", str(fps),
                "-i", str(rgba_dir / "a_%04d.png"),
                "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
                "-b:v", "1200k", "-auto-alt-ref", "0",
                str(out_webm),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    return out_webm


def make_2d_motion(char_key: str, emotion: str = "idle", seconds: float = 3.0, existing_mp4: str | None = None) -> dict:
    t0 = time.time()
    out_webm = ROOT / "images" / char_key / "motions_2d" / f"{emotion}.webm"
    if existing_mp4:
        mp4 = Path(existing_mp4)
    else:
        import i2v_runner
        prompt = EMOTION_MOTION_PROMPTS.get(emotion, EMOTION_MOTION_PROMPTS["idle"])
        print(f"[H3 2D MOTION] {char_key} ({emotion}, {seconds}s)...", flush=True)
        mp4, _ = i2v_runner.generate_slot_i2v(
            char_key, "master__fullbody", engine="h3_sulphur",
            motion_prompt=prompt, seconds=seconds, loop_lock=True,
        )
    mp4_to_alpha_webm(mp4, out_webm)
    sec = round(time.time() - t0, 1)
    mb = round(out_webm.stat().st_size / 1048576, 2)
    print(f"[2D ALPHA WEBM DONE] {out_webm} ({mb} MB, {sec}s)", flush=True)
    return {"ok": True, "char": char_key, "emotion": emotion, "webm": str(out_webm), "size_mb": mb, "sec": sec}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("char_key")
    ap.add_argument("emotion", nargs="?", default="idle")
    ap.add_argument("--seconds", type=float, default=3.0)
    ap.add_argument("--mp4", default=None)
    args = ap.parse_args()
    make_2d_motion(args.char_key, emotion=args.emotion, seconds=args.seconds, existing_mp4=args.mp4)
