"""터미널 대화 루프. 실행: python -m livechat.app  (LiveChatBot 폴더에서)"""
import json
import re
import sys
import time
from pathlib import Path

from .body import BodyState
from .character import Character, find_character
from .filters import cut_user_impersonation, for_tts, hangul_ratio, strip_name_prefix
from .llm import LLMError, LMStudioClient, prepare_messages
from .claude_llm import ClaudeClient
from .lorebook import Lorebook
from .memory import Memory
from .records import REMEMBER_RE, RecordStore
from .sentence import SentenceSplitter
from .tts import make_tts

ROOT = Path(__file__).resolve().parent.parent

# 모델이 대답 앞에 붙이는 감정 태그 → 표정 키
EMO_TAGS = {"웃음": "smile", "놀림": "tease", "삐짐": "pout", "놀람": "surprise", "유혹": "seductive", "기본": "idle",
            "smile": "smile", "tease": "tease", "pout": "pout", "surprise": "surprise", "seductive": "seductive",
            "idle": "idle", "neutral": "idle"}
TAG_RE = re.compile(r"^\s*[\[(【]([^\]\)】\n]{1,10})[\])】]\s*")

# LLM이 맨 앞 [감정] 태그를 생략하고 *행동*이나 대사로 바로 시작했을 때 문장 내용으로 즉시 추론 (TTS 톤 연동용)
_SENT_EMO_RULES = [
    ("seductive", r"속삭|나지막|농밀|숨결|입술|안아|키스|만져|유혹|가까이|밤새|안 보낼|참기 힘들|뜨겁|달아오|으응~|골골|음냐"),
    ("tease",     r"장난|놀리|히죽|피식|날강도|티 났|거짓말|귀엽네|어디 한번|시끄럽게|웃기네|발 빼|콩~\?|냐하"),
    ("pout",      r"삐짐|삐쳤|흥[,~ ]|투덜|반칙|간지러운|부끄|붉어|얼굴이 빨|한눈팔|짜증|미워|왜 이제|늦게|크르릉"),
    ("surprise",  r"놀라|깜짝|당황|어\?|뭐야[?!]|진짜[?!]|설마|심장 떨어|헉|히익|파르르"),
    ("smile",     r"웃는다|미소|웃으며|기분 좋|다정|고마워|반갑|좋아|기쁘|환하게|다행|하하|히히|ㅎㅎ|ㅋㅋ|후훗|살랑"),
]


def infer_sentence_emotion(text: str, fallback: str | None = None) -> str:
    for emo, pat in _SENT_EMO_RULES:
        if re.search(pat, text):
            return emo
    return fallback or "idle"


def load_config() -> dict:
    import os
    cfg_name = os.environ.get("LIVECHAT_CONFIG") or "config.json"
    p = Path(cfg_name)
    if not p.is_absolute():
        p = ROOT / p
    return json.loads(p.read_text(encoding="utf-8"))


