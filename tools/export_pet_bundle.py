r"""개별 캐릭터 독립 배포용 홀로 펫 패키지 생성기 (LM Studio 0% 의존).

사용법:
  python tools/export_pet_bundle.py luna_fox                # 초경량 풀 독립 패키지 (엔진+LLM+TTS 포함, dist/luna_fox_HoloPet)
  python tools/export_pet_bundle.py luna_fox --char-only    # 캐릭터+목소리 전용 경량 팩 (~10MB, dist/luna_fox_CharPack.zip)
  python tools/export_pet_bundle.py luna_fox --zip          # 풀 독립 패키지를 ZIP으로도 묶기
"""
from __future__ import annotations

import argparse
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"


def _copy_tree_filtered(src: Path, dst: Path, skip_names: set[str]):
    if not src.exists():
        return
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if any(p in skip_names for p in rel.parts):
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists() or target.stat().st_size != item.stat().st_size:
                shutil.copy2(item, target)


def _dir_size_mb(p: Path) -> float:
    total = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
    return round(total / 1048576, 1)


def export_pet_bundle(char_key: str, include_models: bool = True, make_zip: bool = False) -> dict:
    char_json = ROOT / "characters" / f"{char_key}.json"
    vis_json = ROOT / "characters" / f"{char_key}_visual.json"
    if not char_json.exists() and not vis_json.exists():
        raise FileNotFoundError(f"캐릭터 '{char_key}' 파일이 없습니다.")

    cd = json.loads(char_json.read_text(encoding="utf-8")) if char_json.exists() else {}
    char_name = (cd.get("data") or {}).get("name") or cd.get("name") or char_key
    suffix = "HoloPet_Standalone" if include_models else "HoloPet_CharPack"
    out_dir = DIST_DIR / f"{char_key}_{suffix}"
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 캐릭터 정의 + 목소리 (오직 해당 캐릭터만!)
    (out_dir / "characters").mkdir(parents=True, exist_ok=True)
    for f in (char_json, vis_json):
        if f.exists():
            shutil.copy2(f, out_dir / "characters" / f.name)

    (out_dir / "voices").mkdir(parents=True, exist_ok=True)
    for vf in (ROOT / "voices").glob(f"{char_key}*"):
        if vf.is_file():
            shutil.copy2(vf, out_dir / "voices" / vf.name)
    pron = ROOT / "voices" / "pronounce.json"
    if pron.exists():
        shutil.copy2(pron, out_dir / "voices" / pron.name)
    vpack = ROOT / "voices" / "packs" / char_key
    if vpack.is_dir():
        _copy_tree_filtered(vpack, out_dir / "voices" / "packs" / char_key, {"__pycache__"})

    # 2. 캐릭터 이미지 (후보 _cand, 휴지통 _trash 제외 — 완성된 홀로 펫 런타임 파일만!)
    img_src = ROOT / "images" / char_key
    if img_src.is_dir():
        _copy_tree_filtered(img_src, out_dir / "images" / char_key, {"_cand", "_trash", "__pycache__"})

    # 3. 경량 실행 코드 (앱 + 웹 UI + 데스크톱 펫 런처)
    if include_models:
        _copy_tree_filtered(ROOT / "livechat", out_dir / "livechat", {"__pycache__", "char_studio_server.py"})
        _copy_tree_filtered(ROOT / "web", out_dir / "web", {"__pycache__", "char_studio.html"})
        (out_dir / "tools").mkdir(parents=True, exist_ok=True)
        for tf in ("desktop_pet.py", "voice_lab.py", "stop_all.ps1"):
            tp = ROOT / "tools" / tf
            if tp.exists():
                shutil.copy2(tp, out_dir / "tools" / tf)

        # 독립형 설정 파일 (해당 캐릭터 고정 + LM Studio 0% 의존)
        base_cfg_path = ROOT / "config_pet_lite.json"
        cfg = json.loads(base_cfg_path.read_text(encoding="utf-8")) if base_cfg_path.exists() else {}
        cfg["character"] = char_key
        cfg.setdefault("web", {})["character"] = char_key
        cfg["web"]["backend"] = "lmstudio"
        cfg.setdefault("stt", {})["initial_prompt"] = f"{char_name}, 안녕, 목소리, 들려, 오늘, 기분"
        (out_dir / "config_pet_lite.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

        # 4. 내장 오픈소스 LLM + TTS 런타임 & 초경량 모델 포함
        for rel in (
            "bin/llama",
            "vendor/qwentts.cpp/build",
            "models/tts/qwen3_mini",
        ):
            src_sub = ROOT / rel
            if src_sub.is_dir():
                _copy_tree_filtered(src_sub, out_dir / rel, {"__pycache__", ".git", "CMakeFiles"})
        llm_rel = (cfg.get("llama_server") or {}).get("model_path") or "models/llm/EXAONE-3.5-2.4B-Instruct-Q4_K_M.gguf"
        llm_gguf = Path(llm_rel) if Path(llm_rel).is_absolute() else (ROOT / llm_rel)
        if llm_gguf.is_file():
            (out_dir / "models" / "llm").mkdir(parents=True, exist_ok=True)
            shutil.copy2(llm_gguf, out_dir / "models" / "llm" / llm_gguf.name)

        # 5. 원클릭 실행 배치파일 + 종료 배치파일 + 안내문
        safe_bat = f"{char_name}_홀로펫_실행.bat"
        (out_dir / safe_bat).write_text(
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            "cd /d \"%~dp0\"\r\n"
            f"echo ==== {char_name} ({char_key}) Desktop Holo Pet ====\r\n"
            f"python -X utf8 tools\\desktop_pet.py --lite --char \"{char_key}\"\r\n"
            "pause\r\n",
            encoding="utf-8",
        )
        (out_dir / "홀로펫_완전종료.bat").write_text(
            "@echo off\r\n"
            "cd /d \"%~dp0\"\r\n"
            "powershell -ExecutionPolicy Bypass -File tools\\stop_all.ps1\r\n"
            "pause\r\n",
            encoding="utf-8",
        )
        (out_dir / "README_사용법.txt").write_text(
            f"[{char_name} ({char_key}) 독립형 투명 홀로 펫 — v0.1 Alpha 초안판]\n\n"
            "1. 실행 방법\n"
            f"   - '{safe_bat}' 파일을 더블클릭하면 LM Studio 설치 없이 바로 바탕화면에 투명 홀로 펫이 나타납니다.\n"
            "   - 우측 하단 X 버튼을 누르면 캐릭터와 내장 서버가 모두 깔끔하게 종료됩니다.\n\n"
            "2. 권장 언어 모델 안내\n"
            "   - 기본 공식 권장 모델: Google 공식 Gemma-4 (Gemma-4-E2B-it / Gemma-4-E4B-it GGUF)\n"
            "   - 선택 추천(커뮤니티 튜닝): 롤플레이 특화 GGUF 모델은 models/llm/ 폴더에 교체해 config_pet_lite.json에서 자유롭게 변경 가능합니다.\n\n"
            "3. 모션 & 확장 안내 (v0.1 초안)\n"
            "   - 현재 2D/3D 기본 호흡·시선·행동 반응·산책 모션이 포함되어 있습니다.\n"
            "   - 추후 Mixamo/AccuRIG 리깅 3D 모션(images/<id>/motions/*.glb) 및 2D 투명 모션(motions_2d/*.webm)을 추가해 확장할 수 있습니다.\n",
            encoding="utf-8",
        )

    zip_path = ""
    if make_zip:
        zp = DIST_DIR / f"{out_dir.name}.zip"
        with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
            for f in out_dir.rglob("*"):
                if f.is_file():
                    zf.write(f, f.relative_to(out_dir.parent))
        zip_path = str(zp)

    return {
        "ok": True,
        "char": char_key,
        "name": char_name,
        "include_models": include_models,
        "out_dir": str(out_dir),
        "zip_path": zip_path,
        "size_mb": _dir_size_mb(out_dir),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("char_key")
    ap.add_argument("--char-only", action="store_true")
    ap.add_argument("--zip", action="store_true")
    args = ap.parse_args()
    res = export_pet_bundle(args.char_key, include_models=not args.char_only, make_zip=args.zip)
    print(json.dumps(res, ensure_ascii=False, indent=2))
