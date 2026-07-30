import datetime
import json
import sqlite3
import threading
from pathlib import Path


def _now():
    return datetime.datetime.now()


def _iso(value=None):
    return (value or _now()).isoformat()


def _to_float(value, default=None):
    try:
        if value in (None, ""):
            return default
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return default


def _json_dumps(value):
    return json.dumps(value or {}, ensure_ascii=False, default=str)


def _json_loads(value):
    if not value:
        return {}
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}


def _trade_date():
    return _now().date().isoformat()


def _monitor_until():
    today = _now().date()
    return datetime.datetime.combine(today, datetime.time(15, 30, 30))


def _market_conditions(source):
    source = source or {}
    instant = _to_float(source.get("instant_trade_strength"))
    instant_sell = _to_float(source.get("instant_sell_strength"))
    day = _to_float(source.get("day_trade_strength"))
    obi = _to_float(source.get("obi"))
    obi_bid_ratio = _to_float(source.get("obi_bid_ratio"))
    total_bid_size = _to_float(source.get("total_bid_size"))
    total_ask_size = _to_float(source.get("total_ask_size"))
    orderbook_bid_ask_ratio = _to_float(source.get("orderbook_bid_ask_ratio"))
    if orderbook_bid_ask_ratio is None and total_bid_size and total_ask_size:
        orderbook_bid_ask_ratio = total_bid_size / total_ask_size
    bid_depth_drop_pct = _to_float(source.get("bid_depth_drop_pct"), 0) or 0
    short_price_change_pct = _to_float(source.get("short_price_change_pct"), 0) or 0
    instant_volume_rate = _to_float(source.get("instant_volume_rate"))
    volume_growth_rate = (
        _to_float(source.get("volume_growth_rate")) or
        _to_float(source.get("same_time_prev_volume_rate")) or
        _to_float(source.get("prev_volume_rate"))
    )
    trading_value_growth_rate = _to_float(source.get("trading_value_growth_rate"))
    buy_instant_ok = bool(instant is not None and instant >= 150)
    buy_day_ok = bool(day is not None and day >= 95)
    buy_day_exception_ok = bool(instant is not None and instant >= 200 and day is not None and day >= 90)
    buy_obi_ok = bool(obi_bid_ratio is not None and obi_bid_ratio >= 0.8)
    buy_condition_ok = bool(buy_instant_ok and (buy_day_ok or buy_day_exception_ok) and buy_obi_ok)

    sell_instant_break = bool(instant is not None and instant <= 80)
    sell_day_break = bool(day is not None and day <= 95)
    sell_obi_break = bool(obi_bid_ratio is not None and obi_bid_ratio <= 0.35)
    sell_break_count = sum([sell_instant_break, sell_day_break, sell_obi_break])
    bid_depth_collapse = bool(
        source.get("bid_depth_collapse") or
        (obi_bid_ratio is not None and obi_bid_ratio <= 0.25) or
        (orderbook_bid_ask_ratio is not None and orderbook_bid_ask_ratio <= 0.35) or
        (bid_depth_drop_pct >= 45 and (obi_bid_ratio is None or obi_bid_ratio <= 0.4))
    )
    sell_execution_cascade = bool(
        source.get("sell_execution_cascade") or
        (instant is not None and instant <= 60) or
        (instant is not None and instant <= 80 and short_price_change_pct <= -0.4) or
        (instant_sell is not None and instant_sell >= 170)
    )
    day_strength_collapse = bool(
        source.get("day_strength_collapse") or
        (day is not None and day <= 85) or
        (day is not None and day <= 90 and sell_execution_cascade)
    )
    money_flow_shock = bool(
        source.get("money_flow_shock") or
        bool(source.get("volume_surge")) or
        (instant_volume_rate is not None and instant_volume_rate >= 3.0) or
        (volume_growth_rate is not None and volume_growth_rate >= 3.0) or
        (trading_value_growth_rate is not None and trading_value_growth_rate >= 3.0)
    )
    price_air_pocket = bool(
        source.get("price_air_pocket") or
        (_to_float(source.get("price_change_pct"), 0) or 0) <= -1.0 or
        short_price_change_pct <= -1.2
    )
    liquidity_emergency = bool(
        source.get("liquidity_emergency") or
        (sell_execution_cascade and bid_depth_collapse) or
        (sell_execution_cascade and day_strength_collapse and money_flow_shock) or
        (bid_depth_collapse and day_strength_collapse and price_air_pocket)
    )

    return {
        "price": _to_float(source.get("price")),
        "observed_at": source.get("observed_at") or source.get("received_at") or _iso(),
        "instant_trade_strength": instant,
        "instant_sell_strength": instant_sell,
        "day_trade_strength": day,
        "obi": obi,
        "obi_bid_ratio": obi_bid_ratio,
        "obi_bid_ratio_pct": round(obi_bid_ratio * 100, 2) if obi_bid_ratio is not None else None,
        "obi_delta": _to_float(source.get("obi_delta")),
        "best_ask_price": _to_float(source.get("best_ask_price")),
        "best_bid_price": _to_float(source.get("best_bid_price")),
        "total_bid_size": total_bid_size,
        "total_ask_size": total_ask_size,
        "orderbook_bid_ask_ratio": orderbook_bid_ask_ratio,
        "bid_depth_drop_pct": bid_depth_drop_pct,
        "ask_depth_growth_pct": _to_float(source.get("ask_depth_growth_pct")),
        "volume": _to_float(source.get("volume")),
        "accumulated_volume": _to_float(source.get("accumulated_volume")),
        "accumulated_trading_value": _to_float(source.get("accumulated_trading_value")),
        "trading_value": _to_float(source.get("trading_value")) or _to_float(source.get("accumulated_trading_value")),
        "volume_growth_rate": volume_growth_rate,
        "trading_value_growth_rate": trading_value_growth_rate,
        "avg_trading_value20": _to_float(source.get("avg_trading_value20")),
        "prev_volume_rate": _to_float(source.get("prev_volume_rate")),
        "same_time_prev_volume_rate": _to_float(source.get("same_time_prev_volume_rate")),
        "turnover_rate": _to_float(source.get("turnover_rate")),
        "instant_trade_volume": _to_float(source.get("instant_trade_volume")),
        "instant_volume_rate": instant_volume_rate,
        "open_price": _to_float(source.get("open_price")),
        "high_price": _to_float(source.get("high_price")),
        "low_price": _to_float(source.get("low_price")),
        "weighted_avg_price": _to_float(source.get("weighted_avg_price")),
        "gap_pct": _to_float(source.get("gap_pct")),
        "ma5": _to_float(source.get("ma5")),
        "ma20": _to_float(source.get("ma20")),
        "ma60": _to_float(source.get("ma60")),
        "ma5_distance_pct": _to_float(source.get("ma5_distance_pct")),
        "ma20_distance_pct": _to_float(source.get("ma20_distance_pct")),
        "ma60_distance_pct": _to_float(source.get("ma60_distance_pct")),
        "recommendation_score": _to_float(source.get("recommendation_score")),
        "ichimoku_score": _to_float(source.get("ichimoku_score")),
        "wave_score": _to_float(source.get("wave_score")),
        "pattern_score": _to_float(source.get("pattern_score")),
        "analysis_scores": source.get("analysis_scores") if isinstance(source.get("analysis_scores"), dict) else {
            "ichimoku": _to_float(source.get("ichimoku_score")),
            "wave": _to_float(source.get("wave_score")),
            "pattern": _to_float(source.get("pattern_score")),
        },
        "theme": source.get("theme"),
        "source_tags": source.get("source_tags") if isinstance(source.get("source_tags"), list) else [],
        "is_theme_candidate": bool(source.get("is_theme_candidate")),
        "is_view_rank": bool(source.get("is_view_rank")),
        "is_interest_rank": bool(source.get("is_interest_rank")),
        "matched_conditions": source.get("matched_conditions") if isinstance(source.get("matched_conditions"), list) else [],
        "short_price_change_pct": short_price_change_pct,
        "day_trade_strength_buy_ok": buy_day_ok,
        "day_trade_strength_exception_ok": buy_day_exception_ok,
        "instant_trade_strength_buy_ok": buy_instant_ok,
        "obi_buy_ok": buy_obi_ok,
        "buy_condition_ok": buy_condition_ok,
        "sell_instant_break": sell_instant_break,
        "sell_day_break": sell_day_break,
        "sell_obi_break": sell_obi_break,
        "sell_break_count": sell_break_count,
        "sell_condition_ok": sell_break_count >= 2,
        "bid_depth_collapse": bid_depth_collapse,
        "sell_execution_cascade": sell_execution_cascade,
        "day_strength_collapse": day_strength_collapse,
        "money_flow_shock": money_flow_shock,
        "price_air_pocket": price_air_pocket,
        "liquidity_emergency": liquidity_emergency,
        "liquidity_emergency_reasons": source.get("liquidity_emergency_reasons") if isinstance(source.get("liquidity_emergency_reasons"), list) else [],
        "risk_priority": source.get("risk_priority") or ("absolute_liquidity_guard" if liquidity_emergency else "normal"),
        "sell_warning_active": bool(source.get("sell_warning_active")),
        "volume_divergence": bool(source.get("volume_divergence")),
        "obv_divergence": bool(source.get("obv_divergence")),
        "rsi_divergence": bool(source.get("rsi_divergence")),
        "rsi14": _to_float(source.get("rsi14")),
        "obv": _to_float(source.get("obv")),
        "mfi14": _to_float(source.get("mfi14")),
        "volume_profile_price_low": _to_float(source.get("volume_profile_price_low")),
        "volume_profile_price_high": _to_float(source.get("volume_profile_price_high")),
        "volume_profile_price_center": _to_float(source.get("volume_profile_price_center")),
        "volume_profile_role": source.get("volume_profile_role"),
        "volume_profile_distance_pct": _to_float(source.get("volume_profile_distance_pct")),
        "volume_profile_share": _to_float(source.get("volume_profile_share")),
        "investor_flow_available": bool(source.get("investor_flow_available")),
        "foreign_net_buy": _to_float(source.get("foreign_net_buy")),
        "institution_net_buy": _to_float(source.get("institution_net_buy")),
        "individual_net_buy": _to_float(source.get("individual_net_buy")),
        "pension_net_buy": _to_float(source.get("pension_net_buy")),
        "trust_net_buy": _to_float(source.get("trust_net_buy")),
        "foreign_institution_double_buy": bool(source.get("foreign_institution_double_buy")),
        "institution_consecutive_buy_days": _to_float(source.get("institution_consecutive_buy_days")),
        "foreign_consecutive_buy_days": _to_float(source.get("foreign_consecutive_buy_days")),
        "institution_recent_net_sum": _to_float(source.get("institution_recent_net_sum")),
        "foreign_recent_net_sum": _to_float(source.get("foreign_recent_net_sum")),
        "investor_flow_message": source.get("investor_flow_message"),
        "support_level": _to_float(source.get("support_level")),
        "resistance_level": _to_float(source.get("resistance_level")),
        "support_distance_pct": _to_float(source.get("support_distance_pct")),
        "trend": source.get("trend"),
        "factor_snapshot": source.get("factor_snapshot") if isinstance(source.get("factor_snapshot"), dict) else {},
        "last_tick_at": source.get("last_tick_at"),
        "last_orderbook_at": source.get("last_orderbook_at"),
        "received_at": source.get("received_at"),
    }


