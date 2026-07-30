@echo off
REM --- Windows 자동 설치 스크립트 ---

echo [Manus AI] 한국투자증권 AI 트레이딩 봇 설치를 시작합니다.

REM 1. Python 3 및 pip 확인 및 설치
where python >nul 2>nul
if %errorlevel% neq 0 (
    echo Python 3가 설치되어 있지 않습니다. Python 공식 웹사이트에서 설치해주세요: https://www.python.org/downloads/
    goto :eof
)

python -m ensurepip --upgrade >nul 2>nul
if %errorlevel% neq 0 (
    echo pip 설치에 실패했습니다. 수동으로 설치해주세요.
    goto :eof
)

echo Python 및 pip 확인 완료.

REM 2. Python 가상 환경 생성 및 활성화
echo Python 가상 환경을 생성하고 활성화합니다.
python -m venv venv
call venv\Scripts\activate.bat

REM 3. 필요한 라이브러리 설치
echo requirements.txt에 명시된 라이브러리를 설치합니다.
pip install -r requirements.txt

echo.
echo [중요] .env 파일 설정 안내:
echo 프로젝트 폴더 내의 .env 파일을 열어 한국투자증권 API 키 정보를 입력해주세요.
echo KIS_APP_KEY=YOUR_APP_KEY
echo KIS_APP_SECRET=YOUR_APP_SECRET
echo KIS_CANO=YOUR_ACCOUNT_NUMBER (8자리)
echo KIS_ACNT_PRDT_CODE=YOUR_PRODUCT_CODE (보통 01)
echo FLASK_PORT=5500
echo.
echo 설치 완료! 가상 환경을 활성화한 후 'python main.py'로 프로그램을 실행하세요.
echo 가상 환경 활성화: call venv\Scripts\activate.bat
echo 프로그램 실행: python main.py

pause
