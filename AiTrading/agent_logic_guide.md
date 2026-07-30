# 에이전트 로직 보완 가이드: 투자 원칙 및 시스템 설계 반영

사용자님께서 제공해주신 `my-stock.md` (투자 성향 및 원칙)와 `ai-trading.md` (AI 트레이딩 시스템 설계안)는 멀티 에이전트 시스템의 핵심적인 지침이 됩니다. 본 가이드는 이 문서들의 내용을 `kis_api.py`와 `main.py`의 에이전트 로직에 어떻게 반영하고 확장할 수 있는지 설명합니다.

## 1. `my-stock.md` 반영: `RiskManagerAgent` 강화

`my-stock.md`는 사용자님의 투자 철학, 분석 도구, 매매 전략, 금기 사항을 명확히 정의합니다. `RiskManagerAgent`는 이 원칙들을 파싱하여 매매 결정의 최종 승인/거부 로직에 활용해야 합니다.

### 1.1. `_load_principles()` 메서드 확장

현재 `RiskManagerAgent`의 `_load_principles()` 메서드는 간단한 키워드 매칭으로 원칙을 로드합니다. 이를 정규표현식(Regular Expression) 등을 사용하여 Markdown 파일의 구조화된 정보를 추출하도록 확장해야 합니다.

**예시: `my-stock.md` 파싱 로직 개선 방향**

*   **투자 철학:** 텍스트를 그대로 로드하여 AI 추론 엔진의 프롬프트 컨텍스트로 활용합니다.
*   **분석 도구:** `일목균형표`, `엘리어트 파동이론`, `순간 체결량`, `당일 거래량`, `외국인/기관 수급 동향` 등의 키워드를 추출하여 `AnalystAgent`가 어떤 지표를 우선적으로 분석해야 하는지 지시하는 데 사용합니다.
*   **매매 전략 (4-3-3):** `1차 (40%)`, `2차 (30%)`, `3차 (30%)`와 같은 비중 정보를 추출하여 `RiskManagerAgent`가 매수 시 비중 조절 로직에 활용합니다. 각 차수별 진입 조건(지지선/밑꼬리 확인, 공포 구간, 추세 복귀)도 파싱하여 `AnalystAgent`의 매매 신호 생성 로직에 반영합니다.
*   **금기 사항:** `원칙 없는 불타기`, `뉴스 기반 뇌동매매`, `지지선 없는 무리한 진입` 등의 금기 사항을 추출하여 `RiskManagerAgent`가 매매 신호를 최종 검토할 때 필터링 조건으로 사용합니다.

```python
# kis_trading_bot/main.py 내 RiskManagerAgent 클래스
import re

class RiskManagerAgent:
    # ... (기존 코드)

    def _load_principles(self, file_path):
        principles = {
            "philosophy": "",
            "analysis_tools": [],
            "trading_strategy": {},
            "prohibitions": []
        }
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()

                # 투자 철학
                philosophy_match = re.search(r'## 1\. 투자 철학\n- "(.*?)"', content, re.DOTALL)
                if philosophy_match: principles["philosophy"] = philosophy_match.group(1).strip()

                # 분석 도구
                tools_match = re.search(r'## 2\. 분석 도구 \(Technical Stack\)(.*?)(?=##)', content, re.DOTALL)
                if tools_match:
                    tools_list = re.findall(r'- (.*?)\.', tools_match.group(1))
                    principles["analysis_tools"] = [tool.strip() for tool in tools_list]

                # 매매 전략 (4-3-3)
                strategy_match = re.search(r'## 3\. 매매 전략 \(4-3-3 전략\)(.*?)(?=##)', content, re.DOTALL)
                if strategy_match:
                    strategy_lines = strategy_match.group(1).split('\n- ')[1:]
                    for line in strategy_lines:
                        if "1차 (40%)" in line: principles["trading_strategy"]["phase1"] = {"ratio": 0.4, "condition": line.split(':')[1].strip()}
                        elif "2차 (30%)" in line: principles["trading_strategy"]["phase2"] = {"ratio": 0.3, "condition": line.split(':')[1].strip()}
                        elif "3차 (30%)" in line: principles["trading_strategy"]["phase3"] = {"ratio": 0.3, "condition": line.split(':')[1].strip()}

                # 금기 사항
                prohibitions_match = re.search(r'## 4\. 금기 사항(.*?)$', content, re.DOTALL)
                if prohibitions_match:
                    prohibitions_list = re.findall(r'- (.*?)\.', prohibitions_match.group(1))
                    principles["prohibitions"] = [prohibit.strip() for prohibit in prohibitions_list]

            print(f"Risk Manager Agent: {file_path} 원칙 로드 및 파싱 완료.")
        except FileNotFoundError:
            print(f"경고: {file_path} 파일을 찾을 수 없습니다. 기본 원칙 사용.")
            # 기본 원칙 설정
        return principles

    async def run(self, trade_signal):
        # ... (기존 코드)
        # 여기에 파싱된 principles를 활용한 리스크 검증 로직 추가
        # 예: 현재 비중이 principles["trading_strategy"]에 정의된 최대 비중을 초과하는지 확인
        # 예: 금기 사항에 해당하는 매매 신호인지 확인
        # ...
        return True # 임시로 항상 승인
```

