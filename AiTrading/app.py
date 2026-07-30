from flask import Flask, render_template, jsonify, request
from flask_socketio import SocketIO, emit
import asyncio
import os
import threading
import json
import re
from datetime import datetime, date, timedelta
from pathlib import Path
from kis_api import KISAPI
from main import ScouterAgent, AnalystAgent, RiskManagerAgent, FeedbackAgent, LOG_DIR, append_jsonl
from stock_search import StockSearchService, load_stock_universe
from trading_journal import TradingJournal
import pandas as pd
from indicators import calculate_ichimoku

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key'
socketio = SocketIO(app, cors_allowed_origins="*")
APP_BASE_PATH = os.getenv("APP_BASE_PATH", "").strip().rstrip("/")


@app.context_processor
def inject_app_base_path():
    forwarded_prefix = request.headers.get("X-Forwarded-Prefix", "").strip().rstrip("/")
    return {"app_base_path": forwarded_prefix or APP_BASE_PATH}

# 전역 변수
kis_api = None
scouter = None
analyst = None
risk_manager = None
feedback_agent = None
agent_loop_ref = None
trading_state = {
    "watched_stocks": [],
    "held_stocks": [],
    "trade_history": [],
    "account_balance": 0,
    "stock_analysis": {}
}
chart_cache = {}
CHART_CACHE_SECONDS = 90
CHART_TARGET_CANDLES = 100
account_cache = {"created_at": None, "snapshot": None}
account_cache_lock = threading.Lock()
ACCOUNT_CACHE_SECONDS = 10
LIVE_TRADING_ENABLED = os.getenv("ENABLE_LIVE_TRADING", "false").lower() == "true"
WATCH_ORDER_STEPS = [0.4, 0.3, 0.3]
LIVE_DATA_ACTIVE_SECONDS = 60
SETTINGS_PATH = LOG_DIR / "operation-settings.json"
DEFAULT_OPERATION_SETTINGS = {
    "execution_mode": "live" if LIVE_TRADING_ENABLED else "dry_run",
    "trading_paused": False,
    "cooldown_enabled": True,
    "reorder_cooldown_seconds": 60,
    "price_guard_enabled": True,
    "max_buy_price_drift_pct": 1.0,
    "max_sell_price_drift_pct": 1.5,
    "loss_kill_enabled": True,
    "account_loss_stop_pct": 3.0,
    "failure_kill_enabled": True,
    "max_consecutive_order_failures": 3,
    "event_guard_enabled": True,
    "event_blocked_codes": []
}
watch_order_progress = {}
watch_event_log = {}
watch_runtime_lock = threading.Lock()
runtime_safety_state = {
    "auto_paused": False,
    "pause_reason": "",
    "paused_at": None,
    "consecutive_order_failures": 0,
    "last_order_attempt_at": {}
}
trade_journal = TradingJournal(LOG_DIR / "trading_journal.db")
market_index_cache = {"created_at": None, "snapshot": None}
MARKET_INDEX_CACHE_SECONDS = 30
LEARNING_FACTOR_KEYS = [
    "recommendation_score", "ichimoku_score", "wave_score", "pattern_score",
    "analysis_scores", "theme", "source_tags", "is_theme_candidate",
    "is_view_rank", "is_interest_rank", "matched_conditions",
    "instant_trade_strength", "day_trade_strength", "obi", "obi_bid_ratio",
    "instant_sell_strength", "instant_volume_rate", "obi_delta",
    "best_ask_price", "best_bid_price", "total_bid_size",
    "total_ask_size", "orderbook_bid_ask_ratio", "bid_depth_drop_pct",
    "ask_depth_growth_pct", "volume", "accumulated_volume",
    "accumulated_trading_value", "trading_value", "volume_growth_rate",
    "trading_value_growth_rate", "avg_trading_value20", "turnover_rate",
    "instant_trade_volume", "short_price_change_pct", "gap_pct", "ma5", "ma20", "ma60",
    "ma5_distance_pct", "ma20_distance_pct", "ma60_distance_pct",
    "rsi14", "obv", "mfi14", "volume_divergence", "obv_divergence",
    "rsi_divergence", "sell_warning_active", "volume_profile_price_low",
    "volume_profile_price_high", "volume_profile_price_center",
    "volume_profile_role", "volume_profile_distance_pct",
    "volume_profile_share", "investor_flow_available", "foreign_net_buy",
    "institution_net_buy", "individual_net_buy", "pension_net_buy",
    "trust_net_buy", "foreign_institution_double_buy",
    "institution_consecutive_buy_days", "foreign_consecutive_buy_days",
    "institution_recent_net_sum", "foreign_recent_net_sum",
    "investor_flow_message", "support_level", "resistance_level",
    "support_distance_pct", "trend", "factor_snapshot",
    "bid_depth_collapse", "sell_execution_cascade", "day_strength_collapse",
    "money_flow_shock", "price_air_pocket", "liquidity_emergency",
    "liquidity_emergency_reasons", "risk_priority",
    "last_tick_at", "last_orderbook_at", "received_at"
]

# --- 백그라운드 에이전트 실행 ---
def run_trading_agents():
    """백그라운드에서 에이전트 실행"""
    global agent_loop_ref
    loop = asyncio.new_event_loop()
    agent_loop_ref = loop
    asyncio.set_event_loop(loop)
    
    async def agent_loop():
        global kis_api, scouter, analyst, risk_manager, feedback_agent
        
        kis_api = KISAPI()
        while not kis_api.access_token:
            try:
                await kis_api.get_access_token()
            except Exception as e:
                print(f"API 토큰 발급 오류: {e}")
            if not kis_api.access_token:
                print("API 토큰 발급 실패, 65초 후 재시도")
                await asyncio.sleep(65)
        
        await kis_api.connect_websocket()
        if not kis_api.ws:
            print("WebSocket 연결 실패")
            return
        
        scouter = ScouterAgent(kis_api)
        analyst = AnalystAgent(kis_api)
        risk_manager = RiskManagerAgent(kis_api)
        feedback_agent = FeedbackAgent()
        
        # 감시 종목 및 당일 검증 중인 종목 구독
        subscribed_targets = {
            watched_stock.get("stock_code")
            for watched_stock in _normalized_watched_stocks()
            if watched_stock.get("stock_code")
        }
        subscribed_targets.update(trade_journal.active_stock_codes())
        for stock_code in subscribed_targets:
            if not stock_code:
                continue
            await scouter.subscribe_realtime_data(stock_code)
        
        while True:
            try:
                market_data = await scouter.run()
                market_data = _attach_watch_context(market_data)
                _observe_trade_review_market(market_data)
                if feedback_agent:
                    feedback_agent.observe_market(market_data)
                trade_signal = await analyst.run(market_data, risk_manager.principles)
                
                if isinstance(trade_signal, dict) and trade_signal.get("signal") in ["buy", "sell"]:
                    if await risk_manager.run(trade_signal):
                        execution = await _execute_trade_signal(trade_signal)
                        if feedback_agent:
                            feedback_agent.record_decision(trade_signal, market_data)
                        trading_state["trade_history"].append({
                            "timestamp": datetime.now().isoformat(),
                            "stock": trade_signal.get("target_stock"),
                            "type": trade_signal.get("signal"),
                            "quantity": execution.get("quantity", 0),
                            "price": trade_signal.get("price", 0),
                            "reason": trade_signal.get("reason"),
                            "allocation_ratio": trade_signal.get("allocation_ratio", 0),
                            "risk_review": trade_signal.get("risk_review"),
                            "execution": execution
                        })
                        # 거래 신호 발생 시 웹소켓으로 브라우저에 전송
                        socketio.emit('trade_signal', {
                            'signal': trade_signal['signal'],
                            'stock': trade_signal['target_stock'],
                            'price': trade_signal['price'],
                            'reason': trade_signal.get('reason'),
                            'execution': execution,
                            'timestamp': datetime.now().isoformat()
                        }, broadcast=True)
                
                await asyncio.sleep(0.5)
            except Exception as e:
                print(f"에이전트 루프 오류: {e}")
                await asyncio.sleep(1)
    
    loop.run_until_complete(agent_loop())

# --- Flask 라우트 ---
@app.route('/')
def index():
    """메인 대시보드"""
    return render_template('index.html')

@app.route('/api/watched-stocks', methods=['GET'])
def get_watched_stocks():
    """감시 종목 조회"""
    return jsonify(_enriched_watched_stocks())

@app.route('/api/watched-stocks', methods=['POST'])
def add_watched_stock():
    """감시 종목 추가"""
    data = request.json or {}
    stock_code = data.get('stock_code')
    if not stock_code:
        return jsonify({"error": "stock_code가 필요합니다."}), 400

    watch_type = data.get("watch_type") or "buy"
    watched_item = {
        "stock_code": stock_code,
        "name": data.get("name") or stock_code,
        "watch_type": watch_type,
        "reason": data.get("reason") or "수동 감시 등록",
        "source": data.get("source") or "manual",
        "price": data.get("price"),
        "buy_point": data.get("buy_point"),
        "sell_point": data.get("sell_point"),
        "score": data.get("score"),
        "theme": data.get("theme"),
        "matched_conditions": data.get("matched_conditions") or [],
        "source_tags": data.get("source_tags") or [],
        "analysis_scores": data.get("analysis_scores") or {},
        "factor_snapshot": data.get("factor_snapshot") or {},
        "created_at": datetime.now().isoformat()
    }
    
    watched_stocks = _normalized_watched_stocks()
    existing_index = next((
        index for index, item in enumerate(watched_stocks)
        if item.get("stock_code") == stock_code and item.get("watch_type") == watch_type
    ), None)

    if existing_index is None:
        watched_stocks.append(watched_item)
    else:
        watched_stocks[existing_index] = {
            **watched_stocks[existing_index],
            **{key: value for key, value in watched_item.items() if value not in (None, "", [])},
            "created_at": watched_stocks[existing_index].get("created_at") or watched_item["created_at"]
        }

    trading_state["watched_stocks"] = watched_stocks
    _reset_watch_runtime(stock_code, watch_type)
    _record_watch_event(
        stock_code,
        watch_type,
        "registered",
        f"{'매도' if watch_type == 'sell' else '매수'} 감시 등록"
    )
        
    # 에이전트에 종목 구독 요청
    if scouter and agent_loop_ref:
        asyncio.run_coroutine_threadsafe(
            scouter.subscribe_realtime_data(stock_code),
            loop=agent_loop_ref
        )
    
    return jsonify({"status": "success", "watched_stocks": _enriched_watched_stocks()})

