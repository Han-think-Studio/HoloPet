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
