# smalltalk: 영어 잡담 유창성 기록 도구

AI와 나눈 영어 잡담 녹음을 전사하고, 막힌 곳 후보를 표시하고, 유창성 지표를 세션마다 저장합니다.
설계 근거는 프로젝트 보고서 「성인 영어 잡담 유창성: 근거 기반 학습 루틴과 프로그램 설계 방향」 5장(지표)과 6장(설계)입니다.

지금은 **MVP 1~2단계**(녹음 분석, 막힌 문장 교정과 덩어리 카드)와 **3단계 중 복습 일정과 기록**입니다. 응답 지연 측정과 도구 안 음성 복습, 재사용 감지, 지표 추세 보고서는 다음 단계에서 붙입니다. 복습 일정의 근거와 규칙은 [docs/daily-schedule-design.md](docs/daily-schedule-design.md)에 있습니다.

## 설치 (Windows, Python 3.11 이상)

```powershell
git clone https://github.com/dlwjdgh95-byte/english
cd english
py -m venv .venv
.venv\Scripts\activate
pip install -e ".[whisper]"
```

처음 전사할 때 Whisper `small` 모델(약 0.5GB)을 내려받습니다. 전사는 모두 내 PC에서 하고, 유료 API는 쓰지 않습니다.

## 녹음 방법

지표는 **내 목소리만** 계산해야 합니다. 두 가지 방식을 지원합니다.

| 방식 | 녹음 방법 | 명령 |
|---|---|---|
| 내 목소리만 (기본) | 이어폰을 끼고 AI와 대화하면서 휴대폰 음성 메모 등으로 녹음. AI 목소리가 마이크에 들어가지 않게 합니다. | `--speaker-mode learner_only` |
| 좌우 채널 분리 | 한쪽 채널은 내 마이크, 다른 쪽은 AI 소리로 녹음 | `--speaker-mode stereo --learner-channel left` |

내 목소리만 녹음하면 3초 이상 침묵은 AI가 말하는 차례로 봅니다. 측정용 독백(`--kind measurement`)은 상대가 없으므로 긴 침묵도 그대로 휴지로 셉니다. 두 목소리가 한 트랙에 섞인 녹음은 아직 지원하지 않습니다.

비교는 **같은 조건끼리**만 하세요. 같은 기기, 같은 모델, 측정용이면 같은 질문 유형의 2분 독백(`--kind measurement`).

## 사용법

```powershell
smalltalk scan                                      # 녹음 폴더의 새 녹음을 모두 분석 (Windows 녹음기 폴더 `문서\소리 녹음`(영어 Windows는 `Sound recordings`)이 기본)
smalltalk scan --kind measurement                   # 주간 측정용 독백
smalltalk ingest 대화.m4a --partner ChatGPT        # 파일 하나만 전사, 분석, 저장
smalltalk report 3                                  # 세션 3 보고서
smalltalk report 3 --pauses                         # 휴지 하나하나와 절 중간 여부
smalltalk report 3 --json                           # 전체 데이터
smalltalk sessions                                  # 세션 목록과 주 지표 추세
smalltalk analyze --all                             # 설정을 바꾼 뒤 저장된 전사로 다시 분석
smalltalk config                                    # 현재 설정과 데이터 위치
```

보고서의 막힌 문장은 점수 순으로 나오며, 문장 안에 이렇게 표시됩니다.

```
00:41.2  점수 1.63  (긴 휴지, 반복, 도움 요청)
  it's it's{rep} um I went to the [1.4s] park, how do you say{help} 산책{ko}
```

`[1.4s]` 절 중간 긴 휴지, `{rep}` 반복, `{fix}` 자기수정 후보, `{ko}` 한국어 전환, `{help}` 도움 요청.

데이터는 `%USERPROFILE%\.smalltalk\smalltalk.db`(SQLite)에 쌓입니다. `SMALLTALK_HOME` 환경 변수로 위치를 바꿀 수 있습니다.

## 2단계: 막힌 문장 → 교정 → 덩어리 카드

교정문, 덩어리, 단서는 대화 속 Claude가 만들고, 도구는 저장과 검증만 합니다(유료 API 없음). 사람이 확인하는 곳은 두 군데입니다: **막힌 문장 고르기**와 **카드 승인**.