@app.route('/api/watched-stocks/<stock_code>/<watch_type>', methods=['DELETE'])
def remove_watched_stock(stock_code, watch_type):
    """감시 종목 삭제"""
    watched_stocks = [
        item for item in _normalized_watched_stocks()
        if not (item.get("stock_code") == stock_code and item.get("watch_type") == watch_type)
    ]
    trading_state["watched_stocks"] = watched_stocks
    _reset_watch_runtime(stock_code, watch_type)
    return jsonify({"status": "success", "watched_stocks": _enriched_watched_stocks()})

@app.route('/api/held-stocks', methods=['GET'])
def get_held_stocks():
    """보유 종목 조회"""
    account_snapshot, error, status_code = _load_account_snapshot()
    if error:
        return jsonify({"error": error, "holdings": trading_state["held_stocks"]}), status_code
    return jsonify(account_snapshot["holdings"])

@app.route('/api/trade-history', methods=['GET'])
def get_trade_history():
    """거래 내역 조회"""
    return jsonify(trading_state["trade_history"])

@app.route('/api/account-balance', methods=['GET'])
def get_account_balance():
    """계좌 잔고 조회"""
    account_snapshot, error, status_code = _load_account_snapshot()
    if error:
        return jsonify({"error": error, "balance": trading_state["account_balance"]}), status_code
    return jsonify(account_snapshot["summary"])

@app.route('/api/principles', methods=['GET'])
def get_principles():
    """파싱된 투자 원칙 조회"""
    if risk_manager:
        return jsonify(risk_manager.principles)
    return jsonify({})

@app.route('/api/settings', methods=['GET'])
def get_settings():
    return jsonify({
        "settings": _load_operation_settings(),
        "runtime": _runtime_safety_snapshot(),
        "options": {
            "execution_mode": [
                {"value": "observe_only", "label": "검증모드", "description": "판단과 로그만 남기고 주문 수량 계산/주문 전송은 하지 않습니다."},
                {"value": "dry_run", "label": "모의주문", "description": "계좌와 주문가능수량은 확인하지만 실제 주문 API는 호출하지 않습니다."},
                {"value": "live", "label": "실거래", "description": ".env의 ENABLE_LIVE_TRADING=true일 때만 실제 주문 API를 호출합니다."}
            ]
        }
    })

@app.route('/api/settings', methods=['POST'])
def update_settings():
    data = request.json or {}
    settings = _save_operation_settings(data.get("settings") or data)
    _record_safety_event("settings_updated", "운영 설정이 저장되었습니다.", settings=settings)
    return jsonify({"settings": settings, "runtime": _runtime_safety_snapshot()})

@app.route('/api/settings/reset-auto-pause', methods=['POST'])
def reset_auto_pause():
    runtime_safety_state["auto_paused"] = False
    runtime_safety_state["pause_reason"] = ""
    runtime_safety_state["paused_at"] = None
    runtime_safety_state["consecutive_order_failures"] = 0
    _record_safety_event("auto_pause_reset", "자동 킬스위치 상태를 수동 해제했습니다.")
    return jsonify({"settings": _load_operation_settings(), "runtime": _runtime_safety_snapshot()})

@app.route('/api/reasoning-logs', methods=['GET'])
def get_reasoning_logs():
    """최근 매매 판단 근거 로그 조회"""
    return jsonify(_read_recent_jsonl(LOG_DIR / "reasoning-log.jsonl"))

@app.route('/api/fail-analysis', methods=['GET'])
def get_fail_analysis():
    """최근 오답 노트 조회"""
    return jsonify(_read_recent_jsonl(LOG_DIR / "fail-analysis.jsonl"))

@app.route('/api/buy-execution-logs', methods=['GET'])
def get_buy_execution_logs():
    """최근 매수 주문/체결 기록 조회"""
    return jsonify(_read_recent_jsonl(LOG_DIR / "buy-execution-log.jsonl"))

@app.route('/api/sell-execution-logs', methods=['GET'])
def get_sell_execution_logs():
    """최근 매도 주문/체결 기록 조회"""
    return jsonify(_read_recent_jsonl(LOG_DIR / "sell-execution-log.jsonl"))

@app.route('/api/trade-reviews', methods=['GET'])
def get_trade_reviews():
    """매수/매도 기준 검증 DB 조회"""
    stock_code = (request.args.get("stock_code") or "").strip() or None
    limit = int(request.args.get("limit") or 80)
    return jsonify(trade_journal.list_reviews(stock_code=stock_code, limit=limit))

@app.route('/api/trade-reviews/<int:review_id>', methods=['GET'])
def get_trade_review(review_id):
    """매수/매도 기준 검증 상세 조회"""
    review = trade_journal.get_review(review_id)
    if not review:
        return jsonify({"error": "검증 로그를 찾을 수 없습니다."}), 404
    return jsonify(review)

@app.route('/api/stock-analysis/<stock_code>', methods=['GET'])
def get_stock_analysis(stock_code):
    """종목 분석 정보 조회"""
    if stock_code in trading_state["stock_analysis"]:
        return jsonify(trading_state["stock_analysis"][stock_code])
    return jsonify({"error": "분석 데이터 없음"}), 404

@app.route('/api/stock-chart/<stock_code>', methods=['GET'])
def get_stock_chart(stock_code):
    """분봉/일봉/주봉/월봉 차트 데이터 조회"""
    if not kis_api or not kis_api.access_token:
        return jsonify({"error": "KIS API 초기화 중입니다. 잠시 후 다시 시도해 주세요."}), 503

    try:
        timeframe = (request.args.get("timeframe") or "D").upper()
        minute_intervals = {"5": 5, "10": 10, "30": 30, "60": 60}
        period_map = {
            "D": {"period": "D", "days": 260, "label": "일봉"},
            "W": {"period": "W", "days": 365 * 4, "label": "주봉"},
            "M": {"period": "M", "days": 365 * 8, "label": "월봉"}
        }
        if timeframe not in minute_intervals and timeframe not in period_map:
            timeframe = "D"

        cached_payload = _cached_chart_payload(stock_code, timeframe)
        if cached_payload:
            return jsonify(cached_payload)

        if timeframe in minute_intervals:
            rows, source_error = asyncio.run(_fetch_minute_rows(stock_code, minute_intervals[timeframe]))
            if not rows:
                return jsonify({
                    "code": stock_code,
                    "timeframe": timeframe,
                    "label": f"{timeframe}분봉",
                    "candles": [],
                    "error": source_error or f"{timeframe}분봉 데이터 없음"
                })
            df = _minute_ohlcv_frame(rows, minute_intervals[timeframe])
            candles = _chart_rows(df, timeframe)
            payload = {
                "code": stock_code,
                "timeframe": timeframe,
                "label": f"{timeframe}분봉",
                "candles": candles,
                "raw_count": len(rows)
            }
            _store_chart_payload(stock_code, timeframe, payload)
            return jsonify(payload)

        period_config = period_map[timeframe]
        rows, source_error = asyncio.run(_fetch_period_rows(
            stock_code,
            period_config["period"],
            period_config["days"]
        ))
        if not rows:
            return jsonify({
                "code": stock_code,
                "timeframe": timeframe,
                "label": period_config["label"],
                "candles": [],
                "error": source_error or f"{period_config['label']} 데이터 없음"
            })

        df = _ohlcv_frame(rows)
        candles = _chart_rows(df, timeframe)
        payload = {
            "code": stock_code,
            "timeframe": timeframe,
            "label": period_config["label"],
            "candles": candles,
            "raw_count": len(rows)
        }
        _store_chart_payload(stock_code, timeframe, payload)
        return jsonify(payload)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/stocks', methods=['GET'])
def get_stock_suggestions():
    """종목명/코드 자동완성"""
    query = (request.args.get("query") or "").strip().lower()
    limit = int(request.args.get("limit") or 8)
    if not query:
        return jsonify([])

    matches = []
    for stock in load_stock_universe():
        name = stock.get("name", "")
        code = stock.get("code", "")
        sector = stock.get("sector", "")
        haystack = f"{name} {code} {sector}".lower()
        if query in haystack:
            matches.append({
                "code": code,
                "name": name,
                "sector": sector
            })
        if len(matches) >= limit:
            break

    return jsonify(matches)

def _read_recent_jsonl(path, limit=50):
    path = Path(path)
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            rows.append({"raw": line})
    return rows

def _coerce_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    if value is None:
        return default
    return bool(value)

def _coerce_number(value, default, minimum=None, maximum=None):
    number = _json_number(value)
    if number is None:
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number

def _normalize_blocked_codes(value):
    if isinstance(value, str):
        raw_items = re.split(r"[\s,;]+", value)
    elif isinstance(value, list):
        raw_items = value
    else:
        raw_items = []
    return sorted({str(item).strip() for item in raw_items if str(item).strip()})

def _normalize_operation_settings(settings):
    settings = {**DEFAULT_OPERATION_SETTINGS, **(settings or {})}
    execution_mode = settings.get("execution_mode")
    if execution_mode not in {"observe_only", "dry_run", "live"}:
        execution_mode = DEFAULT_OPERATION_SETTINGS["execution_mode"]
    return {
        "execution_mode": execution_mode,
        "trading_paused": _coerce_bool(settings.get("trading_paused")),
        "cooldown_enabled": _coerce_bool(settings.get("cooldown_enabled"), True),
        "reorder_cooldown_seconds": int(_coerce_number(settings.get("reorder_cooldown_seconds"), 60, 5, 600)),
        "price_guard_enabled": _coerce_bool(settings.get("price_guard_enabled"), True),
        "max_buy_price_drift_pct": _coerce_number(settings.get("max_buy_price_drift_pct"), 1.0, 0.1, 10),
        "max_sell_price_drift_pct": _coerce_number(settings.get("max_sell_price_drift_pct"), 1.5, 0.1, 10),
        "loss_kill_enabled": _coerce_bool(settings.get("loss_kill_enabled"), True),
        "account_loss_stop_pct": _coerce_number(settings.get("account_loss_stop_pct"), 3.0, 0.1, 50),
        "failure_kill_enabled": _coerce_bool(settings.get("failure_kill_enabled"), True),
        "max_consecutive_order_failures": int(_coerce_number(settings.get("max_consecutive_order_failures"), 3, 1, 20)),
        "event_guard_enabled": _coerce_bool(settings.get("event_guard_enabled"), True),
        "event_blocked_codes": _normalize_blocked_codes(settings.get("event_blocked_codes")),
    }

def _load_operation_settings():
    try:
        saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8")) if SETTINGS_PATH.exists() else {}
    except (OSError, json.JSONDecodeError):
        saved = {}
    return _normalize_operation_settings(saved)

def _save_operation_settings(settings):
    normalized = _normalize_operation_settings(settings)
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    return normalized

