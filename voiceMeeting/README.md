# 예수님 교회

휴대폰 브라우저에서 접속해 마이크로 말하고 들을 수 있는 모바일 웹 온라인 예배 앱입니다.

## 기능

- 이름을 입력하고 온라인 예배 참석
- 같은 온라인 예배 참여자 목록 표시
- 하단 `말하기` 버튼으로 내 마이크 송출 ON/OFF
- 최대 2명까지만 동시에 말하기 ON 가능
- 실제로 음성이 감지되는 사람을 `LIVE`로 표시
- 상단 `나가기` 버튼으로 온라인 예배 나가기

## 실행

휴대폰 마이크는 `https://` 접속에서만 동작합니다. 먼저 개발용 인증서를 만듭니다.

```bash
sh scripts/dev-cert.sh
```

Wi-Fi가 `en0`가 아니거나 IP를 직접 지정하고 싶으면 `sh scripts/dev-cert.sh 192.168.0.10`처럼 실행합니다.

서버를 실행합니다.

```bash
python3 -m pip install -r requirements.txt
python3 server.py --host 0.0.0.0 --port 8443 --cert certs/cert.pem --key certs/key.pem
```

컴퓨터에서는 아래 주소로 접속합니다.

```text
https://localhost:8443
```

휴대폰에서는 컴퓨터와 같은 Wi-Fi에 연결한 뒤 컴퓨터의 LAN IP로 접속합니다.

```text
https://컴퓨터IP:8443
```

브라우저가 개발용 인증서 경고를 보여주면 고급 설정에서 접속을 허용해야 합니다.

## 참고

이 앱은 WebRTC로 브라우저끼리 음성을 직접 주고받고, Python 서버는 예배 참여 상태와 WebRTC 연결을 위한 시그널링만 처리합니다. 같은 Wi-Fi 테스트에 맞춘 구조입니다.

## 외부 접속 배포

ngrok 없이 외부에서 접속하려면 Cloudflare Tunnel 또는 도메인 + HTTPS 프록시 방식으로 운영할 수 있습니다.

자세한 방법은 [docs/deploy.md](docs/deploy.md)를 참고하세요.