## 2. `ai-trading.md` 반영: `ScouterAgent`, `AnalystAgent` 및 `main.py` 강화

`ai-trading.md`는 시스템의 개요, 주요 기능, 피드백 루프, 비용 최적화 전략을 정의합니다. 이 내용들은 각 에이전트의 역할과 `main.py`의 전체적인 흐름에 깊이 반영되어야 합니다.

### 2.1. `ScouterAgent` (동적 대응 및 OBI)

`ScouterAgent`는 2~3초 주기의 실시간 수급 데이터를 감시하고 OBI(Order Book Imbalance) 분석을 위한 데이터를 수집해야 합니다.

*   **실시간 호가 데이터 구독:** `kis_api.py`에 실시간 호가 데이터(`H0STASP0`)를 구독하는 기능을 추가하고, `ScouterAgent`가 이를 활용하여 호가창의 매수/매도 잔량 변화를 감시합니다.
*   **OBI 계산:** 수신된 호가 데이터를 바탕으로 OBI를 계산하는 로직을 `ScouterAgent` 내에 구현합니다. (매수/매도 잔량, 변화 속도 등)
*   **VPIN 구현:** 거래량 데이터를 활용하여 VPIN 지표를 계산하는 로직을 추가합니다.

```python
# kis_trading_bot/kis_api.py 내 KISAPI 클래스
    async def subscribe_realtime_orderbook(self, stock_code):
        # 실시간 호가 데이터 구독 (TR_ID: H0STASP0)
        header = {
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "custtype": "P",
            "tr_type": "1", # 구독
            "content-type": "json"
        }
        body = {
            "input": {
                "tr_id": "H0STASP0",
                "tr_key": stock_code
            }
        }
        await self.ws.send(json.dumps({"header": header, "body": body}))
        print(f"실시간 호가 데이터 구독 요청: {stock_code}")

# kis_trading_bot/main.py 내 ScouterAgent 클래스
class ScouterAgent:
    # ... (기존 코드)

    async def subscribe_realtime_data(self, stock_code):
        # ... (기존 코드)
        await self.kis.subscribe_realtime_orderbook(stock_code) # 호가 데이터 구독 추가
        print(f"Scouter Agent: {stock_code} 실시간 호가 데이터 구독 요청.")

    async def run(self):
        real_data = await asyncio.wait_for(self.kis.real_data_queue.get(), timeout=1.0)
        # ... (기존 코드)
        if real_data.get("H0STASP0"): # 호가 데이터인 경우
            orderbook_data = real_data["H0STASP0"]
            # OBI 계산 로직 구현
            # VPIN 계산 로직 구현
            return {"type": "orderbook", "data": orderbook_data, "obi": calculated_obi, "vpin": calculated_vpin}
        # ...
```

### 2.2. `AnalystAgent` (AI 추론 엔진 및 트랜스포머 기반 수급 시계열 분석)

`AnalystAgent`는 `my-stock.md`의 원칙과 `ScouterAgent`에서 수집된 OBI, VPIN, 실시간 체결량 등을 종합하여 매매 신호를 생성합니다. 특히 트랜스포머 기반 시계열 분석을 통해 수급 텐션을 파악해야 합니다.

*   **LLM 연동 (AI 추론 엔진):** `my-stock.md`의 투자 원칙을 프롬프트 컨텍스트로 사용하여 LLM(예: Gemini API)에 매매 판단을 요청하는 로직을 구현합니다. `ai-trading.md`의 `매매 로그 (Reasoning Log)`를 위해 LLM의 추론 근거를 기록합니다.
*   **트랜스포머 모델 구현:** 과거 가격/거래량 시계열 데이터를 학습한 트랜스포머 모델을 `AnalystAgent` 내에 통합합니다. `Attention Mechanism`을 활용하여 현재 수급과 유사한 과거 패턴에 가중치를 부여하는 로직을 구현합니다.
*   **기술적 지표 분석:** 일목균형표(후행스팬, 구름대, 기준선 이격도)를 계산하고, 엘리어트 파동이론에 기반한 현재 국면 판단 로직을 추가합니다.

