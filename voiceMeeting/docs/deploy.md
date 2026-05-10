# 외부 접속 배포 방법

이 앱은 브라우저 마이크를 사용하므로 외부 접속은 반드시 `https://` 주소로 제공하는 것이 좋습니다. 운영에서는 Python 앱을 내부 포트로 실행하고, Cloudflare Tunnel 또는 HTTPS 프록시가 외부 접속을 맡게 구성합니다.

## 공통 실행

서버에서는 앱을 내부 전용으로 실행합니다.

```bash
python3 -m pip install -r requirements.txt
python3 server.py --host 127.0.0.1 --port 8090
```

외부 사용자는 프록시 또는 터널의 HTTPS 주소로 접속합니다.

## 방법 1: Cloudflare Tunnel

장점:

- 공유기 포트포워딩 없이 외부 공개 가능
- Cloudflare가 HTTPS 인증서를 처리
- 교회 서버가 NAT나 방화벽 뒤에 있어도 운영 가능

준비:

- Cloudflare 계정
- 사용할 도메인이 Cloudflare에 연결되어 있어야 함
- 서버에 `cloudflared` 설치

터널 생성:

```bash
cloudflared tunnel login
cloudflared tunnel create jesus-church
cloudflared tunnel route dns jesus-church worship.example.com
```

`deploy/cloudflare/config.example.yml`을 복사해서 실제 값으로 바꿉니다.

```bash
sudo mkdir -p /etc/cloudflared
sudo cp deploy/cloudflare/config.example.yml /etc/cloudflared/config.yml
sudo vi /etc/cloudflared/config.yml
```

예시:

```yaml
tunnel: 실제_TUNNEL_ID
credentials-file: /etc/cloudflared/실제_TUNNEL_ID.json

ingress:
  - hostname: worship.example.com
    service: http://127.0.0.1:8090
  - service: http_status:404
```

서비스 설치와 실행:

```bash
sudo cloudflared service install
sudo systemctl enable --now cloudflared
```

## 방법 2: 도메인 + HTTPS 서버(Caddy)

장점:

- 일반적인 서버 운영 방식
- Caddy가 Let's Encrypt 인증서를 자동 발급/갱신

필요 조건:

- 서버가 공인 IP를 갖거나 공유기에서 80/443 포트포워딩 가능
- 도메인의 DNS A 레코드가 서버 공인 IP를 향해야 함
- 서버에 Caddy 설치

앱 실행:

```bash
python3 server.py --host 127.0.0.1 --port 8090
```

Caddy 설정:

```bash
sudo cp deploy/caddy/Caddyfile.example /etc/caddy/Caddyfile
sudo vi /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

예시:

```caddyfile
worship.example.com {
	reverse_proxy 127.0.0.1:8090
}
```

## 앱을 systemd 서비스로 실행

Linux 서버에서는 앱을 systemd로 등록하면 재부팅 후에도 자동 실행됩니다.

```bash
sudo mkdir -p /opt/jesus-church
sudo cp -R . /opt/jesus-church
sudo cp deploy/systemd/jesus-church.service.example /etc/systemd/system/jesus-church.service
sudo systemctl daemon-reload
sudo systemctl enable --now jesus-church
```

## 음성 통화 참고

이 앱은 WebRTC로 참여자 브라우저끼리 음성을 직접 연결합니다. 대부분의 일반 네트워크에서는 STUN으로 연결되지만, 일부 회사/통신사/공유기 환경에서는 TURN 서버가 필요할 수 있습니다. 외부 사용자끼리 음성이 안 들리는 경우 TURN 서버 추가가 다음 단계입니다.
