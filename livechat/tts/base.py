"""TTS 인터페이스. 새 엔진(Qwen3-TTS 음성복제 등)은 이 클래스를 상속해 추가."""


class TTS:
    def speak(self, text: str):
        """문장 하나를 재생 큐에 넣음 (바로 반환, 순서대로 재생)."""
        raise NotImplementedError

    def stop(self):
        """재생 중/대기 중인 음성 모두 취소 (끼어들기용)."""

    def close(self):
        pass


class NullTTS(TTS):
    def speak(self, text: str):
        pass
