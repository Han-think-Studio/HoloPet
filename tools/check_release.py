"""Release checker: is this folder/zip safe and complete to publish?

  python tools/check_release.py dist/HoloPet-v0.1.0-win64           # folder
  python tools/check_release.py dist/HoloPet-v0.1.0-win64.zip       # zip
  python tools/check_release.py <folder> --import-test              # also start the app code once (test mode)

Last line is RELEASE OK or RELEASE FAIL.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

REQUIRED = ["VERSION", "README.md", "Start-HoloPet.bat", "Get-Models.bat", "get_models.ps1",
            "webapp/server.py", "webapp/launcher.py", "webapp/tts_en.py", "webapp/voices_en.json",
            "web/app_en.html", "web/privacy_en.html", "web/js/pet3d_rig.js", "livechat/skins.py",
            "tools/skin_pack.py", "skins/mint_rabbit/skin.json", "docs/THIRD_PARTY_NOTICES.md"]
# private, secret, hosted-mode or GPL pieces that must never ship in the zip
FORBIDDEN = [
    (re.compile(r"(^|/)\.env$"), "secret settings (.env)"),
    (re.compile(r"(^|/)\.git/"), "git history"),
    (re.compile(r"^data/"), "personal chat data"),
    (re.compile(r"^models/"), "downloaded models (users get them with Get-Models)"),
    (re.compile(r"chaehina", re.I), "private character"),
    (re.compile(r"(^|/)(adult|videos)/"), "private/adult assets"),
    (re.compile(r"^(run_web|tunnel_web)\.ps1$|^tools/invite\.py$|^\.env\.web\.example$"), "hosted invite mode"),
    (re.compile(r"\.(gguf|onnx)$", re.I), "model weights"),
    (re.compile(r"(^|/)(kokoro_onnx|phonemizer|espeakng_loader)(/|-)", re.I), "GPL voice packages (installed by Get-Models instead)"),
    (re.compile(r"[가-힣]+.*\.bat$"), "Korean developer launchers"),
]


def list_files(src: Path) -> tuple[list[tuple[str, int]], Path | None]:
    if src.is_file():
        with zipfile.ZipFile(src) as z:
            names = [(i.filename, i.file_size) for i in z.infolist() if not i.is_dir()]
        tops = {n.split("/", 1)[0] for n, _ in names}
        if len(tops) == 1 and all("/" in n for n, _ in names):
            cut = len(next(iter(tops))) + 1
            names = [(n[cut:], s) for n, s in names]
        return names, None
    return [(p.relative_to(src).as_posix(), p.stat().st_size) for p in src.rglob("*") if p.is_file()], src


def import_test(root: Path) -> tuple[bool, str]:
    tmp = tempfile.mkdtemp(prefix="holopet_rel_")
    os.environ.update(HOLOPET_MODE="local", HOLOPET_LLM_BASE_URL="mock", HOLOPET_WEB_DATA=tmp, HOLOPET_TTS="off")
    sys.path.insert(0, str(root))
    try:
        import webapp.server as srv
        h = json.loads(srv.healthz().body)
        ok = h.get("ok") and h.get("mode") == "local" and len(h.get("chars", [])) >= 1
        return bool(ok), f"characters: {', '.join(h.get('chars', []))}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--import-test", action="store_true")
    a = ap.parse_args(argv)
    src = Path(a.src).resolve()
    files, folder = list_files(src)
    names = {n for n, _ in files}
    ok = True

    def line(good, msg):
        nonlocal ok
        ok &= bool(good)
        print(f"  [{'OK ' if good else 'FAIL'}] {msg}")

    missing = [r for r in REQUIRED if r not in names]
    line(not missing, "required files" + (f": missing {', '.join(missing)}" if missing else f" ({len(REQUIRED)})"))
    chars = sorted(n.split("/")[-1][:-5] for n in names if re.match(r"^webapp/characters_en/[a-z0-9_]+\.json$", n))
    no3d = [c for c in chars if f"images/{c}/model_pet_rigged.glb" not in names]
    line(chars and not no3d, f"English characters with 3D: {', '.join(c for c in chars if c not in no3d)}"
         + (f" (no 3D: {', '.join(no3d)})" if no3d else ""))
    for rx, why in FORBIDDEN:
        hits = sorted(n for n in names if rx.search(n))
        line(not hits, f"no {why}" + (f": {hits[0]}" + (f" (+{len(hits) - 1})" if len(hits) > 1 else "") if hits else ""))
    has_py = "runtime/python/python.exe" in names
    print(f"  [{'OK ' if has_py else 'INFO'}] bundled Python: {'yes' if has_py else 'no (source-only package)'}")
    has_llama = "bin/llama/llama-server.exe" in names
    print(f"  [{'OK ' if has_llama else 'INFO'}] bundled model server: {'yes' if has_llama else 'no (Get-Models downloads it)'}")
    if "LICENSE" not in names and "LICENSE.md" not in names and "LICENSE.txt" not in names:
        print("  [WARN] no LICENSE file yet: pick a license before publishing")
    total = sum(s for _, s in files)
    line(total < 1_800_000_000, f"size {total / 1e6:.0f} MB in {len(files)} files (GitHub limit per file is 2 GB)")
    if a.import_test:
        if folder is None:
            print("  [INFO] --import-test needs an unpacked folder")
        else:
            good, info = import_test(folder)
            line(good, f"app starts in test mode ({info})")
    print("RELEASE OK" if ok else "RELEASE FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
