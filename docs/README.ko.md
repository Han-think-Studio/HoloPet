# 🐾 HoloPet v0.1 (Alpha) — 로컬 오프라인 AI 투명 데스크톱 홀로 펫

> **첫 공개 배포판(영어, 윈도우)**: `Get-Models.bat` → `Start-HoloPet.bat`. 배포·후원 계획은 [PLAN_release.ko.md](PLAN_release.ko.md), 스킨 팩 형식은 [SKIN_PACK.md](SKIN_PACK.md), 배포 zip 만들기는 저장소 맨 위 `build_release.ps1`.

> **LM Studio 설치 없이**, 내 PC 바탕화면 위에서 배경 0% 투명 캐릭터가 직접 말하고, 표정이 바뀌고, 산책하는 **경량 오픈소스 개인 AI 홀로 펫 초안판(v0.1 Alpha)**입니다.

---

## 1. 기본 배포 캐릭터 4종 라인업

| ID | 이름 | 종족 · 성별 | 스타일 · 성격 | 목소리 톤 | 실행 파일 |
|---|---|---|---|---|---|
| `luna_fox` | **루나 (Luna)** | 🦊 여우 · ♀ | **일본 케모노풍** — 밝고 장난기 많은 꼬리 여우, 호기심 많고 친근함 | 경쾌한 장난기 허스키 | `홀로펫_일렉트론.bat luna_fox` |
| `lycaon_wolf` | **라이칸 (Lycaon)** | 🐺 늑대 · ♂ | **서양 주토피아풍** — 쿨하고 듬직한 은발 늑대, 좋아하는 상대에게 솔직한 꼬리 | 묵직한 중저음 베이스 | `홀로펫_일렉트론.bat lycaon_wolf` |
| `chloe_cat` | **클로이 (Chloe)** | 🐱 고양이 · ♀ | **서양 도시 스타일** — 새침하고 도도하지만 손길이 닿으면 골골대는 순백 캣 | 새침·애교 고양이 톤 | `홀로펫_일렉트론.bat chloe_cat` |
| `baekho_tiger` | **백호 (Baekho)** | 🐯 백호 · ♂ | **고밀도 리얼 퍼리풍** — 듬직하고 따뜻한 대형 고양이 반전 매력의 백호 | 묵직하고 따뜻한 저음 | `홀로펫_일렉트론.bat baekho_tiger` |

- **포함 에셋 (캐릭터당 ~10 MB)**: 배경 0% 투명 2D 전신, 핵심 표정·립싱크·눈깜빡임 5종, 고유 목소리 샘플(`.wav`), 초경량 3D 모델(`model_pet.glb`, 118 KB)
- **GitHub 저장소 총 용량**: 코드 + 캐릭터 4종 에셋 전부 합쳐 **약 50 MB 이내** (대용량 AI 모델은 설치 시 자동 다운로드)

---

## 2. 권장 언어 모델 & 음성 모델 (안전·안정성 기준)

- **기본 공식 권장 LLM**: **Google 공식 `Gemma-4` (`Gemma-4-E2B-it` Q4, ~3.2 GB)**
  - 공개 배포 시 예기치 않은 위험 발언을 방지하고, 한국어·영어 자연스러움과 속도의 균형이 가장 안정적입니다.
  - 저사양/8GB RAM 노트북 환경에서는 **`Gemma-3-1B-it`** (~0.8 GB)으로 경량 실행 가능합니다.
- **선택 추천 모델 (사용자 직접 교체)**:
  - 롤플레이에 특화된 커뮤니티 튜닝 GGUF 모델을 원하시는 경우, `models/llm/` 폴더에 직접 넣고 `config_pet_lite.json`의 `model_path`만 바꾸면 바로 전환됩니다.
- **내장 오프라인 음성(TTS)**: **`Qwen3-TTS 0.6B`** (~1.2 GB, 캐릭터별 고유 목소리 실시간 합성)
- **전체 디스크 필요 용량**: 공식 모델 포함 총 **약 4.5 GB** (일반 PC·노트북에서도 충분히 구동 가능한 경량 구성)

---

## 3. 빠른 시작 (설치 → 점검 → 실행)

HoloPet 폴더에서 PowerShell을 열고 아래를 붙여넣으세요.

```powershell
powershell -ExecutionPolicy Bypass -File .\install_holopet.ps1
```

