import asyncio
import os
from dotenv import load_dotenv
import pandas as pd
from indicators import calculate_ichimoku
import json
import datetime
import re
from collections import defaultdict, deque
from pathlib import Path

from kis_api import KISAPI

load_dotenv()

LOG_DIR = Path(os.getenv("TRADING_LOG_DIR", "logs"))

def to_float(value, default=None):
    try:
        if value in (None, ""):
            return default
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return default

def append_jsonl(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")

def hold_signal(target_stock=None, price=0, reason="관망", metrics=None):
    return {
        "signal": "hold",
        "target_stock": target_stock,
        "price": price,
        "reason": reason,
        "metrics": metrics or {},
        "timestamp": datetime.datetime.now().isoformat()
    }

# --- Agent Definitions ---
class ScouterAgent:
    def __init__(self, kis_api):
        self.kis = kis_api
        self.subscribed_stocks = []
        self.price_history = defaultdict(lambda: deque(maxlen=120))
        self.volume_history = defaultdict(lambda: deque(maxlen=120))
        self.execution_history = defaultdict(lambda: deque(maxlen=60))
        self.obi_history = defaultdict(lambda: deque(maxlen=60))
        self.orderbook_depth_history = defaultdict(lambda: deque(maxlen=30))
        self.latest_market_state = {}
        print("Scouter Agent 초기화")

    async def subscribe_realtime_data(self, stock_code):
        if stock_code not in self.subscribed_stocks:
            await self.kis.subscribe_realtime_stock_price(stock_code)
            await self.kis.subscribe_realtime_orderbook(stock_code)
            self.subscribed_stocks.append(stock_code)
            print(f"Scouter Agent: {stock_code} 실시간 체결/호가 데이터 구독 요청.")

    async def run(self):
        # 실시간 데이터 수신 및 초기 필터링 로직
        # 웹소켓을 통해 데이터가 들어오면 처리
        try:
            real_data = await asyncio.wait_for(self.kis.real_data_queue.get(), timeout=1.0) # 1초 대기
            if isinstance(real_data, dict) and real_data.get("header", {}).get("tr_id") == "PINGPONG":
                return {"type": "heartbeat"}
            if not isinstance(real_data, dict):
                return {"type": "raw", "data": real_data}

            if real_data.get("type") == "tick" or real_data.get("tr_id") == "H0STCNT0":
                return self._handle_tick(real_data)
            if real_data.get("type") == "orderbook" or real_data.get("tr_id") == "H0STASP0":
                return self._handle_orderbook(real_data)

            print(f"Scouter Agent: 실시간 데이터 수신 - {real_data}")
            return {"type": "realtime", "data": real_data, "should_escalate": False}
        except asyncio.TimeoutError:
            # print("Scouter Agent: 실시간 데이터 대기 중...")
            return {"type": "heartbeat"}
        except Exception as e:
            print(f"Scouter Agent 오류: {e}")
            return {"type": "error", "message": str(e)}

    def _handle_tick(self, tick):
        received_at = datetime.datetime.now().isoformat()
        stock_code = tick.get("stock_code")
        price = to_float(tick.get("price"))
        volume = to_float(tick.get("volume"), 0) or 0
        day_trade_strength = to_float(tick.get("day_trade_strength"))
        total_buy_qty = to_float(tick.get("total_buy_qty"))
        total_sell_qty = to_float(tick.get("total_sell_qty"))

        if stock_code and price:
            prices = self.price_history[stock_code]
            previous_price = prices[-1] if prices else price
            prices.append(price)
            self.volume_history[stock_code].append(volume)
            self.execution_history[stock_code].append({
                "total_buy_qty": total_buy_qty,
                "total_sell_qty": total_sell_qty,
                "volume": volume,
                "price": price,
                "day_trade_strength": day_trade_strength,
                "received_at": received_at
            })
        else:
            previous_price = price

        price_change_pct = 0
        if previous_price:
            price_change_pct = ((price - previous_price) / previous_price) * 100

        avg_volume = self._average(self.volume_history[stock_code]) if stock_code else 0
        volume_surge = bool(avg_volume and volume > avg_volume * 3 and volume > 0)
        instant_trade_strength = self._instant_trade_strength(stock_code)
        instant_sell_strength = self._instant_sell_strength(stock_code)
        instant_trade_volume = self._recent_volume(stock_code)
        instant_volume_rate = self._instant_volume_rate(stock_code)
        short_price_change_pct = self._short_price_change_pct(stock_code)
        dynamic_support = self._estimate_dynamic_support(stock_code)
        should_escalate = (
            abs(price_change_pct) >= 1.2 or
            volume_surge or
            (instant_trade_strength is not None and instant_trade_strength >= 150) or
            (instant_sell_strength is not None and instant_sell_strength >= 170)
        )

        market_data = {
            "type": "tick",
            "stock_code": stock_code,
            "price": price,
            "volume": volume,
            "accumulated_volume": tick.get("accumulated_volume"),
            "accumulated_trading_value": tick.get("accumulated_trading_value"),
            "prev_volume_rate": tick.get("prev_volume_rate"),
            "same_time_prev_accumulated_volume": tick.get("same_time_prev_accumulated_volume"),
            "same_time_prev_volume_rate": tick.get("same_time_prev_volume_rate"),
            "turnover_rate": tick.get("turnover_rate"),
            "open_price": tick.get("open_price"),
            "high_price": tick.get("high_price"),
            "low_price": tick.get("low_price"),
            "weighted_avg_price": tick.get("weighted_avg_price"),
            "day_trade_strength": day_trade_strength,
            "instant_trade_strength": instant_trade_strength,
            "instant_sell_strength": instant_sell_strength,
            "instant_trade_volume": instant_trade_volume,
            "instant_volume_rate": instant_volume_rate,
            "total_buy_qty": total_buy_qty,
            "total_sell_qty": total_sell_qty,
            "best_ask_price": to_float(tick.get("ask_price_1")),
            "best_bid_price": to_float(tick.get("bid_price_1")),
            "price_change_pct": price_change_pct,
            "short_price_change_pct": short_price_change_pct,
            "volume_surge": volume_surge,
            "dynamic_support": dynamic_support,
            "should_escalate": should_escalate,
            "last_tick_at": received_at,
            "received_at": received_at,
            "raw": tick
        }
        if stock_code:
            self.latest_market_state[stock_code] = {**self.latest_market_state.get(stock_code, {}), **market_data}
            return self.latest_market_state[stock_code]
        return market_data

    def _instant_trade_strength(self, stock_code, window=20):
        buy_delta, sell_delta = self._instant_flow_delta(stock_code, window)
        if buy_delta is None or sell_delta is None:
            return None
        if sell_delta == 0:
            return 999.0 if buy_delta > 0 else None
        return round((buy_delta / sell_delta) * 100, 2)

    def _instant_sell_strength(self, stock_code, window=20):
        buy_delta, sell_delta = self._instant_flow_delta(stock_code, window)
        if buy_delta is None or sell_delta is None:
            return None
        if buy_delta == 0:
            return 999.0 if sell_delta > 0 else None
        return round((sell_delta / buy_delta) * 100, 2)

    def _instant_flow_delta(self, stock_code, window=20):
        if not stock_code:
            return None, None

        points = [
            item for item in list(self.execution_history[stock_code])[-window:]
            if item.get("total_buy_qty") is not None and item.get("total_sell_qty") is not None
        ]
        if len(points) < 2:
            return None, None

        buy_delta = points[-1]["total_buy_qty"] - points[0]["total_buy_qty"]
        sell_delta = points[-1]["total_sell_qty"] - points[0]["total_sell_qty"]
        if buy_delta < 0 or sell_delta < 0:
            return None, None
        return buy_delta, sell_delta

    def _recent_volume(self, stock_code, window=20):
        if not stock_code:
            return 0
        return sum(value for value in list(self.volume_history[stock_code])[-window:] if value is not None)

    def _instant_volume_rate(self, stock_code, recent_window=5, baseline_window=20):
        if not stock_code:
            return None
        volumes = [value for value in list(self.volume_history[stock_code]) if value is not None]
        if len(volumes) < recent_window + 2:
            return None
        recent = sum(volumes[-recent_window:])
        baseline_points = volumes[-(baseline_window + recent_window):-recent_window] or volumes[:-recent_window]
        if not baseline_points:
            return None
        baseline_per_window = (sum(baseline_points) / len(baseline_points)) * recent_window
        if baseline_per_window <= 0:
            return None
        return round(recent / baseline_per_window, 3)

    def _short_price_change_pct(self, stock_code, window=5):
        if not stock_code:
            return 0
        prices = [value for value in list(self.price_history[stock_code]) if value]
        if len(prices) < 2:
            return 0
        base_index = max(0, len(prices) - window - 1)
        base_price = prices[base_index]
        latest_price = prices[-1]
        if not base_price:
            return 0
        return round(((latest_price - base_price) / base_price) * 100, 3)

    def _handle_orderbook(self, orderbook):
        received_at = datetime.datetime.now().isoformat()
        stock_code = orderbook.get("stock_code")
        total_bid_size = to_float(orderbook.get("total_bid_size"), 0) or 0
        total_ask_size = to_float(orderbook.get("total_ask_size"), 0) or 0
        depth_sum = total_bid_size + total_ask_size
        obi = ((total_bid_size - total_ask_size) / depth_sum) if depth_sum else 0

        previous_obi = self.obi_history[stock_code][-1] if stock_code and self.obi_history[stock_code] else obi
        previous_depth = self.orderbook_depth_history[stock_code][-1] if stock_code and self.orderbook_depth_history[stock_code] else {}
        if stock_code:
            self.obi_history[stock_code].append(obi)
            self.orderbook_depth_history[stock_code].append({
                "total_bid_size": total_bid_size,
                "total_ask_size": total_ask_size,
                "received_at": received_at
            })

        obi_delta = obi - previous_obi
        previous_bid_size = to_float(previous_depth.get("total_bid_size"))
        previous_ask_size = to_float(previous_depth.get("total_ask_size"))
        bid_depth_drop_pct = (
            ((previous_bid_size - total_bid_size) / previous_bid_size) * 100
            if previous_bid_size and total_bid_size >= 0 else 0
        )
        ask_depth_growth_pct = (
            ((total_ask_size - previous_ask_size) / previous_ask_size) * 100
            if previous_ask_size and total_ask_size >= 0 else 0
        )
        ask_prices = [to_float(price) for price in orderbook.get("ask_prices", []) if to_float(price)]
        bid_prices = [to_float(price) for price in orderbook.get("bid_prices", []) if to_float(price)]
        best_ask_price = min(ask_prices) if ask_prices else None
        best_bid_price = max(bid_prices) if bid_prices else None
        mid_price = None
        if ask_prices and bid_prices:
            mid_price = (best_ask_price + best_bid_price) / 2
        latest_tick_price = to_float(self.latest_market_state.get(stock_code, {}).get("price")) if stock_code else None
        signal_price = latest_tick_price or mid_price

        dynamic_support = self._estimate_dynamic_support(stock_code)
        bid_ratio = total_bid_size / depth_sum if depth_sum else None
        orderbook_bid_ask_ratio = (total_bid_size / total_ask_size) if total_ask_size else None
        bid_depth_collapse = bool(
            (bid_ratio is not None and bid_ratio <= 0.25) or
            (orderbook_bid_ask_ratio is not None and orderbook_bid_ask_ratio <= 0.35) or
            (bid_depth_drop_pct >= 45 and (bid_ratio is None or bid_ratio <= 0.4))
        )
        should_escalate = (
            bid_ratio is not None and bid_ratio >= 0.8
        ) or abs(obi_delta) >= 0.35 or bid_depth_collapse
        market_data = {
            "type": "orderbook",
            "stock_code": stock_code,
            "price": signal_price,
            "orderbook_mid_price": mid_price,
            "best_ask_price": best_ask_price,
            "best_bid_price": best_bid_price,
            "obi": obi,
            "obi_bid_ratio": bid_ratio,
            "obi_delta": obi_delta,
            "obi_sudden_change": abs(obi_delta) >= 0.35,
            "strong_obi": bool(bid_ratio is not None and bid_ratio >= 0.8),
            "total_bid_size": total_bid_size,
            "total_ask_size": total_ask_size,
            "orderbook_bid_ask_ratio": orderbook_bid_ask_ratio,
            "bid_depth_drop_pct": round(bid_depth_drop_pct, 2),
            "ask_depth_growth_pct": round(ask_depth_growth_pct, 2),
            "bid_depth_collapse": bid_depth_collapse,
            "dynamic_support": dynamic_support,
            "should_escalate": should_escalate,
            "last_orderbook_at": received_at,
            "received_at": received_at,
            "raw": orderbook
        }
        if stock_code:
            self.latest_market_state[stock_code] = {**self.latest_market_state.get(stock_code, {}), **market_data}
            return self.latest_market_state[stock_code]
        return market_data

    def _estimate_dynamic_support(self, stock_code):
        if not stock_code or not self.price_history[stock_code]:
            return None

        prices = list(self.price_history[stock_code])[-40:]
        base_support = min(prices)
        latest_obi = self.obi_history[stock_code][-1] if self.obi_history[stock_code] else 0
        support_adjustment = max(min(latest_obi, 0.4), -0.4) * 0.005
        return round(base_support * (1 + support_adjustment), 2)

    def _average(self, values):
        values = [value for value in values if value is not None]
        return sum(values) / len(values) if values else 0

class AnalystAgent:
    def __init__(self, kis_api):
        self.kis = kis_api
        self.historical_data = {} # 종목별 일봉 데이터를 저장할 딕셔너리
        self.technical_snapshots = {}
        self.last_daily_update_at = {}
        self.daily_update_interval = datetime.timedelta(minutes=5)
        self.investor_snapshots = {}
        self.last_investor_update_at = {}
        self.investor_update_interval = datetime.timedelta(minutes=30)
        print("Analyst Agent 초기화")

    async def run(self, market_data, principles=None):
        # my-stock.md 원칙 및 기술 지표 분석 로직
        if not isinstance(market_data, dict):
            return hold_signal()

        if market_data.get("type") in ("tick", "orderbook", "realtime"):
            stock_code = self._extract_stock_code(market_data)
            price = to_float(market_data.get("price"), 0) or 0
            technical = await self._get_technical_snapshot(stock_code, price)
            trade_signal = self._run_local_analysis(market_data, technical, principles or {})
            self._record_reasoning_log(trade_signal, market_data, technical, principles or {})
            return trade_signal
        elif market_data.get("type") == "heartbeat":
            # 주기적인 TR 요청 (예: 일봉 데이터 업데이트 및 일목균형표 계산)
            # print("Analyst Agent: 주기적 TR 요청 준비...")
            # 예시: 삼성전자 일봉 데이터 요청 (실제는 감시 종목 전체)
            stock_code = "005930" # 예시 종목 코드
            await self._get_technical_snapshot(stock_code)
            return hold_signal(stock_code, reason="heartbeat: 기술 지표 캐시 점검")

        return hold_signal()

    def _extract_stock_code(self, market_data):
        if market_data.get("stock_code"):
            return market_data.get("stock_code")

        data = market_data.get("data") or {}
        if isinstance(data, dict):
            realtime_stock = data.get("H0STCNT0") or {}
            if isinstance(realtime_stock, dict):
                return data.get("tr_key") or realtime_stock.get("fid_input_iscd")
            return data.get("stock_code") or data.get("tr_key")
        return None

    async def _get_technical_snapshot(self, stock_code, fallback_price=None):
        if not stock_code:
            return {}

        now = datetime.datetime.now()
        last_updated_at = self.last_daily_update_at.get(stock_code)
        if last_updated_at and now - last_updated_at < self.daily_update_interval:
            return self.technical_snapshots.get(stock_code, {})

        today = datetime.date.today().strftime("%Y%m%d")
        lookback_start = (datetime.date.today() - datetime.timedelta(days=120)).strftime("%Y%m%d")
        daily_data_raw = await self.kis.get_daily_ohlcv(stock_code, lookback_start, today)
        self.last_daily_update_at[stock_code] = now

        if not daily_data_raw or not daily_data_raw.get("output2"):
            return self.technical_snapshots.get(stock_code, {"close": fallback_price})

        df = pd.DataFrame(daily_data_raw["output2"])
        df = df.rename(columns={
            "stck_bsop_date": "Date",
            "stck_oprc": "Open",
            "stck_hgpr": "High",
            "stck_lwpr": "Low",
            "stck_clpr": "Close",
            "acml_vol": "Volume"
        })
        df["Date"] = pd.to_datetime(df["Date"])
        df = df.set_index("Date").sort_index()
        df = df.apply(pd.to_numeric, errors='coerce')

        ichimoku_df = calculate_ichimoku(df.copy())
        self.historical_data[stock_code] = ichimoku_df
        investor_snapshot = await self._get_investor_snapshot(stock_code)
        snapshot = self._build_technical_snapshot(ichimoku_df, fallback_price, investor_snapshot)
        self.technical_snapshots[stock_code] = snapshot
        print(f"Analyst Agent: {stock_code} 일봉 데이터 및 일목균형표 업데이트 완료.")
        return snapshot

    async def _get_investor_snapshot(self, stock_code):
        if not stock_code:
            return {}

        now = datetime.datetime.now()
        last_updated_at = self.last_investor_update_at.get(stock_code)
        if last_updated_at and now - last_updated_at < self.investor_update_interval:
            return self.investor_snapshots.get(stock_code, {})

        self.last_investor_update_at[stock_code] = now
        try:
            raw = await self.kis.get_investor_trade_by_stock_daily(
                stock_code,
                datetime.date.today().strftime("%Y%m%d")
            )
            snapshot = self._investor_flow_snapshot(raw)
        except Exception as e:
            snapshot = {"investor_flow_error": str(e)}

        self.investor_snapshots[stock_code] = snapshot
        return snapshot

    def _build_technical_snapshot(self, df, fallback_price=None, investor_snapshot=None):
        if df.empty:
            return {"close": fallback_price}

        last = df.dropna(how="all").iloc[-1]
        close = to_float(last.get("Close"), fallback_price)
        conversion_line = to_float(last.get("conversion_line"))
        base_line = to_float(last.get("base_line"))
        leading_span_1 = to_float(last.get("leading_span_1"))
        leading_span_2 = to_float(last.get("leading_span_2"))
        recent_low = to_float(df["Low"].tail(20).min())
        recent_high = to_float(df["High"].tail(20).max())
        prev_close = to_float(df["Close"].iloc[-2]) if len(df) >= 2 else None
        ma5 = to_float(df["Close"].rolling(5).mean().iloc[-1])
        ma20 = to_float(df["Close"].rolling(20).mean().iloc[-1])
        ma60 = to_float(df["Close"].rolling(60).mean().iloc[-1])
        latest_volume = to_float(df["Volume"].iloc[-1], 0) or 0
        avg_volume20 = to_float(df["Volume"].tail(20).mean(), 0) or 0
        avg_trading_value20 = to_float((df["Close"] * df["Volume"]).tail(20).mean(), 0) or 0
        latest_trading_value = close * latest_volume if close and latest_volume else None
        mfi = self._mfi(df)
        volume_profile = self._volume_profile_snapshot(df)
        resistance_level = recent_high
        bearish_warning = self._bearish_warning_snapshot(df)

        support_candidates = [
            value for value in [base_line, leading_span_1, leading_span_2, recent_low]
            if value is not None and close is not None and value <= close
        ]
        support_level = max(support_candidates) if support_candidates else recent_low
        cloud_top = max(value for value in [leading_span_1, leading_span_2] if value is not None) if leading_span_1 and leading_span_2 else None
        cloud_bottom = min(value for value in [leading_span_1, leading_span_2] if value is not None) if leading_span_1 and leading_span_2 else None

        support_distance_pct = None
        if close and support_level:
            support_distance_pct = ((close - support_level) / support_level) * 100
        gap_pct = ((close - prev_close) / prev_close * 100) if close and prev_close else None
        volume_growth_rate = (latest_volume / avg_volume20) if avg_volume20 else None

        trend = "unknown"
        if close and cloud_top and close > cloud_top and conversion_line and base_line and conversion_line >= base_line:
            trend = "uptrend"
        elif close and cloud_bottom and close < cloud_bottom:
            trend = "correction"
        elif close and base_line and close >= base_line:
            trend = "recovering"

        return {
            "close": close,
            "conversion_line": conversion_line,
            "base_line": base_line,
            "leading_span_1": leading_span_1,
            "leading_span_2": leading_span_2,
            "recent_low": recent_low,
            "recent_high": recent_high,
            "resistance_level": resistance_level,
            "support_level": support_level,
            "cloud_top": cloud_top,
            "cloud_bottom": cloud_bottom,
            "support_distance_pct": support_distance_pct,
            "prev_close": prev_close,
            "gap_pct": gap_pct,
            "ma5": ma5,
            "ma20": ma20,
            "ma60": ma60,
            "ma5_distance_pct": ((close - ma5) / ma5 * 100) if close and ma5 else None,
            "ma20_distance_pct": ((close - ma20) / ma20 * 100) if close and ma20 else None,
            "ma60_distance_pct": ((close - ma60) / ma60 * 100) if close and ma60 else None,
            "latest_volume": latest_volume,
            "avg_volume20": avg_volume20,
            "volume_growth_rate": round(volume_growth_rate, 3) if volume_growth_rate is not None else None,
            "trading_value": latest_trading_value,
            "avg_trading_value20": avg_trading_value20,
            "trading_value_growth_rate": round(latest_trading_value / avg_trading_value20, 3) if latest_trading_value and avg_trading_value20 else None,
            "mfi14": mfi,
            "trend": trend,
            **volume_profile,
            **(investor_snapshot or {}),
            **bearish_warning
        }

    def _bearish_warning_snapshot(self, df):
        close = df["Close"].apply(to_float).dropna()
        volume = df["Volume"].apply(to_float).fillna(0)
        if len(close) < 20:
            return {
                "sell_warning_active": False,
                "volume_divergence": False,
                "obv_divergence": False,
                "rsi_divergence": False,
                "rsi14": None,
                "obv": None
            }

        rsi = self._rsi(close)
        obv = self._obv(close, volume.reindex(close.index).fillna(0))
        latest_close = to_float(close.iloc[-1])
        latest_volume = to_float(volume.reindex(close.index).fillna(0).iloc[-1], 0) or 0
        recent_high = to_float(close.tail(20).max())
        avg_volume20 = to_float(volume.reindex(close.index).fillna(0).tail(20).mean(), 0) or 0
        near_high = bool(latest_close and recent_high and latest_close >= recent_high * 0.97)
        volume_divergence = bool(near_high and avg_volume20 and latest_volume < avg_volume20 * 0.8)

        previous_window = close.iloc[-60:-10] if len(close) >= 70 else close.iloc[:-10]
        recent_window = close.iloc[-10:]
        obv_divergence = False
        rsi_divergence = False
        if not previous_window.empty and not recent_window.empty:
            previous_peak_at = previous_window.idxmax()
            recent_peak_at = recent_window.idxmax()
            previous_peak = to_float(close.loc[previous_peak_at])
            recent_peak = to_float(close.loc[recent_peak_at])
            previous_obv = to_float(obv.loc[previous_peak_at]) if previous_peak_at in obv.index else None
            recent_obv = to_float(obv.loc[recent_peak_at]) if recent_peak_at in obv.index else None
            previous_rsi = to_float(rsi.loc[previous_peak_at]) if previous_peak_at in rsi.index else None
            recent_rsi = to_float(rsi.loc[recent_peak_at]) if recent_peak_at in rsi.index else None
            price_retested_high = bool(previous_peak and recent_peak and recent_peak >= previous_peak * 0.98)
            obv_divergence = bool(price_retested_high and previous_obv is not None and recent_obv is not None and recent_obv < previous_obv)
            rsi_divergence = bool(price_retested_high and previous_rsi is not None and recent_rsi is not None and recent_rsi <= previous_rsi - 5)

        return {
            "sell_warning_active": bool(volume_divergence or obv_divergence or rsi_divergence),
            "volume_divergence": volume_divergence,
            "obv_divergence": obv_divergence,
            "rsi_divergence": rsi_divergence,
            "rsi14": round(to_float(rsi.iloc[-1]) or 0, 2) if not rsi.empty and to_float(rsi.iloc[-1]) is not None else None,
            "obv": to_float(obv.iloc[-1]) if not obv.empty else None
        }

    def _rsi(self, series, period=14):
        delta = series.diff()
        gain = delta.where(delta > 0, 0).rolling(period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(period).mean()
        rs = gain / loss.replace(0, pd.NA)
        return 100 - (100 / (1 + rs))

    def _obv(self, close, volume):
        direction = close.diff().fillna(0).apply(lambda value: 1 if value > 0 else (-1 if value < 0 else 0))
        return (direction * volume).cumsum()

    def _mfi(self, df, period=14):
        if len(df) < period + 1:
            return None
        high = df["High"].apply(to_float)
        low = df["Low"].apply(to_float)
        close = df["Close"].apply(to_float)
        volume = df["Volume"].apply(to_float).fillna(0)
        typical = (high + low + close) / 3
        money_flow = typical * volume
        positive = money_flow.where(typical.diff() > 0, 0).rolling(period).sum()
        negative = money_flow.where(typical.diff() < 0, 0).abs().rolling(period).sum()
        latest_positive = to_float(positive.iloc[-1], 0) or 0
        latest_negative = to_float(negative.iloc[-1], 0) or 0
        if latest_negative == 0:
            return 100.0 if latest_positive > 0 else None
        mfi = 100 - (100 / (1 + latest_positive / latest_negative))
        return round(mfi, 2)

    def _volume_profile_snapshot(self, df, lookback=60, bins=12):
        window = df.tail(lookback).copy()
        if window.empty:
            return {}
        typical = ((window["High"] + window["Low"] + window["Close"]) / 3).apply(to_float)
        volume = window["Volume"].apply(to_float).fillna(0)
        latest_close = to_float(window["Close"].iloc[-1])
        price_min = to_float(typical.min())
        price_max = to_float(typical.max())
        total_volume = to_float(volume.sum(), 0) or 0
        if not latest_close or not price_min or not price_max or price_max <= price_min or not total_volume:
            return {}

        bin_width = (price_max - price_min) / bins
        volume_by_bin = {}
        for price, vol in zip(typical, volume):
            if price is None:
                continue
            index = min(bins - 1, max(0, int((price - price_min) / bin_width)))
            volume_by_bin[index] = volume_by_bin.get(index, 0) + (vol or 0)

        if not volume_by_bin:
            return {}

        max_bin = max(volume_by_bin, key=volume_by_bin.get)
        low = price_min + max_bin * bin_width
        high = low + bin_width
        center = (low + high) / 2
        if latest_close > high:
            role = "support"
        elif latest_close < low:
            role = "resistance"
        else:
            role = "inside"
        return {
            "volume_profile_price_low": round(low, 2),
            "volume_profile_price_high": round(high, 2),
            "volume_profile_price_center": round(center, 2),
            "volume_profile_role": role,
            "volume_profile_distance_pct": round(((latest_close - center) / center) * 100, 2) if center else None,
            "volume_profile_share": round(volume_by_bin[max_bin] / total_volume, 3)
        }

    def _investor_flow_snapshot(self, raw):
        rows = []
        if isinstance(raw, dict):
            for key in ("output", "output1", "output2"):
                value = raw.get(key)
                if isinstance(value, list):
                    rows.extend(item for item in value if isinstance(item, dict))
                elif isinstance(value, dict):
                    rows.append(value)

        if not rows:
            return {
                "investor_flow_available": False,
                "investor_flow_message": raw.get("msg1") if isinstance(raw, dict) else None
            }

        def row_value(row, *keys):
            for key in keys:
                if key in row:
                    return to_float(row.get(key), 0) or 0
            return 0

        daily = rows[0]
        foreign_daily = row_value(daily, "frgn_ntby_qty", "frgn_ntby_tr_pbmn", "frgn_ntby_tr_vol", "frgn_ntby_qty_icdc")
        institution_daily = row_value(daily, "orgn_ntby_qty", "orgn_ntby_tr_pbmn", "orgn_ntby_tr_vol", "orgn_ntby_qty_icdc")
        individual_daily = row_value(daily, "prsn_ntby_qty", "prsn_ntby_tr_pbmn", "prsn_ntby_tr_vol", "prsn_ntby_qty_icdc")
        pension_daily = row_value(daily, "nps_ntby_qty", "fund_ntby_qty", "etc_orgt_ntby_qty")
        trust_daily = row_value(daily, "ivtr_ntby_qty", "invtrt_ntby_qty", "investment_trust_ntby_qty")

        recent = rows[:10]
        institution_series = [row_value(row, "orgn_ntby_qty", "orgn_ntby_tr_pbmn", "orgn_ntby_tr_vol", "orgn_ntby_qty_icdc") for row in recent]
        foreign_series = [row_value(row, "frgn_ntby_qty", "frgn_ntby_tr_pbmn", "frgn_ntby_tr_vol", "frgn_ntby_qty_icdc") for row in recent]
        return {
            "investor_flow_available": True,
            "foreign_net_buy": foreign_daily,
            "institution_net_buy": institution_daily,
            "individual_net_buy": individual_daily,
            "pension_net_buy": pension_daily,
            "trust_net_buy": trust_daily,
            "foreign_institution_double_buy": bool(foreign_daily > 0 and institution_daily > 0),
            "institution_consecutive_buy_days": self._positive_streak(institution_series),
            "foreign_consecutive_buy_days": self._positive_streak(foreign_series),
            "institution_recent_net_sum": sum(institution_series),
            "foreign_recent_net_sum": sum(foreign_series),
        }

    def _positive_streak(self, values):
        streak = 0
        for value in values:
            if value and value > 0:
                streak += 1
            else:
                break
        return streak

    def _run_local_analysis(self, market_data, technical, principles):
        stock_code = self._extract_stock_code(market_data)
        price = to_float(market_data.get("price")) or to_float(technical.get("close"), 0) or 0
        dynamic_support = to_float(market_data.get("dynamic_support"))
        support_level = to_float(technical.get("support_level")) or dynamic_support
        resistance_level = to_float(technical.get("resistance_level")) or to_float(technical.get("recent_high"))
        obi = to_float(market_data.get("obi"), 0) or 0
        obi_bid_ratio = to_float(market_data.get("obi_bid_ratio"))
        instant_trade_strength = to_float(market_data.get("instant_trade_strength"))
        instant_sell_strength = to_float(market_data.get("instant_sell_strength"))
        day_trade_strength = to_float(market_data.get("day_trade_strength"))
        instant_trade_volume = to_float(market_data.get("instant_trade_volume"), 0) or 0
        instant_volume_rate = to_float(market_data.get("instant_volume_rate"))
        best_ask_price = to_float(market_data.get("best_ask_price"))
        best_bid_price = to_float(market_data.get("best_bid_price"))
        price_change_pct = to_float(market_data.get("price_change_pct"), 0) or 0
        short_price_change_pct = to_float(market_data.get("short_price_change_pct"), 0) or 0
        volume_surge = bool(market_data.get("volume_surge"))
        should_escalate = bool(market_data.get("should_escalate"))
        total_bid_size = to_float(market_data.get("total_bid_size"))
        total_ask_size = to_float(market_data.get("total_ask_size"))
        orderbook_bid_ask_ratio = to_float(market_data.get("orderbook_bid_ask_ratio"))
        if orderbook_bid_ask_ratio is None and total_bid_size and total_ask_size:
            orderbook_bid_ask_ratio = total_bid_size / total_ask_size
        bid_depth_drop_pct = to_float(market_data.get("bid_depth_drop_pct"), 0) or 0
        ask_depth_growth_pct = to_float(market_data.get("ask_depth_growth_pct"), 0) or 0
        prev_volume_rate = to_float(market_data.get("prev_volume_rate"))
        same_time_prev_volume_rate = to_float(market_data.get("same_time_prev_volume_rate"))
        trading_value_growth_rate = to_float(market_data.get("trading_value_growth_rate")) or to_float(technical.get("trading_value_growth_rate"))
        watch_context = market_data.get("watch_context") if isinstance(market_data.get("watch_context"), dict) else {}
        source_tags = watch_context.get("source_tags") or []
        analysis_scores = watch_context.get("analysis_scores") if isinstance(watch_context.get("analysis_scores"), dict) else {}
        factor_snapshot = watch_context.get("factor_snapshot") if isinstance(watch_context.get("factor_snapshot"), dict) else {}
        watch_buy_point = to_float(watch_context.get("buy_point"))
        watch_lower_bound = to_float(watch_context.get("watch_lower_bound"))
        watch_upper_bound = to_float(watch_context.get("watch_upper_bound"))
        if watch_buy_point:
            support_level = watch_buy_point
            watch_lower_bound = watch_lower_bound or watch_buy_point * 0.9
            watch_upper_bound = watch_upper_bound or watch_buy_point * 1.08

        support_distance_pct = None
        if price and support_level:
            support_distance_pct = ((price - support_level) / support_level) * 100

        if watch_lower_bound and watch_upper_bound and price:
            support_confirmed = watch_lower_bound <= price <= watch_upper_bound
        else:
            support_confirmed = (
                support_level is not None and
                support_distance_pct is not None and
                -10.0 <= support_distance_pct <= 8.0
            )
        chasing_risk = bool(support_distance_pct is not None and support_distance_pct > 8.0)
        trend = technical.get("trend", "unknown")
        strong_instant_strength = bool(instant_trade_strength is not None and instant_trade_strength >= 150)
        day_strength_ok = bool(day_trade_strength is not None and day_trade_strength >= 95)
        instant_200_day_90_ok = bool(
            instant_trade_strength is not None and
            instant_trade_strength >= 200 and
            day_trade_strength is not None and
            day_trade_strength >= 90
        )
        strong_obi = bool(obi_bid_ratio is not None and obi_bid_ratio >= 0.8)
        buy_pressure = bool(strong_instant_strength and (day_strength_ok or instant_200_day_90_ok) and strong_obi)
        sell_warning_active = bool(technical.get("sell_warning_active"))
        volume_divergence = bool(technical.get("volume_divergence"))
        obv_divergence = bool(technical.get("obv_divergence"))
        rsi_divergence = bool(technical.get("rsi_divergence"))
        sell_zone = bool(
            (price and resistance_level and price >= resistance_level * 0.97) or
            (support_distance_pct is not None and support_distance_pct >= 8.0)
        )
        instant_sell_break = bool(instant_trade_strength is not None and instant_trade_strength <= 80)
        day_sell_break = bool(day_trade_strength is not None and day_trade_strength <= 95)
        obi_sell_break = bool(obi_bid_ratio is not None and obi_bid_ratio <= 0.35)
        sell_break_count = sum([instant_sell_break, day_sell_break, obi_sell_break])
        sell_pressure = bool(sell_warning_active and sell_zone and sell_break_count >= 2)
        bid_depth_collapse = bool(
            market_data.get("bid_depth_collapse") or
            (obi_bid_ratio is not None and obi_bid_ratio <= 0.25) or
            (orderbook_bid_ask_ratio is not None and orderbook_bid_ask_ratio <= 0.35) or
            (bid_depth_drop_pct >= 45 and (obi_bid_ratio is None or obi_bid_ratio <= 0.4))
        )
        sell_execution_cascade = bool(
            (instant_trade_strength is not None and instant_trade_strength <= 60) or
            (instant_trade_strength is not None and instant_trade_strength <= 80 and short_price_change_pct <= -0.4) or
            (instant_sell_strength is not None and instant_sell_strength >= 170)
        )
        day_strength_collapse = bool(
            (day_trade_strength is not None and day_trade_strength <= 85) or
            (day_trade_strength is not None and day_trade_strength <= 90 and sell_execution_cascade)
        )
        money_flow_shock = bool(
            volume_surge or
            (instant_volume_rate is not None and instant_volume_rate >= 3.0) or
            (prev_volume_rate is not None and prev_volume_rate >= 300) or
            (same_time_prev_volume_rate is not None and same_time_prev_volume_rate >= 300) or
            (trading_value_growth_rate is not None and trading_value_growth_rate >= 3.0)
        )
        price_air_pocket = bool(price_change_pct <= -1.0 or short_price_change_pct <= -1.2)
        liquidity_emergency_reasons = []
        if sell_execution_cascade:
            liquidity_emergency_reasons.append("매도 순간체결 우위")
        if day_strength_collapse:
            liquidity_emergency_reasons.append("당일 체결강도 붕괴")
        if bid_depth_collapse:
            liquidity_emergency_reasons.append("매수 호가잔량 공백")
        if money_flow_shock:
            liquidity_emergency_reasons.append("거래량/거래대금 급증")
        if price_air_pocket:
            liquidity_emergency_reasons.append("단기 급락")
        liquidity_emergency = bool(
            (sell_execution_cascade and bid_depth_collapse) or
            (sell_execution_cascade and day_strength_collapse and money_flow_shock) or
            (bid_depth_collapse and day_strength_collapse and price_air_pocket)
        )

        metrics = {
            "obi": obi,
            "obi_bid_ratio": obi_bid_ratio,
            "strong_obi": strong_obi,
            "instant_trade_strength": instant_trade_strength,
            "instant_sell_strength": instant_sell_strength,
            "day_trade_strength": day_trade_strength,
            "instant_trade_volume": instant_trade_volume,
            "instant_volume_rate": instant_volume_rate,
            "volume": to_float(market_data.get("volume")),
            "accumulated_volume": to_float(market_data.get("accumulated_volume")),
            "accumulated_trading_value": to_float(market_data.get("accumulated_trading_value")),
            "trading_value": to_float(market_data.get("accumulated_trading_value")) or technical.get("trading_value"),
            "prev_volume_rate": prev_volume_rate,
            "same_time_prev_accumulated_volume": to_float(market_data.get("same_time_prev_accumulated_volume")),
            "same_time_prev_volume_rate": same_time_prev_volume_rate,
            "turnover_rate": to_float(market_data.get("turnover_rate")),
            "open_price": to_float(market_data.get("open_price")),
            "high_price": to_float(market_data.get("high_price")),
            "low_price": to_float(market_data.get("low_price")),
            "weighted_avg_price": to_float(market_data.get("weighted_avg_price")),
            "day_strength_ok": day_strength_ok,
            "instant_200_day_90_ok": instant_200_day_90_ok,
            "buy_pressure": buy_pressure,
            "best_ask_price": best_ask_price,
            "best_bid_price": best_bid_price,
            "total_bid_size": total_bid_size,
            "total_ask_size": total_ask_size,
            "orderbook_bid_ask_ratio": orderbook_bid_ask_ratio,
            "bid_depth_drop_pct": bid_depth_drop_pct,
            "ask_depth_growth_pct": ask_depth_growth_pct,
            "obi_delta": to_float(market_data.get("obi_delta")),
            "price_change_pct": price_change_pct,
            "short_price_change_pct": short_price_change_pct,
            "volume_surge": volume_surge,
            "support_level": support_level,
            "resistance_level": resistance_level,
            "watch_lower_bound": round(support_level * 0.9, 2) if support_level else None,
            "watch_upper_bound": round(support_level * 1.08, 2) if support_level else None,
            "watch_key": watch_context.get("watch_key"),
            "watch_source": watch_context.get("source"),
            "theme": watch_context.get("theme"),
            "source_tags": source_tags,
            "is_theme_candidate": any(str(tag).endswith("테마") for tag in source_tags),
            "is_view_rank": "조회" in source_tags,
            "is_interest_rank": "관심" in source_tags,
            "matched_conditions": watch_context.get("matched_conditions") or [],
            "recommendation_score": watch_context.get("score"),
            "ichimoku_score": analysis_scores.get("ichimoku"),
            "wave_score": analysis_scores.get("wave"),
            "pattern_score": analysis_scores.get("pattern"),
            "analysis_scores": analysis_scores,
            "factor_snapshot": factor_snapshot,
            "dynamic_support": dynamic_support,
            "support_distance_pct": support_distance_pct,
            "support_confirmed": support_confirmed,
            "chasing_risk": chasing_risk,
            "trend": trend,
            "gap_pct": technical.get("gap_pct"),
            "ma5": technical.get("ma5"),
            "ma20": technical.get("ma20"),
            "ma60": technical.get("ma60"),
            "ma5_distance_pct": technical.get("ma5_distance_pct"),
            "ma20_distance_pct": technical.get("ma20_distance_pct"),
            "ma60_distance_pct": technical.get("ma60_distance_pct"),
            "volume_growth_rate": technical.get("volume_growth_rate"),
            "trading_value_growth_rate": trading_value_growth_rate,
            "avg_trading_value20": technical.get("avg_trading_value20"),
            "mfi14": technical.get("mfi14"),
            "volume_profile_price_low": technical.get("volume_profile_price_low"),
            "volume_profile_price_high": technical.get("volume_profile_price_high"),
            "volume_profile_price_center": technical.get("volume_profile_price_center"),
            "volume_profile_role": technical.get("volume_profile_role"),
            "volume_profile_distance_pct": technical.get("volume_profile_distance_pct"),
            "volume_profile_share": technical.get("volume_profile_share"),
            "investor_flow_available": technical.get("investor_flow_available"),
            "foreign_net_buy": technical.get("foreign_net_buy"),
            "institution_net_buy": technical.get("institution_net_buy"),
            "individual_net_buy": technical.get("individual_net_buy"),
            "pension_net_buy": technical.get("pension_net_buy"),
            "trust_net_buy": technical.get("trust_net_buy"),
            "foreign_institution_double_buy": technical.get("foreign_institution_double_buy"),
            "institution_consecutive_buy_days": technical.get("institution_consecutive_buy_days"),
            "foreign_consecutive_buy_days": technical.get("foreign_consecutive_buy_days"),
            "institution_recent_net_sum": technical.get("institution_recent_net_sum"),
            "foreign_recent_net_sum": technical.get("foreign_recent_net_sum"),
            "investor_flow_message": technical.get("investor_flow_message"),
            "last_tick_at": market_data.get("last_tick_at"),
            "last_orderbook_at": market_data.get("last_orderbook_at"),
            "sell_warning_active": sell_warning_active,
            "volume_divergence": volume_divergence,
            "obv_divergence": obv_divergence,
            "rsi_divergence": rsi_divergence,
            "rsi14": technical.get("rsi14"),
            "obv": technical.get("obv"),
            "sell_zone": sell_zone,
            "instant_sell_break": instant_sell_break,
            "day_sell_break": day_sell_break,
            "obi_sell_break": obi_sell_break,
            "sell_break_count": sell_break_count,
            "sell_pressure": sell_pressure,
            "bid_depth_collapse": bid_depth_collapse,
            "sell_execution_cascade": sell_execution_cascade,
            "day_strength_collapse": day_strength_collapse,
            "money_flow_shock": money_flow_shock,
            "price_air_pocket": price_air_pocket,
            "liquidity_emergency": liquidity_emergency,
            "liquidity_emergency_reasons": liquidity_emergency_reasons,
            "risk_priority": "absolute_liquidity_guard" if liquidity_emergency else "normal",
            "hybrid_escalation": should_escalate
        }

        phase = self._select_entry_phase(metrics)
        if liquidity_emergency:
            reason = (
                "긴급 수급 붕괴 감지: " +
                ", ".join(liquidity_emergency_reasons) +
                ". 학습 점수와 차트 조건보다 우선하여 손실 방어를 실행"
            )
            if watch_context.get("watch_type") == "sell":
                return {
                    "signal": "sell",
                    "target_stock": stock_code,
                    "price": price,
                    "phase": "emergency_exit",
                    "allocation_ratio": 1.0,
                    "sell_reason": "liquidity_emergency",
                    "support_confirmed": True,
                    "chasing_risk": False,
                    "reason": reason,
                    "metrics": metrics,
                    "timestamp": datetime.datetime.now().isoformat()
                }
            return hold_signal(stock_code, price, reason=f"{reason}. 매수 진입 금지", metrics=metrics)

        if support_confirmed and buy_pressure and not chasing_risk:
            return {
                "signal": "buy",
                "target_stock": stock_code,
                "price": price,
                "phase": phase,
                "allocation_ratio": self._phase_ratio(principles, phase),
                "support_confirmed": True,
                "chasing_risk": False,
                "reason": "감시 금액 구간에서 순간 체결강도, 당일 체결강도, OBI 80% 이상 조건이 충족되어 분할 매수 후보",
                "metrics": metrics,
                "timestamp": datetime.datetime.now().isoformat()
            }

        if sell_pressure:
            phase = "half_exit" if sell_break_count >= 3 else "first_exit"
            allocation_ratio = 0.5 if phase == "half_exit" else 0.3
            reason = (
                "거래량/OBV/RSI 약화 경고가 켜진 상태에서 "
                f"순간체결강도 {instant_trade_strength}, 당일체결강도 {day_trade_strength}, "
                f"OBI 매수비율 {round(obi_bid_ratio * 100, 1) if obi_bid_ratio is not None else None}% 중 "
                f"{sell_break_count}개가 하락 반전 조건을 충족하여 "
                f"{'반절 매도' if phase == 'half_exit' else '1차 매도'} 후보"
            )
            return {
                "signal": "sell",
                "target_stock": stock_code,
                "price": price,
                "phase": phase,
                "allocation_ratio": allocation_ratio,
                "sell_reason": "bearish_reversal",
                "support_confirmed": True,
                "chasing_risk": False,
                "reason": reason,
                "metrics": metrics,
                "timestamp": datetime.datetime.now().isoformat()
            }

        if price and support_level and support_distance_pct is not None and support_distance_pct >= 8.0 and obi <= -0.7:
            return {
                "signal": "sell",
                "target_stock": stock_code,
                "price": price,
                "phase": "risk_reduction",
                "allocation_ratio": 0.3,
                "support_confirmed": True,
                "chasing_risk": False,
                "reason": "지지선 대비 과열 구간에서 매도 잔량 우위가 발생하여 일부 이익 실현 후보",
                "metrics": metrics,
                "timestamp": datetime.datetime.now().isoformat()
            }

        reason = "원칙상 관망"
        if chasing_risk:
            reason = "지지선에서 너무 멀어 추격 매수 위험"
        elif support_confirmed and not buy_pressure:
            reason = "눌림목 감시 구간이나 순간 150 이상, 당일 95 이상(순간 200 이상이면 당일 90 이상), OBI 80% 이상 신호 대기"
        elif should_escalate:
            reason = "변곡점 감지, 외부 LLM 판단 후보이나 현재는 로컬 원칙으로 관망"

        return hold_signal(stock_code, price, reason=reason, metrics=metrics)

    def _select_entry_phase(self, metrics):
        if metrics.get("trend") == "correction" or metrics.get("price_change_pct", 0) <= -1.0:
            return "phase2"
        if metrics.get("trend") in ("uptrend", "recovering") and metrics.get("volume_surge"):
            return "phase3"
        return "phase1"

    def _phase_ratio(self, principles, phase):
        strategy = principles.get("trading_strategy", {}) if isinstance(principles, dict) else {}
        phase_info = strategy.get(phase, {}) if isinstance(strategy, dict) else {}
        return phase_info.get("ratio", 0.4 if phase == "phase1" else 0.3)

    def _record_reasoning_log(self, trade_signal, market_data, technical, principles):
        if not isinstance(trade_signal, dict):
            return
        metrics = trade_signal.get("metrics", {})
        should_log = (
            trade_signal.get("signal") in ("buy", "sell") or
            metrics.get("hybrid_escalation") or
            trade_signal.get("reason") != "원칙상 관망"
        )
        if not should_log:
            return

        payload = {
            "timestamp": datetime.datetime.now().isoformat(),
            "decision": trade_signal,
            "market_data": {
                key: market_data.get(key)
                for key in [
                    "type", "stock_code", "price", "obi", "obi_bid_ratio", "obi_delta",
                    "best_ask_price", "best_bid_price",
                    "instant_trade_strength", "day_trade_strength", "instant_trade_volume",
                    "volume_surge", "price_change_pct", "dynamic_support", "should_escalate",
                    "last_tick_at", "last_orderbook_at"
                ]
            },
            "technical": technical,
            "principle_context": {
                "philosophy": principles.get("philosophy") if isinstance(principles, dict) else None,
                "prohibitions": principles.get("prohibitions") if isinstance(principles, dict) else None
            }
        }
        append_jsonl(LOG_DIR / "reasoning-log.jsonl", payload)



class RiskManagerAgent:
    def __init__(self, kis_api, principles_file="my-stock.md"):
        self.kis = kis_api
        self.principles = self._load_principles(principles_file)
        print("Risk Manager Agent 초기화")

    def _load_principles(self, file_path):
        principles = {
            "philosophy": [],
            "analysis_tools": {},
            "trading_strategy": {},
            "prohibitions": [],
            "raw_context": ""
        }
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
                principles["raw_context"] = content
                sections = self._parse_markdown_sections(content)

                philosophy = sections.get("투자 철학", [])
                principles["philosophy"] = [self._clean_bullet(line).strip('"') for line in philosophy if line.strip().startswith("-")]

                for line in sections.get("분석 도구", []):
                    item = self._clean_bullet(line)
                    if not item:
                        continue
                    name, _, detail = item.partition(":")
                    principles["analysis_tools"][name.strip()] = detail.strip().rstrip(".")

                for line in sections.get("매매 전략", []):
                    item = self._clean_bullet(line)
                    match = re.search(r"(\d)차\s*\((\d+)%\):\s*(.+)", item)
                    if not match:
                        continue
                    phase_no, ratio, condition = match.groups()
                    principles["trading_strategy"][f"phase{phase_no}"] = {
                        "ratio": int(ratio) / 100,
                        "condition": condition.strip()
                    }

                principles["prohibitions"] = [
                    self._clean_bullet(line).rstrip(".")
                    for line in sections.get("금기 사항", [])
                    if line.strip().startswith("-")
                ]

            print(f"Risk Manager Agent: {file_path} 원칙 로드 및 파싱 완료.")
        except FileNotFoundError:
            print(f"경고: {file_path} 파일을 찾을 수 없습니다. 기본 원칙 사용.")
            principles["trading_strategy"] = {
                "phase1": {"ratio": 0.4, "condition": "지지선 확인"},
                "phase2": {"ratio": 0.3, "condition": "공포/과매도"},
                "phase3": {"ratio": 0.3, "condition": "추세 복귀"}
            }
            principles["prohibitions"] = ["원칙 없는 불타기 금지", "지지선 없는 무리한 진입 금지"]
        return principles

    def _parse_markdown_sections(self, content):
        sections = {}
        current = None
        for line in content.splitlines():
            heading = re.match(r"^##\s+\d+\.\s+(.+?)(?:\s+\(.+\))?$", line.strip())
            if heading:
                current = heading.group(1).strip()
                sections[current] = []
                continue
            if current:
                sections[current].append(line)
        return sections

    def _clean_bullet(self, line):
        return re.sub(r"^\s*-\s*", "", line).strip()

    async def run(self, trade_signal):
        print("Risk Manager Agent: 매매 신호 검토 중...")
        review = self.review_signal(trade_signal)
        if isinstance(trade_signal, dict):
            trade_signal["risk_review"] = review
            trade_signal["allocation_ratio"] = review.get("allocation_ratio", trade_signal.get("allocation_ratio", 0))
        if review["approved"]:
            print(f"리스크 승인: {review}")
        else:
            print(f"리스크 거부: {review}")
        return review["approved"]

    def review_signal(self, trade_signal):
        if not isinstance(trade_signal, dict):
            return {"approved": False, "reasons": ["매매 신호 형식 오류"], "allocation_ratio": 0}

        signal = trade_signal.get("signal")
        if signal not in ["buy", "sell"]:
            return {"approved": False, "reasons": ["매수/매도 신호가 아님"], "allocation_ratio": 0}

        reasons = []
        metrics = trade_signal.get("metrics", {})
        support_confirmed = bool(trade_signal.get("support_confirmed") or metrics.get("support_confirmed"))
        chasing_risk = bool(trade_signal.get("chasing_risk") or metrics.get("chasing_risk"))
        support_distance_pct = metrics.get("support_distance_pct")

        if signal == "buy":
            if not support_confirmed:
                reasons.append("지지선 확인 없는 진입 금지")
            if chasing_risk:
                reasons.append("원칙 없는 불타기/추격 매수 위험")
            if support_distance_pct is not None and support_distance_pct > 8:
                reasons.append("지지선 대비 이격 과다")

        if signal == "sell" and trade_signal.get("sell_reason") == "stop_loss":
            reasons.append("기계적 손절보다 대응 우선 원칙 확인 필요")

        phase = trade_signal.get("phase", "phase1")
        allocation_ratio = self._allocation_ratio_for(signal, phase)
        return {
            "approved": len(reasons) == 0,
            "reasons": reasons or ["원칙 충족"],
            "allocation_ratio": allocation_ratio,
            "phase": phase,
            "prohibitions_checked": self.principles.get("prohibitions", [])
        }

    def _allocation_ratio_for(self, signal, phase):
        if signal == "sell":
            if phase == "emergency_exit":
                return 1.0
            if phase == "half_exit":
                return 0.5
            if phase == "first_exit":
                return 0.3
            return 0.3
        strategy = self.principles.get("trading_strategy", {})
        if isinstance(strategy, dict) and phase in strategy:
            return strategy[phase].get("ratio", 0.3)
        return 0.4 if phase == "phase1" else 0.3

class FeedbackAgent:
    def __init__(self, log_dir=LOG_DIR):
        self.log_dir = Path(log_dir)
        self.active_buy_signals = {}
        self.constraints_path = self.log_dir / "constraints.json"
        print("Feedback Agent 초기화")

    def record_decision(self, trade_signal, market_data):
        if not isinstance(trade_signal, dict) or trade_signal.get("signal") != "buy":
            return

        stock_code = trade_signal.get("target_stock")
        price = to_float(trade_signal.get("price"))
        if not stock_code or not price:
            return

        metrics = trade_signal.get("metrics", {})
        self.active_buy_signals[stock_code] = {
            "entry_price": price,
            "support_level": metrics.get("support_level"),
            "reason": trade_signal.get("reason"),
            "timestamp": datetime.datetime.now().isoformat(),
            "market_data": {
                "obi": metrics.get("obi"),
                "support_distance_pct": metrics.get("support_distance_pct"),
                "trend": metrics.get("trend")
            }
        }

    def observe_market(self, market_data):
        if not isinstance(market_data, dict):
            return

        stock_code = market_data.get("stock_code")
        price = to_float(market_data.get("price"))
        if not stock_code or not price or stock_code not in self.active_buy_signals:
            return

        signal = self.active_buy_signals[stock_code]
        entry_price = to_float(signal.get("entry_price"))
        support_level = to_float(signal.get("support_level"))
        failed_reasons = []

        if entry_price and price <= entry_price * 0.98:
            failed_reasons.append("매수 후보 이후 가격이 2% 이상 역행")
        if support_level and price < support_level * 0.99:
            failed_reasons.append("확인했던 지지선 이탈")

        if not failed_reasons:
            return

        payload = {
            "timestamp": datetime.datetime.now().isoformat(),
            "stock_code": stock_code,
            "entry_signal": signal,
            "current_price": price,
            "failed_reasons": failed_reasons,
            "market_data": {
                key: market_data.get(key)
                for key in ["type", "obi", "obi_delta", "price_change_pct", "volume_surge", "dynamic_support"]
            }
        }
        append_jsonl(self.log_dir / "fail-analysis.jsonl", payload)
        self._append_constraint(stock_code, failed_reasons)
        del self.active_buy_signals[stock_code]

    def _append_constraint(self, stock_code, reasons):
        self.log_dir.mkdir(parents=True, exist_ok=True)
        constraints = []
        if self.constraints_path.exists():
            try:
                constraints = json.loads(self.constraints_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                constraints = []

        new_constraint = {
            "timestamp": datetime.datetime.now().isoformat(),
            "stock_code": stock_code,
            "constraint": f"{stock_code}: {', '.join(reasons)} 발생 시 동일 조건 재진입 보류"
        }
        constraints.append(new_constraint)
        self.constraints_path.write_text(json.dumps(constraints[-100:], ensure_ascii=False, indent=2), encoding="utf-8")

# --- Main Trading Bot Logic ---
async def main():
    print("주식 매매 프로그램 시작...")
    kis = KISAPI()
    await kis.get_access_token()

    if not kis.access_token:
        print("한국투자증권 API Access Token 발급 실패. 프로그램을 종료합니다.")
        return

    await kis.connect_websocket()
    if not kis.ws:
        print("한국투자증권 WebSocket 연결 실패. 프로그램을 종료합니다.")
        return

    scouter = ScouterAgent(kis)
    analyst = AnalystAgent(kis)
    risk_manager = RiskManagerAgent(kis)
    feedback_agent = FeedbackAgent()

    # 초기 구독 종목 설정 (예시: 삼성전자)
    await scouter.subscribe_realtime_data("005930")

    while True:
        # 1. Scouter Agent 실행: 시장 데이터 감시 (실시간 또는 주기적)
        market_data = await scouter.run()
        feedback_agent.observe_market(market_data)

        # 2. Analyst Agent 실행: 매매 신호 분석
        trade_signal = await analyst.run(market_data, risk_manager.principles)

        # 3. Risk Manager Agent 실행: 최종 승인
        if isinstance(trade_signal, dict) and trade_signal.get("signal") in ["buy", "sell"]:
            if await risk_manager.run(trade_signal):
                feedback_agent.record_decision(trade_signal, market_data)
                print(f"최종 매매 승인: {trade_signal["signal"]} {trade_signal["target_stock"]} @ {trade_signal["price"]}")
                # 실제 주문 로직 호출 예정: await kis.send_order(...)
            else:
                print("리스크 관리 원칙에 따라 매매 거부.")
        else:
            # print("관망 중...") # 너무 많은 로그 방지
            pass

        await asyncio.sleep(0.5) # 비동기 작업 스케줄링을 위해 잠시 대기

if __name__ == "__main__":
    # my-stock.md 파일 생성 (이전 단계에서 이미 생성됨)
    # with open("my-stock.md", "w", encoding="utf-8") as f:
    #     f.write("# 나의 주식 매매 원칙\n\n## 1. 리스크 관리\n- 단일 종목 최대 투자 비중: 전체 자산의 10% 이내\n- 단일 거래 최대 손실 허용 범위: 2% 이내\n- 시장 전체 하락 시 현금 비중 확대\n\n## 2. 매수 원칙\n- 오더북 불균형(OBI) 매수 강도 70% 이상 시 진입 고려\n- VPIN 지표가 특정 임계값 이하일 때 (정보 거래자 개입 적을 때) 진입\n- 이동평균선 정배열 초기 구간\n\n## 3. 매도 원칙\n- 목표 수익률 달성 시 분할 매도\n- 손절 라인 도달 시 즉시 매도\n- OBI 매도 강도 급증 시 경계\n\n## 4. 강화학습 피드백\n- 잘못된 매매 발생 시 해당 패턴을 '진입 금지' 조건으로 학습\n- 샤프 지수(Sharpe Ratio)를 극대화하는 방향으로 비중 조절 학습\n")

    asyncio.run(main())
