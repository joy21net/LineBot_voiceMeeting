#!/bin/bash

# =========================================================================
# PM2 기반 통합 서버 실행 스크립트 (LineBot & voiceMeeting & AiTrading)
# =========================================================================

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$DIR"

echo "========================================"
echo "🚀 PM2를 사용하여 서비스를 시작합니다..."
echo "========================================"

# 1. LineBot 가상환경 체크
echo "[1/3] LineBot 가상환경(.venv) 확인 중..."
cd "$DIR/LineBot"
if [ ! -d ".venv" ]; then
    echo "  가상환경 생성 및 패키지 설치 중..."
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    deactivate
else
    echo "  ✅ 가상환경 확인 완료"
fi

# 2. voiceMeeting 가상환경 체크
echo "[2/3] voiceMeeting 가상환경(.venv) 확인 중..."
cd "$DIR/voiceMeeting"
if [ ! -d ".venv" ]; then
    echo "  가상환경 생성 및 패키지 설치 중..."
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    deactivate
else
    echo "  ✅ 가상환경 확인 완료"
fi

# 3. AiTrading 가상환경 체크
echo "[3/3] AiTrading 가상환경(.venv) 확인 중..."
cd "$DIR/AiTrading"
if [ ! -d ".venv" ]; then
    echo "  가상환경 생성 및 패키지 설치 중..."
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    deactivate
else
    echo "  ✅ 가상환경 확인 완료"
fi

cd "$DIR"

# 4. PM2로 실행
echo ""
echo "🔥 PM2로 앱들을 백그라운드 실행 및 자동 재시작 모드로 켭니다..."
pm2 start ecosystem.config.js

# 4. 재부팅 시 자동 실행 등록 안내
echo "========================================"
echo "🎉 모든 서비스가 PM2에 의해 실행되었습니다!"
echo "실시간 로그 보기: pm2 logs"
echo "현재 상태 보기: pm2 status"
echo "서버 종료: pm2 stop ecosystem.config.js"
echo "========================================"
echo "💡 (선택) 컴퓨터가 켜질 때 자동으로 켜지게 하려면 아래 명령어를 실행하세요:"
echo "   pm2 save && pm2 startup"