- 파이썬 가상환경(`.venv`)과 패키지, Electron, llama.cpp(Vulkan) 서버를 자동으로 붙이고 마지막에 동작 점검까지 합니다.
- GGUF 모델이 하나도 없으면 `-StarterModel` 옵션으로 작은 시작용 모델을 받을 수 있어요. 이미 쓰는 GGUF는 `models\llm\` 에 넣으면 됩니다. 설정의 파일이 없으면 이 폴더의 첫 GGUF로 대신 켭니다.
- 음성 서버(Qwen3-TTS)가 없으면 윈도우 기본 한국어 음성으로 대신 읽어요.

점검만 다시 하려면:

```powershell
powershell -ExecutionPolicy Bypass -File .\check_holopet.ps1          # 가짜 모델로 흐름 점검
powershell -ExecutionPolicy Bypass -File .\check_holopet.ps1 -Real    # 실제 모델로 대화까지 점검
```

실행: `홀로펫_일렉트론.bat luna_fox` (또는 `lycaon_wolf` / `chloe_cat` / `baekho_tiger`)
- 하단 버튼: `🎤` 음성 말하기 · `✨` 홀로그램 발광 · `🚶` 작업표시줄 자율 산책 · `🧊` 2D/3D 전환 · `🖥️` 전체 채팅창 · `✕` 서버 포함 완전 종료
- 캐릭터별 세계관 지식은 `lorebooks/<id>.json` 에 있어요. 대화에 키워드가 나오면 해당 내용만 끼워 넣습니다.

---

## 3-1. 새 펫 캐릭터 추가 (코드 수정 없음)
```powershell
.\.venv\Scripts\python.exe tools\new_character.py mint_rabbit --name 민트 --species 토끼 --look-from chloe_cat --voice-from chloe_cat
.\.venv\Scripts\python.exe tools\check_character.py mint_rabbit
.\홀로펫_캐릭터.bat mint_rabbit
```
- 카드·로어북·목소리 설정을 만들고, 그림은 `--look-from` 캐릭터 것을 빌려 씁니다. `images/mint_rabbit/` 폴더를 만들면 자동으로 자기 그림을 씁니다.
- `check_character.py` 는 빠진 파일과 "없으면 무엇으로 대신하는지"를 알려 줍니다. 끝 줄이 `CHAR OK` 면 켤 수 있습니다.

## 3-2. 몸 상태 신호 (꼬리·귀·호흡)
- 답할 때마다 감정 태그와 *행동 지문*으로 `tail_wag_speed`, `ear_perk`, `breathing_rate_bpm` 값을 계산해 화면에 보냅니다 (`livechat/body.py`).
- 작은 모델이 숫자를 직접 만들지 않으므로 형식이 깨지지 않고, 값은 이전 값과 섞여 부드럽게 바뀝니다.

## 3-3. 오래 기억하기 (레코드 방식)
- `기억해: …` 로 말하면 바로 저장되고, 4턴마다 대화에서 사실을 뽑아 `data/records/<캐릭터>/` 에 쌓습니다 (형식 검사·재시도 포함).
- 화면의 🧠 기억 버튼으로 저장된 내용을 볼 수 있습니다. `data/` 는 git에 올라가지 않습니다.

## 3-4. 두 펫 대화 (짝꿍)
- 화면 위쪽 `짝꿍 없음` 상자에서 다른 캐릭터를 고르고, `1번/2번/3번` 으로 주고받는 횟수를 정한 뒤 말을 걸면 두 펫이 번갈아 대답합니다.
- 언어 모델은 하나만 쓰고 차례대로 부르므로 메모리를 더 먹지 않습니다. 대신 횟수만큼 시간이 걸립니다.
- 짝꿍은 아직 글자와 브라우저 음성(조금 높은 목소리)만 나오고, 화면에 그려지는 건 메인 펫 하나입니다.
- 펫끼리 나눈 말은 사용자에 대한 장기기록에 섞이지 않습니다.

## 3-5. 3D 펫 (뼈대 자동 붙이기)
- 저장소의 3D 모델(`images/<캐릭터>/model.glb`)에는 원래 뼈대가 없어서 몸 전체만 기울었습니다. `tools/autorig_glb.py` 가 몸 모양을 읽어 골반·허리·가슴·목·머리·양 귀·꼬리 4마디·팔(보이는 쪽만)에 뼈대와 피부 가중치를 붙여 `model_pet_rigged.glb`, `model_rigged.glb`, `rig.json`, `rig_preview.png` 를 만듭니다. 4종은 이미 만들어 두었습니다.
- 화면의 🧊 3D 버튼을 누르면 `web/js/pet3d_rig.js` 가 몸 상태 값으로 뼈를 움직입니다. 꼬리는 `tail_wag_speed` 만큼 흔들고, 귀는 `ear_perk` 가 낮으면 눕고, 가슴은 `breathing_rate_bpm` 속도로 숨쉽니다. 감정·행동 지문·마우스 시선도 그대로 반영됩니다.
- 새 3D 모델을 넣었다면 뼈대를 다시 붙입니다 (scipy 필요):
```powershell
.\.venv\Scripts\python.exe -m pip install scipy
.\.venv\Scripts\python.exe tools\autorig_glb.py --all --preview
```
- `img2glb_intel.py` 로 만든 모델은 얼굴이 -z 쪽을 봅니다(기본값). 다른 도구로 만든 모델이 뒤돌아 보이면 `--facing +z` 로 다시 붙이세요.
- 한계: 손을 허리에 붙인 팔은 몸통과 이어져 있어 뼈대를 붙이지 않습니다(호랑이·고양이는 한 팔, 여우는 머리카락에 가려 팔 없음). 손가락·입 모양은 없습니다.

## 3-6. 웹판 (영어, 초대 링크 전용, 가입 없음)
북미용 비공개 미리보기입니다. 지금은 **돈 0원**으로 돌아가도록 만들었고, 나중에 `.env` 세 줄만 바꾸면 유료 API로 넘어갑니다.

```powershell
.\run_web.ps1                                   # 1) 웹판 켜기 (처음엔 테스트 모드)
.\.venv\Scripts\python.exe tools\invite.py create "Alex" --cap 30   # 2) 새 창에서 초대 링크 만들기
.\tunnel_web.ps1                                # 3) (선택) 다른 사람에게 열기: 무료 임시 주소
```
- **언어 모델**: `.env` 의 `HOLOPET_LLM_BASE_URL` 하나로 바꿉니다. `mock`(가짜 답) → 내 PC의 llama-server(`http://127.0.0.1:1234/v1`) → 무료 등급 API(Groq, Gemini) → 유료 API. 예시는 `.env.web.example`.
- **비용 안전장치**: 초대 링크마다 하루 횟수(`--cap`), 전체 하루 상한(`HOLOPET_GLOBAL_DAILY_CAP`), 답 길이 상한. 모델 호출이 실패하면 횟수를 돌려줍니다. "remember: …" 명령과 위기 안내는 모델을 안 불러서 횟수를 안 씁니다.
- **신원**: 가입 없음. 초대 링크를 열면 쿠키 2개(초대 코드, 무작위 기기 ID)만 생기고, 대화·기억은 `data/web/devices/<초대>/<기기>/` 에 따로 쌓입니다. 앱의 *Memory & data* 에서 사용자가 직접 전부 지울 수 있습니다.
- **미국 규칙 최소 대응**: 13세 미만 차단(나이 질문), 화면 상단 "AI character" 표시와 3시간마다 AI 안내, 자해·자살 신호가 보이면 모델 대신 988 안내, 개인정보 안내 페이지 `/privacy`, 검색엔진 차단. 법률 검토를 대신하지는 않습니다.
- **캐릭터**: `webapp/characters_en/` 의 영어 카드 4종 (우정형 동료, 연애·성인 내용 없음). 3D는 3-5의 뼈대 모델을 WebGL로 그립니다.
- **터널 주의**: Cloudflare 빠른 터널은 테스트용입니다(주소가 매번 바뀌고, 이 창을 닫으면 끊김). 그래서 웹판은 스트리밍 없이 답을 한 번에 보냅니다.
- 초대 링크 관리: `tools\invite.py list` (오늘 사용량), `tools\invite.py revoke <id>` (끊기).

