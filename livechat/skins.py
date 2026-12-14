"""스킨 팩(holopet-skin/1): 캐릭터 하나를 '카드 + 설정집 + 그림/3D + 목소리 + 화면 색'으로 묶은 폴더 또는 zip.

팩 안 구조 (skin.json 만 필수 + card.json 필수, 나머지는 선택):
  skin.json        매니페스트 (아래 MANIFEST_EXAMPLE)
  card.json        chara_card_v2 카드 (데스크톱 앱, 한국어 등)
  card_en.json     영어 카드 (웹판용, 선택)
  lorebook.json    설정집 {"entries":[{"keys":[...],"content":"..."}]}
  voice.json       목소리 설정 (ref_wav 는 팩 안 voice/ 폴더 기준 상대 경로)
  voice/           참고 음성 wav 등
  images/          그림·3D (images/<키>/ 와 같은 구조). 없으면 매니페스트 look_from 캐릭터 그림을 빌림
  preview.png      갤러리용 미리보기 (선택)
  LICENSE.txt      이 팩의 라이선스 문구 (권장)

설치하면 기존 캐릭터 폴더 구조(characters/, lorebooks/, voices/, images/, themes/)로 풀리므로
앱 코드는 그대로 동작한다. 설치 기록은 themes/<키>.json 에 남아 제거할 때 쓴다.
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path, PurePosixPath

FORMAT = "holopet-skin/1"
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
VER_RE = re.compile(r"^\d+\.\d+\.\d+$")
THEME_KEYS = ("accent", "bg", "panel", "line", "text", "dim")
ALLOWED_EXT = {".json", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".glb", ".webm", ".mp4",
               ".wav", ".mp3", ".ogg", ".txt", ".md"}
MAX_FILES = 4000
MAX_TOTAL = 400 * 1024 * 1024      # 400MB
MAX_FILE = 150 * 1024 * 1024       # 150MB
RATINGS = ("sfw",)                 # 공개 배포용 팩은 SFW 만 받는다

MANIFEST_EXAMPLE = {
    "format": FORMAT,
    "key": "mint_rabbit",
    "name": "Mint",
    "version": "1.0.0",
    "author": "your name",
    "license": "CC-BY-4.0",
    "rating": "sfw",
    "description": "A calm rabbit friend who likes tea and long walks.",
    "languages": ["ko", "en"],
    "look_from": "chloe_cat",
    "price": "free",
    "theme": {"accent": "#3fb68b", "bg": "#0f1714", "panel": "#17221d",
              "line": "#284036", "text": "#e8f3ee", "dim": "#8fa79b"},
}


class Pack:
    """폴더나 zip 을 같은 방식으로 읽는 얇은 래퍼. 경로는 항상 팩 기준 posix 상대 경로."""

    def __init__(self, src: Path):
        self.src = Path(src)
        self.zip = zipfile.ZipFile(self.src) if self.src.is_file() else None
        self.prefix = ""
        if self.zip is not None:
            names = [n for n in self.zip.namelist() if not n.endswith("/")]
            if "skin.json" not in names:
                tops = {n.split("/", 1)[0] for n in names if "/" in n}
                if len(tops) == 1 and f"{next(iter(tops))}/skin.json" in names:
                    self.prefix = next(iter(tops)) + "/"

    def close(self):
        if self.zip is not None:
            self.zip.close()

    def files(self) -> list[tuple[str, int]]:
        if self.zip is not None:
            out = []
            for i in self.zip.infolist():
                if i.is_dir() or not i.filename.startswith(self.prefix):
                    continue
                out.append((i.filename[len(self.prefix):], i.file_size))
            return out
        return [(p.relative_to(self.src).as_posix(), p.stat().st_size)
                for p in sorted(self.src.rglob("*")) if p.is_file() or p.is_symlink()]

    def is_link(self, rel: str) -> bool:
        if self.zip is not None:
            info = self.zip.getinfo(self.prefix + rel)
            return (info.external_attr >> 16) & 0o170000 == 0o120000
        return (self.src / rel).is_symlink()

    def has(self, rel: str) -> bool:
        return rel in {f for f, _ in self.files()}

    def read(self, rel: str) -> bytes:
        if self.zip is not None:
            return self.zip.read(self.prefix + rel)
        return (self.src / rel).read_bytes()

    def json(self, rel: str):
        return json.loads(self.read(rel).decode("utf-8"))


def safe_rel(rel: str) -> bool:
    if not rel or "\\" in rel or rel.startswith("/") or ":" in rel:
        return False
    parts = PurePosixPath(rel).parts
    return all(p not in ("", ".", "..") for p in parts)


def theme_errors(theme) -> list[str]:
    if theme is None:
        return []
    if not isinstance(theme, dict):
        return ["theme 은 {\"accent\": \"#rrggbb\", ...} 형태여야 함"]
    errs = [f"theme.{k} 은 모르는 항목 (쓸 수 있는 것: {', '.join(THEME_KEYS)})" for k in theme if k not in THEME_KEYS]
    errs += [f"theme.{k} 값 '{v}' 는 #rrggbb 색이 아님" for k, v in theme.items()
             if k in THEME_KEYS and not (isinstance(v, str) and HEX_RE.match(v))]
    return errs


def check_pack(src: Path, root: Path | None = None) -> tuple[bool, list[str], dict | None]:
    """팩 검사. (통과, 줄 목록, 매니페스트). root 를 주면 look_from 캐릭터가 설치돼 있는지도 본다."""
    lines: list[str] = []
    ok = True

    def must(cond, msg, detail=""):
        nonlocal ok
        ok &= bool(cond)
        lines.append(f"  [{'OK ' if cond else '필수'}] {msg}" + (f"  ({detail})" if detail else ""))

    def opt(cond, msg, fallback):
        lines.append(f"  [{'OK ' if cond else '선택'}] {msg}" + ("" if cond else f"  → 없으면: {fallback}"))

    try:
        pack = Pack(src)
    except (zipfile.BadZipFile, OSError) as e:
        return False, [f"  [필수] 팩 열기  ({e})"], None
    try:
        files = pack.files()
        names = {f for f, _ in files}
        bad_paths = [f for f, _ in files if not safe_rel(f)]
        must(not bad_paths, "파일 경로가 팩 안에만 있음", ", ".join(bad_paths[:3]))
        links = [f for f, _ in files if safe_rel(f) and pack.is_link(f)]
        must(not links, "바로가기(심볼릭 링크) 없음", ", ".join(links[:3]))
        bad_ext = sorted({f for f, _ in files if PurePosixPath(f).suffix.lower() not in ALLOWED_EXT})
        must(not bad_ext, "허용된 파일 종류만 (그림·3D·소리·json·txt)", ", ".join(bad_ext[:3]))
        total = sum(s for _, s in files)
        big = [f for f, s in files if s > MAX_FILE]
        must(len(files) <= MAX_FILES and total <= MAX_TOTAL and not big, "크기 제한 (400MB, 파일 4000개, 한 파일 150MB)",
             f"{len(files)}개, {total / 1e6:.1f}MB" + (f", 큰 파일 {big[0]}" if big else ""))
        if not ok:
            return False, lines, None

        m = None
        if "skin.json" in names:
            try:
                m = pack.json("skin.json")
            except Exception as e:  # noqa: BLE001
                must(False, "skin.json 읽기", str(e))
        else:
            must(False, "skin.json 매니페스트")
        if not isinstance(m, dict):
            return False, lines, None
        must(m.get("format") == FORMAT, f"format = {FORMAT}", str(m.get("format")))
        key = m.get("key", "")
        must(isinstance(key, str) and bool(KEY_RE.match(key)), "key (영문 소문자·숫자·_ 2~32자)", str(key))
        must(isinstance(m.get("name"), str) and 0 < len(m["name"]) <= 40, "name (1~40자)")
        must(isinstance(m.get("version"), str) and bool(VER_RE.match(m["version"])), "version (예: 1.0.0)", str(m.get("version")))
        must(m.get("rating") in RATINGS, "rating = sfw (공개 배포 팩은 SFW 만)", str(m.get("rating")))
        must(isinstance(m.get("license"), str) and bool(m["license"].strip()), "license (예: CC-BY-4.0)")
        opt(bool(str(m.get("author", "")).strip()), "author", "만든 사람 표시 없음")
        terr = theme_errors(m.get("theme"))
        if m.get("theme") is None:
            opt(False, "theme 색", "앱 기본 색")
        else:
            must(not terr, "theme 색", "; ".join(terr))

        card = None
        if "card.json" in names:
            try:
                card = pack.json("card.json")
            except Exception as e:  # noqa: BLE001
                must(False, "card.json 읽기", str(e))
        must(isinstance(card, dict), "card.json (chara_card_v2 카드)")
        if isinstance(card, dict):
            d = card.get("data", card)
            must(bool(d.get("name")), "카드 이름(name)")
            must(bool(d.get("first_mes")), "첫 인사(first_mes)")
        if "card_en.json" in names:
            try:
                ce = pack.json("card_en.json")
                de = ce.get("data", ce)
                must(bool(de.get("name")) and bool(de.get("first_mes")), "영어 카드 card_en.json (name·first_mes)")
            except Exception as e:  # noqa: BLE001
                must(False, "card_en.json 읽기", str(e))
        else:
            opt(False, "영어 카드 card_en.json", "웹판(영어)에는 안 나옴")

        if "lorebook.json" in names:
            try:
                lb = pack.json("lorebook.json")
                ents = lb.get("entries") if isinstance(lb, dict) else None
                must(isinstance(ents, list) and all(e.get("keys") and e.get("content") for e in ents),
                     "설정집 lorebook.json (항목마다 keys·content)", f"{len(ents) if isinstance(ents, list) else 0}개")
            except Exception as e:  # noqa: BLE001
                must(False, "lorebook.json 읽기", str(e))
        else:
            opt(False, "설정집 lorebook.json", "세계관 설정 없이 대화")

        if "voice.json" in names:
            try:
                v = pack.json("voice.json")
                ref = v.get("ref_wav")
                if ref:
                    must(safe_rel(ref) and ref in names, "voice.json 의 ref_wav 파일이 팩 안에 있음", str(ref))
                else:
                    opt(True, "목소리 voice.json", "")
            except Exception as e:  # noqa: BLE001
                must(False, "voice.json 읽기", str(e))
        else:
            opt(False, "목소리 voice.json", "윈도우 기본 음성 또는 브라우저 음성")

        has_imgs = any(f.startswith("images/") for f in names)
        look = m.get("look_from")
        if has_imgs:
            full = any(f in names for f in ("images/02_full_body.png", "images/sprites/02_full_body.png"))
            must(full, "전신 그림 images/02_full_body.png")
            opt("images/model_pet_rigged.glb" in names, "뼈대 붙은 3D images/model_pet_rigged.glb", "3D·웹판은 빌린 모델 또는 2D")
        else:
            must(isinstance(look, str) and bool(KEY_RE.match(look or "")), "images/ 폴더 또는 look_from (빌려 쓸 캐릭터 키)", str(look))
            if root is not None and isinstance(look, str):
                must((root / "images" / look).is_dir(), f"빌릴 그림 images/{look}/ 이 설치돼 있음")
        opt("preview.png" in names, "미리보기 preview.png", "갤러리에 이름만 표시")
        opt("LICENSE.txt" in names, "LICENSE.txt", "매니페스트 license 값만 표시")
        return ok, lines, m
    finally:
        pack.close()


def load_theme(root: Path, key: str) -> dict | None:
    """설치된 스킨의 화면 색. 없거나 잘못되면 None (앱 기본 색)."""
    p = Path(root) / "themes" / f"{key}.json"
    if not KEY_RE.match(key or "") or not p.is_file():
        return None
    try:
        t = json.loads(p.read_text(encoding="utf-8")).get("theme")
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(t, dict) or theme_errors(t):
        return None
    return {k: t[k] for k in THEME_KEYS if k in t}
