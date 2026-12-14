"""핵심 모듈 단위 테스트 (Windows 전용 부분 없이 어디서나 실행). 실행: python -m pytest -q"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from livechat.character import Character, find_character  # noqa: E402
from livechat.filters import for_tts, hangul_ratio  # noqa: E402
from livechat.lorebook import Lorebook  # noqa: E402
from livechat.memory import Memory  # noqa: E402
from livechat.sentence import SentenceSplitter  # noqa: E402
import char_set_builder as csb  # noqa: E402

CHARS = ["luna_fox", "lycaon_wolf", "chloe_cat", "baekho_tiger"]


def test_sentence_splitter_streams_sentences():
    sp = SentenceSplitter(first_comma=False)
    out = []
    for piece in ["안녕, 자기", "! 오늘 ", "기분 어때? ", "나는 좋아"]:
        out += sp.feed(piece)
    out += sp.flush()
    assert out[0].startswith("안녕")
    assert out[-1] == "나는 좋아"


def test_for_tts_strips_actions_and_tags():
    out = for_tts("*꼬리를 흔든다* 어서 와! 😀")
    assert "꼬리" not in out and out == "어서 와!"
    assert hangul_ratio("안녕하세요 반가워요") == 1.0 and hangul_ratio("hello") == 0.0


def test_every_character_has_card_visual_and_lorebook():
    for c in CHARS:
        ch = Character(find_character(ROOT / "characters", c), "나")
        assert ch.name and ch.lorebook == c
        assert (ROOT / "characters" / f"{c}_visual.json").exists()
        lb = Lorebook(ROOT / "lorebooks" / f"{c}.json")
        assert lb.entries, c
        assert lb.select("꼬리가 왜 그래", 800), c


def test_char_set_builder_reads_visual_json():
    vv = json.loads((ROOT / "characters" / "luna_fox_visual.json").read_text(encoding="utf-8"))
    outfits = csb.outfit_stages_for(vv)
    assert outfits and all("id" in o and "label" in o for o in outfits)
    assert csb.stances_for(vv)[0]["id"] == "stand"
    assert csb.outfit_stages_for({}) and csb.custom_slots_for({}) == [] and csb.foregrounds_for({}) == []


def test_memory_roundtrip(tmp_path):
    m = Memory(tmp_path / "m.json", history_turns=2, chunk_turns=1)
    m.add("user", "나는 허브차를 좋아해")
    m.add("assistant", "알겠어")
    m.save()
    m2 = Memory(tmp_path / "m.json", history_turns=2, chunk_turns=1)
    assert m2.snapshot()[1][0]["content"] == "나는 허브차를 좋아해"


# ---------- 레코드 장기기억 ----------
from livechat.records import RecordStore, parse_fact_lines, REMEMBER_RE  # noqa: E402


def test_parse_fact_lines_validates_format():
    raw = "- 사용자는 캐모마일 차를 좋아한다 | 캐모마일, 차\n잡담입니다\n- ok | x\n없음"
    facts = parse_fact_lines(raw)
    assert len(facts) == 2  # '잡담입니다'는 키워드 없어도 한글 문장이라 통과, 'ok'는 너무 짧아 탈락
    assert facts[0]["keys"] == ["캐모마일", "차"] or facts[0]["keys"][0] == "캐모마일"
    assert parse_fact_lines("없음") == []


def test_record_store_dedupe_select_and_reload(tmp_path):
    r = RecordStore(tmp_path / "luna")
    assert r.add_fact("내 생일은 3월 14일이야", source="user")
    assert not r.add_fact("내 생일은 3월 14일이야!")  # 중복
    r.add_fact("사용자는 캐모마일 차를 좋아한다", ["캐모마일", "차"])
    r.append_turn("user", "안녕")
    assert "3월 14일" in r.select("내 생일 기억나?")
    assert "캐모마일" in r.select("캐모마일 차 마실래?")
    assert r.select("날씨 어때") == ""
    r2 = RecordStore(tmp_path / "luna")
    assert len(r2.facts) == 2 and r2.turn_count == 1


def test_extract_retries_when_format_is_wrong(tmp_path):
    r = RecordStore(tmp_path / "x")
    calls = []

    # 첫 응답은 형식이 틀린 영어 → 검증 실패 → 더 엄격한 지시로 재시도
    def fake_complete_en(prompt):
        calls.append(prompt)
        return "sorry" if len(calls) == 1 else "- 사용자는 등산을 좋아한다 | 등산"

    added = r.extract_now([{"role": "user", "text": "나 등산 좋아해"}], fake_complete_en, "루나", "나")
    assert added == 1 and len(calls) == 2
    log = (tmp_path / "x" / "extract_log.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(log) == 2 and '"ok": false' in log[0] and '"ok": true' in log[1]


def test_remember_command():
    assert REMEMBER_RE.match("기억해: 나는 고양이를 키워").group(1) == "나는 고양이를 키워"
    assert REMEMBER_RE.match("오늘 뭐 기억해?") is None


def test_body_state_rules_and_smoothing():
    from livechat.body import BodyState, target_from
    t, e, b = target_from("smile", "*꼬리를 살랑 흔든다.* 안녕")
    assert t > 0.9 and e >= 0.7
    t2, e2, b2 = target_from("pout", "*귀가 축 처진다.*")
    assert t2 < 0.1 and e2 < 0.1
    bs = BodyState("luna_fox")
    p = bs.update("surprise", "*깜짝 놀라 귀를 쫑긋 세운다*")
    bt = p["body_triggers"]
    assert 0.5 < bt["ear_perk"] <= 1.0          # 보간이라 목표(1.0)까지 한 번에 가진 않음
    assert 14 < bt["breathing_rate_bpm"] <= 30
    assert p["protocol_version"] == "1.0" and p["lamport"] == 1
    assert set(p["emotion_weights"]) == {"affection", "excitement", "calm"}


def test_check_character_all_bundled_pass():
    import importlib.util
    spec = importlib.util.spec_from_file_location("cc", ROOT / "tools" / "check_character.py")
    cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)
    for k in ("luna_fox", "lycaon_wolf", "chloe_cat", "baekho_tiger"):
        ok, lines = cc.check(k)
        assert ok, "\n".join(lines)
    ok, _ = cc.check("no_such_character_xyz")
    assert not ok


def test_rigged_glbs_have_skin_and_valid_weights():
    """tools/autorig_glb.py 결과: 뼈대·가중치가 들어 있고 가중치 합이 1."""
    import pytest
    pytest.importorskip("scipy")
    import autorig_glb as ar
    import numpy as np
    keys = [p.parent.name for p in sorted((ROOT / "images").glob("*/model_pet_rigged.glb"))]
    assert keys, "뼈대 붙은 모델이 없음 (python tools/autorig_glb.py --all)"
    for k in keys:
        d = ROOT / "images" / k
        info = json.loads((d / "rig.json").read_text(encoding="utf-8"))
        names = [b if isinstance(b, str) else b["name"] for b in info["bones"]]
        for need in ("root", "hips", "spine", "chest", "neck", "head"):
            assert need in names, (k, need)
        assert info["facing"] in ("+z", "-z")
        g, b = ar.read_glb_raw(d / "model_pet_rigged.glb")
        assert g["skins"] and len(g["skins"][0]["joints"]) == len(names)
        prim = g["meshes"][0]["primitives"][0]["attributes"]
        w = ar.accessor(g, b, prim["WEIGHTS_0"])
        j = ar.accessor(g, b, prim["JOINTS_0"])
        assert np.allclose(w.sum(1), 1.0, atol=1e-3), k
        assert int(j.max()) < len(names), k
