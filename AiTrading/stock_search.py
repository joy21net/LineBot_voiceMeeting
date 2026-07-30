import asyncio
import csv
import datetime
import io
import ssl
import urllib.request
import zipfile
from pathlib import Path

import pandas as pd

from indicators import calculate_ichimoku
from kis_api import KISAPI

DATA_DIR = Path(__file__).resolve().parent / "data"
STOCK_UNIVERSE_PATH = Path(__file__).resolve().parent / "data" / "stock_universe.csv"
STOCK_MASTER_CACHE_PATH = DATA_DIR / "kis_stock_master.csv"
THEME_MASTER_CACHE_PATH = DATA_DIR / "kis_theme_code.csv"
KOSPI_MASTER_URL = "https://new.real.download.dws.co.kr/common/master/kospi_code.mst.zip"
KOSDAQ_MASTER_URL = "https://new.real.download.dws.co.kr/common/master/kosdaq_code.mst.zip"
THEME_MASTER_URL = "https://new.real.download.dws.co.kr/common/master/theme_code.mst.zip"
TECHNICAL_MODES = ("ichimoku", "wave")
PATTERN_MODES = ("long_surge", "supply_absorption", "oversold_pullback")
ANALYSIS_MODES = TECHNICAL_MODES + PATTERN_MODES
DEFAULT_RECOMMENDATION_MODES = TECHNICAL_MODES
MAX_SOURCE_CANDIDATES = 200
THEME_TOP_COUNT = 10
THEME_STOCK_LIMIT = 10
POPULAR_RANK_LIMIT = 100
CACHE_MAX_AGE_HOURS = 24


def _to_float(value, default=None):
    try:
        if value in (None, ""):
            return default
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return default


def _round_price(value):
    if value is None:
        return 0
    value = float(value)
    if value >= 100000:
        unit = 500
    elif value >= 50000:
        unit = 100
    elif value >= 10000:
        unit = 50
    elif value >= 5000:
        unit = 10
    else:
        unit = 5
    return int(round(value / unit) * unit)


def load_stock_universe(path=STOCK_UNIVERSE_PATH):
    with Path(path).open("r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _normalize_code(value):
    text = str(value or "").strip()
    digits = "".join(char for char in text if char.isdigit())
    if len(digits) >= 6:
        return digits[-6:]
    return text[-6:] if len(text) >= 6 else text


def _cache_is_fresh(path, max_age_hours=CACHE_MAX_AGE_HOURS):
    if not Path(path).exists():
        return False
    modified = datetime.datetime.fromtimestamp(Path(path).stat().st_mtime)
    return datetime.datetime.now() - modified < datetime.timedelta(hours=max_age_hours)


def _download_mst_rows(url):
    context = ssl._create_unverified_context()
    with urllib.request.urlopen(url, context=context, timeout=20) as response:
        payload = response.read()

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".mst")]
        if not names:
            return []
        with archive.open(names[0]) as file:
            return file.read().decode("cp949", errors="ignore").splitlines()


def _parse_stock_master_rows(rows, suffix_length, market):
    parsed = []
    for row in rows:
        head = row[:len(row) - suffix_length]
        code = _normalize_code(head[:9])
        name = head[21:].strip()
        if code and name:
            parsed.append({
                "code": code,
                "name": name,
                "sector": market,
                "market": market
            })
    return parsed


def _refresh_stock_master_cache(path=STOCK_MASTER_CACHE_PATH):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    rows.extend(_parse_stock_master_rows(_download_mst_rows(KOSPI_MASTER_URL), 228, "KOSPI"))
    rows.extend(_parse_stock_master_rows(_download_mst_rows(KOSDAQ_MASTER_URL), 222, "KOSDAQ"))

    seen = set()
    deduped = []
    for row in rows:
        if row["code"] in seen:
            continue
        seen.add(row["code"])
        deduped.append(row)

    with Path(path).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["code", "name", "sector", "market"])
        writer.writeheader()
        writer.writerows(deduped)
    return deduped


def load_stock_master(path=STOCK_MASTER_CACHE_PATH):
    try:
        if not _cache_is_fresh(path):
            return _refresh_stock_master_cache(path)
        with Path(path).open("r", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def _refresh_theme_master_cache(path=THEME_MASTER_CACHE_PATH):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for row in _download_mst_rows(THEME_MASTER_URL):
        code = _normalize_code(row[-10:])
        theme_code = row[:3].strip()
        theme_name = row[3:-10].strip()
        if code and theme_code and theme_name:
            rows.append({
                "theme_code": theme_code,
                "theme_name": theme_name,
                "code": code
            })

    with Path(path).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["theme_code", "theme_name", "code"])
        writer.writeheader()
        writer.writerows(rows)
    return rows


