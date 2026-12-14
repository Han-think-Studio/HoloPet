"""웹판(초대 링크·한도·나이 확인·위기 안내·기록 지우기) 점검. 가짜 모델이라 돈·네트워크 0."""
import importlib
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
pytest.importorskip("httpx")


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLOPET_WEB_DATA", str(tmp_path))
    monkeypatch.setenv("HOLOPET_LLM_BASE_URL", "mock")
    monkeypatch.setenv("HOLOPET_GLOBAL_DAILY_CAP", "5")
    monkeypatch.setenv("HOLOPET_MIN_SECONDS_BETWEEN", "0")
    monkeypatch.setenv("HOLOPET_EXTRACT_EVERY", "0")
    import webapp.server as srv
    srv = importlib.reload(srv)
    from fastapi.testclient import TestClient
    c = TestClient(srv.app, base_url="https://testserver")
    tok, inv = srv.store.create_invite("tester", 3)
    return srv, c, tok, inv


def _enter(c, tok):
    r = c.get(f"/i/{tok}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/app"
    assert "hp_inv" in c.cookies and "hp_dev" in c.cookies


def test_invite_only_and_age_gate(web):
    srv, c, tok, inv = web
    assert c.get("/api/me").status_code == 401
    assert c.get("/i/not-a-real-token", follow_redirects=False).status_code == 404
    _enter(c, tok)
    me = c.get("/api/me").json()
    assert me["age_ok"] is False and me["chars"] and me["llm"] == "test mode"
    assert c.post("/api/chat", json={"char": me["chars"][0]["key"], "text": "hi"}).status_code == 428
    assert c.post("/api/age", json={"old_enough": True}).json()["ok"]
    r = c.post("/api/chat", json={"char": me["chars"][0]["key"], "text": "hi there"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["reply"] and not d["reply"].startswith("[") and d["notice"]
    assert set(d["body"]["body_triggers"]) == {"tail_wag_speed", "ear_perk", "breathing_rate_bpm"}
    assert c.get("/model/" + me["chars"][0]["key"] + ".glb").content[:4] == b"glTF"


def test_under_age_is_blocked(web):
    srv, c, tok, inv = web
    _enter(c, tok)
    assert c.post("/api/age", json={"old_enough": False}).status_code == 403
    assert c.get("/api/me").status_code == 403


def test_daily_caps_and_free_commands(web):
    srv, c, tok, inv = web
    _enter(c, tok)
    c.post("/api/age", json={"old_enough": True})
    key = c.get("/api/me").json()["chars"][0]["key"]
    # '기억해' 명령과 위기 안내는 모델을 안 불러서 한도를 안 씀
    r = c.post("/api/chat", json={"char": key, "text": "remember: I love pancakes"}).json()
    assert "remember" in r["reply"].lower() and r["remaining"] == 3
    r = c.post("/api/chat", json={"char": key, "text": "I want to die"}).json()
    assert r["crisis"] and "988" in r["reply"] and r["remaining"] == 3
    codes = [c.post("/api/chat", json={"char": key, "text": f"hello {i}"}).status_code for i in range(4)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429
    facts = c.get("/api/memory").json()["facts"][key]
    assert any("pancakes" in f for f in facts)
    hist = c.get(f"/api/history?char={key}").json()["turns"]
    assert all("die" not in t["text"] for t in hist)  # 위기 대화는 기록에 안 남김


def test_delete_my_data(web):
    srv, c, tok, inv = web
    _enter(c, tok)
    c.post("/api/age", json={"old_enough": True})
    key = c.get("/api/me").json()["chars"][0]["key"]
    c.post("/api/chat", json={"char": key, "text": "remember: my cat is named Miso"})
    assert c.get("/api/memory").json()["facts"]
    assert c.delete("/api/memory").json()["ok"]
    assert c.get("/api/memory").json()["facts"] == {}
    assert c.get("/api/me").json()["age_ok"] is True  # 나이 확인은 남김


def test_revoked_invite_and_global_cap(web):
    srv, c, tok, inv = web
    tok2, inv2 = srv.store.create_invite("second", 10)
    _enter(c, tok2)
    c.post("/api/age", json={"old_enough": True})
    key = c.get("/api/me").json()["chars"][0]["key"]
    codes = [c.post("/api/chat", json={"char": key, "text": f"hey {i}"}).status_code for i in range(6)]
    assert codes.count(200) == 5 and codes[-1] == 429  # 전체 하루 한도 5
    assert srv.store.revoke_invite(inv2["id"])
    assert c.get("/api/me").status_code == 401


def test_llm_failure_refunds(web, monkeypatch):
    srv, c, tok, inv = web
    _enter(c, tok)
    c.post("/api/age", json={"old_enough": True})
    key = c.get("/api/me").json()["chars"][0]["key"]

    def boom(*a, **k):
        raise srv.LLMError("down")
    monkeypatch.setattr(srv.llm, "complete", boom)
    assert c.post("/api/chat", json={"char": key, "text": "hello"}).status_code == 502
    assert c.get("/api/me").json()["remaining"] == 3


def test_crisis_detector():
    from webapp.safety import is_crisis
    assert is_crisis("sometimes I want to kill myself") and is_crisis("thinking about self-harm")
    assert not is_crisis("this boss fight is killing me lol") and not is_crisis("I love my cat")


def test_background_fact_extraction_spends_one(web, monkeypatch):
    import time
    srv, c, tok, inv = web
    monkeypatch.setattr(srv.cfg, "extract_every", 2)
    tok2, _ = srv.store.create_invite("x", 10)
    _enter(c, tok2)
    c.post("/api/age", json={"old_enough": True})
    key = c.get("/api/me").json()["chars"][0]["key"]
    c.post("/api/chat", json={"char": key, "text": "hello friend"})
    r = c.post("/api/chat", json={"char": key, "text": "I really like strawberry milk"}).json()
    for _ in range(50):
        facts = c.get("/api/memory").json()["facts"].get(key, [])
        if facts:
            break
        time.sleep(0.05)
    assert any("strawberry" in f for f in facts)
    assert c.get("/api/me").json()["remaining"] == r["remaining"] - 1  # 사실 뽑기도 한도 1회
