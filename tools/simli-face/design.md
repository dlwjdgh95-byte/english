# 설계안: Claude 음성통화에 Simli 실사 얼굴 붙이기

## 현재 상태 (사용자 PC, Windows 11, Core Ultra 7 258V, NVIDIA 없음)
- Claude 데스크톱 앱 음성통화. 앱 출력 → VB-Cable "CABLE Input"(per-app 라우팅), "CABLE Output" 녹음장치에 '이 장치로 듣기'로 Realtek 스피커에 재생. VTube Studio(Hiyori)가 CABLE Output으로 립싱크 중.
- 같은 PC에서 TV 연결 시 오디오 자동 전환 작업이 별도로 진행 중(오디오 설정 충돌 주의).
- 사용자: 실사 얼굴 원함, Simli 선택. Simli: 매달 50분 무료, 이후 $0.01/분(공식). 입력은 PCM16 16kHz mono, 지연 < 300ms(벤더 주장). JS SDK(simli-client, WebRTC) 및 Python SDK(simli-ai) 존재. 신버전 JS SDK는 서버에서 받은 세션 토큰을 요구(API 키로 발급).

## 목표
Claude가 말할 때 실사 사람 얼굴이 입과 표정을 맞춰 말하는 창을 PC에 띄움. 사용자 조작은 Simli 가입·API 키 입력·얼굴 선택 정도.

## 구성: 로컬 웹 페이지 + 아주 작은 로컬 서버
- `simli-face/` 폴더(바탕화면): `server.py`(파이썬 표준 http.server 확장, venv 재사용, 추가 패키지 최소) + `index.html`(JS SDK 번들 또는 CDN).
- server.py: localhost:8765로 index.html 제공, `/token` 엔드포인트에서 API 키(파일 `simli_key.txt` 또는 환경변수, 저장소·채팅에 노출 안 함)로 Simli 세션 토큰 발급 API 호출해 반환. 키는 브라우저에 안 내려감.
- index.html:
  1. getUserMedia로 오디오 입력 장치 목록 → "CABLE Output" 자동 선택(라벨 매칭), 없으면 선택 드롭다운. echoCancellation/noiseSuppression/autoGainControl 끔.
  2. AudioWorklet으로 48k → 16k 다운샘플, Float32 → PCM16, 20~40ms 청크로 simliClient.sendAudioData.
  3. Simli 영상은 <video>로 크게 표시(창 하나, 전체화면/항상 위 권장 안내). 얼굴(faceId)은 드롭다운: Simli 기본 얼굴 목록 중 성인 여성/남성 몇 개 + 직접 입력.
  4. 소리 동기화: Simli가 돌려주는 오디오는 원음보다 ~0.3초 늦음. 옵션 A(기본): 페이지에서 Simli 오디오를 음소거하고 사용자는 기존 '이 장치로 듣기'로 원음을 들음(입이 0.3초 늦음). 옵션 B: Simli 오디오를 재생하고 '이 장치로 듣기'를 끔(입·소리 완벽 동기, 대신 Simli 끊기면 Claude 소리도 안 들림). 페이지에 토글, 기본 A.
  5. 비용 보호: 무음 N초(기본 60초) 지속 시 세션 자동 종료, 말소리 감지되면 자동 재연결(재연결 수 초). 화면에 이번 달 사용 분 추정(로컬 저장) 표시. Simli 쪽 idle 과금 여부는 미확인.
  6. 상태 표시: 연결 중/연결됨/대기(절약 모드)/오류 메시지 인라인.
- 실행: 바탕화면 "실사 얼굴 켜기.bat" → server.py 실행 + 기본 브라우저(Chrome/Edge)로 http://localhost:8765 열기.

## VTube Studio와의 관계
- 그대로 둠(같은 CABLE Output 공유 가능). 사용자가 원하면 끔.

## 범위 밖
- 대화 내용 기반 표정 제어(Simli가 자체 표정 생성), Claude 앱 수정, 사용자 얼굴 사진으로 커스텀 얼굴 생성(나중에 Simli 대시보드에서 가능하면 faceId만 바꿈).

## 확인
- TTS 시험 음성을 CABLE Input으로 재생해 얼굴 영상이 말하는지 스크린샷, 이후 실제 통화에서 사용자 확인.