def _runtime_safety_snapshot():
    return {
        "env_live_trading_enabled": LIVE_TRADING_ENABLED,
        "auto_paused": runtime_safety_state.get("auto_paused"),
        "pause_reason": runtime_safety_state.get("pause_reason"),
        "paused_at": runtime_safety_state.get("paused_at"),
        "consecutive_order_failures": runtime_safety_state.get("consecutive_order_failures", 0),
        "always_on_guards": [
            "실시간 체결/호가 데이터 신뢰도 체크",
            "주문 접수와 체결확정 상태 분리 기록",
            "주문 후 계좌 원장 강제 동기화"
        ]
    }

def _record_safety_event(event, message, **extra):
    append_jsonl(LOG_DIR / "safety-log.jsonl", {
        "timestamp": datetime.now().isoformat(),
        "event": event,
        "message": message,
        **extra
    })

def _normalized_watched_stocks():
    normalized = []
    for item in trading_state.get("watched_stocks", []):
        if isinstance(item, dict):
            stock_code = item.get("stock_code") or item.get("code")
            if not stock_code:
                continue
            normalized.append({
                "stock_code": stock_code,
                "name": item.get("name") or stock_code,
                "watch_type": item.get("watch_type") or "buy",
                "reason": item.get("reason") or "수동 감시 등록",
                "source": item.get("source") or "manual",
                "price": item.get("price"),
                "buy_point": item.get("buy_point"),
                "sell_point": item.get("sell_point"),
                "score": item.get("score"),
                "theme": item.get("theme"),
                "matched_conditions": item.get("matched_conditions") or [],
                "source_tags": item.get("source_tags") or [],
                "analysis_scores": item.get("analysis_scores") or {},
                "factor_snapshot": item.get("factor_snapshot") or {},
                "created_at": item.get("created_at")
            })
        elif item:
            normalized.append({
                "stock_code": str(item),
                "name": str(item),
                "watch_type": "buy",
                "reason": "기존 감시목록에서 가져온 종목입니다.",
                "source": "legacy",
                "price": None,
                "buy_point": None,
                "sell_point": None,
                "score": None,
                "theme": None,
                "matched_conditions": [],
                "source_tags": [],
                "analysis_scores": {},
                "factor_snapshot": {},
                "created_at": None
            })
    return normalized

def _enriched_watched_stocks():
    return [_enrich_watched_stock(item) for item in _normalized_watched_stocks()]

def _enrich_watched_stock(item):
    stock_code = item.get("stock_code")
    watch_type = item.get("watch_type") or "buy"
    watch_key = _watch_key(stock_code, watch_type)
    progress = _get_watch_progress(watch_key)
    market_state = _latest_market_state(stock_code)
    live_data_active = _has_recent_buy_data(stock_code) if watch_type == "buy" else _has_recent_market_data(stock_code)

    if watch_type == "sell":
        if progress.get("completed"):
            status = "completed"
            status_label = "완전 매도 완료"
        elif _sell_ordered_today(progress):
            status = "daily_completed"
            status_label = "오늘 1차 매도 완료"
        elif live_data_active:
            status = "active"
            status_label = "매도 즉시 감시"
        else:
            status = "reserved"
            status_label = "매도 감시 예약"
    elif progress.get("completed"):
        status = "completed"
        status_label = "감시 주문 완료"
    elif live_data_active:
        status = "active"
        status_label = "매수 즉시 감시"
    else:
        status = "reserved"
        status_label = "매수 감시 예약"

    step_index = int(progress.get("step_index") or 0)
    next_ratio = WATCH_ORDER_STEPS[step_index] if watch_type == "buy" and step_index < len(WATCH_ORDER_STEPS) else None
    return {
        **item,
        "watch_key": watch_key,
        "watch_status": status,
        "watch_status_label": status_label,
        "live_data_active": live_data_active,
        "last_tick_at": market_state.get("last_tick_at"),
        "last_orderbook_at": market_state.get("last_orderbook_at"),
        "order_progress_pct": round((_json_number(progress.get("ordered_ratio")) or 0) * 100),
        "order_step_index": step_index,
        "order_step_total": len(WATCH_ORDER_STEPS) if watch_type == "buy" else 0,
        "next_allocation_pct": round(next_ratio * 100) if next_ratio else None,
        "sell_ordered_today": _sell_ordered_today(progress) if watch_type == "sell" else False,
        "last_sell_date": progress.get("last_sell_date") if watch_type == "sell" else None,
        "sell_order_count": progress.get("sell_order_count") if watch_type == "sell" else None,
        "remaining_quantity_after_order": progress.get("remaining_quantity_after_order") if watch_type == "sell" else None,
        "watch_events": _watch_events(watch_key)
    }

def _watch_key(stock_code, watch_type="buy"):
    return f"{stock_code}:{watch_type or 'buy'}"

def _default_watch_progress():
    return {
        "step_index": 0,
        "ordered_ratio": 0,
        "completed": False,
        "updated_at": None
    }

def _trade_date_key():
    return date.today().isoformat()

def _sell_ordered_today(progress):
    if not isinstance(progress, dict) or progress.get("completed"):
        return False
    return str(progress.get("last_sell_date") or "") == _trade_date_key()

def _get_watch_progress(watch_key):
    with watch_runtime_lock:
        progress = watch_order_progress.setdefault(watch_key, _default_watch_progress())
        return dict(progress)

def _advance_watch_progress(watch_key):
    with watch_runtime_lock:
        progress = watch_order_progress.setdefault(watch_key, _default_watch_progress())
        step_index = int(progress.get("step_index") or 0)
        if step_index >= len(WATCH_ORDER_STEPS):
            progress["completed"] = True
        else:
            progress["step_index"] = step_index + 1
            progress["ordered_ratio"] = round(sum(WATCH_ORDER_STEPS[:step_index + 1]), 4)
            progress["completed"] = progress["step_index"] >= len(WATCH_ORDER_STEPS) or progress["ordered_ratio"] >= 0.999
        progress["updated_at"] = datetime.now().isoformat()
        return dict(progress)

def _complete_watch_progress(watch_key, ordered_ratio=1):
    with watch_runtime_lock:
        progress = watch_order_progress.setdefault(watch_key, _default_watch_progress())
        progress["step_index"] = len(WATCH_ORDER_STEPS)
        progress["ordered_ratio"] = min(1, _json_number(ordered_ratio) or 1)
        progress["completed"] = True
        progress["updated_at"] = datetime.now().isoformat()
        return dict(progress)

def _mark_sell_day_complete(watch_key, allocation_ratio, quantity, available_quantity, remaining_quantity):
    with watch_runtime_lock:
        progress = watch_order_progress.setdefault(watch_key, _default_watch_progress())
        quantity = int(_json_number(quantity) or 0)
        available_quantity = int(_json_number(available_quantity) or 0)
        remaining_quantity = max(0, int(_json_number(remaining_quantity) or 0))
        sold_quantity = int(progress.get("sold_quantity") or 0) + quantity
        reference_quantity = max(
            int(progress.get("sell_reference_quantity") or 0),
            sold_quantity + remaining_quantity,
            int(progress.get("sold_quantity") or 0) + available_quantity
        )
        completed = remaining_quantity <= 0

        progress["last_sell_date"] = _trade_date_key()
        progress["last_sell_quantity"] = quantity
        progress["last_sell_allocation_ratio"] = _json_number(allocation_ratio) or 0
        progress["remaining_quantity_after_order"] = remaining_quantity
        progress["sell_order_count"] = int(progress.get("sell_order_count") or 0) + 1
        progress["sell_reference_quantity"] = reference_quantity
        progress["sold_quantity"] = sold_quantity
        progress["ordered_ratio"] = 1 if completed else round(sold_quantity / reference_quantity, 4) if reference_quantity else 0
        progress["completed"] = completed
        progress["updated_at"] = datetime.now().isoformat()
        return dict(progress)

def _mark_sell_fully_completed(watch_key):
    with watch_runtime_lock:
        progress = watch_order_progress.setdefault(watch_key, _default_watch_progress())
        progress["remaining_quantity_after_order"] = 0
        progress["ordered_ratio"] = 1
        progress["completed"] = True
        progress["updated_at"] = datetime.now().isoformat()
        return dict(progress)

def _reset_watch_runtime(stock_code, watch_type):
    watch_key = _watch_key(stock_code, watch_type)
    with watch_runtime_lock:
        watch_order_progress.pop(watch_key, None)
        watch_event_log.pop(watch_key, None)

def _record_watch_event(stock_code, watch_type, status, message, **extra):
    watch_key = _watch_key(stock_code, watch_type)
    event = {
        "timestamp": datetime.now().isoformat(),
        "status": status,
        "message": message,
        **extra
    }
    with watch_runtime_lock:
        events = watch_event_log.setdefault(watch_key, [])
        events.insert(0, event)
        del events[20:]
    return event

def _watch_events(watch_key):
    with watch_runtime_lock:
        return [dict(event) for event in watch_event_log.get(watch_key, [])]

def _watched_stock(stock_code, watch_type):
    return next((
        item for item in _normalized_watched_stocks()
        if item.get("stock_code") == stock_code and item.get("watch_type") == watch_type
    ), None)

def _stock_name_for(stock_code):
    for stock in load_stock_universe():
        if stock.get("code") == stock_code:
            return stock.get("name") or stock_code
    holding = next((item for item in trading_state.get("held_stocks", []) if item.get("code") == stock_code), None)
    return (holding or {}).get("name") or stock_code

def _observe_trade_review_market(market_data):
    try:
        trade_journal.observe_market(market_data)
        if scouter and hasattr(scouter, "latest_market_state"):
            trade_journal.observe_latest_states(scouter.latest_market_state)
    except Exception as e:
        print(f"매매 검증 DB 기록 오류: {e}")

def _latest_market_state(stock_code):
    if not stock_code or not scouter or not hasattr(scouter, "latest_market_state"):
        return {}
    return scouter.latest_market_state.get(stock_code) or {}

