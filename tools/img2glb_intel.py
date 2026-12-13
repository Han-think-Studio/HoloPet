r"""Intel Arc XPU / CPU 100% 로컬 2D 캐릭터 -> 3D .glb 변환기 (TripoSR 기반 · NVIDIA CUDA 불필요).

실행 (ComfyUI XPU venv 사용):
  E:\AI_PROJECT\ComfyUI\.venv_xpu_rebuilt_20260815\Scripts\python.exe tools/img2glb_intel.py luna_fox
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import torch
import trimesh
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
TRIPOSR_DIR = ROOT / "vendor" / "TripoSR"
if str(TRIPOSR_DIR) not in sys.path:
    sys.path.insert(0, str(TRIPOSR_DIR))

from tsr.system import TSR  # noqa: E402
from tsr.utils import resize_foreground  # noqa: E402


def _pick_source_image(char_key: str, custom_img: str | None = None) -> Path:
    if custom_img:
        p = Path(custom_img)
        if p.is_file():
            return p
    cd = ROOT / "images" / char_key
    for rel in (
        "sprites/stand__signature.png",
        "matrix/stand__signature.png",
        "master/fullbody.png",
        "02_full_body.png",
    ):
        p = cd / rel
        if p.is_file():
            return p
    raise FileNotFoundError(f"'{char_key}'의 2D 전신 이미지를 찾을 수 없습니다.")


def _prepare_rgba(src: Path, ratio: float = 0.85) -> Image.Image:
    im = Image.open(src).convert("RGBA")
    alpha = np.array(im.split()[-1])
    # 투명 배경이 이미 있는 누끼 이미지면 그대로 사용, 없으면 경계 색상 기반으로 자동 누끼
    if (alpha < 200).mean() < 0.05:
        rgb = np.array(im.convert("RGB"), dtype=np.float32)
        border = np.concatenate([rgb[0, :], rgb[-1, :], rgb[:, 0], rgb[:, -1]], axis=0)
        bg = np.median(border, axis=0)
        dist = np.linalg.norm(rgb - bg, axis=-1)
        mask = np.clip((dist - 14.0) / 16.0, 0.0, 1.0)
        rgba = np.dstack([rgb.astype(np.uint8), (mask * 255).astype(np.uint8)])
        im = Image.fromarray(rgba, "RGBA")
    im = resize_foreground(im, ratio)
    arr = np.array(im).astype(np.float32) / 255.0
    rgb = arr[:, :, :3] * arr[:, :, 3:4] + (1.0 - arr[:, :, 3:4]) * 0.5
    return Image.fromarray((rgb * 255.0).astype(np.uint8), "RGB")


def convert_char_to_glb(char_key: str, custom_img: str | None = None, resolution: int = 256, chunk_size: int = 8192) -> dict:
    t0 = time.time()
    src = _pick_source_image(char_key, custom_img)
    device = "xpu:0" if (hasattr(torch, "xpu") and torch.xpu.is_available()) else "cpu"
    print(f"[3D] source={src.name} device={device} res={resolution}", flush=True)

    img = _prepare_rgba(src, ratio=0.85)
    model = TSR.from_pretrained(
        "stabilityai/TripoSR",
        config_name="config.yaml",
        weight_name="model.ckpt",
    )
    model.renderer.set_chunk_size(chunk_size)
    model.to(device)

    with torch.no_grad():
        scene_codes = model([img], device=device)
        meshes = model.extract_mesh(scene_codes, has_vertex_color=True, resolution=resolution)

    mesh: trimesh.Trimesh = meshes[0]
    # TripoSR 좌표계(Z-up, +X front) -> WebGL/Three.js 표준(Y-up, +Z front)으로 정렬
    rx = trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0])
    ry = trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0])
    mesh.apply_transform(ry @ rx)

    # 발바닥을 Y=0, 중앙 X=0, Z=0, 키 1.8m 정규화
    bounds = mesh.bounds
    size = bounds[1] - bounds[0]
    h = max(float(size[1]), 1e-5)
    scale = 1.8 / h
    mesh.apply_scale(scale)
    b2 = mesh.bounds
    cx = (b2[0][0] + b2[1][0]) * 0.5
    cz = (b2[0][2] + b2[1][2]) * 0.5
    mesh.apply_translation([-cx, -b2[0][1], -cz])

    out_path = ROOT / "images" / char_key / "model.glb"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(str(out_path))
    # PyQt6 투명 데스크톱 펫용 초경량 6,000면(118KB) 3D 모델도 자동 생성 (WebGL 크래시 0% 소프트웨어 3D 렌더용)
    try:
        vc_src = np.asarray(mesh.visual.vertex_colors, dtype=np.uint8) if hasattr(mesh.visual, "vertex_colors") else None
        lite = mesh.simplify_quadric_decimation(face_count=6000)
        if vc_src is not None and len(vc_src) == len(mesh.vertices):
            from scipy.spatial import cKDTree
            _, idx = cKDTree(mesh.vertices).query(lite.vertices)
            lite.visual.vertex_colors = vc_src[idx]
        lite.export(str(ROOT / "images" / char_key / "model_pet.glb"))
    except Exception:
        pass
    sec = round(time.time() - t0, 1)
    mb = round(out_path.stat().st_size / 1048576, 2)
    print(f"[3D DONE] {out_path} ({mb} MB, verts={len(mesh.vertices)}, faces={len(mesh.faces)}, {sec}s)", flush=True)
    return {
        "ok": True,
        "char": char_key,
        "device": device,
        "glb": str(out_path),
        "size_mb": mb,
        "vertices": int(len(mesh.vertices)),
        "faces": int(len(mesh.faces)),
        "sec": sec,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("char_key")
    ap.add_argument("--image", default=None)
    ap.add_argument("--res", type=int, default=256)
    args = ap.parse_args()
    convert_char_to_glb(args.char_key, custom_img=args.image, resolution=args.res)