class Bot:
    def __init__(self, cfg: dict, char_name: str | None = None):
        self.cfg = cfg
        self.set_backend(cfg.get("backend", "lmstudio"))
        self.tts_enabled = cfg["tts"].get("enabled", True)
        self.tts = None
        self.on_token = None  # 웹 화면용: 토큰이 나올 때마다 호출
        self.last_emotion = None  # 마지막 대답의 감정 태그 (없으면 None)
        self.last_stats = {}
        self.load_character(char_name or cfg["character"])

    def set_backend(self, name: str):
        """lmstudio(로컬) / claude(API). 대화·요약 모델 설정을 함께 바꿈."""
        if name == "claude":
            self.client = ClaudeClient()
            self.helper_cfg = self.cfg["claude"]["helper"]
        else:
            name = "lmstudio"
            self.client = LMStudioClient(self.cfg["endpoint"], api_key=self.cfg.get("api_key", ""))
            self.helper_cfg = self.cfg["helper"]
        self.backend = name

    @property
    def chat_cfg(self) -> dict:
        """대화 모델 설정. Claude는 캐릭터 모드별로 다른 모델 (작업=Sonnet, 대화=Haiku 등)."""
        if self.backend != "claude":
            return self.cfg["chat"]
        modes = self.cfg["claude"]["modes"]
        mode = getattr(getattr(self, "char", None), "mode", "roleplay")
        return modes.get(mode, modes["roleplay"])

    def load_character(self, name: str):
        user = self.cfg.get("user_name", "나")
        try:
            char_path = find_character(ROOT / "characters", name)
        except FileNotFoundError:
            # 설정의 캐릭터가 이 폴더에 없으면(개인 캐릭터가 빠진 새 클론 등) 있는 캐릭터로 대신 켬
            cands = sorted(p for p in (ROOT / "characters").glob("*.json")
                           if not p.stem.endswith("_visual") and not p.stem.startswith("_"))
            if not cands:
                raise
            pref = [c for c in cands if c.stem == "luna_fox"]
            char_path = (pref or cands)[0]
            print(f"[안내] 캐릭터 '{name}' 없음 → '{char_path.stem}' 로 대신 켭니다")
        self.char = Character(char_path, user)
        self.char.emotion_tags = self.cfg.get("speech", {}).get("emotion_tags", True)
        self.lore = Lorebook(ROOT / "lorebooks" / f"{self.char.lorebook}.json" if self.char.lorebook else None)
        m = self.cfg["memory"]
        self.memory = Memory(
            ROOT / "data" / f"{self.char.key}_memory.json",
            m["history_turns"], m["summarize_chunk_turns"], m.get("save", True),
        )
        rc = self.cfg.get("records", {})
        rec_root = Path(rc["dir"]) if rc.get("dir") else ROOT / "data" / "records"
        if not rec_root.is_absolute():
            rec_root = ROOT / rec_root
        self.records = RecordStore(rec_root / self.char.key, enabled=rc.get("enabled", m.get("save", True)))
        self.body = BodyState(self.char.key)
        if self.tts:
            self.tts.close()
        self.tts = make_tts(self.cfg["tts"]["engine"] if self.tts_enabled else "none", self.char.tts, self.cfg["tts"])

    # --- helper 모델: 기억 요약 ---
    def summarize(self, prev: str, text: str) -> str:
        prompt = (
            f"다음은 캐릭터 '{self.char.name}'와 사용자 '{self.char.user_name}'의 대화 일부다. "
            f"'{self.char.name}'은 캐릭터 이름이며 사용자 이름이 아니다. 기존 기억과 합쳐서 앞으로 대화에 필요한 사실"
            "(사용자에 대해 알게 된 것, 약속, 관계 변화, 중요한 사건)만 '- '로 시작하는 짧은 한국어 문장 5개 이내로 써라. "
            "대화에 없는 내용은 쓰지 말고, 제목·굵은 글씨·다른 말은 쓰지 마라.\n\n"
            f"[기존 기억]\n{prev or '(없음)'}\n\n[새 대화]\n{text}"
        )
        h = self.helper_cfg
        msgs = prepare_messages("너는 대화 기록을 짧게 요약하는 도우미다.",
                                [{"role": "user", "content": prompt}], h.get("merge_system", False))
        try:
            return self.client.complete(h, msgs)
        except LLMError:
            time.sleep(3)  # 모델 교체/로딩 중이면 잠깐 뒤 한 번 더
            return self.client.complete(h, msgs)

    def extract_complete(self, prompt: str) -> str:
        """레코드 기억용 사실 뽑기 (helper 모델)."""
        h = self.helper_cfg
        msgs = prepare_messages("너는 대화에서 오래 기억할 사실만 짧게 뽑는 도우미다.",
                                [{"role": "user", "content": prompt}], h.get("merge_system", False))
        return self.client.complete(h, msgs)

    def build_messages(self) -> list:
        summary, history = self.memory.snapshot()
        recent = self.memory.recent_user_text()
        lore = self.char.fill(self.lore.select(recent, self.cfg["lore_budget_chars"]))
        rc = self.cfg.get("records", {})
        records = self.records.select(recent, int(rc.get("budget_chars", 400)), int(rc.get("top_k", 5)))
        chat = self.chat_cfg
        system = self.char.build_system(lore=lore, summary=summary, records=records,
                                        include_examples=chat.get("include_examples", True))
        if not summary and (not history or history[0]["role"] != "assistant"):
            if self.char.first_mes:
                history = [{"role": "assistant", "content": self.char.fill(self.char.first_mes)}] + history
        return prepare_messages(system, history, chat.get("merge_system", True))

    def hear(self, speaker: str, text: str):
        """다른 펫의 말을 듣기만 함 (대화 맥락에만 넣고, 사용자 기록에는 안 남김)."""
        self.memory.add("user", f"{speaker}: {text}")

    def reply(self, user_text: str, record: bool = True) -> str:
        """record=False: 다른 펫과 주고받는 말. 사용자에 대한 장기기록·사실 뽑기에서 뺀다."""
        m = REMEMBER_RE.match(user_text) if record else None
        if m:  # '기억해: ...' 는 사용자 말 그대로 바로 기억
            self.records.add_fact(m.group(1).strip(), source="user")
        if record:
            self.records.append_turn("user", user_text)
        self.memory.add("user", user_text)
        for attempt in range(2):
            text = self._stream_once(speak=True)
            ok_lang = self.char.mode == "assistant" or hangul_ratio(text) >= self.cfg["min_hangul_ratio"]
            if attempt == 1 or (text and ok_lang):
                break
            print("\n[빈 답변 또는 한국어 비율 낮음 → 다시 생성]")
            if self.tts:
                self.tts.stop()
        self.memory.add("assistant", text)
        self.memory.save()
        self.memory.maybe_compress(self.summarize, self.char.name, self.char.user_name)
        if not record:
            return text
        self.records.append_turn("assistant", text)
        self.records.maybe_extract(int(self.cfg.get("records", {}).get("extract_every_turns", 4)),
                                   self.extract_complete, self.char.name, self.char.user_name)
        return text

    def _strip_tag(self, stream):
        """대답 맨 앞의 [감정] 태그를 떼어내 last_emotion에 저장하고, 나머지만 흘려보냄."""
        head, done = "", False
        for piece in stream:
            if done:
                yield piece
                continue
            head += piece
            m = TAG_RE.match(head)
            if m:
                self.last_emotion = EMO_TAGS.get(m.group(1).strip())
                done = True
                if head[m.end():]:
                    yield head[m.end():]
            elif len(head) > 14 or (head.strip() and head.lstrip()[0] not in "[(【"):
                done = True
                yield head
        if not done and head:
            yield head

    def _stream_once(self, speak: bool) -> str:
        msgs = self.build_messages()
        splitter = SentenceSplitter(first_comma=self.cfg.get("speech", {}).get("first_comma", False))
        full, sentences = "", 0
        t0 = time.perf_counter()
        first_sentence_t, n_pieces = None, 0
        print(f"{self.char.name}: ", end="", flush=True)

        def emit(sent: str) -> bool:
            nonlocal sentences, first_sentence_t
            if sentences == 0:
                sent = strip_name_prefix(sent, self.char.name)
                first_sentence_t = time.perf_counter() - t0
            sentences += 1
            sent_emo = infer_sentence_emotion(sent, self.last_emotion)
            if not self.last_emotion and sent_emo != "idle":
                self.last_emotion = sent_emo
            if speak and self.tts:
                if hasattr(self.tts, "current_emotion"):
                    self.tts.current_emotion = sent_emo
                allow_para = getattr(self.tts, "mode", "") == "cosyvoice"
                self.tts.speak(for_tts(sent, allow_paralinguistic=allow_para))
            return bool(self.char.max_reply_sentences) and sentences >= self.char.max_reply_sentences + 2

        stop = False
        self.last_emotion = None
        for piece in self._strip_tag(self.client.stream(self.chat_cfg, msgs)):
            n_pieces += 1
            full += piece
            cut, was_cut = cut_user_impersonation(full, self.char.user_name)
            if was_cut:
                full = cut
                break
            print(piece, end="", flush=True)
            if self.on_token:
                self.on_token(piece)
            for s in splitter.feed(piece):
                if emit(s):
                    stop = True
                    break
            if stop:
                break
        if not stop:
            for s in splitter.flush():
                emit(s)
        print()
        dt = time.perf_counter() - t0
        self.last_stats = {
            "첫 문장까지(초)": round(first_sentence_t or dt, 2),
            "전체(초)": round(dt, 2),
            "토큰 조각/초": round(n_pieces / dt, 1) if dt else 0,
        }
        return strip_name_prefix(full.strip(), self.char.name)

    def close(self):
        self.memory.save()
        if self.tts:
            self.tts.close()


