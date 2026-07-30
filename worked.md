# 작업 기록: voiceMeeting 음악 전송 음정/속도 수정

## 요청
- 1번 사용자가 iPhone Chrome에서 `말하기` 버튼을 누르고 음악을 들려주면, 2번 사용자의 Android Chrome에서도 같은 속도와 음정으로 음악이 들려야 한다.
- 기존 증상은 여자 노래가 남자 목소리처럼 낮고 느리게 늘어져 들리는 문제였다.

## 원인
- `voiceMeeting/static/app.js`에서 오디오 샘플레이트가 48kHz와 24kHz로 중복 선언되어 있었다.
- WebSocket으로 보내는 PCM 오디오 청크에 실제 샘플레이트 정보가 없어서, 송신 측이 48kHz로 캡처한 데이터를 수신 측이 24kHz처럼 해석할 수 있었다.
- 이 경우 재생 시간이 길어지고 피치가 낮아져 노래가 느리고 낮은 남자 목소리처럼 들린다.
- 실제 운영 접속 경로는 `/jc`이고, 이 페이지는 `LineBot/templates/church.html`에서 `/jc/static/app.js`를 버전 없이 불러오고 있었다. 따라서 휴대폰 브라우저가 예전 JavaScript를 캐시로 계속 재사용할 수 있었다.

## 수정 내용
- `SAMPLE_RATE` 중복 선언을 제거하고 기본 목표 샘플레이트를 48kHz로 정리했다.
- 각 PCM 오디오 청크 앞에 `PCM1` 헤더를 붙여 실제 캡처 샘플레이트를 함께 전송하도록 수정했다.
- 수신 측은 헤더의 샘플레이트를 읽어 `AudioBuffer`를 만들기 때문에 iPhone/Android의 실제 오디오 컨텍스트 샘플레이트가 달라도 같은 속도와 음정으로 재생한다.
- 음악 품질 보존을 위해 24kHz 다운샘플링을 제거하고 마이크에서 들어온 PCM을 그대로 16-bit mono PCM으로 보낸다.
- 네트워크가 밀릴 때 오디오가 계속 늦어지는 것을 줄이기 위해 송신 버퍼가 과도하게 쌓이면 해당 청크를 건너뛰도록 했다.
- 휴대폰 브라우저 캐시가 예전 `app.js`를 계속 쓰지 않도록 `index.html`의 스크립트 URL에 버전 값을 붙였다.
- 실제 운영 페이지인 `LineBot/templates/church.html`의 `/jc/static/app.js`에도 버전 값을 붙였다.
- `/jc/static/app.js` 응답은 캐시하지 않도록 `Cache-Control: no-store` 헤더를 추가했다.
- 수신 출력 게인을 5배로 올렸다. 화면의 볼륨 슬라이더가 100%일 때 실제 출력은 500%이고, 사용자는 필요하면 슬라이더로 줄일 수 있다.
- 추가 요청에 따라 수신 출력 게인을 12배로 올리고, 큰 피크가 찢어지는 것을 줄이기 위해 `DynamicsCompressorNode` 리미터를 추가했다.

## 변경 파일
- `voiceMeeting/static/app.js`
- `voiceMeeting/static/index.html`
- `LineBot/templates/church.html`
- `LineBot/routes.py`
- `worked.md`

## 확인
- `node --check voiceMeeting/static/app.js` 통과.
- `python3 -m py_compile voiceMeeting/server.py` 통과.
- `python3 -m py_compile LineBot/routes.py voiceMeeting/server.py` 통과.
- `pm2 restart linebot`으로 `/jc` 템플릿 및 캐시 헤더 변경 반영.
- `https://joy21.info/jc`가 `/jc/static/app.js?v=20260518-audio-rate-v2`를 내려주는 것 확인.
- `https://joy21.info/jc/static/app.js?v=20260518-audio-rate-v2` 응답에 `Cache-Control: no-store`와 `PCM1` 샘플레이트 보정 코드가 들어있는 것 확인.
- 볼륨 증폭 반영 후 스크립트 버전을 `/jc/static/app.js?v=20260518-audio-rate-v3-loud`로 갱신.
- `pm2 restart linebot`으로 운영 `/jc` 페이지에 볼륨 증폭 버전 반영.
- `https://joy21.info/jc/static/app.js?v=20260518-audio-rate-v3-loud` 응답에 `OUTPUT_GAIN_BOOST = 5.0`이 들어있는 것 확인.
- 더 큰 볼륨 반영 후 스크립트 버전을 `/jc/static/app.js?v=20260518-audio-rate-v4-louder-limiter`로 갱신.
- `https://joy21.info/jc`가 `/jc/static/app.js?v=20260518-audio-rate-v4-louder-limiter`를 내려주는 것 확인.
- `https://joy21.info/jc/static/app.js?v=20260518-audio-rate-v4-louder-limiter` 응답에 `OUTPUT_GAIN_BOOST = 12.0`과 `createDynamicsCompressor` 리미터 코드가 들어있는 것 확인.