def load_theme_master(path=THEME_MASTER_CACHE_PATH):
    try:
        if not _cache_is_fresh(path):
            return _refresh_theme_master_cache(path)
        with Path(path).open("r", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


class StockSearchService:
    def __init__(self, kis_api=None, universe_path=STOCK_UNIVERSE_PATH):
        self.kis = kis_api or KISAPI()
        self.universe = load_stock_universe(universe_path)
        self._stock_master = None
        self._theme_master = None

    async def search(self, criteria):
        criteria = criteria or {}
        query = str(criteria.get("query") or "").strip().lower()
        modes = self._normalize_modes(criteria)
        mode_operator = self._normalize_mode_operator(criteria, modes)
        limit = int(criteria.get("limit") or 10)
        scan_limit = int(criteria.get("scan_limit") or (20 if query else MAX_SOURCE_CANDIDATES))

        if not self.kis.access_token:
            await self.kis.get_access_token()

        candidates = await self._select_candidates(query, scan_limit)
        results = []
        for stock in candidates:
            result = await self._analyze_stock(stock, modes, mode_operator)
            if result and (result["matched"] or query or result.get("score", 0) >= 45):
                result["near_match"] = bool(not result["matched"] and result.get("score", 0) >= 45)
                results.append(result)
            await asyncio.sleep(0.05)

        results.sort(key=lambda item: (item["matched"], item["score"]), reverse=True)
        return results[:limit]

    async def _select_candidates(self, query, scan_limit):
        if not query:
            return await self._select_source_candidates(scan_limit)

        matched = [
            stock for stock in self._combined_universe()
            if query in stock["code"].lower() or query in stock["name"].lower() or query in stock.get("sector", "").lower()
        ]
        return matched[:scan_limit]

    def _combined_universe(self):
        by_code = {}
        for stock in self.universe:
            code = _normalize_code(stock.get("code"))
            if code:
                by_code[code] = {**stock, "code": code}
        for stock in self._load_stock_master():
            code = _normalize_code(stock.get("code"))
            if code and code not in by_code:
                by_code[code] = {**stock, "code": code}
        return list(by_code.values())

    def _load_stock_master(self):
        if self._stock_master is None:
            self._stock_master = load_stock_master()
        return self._stock_master

    def _load_theme_master(self):
        if self._theme_master is None:
            self._theme_master = load_theme_master()
        return self._theme_master

    def _stock_name_map(self):
        names = {}
        for stock in self._combined_universe():
            code = _normalize_code(stock.get("code"))
            if code:
                names[code] = stock.get("name") or code
        return names

    def _themes_by_code(self):
        themes = {}
        for row in self._load_theme_master():
            code = _normalize_code(row.get("code"))
            theme_name = row.get("theme_name")
            if code and theme_name:
                themes.setdefault(code, []).append(theme_name)
        return themes

    def _codes_by_theme(self):
        codes = {}
        for row in self._load_theme_master():
            code = _normalize_code(row.get("code"))
            theme_name = row.get("theme_name")
            if code and theme_name:
                codes.setdefault(theme_name, []).append(code)
        return codes

    async def _select_source_candidates(self, scan_limit):
        scan_limit = min(max(1, int(scan_limit or MAX_SOURCE_CANDIDATES)), MAX_SOURCE_CANDIDATES)
        names = self._stock_name_map()
        source_map = {}

        def add_candidate(code, source_tag, source_score=0, name=None, sector=None):
            normalized = _normalize_code(code)
            if not normalized:
                return
            candidate = source_map.setdefault(normalized, {
                "code": normalized,
                "name": name or names.get(normalized) or normalized,
                "sector": sector or "-",
                "source_tags": [],
                "_source_score": 0
            })
            if name and candidate["name"] == normalized:
                candidate["name"] = name
            if sector and candidate.get("sector") in ("", "-"):
                candidate["sector"] = sector
            if source_tag and source_tag not in candidate["source_tags"]:
                candidate["source_tags"].append(source_tag)
            candidate["_source_score"] += source_score

        for item in await self._theme_candidates():
            add_candidate(
                item["code"],
                f"{item['theme_name']}테마",
                item.get("score", 0),
                name=names.get(item["code"]),
                sector=item["theme_name"]
            )

        hts_rows = await self._safe_kis_output(self.kis.get_hts_top_view(), "output1")
        for index, row in enumerate(hts_rows):
            add_candidate(
                row.get("mksc_shrn_iscd"),
                "조회",
                200 - index,
                name=row.get("hts_kor_isnm") or row.get("hts_kor_isnm1")
            )

        interest_rows = await self._safe_kis_output(self.kis.get_top_interest_stocks(), "output")
        for index, row in enumerate(interest_rows):
            rank = _to_float(row.get("data_rank"), index + 1) or index + 1
            add_candidate(
                row.get("mksc_shrn_iscd"),
                "관심",
                180 - rank,
                name=row.get("hts_kor_isnm"),
                sector=row.get("mrkt_div_cls_name")
            )

        candidates = sorted(
            source_map.values(),
            key=lambda item: (len(item["source_tags"]), item["_source_score"]),
            reverse=True
        )
        for candidate in candidates:
            candidate.pop("_source_score", None)
        return candidates[:scan_limit]

    async def _safe_kis_output(self, coroutine, key):
        try:
            response = await coroutine
            if isinstance(response, dict) and response.get("rt_cd") == "0":
                rows = response.get(key) or []
                return rows if isinstance(rows, list) else []
        except Exception:
            return []
        return []

    async def _theme_candidates(self):
        themes_by_code = self._themes_by_code()
        codes_by_theme = self._codes_by_theme()
        if not themes_by_code or not codes_by_theme:
            return []

        ranked_rows = await self._safe_kis_output(
            self.kis.get_fluctuation_rank(str(POPULAR_RANK_LIMIT)),
            "output"
        )
        ranked_codes = []
        theme_scores = {}
        for index, row in enumerate(ranked_rows):
            code = _normalize_code(row.get("stck_shrn_iscd") or row.get("mksc_shrn_iscd"))
            if not code:
                continue
            ranked_codes.append(code)
            change_rate = _to_float(row.get("prdy_ctrt") or row.get("data_rank"), 0) or 0
            for theme_name in themes_by_code.get(code, []):
                theme_scores[theme_name] = theme_scores.get(theme_name, 0) + max(0, 120 - index) + max(0, change_rate) * 3

        top_themes = [
            theme for theme, _score in sorted(theme_scores.items(), key=lambda item: item[1], reverse=True)[:THEME_TOP_COUNT]
        ]
        candidates = []
        for theme_index, theme_name in enumerate(top_themes):
            theme_codes = codes_by_theme.get(theme_name, [])
            ranked_theme_codes = [code for code in ranked_codes if code in theme_codes]
            ordered_codes = list(dict.fromkeys(ranked_theme_codes + theme_codes))
            for stock_index, code in enumerate(ordered_codes[:THEME_STOCK_LIMIT]):
                candidates.append({
                    "code": code,
                    "theme_name": theme_name,
                    "score": 300 - theme_index * 10 - stock_index
                })
        return candidates

    def _normalize_modes(self, criteria):
        modes = criteria.get("modes")
        if isinstance(modes, str):
            modes = [value.strip() for value in modes.split(",")]
        elif not isinstance(modes, list):
            mode = criteria.get("mode") or "all"
            modes = list(DEFAULT_RECOMMENDATION_MODES) if mode == "all" else [mode]

        selected = [mode for mode in modes if mode in ANALYSIS_MODES]
        return selected or list(DEFAULT_RECOMMENDATION_MODES)

    def _normalize_mode_operator(self, criteria, modes):
        has_pattern_mode = any(mode in PATTERN_MODES for mode in modes)
        has_technical_mode = any(mode in TECHNICAL_MODES for mode in modes)
        if has_pattern_mode and not has_technical_mode:
            return "or"

        operator = str(criteria.get("mode_operator") or "").lower()
        if operator in ("and", "or"):
            return operator
        return "and"

    async def _analyze_stock(self, stock, modes, mode_operator):
        code = stock["code"]
        today = datetime.date.today()
        start_date = (today - datetime.timedelta(days=180)).strftime("%Y%m%d")
        end_date = today.strftime("%Y%m%d")

        current_raw = await self.kis.get_current_price(code)
        await asyncio.sleep(0.18)
        daily_raw = await self.kis.get_daily_ohlcv(code, start_date, end_date)

        current = current_raw if isinstance(current_raw, dict) else {}
        daily = daily_raw if isinstance(daily_raw, dict) else {}

        df = self._daily_frame(daily)
        if df.empty:
            return self._fallback_result(stock, modes, current, mode_operator)

        technical = self._technical_snapshot(df)
        price = self._extract_current_price(current) or technical["close"]
        if price:
            technical = self._apply_live_price_to_technical(technical, price)

        patterns = self._pattern_snapshot(df)
        checks = {
            "ichimoku": self._check_ichimoku(technical),
            "wave": self._check_wave(technical),
            "long_surge": patterns["long_surge"],
            "supply_absorption": patterns["supply_absorption"],
            "oversold_pullback": patterns["oversold_pullback"]
        }
        analysis_scores = self._analysis_scores(technical, patterns)
        matched = self._matches_modes(modes, checks, mode_operator)
        score = self._score(checks, technical, analysis_scores, modes, mode_operator)
        buy_point = self._buy_point(technical)
        sell_point = self._sell_point(technical, price, buy_point)
        factor_snapshot = self._factor_snapshot(stock, technical, patterns, analysis_scores)

        return {
            "code": code,
            "name": stock["name"],
            "price": int(price or 0),
            "analysis": self._analysis_text(modes, checks, technical),
            "credit_available": False,
            "theme": stock.get("sector", "-"),
            "foreign_ratio": None,
            "buy_point": buy_point,
            "sell_point": sell_point,
            "matched": matched,
            "score": round(score, 2),
            "modes": modes,
            "mode_operator": mode_operator,
            "source_tags": stock.get("source_tags", []),
            "analysis_scores": analysis_scores,
            "factor_snapshot": factor_snapshot,
            "checks": checks,
            "metrics": {
                "support_level": technical.get("support_level"),
                "resistance_level": technical.get("resistance_level"),
                "support_distance_pct": technical.get("support_distance_pct"),
                "retracement_pct": technical.get("retracement_pct"),
                "trend": technical.get("trend"),
                "ma5": technical.get("ma5"),
                "ma20": technical.get("ma20"),
                "ma60": technical.get("ma60"),
                "ma5_distance_pct": technical.get("ma5_distance_pct"),
                "ma20_distance_pct": technical.get("ma20_distance_pct"),
                "ma60_distance_pct": technical.get("ma60_distance_pct"),
                "gap_pct": technical.get("gap_pct"),
                "rsi14": technical.get("rsi14"),
                "obv": technical.get("obv"),
                "volume_growth_rate": technical.get("volume_growth_rate"),
                "trading_value": technical.get("trading_value"),
                "trading_value_growth_rate": technical.get("trading_value_growth_rate"),
                "mfi14": technical.get("mfi14"),
                "volume_profile_price_center": technical.get("volume_profile_price_center"),
                "volume_profile_role": technical.get("volume_profile_role"),
                "volume_profile_distance_pct": technical.get("volume_profile_distance_pct"),
                **patterns["metrics"]
            }
        }

    def _fallback_result(self, stock, modes, current, mode_operator="and"):
        price = self._extract_current_price(current)
        if not price:
            return None

        checks = {
            "ichimoku": False,
            "wave": False,
            "long_surge": False,
            "supply_absorption": False,
            "oversold_pullback": False
        }
        matched = self._matches_modes(modes, checks, mode_operator)
        buy_point = _round_price(price * 0.98)
        sell_point = _round_price(price * 1.05)
        analysis_scores = {"ichimoku": 0, "wave": 0, "pattern": 0}

        return {
            "code": stock["code"],
            "name": stock["name"],
            "price": int(price),
            "analysis": "일봉 데이터 조회 제한으로 눌림목 판단 불가",
            "credit_available": False,
            "theme": stock.get("sector", "-"),
            "foreign_ratio": None,
            "buy_point": buy_point,
            "sell_point": sell_point,
            "matched": matched,
            "score": 0,
            "modes": modes,
            "mode_operator": mode_operator,
            "source_tags": stock.get("source_tags", []),
            "analysis_scores": analysis_scores,
            "factor_snapshot": {
                "analysis_scores": analysis_scores,
                "source_tags": stock.get("source_tags", []),
                "theme": stock.get("sector", "-")
            },
            "checks": checks,
            "metrics": {
                "support_level": None,
                "resistance_level": None,
                "support_distance_pct": None,
                "retracement_pct": None,
                "trend": "unknown",
                "long_surge": False,
                "supply_absorption": False,
                "oversold_pullback": False
            }
        }

    def _daily_frame(self, daily):
        rows = daily.get("output2") or []
        if not rows:
            return pd.DataFrame()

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

    def _technical_snapshot(self, df):
        ichimoku = calculate_ichimoku(df.copy())
        last = ichimoku.iloc[-1]
        close = _to_float(last.get("Close"))
        conversion = _to_float(last.get("conversion_line"))
        base = _to_float(last.get("base_line"))
        span1 = _to_float(last.get("leading_span_1"))
        span2 = _to_float(last.get("leading_span_2"))
        recent_low = _to_float(ichimoku["Low"].tail(20).min())
        recent_high = _to_float(ichimoku["High"].tail(20).max())
        swing_low = _to_float(ichimoku["Low"].tail(60).min())
        swing_high = _to_float(ichimoku["High"].tail(60).max())
        prev_close = _to_float(ichimoku["Close"].iloc[-2]) if len(ichimoku) >= 2 else None
        ma5 = _to_float(ichimoku["Close"].rolling(5).mean().iloc[-1])
        ma20 = _to_float(ichimoku["Close"].rolling(20).mean().iloc[-1])
        ma60 = _to_float(ichimoku["Close"].rolling(60).mean().iloc[-1])
        rsi14 = _to_float(self._rsi(ichimoku["Close"], 14).iloc[-1]) if len(ichimoku) >= 15 else None
        obv = _to_float(self._obv(ichimoku["Close"], ichimoku["Volume"]).iloc[-1]) if "Volume" in ichimoku else None
        latest_volume = _to_float(ichimoku["Volume"].iloc[-1], 0) or 0
        avg_volume20 = _to_float(ichimoku["Volume"].tail(20).mean(), 0) or 0
        avg_trading_value20 = _to_float((ichimoku["Close"] * ichimoku["Volume"]).tail(20).mean(), 0) or 0
        mfi14 = self._mfi(ichimoku)
        volume_profile = self._volume_profile_snapshot(ichimoku)

        support_candidates = [
            value for value in [base, span1, span2, recent_low]
            if value is not None and close is not None and value <= close
        ]
        support = max(support_candidates) if support_candidates else recent_low
        resistance_candidates = [
            value for value in [recent_high, swing_high]
            if value is not None and close is not None and value >= close
        ]
        resistance = min(resistance_candidates) if resistance_candidates else recent_high

        support_distance_pct = ((close - support) / support) * 100 if close and support else None
        retracement_pct = None
        if close and swing_high and swing_low and swing_high > swing_low:
            retracement_pct = ((swing_high - close) / (swing_high - swing_low)) * 100
        gap_pct = ((close - prev_close) / prev_close * 100) if close and prev_close else None
        volume_growth_rate = (latest_volume / avg_volume20) if avg_volume20 else None
        trading_value = close * latest_volume if close and latest_volume else None

        cloud_top = max(span1, span2) if span1 is not None and span2 is not None else None
        cloud_bottom = min(span1, span2) if span1 is not None and span2 is not None else None
        trend = "unknown"
        if close and cloud_top and close > cloud_top and conversion and base and conversion >= base:
            trend = "uptrend"
        elif close and cloud_bottom and close < cloud_bottom:
            trend = "correction"
        elif close and base and close >= base:
            trend = "recovering"

        return {
            "close": close,
            "conversion_line": conversion,
            "base_line": base,
            "leading_span_1": span1,
            "leading_span_2": span2,
            "support_level": support,
            "resistance_level": resistance,
            "recent_low": recent_low,
            "recent_high": recent_high,
            "swing_low": swing_low,
            "swing_high": swing_high,
            "support_distance_pct": support_distance_pct,
            "retracement_pct": retracement_pct,
            "trend": trend,
            "prev_close": prev_close,
            "gap_pct": gap_pct,
            "ma5": ma5,
            "ma20": ma20,
            "ma60": ma60,
            "ma5_distance_pct": ((close - ma5) / ma5 * 100) if close and ma5 else None,
            "ma20_distance_pct": ((close - ma20) / ma20 * 100) if close and ma20 else None,
            "ma60_distance_pct": ((close - ma60) / ma60 * 100) if close and ma60 else None,
            "rsi14": round(rsi14, 2) if rsi14 is not None else None,
            "obv": obv,
            "latest_volume": latest_volume,
            "avg_volume20": avg_volume20,
            "volume_growth_rate": round(volume_growth_rate, 3) if volume_growth_rate is not None else None,
            "trading_value": trading_value,
            "avg_trading_value20": avg_trading_value20,
            "trading_value_growth_rate": round(trading_value / avg_trading_value20, 3) if trading_value and avg_trading_value20 else None,
            "mfi14": mfi14,
            "cloud_top": cloud_top,
            "cloud_bottom": cloud_bottom,
            **volume_profile
        }

    def _extract_current_price(self, current):
        output = current.get("output") or {}
        return _to_float(output.get("stck_prpr"))

    def _apply_live_price_to_technical(self, technical, price):
        technical = dict(technical)
        technical["close"] = price
        support = technical.get("support_level")
        prev_close = technical.get("prev_close")
        if price and support:
            technical["support_distance_pct"] = ((price - support) / support) * 100
        if price and prev_close:
            technical["gap_pct"] = ((price - prev_close) / prev_close) * 100
        for key in ["ma5", "ma20", "ma60"]:
            ma = technical.get(key)
            if price and ma:
                technical[f"{key}_distance_pct"] = ((price - ma) / ma) * 100
        swing_high = technical.get("swing_high")
        swing_low = technical.get("swing_low")
        if price and swing_high and swing_low and swing_high > swing_low:
            technical["retracement_pct"] = ((swing_high - price) / (swing_high - swing_low)) * 100
        return technical

    def _check_ichimoku(self, technical):
        distance = technical.get("support_distance_pct")
        return bool(
            technical.get("trend") in ("uptrend", "recovering") and
            distance is not None and
            -1.0 <= distance <= 5.0
        )

    def _check_wave(self, technical):
        retracement = technical.get("retracement_pct")
        return bool(retracement is not None and 25 <= retracement <= 62)

    def _pattern_snapshot(self, df):
        long_surge, long_surge_metrics = self._check_long_surge_pattern(df)
        absorption, absorption_metrics = self._check_supply_absorption_pattern(df)
        oversold, oversold_metrics = self._check_oversold_pullback(df)
        return {
            "long_surge": long_surge,
            "supply_absorption": absorption,
            "oversold_pullback": oversold,
            "metrics": {
                "long_surge": long_surge,
                "long_surge_volume_ratio": long_surge_metrics.get("volume_ratio"),
                "long_surge_day2_open_above_day1_high": long_surge_metrics.get("day2_open_above_day1_high"),
                "supply_absorption": absorption,
                "supply_absorption_days": absorption_metrics.get("days"),
                "supply_absorption_anchor_open": absorption_metrics.get("anchor_open"),
                "supply_absorption_max_volume_ratio": absorption_metrics.get("max_volume_ratio"),
                "oversold_pullback": oversold,
                "oversold_rsi14": oversold_metrics.get("rsi14"),
                "oversold_stochastic_k": oversold_metrics.get("stochastic_k"),
                "oversold_bollinger_position": oversold_metrics.get("bollinger_position"),
                "oversold_daily_ma_break": oversold_metrics.get("daily_ma_break"),
                "oversold_weekly_trend_alive": oversold_metrics.get("weekly_trend_alive"),
                "oversold_signal_count": oversold_metrics.get("oversold_signal_count")
            }
        }

    def _check_long_surge_pattern(self, df):
        if len(df) < 23:
            return False, {}

        day1 = df.iloc[-3]
        day2 = df.iloc[-2]
        day3 = df.iloc[-1]
        day1_index = len(df) - 3

        if not self._is_long_bullish_candle(df, day1_index):
            return False, {}

        day1_volume = _to_float(day1.get("Volume"), 0) or 0
        day2_volume = _to_float(day2.get("Volume"), 0) or 0
        day1_high = _to_float(day1.get("High"))
        day1_open = _to_float(day1.get("Open"))
        day2_open = _to_float(day2.get("Open"))
        day2_low = _to_float(day2.get("Low"))
        day2_close = _to_float(day2.get("Close"))
        day3_open = _to_float(day3.get("Open"))
        day3_close = _to_float(day3.get("Close"))

        volume_ratio = day2_volume / day1_volume if day1_volume else None
        day2_open_above_high = bool(day1_high and day2_open and day2_open >= day1_high)
        day2_volume_dry = bool(volume_ratio is not None and volume_ratio < 0.5)
        day2_support_holds = bool(day1_open and day2_low and day2_close and day2_low >= day1_open and day2_close >= day1_open)
        day3_bullish = bool(day2_close and day3_open and day3_close and day3_close > day3_open and day3_close > day2_close)

        return (
            day2_open_above_high and
            day2_volume_dry and
            day2_support_holds and
            day3_bullish
        ), {
            "volume_ratio": round(volume_ratio, 3) if volume_ratio is not None else None,
            "day2_open_above_day1_high": day2_open_above_high
        }

    def _check_supply_absorption_pattern(self, df):
        if len(df) < 25:
            return False, {}

        for days_after in range(2, 8):
            anchor_index = len(df) - 1 - days_after
            if anchor_index < 10:
                continue
            if not self._is_long_bullish_candle(df, anchor_index):
                continue

            anchor = df.iloc[anchor_index]
            after = df.iloc[anchor_index + 1:]
            anchor_open = _to_float(anchor.get("Open"))
            anchor_volume = _to_float(anchor.get("Volume"), 0) or 0
            if after.empty or not anchor_open or not anchor_volume:
                continue

            low_holds = bool((after["Low"] >= anchor_open).all())
            volume_below_anchor = bool((after["Volume"] < anchor_volume).all())
            latest_close = _to_float(after.iloc[-1].get("Close"))
            close_holds = bool(latest_close and latest_close >= anchor_open)
            max_volume = _to_float(after["Volume"].max(), 0) or 0
            max_volume_ratio = max_volume / anchor_volume if anchor_volume else None

            if low_holds and volume_below_anchor and close_holds:
                return True, {
                    "days": len(after),
                    "anchor_open": anchor_open,
                    "max_volume_ratio": round(max_volume_ratio, 3) if max_volume_ratio is not None else None
                }

        return False, {}

    def _is_long_bullish_candle(self, df, index):
        candle = df.iloc[index]
        open_price = _to_float(candle.get("Open"))
        high = _to_float(candle.get("High"))
        low = _to_float(candle.get("Low"))
        close = _to_float(candle.get("Close"))
        volume = _to_float(candle.get("Volume"), 0) or 0
        if not all([open_price, high, low, close, volume]):
            return False

        body_pct = ((close - open_price) / open_price) * 100
        if body_pct < 5:
            return False

        candle_range = high - low
        if candle_range <= 0:
            return False
        close_position = (close - low) / candle_range
        if close_position < 0.65:
            return False

        previous = df.iloc[max(0, index - 20):index]
        if previous.empty:
            return False
        avg_volume = _to_float(previous["Volume"].mean(), 0) or 0
        return bool(avg_volume and volume >= avg_volume * 1.8)

    def _check_oversold_pullback(self, df):
        if len(df) < 80:
            return False, {}

        close = df["Close"]
        high = df["High"]
        low = df["Low"]
        latest_close = _to_float(close.iloc[-1])
        ma5 = _to_float(close.rolling(5).mean().iloc[-1])
        ma20 = _to_float(close.rolling(20).mean().iloc[-1])
        ma60 = _to_float(close.rolling(60).mean().iloc[-1])
        ma60_prev = _to_float(close.rolling(60).mean().iloc[-11]) if len(df) >= 90 else ma60

        rsi14 = _to_float(self._rsi(close, 14).iloc[-1])
        lowest14 = low.rolling(14).min()
        highest14 = high.rolling(14).max()
        stochastic_k = _to_float(((close - lowest14) / (highest14 - lowest14) * 100).iloc[-1])
        bollinger_mid = close.rolling(20).mean()
        bollinger_std = close.rolling(20).std()
        bollinger_lower = _to_float((bollinger_mid - bollinger_std * 2).iloc[-1])
        bollinger_position = None
        if latest_close and bollinger_lower and ma20 and ma20 != bollinger_lower:
            bollinger_position = (latest_close - bollinger_lower) / (ma20 - bollinger_lower)

        weekly = self._weekly_frame(df)
        weekly_trend_alive = self._weekly_trend_alive(weekly)
        daily_trend_context = bool(
            latest_close and ma20 and ma60 and ma60_prev and
            latest_close >= ma60 * 0.96 and
            ma20 >= ma60 * 0.96 and
            ma60 >= ma60_prev * 0.985
        )
        daily_ma_break = bool(
            latest_close and
            ((ma5 is not None and latest_close < ma5) or (ma20 is not None and latest_close < ma20))
        )

        oversold_signals = [
            rsi14 is not None and rsi14 <= 40,
            stochastic_k is not None and stochastic_k <= 25,
            latest_close is not None and bollinger_lower is not None and latest_close <= bollinger_lower * 1.01,
            latest_close is not None and ma20 is not None and latest_close <= ma20 * 0.97
        ]
        oversold_signal_count = sum(1 for signal in oversold_signals if signal)
        matched = bool(
            weekly_trend_alive and
            daily_trend_context and
            daily_ma_break and
            oversold_signal_count >= 1
        )

        return matched, {
            "rsi14": round(rsi14, 2) if rsi14 is not None else None,
            "stochastic_k": round(stochastic_k, 2) if stochastic_k is not None else None,
            "bollinger_position": round(bollinger_position, 3) if bollinger_position is not None else None,
            "daily_ma_break": daily_ma_break,
            "daily_trend_context": daily_trend_context,
            "weekly_trend_alive": weekly_trend_alive,
            "oversold_signal_count": oversold_signal_count
        }

    def _weekly_frame(self, df):
        weekly = df.resample("W-FRI").agg({
            "Open": "first",
            "High": "max",
            "Low": "min",
            "Close": "last",
            "Volume": "sum"
        })
        return weekly.dropna()

    def _weekly_trend_alive(self, weekly):
        if len(weekly) < 20:
            return False

        close = weekly["Close"]
        weekly_close = _to_float(close.iloc[-1])
        ma10 = _to_float(close.rolling(10).mean().iloc[-1])
        ma20 = _to_float(close.rolling(20).mean().iloc[-1])
        ma20_prev = _to_float(close.rolling(20).mean().iloc[-5]) if len(weekly) >= 24 else ma20
        if not all([weekly_close, ma10, ma20, ma20_prev]):
            return False

        return bool(
            weekly_close >= ma20 * 0.98 and
            ma10 >= ma20 * 0.98 and
            ma20 >= ma20_prev * 0.985
        )

    def _rsi(self, series, period=14):
        delta = series.diff()
        gain = delta.clip(lower=0).rolling(period).mean()
        loss = (-delta.clip(upper=0)).rolling(period).mean()
        rs = gain / loss.replace(0, pd.NA)
        return 100 - (100 / (1 + rs))

    def _obv(self, close, volume):
        direction = close.diff().fillna(0).apply(lambda value: 1 if value > 0 else (-1 if value < 0 else 0))
        return (direction * volume.reindex(close.index).fillna(0)).cumsum()

    def _mfi(self, df, period=14):
        if len(df) < period + 1:
            return None
        typical = (df["High"] + df["Low"] + df["Close"]) / 3
        money_flow = typical * df["Volume"].fillna(0)
        positive = money_flow.where(typical.diff() > 0, 0).rolling(period).sum()
        negative = money_flow.where(typical.diff() < 0, 0).abs().rolling(period).sum()
        latest_positive = _to_float(positive.iloc[-1], 0) or 0
        latest_negative = _to_float(negative.iloc[-1], 0) or 0
        if latest_negative == 0:
            return 100.0 if latest_positive > 0 else None
        return round(100 - (100 / (1 + latest_positive / latest_negative)), 2)

    def _volume_profile_snapshot(self, df, lookback=60, bins=12):
        window = df.tail(lookback).copy()
        if window.empty:
            return {}
        typical = (window["High"] + window["Low"] + window["Close"]) / 3
        volume = window["Volume"].fillna(0)
        latest_close = _to_float(window["Close"].iloc[-1])
        price_min = _to_float(typical.min())
        price_max = _to_float(typical.max())
        total_volume = _to_float(volume.sum(), 0) or 0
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
        role = "inside"
        if latest_close > high:
            role = "support"
        elif latest_close < low:
            role = "resistance"
        return {
            "volume_profile_price_low": round(low, 2),
            "volume_profile_price_high": round(high, 2),
            "volume_profile_price_center": round(center, 2),
            "volume_profile_role": role,
            "volume_profile_distance_pct": round(((latest_close - center) / center) * 100, 2) if center else None,
            "volume_profile_share": round(volume_by_bin[max_bin] / total_volume, 3)
        }

    def _matches_modes(self, modes, checks, mode_operator="and"):
        if mode_operator == "or":
            return any(checks.get(mode, False) for mode in modes)
        return all(checks.get(mode, False) for mode in modes)

    def _analysis_scores(self, technical, patterns):
        return {
            "ichimoku": round(self._ichimoku_score(technical), 2),
            "wave": round(self._wave_score(technical), 2),
            "pattern": round(self._pattern_score(patterns), 2)
        }

    def _ichimoku_score(self, technical):
        score = 0
        trend = technical.get("trend")
        close = technical.get("close")
        base = technical.get("base_line")
        conversion = technical.get("conversion_line")
        cloud_top = technical.get("cloud_top")
        cloud_bottom = technical.get("cloud_bottom")
        distance = technical.get("support_distance_pct")

        if trend == "uptrend":
            score += 25
        elif trend == "recovering":
            score += 18
        elif trend == "correction":
            score += 6

        if distance is not None:
            score += max(0, 30 - abs(distance - 1.5) * 6)

        if conversion and base:
            if conversion >= base:
                score += 15
            elif close and close >= base:
                score += 8

        if close and cloud_top and close > cloud_top:
            score += 15
        elif close and cloud_bottom and cloud_top and cloud_bottom <= close <= cloud_top:
            score += 7

        retracement = technical.get("retracement_pct")
        if retracement is not None:
            score += max(0, 10 - abs(retracement - 38) / 4)

        distance = technical.get("support_distance_pct")
        if distance is not None and distance > 10:
            score -= min(20, (distance - 10) * 2)
        return max(0, min(100, score))

    def _wave_score(self, technical):
        score = 0
        trend = technical.get("trend")
        if trend == "uptrend":
            score += 25
        elif trend == "recovering":
            score += 18
        elif trend == "correction":
            score += 8

        retracement = technical.get("retracement_pct")
        if retracement is not None:
            if 38.2 <= retracement <= 50:
                score += 30
            elif 25 <= retracement < 38.2:
                score += 24
            elif 50 < retracement <= 62:
                score += 20
            elif 20 <= retracement < 25 or 62 < retracement <= 70:
                score += 10

        close = technical.get("close")
        recent_low = technical.get("recent_low")
        ma20 = technical.get("ma20")
        ma60 = technical.get("ma60")
        if close and recent_low and close >= recent_low:
            score += 8
        if close and ma20 and close >= ma20 * 0.97:
            score += 6
        if close and ma60 and close >= ma60 * 0.97:
            score += 6

        volume_growth = technical.get("volume_growth_rate")
        if volume_growth is not None:
            if 0 < volume_growth <= 0.8:
                score += 15
            elif 0.8 < volume_growth <= 1.2:
                score += 9

        gap_pct = technical.get("gap_pct")
        ma5_distance = technical.get("ma5_distance_pct")
        if gap_pct is not None and gap_pct > 0:
            score += 5
        if ma5_distance is not None and ma5_distance >= -1.5:
            score += 5

        if close and recent_low and close < recent_low * 0.99:
            score -= 20
        if close and ma60 and close < ma60 * 0.94:
            score -= 25
        if retracement is not None and retracement > 70:
            score -= 20
        return max(0, min(100, score))

    def _pattern_score(self, patterns):
        metrics = patterns.get("metrics", {})
        scores = []
        if patterns.get("long_surge"):
            scores.append(82)
        if patterns.get("supply_absorption"):
            scores.append(78)
        if patterns.get("oversold_pullback"):
            oversold_count = _to_float(metrics.get("oversold_signal_count"), 1) or 1
            scores.append(min(90, 65 + oversold_count * 6))
        return max(scores) if scores else 0

    def _score(self, checks, technical, analysis_scores=None, modes=None, mode_operator="and"):
        analysis_scores = analysis_scores or self._analysis_scores(technical, {"metrics": {}})
        modes = modes or []
        selected_scores = []
        for mode in modes:
            if mode == "ichimoku":
                selected_scores.append(analysis_scores.get("ichimoku", 0))
            elif mode == "wave":
                selected_scores.append(analysis_scores.get("wave", 0))
            elif mode in PATTERN_MODES:
                selected_scores.append(analysis_scores.get("pattern", 0))
        if selected_scores:
            score = min(selected_scores) if mode_operator == "and" and len(selected_scores) > 1 else sum(selected_scores) / len(selected_scores)
        else:
            score = 0
        score += 5 * sum(1 for value in checks.values() if value)
        return max(0, min(100, score))

    def _factor_snapshot(self, stock, technical, patterns, analysis_scores):
        source_tags = stock.get("source_tags", [])
        return {
            "analysis_scores": analysis_scores,
            "theme": stock.get("sector", "-"),
            "source_tags": source_tags,
            "is_theme_candidate": any(str(tag).endswith("테마") for tag in source_tags),
            "is_view_rank": "조회" in source_tags,
            "is_interest_rank": "관심" in source_tags,
            "technical": {
                key: technical.get(key)
                for key in [
                    "trend", "support_level", "resistance_level", "support_distance_pct",
                    "retracement_pct", "gap_pct", "ma5", "ma20", "ma60",
                    "ma5_distance_pct", "ma20_distance_pct", "ma60_distance_pct",
                    "rsi14", "obv", "mfi14", "volume_growth_rate", "trading_value",
                    "trading_value_growth_rate", "volume_profile_price_center",
                    "volume_profile_role", "volume_profile_distance_pct",
                    "volume_profile_share"
                ]
            },
            "patterns": patterns.get("metrics", {})
        }

    def _buy_point(self, technical):
        support = technical.get("support_level") or technical.get("recent_low") or technical.get("close")
        return _round_price(support)

    def _sell_point(self, technical, price, buy_point):
        resistance = technical.get("resistance_level")
        candidates = [value for value in [resistance, price * 1.08 if price else None, buy_point * 1.08 if buy_point else None] if value]
        return _round_price(max(candidates) if candidates else None)

    def _analysis_text(self, modes, checks, technical):
        labels = []
        if checks["ichimoku"]:
            labels.append("일목 지지권")
        if checks["wave"]:
            labels.append("파동 조정권")
        if checks["long_surge"]:
            labels.append("장대급등 3일 패턴")
        if checks["supply_absorption"]:
            labels.append("장대매물소화")
        if checks["oversold_pullback"]:
            labels.append("상승추세 과매도")
        if not labels:
            labels.append("조건 일부 미충족")

        distance = technical.get("support_distance_pct")
        parts = [
            f"{'/'.join(labels)}",
            f"추세 {technical.get('trend')}"
        ]
        if distance is not None:
            parts.append(f"지지선 이격 {distance:.1f}%")
        return ", ".join(parts)