```powershell
smalltalk status                              # 오늘 할 일: 고르지 않은 세션, 진행 중 문장, 카드 초안, 오늘 복습 수
smalltalk stuck list                          # 최근 잡담의 막힘 후보 (번호 [12] 로 표시)
smalltalk stuck select --session 7 12 31 4    # 사람 확인 1: 3~5개 고르기 (하루 5개까지)
smalltalk stuck show                          # 고른 문장 작업 목록
smalltalk apply 교정.json                     # Claude 가 만든 교정·덩어리·단서 저장 (--clipboard 가능)
smalltalk card list                           # 카드 초안
smalltalk card approve 21 22                  # 사람 확인 2: 승인 (하루 3장까지, 첫 복습은 다음 날)
smalltalk chunks export                       # 최근 승인한 덩어리를 잡담 상대 기억용 블록으로 출력
```

- **prompt 먼저**: 다시 말하기 기록(`retry.text` 또는 `retry.gave_up`)이 없는 문장에는 교정문을 저장할 수 없습니다.
- 덩어리 슬롯은 `___` 로 씁니다(`I've been meaning to ___`, `I ended up ___ing`). 예문이 덩어리 형태와 맞아야 하고, 단서는 한국어 상황으로 쓰며 덩어리 단어가 들어가면 안 됩니다.
- `apply` 는 문서 전체를 한 번에 저장하고, 오류가 하나라도 있으면 아무것도 저장하지 않습니다. 같은 문서를 다시 넣어도 결과가 같습니다.
- 한글이 든 값은 명령 인자가 아니라 JSON 파일이나 클립보드로 넣습니다(PowerShell 에서 한글이 깨지는 문제 방지).

`apply` 문서 예:

```json
{"version": 1, "items": [{
  "item": 14,
  "intended_meaning_ko": "어제 공원에 산책하러 갔다",
  "retry": {"text": "I went to the park for walking"},
  "corrected_text": "I went for a walk in the park yesterday.",
  "chunks": [{"text": "went for a walk", "kind": "other",
              "example": "I went for a walk in the park yesterday.",
              "cue_ko": "어제 공원에서 산책했다고 말할 때"}]}]}
```

녹음이 없는 대화의 문장은 `"new": {"source": "chat", "original_text": "..."}` 로 넣습니다.

## 3단계: 매일 복습 일정과 기록

덩어리 카드마다 다음 복습일과 마지노선을 계산하고, 매일 세션을 시작할 때 오늘 복습할 카드와 지난 주기에서 얼마나 벗어났는지를 알려 줍니다. 복습 진행(음성)은 프로젝트 채팅의 코디네이터가 하고, 도구는 계산과 기록을 맡습니다. 코디네이터는 `plan export` 블록을 프로젝트 기억에 두고 읽습니다.

```powershell
smalltalk today                       # 오늘의 브리핑: 연속성, 복습 대상(정시·허용 지연·이탈), 오늘 할 8장, 새 카드 수, 마지노선
smalltalk review apply 결과.json      # 복습 결과 저장 (--clipboard, --dry-run 가능). 며칠 치를 한 번에 넣어도 됨
smalltalk review log --card 21        # 복습 이력
smalltalk review recompute            # [review] 설정을 바꾼 뒤 모든 카드 일정 다시 계산
smalltalk plan export                 # 프로젝트 기억용 계획 블록 (4KB 이내, --out 파일로 저장 가능)
smalltalk week                        # 주간 점검 (일요일): 준수율, 단계별 통과율, 다음 주 부하, 문제 카드, 간격 조정 제안
```

`today`, `plan export`, `week` 는 `--date 2026-12-20` 으로 기준 날짜를 바꿀 수 있고, `today`, `week`, `review log` 는 `--json` 을 지원합니다.

**복습 규칙** (수치는 설계 판단이며 `[review]` 설정으로 바꿀 수 있습니다)

| 단계 | 간격 | 허용 지연 |
|---|---|---|
| 1 | 1일 | +1일 |
| 2 | 3일 | +2일 |
| 3 | 7일 | +3일 |
| 4 | 14일 | +7일 |
| 5 | 30일 | +15일 |
| 졸업 | 정기 복습 없음, 주간 점검에서 1장씩 확인 | - |