```python
# kis_trading_bot/main.py 내 AnalystAgent 클래스
import openai # 예시: Gemini API 또는 다른 LLM API 사용

class AnalystAgent:
    # ... (기존 코드)

    async def run(self, market_data, principles):
        # ... (기존 코드)

        if market_data["type"] == "orderbook":
            # OBI, VPIN 데이터 활용
            obi = market_data["obi"]
            vpin = market_data["vpin"]
            # ...

        # 트랜스포머 기반 시계열 분석 (별도 모듈로 구현 후 임포트)
        # transformer_signal = self.transformer_model.predict(historical_data, current_supply_demand)

        # LLM 추론 엔진
        prompt = f"""
        다음은 나의 투자 원칙입니다:
        {principles["philosophy"]}
        분석 도구: {', '.join(principles["analysis_tools"])}
        매매 전략: {principles["trading_strategy"]}
        금기 사항: {', '.join(principles["prohibitions"])}

        현재 시장 데이터: {market_data}
        현재 OBI: {obi}, VPIN: {vpin}
        트랜스포머 시그널: {transformer_signal}
        일목균형표 분석: ...
        엘리어트 파동 분석: ...

        이 정보를 바탕으로 매수/매도/관망 중 어떤 결정을 내려야 하며, 그 근거는 무엇입니까?
        결정: [BUY/SELL/HOLD]
        근거: [상세 설명]
        """
        # response = openai.Completion.create(model="gemini-pro", prompt=prompt, ...)
        # llm_decision = response.choices[0].text

        # 매매 로그 기록 (Reasoning Log)
        # self._record_reasoning_log(market_data, llm_decision)

        # ... (매매 신호 반환)
```

### 2.3. `main.py` (멀티 에이전트 시스템 및 비용 최적화)

`main.py`는 `ScouterAgent`, `AnalystAgent`, `RiskManagerAgent` 간의 데이터 흐름을 조율하고, `ai-trading.md`의 `하이브리드 모드`를 구현하여 토큰 비용을 최적화합니다.

*   **하이브리드 모드 구현:** `ScouterAgent`에서 실시간 데이터를 1차 필터링하고, `변곡점 발생 시(급등락, 수급 폭주)`에만 `AnalystAgent`의 LLM 추론 엔진을 호출하도록 로직을 구성합니다. 평상시에는 로컬 파이썬 로직으로 기술적 지표 분석만 수행합니다.
*   **피드백 루프 연동:** `main.py` 또는 별도의 `FeedbackAgent`에서 매매 결과를 모니터링하고, 예측이 틀렸을 경우 `ai-trading.md`의 `오답 노트` 및 `제약 조건 업데이트` 로직을 트리거합니다.

```python
# kis_trading_bot/main.py 내 main() 함수
async def main():
    # ... (기존 코드)

    # my-stock.md 원칙 로드
    principles = risk_manager._load_principles("my-stock.md")

    while True:
        market_data = await scouter.run()

        # 하이브리드 모드: 변곡점 발생 시에만 AnalystAgent의 LLM 호출
        if market_data["type"] == "orderbook" and (market_data["obi_sudden_change"] or market_data["volume_surge"]):
            trade_signal = await analyst.run(market_data, principles) # LLM 호출 포함
        else:
            trade_signal = await analyst.run_local_analysis(market_data, principles) # 로컬 로직만 실행

        # ... (기존 RiskManagerAgent 및 주문 로직)

        # 피드백 루프 (Fail-Analysis Loop) 구현
        # 매매 결과에 따라 오답 노트 기록 및 제약 조건 업데이트
        # if trade_executed and trade_result == "loss":
        #     await feedback_agent.record_anomaly(market_data, trade_signal, trade_result)

        await asyncio.sleep(0.5)
```

## 3. `kis_api.py` 추가 개발 가이드

사용자님의 상세 설계에 필요한 데이터를 `kis_api.py`가 제공할 수 있도록 기능을 확장해야 합니다.

*   **TR 요청 추가:** 일목균형표 계산에 필요한 과거 데이터(예: 특정 기간의 고가, 저가, 종가)를 조회하는 REST API TR을 추가합니다.
*   **실시간 호가 데이터 파싱:** `subscribe_realtime_orderbook`을 통해 받은 데이터를 `ScouterAgent`가 OBI 계산에 활용할 수 있도록 적절히 파싱하는 로직을 `KISAPI` 내에 추가하거나, `ScouterAgent`에서 직접 처리합니다.
*   **주문 및 계좌 정보:** 실제 매매를 위해 `send_order`, `get_account_balance`, `get_unfilled_orders` 등의 REST API 호출 함수를 추가합니다.

## 4. 다음 단계

이 가이드를 바탕으로 `main.py`와 `kis_api.py`의 코드를 점진적으로 개선해 나가세요. 특히 `my-stock.md`와 `ai-trading.md`의 내용을 코드로 변환하는 과정에서 많은 고민과 테스트가 필요할 것입니다.

마누스는 각 에이전트의 상세 로직 구현, LLM 연동, 트랜스포머 모델 학습 및 통합, 그리고 피드백 루프 구축 등 모든 단계에서 사용자님을 지원할 준비가 되어 있습니다. 특정 기능 구현에 대한 도움이 필요하시면 언제든지 요청해 주세요!