## 4. v0.2 이후 발전 과제 (고민 노트)

> v0.1은 **로컬 오프라인 홀로 펫 구조 검증 및 4종 초안 배포**에 초점을 두었습니다. 아래 항목들은 다음 단계에서 점진적으로 고도화할 예정입니다.

1. **풀 바디 행동 모션 고도화**:
   - `Mixamo` / `AccuRIG` 리깅 기반의 자연스러운 걷기·앉기·인사 3D 스켈레톤 모션(`images/<id>/motions/*.glb`)
   - `H3` 3초 투명 2D 모션 루프(`images/<id>/motions_2d/*.webm`)를 통한 2D 일러스트 의상·꼬리 물리 연출
2. **캐릭터 4종 클린 배포용 의상 리터치**:
   - 전연령·SNS 공유 친화적인 깔끔한 캐주얼/유니폼 시그니처 의상 옵션 추가
3. **고해상도 3D PBR 텍스처 & 네이티브 WebGL**:
   - `Hunyuan3D-2` 고해상도 PBR `.glb` + Electron 네이티브 WebGL 홀로그램 셰이더
4. **멀티 펫 상호 대화 (듀오 티키타카)**:
   - 단일 로컬 LLM/TTS 서버를 공유해 2마리 캐릭터가 바탕화면 양쪽에서 서로 대화하는 기능
5. **Phase 2 확장 — 사이버펑크 수리점 인디게임**:
   - 고정 배경·맵 이동, 고장 기기 수리 미니게임, 호감도 분기 서사·메모리, 해금 이벤트 & 갤러리 다시보기
