"""스킨 팩 도구 (holopet-skin/1). 코드 수정 없이 캐릭터를 묶고, 나누고, 설치한다.

  python tools/skin_pack.py new mint_rabbit --name Mint --look-from chloe_cat   # 빈 팩 폴더 skins/mint_rabbit/
  python tools/skin_pack.py check skins/mint_rabbit                            # 팩 검사 (폴더 또는 .zip)
  python tools/skin_pack.py install skins/mint_rabbit                          # 앱에 설치
  python tools/skin_pack.py uninstall mint_rabbit                              # 설치한 팩 제거
  python tools/skin_pack.py pack luna_fox --author 이름 --license CC-BY-NC-4.0  # 설치된 캐릭터 → dist/skins/*.zip
  python tools/skin_pack.py list                                               # 설치된 스킨 목록

끝 줄이 'SKIN OK' 면 성공, 'SKIN FAIL' 이면 [필수] 줄을 고치면 된다.
팩 형식 설명은 livechat/skins.py 맨 위와 docs/SKIN_PACK.md.
"""
from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from livechat.skins import (FORMAT, KEY_RE, MANIFEST_EXAMPLE, ALLOWED_EXT, Pack,  # noqa: E402
                            check_pack, safe_rel)

SKIP_IMG_DIRS = {"adult", "videos", "custom", "_cand", "_trash"}
INSTALL_ROOTS = ("characters", "lorebooks", "voices", "images", "themes", "webapp/characters_en")


