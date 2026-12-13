"""작은 모델용 품질 장치와 TTS용 텍스트 정리."""
import re

_HANGUL = re.compile(r"[가-힣]")
_LETTER = re.compile(r"[A-Za-z가-힣一-鿿぀-ヿ]")
_ACTION = re.compile(r"\*\*[^*]+\*\*|\*[^*]+\*|\([^)]*\)|（[^）]*）")
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF‍️]"
)
_MD = re.compile(r"[#>`_]")
_COSY_PARALING = re.compile(r"\[(?:breath|quick_breath|laughter|sigh|cough|mn|lipsmack|hissing)\]|</?(?:laughter|strong)>", re.IGNORECASE)


def hangul_ratio(text: str) -> float:
    letters = _LETTER.findall(text)
    if not letters:
        return 1.0
    return len(_HANGUL.findall(text)) / len(letters)


def for_tts(sentence: str, allow_paralinguistic: bool = False) -> str:
    """행동 묘사(*웃는다*, (웃음)), 이모지, 마크다운 기호 제거.
    allow_paralinguistic=False(QwenTTS/SoVITS 기본)면 [breath] 등 특수 토큰을 깔끔히 제거하고,
    True(CosyVoice 2)면 네이티브 숨소리·웃음 토큰은 살려둠.
    """
    s = _ACTION.sub(" ", sentence)
    s = _EMOJI.sub("", s)
    if not allow_paralinguistic:
        s = _COSY_PARALING.sub(" ", s)
        s = re.sub(r"[\[\]]", "", s)
    s = _MD.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s if _LETTER.search(s) or re.search(r"\d", s) else ""


def cut_user_impersonation(text: str, user_name: str):
    """모델이 '나:' 같이 사용자 대사를 쓰기 시작하면 그 앞에서 자름. (잘린텍스트, 잘렸는지)"""
    for marker in (f"\n{user_name}:", f"\n{user_name} :", "\nUser:", "\n사용자:"):
        i = text.find(marker)
        if i != -1:
            return text[:i], True
    return text, False


def strip_name_prefix(text: str, char_name: str) -> str:
    """'히카루: 안녕' → '안녕'"""
    return re.sub(rf"^\s*{re.escape(char_name)}\s*[:：]\s*", "", text)