class TradingJournal:
    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._last_observed_second = {}
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS trade_reviews (
                    idx INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_date TEXT NOT NULL,
                    stock_code TEXT NOT NULL,
                    stock_name TEXT,
                    side TEXT NOT NULL,
                    reason TEXT,
                    watch_key TEXT,
                    order_status TEXT,
                    order_quantity REAL,
                    order_price REAL,
                    order_amount REAL,
                    allocation_ratio REAL,
                    triggered_at TEXT,
                    baseline_price REAL,
                    baseline_snapshot TEXT,
                    index_snapshot TEXT,
                    monitor_until TEXT,
                    outcome TEXT DEFAULT 'monitoring',
                    adverse_price REAL,
                    adverse_pct REAL,
                    adverse_at TEXT,
                    rebound_at TEXT,
                    rebound_snapshot TEXT,
                    favorable_price REAL,
                    favorable_pct REAL,
                    favorable_at TEXT,
                    peak_snapshot TEXT,
                    last_price REAL,
                    last_seen_at TEXT,
                    tick_count INTEGER DEFAULT 0,
                    tracking_mode TEXT DEFAULT 'baseline',
                    tracking_started_at TEXT,
                    tracking_reason TEXT,
                    turning_point_at TEXT,
                    turning_point_price REAL,
                    turning_point_pct REAL,
                    turning_point_snapshot TEXT,
                    completed INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS trade_review_ticks (
                    idx INTEGER PRIMARY KEY AUTOINCREMENT,
                    review_id INTEGER NOT NULL,
                    observed_at TEXT NOT NULL,
                    stock_code TEXT NOT NULL,
                    price REAL,
                    price_change_pct REAL,
                    instant_trade_strength REAL,
                    day_trade_strength REAL,
                    obi REAL,
                    obi_bid_ratio REAL,
                    tracking_mode TEXT,
                    condition_snapshot TEXT,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(review_id) REFERENCES trade_reviews(idx)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS trade_review_events (
                    idx INTEGER PRIMARY KEY AUTOINCREMENT,
                    review_id INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    stock_code TEXT NOT NULL,
                    side TEXT NOT NULL,
                    price REAL,
                    price_change_pct REAL,
                    message TEXT,
                    condition_snapshot TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(review_id) REFERENCES trade_reviews(idx)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trade_reviews_stock ON trade_reviews(stock_code, trade_date)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trade_reviews_active ON trade_reviews(completed, stock_code)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trade_review_ticks_review ON trade_review_ticks(review_id, observed_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_trade_review_events_review ON trade_review_events(review_id, event_date)")
            self._ensure_column(conn, "trade_reviews", "tracking_mode", "TEXT DEFAULT 'baseline'")
            self._ensure_column(conn, "trade_reviews", "tracking_started_at", "TEXT")
            self._ensure_column(conn, "trade_reviews", "tracking_reason", "TEXT")
            self._ensure_column(conn, "trade_reviews", "turning_point_at", "TEXT")
            self._ensure_column(conn, "trade_reviews", "turning_point_price", "REAL")
            self._ensure_column(conn, "trade_reviews", "turning_point_pct", "REAL")
            self._ensure_column(conn, "trade_reviews", "turning_point_snapshot", "TEXT")
            self._ensure_column(conn, "trade_review_ticks", "tracking_mode", "TEXT")

    def _ensure_column(self, conn, table, column, definition):
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def create_trade_review(self, trade_signal, execution, stock_name=None, index_snapshot=None):
        trade_signal = trade_signal or {}
        execution = execution or {}
        side = trade_signal.get("signal")
        stock_code = trade_signal.get("target_stock")
        price = _to_float(execution.get("reference_price")) or _to_float(trade_signal.get("price")) or 0
        quantity = _to_float(execution.get("quantity"), 0) or 0
        allocation_ratio = _to_float(execution.get("allocation_ratio")) or _to_float(trade_signal.get("allocation_ratio")) or 0
        metrics = trade_signal.get("metrics") or {}
        baseline = _market_conditions({**metrics, "price": price})
        now_iso = _iso()
        monitor_until = _monitor_until().isoformat()
        outcome = "monitoring"

        if side not in ("buy", "sell") or not stock_code or price <= 0 or quantity <= 0:
            return None

        with self._lock, self._connect() as conn:
            cursor = conn.execute("""
                INSERT INTO trade_reviews (
                    trade_date, stock_code, stock_name, side, reason, watch_key,
                    order_status, order_quantity, order_price, order_amount, allocation_ratio,
                    triggered_at, baseline_price, baseline_snapshot, index_snapshot,
                    monitor_until, outcome, adverse_price, favorable_price,
                    last_price, last_seen_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                _trade_date(),
                stock_code,
                stock_name or stock_code,
                side,
                trade_signal.get("reason") or trade_signal.get("sell_reason"),
                execution.get("watch_key") or metrics.get("watch_key"),
                execution.get("status"),
                quantity,
                price,
                quantity * price,
                allocation_ratio,
                now_iso,
                price,
                _json_dumps(baseline),
                _json_dumps(index_snapshot or {}),
                monitor_until,
                outcome,
                price,
                price,
                price,
                now_iso,
                now_iso,
                now_iso
            ))
            review_id = cursor.lastrowid
            self._insert_event(
                conn,
                review_id,
                "trade_opened",
                stock_code,
                side,
                price,
                0,
                f"{'매수' if side == 'buy' else '매도'} 주문 기준 검증 시작",
                baseline
            )
            conn.commit()
            return self.get_review(review_id)

    def observe_market(self, market_data):
        if not isinstance(market_data, dict):
            return []
        stock_code = market_data.get("stock_code")
        price = _to_float(market_data.get("price"))
        if not stock_code or price is None or price <= 0:
            return []

        observed_at = _now()
        observed_second = observed_at.replace(microsecond=0).isoformat()
        snapshot = _market_conditions({**market_data, "price": price})
        updates = []

        with self._lock, self._connect() as conn:
            reviews = conn.execute("""
                SELECT * FROM trade_reviews
                WHERE stock_code = ? AND completed = 0
                ORDER BY idx DESC
            """, (stock_code,)).fetchall()

            for review in reviews:
                monitor_until = self._parse_dt(review["monitor_until"])
                if monitor_until and observed_at > monitor_until:
                    self._complete_review(conn, review, "day_closed")
                    continue

                throttle_key = (review["idx"], observed_second)
                if self._last_observed_second.get(review["idx"]) == observed_second:
                    continue
                self._last_observed_second[review["idx"]] = observed_second

                review_snapshot = self._enrich_snapshot_for_review(review, snapshot, price)
                baseline_price = _to_float(review["baseline_price"], 0) or 0
                change_pct = ((price - baseline_price) / baseline_price * 100) if baseline_price else 0
                tracking_mode = self._tracking_mode_for_tick(review, price)
                note = self._tick_note(review, price, change_pct, review_snapshot, tracking_mode)
                self._insert_tick(conn, review["idx"], observed_second, stock_code, price, change_pct, review_snapshot, note, tracking_mode)
                update = self._update_review_from_tick(conn, review, observed_second, price, change_pct, review_snapshot)
                if update:
                    updates.append(update)

            conn.commit()
        return updates

    def _enrich_snapshot_for_review(self, review, snapshot, price):
        enriched = dict(snapshot)
        baseline = _json_loads(review["baseline_snapshot"])
        index_snapshot = _json_loads(review["index_snapshot"])
        baseline_price = _to_float(review["baseline_price"], 0) or 0
        enriched["baseline_price"] = baseline_price
        enriched["baseline_snapshot"] = baseline
        enriched["index_snapshot"] = index_snapshot
        enriched["index_change_rates"] = self._index_change_rates(index_snapshot)
        if review["side"] == "buy":
            adverse_price = _to_float(review["adverse_price"]) or baseline_price or price
            favorable_price = _to_float(review["favorable_price"]) or baseline_price or price
            enriched["post_trade_low"] = min(adverse_price, price)
            enriched["post_trade_low_pct"] = ((enriched["post_trade_low"] - baseline_price) / baseline_price * 100) if baseline_price else None
            enriched["post_trade_high"] = max(favorable_price, price)
            enriched["post_trade_high_pct"] = ((enriched["post_trade_high"] - baseline_price) / baseline_price * 100) if baseline_price else None
            enriched["turning_point_role"] = "buy_rebound_candidate"
        else:
            favorable_price = _to_float(review["favorable_price"]) or baseline_price or price
            adverse_price = _to_float(review["adverse_price"]) or baseline_price or price
            enriched["post_trade_high"] = max(favorable_price, price)
            enriched["post_trade_high_pct"] = ((enriched["post_trade_high"] - baseline_price) / baseline_price * 100) if baseline_price else None
            enriched["post_trade_low"] = min(adverse_price, price)
            enriched["post_trade_low_pct"] = ((enriched["post_trade_low"] - baseline_price) / baseline_price * 100) if baseline_price else None
            enriched["turning_point_role"] = "sell_downturn_candidate"
        return enriched

    def _index_change_rates(self, index_snapshot):
        indices = index_snapshot.get("indices") if isinstance(index_snapshot, dict) else {}
        if not isinstance(indices, dict):
            return {}
        return {
            name: _to_float(value.get("change_rate")) if isinstance(value, dict) else None
            for name, value in indices.items()
        }

    def observe_latest_states(self, latest_states):
        updates = []
        if isinstance(latest_states, dict):
            values = latest_states.values()
        else:
            values = latest_states or []
        for state in list(values):
            updates.extend(self.observe_market(state))
        return updates

    def list_reviews(self, stock_code=None, limit=80):
        self.complete_expired_reviews()
        limit = max(1, min(int(limit or 80), 300))
        with self._lock, self._connect() as conn:
            if stock_code:
                rows = conn.execute("""
                    SELECT * FROM trade_reviews
                    WHERE stock_code = ?
                    ORDER BY idx DESC
                    LIMIT ?
                """, (stock_code, limit)).fetchall()
            else:
                rows = conn.execute("""
                    SELECT * FROM trade_reviews
                    ORDER BY idx DESC
                    LIMIT ?
                """, (limit,)).fetchall()
            return [self._row_to_review(conn, row) for row in rows]

    def active_stock_codes(self):
        self.complete_expired_reviews()
        with self._lock, self._connect() as conn:
            rows = conn.execute("""
                SELECT DISTINCT stock_code FROM trade_reviews
                WHERE completed = 0
            """).fetchall()
            return [row["stock_code"] for row in rows if row["stock_code"]]

    def get_review(self, review_id):
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM trade_reviews WHERE idx = ?", (review_id,)).fetchone()
            if not row:
                return None
            review = self._row_to_review(conn, row, event_limit=30)
            ticks = conn.execute("""
                SELECT * FROM trade_review_ticks
                WHERE review_id = ?
                ORDER BY idx DESC
                LIMIT 300
            """, (review_id,)).fetchall()
            review["ticks"] = [self._tick_to_dict(row) for row in ticks]
            return review

    def complete_expired_reviews(self):
        now = _now()
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM trade_reviews WHERE completed = 0").fetchall()
            for row in rows:
                monitor_until = self._parse_dt(row["monitor_until"])
                if monitor_until and now > monitor_until:
                    self._complete_review(conn, row, "day_closed")
            conn.commit()

    def _update_review_from_tick(self, conn, review, observed_at, price, change_pct, snapshot):
        side = review["side"]
        review_id = review["idx"]
        outcome = review["outcome"] or "monitoring"
        events = []
        params = {
            "last_price": price,
            "last_seen_at": observed_at,
            "tick_count": int(review["tick_count"] or 0) + 1,
            "updated_at": _iso(),
        }

        if side == "buy":
            current_low = _to_float(review["adverse_price"]) or _to_float(review["baseline_price"]) or price
            baseline_price = _to_float(review["baseline_price"]) or 0
            if price < current_low:
                outcome = "buy_underwater"
                params.update({
                    "adverse_price": price,
                    "adverse_pct": change_pct,
                    "adverse_at": observed_at,
                    "tracking_mode": "adverse_buy_drop",
                })
                if not review["tracking_started_at"]:
                    params.update({
                        "tracking_started_at": observed_at,
                        "tracking_reason": "매수 후 기준가 이탈 하락 구간 1초 집중 수집",
                    })
                    events.append((
                        "intensive_tracking_started",
                        "매수 후 더 떨어지는 구간 1초 집중 수집 시작"
                    ))
                events.append(("post_buy_new_low", f"매수 후 추가 하락: {change_pct:.2f}%"))
            elif baseline_price and price < baseline_price:
                outcome = "buy_underwater"
                params["tracking_mode"] = "adverse_buy_drop"

            adverse_price = _to_float(params.get("adverse_price")) or current_low
            has_dropped = adverse_price < (_to_float(review["baseline_price"]) or 0)
            already_rebounded = bool(review["rebound_at"])
            if has_dropped and not already_rebounded and price > adverse_price and snapshot.get("buy_condition_ok"):
                outcome = "buy_rebound_condition_seen"
                params.update({
                    "rebound_at": observed_at,
                    "rebound_snapshot": _json_dumps(snapshot),
                    "turning_point_at": observed_at,
                    "turning_point_price": price,
                    "turning_point_pct": change_pct,
                    "turning_point_snapshot": _json_dumps(snapshot),
                    "tracking_mode": "buy_rebound_condition",
                })
                events.append((
                    "buy_rebound_condition",
                    "매수 후 하락 뒤 반등 매수조건 재점등: "
                    f"순간 {snapshot.get('instant_trade_strength')}, "
                    f"당일 {snapshot.get('day_trade_strength')}, "
                    f"OBI매수비율 {snapshot.get('obi_bid_ratio_pct')}%"
                ))

        elif side == "sell":
            current_high = _to_float(review["favorable_price"]) or _to_float(review["baseline_price"]) or price
            baseline_price = _to_float(review["baseline_price"]) or 0
            if price > current_high:
                outcome = "sell_too_early_watch"
                params.update({
                    "favorable_price": price,
                    "favorable_pct": change_pct,
                    "favorable_at": observed_at,
                    "peak_snapshot": _json_dumps(snapshot),
                    "tracking_mode": "adverse_sell_rise",
                })
                if not review["tracking_started_at"]:
                    params.update({
                        "tracking_started_at": observed_at,
                        "tracking_reason": "매도 후 기준가 돌파 상승 구간 1초 집중 수집",
                    })
                    events.append((
                        "intensive_tracking_started",
                        "매도 후 계속 올라가는 구간 1초 집중 수집 시작"
                    ))
                events.append((
                    "post_sell_new_high",
                    "매도 후 추가 상승 고점 갱신: "
                    f"{change_pct:.2f}%, 순간 {snapshot.get('instant_trade_strength')}, "
                    f"당일 {snapshot.get('day_trade_strength')}, "
                    f"OBI매수비율 {snapshot.get('obi_bid_ratio_pct')}%"
                ))
            elif baseline_price and price > baseline_price:
                outcome = "sell_too_early_watch"
                params["tracking_mode"] = "adverse_sell_rise"

            favorable_price = _to_float(params.get("favorable_price")) or current_high
            has_risen = favorable_price > (_to_float(review["baseline_price"]) or 0)
            already_turned = bool(review["turning_point_at"])
            pullback_seen = bool(
                has_risen and
                not already_turned and
                price < favorable_price and
                (snapshot.get("sell_condition_ok") or price <= favorable_price * 0.997)
            )
            if pullback_seen:
                outcome = "sell_turn_down_after_high"
                params.update({
                    "turning_point_at": observed_at,
                    "turning_point_price": price,
                    "turning_point_pct": change_pct,
                    "turning_point_snapshot": _json_dumps(snapshot),
                    "tracking_mode": "sell_turn_down_after_high",
                })
                events.append((
                    "sell_turn_down_after_high",
                    "매도 후 추가상승 뒤 하락 전환 후보 기록: "
                    f"{change_pct:.2f}%, 순간 {snapshot.get('instant_trade_strength')}, "
                    f"당일 {snapshot.get('day_trade_strength')}, "
                    f"OBI매수비율 {snapshot.get('obi_bid_ratio_pct')}%"
                ))

        params["outcome"] = outcome
        set_clause = ", ".join(f"{key} = ?" for key in params)
        conn.execute(
            f"UPDATE trade_reviews SET {set_clause} WHERE idx = ?",
            [*params.values(), review_id]
        )

        if events:
            for event_type, message in events:
                self._insert_event(conn, review_id, event_type, review["stock_code"], side, price, change_pct, message, snapshot)
            event_type, message = events[-1]
            return {"review_id": review_id, "event_type": event_type, "message": message}
        return None

    def _tracking_mode_for_tick(self, review, price):
        baseline = _to_float(review["baseline_price"]) or 0
        if review["side"] == "buy":
            if price < baseline:
                return "adverse_buy_drop"
            if review["rebound_at"]:
                return "buy_rebound_condition"
            return review["tracking_mode"] or "baseline"
        if review["side"] == "sell":
            if price > baseline:
                return "adverse_sell_rise"
            if review["turning_point_at"]:
                return "sell_turn_down_after_high"
            return review["tracking_mode"] or "baseline"
        return "baseline"

    def _tick_note(self, review, price, change_pct, snapshot, tracking_mode):
        if review["side"] == "buy":
            if tracking_mode == "adverse_buy_drop":
                if snapshot.get("buy_condition_ok"):
                    return "매수 후 추가 하락 집중 수집: 매수조건 재충족"
                return "매수 후 추가 하락 집중 수집"
            if tracking_mode == "buy_rebound_condition":
                return "매수 후 하락 뒤 반등조건 관찰"
            if price < (_to_float(review["baseline_price"]) or 0):
                if snapshot.get("buy_condition_ok"):
                    return "매수 후 하락 구간에서 매수조건 재충족"
                return "매수 후 하락 감시"
            return "매수 후 가격 감시"
        if review["side"] == "sell":
            if tracking_mode == "adverse_sell_rise":
                return "매도 후 추가 상승 집중 수집"
            if tracking_mode == "sell_turn_down_after_high":
                return "매도 후 추가 상승 뒤 하락 전환 관찰"
            if price > (_to_float(review["baseline_price"]) or 0):
                return "매도 후 추가 상승 감시"
            return "매도 후 가격 감시"
        return "감시"

    def _complete_review(self, conn, review, outcome):
        conn.execute("""
            UPDATE trade_reviews
            SET completed = 1, outcome = ?, updated_at = ?
            WHERE idx = ?
        """, (outcome, _iso(), review["idx"]))
        self._insert_event(
            conn,
            review["idx"],
            "monitoring_closed",
            review["stock_code"],
            review["side"],
            _to_float(review["last_price"]),
            None,
            "당일 기준 검증 모니터링 종료",
            {}
        )

    def _insert_tick(self, conn, review_id, observed_at, stock_code, price, change_pct, snapshot, note, tracking_mode):
        conn.execute("""
            INSERT INTO trade_review_ticks (
                review_id, observed_at, stock_code, price, price_change_pct,
                instant_trade_strength, day_trade_strength, obi, obi_bid_ratio,
                tracking_mode, condition_snapshot, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            review_id,
            observed_at,
            stock_code,
            price,
            change_pct,
            snapshot.get("instant_trade_strength"),
            snapshot.get("day_trade_strength"),
            snapshot.get("obi"),
            snapshot.get("obi_bid_ratio"),
            tracking_mode,
            _json_dumps(snapshot),
            note,
            _iso()
        ))

    def _insert_event(self, conn, review_id, event_type, stock_code, side, price, change_pct, message, snapshot):
        conn.execute("""
            INSERT INTO trade_review_events (
                review_id, event_type, event_date, stock_code, side,
                price, price_change_pct, message, condition_snapshot, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            review_id,
            event_type,
            _iso(),
            stock_code,
            side,
            price,
            change_pct,
            message,
            _json_dumps(snapshot),
            _iso()
        ))

    def _row_to_review(self, conn, row, event_limit=5, tick_limit=5):
        data = self._row_to_dict(row)
        for key in ["baseline_snapshot", "index_snapshot", "rebound_snapshot", "peak_snapshot", "turning_point_snapshot"]:
            data[key] = _json_loads(data.get(key))
        events = conn.execute("""
            SELECT * FROM trade_review_events
            WHERE review_id = ?
            ORDER BY idx DESC
            LIMIT ?
        """, (data["idx"], event_limit)).fetchall()
        data["recent_events"] = [self._event_to_dict(row) for row in events]
        ticks = conn.execute("""
            SELECT * FROM trade_review_ticks
            WHERE review_id = ?
            ORDER BY idx DESC
            LIMIT ?
        """, (data["idx"], tick_limit)).fetchall()
        data["recent_ticks"] = [self._tick_to_dict(row) for row in ticks]
        return data

    def _event_to_dict(self, row):
        data = self._row_to_dict(row)
        data["condition_snapshot"] = _json_loads(data.get("condition_snapshot"))
        return data

    def _tick_to_dict(self, row):
        data = self._row_to_dict(row)
        data["condition_snapshot"] = _json_loads(data.get("condition_snapshot"))
        return data

    def _row_to_dict(self, row):
        return {key: row[key] for key in row.keys()}

    def _parse_dt(self, value):
        if not value:
            return None
        try:
            return datetime.datetime.fromisoformat(str(value))
        except ValueError:
            return None