- 승인한 날이 0단계(그 자리에서 3번 말하기)이고, 첫 복습은 다음 날(1단계)입니다.
- 예정일 = 마지막 복습일 + 간격, **마지노선** = 예정일 + 허용 지연. 예정일에 하면 정시, 마지노선까지는 허용 지연, 넘기면 **이탈**입니다. 하루를 빠져도 이탈은 없습니다.
- **통과**: 한 칸 올라갑니다. 실제 경과일이 다음 단계 간격 이상이면 두 칸 (3일 간격 카드를 8일 만에 통과하면 다음은 14일). 30일 단계를 통과하면 졸업.
- **힌트**: 같은 간격을 한 번 더. **실패**: 1일 간격으로 되돌아가고 누적 실패 +1. 누적 실패 3회면 문제 카드.
- **이른 복습**: 경과일이 간격의 절반 미만이면 기록만 하고 일정은 그대로입니다(실패는 언제나 반영). 잡담 중 스스로 쓴 덩어리(`"source": "conversation"`)는 통과 1회로 기록하고 같은 규칙을 따릅니다.
- **졸업 점검**(`"source": "spot_check"`, 졸업 카드만): 통과는 졸업 유지, 실패는 14일 단계로, 힌트는 변화 없음.
- 한 세션은 **최대 8장**. 더 밀리면 상대 지연(지연일 ÷ 간격)이 큰 순으로 8장만 하고 나머지는 다음 세션으로 미룹니다. 이런 날은 **새 카드 승인을 막습니다**(새 카드 0장).
- 새 카드 상한은 **하루 3장**입니다(전에는 5장). 카드 한 장이 졸업까지 5번 복습되므로 하루 평균 1.6장이 8장 한도에 맞는 속도입니다.

`review apply` 문서 예:

```json
{"version": 1,
 "reviews": [
   {"card": 21, "date": "2026-12-14", "result": "pass"},
   {"card": 22, "date": "2026-12-14", "result": "hint", "note": "첫 단어 힌트"},
   {"card": 23, "date": "2026-12-14", "source": "conversation"}],
 "days": [{"date": "2026-12-14", "kind": "review_only", "review_minutes": 3}]}
```

- `result` 는 `pass`·`hint`·`fail`, `source` 는 `review`(기본)·`conversation`(언제나 pass)·`spot_check`. `date` 를 빼면 오늘입니다.
- 복습이 있는 날은 세션 한 날로 자동 기록됩니다(`full`). 2분 세션이면 `days` 에 `"kind": "review_only"` 를 넣습니다.
- 문서 전체를 검사한 뒤 한 번에 저장하고, 오류가 하나라도 있으면 아무것도 저장하지 않습니다. 같은 문서를 다시 넣으면 변화가 없고, 같은 카드·날짜·출처에 다른 결과를 넣으면 고칩니다.
- 카드 일정은 기록을 날짜순으로 처음부터 다시 계산한 값입니다. 며칠 치를 늦게 넣거나 순서를 바꿔 넣어도 같은 결과가 됩니다.
- 주간 점검의 간격 조정은 **제안만** 합니다. 정시 복습 10건 이상에서 통과율이 70% 미만이면 줄이기, 20건 이상에서 95% 초과면 늘리기를 제안하고, 설정은 직접 바꿉니다.

## 지표 (보고서 5장)

| 지표 | 정의 | 구분 |
|---|---|---|
| 발화 속도 | 분당 음절 수, 휴지 포함. 채움말·반복의 앞부분·고치기 전 말·한국어는 뺀다 | 주 지표 |
| 절 중간 휴지 빈도 | 0.25초 이상 침묵 중 절 중간에서 생긴 것, 분당 | 주 지표 |
| 평균 휴지 길이, 전체 휴지 빈도 | 0.25초 이상 침묵 | 보조 |
| 반복, 자기수정, 채움말 빈도 | 분당 | 보조 |
| 막힌 문장 수 | 10분당 | 자체 지표 |
| 덩어리 재사용률 | 4단계에서 계산 (지금은 비어 있음) | 자체 지표 |

분모는 모두 **내가 말한 시간**(차례별 첫 단어 시작부터 마지막 단어 끝까지의 합)입니다.

