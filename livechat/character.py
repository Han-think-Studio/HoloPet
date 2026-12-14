"""캐릭터 카드(Character Card V2 호환) 로드와 시스템 프롬프트 조립."""
import json
import re
from pathlib import Path


class Character:
    def __init__(self, path: Path, user_name: str):
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        d = raw.get("data", raw)
        self.key = Path(path).stem
        self.user_name = user_name
        self.name = d.get("name", self.key)
        self.description = d.get("description", "")
        self.personality = d.get("personality", "")
        self.scenario = d.get("scenario", "")
        self.first_mes = d.get("first_mes", "")
        self.mes_example = d.get("mes_example", "")
        self.system_prompt = d.get("system_prompt", "")
        ext = d.get("extensions", {}).get("livechat", {})
        self.lorebook = ext.get("lorebook")
        self.tts = ext.get("tts", {})
        self.max_reply_sentences = ext.get("max_reply_sentences", 4)
        # 사용자를 부르는 호칭. 예: "{{user}} 씨", "손님", "오빠". 비우면 이름 그대로.
        self.mode = ext.get("mode", "roleplay")  # roleplay(캐릭터 대화) / assistant(작업 지시용 비서)
        self.call_user = ext.get("call_user", "")
        # 이미지 (나중에 웹 UI/ComfyUI용)
        self.avatar = ext.get("avatar", "")
        self.image_prompt = ext.get("image_prompt", "")
        # 그림 폴더(images/<키>)가 아직 없으면 다른 캐릭터 그림을 빌려 쓴다 (새 캐릭터 시작용)
        self.images_from = ext.get("images_from", "")

    def fill(self, text: str) -> str:
        return (text or "").replace("{{char}}", self.name).replace("{{user}}", self.user_name)

    def call(self) -> str:
        return self.fill(self.call_user) if self.call_user else self.user_name

    def examples(self) -> str:
        """<START> 블록들을 읽기 좋은 예시 대화로."""
        blocks = [b.strip() for b in re.split(r"<START>", self.mes_example or "") if b.strip()]
        return "\n\n".join(self.fill(b) for b in blocks)

    def build_system(self, lore: str = "", summary: str = "", include_examples: bool = True, records: str = "") -> str:
        if self.mode == "assistant":
            return self._build_assistant(lore, summary, records)
        parts = [
            f"너는 지금부터 '{self.name}'(이)라는 캐릭터로서 {self.user_name}와 실시간 음성 대화를 한다.",
            "규칙:",
            f"- 항상 {self.name}의 말투와 성격을 유지한다. AI라고 밝히지 않는다.",
            "- 반드시 한국어로만 말한다.",
            f"- 대답은 짧게, {self.max_reply_sentences}문장 이내. 소리 내어 읽힐 말이므로 목록·마크다운·이모지를 쓰지 않는다.",
            "- 글로 읽는 문어체가 아니라 실제 사람이 옆에서 숨 쉬며 말하는 생생한 구어체로 말한다: 감정에 따라 자연스러운 추임새·호흡(예: '음...', '어,', '하아...', '푸핫,', '아, 뭐야...', '후훗,')과 쉼표(,), 말줄임표(...), 물음표(?)/느낌표(!) 억양을 적극 활용한다.",
            f"- {self.user_name}의 대사나 행동을 대신 쓰지 않는다. {self.name}의 말만 한다.",
        ]
        if self.call_user:
            parts.append(f"- 상대({self.user_name})를 부를 때는 '{self.call()}'라고 부른다.")
        if getattr(self, "emotion_tags", False):
            parts.append(
                "- 대답 맨 앞(별표 행동 묘사보다도 먼저!)에 지금 감정을 [웃음] [놀림] [삐짐] [놀람] [유혹] [기본] 중 하나로 반드시 한 번 붙인다. "
                "예: [놀림] *살짝 웃으며* 그 말 진심이야?"
            )
        if self.system_prompt:
            parts.append(self.fill(self.system_prompt))
        if self.description:
            parts.append(f"\n[{self.name} 소개]\n{self.fill(self.description)}")
        if self.personality:
            parts.append(f"\n[성격]\n{self.fill(self.personality)}")
        if self.scenario:
            parts.append(f"\n[상황]\n{self.fill(self.scenario)}")
        if lore:
            parts.append(f"\n[참고 지식 - 필요할 때만 자연스럽게 활용]\n{lore}")
        if records:
            parts.append(f"\n[{self.user_name}에 대해 오래 기억하는 것 - 지금 대화와 관련 있을 때만 자연스럽게]\n{records}")
        if summary:
            parts.append(f"\n[지금까지의 대화 기억]\n{summary}")
        ex = self.examples() if include_examples else ""
        if ex:
            parts.append(
                "\n[말투 예시 - 말투와 분위기만 참고한다. 아래 문장을 그대로 다시 쓰지 말고, "
                "지금 대화에 맞는 새 문장으로 말한다]\n" + ex)
        return "\n".join(parts)


    def _build_assistant(self, lore: str, summary: str, records: str = "") -> str:
        parts = [
            f"너는 '{self.name}', {self.user_name}의 개인 비서다.",
            "- 기본은 한국어로 답한다. 코드·명령어·고유명사는 원문 그대로 쓴다.",
            "- 요청을 정확히 수행하고, 모르는 것은 추측하지 말고 모른다고 말한다.",
            "- 여러 단계 요청은 순서대로 처리하고, 결과를 짧게 정리한다.",
        ]
        if self.call_user:
            parts.append(f"- {self.user_name}를 '{self.call()}'라고 부른다.")
        for title, body in (("", self.system_prompt), ("소개", self.description),
                            ("성격·스타일", self.personality), ("상황", self.scenario)):
            if body:
                parts.append((f"\n[{title}]\n" if title else "") + self.fill(body))
        if lore:
            parts.append(f"\n[참고 자료]\n{lore}")
        if records:
            parts.append(f"\n[오래 기억하는 것]\n{records}")
        if summary:
            parts.append(f"\n[지금까지의 대화 기억]\n{summary}")
        return "\n".join(parts)


def find_character(characters_dir: Path, name: str) -> Path:
    p = characters_dir / f"{name}.json"
    if p.exists():
        return p
    for f in characters_dir.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if d.get("data", d).get("name") == name:
                return f
        except (OSError, json.JSONDecodeError):
            continue
    raise FileNotFoundError(f"캐릭터를 찾을 수 없음: {name}")