def _dump(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _print(lines, ok, title=""):
    if title:
        print(f"■ {title}")
    print("\n".join(lines))
    print("SKIN OK" if ok else "SKIN FAIL")
    return 0 if ok else 1


# ---------------- new ----------------
def cmd_new(a) -> int:
    if not KEY_RE.match(a.key):
        print("SKIN FAIL  키는 영문 소문자로 시작, 소문자·숫자·_ 2~32자")
        return 1
    d = ROOT / "skins" / a.key
    if d.exists() and not a.force:
        print(f"SKIN FAIL  {d.relative_to(ROOT)} 이미 있음 (--force 로 덮어쓰기)")
        return 1
    d.mkdir(parents=True, exist_ok=True)
    m = copy.deepcopy(MANIFEST_EXAMPLE)
    m.update(key=a.key, name=a.name, look_from=a.look_from, author=a.author or "",
             description=f"{a.name}, a friendly {a.species} companion.")
    card = {"spec": "chara_card_v2", "spec_version": "2.0", "data": {
        "name": a.name,
        "description": f"{{{{char}}}}는 {a.species} 수인 친구다. 다정하고 솔직하다.",
        "personality": "다정함, 솔직함, 호기심",
        "scenario": "{{user}}의 책상 위에서 함께 지내는 작은 홀로그램 펫.",
        "first_mes": f"*{a.species} 귀를 쫑긋 세운다* 안녕, 나는 {a.name}! 오늘 하루 어땠어?",
        "mes_example": "",
        "system_prompt": "짧고 따뜻하게, 2~3문장으로 대답한다. 친구처럼 말한다.",
        "extensions": {"livechat": {"max_reply_sentences": 3, "mode": "companion"}}}}
    card_en = {"spec": "chara_card_v2", "spec_version": "2.0", "data": {
        "name": a.name,
        "description": f"{{{{char}}}} is a friendly {a.species} companion who lives on {{{{user}}}}'s desk as a small hologram.",
        "personality": "kind, honest, curious",
        "scenario": "A cozy chat with a desk pet.",
        "first_mes": f"[smile] *perks up its {a.species} ears* Hi, I'm {a.name}! How was your day?",
        "mes_example": "",
        "system_prompt": "Reply in 1-3 short, warm sentences. Start with one mood tag: [smile] [tease] [pout] [surprise] [calm]. Friendly, no romance.",
        "extensions": {}}}
    lore = {"name": f"{a.name} lorebook", "entries": [
        {"keys": [a.name, a.species], "content": f"{{{{char}}}} is a {a.species} who loves quiet tea time."},
        {"keys": ["home", "desk", "집"], "content": "{{char}} lives in a soft glow above {{user}}'s desk."}]}
    for name, obj in (("skin.json", m), ("card.json", card), ("card_en.json", card_en), ("lorebook.json", lore)):
        (d / name).write_bytes(_dump(obj))
    (d / "LICENSE.txt").write_text(f"{a.name} skin pack — license: {m['license']}\n", encoding="utf-8")
    print(f"  [만듦] {d.relative_to(ROOT).as_posix()}/ (skin.json, card.json, card_en.json, lorebook.json, LICENSE.txt)")
    ok, lines, _ = check_pack(d, ROOT)
    return _print(lines, ok, f"검사 {a.key}")


# ---------------- check ----------------
def cmd_check(a) -> int:
    rc = 0
    for src in a.src:
        p = Path(src)
        p = p if p.is_absolute() else (Path.cwd() / p)
        ok, lines, _ = check_pack(p, ROOT)
        rc |= _print(lines, ok, str(src))
    return rc


# ---------------- install ----------------
def _record(key: str):
    p = ROOT / "themes" / f"{key}.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def install(src: Path, force: bool = False, log=print) -> bool:
    ok, lines, m = check_pack(src, ROOT)
    for ln in lines:
        log(ln)
    if not ok or m is None:
        log("SKIN FAIL  검사를 통과하지 못해 설치하지 않았어요")
        return False
    key = m["key"]
    prev = _record(key)
    if (ROOT / "characters" / f"{key}.json").exists() and not (prev and prev.get("skin")) and not force:
        log(f"SKIN FAIL  '{key}' 는 이미 있는 기본 캐릭터예요. 다른 key 로 바꾸거나 --force")
        return False
    if prev and prev.get("installed_files"):
        uninstall(key, log=lambda *_: None)

    pack = Pack(src)
    written: list[str] = []
    try:
        names = [f for f, _ in pack.files()]

        def put(rel_dst: str, data: bytes):
            dst = ROOT / rel_dst
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            written.append(rel_dst)

        has_imgs = any(f.startswith("images/") for f in names)
        img_key = key if has_imgs else m["look_from"]
        for f in names:
            if f.startswith("images/"):
                put(f"images/{key}/{f[len('images/'):]}", pack.read(f))

        voice_rel = None
        if "voice.json" in names:
            v = pack.json("voice.json")
            for f in names:
                if f.startswith("voice/"):
                    put(f"voices/{key}_skin/{f[len('voice/'):]}", pack.read(f))
            if v.get("ref_wav"):
                v["ref_wav"] = f"voices/{key}_skin/{v['ref_wav'].split('voice/', 1)[-1]}"
            voice_rel = f"voices/{key}.json"
            put(voice_rel, _dump(v))

        if "lorebook.json" in names:
            put(f"lorebooks/{key}.json", pack.read("lorebook.json"))

        card = pack.json("card.json")
        d = card.setdefault("data", {}) if "data" in card or "spec" in card else card
        lc = d.setdefault("extensions", {}).setdefault("livechat", {})
        if "lorebook.json" in names:
            lc["lorebook"] = key
        else:
            lc.pop("lorebook", None)
        if has_imgs:
            lc.pop("images_from", None)
        else:
            lc["images_from"] = img_key
        lc["avatar"] = f"images/{img_key}/02_full_body.png"
        if voice_rel:
            tts = lc.setdefault("tts", {})
            for eng in ("qwentts", "cosyvoice", "gptsovits"):
                tts[eng] = {"preset": voice_rel, "name": key}
        lc.pop("visual", None)
        put(f"characters/{key}.json", _dump(card))

        if "card_en.json" in names:
            ce = pack.json("card_en.json")
            de = ce.setdefault("data", {})
            ext = de.setdefault("extensions", {})
            if not has_imgs:
                ext["images_from"] = img_key
            put(f"webapp/characters_en/{key}.json", _dump(ce))

        if "preview.png" in names:
            put(f"themes/{key}.preview.png", pack.read("preview.png"))
        rec = {"skin": m, "theme": m.get("theme"), "installed_files": written + [f"themes/{key}.json"]}
        (ROOT / "themes").mkdir(exist_ok=True)
        (ROOT / "themes" / f"{key}.json").write_bytes(_dump(rec))
    except Exception as e:  # noqa: BLE001 — 반쯤 설치된 상태를 남기지 않는다
        for rel in written:
            try:
                (ROOT / rel).unlink()
            except OSError:
                pass
        log(f"SKIN FAIL  설치 중 오류로 되돌렸어요: {e}")
        return False
    finally:
        pack.close()
    log(f"  [설치] {key}: 파일 {len(written)}개 (그림: {'자기 것' if has_imgs else img_key + ' 것을 빌림'})")
    log("SKIN OK")
    return True


def cmd_install(a) -> int:
    p = Path(a.src)
    p = p if p.is_absolute() else (Path.cwd() / p)
    return 0 if install(p, a.force) else 1


# ---------------- uninstall ----------------
def uninstall(key: str, log=print) -> bool:
    rec = _record(key)
    if not rec or not rec.get("skin"):
        log(f"SKIN FAIL  '{key}' 는 스킨 팩으로 설치된 캐릭터가 아니에요 (기본 캐릭터는 지우지 않아요)")
        return False
    n = 0
    dirs = set()
    for rel in rec.get("installed_files", []):
        if not safe_rel(rel) or not rel.startswith(INSTALL_ROOTS):
            continue
        p = ROOT / rel
        if p.is_file():
            p.unlink()
            n += 1
            dirs.add(p.parent)
    for dpath in sorted(dirs, key=lambda x: len(x.parts), reverse=True):
        cur = dpath
        while cur != ROOT and cur.name not in ("characters", "lorebooks", "voices", "images", "themes", "characters_en"):
            try:
                cur.rmdir()
            except OSError:
                break
            cur = cur.parent
    log(f"  [제거] {key}: 파일 {n}개")
    log("SKIN OK")
    return True


def cmd_uninstall(a) -> int:
    return 0 if uninstall(a.key) else 1


# ---------------- pack ----------------
def build_pack(key: str, out_dir: Path, author: str = "", license_: str = "", version: str = "",
               accent: str = "", log=print) -> Path | None:
    cp = ROOT / "characters" / f"{key}.json"
    if not KEY_RE.match(key) or not cp.is_file():
        log(f"SKIN FAIL  characters/{key}.json 없음")
        return None
    card = json.loads(cp.read_text(encoding="utf-8"))
    d = card.get("data", card)
    lc = d.get("extensions", {}).get("livechat", {})
    rec = _record(key) or {}
    m = copy.deepcopy(rec.get("skin") or {})
    m.update({"format": FORMAT, "key": key})
    m.setdefault("name", d.get("name", key))
    m["version"] = version or m.get("version") or "1.0.0"
    m["author"] = author or m.get("author", "")
    m["license"] = license_ or m.get("license", "")
    m.setdefault("rating", "sfw")
    m.setdefault("description", (d.get("personality") or "")[:200])
    m.setdefault("price", "free")
    if accent:
        m.setdefault("theme", {})["accent"] = accent
    elif rec.get("theme"):
        m["theme"] = rec["theme"]

    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{key}-{m['version']}.holopet-skin.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        img_dir = ROOT / "images" / key
        if img_dir.is_dir():
            m.pop("look_from", None)
            for p in sorted(img_dir.rglob("*")):
                rel = p.relative_to(img_dir)
                if p.is_file() and not p.is_symlink() and not (set(rel.parts) & SKIP_IMG_DIRS) \
                        and p.suffix.lower() in ALLOWED_EXT:
                    z.write(p, f"images/{rel.as_posix()}")
        else:
            m["look_from"] = lc.get("images_from", "")
        lb = lc.get("lorebook") or key
        if (ROOT / "lorebooks" / f"{lb}.json").is_file():
            z.write(ROOT / "lorebooks" / f"{lb}.json", "lorebook.json")
        presets = [v.get("preset") for v in (lc.get("tts") or {}).values() if isinstance(v, dict) and v.get("preset")]
        if presets and (ROOT / presets[0]).is_file():
            v = json.loads((ROOT / presets[0]).read_text(encoding="utf-8"))
            ref = v.get("ref_wav")
            if ref and (ROOT / ref).is_file():
                z.write(ROOT / ref, f"voice/{Path(ref).name}")
                v["ref_wav"] = f"voice/{Path(ref).name}"
            else:
                v.pop("ref_wav", None)
            z.writestr("voice.json", _dump(v))
        en = ROOT / "webapp" / "characters_en" / f"{key}.json"
        if en.is_file():
            z.write(en, "card_en.json")
        z.writestr("card.json", _dump(card))
        z.writestr("skin.json", _dump(m))
        z.writestr("LICENSE.txt", f"{m['name']} skin pack\nAuthor: {m['author'] or '(not set)'}\nLicense: {m['license'] or '(not set)'}\n")
        prev = ROOT / "themes" / f"{key}.preview.png"
        if prev.is_file():
            z.write(prev, "preview.png")
    ok, lines, _ = check_pack(out, ROOT)
    for ln in lines:
        log(ln)
    log(f"  [만듦] {out.relative_to(ROOT).as_posix() if out.is_relative_to(ROOT) else out} ({out.stat().st_size / 1e6:.1f}MB)")
    log("SKIN OK" if ok else "SKIN FAIL")
    return out if ok else None


def cmd_pack(a) -> int:
    out = Path(a.out) if a.out else ROOT / "dist" / "skins"
    return 0 if build_pack(a.key, out, a.author, a.license, a.version, a.accent) else 1


def cmd_list(_a) -> int:
    found = False
    for p in sorted((ROOT / "themes").glob("*.json")) if (ROOT / "themes").is_dir() else []:
        rec = _record(p.stem) or {}
        s = rec.get("skin")
        if s:
            found = True
            print(f"  {s.get('key')}  {s.get('name')}  v{s.get('version')}  by {s.get('author') or '-'}  [{s.get('license')}]")
    if not found:
        print("  (설치된 스킨 팩 없음)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="HoloPet skin pack tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new", help="빈 팩 폴더 만들기")
    n.add_argument("key")
    n.add_argument("--name", required=True)
    n.add_argument("--species", default="fox")
    n.add_argument("--look-from", default="chloe_cat")
    n.add_argument("--author", default="")
    n.add_argument("--force", action="store_true")
    c = sub.add_parser("check", help="팩 검사")
    c.add_argument("src", nargs="+")
    i = sub.add_parser("install", help="팩 설치")
    i.add_argument("src")
    i.add_argument("--force", action="store_true")
    u = sub.add_parser("uninstall", help="설치한 팩 제거")
    u.add_argument("key")
    p = sub.add_parser("pack", help="설치된 캐릭터를 팩 zip 으로")
    p.add_argument("key")
    p.add_argument("--author", default="")
    p.add_argument("--license", default="")
    p.add_argument("--version", default="")
    p.add_argument("--accent", default="")
    p.add_argument("--out", default="")
    sub.add_parser("list", help="설치된 스킨 목록")
    a = ap.parse_args(argv)
    return {"new": cmd_new, "check": cmd_check, "install": cmd_install, "uninstall": cmd_uninstall,
            "pack": cmd_pack, "list": cmd_list}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