## 2026-05-25 동시 말하기 강제 OFF 제거
- 음악 테스트 편의를 위해 한 사람이 `말하기 ON`을 누르면 기존 말하는 사람을 강제로 OFF시키던 서버 로직을 제거했다.
- 이제 여러 사용자가 동시에 `말하기 ON` 상태를 유지할 수 있고, 끄는 것은 각 사용자가 직접 합의해서 조작한다.
- 같은 장소에서 두 휴대폰이 동시에 마이크와 스피커를 켜는 경우에는 하울링/메아리 위험이 크지만, 서로 다른 장소라면 주된 위험은 상대방 소리가 내 스피커에서 나와 내 마이크로 다시 들어가는 지연 에코다. 음악 품질 때문에 현재 `echoCancellation`은 꺼져 있으므로, 동시 대화 시 에코가 거슬리면 이어폰 사용이나 볼륨 낮춤이 필요할 수 있다.

## 2026-05-25 32kHz 전송 및 무음 전송 차단
- 20명 규모 사용을 고려해 캡처는 48kHz로 유지하되, WebSocket 전송 직전 32kHz mono PCM으로 다운샘플링하도록 변경했다.
- 각 오디오 청크의 `PCM1` 헤더에 32kHz 샘플레이트를 넣기 때문에 수신 측 재생 속도와 음정은 정상 유지된다.
- 송신 프레임의 RMS/피크가 기준치보다 낮으면 해당 프레임은 전송하지 않도록 무음 게이트를 추가했다.
- 음악을 켠 사람은 지속적으로 기준치를 넘기 때문에 계속 전송되고, 다른 조용한 참가자는 `말하기 ON` 상태여도 실질 데이터 전송이 거의 발생하지 않는다.
- 짧은 말끝이 잘리지 않도록 소리 감지 후 약 0.5초 동안은 추가 프레임을 보내는 hold 처리를 넣었다.
- 새 클라이언트 반영을 위해 스크립트 버전을 `/jc/static/app.js?v=20260525-32k-silence-gate`로 갱신했다.
- `node --check voiceMeeting/static/app.js` 통과.
- `python3 -m py_compile LineBot/routes.py voiceMeeting/server.py` 통과.
- `pm2 restart linebot`으로 `/jc` 템플릿 버전 반영.
- `https://joy21.info/jc`가 `/jc/static/app.js?v=20260525-32k-silence-gate`를 내려주는 것 확인.
- `https://joy21.info/jc/static/app.js?v=20260525-32k-silence-gate` 응답에 `STREAM_SAMPLE_RATE = 32000`, `shouldTransmitAudio`, `downsampleBuffer`, `SILENCE_RMS_THRESHOLD`가 들어있는 것 확인.

## 2026-05-25 서버 찬송가 재생 구조 추가
- 찬송가를 휴대폰 스피커에서 틀고 다시 마이크로 전송하는 방식 대신, 서버에 있는 찬송가 파일을 서버가 WebSocket 바이너리 오디오 스트림으로 방 전체에 송출하는 구조를 추가했다.
- 인도자가 찬송가 번호를 입력하고 `찬송가 시작`을 누르면 서버가 해당 찬송가를 ffmpeg로 32kHz mono PCM으로 디코딩해 모든 참여자에게 일방 송출한다.
- 각 클라이언트는 찬송가 파일 URL을 직접 받아 재생하지 않고, 기존 음성 수신 큐와 같은 WebSocket PCM 스트림으로 찬송가를 듣는다.
- 찬송가 파일은 `voiceMeeting/static/hymns`에 둔다.
- 서버는 재생 명령을 방송하기 전에 파일명 앞 3자리 숫자를 기준으로 파일 존재 여부를 먼저 확인한다.
- 예: `001-만복의 근원 하나님.mp3`, `128-...mp3`처럼 파일명이 되어 있으면 각각 1장, 128장으로 매칭한다.
- 실제 파일명 기준으로 1장, 10장, 145장 매칭 확인 완료.
- `pm2 restart voicemeeting`으로 운영 반영.
- `정지` 버튼은 `hymn-stop` 제어 메시지를 보내 모든 참여자의 찬송가 재생을 멈춘다.
- 찬송가 재생은 참가자 휴대폰 마이크 업로드와 분리되어 있어, 음악 중계 데이터가 특정 참가자의 업로드를 차지하지 않는다.
- 새 클라이언트 반영을 위해 스크립트/스타일 버전을 `20260525-server-hymn-stream`으로 갱신했다.
- `node --check voiceMeeting/static/app.js` 통과.
- `python3 -m py_compile LineBot/routes.py voiceMeeting/server.py` 통과.
- `pm2 restart linebot`, `pm2 restart voicemeeting`으로 운영 반영.
- 이전의 클라이언트 파일 직접 재생 방식(`decodeAudioData`, `msg.file`)은 제거하고, 서버가 ffmpeg로 디코딩한 PCM 스트림을 WebSocket 바이너리로 송출하는 방식으로 교체했다.
- `node --check voiceMeeting/static/app.js` 통과.
- `python3 -m py_compile LineBot/routes.py voiceMeeting/server.py` 통과.
- `pm2 restart linebot`, `pm2 restart voicemeeting`으로 운영 반영.
- `https://joy21.info/jc`가 `20260525-server-hymn-stream` 버전의 JS/CSS를 내려주는 것 확인.
- 외부 JS 응답에서 클라이언트 직접 파일 재생 코드(`decodeAudioData`, `fetch`, `msg.file`)가 제거되고, WebSocket 바이너리 수신(`receiveAudioChunk`) 및 찬송가 상태 메시지(`hymn-loading`, `hymn-started`, `hymn-ended`)만 남은 것 확인.
- 외부 CSS 응답에 `hymn-control`, `hymn-input`, `hymn-button`, `hymn-status` 스타일이 들어있는 것 확인.