## 설정

`%USERPROFILE%\.smalltalk\config.toml`에 바꾸고 싶은 값만 적습니다. 전체 목록은 `smalltalk config`로 볼 수 있습니다.

```toml
[transcribe]
model = "medium"          # 반복이 너무 많이 지워지면 더 큰 모델로

[pause]
long_mid_clause_s = 1.0   # 절 중간 긴 휴지 기준 (기본 0.8초)

[review]
intervals_d = [1, 3, 7, 14, 30]   # 복습 간격 (일)
tolerance_d = [1, 2, 3, 7, 15]    # 허용 지연 (일)
max_reviews_per_session = 8
```

`[review]` 간격을 바꾼 뒤에는 `smalltalk review recompute` 로 모든 카드의 일정을 새 값으로 다시 계산합니다(기록은 그대로).

설정은 지표를 저장할 때마다 함께 기록되므로, 나중에 어떤 기준으로 계산했는지 알 수 있습니다.

## 동작 방식

1. **전사**: faster-whisper, 영어 고정, 단어별 타임스탬프. 반복·채움말을 덜 지우도록 말더듬 문체 예문을 `hotwords`로 넣습니다.
2. **휴지 측정**: 단어 간격이 아니라 별도 음성 구간 탐지(Silero VAD, 앞뒤 여유 0)로 잽니다. Whisper가 "uh"나 반복을 지우면 단어 간격이 가짜 휴지로 보이기 때문입니다.
3. **절 중간 판정**: 휴지 앞 단어가 `. ? ! , ; :`로 끝나거나 뒤 단어가 and, but, because 같은 접속어면 절 경계, 아니면 절 중간.
4. **막힘 후보**: 긴 휴지, 반복("it's it's", "to the to the", "th- the"), 자기수정("I go I went", "I want to I want a", "in on the"), 한국어 전환(한글 단어, 또는 확률 낮은 구간을 언어 판별해 한국어로 나온 곳), 도움 요청("how do you say" 등).
5. **저장**: 보고서 6-2 데이터 구조의 Session, Utterance, StuckEvent, MetricSnapshot. 전사 원본도 따로 저장해서 기준을 바꿔도 다시 전사하지 않고 재분석합니다. 사용자가 이미 고른 막힘 후보는 재분석해도 유지됩니다.

## 알려진 한계

- **반복·채움말·자기수정 수는 하한값**입니다. 예문을 넣어도 Whisper는 일부 말더듬을 지웁니다. 보고서에서도 이 지표는 비중이 낮습니다(r≈.20).
- 0.25초 기준 근처에서 휴지 시간은 대략 ±0.05초 오차가 있습니다(추정, 미측정). 0.25초 기준 자체도 보고서에서 출처 미확인입니다.
- 절 중간 판정은 구두점과 접속어 규칙이라 정확한 구문 분석이 아닙니다. Whisper가 쉬는 곳에 쉼표를 찍는 경향이 있어 절 중간 휴지를 적게 셀 수 있습니다. 같은 모델로 잰 내 기준선 대비 변화만 보세요.
- 음절 수는 규칙 기반 추정이라 단어에 따라 ±1 틀립니다.
- 내 목소리만 녹음 방식의 잡담에서는 3초 넘게 멈춘 경우가 휴지가 아니라 AI 차례로 처리됩니다(측정용 독백은 제외).
- 한국어 전환 탐지는 최선 노력 수준입니다. 1~2초짜리 짧은 전환은 놓칠 수 있습니다(미확인).
- 자기수정 후보는 일부러 넓게 잡았습니다. 다음 단계에서 직접 고르게 됩니다.
- 기준값은 출발점입니다. 실제 녹음 2~3개로 조정할 예정입니다.

## 개발

```bash
pip install -e ".[dev]"
pytest
SMALLTALK_MODEL_TESTS=1 SMALLTALK_SAMPLE=sample.wav pytest -m model   # 실제 모델 테스트
```

탐지와 지표는 단어 타임스탬프와 음성 구간만 보고 계산하므로, 테스트는 모델 없이 `tests/dsl.py`의 한 줄 픽스처(`"it's it's |0.9| really good."`)로 돌아갑니다.
