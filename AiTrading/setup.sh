#!/bin/bash

# --- macOS 자동 설치 스크립트 ---

echo "[Manus AI] 한국투자증권 AI 트레이딩 봇 설치를 시작합니다."

# 1. Python 3 및 pip3 확인 및 설치
if ! command -v python3 &> /dev/null
then
    echo "Python 3가 설치되어 있지 않습니다. Homebrew를 사용하여 설치를 시도합니다."
    if ! command -v brew &> /dev/null
    then
        echo "Homebrew가 설치되어 있지 않습니다. Homebrew를 먼저 설치해주세요: /bin/bash -c \"$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\"
        exit 1
    fi
    brew install python
    echo "Python 3 설치 완료."
fi

if ! command -v pip3 &> /dev/null
then
    echo "pip3가 설치되어 있지 않습니다. pip3를 설치합니다."
    python3 -m ensurepip --upgrade
    echo "pip3 설치 완료."
fi

# 2. Python 가상 환경 생성 및 활성화
echo "Python 가상 환경을 생성하고 활성화합니다."
python3 -m venv venv
source venv/bin/activate

# 3. 필요한 라이브러리 설치
echo "requirements.txt에 명시된 라이브러리를 설치합니다."
pip install -r requirements.txt

# 4. .env 파일 안내
echo "\n[중요] .env 파일 설정 안내:"
echo "프로젝트 폴더 내의 .env 파일을 열어 한국투자증권 API 키 정보를 입력해주세요."
echo "KIS_APP_KEY=YOUR_APP_KEY"
echo "KIS_APP_SECRET=YOUR_APP_SECRET"
echo "KIS_CANO=YOUR_ACCOUNT_NUMBER (8자리)"
echo "KIS_ACNT_PRDT_CODE=YOUR_PRODUCT_CODE (보통 01)"
echo "FLASK_PORT=5500"
echo "\n설치 완료! 가상 환경을 활성화한 후 'python main.py'로 프로그램을 실행하세요."
echo "가상 환경 활성화: source venv/bin/activate"
echo "프로그램 실행: python main.py"

# 스크립트 실행 권한 부여
chmod +x setup.sh