def _parse_iso_datetime(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None

def _is_recent_timestamp(value, now=None):
    timestamp = _parse_iso_datetime(value)
    if not timestamp:
        return False
    now = now or datetime.now()
    return 0 <= (now - timestamp).total_seconds() <= LIVE_DATA_ACTIVE_SECONDS

def _has_recent_market_data(stock_code):
    market_state = _latest_market_state(stock_code)
    now = datetime.now()
    return (
        _is_recent_timestamp(market_state.get("last_tick_at"), now) or
        _is_recent_timestamp(market_state.get("last_orderbook_at"), now)
    )

def _has_recent_buy_data(stock_code):
    market_state = _latest_market_state(stock_code)
    now = datetime.now()
    return (
        _is_recent_timestamp(market_state.get("last_tick_at"), now) and
        _is_recent_timestamp(market_state.get("last_orderbook_at"), now)
    )

def _market_data_health(stock_code):
    market_state = _latest_market_state(stock_code)
    now = datetime.now()
    tick_ok = _is_recent_timestamp(market_state.get("last_tick_at"), now)
    orderbook_ok = _is_recent_timestamp(market_state.get("last_orderbook_at"), now)
    missing = []
    if not tick_ok:
        missing.append("실시간 체결")
    if not orderbook_ok:
        missing.append("실시간 호가")
    if missing:
        return False, f"{', '.join(missing)} 데이터가 {LIVE_DATA_ACTIVE_SECONDS}초 이내에 갱신되지 않아 주문을 보류합니다."
    return True, "실시간 체결/호가 데이터 정상"

def _pause_reason(settings):
    if settings.get("trading_paused"):
        return "설정 메뉴에서 자동매매가 일시정지되어 있습니다."
    if runtime_safety_state.get("auto_paused"):
        return runtime_safety_state.get("pause_reason") or "자동 킬스위치가 작동했습니다."
    return None

def _execution_mode(settings):
    mode = settings.get("execution_mode") or DEFAULT_OPERATION_SETTINGS["execution_mode"]
    if mode == "live" and not LIVE_TRADING_ENABLED:
        return "dry_run"
    return mode

def _cooldown_message(watch_key, settings):
    if not settings.get("cooldown_enabled"):
        return None
    seconds = int(settings.get("reorder_cooldown_seconds") or 60)
    last_at = runtime_safety_state.get("last_order_attempt_at", {}).get(watch_key)
    last_dt = _parse_iso_datetime(last_at)
    if not last_dt:
        return None
    elapsed = (datetime.now() - last_dt).total_seconds()
    if elapsed < seconds:
        return f"재주문 제한 작동: 마지막 주문 시도 후 {int(elapsed)}초 경과, {seconds}초까지 주문 보류"
    return None

def _price_guard_message(side, reference_price, trigger_price, settings, emergency_exit=False):
    if emergency_exit or not settings.get("price_guard_enabled") or not reference_price or not trigger_price:
        return None
    if side == "buy":
        drift_pct = ((reference_price - trigger_price) / trigger_price) * 100
        limit = settings.get("max_buy_price_drift_pct") or 1.0
        if drift_pct > limit:
            return f"매수 가격 급변 보류: 신호가 대비 주문 기준가가 {drift_pct:.2f}% 높아져 허용치 {limit}%를 초과했습니다."
    if side == "sell":
        drift_pct = ((trigger_price - reference_price) / trigger_price) * 100
        limit = settings.get("max_sell_price_drift_pct") or 1.5
        if drift_pct > limit:
            return f"매도 가격 급변 보류: 신호가 대비 매도 기준가가 {drift_pct:.2f}% 낮아져 허용치 {limit}%를 초과했습니다."
    return None

def _event_guard_message(stock_code, side, settings):
    if side != "buy" or not settings.get("event_guard_enabled"):
        return None
    blocked = set(settings.get("event_blocked_codes") or [])
    if stock_code in blocked:
        return f"이벤트 차단 종목({stock_code})으로 등록되어 신규 매수를 보류합니다."
    return None

def _account_loss_guard_message(account_snapshot, settings):
    if not settings.get("loss_kill_enabled") or not isinstance(account_snapshot, dict):
        return None
    profit_rate = _json_number((account_snapshot.get("summary") or {}).get("profit_rate"))
    threshold = settings.get("account_loss_stop_pct") or 3.0
    if profit_rate is not None and profit_rate <= -abs(threshold):
        message = f"계좌 평가손실률 {profit_rate:.2f}%가 자동정지 기준 -{threshold}%를 넘어 주문을 중지합니다."
        _trigger_auto_pause(message)
        return message
    return None

def _trigger_auto_pause(reason):
    if runtime_safety_state.get("auto_paused"):
        return
    runtime_safety_state["auto_paused"] = True
    runtime_safety_state["pause_reason"] = reason
    runtime_safety_state["paused_at"] = datetime.now().isoformat()
    _record_safety_event("auto_pause_triggered", reason)

def _mark_order_attempt(watch_key):
    runtime_safety_state.setdefault("last_order_attempt_at", {})[watch_key] = datetime.now().isoformat()

def _register_order_result(success, settings, message=""):
    if success:
        runtime_safety_state["consecutive_order_failures"] = 0
        return
    failures = int(runtime_safety_state.get("consecutive_order_failures") or 0) + 1
    runtime_safety_state["consecutive_order_failures"] = failures
    if settings.get("failure_kill_enabled") and failures >= int(settings.get("max_consecutive_order_failures") or 3):
        _trigger_auto_pause(f"연속 주문 실패 {failures}회로 자동매매를 중지합니다. 마지막 실패: {message}")

def _safety_rejection(stock_code, watch_type, watch_key, message, **extra):
    _record_watch_event(stock_code, watch_type, "failed", message, **extra)
    execution = {
        "status": "safety_blocked",
        "quantity": 0,
        "watch_key": watch_key,
        "message": message,
        **extra
    }
    _record_safety_event("order_blocked", message, stock_code=stock_code, watch_type=watch_type, watch_key=watch_key, extra=extra)
    return execution

def _pre_order_safety_check(stock_code, watch_type, watch_key, reference_price, trigger_price, settings, emergency_exit=False):
    pause = _pause_reason(settings)
    if pause:
        return _safety_rejection(stock_code, watch_type, watch_key, pause, reference_price=reference_price)

    data_ok, data_message = _market_data_health(stock_code)
    if not data_ok:
        return _safety_rejection(stock_code, watch_type, watch_key, data_message, reference_price=reference_price)

    event_message = _event_guard_message(stock_code, watch_type, settings)
    if event_message:
        return _safety_rejection(stock_code, watch_type, watch_key, event_message, reference_price=reference_price)

    cooldown = _cooldown_message(watch_key, settings)
    if cooldown:
        return _safety_rejection(stock_code, watch_type, watch_key, cooldown, reference_price=reference_price)

    price_message = _price_guard_message(watch_type, reference_price, trigger_price, settings, emergency_exit=emergency_exit)
    if price_message:
        return _safety_rejection(stock_code, watch_type, watch_key, price_message, reference_price=reference_price, trigger_price=trigger_price)
    return None

async def _sync_account_after_order(execution):
    snapshot, error = await _load_account_snapshot_async(force=True)
    if error:
        execution["post_order_account_sync"] = {"ok": False, "message": error}
        _record_safety_event("post_order_account_sync_failed", error, execution=execution)
        return None
    execution["post_order_account_sync"] = {
        "ok": True,
        "synced_at": datetime.now().isoformat(),
        "holdings_count": len(snapshot.get("holdings", [])),
        "cash": (snapshot.get("summary") or {}).get("cash"),
        "balance": (snapshot.get("summary") or {}).get("balance")
    }
    return snapshot

def _attach_watch_context(market_data):
    if not isinstance(market_data, dict):
        return market_data
    stock_code = market_data.get("stock_code")
    if not stock_code:
        return market_data
    market_data.pop("watch_context", None)

    watches = [
        item for item in _normalized_watched_stocks()
        if item.get("stock_code") == stock_code and item.get("watch_type") == "sell"
    ]
    watches.extend([
        item for item in _normalized_watched_stocks()
        if item.get("stock_code") == stock_code and item.get("watch_type") == "buy"
    ])
    if not watches:
        return market_data

    watch = None
    for item in watches:
        watch_type = item.get("watch_type") or "buy"
        watch_key = _watch_key(stock_code, watch_type)
        progress = _get_watch_progress(watch_key)
        if not progress.get("completed"):
            watch = item
            break
    if not watch:
        return market_data

    watch_type = watch.get("watch_type") or "buy"
    buy_point = _json_number(watch.get("buy_point"))
    sell_point = _json_number(watch.get("sell_point"))
    if watch_type == "buy" and not buy_point:
        return market_data

    watch_key = _watch_key(stock_code, watch_type)
    progress = _get_watch_progress(watch_key)
    if progress.get("completed"):
        return market_data

    market_data["watch_context"] = {
        **watch,
        "watch_key": watch_key,
        "order_progress_pct": round((_json_number(progress.get("ordered_ratio")) or 0) * 100),
        "watch_lower_bound": round(buy_point * 0.9, 2) if buy_point else None,
        "watch_upper_bound": round(buy_point * 1.08, 2) if buy_point else None,
        "sell_point": sell_point
    }
    return market_data

def _json_number(value):
    try:
        if pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None

async def _load_account_snapshot_async(force=False):
    if not kis_api or not kis_api.access_token:
        return None, "KIS API 초기화 중입니다."

    if not force:
        with account_cache_lock:
            cached_at = account_cache.get("created_at")
            cached_snapshot = account_cache.get("snapshot")
            if cached_at and cached_snapshot:
                age = (datetime.now() - cached_at).total_seconds()
                if age <= ACCOUNT_CACHE_SECONDS:
                    return cached_snapshot, None

    raw = await kis_api.get_domestic_balance()
    if not isinstance(raw, dict):
        return None, "잔고 조회 응답을 해석할 수 없습니다."
    if str(raw.get("rt_cd", "0")) != "0":
        return None, raw.get("msg1") or "잔고 조회 실패"

    account_snapshot = _normalize_account_balance(raw)
    trading_state["held_stocks"] = account_snapshot["holdings"]
    trading_state["account_balance"] = account_snapshot["summary"].get("balance") or 0
    with account_cache_lock:
        account_cache["created_at"] = datetime.now()
        account_cache["snapshot"] = account_snapshot
    return account_snapshot, None

async def _load_buyable_cash_async(stock_code, reference_price):
    if not kis_api or not kis_api.access_token:
        return None, "KIS API 초기화 중입니다."
    try:
        raw = await kis_api.get_buyable_cash(stock_code, order_price=0, order_type="01")
    except Exception as e:
        return None, str(e)

    if not isinstance(raw, dict):
        return None, "매수 가능 금액 응답을 해석할 수 없습니다."
    if str(raw.get("rt_cd", "0")) != "0":
        return None, raw.get("msg1") or "매수 가능 금액 조회 실패"

    output = raw.get("output") or raw.get("output1") or raw.get("output2") or {}
    if isinstance(output, list):
        output = output[0] if output else {}
    if not isinstance(output, dict):
        return None, None

    for field in ["ord_psbl_cash", "ord_psbl_amt", "nrcvb_buy_amt", "dnca_tot_amt", "nxdy_excc_amt"]:
        value = _json_number(output.get(field))
        if value is not None:
            return value, None

    max_qty = _json_number(output.get("max_buy_qty") or output.get("ord_psbl_qty"))
    if max_qty is not None and reference_price:
        return max_qty * reference_price, None
    return None, None

def _calculate_buy_quantity(cash, price, allocation_ratio):
    cash = _json_number(cash) or 0
    price = _json_number(price) or 0
    allocation_ratio = _json_number(allocation_ratio) or 0
    if cash <= 0 or price <= 0 or allocation_ratio <= 0:
        return 0, 0

    budget = cash * allocation_ratio
    if budget >= price:
        return int(budget // price), budget
    if cash >= price:
        return 1, budget
    return 0, budget

def _calculate_sell_quantity(available_quantity, allocation_ratio):
    available_quantity = int(_json_number(available_quantity) or 0)
    allocation_ratio = _json_number(allocation_ratio) or 0
    if available_quantity <= 0 or allocation_ratio <= 0:
        return 0
    if allocation_ratio >= 0.999:
        return available_quantity
    quantity = int(available_quantity * allocation_ratio)
    return max(1, min(available_quantity, quantity))

def _holding_for(account_snapshot, stock_code):
    if not isinstance(account_snapshot, dict):
        return None
    return next((
        item for item in account_snapshot.get("holdings", [])
        if item.get("code") == stock_code
    ), None)

def _format_krw(value):
    return f"{int(round(_json_number(value) or 0)):,}원"

def _first_dict(raw, *keys):
    if not isinstance(raw, dict):
        return {}
    for key in keys:
        value = raw.get(key)
        if isinstance(value, list):
            if value and isinstance(value[0], dict):
                return value[0]
        elif isinstance(value, dict):
            return value
    return {}

def _normalize_index_snapshot(name, code, raw):
    output = _first_dict(raw, "output1", "output", "output2")
    value = (
        _json_number(output.get("bstp_nmix_prpr")) or
        _json_number(output.get("stck_prpr")) or
        _json_number(output.get("stck_clpr")) or
        _json_number(output.get("close")) or
        _json_number(output.get("clpr"))
    )
    change = (
        _json_number(output.get("bstp_nmix_prdy_vrss")) or
        _json_number(output.get("prdy_vrss")) or
        _json_number(output.get("stck_prdy_vrss"))
    )
    change_rate = (
        _json_number(output.get("bstp_nmix_prdy_ctrt")) or
        _json_number(output.get("prdy_ctrt")) or
        _json_number(output.get("stck_prdy_ctrt"))
    )
    return {
        "name": name,
        "code": code,
        "value": value,
        "change": change,
        "change_rate": change_rate,
        "open": _json_number(output.get("bstp_nmix_oprc")) or _json_number(output.get("stck_oprc")),
        "high": _json_number(output.get("bstp_nmix_hgpr")) or _json_number(output.get("stck_hgpr")),
        "low": _json_number(output.get("bstp_nmix_lwpr")) or _json_number(output.get("stck_lwpr")),
        "raw_message": raw.get("msg1") if isinstance(raw, dict) else None,
        "ok": isinstance(raw, dict) and str(raw.get("rt_cd", "0")) == "0"
    }

async def _fetch_market_index_snapshot_async():
    now = datetime.now()
    cached_at = market_index_cache.get("created_at")
    cached_snapshot = market_index_cache.get("snapshot")
    if cached_at and cached_snapshot and (now - cached_at).total_seconds() <= MARKET_INDEX_CACHE_SECONDS:
        return cached_snapshot

    snapshot = {
        "timestamp": now.isoformat(),
        "source": "KIS daily index price",
        "indices": {}
    }
    if not kis_api or not kis_api.access_token:
        snapshot["error"] = "KIS API 초기화 전이라 지수 스냅샷을 기록하지 못했습니다."
        return snapshot

    for name, code in [("KOSPI", "0001"), ("KOSDAQ", "1001")]:
        try:
            raw = await kis_api.get_daily_index_price(code, input_date=date.today().strftime("%Y%m%d"))
            snapshot["indices"][name] = _normalize_index_snapshot(name, code, raw)
        except Exception as e:
            snapshot["indices"][name] = {"name": name, "code": code, "error": str(e), "ok": False}

    market_index_cache["created_at"] = now
    market_index_cache["snapshot"] = snapshot
    return snapshot

async def _create_trade_review_for_order(trade_signal, execution):
    try:
        index_snapshot = await _fetch_market_index_snapshot_async()
        review = trade_journal.create_trade_review(
            trade_signal,
            execution,
            stock_name=_stock_name_for(trade_signal.get("target_stock")),
            index_snapshot=index_snapshot
        )
        return review
    except Exception as e:
        print(f"매매 검증 DB 생성 오류: {e}")
        return None

def _raw_order_output(raw_order):
    if not isinstance(raw_order, dict):
        return {}
    output = raw_order.get("output") or {}
    if isinstance(output, list):
        return output[0] if output else {}
    return output if isinstance(output, dict) else {}

def _learning_factor_payload(metrics):
    metrics = metrics or {}
    payload = {}
    for key in LEARNING_FACTOR_KEYS:
        value = metrics.get(key)
        if value is None:
            continue
        payload[key] = value
    return payload

def _record_buy_execution_log(trade_signal, execution, progress_after=None):
    metrics = trade_signal.get("metrics") or {}
    stock_code = trade_signal.get("target_stock")
    quantity = _json_number(execution.get("quantity")) or 0
    buy_price = _json_number(execution.get("reference_price")) or _json_number(trade_signal.get("price")) or 0
    allocation_ratio = _json_number(execution.get("allocation_ratio")) or 0
    order_output = _raw_order_output(execution.get("raw_order"))
    payload = {
        "timestamp": datetime.now().isoformat(),
        "event": "buy_order_accepted",
        "fill_note": "시장가 매수 주문 접수 성공 기준 기록입니다. 실제 체결가는 KIS 체결통보/체결조회 연동 시 갱신 대상입니다.",
        "stock_code": stock_code,
        "buy_price": buy_price,
        "buy_amount": quantity * buy_price,
        "quantity": quantity,
        "allocation_ratio": allocation_ratio,
        "allocation_pct": round(allocation_ratio * 100, 2),
        "order_step": execution.get("order_step"),
        "order_progress_pct": round((_json_number((progress_after or {}).get("ordered_ratio")) or 0) * 100),
        "instant_trade_strength": _json_number(metrics.get("instant_trade_strength")),
        "day_trade_strength": _json_number(metrics.get("day_trade_strength")),
        "obi": _json_number(metrics.get("obi")),
        "obi_bid_ratio": _json_number(metrics.get("obi_bid_ratio")),
        "obi_bid_ratio_pct": round((_json_number(metrics.get("obi_bid_ratio")) or 0) * 100, 2) if metrics.get("obi_bid_ratio") is not None else None,
        "best_ask_price": _json_number(metrics.get("best_ask_price")),
        "best_bid_price": _json_number(metrics.get("best_bid_price")),
        "trigger_price": _json_number(execution.get("trigger_price")),
        "learning_factors": _learning_factor_payload(metrics),
        "watch_key": execution.get("watch_key"),
        "order_type": execution.get("order_type"),
        "fill_status": execution.get("fill_status"),
        "post_order_account_sync": execution.get("post_order_account_sync"),
        "kis_order_no": order_output.get("ODNO") or order_output.get("odno"),
        "kis_order_time": order_output.get("ORD_TMD") or order_output.get("ord_tmd"),
        "kis_message": execution.get("message")
    }
    append_jsonl(LOG_DIR / "buy-execution-log.jsonl", payload)
    return payload

def _record_sell_execution_log(trade_signal, execution, holding=None):
    metrics = trade_signal.get("metrics") or {}
    stock_code = trade_signal.get("target_stock")
    quantity = _json_number(execution.get("quantity")) or 0
    sell_price = _json_number(execution.get("reference_price")) or _json_number(trade_signal.get("price")) or 0
    allocation_ratio = _json_number(execution.get("allocation_ratio")) or 0
    order_output = _raw_order_output(execution.get("raw_order"))
    average_price = _json_number((holding or {}).get("average_price")) or 0
    estimated_profit = (sell_price - average_price) * quantity if average_price and sell_price else None
    payload = {
        "timestamp": datetime.now().isoformat(),
        "event": "sell_order_accepted",
        "fill_note": "시장가 매도 주문 접수 성공 기준 기록입니다. 실제 체결가는 KIS 체결통보/체결조회 연동 시 갱신 대상입니다.",
        "stock_code": stock_code,
        "sell_price": sell_price,
        "sell_amount": quantity * sell_price,
        "quantity": quantity,
        "allocation_ratio": allocation_ratio,
        "allocation_pct": round(allocation_ratio * 100, 2),
        "phase": trade_signal.get("phase"),
        "sell_reason": trade_signal.get("sell_reason"),
        "estimated_profit": estimated_profit,
        "average_price": average_price,
        "instant_trade_strength": _json_number(metrics.get("instant_trade_strength")),
        "day_trade_strength": _json_number(metrics.get("day_trade_strength")),
        "obi": _json_number(metrics.get("obi")),
        "obi_bid_ratio": _json_number(metrics.get("obi_bid_ratio")),
        "obi_bid_ratio_pct": round((_json_number(metrics.get("obi_bid_ratio")) or 0) * 100, 2) if metrics.get("obi_bid_ratio") is not None else None,
        "sell_warning_active": metrics.get("sell_warning_active"),
        "volume_divergence": metrics.get("volume_divergence"),
        "obv_divergence": metrics.get("obv_divergence"),
        "rsi_divergence": metrics.get("rsi_divergence"),
        "best_ask_price": _json_number(metrics.get("best_ask_price")),
        "best_bid_price": _json_number(metrics.get("best_bid_price")),
        "trigger_price": _json_number(execution.get("trigger_price")),
        "learning_factors": _learning_factor_payload(metrics),
        "watch_key": execution.get("watch_key"),
        "order_type": execution.get("order_type"),
        "fill_status": execution.get("fill_status"),
        "post_order_account_sync": execution.get("post_order_account_sync"),
        "kis_order_no": order_output.get("ODNO") or order_output.get("odno"),
        "kis_order_time": order_output.get("ORD_TMD") or order_output.get("ord_tmd"),
        "kis_message": execution.get("message")
    }
    append_jsonl(LOG_DIR / "sell-execution-log.jsonl", payload)
    return payload

async def _execute_trade_signal(trade_signal):
    if not isinstance(trade_signal, dict):
        return {"status": "not_supported", "quantity": 0, "message": "매매 신호 형식이 아닙니다."}
    if trade_signal.get("signal") == "buy":
        return await _execute_buy_signal(trade_signal)
    if trade_signal.get("signal") == "sell":
        return await _execute_sell_signal(trade_signal)
    return {"status": "not_supported", "quantity": 0, "message": "매수/매도 신호만 처리합니다."}

async def _execute_buy_signal(trade_signal):
    stock_code = trade_signal.get("target_stock")
    metrics = trade_signal.get("metrics") or {}
    settings = _load_operation_settings()
    watch_key = metrics.get("watch_key") or _watch_key(stock_code, "buy")
    trigger_price = _json_number(trade_signal.get("price")) or 0
    reference_price = (
        _json_number(metrics.get("best_ask_price")) or
        trigger_price or
        _json_number(metrics.get("best_bid_price"))
    )

    if not stock_code or reference_price <= 0:
        return {"status": "rejected", "quantity": 0, "message": "종목코드 또는 매수가가 없습니다."}

    safety_rejection = _pre_order_safety_check(stock_code, "buy", watch_key, reference_price, trigger_price, settings)
    if safety_rejection:
        return safety_rejection

    if _execution_mode(settings) == "observe_only":
        message = "검증모드: 매수 조건은 기록하지만 주문 수량 계산과 주문 전송은 하지 않습니다."
        _record_watch_event(stock_code, "buy", "dry_run", message, reference_price=reference_price)
        execution = {
            "status": "observe_only",
            "quantity": 0,
            "reference_price": reference_price,
            "trigger_price": trigger_price,
            "watch_key": watch_key,
            "message": message
        }
        append_jsonl(LOG_DIR / "order-execution-log.jsonl", {
            "timestamp": datetime.now().isoformat(),
            "trade_signal": trade_signal,
            "execution": execution
        })
        return execution

    progress = _get_watch_progress(watch_key)
    if progress.get("completed"):
        return {"status": "completed", "quantity": 0, "message": "감시 주문 100%가 완료되어 추가 주문을 중지했습니다.", "watch_key": watch_key}

    step_index = int(progress.get("step_index") or 0)
    if step_index >= len(WATCH_ORDER_STEPS):
        return {"status": "completed", "quantity": 0, "message": "감시 주문 100%가 완료되어 추가 주문을 중지했습니다.", "watch_key": watch_key}
    allocation_ratio = WATCH_ORDER_STEPS[step_index]

    account_snapshot, error = await _load_account_snapshot_async(force=True)
    if error:
        message = f"매수시점 도달 금액 {_format_krw(reference_price)} 계좌 조회 실패: {error}"
        _record_watch_event(stock_code, "buy", "failed", message, reference_price=reference_price, allocation_ratio=allocation_ratio)
        execution = {"status": "rejected", "quantity": 0, "message": error, "watch_key": watch_key}
        append_jsonl(LOG_DIR / "order-execution-log.jsonl", {
            "timestamp": datetime.now().isoformat(),
            "trade_signal": trade_signal,
            "execution": execution
        })
        return execution

    loss_guard = _account_loss_guard_message(account_snapshot, settings)
    if loss_guard:
        return _safety_rejection(stock_code, "buy", watch_key, loss_guard, reference_price=reference_price)

    account_cash = account_snapshot["summary"].get("cash") or account_snapshot["summary"].get("balance") or 0
    buyable_cash, buyable_error = await _load_buyable_cash_async(stock_code, reference_price)
    cash = buyable_cash if buyable_cash is not None else account_cash
    quantity, budget = _calculate_buy_quantity(cash, reference_price, allocation_ratio)
    if quantity < 1:
        message = f"매수시점 도달 금액 {_format_krw(reference_price)} 잔고 부족 매수 실패"
        _record_watch_event(
            stock_code,
            "buy",
            "failed",
            message,
            reference_price=reference_price,
            cash=cash,
            budget=budget,
            allocation_ratio=allocation_ratio,
            step=step_index + 1
        )
        execution = {
            "status": "rejected",
            "quantity": 0,
            "cash": cash,
            "account_cash": account_cash,
            "buyable_cash": buyable_cash,
            "budget": budget,
            "reference_price": reference_price,
            "allocation_ratio": allocation_ratio,
            "order_step": step_index + 1,
            "watch_key": watch_key,
            "message": message
        }
        append_jsonl(LOG_DIR / "order-execution-log.jsonl", {
            "timestamp": datetime.now().isoformat(),
            "trade_signal": trade_signal,
            "execution": execution
        })
        return {
            **execution,
            "message": message
        }

    execution = {
        "status": "dry_run",
        "quantity": quantity,
        "cash": cash,
        "account_cash": account_cash,
        "buyable_cash": buyable_cash,
        "buyable_cash_error": buyable_error,
        "budget": budget,
        "reference_price": reference_price,
        "trigger_price": trigger_price,
        "order_price": 0,
        "order_type": "market",
        "allocation_ratio": allocation_ratio,
        "order_step": step_index + 1,
        "live_trading": LIVE_TRADING_ENABLED,
        "watch_key": watch_key,
        "message": "실거래 잠금 상태라 시장가 주문 API는 호출하지 않았습니다."
    }

    _mark_order_attempt(watch_key)
    if _execution_mode(settings) == "live":
        raw_order = await kis_api.place_domestic_cash_order(stock_code, quantity, 0, side="buy", order_type="01")
        execution["raw_order"] = raw_order
        if isinstance(raw_order, dict) and str(raw_order.get("rt_cd", "1")) == "0":
            _register_order_result(True, settings)
            progress_after = _advance_watch_progress(watch_key)
            execution["status"] = "ordered"
            execution["message"] = raw_order.get("msg1") or "매수 주문 전송 완료"
            execution["fill_status"] = "accepted_pending_confirmation"
            execution["order_progress_pct"] = round((_json_number(progress_after.get("ordered_ratio")) or 0) * 100)
            execution["order_completed"] = bool(progress_after.get("completed"))
            await _sync_account_after_order(execution)
            buy_execution_log = _record_buy_execution_log(trade_signal, execution, progress_after)
            execution["buy_execution_log"] = buy_execution_log
            trade_review = await _create_trade_review_for_order(trade_signal, execution)
            if trade_review:
                execution["trade_review"] = trade_review
            _record_watch_event(
                stock_code,
                "buy",
                "ordered",
                f"{step_index + 1}차 시장가 매수 주문 전송: 기준금액 {_format_krw(reference_price)}, {quantity}주, 비중 {round(allocation_ratio * 100)}%",
                reference_price=reference_price,
                quantity=quantity,
                budget=budget,
                allocation_ratio=allocation_ratio,
                order_progress_pct=execution["order_progress_pct"]
            )
            if progress_after.get("completed"):
                _record_watch_event(
                    stock_code,
                    "buy",
                    "completed",
                    "감시 주문 완료: 40% + 30% + 30% 분할 주문이 모두 전송되어 감시를 중지합니다.",
                    order_progress_pct=100
                )
        else:
            execution["status"] = "order_failed"
            order_message = raw_order.get("msg1", "매수 주문 실패") if isinstance(raw_order, dict) else "매수 주문 실패"
            execution["message"] = order_message
            _register_order_result(False, settings, order_message)
            balance_words = ["잔고", "증거금", "주문가능", "부족"]
            if any(word in order_message for word in balance_words):
                event_message = f"매수시점 도달 금액 {_format_krw(reference_price)} 잔고 부족 매수 실패: {order_message}"
            else:
                event_message = f"매수시점 도달 금액 {_format_krw(reference_price)} 매수 주문 실패: {order_message}"
            _record_watch_event(
                stock_code,
                "buy",
                "failed",
                event_message,
                reference_price=reference_price,
                quantity=quantity,
                budget=budget,
                allocation_ratio=allocation_ratio,
                step=step_index + 1
            )
    else:
        _record_watch_event(
            stock_code,
            "buy",
            "dry_run",
            f"{step_index + 1}차 시장가 매수 조건 도달: 기준금액 {_format_krw(reference_price)}, {quantity}주 산정. 실거래 잠금으로 주문은 보내지 않음",
            reference_price=reference_price,
            quantity=quantity,
            budget=budget,
            allocation_ratio=allocation_ratio
        )

    append_jsonl(LOG_DIR / "order-execution-log.jsonl", {
        "timestamp": datetime.now().isoformat(),
        "trade_signal": trade_signal,
        "execution": execution
    })
    return execution

async def _execute_sell_signal(trade_signal):
    stock_code = trade_signal.get("target_stock")
    metrics = trade_signal.get("metrics") or {}
    settings = _load_operation_settings()
    sell_watch = _watched_stock(stock_code, "sell")
    watch_key = _watch_key(stock_code, "sell")
    trigger_price = _json_number(trade_signal.get("price")) or 0
    reference_price = (
        _json_number(metrics.get("best_bid_price")) or
        trigger_price or
        _json_number(metrics.get("best_ask_price"))
    )
    allocation_ratio = _json_number(trade_signal.get("allocation_ratio")) or 0.3
    emergency_exit = bool(
        trade_signal.get("phase") == "emergency_exit" or
        metrics.get("liquidity_emergency") or
        trade_signal.get("sell_reason") == "liquidity_emergency"
    )

    if not stock_code or reference_price <= 0:
        return {"status": "rejected", "quantity": 0, "message": "종목코드 또는 매도가가 없습니다."}
    if not sell_watch:
        return {
            "status": "rejected",
            "quantity": 0,
            "message": "매도 감시로 등록된 보유종목만 자동 매도합니다.",
            "watch_key": watch_key
        }

    safety_rejection = _pre_order_safety_check(
        stock_code,
        "sell",
        watch_key,
        reference_price,
        trigger_price,
        settings,
        emergency_exit=emergency_exit
    )
    if safety_rejection:
        return safety_rejection

    if _execution_mode(settings) == "observe_only":
        message = "검증모드: 매도 조건은 기록하지만 주문 수량 계산과 주문 전송은 하지 않습니다."
        _record_watch_event(stock_code, "sell", "dry_run", message, reference_price=reference_price)
        execution = {
            "status": "observe_only",
            "quantity": 0,
            "reference_price": reference_price,
            "trigger_price": trigger_price,
            "watch_key": watch_key,
            "message": message
        }
        append_jsonl(LOG_DIR / "order-execution-log.jsonl", {
            "timestamp": datetime.now().isoformat(),
            "trade_signal": trade_signal,
            "execution": execution
        })
        return execution

    account_snapshot, error = await _load_account_snapshot_async(force=True)
    if error:
        message = f"매도시점 도달 금액 {_format_krw(reference_price)} 계좌 조회 실패: {error}"
        _record_watch_event(stock_code, "sell", "failed", message, reference_price=reference_price, allocation_ratio=allocation_ratio)
        execution = {"status": "rejected", "quantity": 0, "message": error, "watch_key": watch_key}
        append_jsonl(LOG_DIR / "order-execution-log.jsonl", {
            "timestamp": datetime.now().isoformat(),
            "trade_signal": trade_signal,
            "execution": execution
        })
        return execution

    progress = _get_watch_progress(watch_key)
    holding = _holding_for(account_snapshot, stock_code)
    if not holding:
        was_completed = bool(progress.get("completed"))
        progress_after = _mark_sell_fully_completed(watch_key)
        message = "완전 매도 완료: 보유수량이 없어 매도 감시를 종료합니다."
        if not was_completed:
            _record_watch_event(stock_code, "sell", "completed", message, reference_price=reference_price)
        return {
            "status": "completed",
            "quantity": 0,
            "message": message,
            "watch_key": watch_key,
            "order_progress_pct": round((_json_number(progress_after.get("ordered_ratio")) or 0) * 100)
        }

    if progress.get("completed"):
        return {
            "status": "completed",
            "quantity": 0,
            "message": "완전 매도 완료 상태라 추가 매도 주문을 중지했습니다.",
            "watch_key": watch_key
        }

    if _sell_ordered_today(progress) and not emergency_exit:
        return {
            "status": "daily_completed",
            "quantity": 0,
            "message": "오늘 1차 매도 완료 상태라 다음 거래일까지 추가 매도 주문을 중지합니다.",
            "watch_key": watch_key,
            "last_sell_date": progress.get("last_sell_date")
        }

    available_quantity = _json_number(holding.get("available_quantity")) or _json_number(holding.get("quantity")) or 0
    quantity = _calculate_sell_quantity(available_quantity, allocation_ratio)
    if quantity < 1:
        message = "주문가능 수량이 없어 매도 주문을 보낼 수 없습니다."
        _record_watch_event(stock_code, "sell", "failed", message, reference_price=reference_price, available_quantity=available_quantity)
        execution = {
            "status": "rejected",
            "quantity": 0,
            "available_quantity": available_quantity,
            "reference_price": reference_price,
            "allocation_ratio": allocation_ratio,
            "watch_key": watch_key,
            "message": message
        }
        append_jsonl(LOG_DIR / "order-execution-log.jsonl", {
            "timestamp": datetime.now().isoformat(),
            "trade_signal": trade_signal,
            "execution": execution
        })
        return execution

    execution = {
        "status": "dry_run",
        "quantity": quantity,
        "available_quantity": available_quantity,
        "reference_price": reference_price,
        "trigger_price": trigger_price,
        "order_price": 0,
        "order_type": "market",
        "allocation_ratio": allocation_ratio,
        "live_trading": LIVE_TRADING_ENABLED,
        "watch_key": watch_key,
        "message": "실거래 잠금 상태라 시장가 매도 주문 API는 호출하지 않았습니다."
    }

    _mark_order_attempt(watch_key)
    if _execution_mode(settings) == "live":
        raw_order = await kis_api.place_domestic_cash_order(stock_code, quantity, 0, side="sell", order_type="01")
        execution["raw_order"] = raw_order
        if isinstance(raw_order, dict) and str(raw_order.get("rt_cd", "1")) == "0":
            _register_order_result(True, settings)
            remaining_quantity = max(0, int(_json_number(available_quantity) or 0) - int(quantity))
            progress_after = _mark_sell_day_complete(
                watch_key,
                allocation_ratio,
                quantity,
                available_quantity,
                remaining_quantity
            )
            execution["status"] = "ordered"
            execution["message"] = raw_order.get("msg1") or "매도 주문 전송 완료"
            execution["fill_status"] = "accepted_pending_confirmation"
            execution["order_progress_pct"] = round((_json_number(progress_after.get("ordered_ratio")) or 0) * 100)
            execution["order_completed"] = bool(progress_after.get("completed"))
            execution["daily_order_completed"] = not execution["order_completed"]
            execution["remaining_quantity_after_order"] = remaining_quantity
            execution["sell_order_count"] = progress_after.get("sell_order_count")
            await _sync_account_after_order(execution)
            sell_execution_log = _record_sell_execution_log(trade_signal, execution, holding)
            execution["sell_execution_log"] = sell_execution_log
            trade_review = await _create_trade_review_for_order(trade_signal, execution)
            if trade_review:
                execution["trade_review"] = trade_review
            _record_watch_event(
                stock_code,
                "sell",
                "ordered",
                f"시장가 매도 주문 전송: 기준금액 {_format_krw(reference_price)}, {quantity}주, 비중 {round(allocation_ratio * 100)}%",
                reference_price=reference_price,
                quantity=quantity,
                allocation_ratio=allocation_ratio,
                order_progress_pct=execution["order_progress_pct"]
            )
            if execution["order_completed"]:
                _record_watch_event(
                    stock_code,
                    "sell",
                    "completed",
                    "완전 매도 완료: 마지막 매도 주문이 전송되어 매도 감시를 종료합니다.",
                    order_progress_pct=execution["order_progress_pct"],
                    remaining_quantity_after_order=remaining_quantity
                )
            else:
                _record_watch_event(
                    stock_code,
                    "sell",
                    "daily_completed",
                    "오늘 1차 매도 완료: 오늘은 추가 매도를 중지하고 다음 거래일 조건을 다시 감시합니다.",
                    order_progress_pct=execution["order_progress_pct"],
                    remaining_quantity_after_order=remaining_quantity
                )
        else:
            execution["status"] = "order_failed"
            order_message = raw_order.get("msg1", "매도 주문 실패") if isinstance(raw_order, dict) else "매도 주문 실패"
            execution["message"] = order_message
            _register_order_result(False, settings, order_message)
            _record_watch_event(
                stock_code,
                "sell",
                "failed",
                f"매도시점 도달 금액 {_format_krw(reference_price)} 매도 주문 실패: {order_message}",
                reference_price=reference_price,
                quantity=quantity,
                allocation_ratio=allocation_ratio
            )
    else:
        _record_watch_event(
            stock_code,
            "sell",
            "dry_run",
            f"시장가 매도 조건 도달: 기준금액 {_format_krw(reference_price)}, {quantity}주 산정. 실거래 잠금으로 주문은 보내지 않음",
            reference_price=reference_price,
            quantity=quantity,
            allocation_ratio=allocation_ratio
        )

    append_jsonl(LOG_DIR / "order-execution-log.jsonl", {
        "timestamp": datetime.now().isoformat(),
        "trade_signal": trade_signal,
        "execution": execution
    })
    return execution

def _load_account_snapshot():
    if not kis_api or not kis_api.access_token:
        return None, "KIS API 초기화 중입니다. 잠시 후 다시 시도해 주세요.", 503

    with account_cache_lock:
        cached_at = account_cache.get("created_at")
        cached_snapshot = account_cache.get("snapshot")
        if cached_at and cached_snapshot:
            age = (datetime.now() - cached_at).total_seconds()
            if age <= ACCOUNT_CACHE_SECONDS:
                return cached_snapshot, None, 200

        try:
            raw = asyncio.run(kis_api.get_domestic_balance())
            if not isinstance(raw, dict):
                return None, "잔고 조회 응답을 해석할 수 없습니다.", 502
            if str(raw.get("rt_cd", "0")) != "0":
                return None, raw.get("msg1") or "잔고 조회 실패", 502
            account_snapshot = _normalize_account_balance(raw)
            trading_state["held_stocks"] = account_snapshot["holdings"]
            trading_state["account_balance"] = account_snapshot["summary"].get("balance") or 0
            account_cache["created_at"] = datetime.now()
            account_cache["snapshot"] = account_snapshot
            return account_snapshot, None, 200
        except Exception as e:
            return None, str(e), 500

def _normalize_account_balance(raw):
    output1 = raw.get("output1") or []
    if isinstance(output1, dict):
        output1 = [output1]
    output2 = raw.get("output2") or []
    if isinstance(output2, list):
        totals = output2[0] if output2 else {}
    elif isinstance(output2, dict):
        totals = output2
    else:
        totals = {}

    holdings = []
    for row in output1:
        quantity = _json_number(row.get("hldg_qty")) or 0
        if quantity <= 0:
            continue
        current_price = _json_number(row.get("prpr")) or 0
        purchase_amount = _json_number(row.get("pchs_amt")) or 0
        evaluation_amount = _json_number(row.get("evlu_amt")) or current_price * quantity
        profit_loss = _json_number(row.get("evlu_pfls_amt")) or 0
        profit_rate = _json_number(row.get("evlu_pfls_rt"))
        if profit_rate is None and purchase_amount:
            profit_rate = profit_loss / purchase_amount * 100

        holdings.append({
            "code": row.get("pdno") or "",
            "name": row.get("prdt_name") or row.get("prdt_abrv_name") or "",
            "quantity": quantity,
            "available_quantity": _json_number(row.get("ord_psbl_qty")) or 0,
            "average_price": _json_number(row.get("pchs_avg_pric")) or 0,
            "current_price": current_price,
            "purchase_amount": purchase_amount,
            "evaluation_amount": evaluation_amount,
            "profit_loss": profit_loss,
            "profit_rate": profit_rate or 0
        })

    balance = (
        _json_number(totals.get("tot_evlu_amt")) or
        _json_number(totals.get("nass_amt")) or
        _json_number(totals.get("dnca_tot_amt")) or
        0
    )
    purchase_total = _json_number(totals.get("pchs_amt_smtl_amt")) or sum(item["purchase_amount"] for item in holdings)
    evaluation_total = _json_number(totals.get("evlu_amt_smtl_amt")) or _json_number(totals.get("scts_evlu_amt")) or sum(item["evaluation_amount"] for item in holdings)
    profit_loss = _json_number(totals.get("evlu_pfls_smtl_amt")) or sum(item["profit_loss"] for item in holdings)
    profit_rate = _json_number(totals.get("asst_icdc_erng_rt"))
    if profit_rate is None and purchase_total:
        profit_rate = profit_loss / purchase_total * 100

    summary = {
        "balance": balance,
        "total_assets": balance,
        "cash": _json_number(totals.get("dnca_tot_amt")) or _json_number(totals.get("nxdy_excc_amt")) or 0,
        "stock_evaluation": evaluation_total,
        "purchase_amount": purchase_total,
        "profit_loss": profit_loss,
        "profit_rate": profit_rate or 0,
        "holdings_count": len(holdings),
        "message": raw.get("msg1")
    }
    return {"summary": summary, "holdings": holdings}

def _chart_input_hour():
    now = datetime.now()
    market_open = now.replace(hour=9, minute=0, second=0, microsecond=0)
    market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if now < market_open:
        return "090000"
    if now > market_close:
        return "153000"
    return now.strftime("%H%M%S")

def _cached_chart_payload(stock_code, timeframe):
    cached = chart_cache.get((stock_code, timeframe))
    if not cached:
        return None
    age = (datetime.now() - cached["created_at"]).total_seconds()
    if age > CHART_CACHE_SECONDS:
        chart_cache.pop((stock_code, timeframe), None)
        return None
    return cached["payload"]

def _store_chart_payload(stock_code, timeframe, payload):
    chart_cache[(stock_code, timeframe)] = {
        "created_at": datetime.now(),
        "payload": payload
    }

def _extract_ohlcv_rows(raw):
    if not isinstance(raw, dict):
        return []
    rows = raw.get("output2") or raw.get("output") or []
    if isinstance(rows, dict):
        return [rows]
    return rows if isinstance(rows, list) else []

def _api_error_message(raw, fallback):
    if not isinstance(raw, dict):
        return fallback
    return raw.get("msg1") or raw.get("msg_cd") or fallback

def _is_rate_limit_error(message):
    return isinstance(message, str) and "거래건수" in message

def _minute_row_timestamp(row):
    today_text = date.today().strftime("%Y%m%d")
    date_text = (
        row.get("stck_bsop_date") or
        row.get("bsop_date") or
        row.get("date") or
        today_text
    )
    time_text = (
        row.get("stck_cntg_hour") or
        row.get("cntg_hour") or
        row.get("stck_hour") or
        row.get("hour") or
        row.get("time")
    )
    if not time_text:
        return None
    timestamp = pd.to_datetime(f"{date_text}{str(time_text).zfill(6)}", format="%Y%m%d%H%M%S", errors="coerce")
    return None if pd.isna(timestamp) else timestamp

async def _fetch_minute_rows(stock_code, interval, target_candles=CHART_TARGET_CANDLES):
    target_raw_rows = target_candles * interval
    # KIS 분봉 API는 한 번에 제한된 개수만 내려주므로, 기준 시각을 뒤로 넘기며 최근 봉을 채운다.
    max_calls = min(90, max(3, (target_raw_rows + 119) // 120 + 2))
    cursor_date = date.today().strftime("%Y%m%d")
    cursor_hour = _chart_input_hour()
    rows_by_timestamp = {}
    last_error = None

    empty_gap_count = 0
    for call_index in range(max_calls):
        raw, rows = await _fetch_historical_minute_page(stock_code, cursor_date, cursor_hour)
        if not rows and call_index == 0:
            fallback_raw = await kis_api.get_intraday_minute_ohlcv(stock_code, cursor_hour)
            rows = _extract_ohlcv_rows(fallback_raw)
            last_error = _api_error_message(fallback_raw, f"{interval}분봉 데이터 없음")
        elif not rows:
            last_error = _api_error_message(raw, f"{interval}분봉 데이터 없음")
            empty_gap_count += 1
            if empty_gap_count <= 10 and not _is_rate_limit_error(last_error):
                cursor_date = (datetime.strptime(cursor_date, "%Y%m%d").date() - timedelta(days=1)).strftime("%Y%m%d")
                cursor_hour = "153000"
                await asyncio.sleep(0.35)
                continue
            break
        empty_gap_count = 0

        new_count = 0
        earliest_timestamp = None
        for row in rows:
            timestamp = _minute_row_timestamp(row)
            if timestamp is None:
                continue
            key = timestamp.strftime("%Y%m%d%H%M%S")
            if key not in rows_by_timestamp:
                rows_by_timestamp[key] = row
                new_count += 1
            if earliest_timestamp is None or timestamp < earliest_timestamp:
                earliest_timestamp = timestamp

        if len(rows_by_timestamp) >= target_raw_rows:
            break
        if new_count == 0 or earliest_timestamp is None:
            break

        next_cursor = earliest_timestamp.to_pydatetime() - timedelta(minutes=1)
        cursor_date = next_cursor.strftime("%Y%m%d")
        cursor_hour = next_cursor.strftime("%H%M%S")
        await asyncio.sleep(0.35)

    rows = [rows_by_timestamp[key] for key in sorted(rows_by_timestamp)]
    return rows, last_error

async def _fetch_historical_minute_page(stock_code, cursor_date, cursor_hour):
    raw = None
    rows = []
    for attempt in range(3):
        raw = await kis_api.get_historical_minute_ohlcv(stock_code, cursor_date, cursor_hour)
        rows = _extract_ohlcv_rows(raw)
        message = _api_error_message(raw, "")
        if rows or not _is_rate_limit_error(message):
            return raw, rows
        await asyncio.sleep(1.05 + attempt * 0.5)
    return raw, rows

async def _fetch_period_rows(stock_code, period, span_days, target_rows=CHART_TARGET_CANDLES):
    end_day = date.today()
    rows_by_date = {}
    last_error = None

    for _ in range(4):
        start_date = (end_day - timedelta(days=span_days)).strftime("%Y%m%d")
        end_date = end_day.strftime("%Y%m%d")
        raw, rows = await _fetch_period_page(stock_code, start_date, end_date, period)
        if not rows:
            last_error = _api_error_message(raw, "기간 차트 데이터 없음")
            break

        new_count = 0
        earliest_date = None
        for row in rows:
            date_text = row.get("stck_bsop_date")
            timestamp = pd.to_datetime(date_text, format="%Y%m%d", errors="coerce")
            if pd.isna(timestamp):
                continue
            key = timestamp.strftime("%Y%m%d")
            if key not in rows_by_date:
                rows_by_date[key] = row
                new_count += 1
            if earliest_date is None or timestamp < earliest_date:
                earliest_date = timestamp

        if len(rows_by_date) >= target_rows:
            break
        if new_count == 0 or earliest_date is None:
            break

        end_day = earliest_date.date() - timedelta(days=1)
        await asyncio.sleep(0.35)

    rows = [rows_by_date[key] for key in sorted(rows_by_date)]
    return rows, last_error

async def _fetch_period_page(stock_code, start_date, end_date, period):
    raw = None
    rows = []
    for attempt in range(3):
        raw = await kis_api.get_daily_ohlcv(stock_code, start_date, end_date, period=period)
        rows = _extract_ohlcv_rows(raw)
        message = _api_error_message(raw, "")
        if rows or not _is_rate_limit_error(message):
            return raw, rows
        await asyncio.sleep(1.05 + attempt * 0.5)
    return raw, rows

def _ohlcv_frame(rows):
    df = pd.DataFrame(rows)
    df = df.rename(columns={
        "stck_bsop_date": "Date",
        "stck_oprc": "Open",
        "stck_hgpr": "High",
        "stck_lwpr": "Low",
        "stck_clpr": "Close",
        "acml_vol": "Volume"
    })
    required = ["Date", "Open", "High", "Low", "Close", "Volume"]
    if any(column not in df for column in required):
        return pd.DataFrame()

    df["Date"] = pd.to_datetime(df["Date"])
    df = df.set_index("Date").sort_index()
    return df[["Open", "High", "Low", "Close", "Volume"]].apply(pd.to_numeric, errors="coerce").dropna()

def _minute_ohlcv_frame(rows, interval):
    records = []
    for row in rows:
        timestamp = _minute_row_timestamp(row)
        if timestamp is None:
            continue

        close = _json_number(row.get("stck_prpr") or row.get("stck_clpr") or row.get("prpr"))
        open_price = _json_number(row.get("stck_oprc") or row.get("oprc") or close)
        high = _json_number(row.get("stck_hgpr") or row.get("hgpr") or close)
        low = _json_number(row.get("stck_lwpr") or row.get("lwpr") or close)
        volume = _json_number(
            row.get("cntg_vol") or
            row.get("acml_vol") or
            row.get("volume") or
            row.get("tday_rltv") or
            0
        )
        if close is None:
            continue

        records.append({
            "Date": timestamp,
            "Open": open_price if open_price is not None else close,
            "High": high if high is not None else close,
            "Low": low if low is not None else close,
            "Close": close,
            "Volume": volume or 0
        })

    if not records:
        return pd.DataFrame()

    df = pd.DataFrame(records).set_index("Date").sort_index()
    df = df[["Open", "High", "Low", "Close", "Volume"]].apply(pd.to_numeric, errors="coerce").dropna()
    if df.empty:
        return df

    return df.resample(f"{interval}min").agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum"
    }).dropna()

def _chart_rows(df, timeframe):
    if df.empty:
        return []

    if len(df) >= 60:
        df = calculate_ichimoku(df.copy())
    else:
        df = df.copy()
        for column in ["conversion_line", "base_line", "leading_span_1", "leading_span_2", "lagging_span"]:
            df[column] = None

    tail_count = CHART_TARGET_CANDLES
    df = df.tail(tail_count)
    candles = []
    for idx, row in df.iterrows():
        candles.append({
            "date": idx.strftime("%Y-%m-%d %H:%M") if timeframe not in {"D", "W", "M"} else idx.strftime("%Y-%m-%d"),
            "open": _json_number(row.get("Open")),
            "high": _json_number(row.get("High")),
            "low": _json_number(row.get("Low")),
            "close": _json_number(row.get("Close")),
            "volume": _json_number(row.get("Volume")),
            "conversion": _json_number(row.get("conversion_line")),
            "base": _json_number(row.get("base_line")),
            "span1": _json_number(row.get("leading_span_1")),
            "span2": _json_number(row.get("leading_span_2")),
            "lagging": _json_number(row.get("lagging_span"))
        })
    return candles

@app.route('/api/find-stocks', methods=['POST'])
def find_stocks():
    """조건 기반 종목 검색"""
    data = request.json or {}
    criteria = data.get('criteria', {})

    try:
        if not kis_api or not kis_api.access_token:
            return jsonify({"error": "KIS API 초기화 중입니다. 잠시 후 다시 검색해 주세요."}), 503
        scanner = StockSearchService(kis_api)
        found_stocks = asyncio.run(scanner.search(criteria))
        return jsonify(found_stocks)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# --- Socket.IO 이벤트 ---
@socketio.on('connect')
def handle_connect():
    """클라이언트 연결"""
    print("클라이언트 연결됨")
    emit('response', {'data': '서버에 연결되었습니다.'})

@socketio.on('disconnect')
def handle_disconnect():
    """클라이언트 연결 해제"""
    print("클라이언트 연결 해제됨")

@socketio.on('request_realtime_data')
def handle_realtime_data(data):
    """실시간 데이터 요청"""
    stock_code = data.get('stock_code')
    # 실시간 데이터를 클라이언트에 전송
    emit('realtime_data', {
        'stock_code': stock_code,
        'price': 70500,
        'volume': 1234567,
        'timestamp': datetime.now().isoformat()
    }, broadcast=True)

if __name__ == '__main__':
    # 백그라운드에서 에이전트 실행
    agent_thread = threading.Thread(target=run_trading_agents, daemon=True)
    agent_thread.start()
    
    # Flask 웹 서버 실행
    port = int(os.getenv("FLASK_PORT", "5500"))
    socketio.run(app, host='0.0.0.0', port=port, debug=False, allow_unsafe_werkzeug=True)
