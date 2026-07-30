import os
import asyncio
import aiohttp
import json
import websockets
import datetime
from dotenv import load_dotenv

load_dotenv()

class KISAPI:
    def __init__(self):
        self.app_key = os.getenv("KIS_APP_KEY")
        self.app_secret = os.getenv("KIS_APP_SECRET")
        self.cano = os.getenv("KIS_CANO")
        self.acnt_prdt_code = os.getenv("KIS_ACNT_PRDT_CODE")

        self.base_url = "https://openapi.koreainvestment.com:9443"
        self.token_url = f"{self.base_url}/oauth2/tokenP"
        self.real_url = "ws://ops.koreainvestment.com:21000/tryit/ws"

        self.access_token = None
        self.headers = {
            "Content-Type": "application/json",
            "appkey": self.app_key,
            "appsecret": self.app_secret
        }
        self.ws = None
        self.real_data_queue = asyncio.Queue()

    async def get_access_token(self):
        payload = {
            "grant_type": "client_credentials",
            "appkey": self.app_key,
            "appsecret": self.app_secret
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(self.token_url, json=payload) as response:
                if response.status == 200:
                    data = await response.json()
                    self.access_token = data["access_token"]
                    print("Access Token 발급 성공")
                    return True
                else:
                    print(f"Access Token 발급 실패: {response.status} - {await response.text()}")
                    return False

    async def _send_request(self, method, path, params=None, data=None, tr_id=None, use_hashkey=False):
        if not self.access_token:
            await self.get_access_token()

        headers = dict(self.headers)
        headers["authorization"] = f"Bearer {self.access_token}"
        if tr_id:
            headers["tr_id"] = tr_id
            headers["custtype"] = "P" # 개인
        if use_hashkey and data:
            headers["hashkey"] = await self._hashkey(data)

        async with aiohttp.ClientSession() as session:
            if method == "GET":
                async with session.get(f"{self.base_url}{path}", headers=headers, params=params) as response:
                    return await response.json()
            elif method == "POST":
                async with session.post(f"{self.base_url}{path}", headers=headers, json=data) as response:
                    return await response.json()

    async def _hashkey(self, data):
        headers = {
            "Content-Type": "application/json",
            "appkey": self.app_key,
            "appsecret": self.app_secret
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(f"{self.base_url}/uapi/hashkey", headers=headers, json=data) as response:
                payload = await response.json()
                return payload.get("HASH") or payload.get("hash") or ""

    def _to_number(self, value):
        try:
            if value in (None, ""):
                return None
            number = float(str(value).strip().replace(",", ""))
            return int(number) if number.is_integer() else number
        except (TypeError, ValueError):
            return None

    async def get_current_price(self, stock_code):
        path = "/uapi/domestic-stock/v1/quotations/inquire-price"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J", # 주식
            "FID_INPUT_ISCD": stock_code
        }
        self.headers["tr_id"] = "FHKST01010100"
        return await self._send_request("GET", path, params=params, tr_id="FHKST01010100")

    async def get_daily_ohlcv(self, stock_code, start_date, end_date, period="D"):
        path = "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": stock_code,
            "FID_INPUT_DATE_1": start_date,
            "FID_INPUT_DATE_2": end_date,
            "FID_PERIOD_DIV_CODE": period, # D:일봉, W:주봉, M:월봉
            "FID_ORG_ADJ_PRC": "1" # 수정주가 반영
        }
        self.headers["tr_id"] = "FHKST03010100"
        return await self._send_request("GET", path, params=params, tr_id="FHKST03010100")

    async def get_intraday_minute_ohlcv(self, stock_code, input_hour="153000"):
        path = "/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice"
        params = {
            "FID_ETC_CLS_CODE": "",
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": stock_code,
            "FID_INPUT_HOUR_1": input_hour,
            "FID_PW_DATA_INCU_YN": "Y"
        }
        self.headers["tr_id"] = "FHKST03010200"
        return await self._send_request("GET", path, params=params, tr_id="FHKST03010200")

    async def get_historical_minute_ohlcv(self, stock_code, input_date, input_hour="153000"):
        path = "/uapi/domestic-stock/v1/quotations/inquire-time-dailychartprice"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": stock_code,
            "FID_INPUT_HOUR_1": input_hour,
            "FID_INPUT_DATE_1": input_date,
            "FID_PW_DATA_INCU_YN": "Y",
            "FID_FAKE_TICK_INCU_YN": ""
        }
        self.headers["tr_id"] = "FHKST03010230"
        return await self._send_request("GET", path, params=params, tr_id="FHKST03010230")

    async def get_daily_index_price(self, index_code, input_date=None, period="D"):
        path = "/uapi/domestic-stock/v1/quotations/inquire-index-daily-price"
        params = {
            "FID_COND_MRKT_DIV_CODE": "U",
            "FID_INPUT_ISCD": index_code,
            "FID_INPUT_DATE_1": input_date or datetime.datetime.now().strftime("%Y%m%d"),
            "FID_PERIOD_DIV_CODE": period
        }
        self.headers["tr_id"] = "FHPUP02120000"
        return await self._send_request("GET", path, params=params, tr_id="FHPUP02120000")

    async def get_investor_trade_by_stock_daily(self, stock_code, input_date=None):
        path = "/uapi/domestic-stock/v1/quotations/investor-trade-by-stock-daily"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": stock_code,
            "FID_INPUT_DATE_1": input_date or datetime.datetime.now().strftime("%Y%m%d"),
            "FID_ORG_ADJ_PRC": "",
            "FID_ETC_CLS_CODE": ""
        }
        self.headers["tr_id"] = "FHPTJ04160001"
        return await self._send_request("GET", path, params=params, tr_id="FHPTJ04160001")

    async def get_hts_top_view(self):
        path = "/uapi/domestic-stock/v1/ranking/hts-top-view"
        self.headers["tr_id"] = "HHMCM000100C0"
        return await self._send_request("GET", path, params={}, tr_id="HHMCM000100C0")

    async def get_top_interest_stocks(self, start_rank="1"):
        path = "/uapi/domestic-stock/v1/ranking/top-interest-stock"
        params = {
            "FID_INPUT_ISCD_2": "000000",
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_COND_SCR_DIV_CODE": "20180",
            "FID_INPUT_ISCD": "0000",
            "FID_TRGT_CLS_CODE": "0",
            "FID_TRGT_EXLS_CLS_CODE": "0",
            "FID_INPUT_PRICE_1": "",
            "FID_INPUT_PRICE_2": "",
            "FID_VOL_CNT": "",
            "FID_DIV_CLS_CODE": "0",
            "FID_INPUT_CNT_1": str(start_rank)
        }
        self.headers["tr_id"] = "FHPST01800000"
        return await self._send_request("GET", path, params=params, tr_id="FHPST01800000")

    async def get_fluctuation_rank(self, count="100"):
        path = "/uapi/domestic-stock/v1/ranking/fluctuation"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_COND_SCR_DIV_CODE": "20170",
            "FID_INPUT_ISCD": "0000",
            "FID_RANK_SORT_CLS_CODE": "0",
            "FID_INPUT_CNT_1": str(count),
            "FID_PRC_CLS_CODE": "0",
            "FID_INPUT_PRICE_1": "0",
            "FID_INPUT_PRICE_2": "1000000",
            "FID_VOL_CNT": "10000",
            "FID_TRGT_CLS_CODE": "0",
            "FID_TRGT_EXLS_CLS_CODE": "0",
            "FID_DIV_CLS_CODE": "0",
            "FID_RSFL_RATE1": "0",
            "FID_RSFL_RATE2": "30"
        }
        self.headers["tr_id"] = "FHPST01700000"
        return await self._send_request("GET", path, params=params, tr_id="FHPST01700000")

    async def get_domestic_balance(self):
        path = "/uapi/domestic-stock/v1/trading/inquire-balance"
        params = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_code,
            "AFHR_FLPR_YN": "N",
            "OFL_YN": "",
            "INQR_DVSN": "02",
            "UNPR_DVSN": "01",
            "FUND_STTL_ICLD_YN": "N",
            "FNCG_AMT_AUTO_RDPT_YN": "N",
            "PRCS_DVSN": "01",
            "CTX_AREA_FK100": "",
            "CTX_AREA_NK100": ""
        }
        self.headers["tr_id"] = "TTTC8434R"
        return await self._send_request("GET", path, params=params, tr_id="TTTC8434R")

    async def get_buyable_cash(self, stock_code, order_price=0, order_type="01"):
        path = "/uapi/domestic-stock/v1/trading/inquire-psbl-order"
        params = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_code,
            "PDNO": stock_code,
            "ORD_UNPR": str(int(order_price or 0)),
            "ORD_DVSN": order_type,
            "CMA_EVLU_AMT_ICLD_YN": "Y",
            "OVRS_ICLD_YN": "N"
        }
        self.headers["tr_id"] = "TTTC8908R"
        return await self._send_request("GET", path, params=params, tr_id="TTTC8908R")

    async def place_domestic_cash_order(self, stock_code, quantity, price, side="buy", order_type="00"):
        path = "/uapi/domestic-stock/v1/trading/order-cash"
        tr_id = "TTTC0802U" if side == "buy" else "TTTC0801U"
        data = {
            "CANO": self.cano,
            "ACNT_PRDT_CD": self.acnt_prdt_code,
            "PDNO": stock_code,
            "ORD_DVSN": order_type,
            "ORD_QTY": str(int(quantity)),
            "ORD_UNPR": str(int(price))
        }
        self.headers["tr_id"] = tr_id
        return await self._send_request("POST", path, data=data, tr_id=tr_id, use_hashkey=True)

    async def get_orderbook_snapshot(self, stock_code):
        path = "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn"
        params = {
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": stock_code
        }
        self.headers["tr_id"] = "FHKST01010200"
        return await self._send_request("GET", path, params=params, tr_id="FHKST01010200")

    async def connect_websocket(self):
        try:
            self.ws = await websockets.connect(self.real_url, ping_interval=None)
            print("WebSocket 연결 성공")
            asyncio.create_task(self._receive_real_data())
            return True
        except Exception as e:
            print(f"WebSocket 연결 실패: {e}")
            return False

    async def _receive_real_data(self):
        while True:
            try:
                data = await self.ws.recv()
                parsed_data = self._parse_realtime_message(data)
                await self.real_data_queue.put(parsed_data)
            except websockets.exceptions.ConnectionClosed: # type: ignore
                print("WebSocket 연결 종료")
                break
            except Exception as e:
                print(f"실시간 데이터 수신 오류: {e}")
                break

    def _parse_realtime_message(self, data):
        if isinstance(data, bytes):
            data = data.decode("utf-8", errors="replace")

        try:
            return json.loads(data)
        except (TypeError, json.JSONDecodeError):
            pass

        if not isinstance(data, str):
            return {"type": "unknown", "raw": data}

        parts = data.split("|", 3)
        if len(parts) < 4:
            return {"type": "raw", "raw": data}

        tr_id = parts[1]
        fields = parts[3].split("^")
        if tr_id == "H0STCNT0":
            return self._parse_realtime_stock_price(fields, data)
        if tr_id == "H0STASP0":
            return self._parse_realtime_orderbook(fields, data)

        return {
            "type": "realtime",
            "tr_id": tr_id,
            "raw_fields": fields,
            "raw": data
        }

    def _parse_realtime_stock_price(self, fields, raw):
        return {
            "type": "tick",
            "tr_id": "H0STCNT0",
            "stock_code": fields[0] if len(fields) > 0 else None,
            "time": fields[1] if len(fields) > 1 else None,
            "price": self._to_number(fields[2] if len(fields) > 2 else None),
            "change_sign": fields[3] if len(fields) > 3 else None,
            "change": self._to_number(fields[4] if len(fields) > 4 else None),
            "change_rate": self._to_number(fields[5] if len(fields) > 5 else None),
            "weighted_avg_price": self._to_number(fields[6] if len(fields) > 6 else None),
            "open_price": self._to_number(fields[7] if len(fields) > 7 else None),
            "high_price": self._to_number(fields[8] if len(fields) > 8 else None),
            "low_price": self._to_number(fields[9] if len(fields) > 9 else None),
            "ask_price_1": self._to_number(fields[10] if len(fields) > 10 else None),
            "bid_price_1": self._to_number(fields[11] if len(fields) > 11 else None),
            "volume": self._to_number(fields[12] if len(fields) > 12 else None),
            "accumulated_volume": self._to_number(fields[13] if len(fields) > 13 else None),
            "accumulated_trading_value": self._to_number(fields[14] if len(fields) > 14 else None),
            "sell_execution_count": self._to_number(fields[15] if len(fields) > 15 else None),
            "buy_execution_count": self._to_number(fields[16] if len(fields) > 16 else None),
            "net_buy_execution_count": self._to_number(fields[17] if len(fields) > 17 else None),
            "day_trade_strength": self._to_number(fields[18] if len(fields) > 18 else None),
            "total_sell_qty": self._to_number(fields[19] if len(fields) > 19 else None),
            "total_buy_qty": self._to_number(fields[20] if len(fields) > 20 else None),
            "execution_type": fields[21] if len(fields) > 21 else None,
            "buy_ratio": self._to_number(fields[22] if len(fields) > 22 else None),
            "prev_volume_rate": self._to_number(fields[23] if len(fields) > 23 else None),
            "turnover_rate": self._to_number(fields[40] if len(fields) > 40 else None),
            "same_time_prev_accumulated_volume": self._to_number(fields[41] if len(fields) > 41 else None),
            "same_time_prev_volume_rate": self._to_number(fields[42] if len(fields) > 42 else None),
            "raw_fields": fields,
            "raw": raw
        }

    def _parse_realtime_orderbook(self, fields, raw):
        ask_prices = [self._to_number(fields[3 + i * 2]) for i in range(10) if len(fields) > 3 + i * 2]
        bid_prices = [self._to_number(fields[4 + i * 2]) for i in range(10) if len(fields) > 4 + i * 2]
        ask_sizes = [self._to_number(fields[23 + i * 2]) for i in range(10) if len(fields) > 23 + i * 2]
        bid_sizes = [self._to_number(fields[24 + i * 2]) for i in range(10) if len(fields) > 24 + i * 2]

        total_ask_size = self._to_number(fields[43] if len(fields) > 43 else None)
        total_bid_size = self._to_number(fields[44] if len(fields) > 44 else None)
        if total_ask_size is None:
            total_ask_size = sum(size for size in ask_sizes if size is not None)
        if total_bid_size is None:
            total_bid_size = sum(size for size in bid_sizes if size is not None)

        return {
            "type": "orderbook",
            "tr_id": "H0STASP0",
            "stock_code": fields[0] if len(fields) > 0 else None,
            "time": fields[1] if len(fields) > 1 else None,
            "ask_prices": ask_prices,
            "bid_prices": bid_prices,
            "ask_sizes": ask_sizes,
            "bid_sizes": bid_sizes,
            "total_ask_size": total_ask_size,
            "total_bid_size": total_bid_size,
            "raw_fields": fields,
            "raw": raw
        }

    async def subscribe_realtime_stock_price(self, stock_code):
        # 실시간 주식 체결가 구독 (TR_ID: H0STCNT0)
        header = {
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "custtype": "P",
            "tr_type": "1", # 구독
            "content-type": "json"
        }
        body = {
            "input": {
                "tr_id": "H0STCNT0",
                "tr_key": stock_code
            }
        }
        await self.ws.send(json.dumps({"header": header, "body": body}))
        print(f"실시간 주식 체결가 구독 요청: {stock_code}")

    async def subscribe_realtime_orderbook(self, stock_code):
        header = {
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "custtype": "P",
            "tr_type": "1",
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

    async def get_real_data(self):
        return await self.real_data_queue.get()

async def main():
    kis_api = KISAPI()
    await kis_api.get_access_token()

    if kis_api.access_token:
        # 현재가 조회 예시
        price_data = await kis_api.get_current_price("005930") # 삼성전자
        print("삼성전자 현재가:", price_data)

        # 일봉 데이터 조회 예시
        import datetime
        today = datetime.date.today().strftime("%Y%m%d")
        one_month_ago = (datetime.date.today() - datetime.timedelta(days=30)).strftime("%Y%m%d")
        daily_data = await kis_api.get_daily_ohlcv("005930", one_month_ago, today)
        print("삼성전자 일봉 데이터 (일부):")
        if daily_data and daily_data.get("output2"):
            for i, item in enumerate(daily_data["output2"]):
                if i >= 5: break
                print(item)

        # 실시간 데이터 구독 예시
        await kis_api.connect_websocket()
        await kis_api.subscribe_realtime_stock_price("005930")

        print("실시간 데이터 수신 대기 중...")
        for _ in range(3): # 3개 데이터 수신 후 종료
            real_data = await kis_api.get_real_data()
            print("수신된 실시간 데이터:", real_data)

if __name__ == "__main__":
    asyncio.run(main())
