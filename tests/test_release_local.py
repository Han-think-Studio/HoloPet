"""첫 배포판(내 PC 전용 영어판) 점검: 초대 없이 열림, 다른 기기 차단, 캐릭터별 북미 영어 목소리, 스킨 팩."""
import importlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
pytest.importorskip("httpx")

from webapp import tts_en  # noqa: E402
from livechat import skins  # noqa: E402


@pytest.fixture()
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLOPET_MODE", "local")
    monkeypatch.setenv("HOLOPET_WEB_DATA", str(tmp_path / "web"))
    monkeypatch.setenv("HOLOPET_LLM_BASE_URL", "mock")
    monkeypatch.setenv("HOLOPET_MIN_SECONDS_BETWEEN", "0")
    monkeypatch.setenv("HOLOPET_EXTRACT_EVERY", "0")
    monkeypatch.setenv("HOLOPET_TTS", "off")
    import webapp.server as srv
    srv = importlib.reload(srv)
    from fastapi.testclient import TestClient
    return srv, TestClient(srv.app)


def test_local_mode_needs_no_invite_and_has_no_cap(local):
    srv, c = local
    assert c.get("/", follow_redirects=False).status_code == 303
    me = c.get("/api/me").json()
    assert me["mode"] == "local" and me["chars"]
    key = me["chars"][0]["key"]
    assert c.post("/api/chat", json={"char": key, "text": "hi"}).status_code == 428  # 나이 확인은 그대로
    c.post("/api/age", json={"old_enough": True})
    for i in range(8):
        r = c.post("/api/chat", json={"char": key, "text": f"hello {i}"})
        assert r.status_code == 200, r.text
    assert c.post("/api/tts", json={"char": key, "text": "hi"}).status_code == 404  # 음성 꺼짐 → 브라우저 음성


def test_local_mode_blocks_other_computers(local):
    srv, _ = local
    from fastapi.testclient import TestClient
    other = TestClient(srv.app, client=("192.168.0.20", 50000))
    assert other.get("/api/me").status_code == 403


def test_every_english_character_has_a_fitting_us_voice(local):
    srv, c = local
    vmap = tts_en.load_voice_map(ROOT)
    females, males = {"luna_fox", "chloe_cat"}, {"baekho_tiger", "lycaon_wolf"}
    for ch in c.get("/api/me").json()["chars"]:
        v = ch["voice"]
        assert v["lang"] == "en-US" and v["prefer"]
        k = tts_en.kokoro_voice(vmap, ch["key"], srv.CHARS[ch["key"]])
        assert k["voice"].startswith(("af_", "am_"))  # a = American English
        if ch["key"] in females:
            assert k["voice"].startswith("af_") and v["pitch"] >= 1.0
        if ch["key"] in males:
            assert k["voice"].startswith("am_") and v["pitch"] <= 1.0
    assert len({tts_en.kokoro_voice(vmap, k, {})["voice"] for k in females | males}) == 4  # 넷 다 다른 목소리


def test_speakable_strips_actions_and_tags():
    assert tts_en.speakable("[smile] *wags tail* Hi there! *hops*") == "Hi there!"
    assert len(tts_en.speakable("a" * 900)) == 400


def test_kokoro_voice_rejects_bad_values():
    v = tts_en.kokoro_voice({"x": {"kokoro": "../../etc", "speed": 9}}, "x", {})
    assert v == {"voice": "af_heart", "speed": 1.5}


def test_kokoro_synth_if_installed():
    t = tts_en.KokoroTTS(ROOT)
    if not t.available():
        pytest.skip("Kokoro model files not downloaded")
    wav = t.synth("Hi, I'm Luna!", "af_bella", 1.05)
    assert wav[:4] == b"RIFF" and len(wav) > 20000


# ---------------- 스킨 팩 ----------------
def test_example_skin_pack_passes_check():
    ok, lines, m = skins.check_pack(ROOT / "skins" / "mint_rabbit", ROOT)
    assert ok, "\n".join(lines)
    assert m["rating"] == "sfw" and m["theme"]["accent"].startswith("#")


def _zip(tmp, files: dict) -> Path:
    p = tmp / "pack.zip"
    with zipfile.ZipFile(p, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return p


def test_skin_check_rejects_unsafe_packs(tmp_path):
    good = json.loads((ROOT / "skins" / "mint_rabbit" / "skin.json").read_text(encoding="utf-8"))
    card = (ROOT / "skins" / "mint_rabbit" / "card.json").read_text(encoding="utf-8")
    base = {"skin.json": json.dumps(good), "card.json": card}
    assert skins.check_pack(_zip(tmp_path, base), ROOT)[0]
    for bad in ({"../evil.json": "{}"}, {"run.exe": "MZ"}, {"skin.json": json.dumps({**good, "rating": "adult"})},
                {"skin.json": json.dumps({**good, "theme": {"accent": "red"}})},
                {"skin.json": json.dumps({**good, "key": "Bad Key"})}):
        assert not skins.check_pack(_zip(tmp_path, {**base, **bad}), ROOT)[0], bad


def test_skin_install_and_uninstall_roundtrip(tmp_path, monkeypatch):
    import tools.skin_pack as sp
    fake = tmp_path / "root"
    for d in ("characters", "lorebooks", "voices", "themes", "webapp/characters_en"):
        (fake / d).mkdir(parents=True)
    shutil.copytree(ROOT / "images" / "chloe_cat", fake / "images" / "chloe_cat",
                    ignore=shutil.ignore_patterns("master", "matrix", "sprites", "head"))
    monkeypatch.setattr(sp, "ROOT", fake)
    log = []
    assert sp.install(ROOT / "skins" / "mint_rabbit", log=log.append), "\n".join(log)
    card = json.loads((fake / "characters" / "mint_rabbit.json").read_text(encoding="utf-8"))
    assert card["data"]["extensions"]["livechat"]["images_from"] == "chloe_cat"
    en = json.loads((fake / "webapp" / "characters_en" / "mint_rabbit.json").read_text(encoding="utf-8"))
    assert en["data"]["extensions"]["images_from"] == "chloe_cat"
    assert skins.load_theme(fake, "mint_rabbit")["accent"].startswith("#")
    assert not sp.install(ROOT / "skins" / "mint_rabbit", log=lambda *_: None) is False  # 다시 설치 = 덮어쓰기
    assert sp.uninstall("mint_rabbit", log=lambda *_: None)
    assert not (fake / "characters" / "mint_rabbit.json").exists()
    assert not (fake / "themes" / "mint_rabbit.json").exists()
    assert (fake / "images" / "chloe_cat").is_dir()  # 빌려 쓴 그림은 지우지 않음
    assert not sp.uninstall("chloe_cat", log=lambda *_: None)  # 기본 캐릭터는 못 지움