HELP = "명령: /quit 종료  /reset 기억 초기화  /tts 음성 켜기·끄기  /char 이름  /backend claude|lmstudio  /stats 속도"


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    cfg = load_config()
    bot = Bot(cfg, sys.argv[1] if len(sys.argv) > 1 else None)
    print(f"=== LiveChatBot · {bot.char.name} · {bot.backend}: {bot.chat_cfg['model']} ===")
    print(HELP)
    _, hist = bot.memory.snapshot()
    if not hist and bot.char.first_mes:
        greet = bot.char.fill(bot.char.first_mes)
        print(f"{bot.char.name}: {greet}")
        if bot.tts:
            bot.tts.speak(for_tts(greet))
    try:
        while True:
            try:
                line = input(f"\n{bot.char.user_name}: ").strip()
            except EOFError:
                break
            if not line:
                continue
            if line == "/quit":
                break
            if line == "/reset":
                bot.memory.reset()
                print("[기억 초기화]")
                continue
            if line == "/tts":
                bot.tts_enabled = not bot.tts_enabled
                bot.load_character(bot.char.key)
                print(f"[TTS {'켜짐' if bot.tts_enabled else '꺼짐'}]")
                continue
            if line.startswith("/char "):
                try:
                    bot.load_character(line[6:].strip())
                    print(f"[캐릭터 변경: {bot.char.name} · {bot.chat_cfg['model']}]")
                except FileNotFoundError as e:
                    print(f"[{e}]")
                continue
            if line == "/stats":
                print(bot.last_stats)
                usage = getattr(bot.client, "last_usage", None)
                if usage:
                    print(f"[토큰] 입력 {usage.input_tokens} · 캐시읽기 {getattr(usage, 'cache_read_input_tokens', 0)} · 출력 {usage.output_tokens}")
                continue
            if line.startswith("/backend "):
                try:
                    bot.set_backend(line[9:].strip())
                    print(f"[대화 모델: {bot.backend} · {bot.chat_cfg['model']}]")
                except LLMError as e:
                    print(f"[{e}]")
                continue
            if bot.tts:
                bot.tts.stop()  # 말하는 중 새 입력 → 끊고 새 대답
            try:
                bot.reply(line)
            except LLMError as e:
                print(f"\n[오류] {e}")
    finally:
        bot.close()


if __name__ == "__main__":
    main()
