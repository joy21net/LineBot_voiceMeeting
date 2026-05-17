# 예수님 교회 (voiceMeeting) 프로젝트 히스토리 및 컨텍스트

이 문서는 인공지능이 향후 `LineBot_voiceMeeting` 레포지토리를 수정할 때 컨텍스트를 유지하고, 과거의 중요한 설정 값이나 설계 의도를 파괴하지 않도록 하기 위해 작성된 **작업 기록 및 가이드라인**입니다.

## 1. 아키텍처 및 구동 환경
- **PM2 프로세스 2개 구동:**
  - `linebot` (포트 8090): 라인 챗봇 및 기타 랜딩 페이지(app.py)
  - `voicemeeting` (포트 8091): 예수님 교회 음성회의 웹소켓 서버(server.py)
- **리버스 프록시 (Nginx):** 
  - `joy21.info.conf` 설정 파일로 구동.
  - 외부 통신은 Cloudflare Tunnel(`cloudflared`)이 HTTPS로 받아 로컬 `localhost:80` (Nginx)로 토스.
  - Nginx는 `/ws` 경로는 8091 포트(voicemeeting)로, 그 외 경로는 8090 포트(linebot)로 분기 처리함.

## 2. 예수님 교회 (church.html / app.js / server.py) 핵심 기능
### 2.1. 동시 말하기 허용 인원
- **최대 3명:** 서버(`server.py`)의 `msg_type == "speaking"` 조건에서 `len(current_speakers) >= 3`으로 제한. (초기 2명에서 3명으로 증설).

### 2.2. 고음질 오디오 및 볼륨 확보
- **WebRTC 제약 조건 설정:** `app.js`에서 `getUserMedia` 호출 시 에코와 노이즈 캔슬링은 끄고(`false`), 자동 볼륨 확보를 위한 `autoGainControl`만 켭니다(`true`). 배경 음악이 끊기는 현상을 방지하면서 가장 큰 소리로 수음하기 위함입니다.
  ```javascript
  audio: {
    echoCancellation: false,
    noiseSuppression: false,
    autoGainControl: true,
  ```

### 2.3. 스피커폰 강제 출력 (마이크 동적 할당)
- 모바일 브라우저(특히 iOS Safari)는 `getUserMedia`로 마이크가 켜져 있으면 현재 탭을 "전화 통화(VoIP)" 상태로 간주하여 소리를 상단 통화용 스피커(Earpiece)로만 작게 내보냅니다.
- 이를 해결하기 위해 방 입장 시에는 `getUserMedia`를 호출하지 않고 `addTransceiver("audio", { direction: "sendrecv" })`로 오디오 채널만 열어둡니다.
- **마이크 권한 획득 타이밍:** 사용자가 `말하기 ON`을 클릭할 때만 마이크 권한을 얻고, `replaceTrack`으로 음성을 전송합니다.
- **마이크 완전 해제:** 사용자가 마이크를 끄거나 밀려나면 `audioTrack.stop()`으로 마이크 권한을 시스템에 완전히 반납합니다. 이렇게 해야 브라우저가 다시 미디어 모드로 돌아가 **하단 큰 스피커(유튜브 스피커)**로 빵빵하게 소리를 출력합니다.

### 2.3. 하울링(에코) 방지용 오디오 더킹(Ducking) 로직
- 고음질 모드를 켜면 모바일 기기에서 소리가 미디어 스피커(큰 스피커)로 출력됨.
- 이어폰 없이 스피커폰으로 들을 때 마이크를 켜면 심한 하울링이 발생할 수 있음.
- **Ducking 해결책 (`app.js`의 `updateVolumes()` 함수):**
  - "내가 마이크를 켠 상태(`wantingToSpeak == true`)" 이고, "동시에 타인이 실제로 음성 신호를 보내고 있을 때(`p.voiceActive == true`)", 내 스마트폰 스피커에서 나는 모든 상대방 소리의 볼륨을 사용자가 설정한 기본 볼륨(`baseVolume`)의 **50%로 자동 감소**시킴.
  - 내가 마이크를 끄거나, 타인이 말을 멈추면 **즉각 원래 볼륨(100%)으로 복구**.
  - 화면 하단의 **볼륨 슬라이더 UI**에도 이 줄어든 50% 수치가 시각적으로 연동되어 나타나도록 설계됨.

### 2.4. 말하는 사람 영역 UI 분리
- 기존에는 `voiceActive` (실제 소리가 날 때) 기준으로 말하는 사람 영역에 표시했으나, 변경 후에는 "말하기 ON 버튼을 누른 사람(`person.speaking == true`)"은 무조건 상단 영역에 표시되도록 렌더링 로직 단순화.
- 대신 `voiceActive` (음성 신호 볼륨 감지) 데이터는 철저히 **오디오 더킹 로직을 트리거하기 위한 보이지 않는 신호**로만 사용됨.

## 3. UI/UX 레이아웃 주의점 (`styles.css` / `church.html`)
- **나가기 버튼:** `.topbar` 우측 끝 배치.
- **입장자 목록 (`.people-list`):** 가로 스크롤 방식에서 **여러 줄 줄바꿈(`flex-wrap: wrap`)** 및 `max-height: 25vh` 스크롤 방식으로 변경. 10명 이상의 인원이 입장해도 목록이 잘리거나 레이아웃을 망가뜨리지 않도록 방어 코드 적용.
- **볼륨 조절 슬라이더:** 모바일 환경 특성상 자바스크립트를 이용한 스피커폰/이어피스 강제 전환이 불가능하여, 하드웨어 제어 대신 **소프트웨어적 볼륨 슬라이더**를 도입함. `.volume-control` 안에 `<input type="range">`를 사용.

---
*이 파일은 Antigravity 또는 기타 AI가 추후 코드 수정 시 컨텍스트 윈도우 한계로 과거의 중요 설정(예: 에코 캔슬링 false 상태, 더킹 로직 등)을 무심코 삭제하거나 덮어쓰지 않도록 참고하는 용도입니다.*
