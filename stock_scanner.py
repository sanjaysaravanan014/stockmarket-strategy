"""Nifty 50 Stock Market Scanner — Phase 1 (Potential Setups).

Scans all 50 NIFTY 50 stocks on 1h (and supports 15m/30m/1h/1d chart fetches)
using Yahoo Finance v8 chart API with zero external dependencies.

Phase 1 Rules:
1. Identify Previous Market Structure (prior swing high resistance for Bullish,
   prior swing low support for Bearish) that has been broken/cleared.
2. EMA Alignment:
   - Bullish: Price (close) is above all 3 EMAs (10, 20, 50).
   - Bearish: Price (close) is below all 3 EMAs (10, 20, 50).
3. Classify as Potential Setup:
   - AT_ZONE: Price is pulling back / testing the Previous MS zone.
   - BREAKOUT: Price recently broke Previous MS and is holding above/below all 3 EMAs.
"""

from __future__ import annotations

import argparse
import json
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

NIFTY_50_SYMBOLS: list[str] = [
    "ADANIENT.NS",
    "ADANIPORTS.NS",
    "APOLLOHOSP.NS",
    "ASIANPAINT.NS",
    "AXISBANK.NS",
    "BAJAJ-AUTO.NS",
    "BAJFINANCE.NS",
    "BAJAJFINSV.NS",
    "BEL.NS",
    "BHARTIARTL.NS",
    "BSE.NS",
    "CIPLA.NS",
    "COALINDIA.NS",
    "DRREDDY.NS",
    "EICHERMOT.NS",
    "ETERNAL.NS",
    "GRASIM.NS",
    "HCLTECH.NS",
    "HDFCBANK.NS",
    "HDFCLIFE.NS",
    "HINDALCO.NS",
    "HINDUNILVR.NS",
    "ICICIBANK.NS",
    "INFY.NS",
    "INDIGO.NS",
    "ITC.NS",
    "JIOFIN.NS",
    "JSWSTEEL.NS",
    "KOTAKBANK.NS",
    "LT.NS",
    "M&M.NS",
    "MARUTI.NS",
    "MAXHEALTH.NS",
    "NESTLEIND.NS",
    "NTPC.NS",
    "ONGC.NS",
    "POWERGRID.NS",
    "RELIANCE.NS",
    "SBILIFE.NS",
    "SHRIRAMFIN.NS",
    "SBIN.NS",
    "SUNPHARMA.NS",
    "TCS.NS",
    "TATACONSUM.NS",
    "TMPV.NS",
    "TATASTEEL.NS",
    "TECHM.NS",
    "TITAN.NS",
    "TRENT.NS",
    "ULTRACEMCO.NS",
]

SCAN_TIMEFRAMES = ("1h",)
CHART_TIMEFRAMES = ("15m", "30m", "1h", "1d")

SECTOR_GROUPS: list[tuple[str, str, str, list[str]]] = [
    ("BANKING", "^NSEBANK", "NIFTY BANK", ["AXISBANK.NS", "HDFCBANK.NS", "ICICIBANK.NS", "KOTAKBANK.NS", "SBIN.NS"]),
    ("FINANCIAL SERVICES", "^CNXFIN", "NIFTY FIN SERVICE", ["BAJFINANCE.NS", "BAJAJFINSV.NS", "BSE.NS", "HDFCLIFE.NS", "JIOFIN.NS", "SBILIFE.NS", "SHRIRAMFIN.NS"]),
    ("IT", "^CNXIT", "NIFTY IT", ["HCLTECH.NS", "INFY.NS", "TCS.NS", "TECHM.NS"]),
    ("AUTO", "^CNXAUTO", "NIFTY AUTO", ["BAJAJ-AUTO.NS", "EICHERMOT.NS", "M&M.NS", "MARUTI.NS", "TMPV.NS"]),
    ("PHARMA & HEALTHCARE", "^CNXPHARMA", "NIFTY PHARMA", ["APOLLOHOSP.NS", "CIPLA.NS", "DRREDDY.NS", "MAXHEALTH.NS", "SUNPHARMA.NS"]),
    ("FMCG", "^CNXFMCG", "NIFTY FMCG", ["HINDUNILVR.NS", "ITC.NS", "NESTLEIND.NS", "TATACONSUM.NS"]),
    ("METALS & MINING", "^CNXMETAL", "NIFTY METAL", ["ADANIENT.NS", "HINDALCO.NS", "JSWSTEEL.NS", "TATASTEEL.NS"]),
    ("ENERGY & OIL/GAS", "^CNXENERGY", "NIFTY ENERGY", ["COALINDIA.NS", "NTPC.NS", "ONGC.NS", "POWERGRID.NS", "RELIANCE.NS"]),
    ("INFRA & CAPITAL GOODS", "^CNXINFRA", "NIFTY INFRA", ["ADANIPORTS.NS", "BEL.NS", "BHARTIARTL.NS", "GRASIM.NS", "INDIGO.NS", "LT.NS", "ULTRACEMCO.NS"]),
    ("CONSUMER & RETAIL", "^CNXCONSUM", "NIFTY CONSUMPTION", ["ASIANPAINT.NS", "ETERNAL.NS", "TITAN.NS", "TRENT.NS"]),
]

SECTOR_INDEX_NAMES: dict[str, str] = {idx_sym: idx_name for _, idx_sym, idx_name, _ in SECTOR_GROUPS}
SYMBOL_SECTOR: dict[str, str] = {sym: sec_name for sec_name, _, _, syms in SECTOR_GROUPS for sym in syms}
CHART_SYMBOLS: set[str] = set(NIFTY_50_SYMBOLS) | set(SECTOR_INDEX_NAMES.keys())


@dataclass
class Candle:
    ts_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass
class StockSetup:
    symbol: str
    display_name: str
    timeframe: str
    direction: str          # "Bullish" or "Bearish"
    setup_stage: str        # "AT_ZONE" or "BREAKOUT"
    ms_low: float
    ms_high: float
    ms_ts: int              # Timestamp (ms) of the pivot candle that created Prev MS
    break_ts: int           # Timestamp (ms) when price broke Prev MS
    bars_since_break: int
    ema10: float
    ema20: float
    ema50: float
    ema_stacked: bool       # True if 10>20>50 (Bullish) or 10<20<50 (Bearish)
    last_price: float
    change_pct: float
    distance_pct: float     # Distance from current price to MS zone (%)
    status: str             # Human-readable summary
    adx14: float = 0.0
    entry_signal: str | None = None    # "ENGULFING", "PINBAR", "INSIDE_BAR_BREAK", or None
    entry_price: float | None = None
    entry_sl: float | None = None
    entry_tp: float | None = None
    entry_ts: int | None = None


def display_symbol(symbol: str) -> str:
    if symbol in SECTOR_INDEX_NAMES:
        return SECTOR_INDEX_NAMES[symbol]
    return symbol.removesuffix(".NS")


def fetch_candles(symbol: str, interval: str = "1h", max_bars: int = 420) -> list[Candle]:
    """Fetch OHLCV candles from Yahoo Finance v8 chart API."""
    range_map = {
        "15m": "1mo",
        "30m": "1mo",
        "1h": "3mo",
        "1d": "1y",
    }
    rng = range_map.get(interval, "3mo")
    encoded = urllib.parse.quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?interval={interval}&range={rng}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    last_exc: Exception | None = None
    data = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                import time
                time.sleep(0.35)
    if data is None:
        raise last_exc or RuntimeError(f"Failed to fetch {symbol}")

    result = data["chart"]["result"][0]
    timestamps = result.get("timestamp") or []
    quote = result["indicators"]["quote"][0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or [0.0] * len(timestamps)

    candles: list[Candle] = []
    for ts, o, h, l, c, v in zip(timestamps, opens, highs, lows, closes, volumes):
        if None in (o, h, l, c):
            continue
        candles.append(
            Candle(
                ts_ms=int(ts) * 1000,
                open=round(float(o), 2),
                high=round(float(h), 2),
                low=round(float(l), 2),
                close=round(float(c), 2),
                volume=float(v or 0.0),
            )
        )
    return candles[-max_bars:]


def compute_ema(closes: list[float], period: int) -> list[float]:
    """Compute TradingView-compatible EMA seeded with SMA of first `period` bars."""
    n = len(closes)
    if n == 0:
        return []
    if n < period:
        # Fallback progressive EMA when fewer bars than period
        alpha = 2.0 / (period + 1.0)
        out = [closes[0]]
        for c in closes[1:]:
            out.append(c * alpha + out[-1] * (1.0 - alpha))
        return out

    alpha = 2.0 / (period + 1.0)
    sma = sum(closes[:period]) / period
    out = [sma] * period
    ema = sma
    for c in closes[period:]:
        ema = c * alpha + ema * (1.0 - alpha)
        out.append(ema)
    return out


def _wilder_rma(values: list[float], period: int) -> list[float]:
    n = len(values)
    if n == 0:
        return []
    if n < period:
        out = [values[0]]
        for v in values[1:]:
            out.append((out[-1] * (period - 1) + v) / period)
        return out
    rma = sum(values[:period]) / period
    out = [rma] * period
    for v in values[period:]:
        rma = (rma * (period - 1) + v) / period
        out.append(rma)
    return out


def compute_adx(candles: list[Candle], di_length: int = 14, adx_smoothing: int = 14) -> list[float]:
    """Compute TradingView-compatible ADX (14, 14) using Wilder's RMA."""
    n = len(candles)
    if n == 0:
        return []
    trs: list[float] = [candles[0].high - candles[0].low]
    plus_dms: list[float] = [0.0]
    minus_dms: list[float] = [0.0]
    for i in range(1, n):
        cur = candles[i]
        prev = candles[i - 1]
        tr = max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close))
        up = cur.high - prev.high
        dn = prev.low - cur.low
        pdm = up if (up > dn and up > 0.0) else 0.0
        mdm = dn if (dn > up and dn > 0.0) else 0.0
        trs.append(tr)
        plus_dms.append(pdm)
        minus_dms.append(mdm)

    rma_tr = _wilder_rma(trs, di_length)
    rma_pdm = _wilder_rma(plus_dms, di_length)
    rma_mdm = _wilder_rma(minus_dms, di_length)

    dx: list[float] = []
    for t, p, m in zip(rma_tr, rma_pdm, rma_mdm):
        if t <= 0.0:
            dx.append(0.0)
            continue
        pdi = 100.0 * p / t
        mdi = 100.0 * m / t
        denom = pdi + mdi
        dx.append((100.0 * abs(pdi - mdi) / denom) if denom > 0.0 else 0.0)

    return _wilder_rma(dx, adx_smoothing)


def _find_swing_highs(candles: list[Candle], left: int = 3, right: int = 3) -> list[int]:
    """Return indices of local swing highs."""
    pivots: list[int] = []
    n = len(candles)
    for i in range(left, n - right):
        hi = candles[i].high
        if all(candles[j].high <= hi for j in range(i - left, i)) and all(
            candles[j].high < hi for j in range(i + 1, i + right + 1)
        ):
            pivots.append(i)
    return pivots


def _find_swing_lows(candles: list[Candle], left: int = 3, right: int = 3) -> list[int]:
    """Return indices of local swing lows."""
    pivots: list[int] = []
    n = len(candles)
    for i in range(left, n - right):
        lo = candles[i].low
        if all(candles[j].low >= lo for j in range(i - left, i)) and all(
            candles[j].low > lo for j in range(i + 1, i + right + 1)
        ):
            pivots.append(i)
    return pivots


def _detect_entry_signal(
    candles: list[Candle],
    direction: str,
    zone_low: float,
    zone_high: float,
) -> tuple[str | None, float | None, float | None, float | None, int | None]:
    """Detect Phase 2 entry trigger (Engulfing, Pinbar, Inside Bar Break) at Prev MS."""
    n = len(candles)
    if n < 3:
        return None, None, None, None, None

    # Check latest bar first, then previous bar (so freshly closed 1h signals aren't missed)
    for idx in (n - 1, n - 2):
        if idx < 2:
            continue
        cur = candles[idx]
        prev = candles[idx - 1]
        mother = candles[idx - 2]
        rng = max(cur.high - cur.low, 0.01)
        body = abs(cur.close - cur.open)

        if direction == "Bullish":
            near_zone = (min(cur.low, prev.low) <= zone_high * 1.008) and (cur.close >= zone_low * 0.996)
            if not near_zone:
                continue

            # 1. Bullish Engulfing
            is_engulf = (
                prev.close < prev.open
                and cur.close > cur.open
                and cur.close >= prev.open
                and cur.open <= prev.close * 1.0015
                and body >= rng * 0.35
            )
            if is_engulf:
                sl = round(min(cur.low, prev.low, zone_low), 2)
                risk = max(cur.close - sl, cur.close * 0.002)
                tp = round(cur.close + 2.0 * risk, 2)
                return "ENGULFING", cur.close, sl, tp, cur.ts_ms

            # 2. Bullish Pinbar
            lower_wick = min(cur.open, cur.close) - cur.low
            upper_wick = cur.high - max(cur.open, cur.close)
            is_pinbar = (
                lower_wick >= 2.0 * max(body, rng * 0.08)
                and upper_wick <= 0.35 * rng
                and (cur.close - cur.low) >= 0.6 * rng
            )
            if is_pinbar:
                sl = round(min(cur.low, zone_low), 2)
                risk = max(cur.close - sl, cur.close * 0.002)
                tp = round(cur.close + 2.0 * risk, 2)
                return "PINBAR", cur.close, sl, tp, cur.ts_ms

            # 3. Bullish Inside Bar Break
            is_inside_prev = prev.high <= mother.high and prev.low >= mother.low
            near_mother = min(mother.low, prev.low) <= zone_high * 1.008
            if is_inside_prev and near_mother and cur.close > mother.high and cur.close > cur.open:
                sl = round(min(prev.low, mother.low, zone_low), 2)
                risk = max(cur.close - sl, cur.close * 0.002)
                tp = round(cur.close + 2.0 * risk, 2)
                return "INSIDE_BAR_BREAK", cur.close, sl, tp, cur.ts_ms

        else:  # Bearish
            near_zone = (max(cur.high, prev.high) >= zone_low * 0.992) and (cur.close <= zone_high * 1.004)
            if not near_zone:
                continue

            # 1. Bearish Engulfing
            is_engulf = (
                prev.close > prev.open
                and cur.close < cur.open
                and cur.close <= prev.open
                and cur.open >= prev.close * 0.9985
                and body >= rng * 0.35
            )
            if is_engulf:
                sl = round(max(cur.high, prev.high, zone_high), 2)
                risk = max(sl - cur.close, cur.close * 0.002)
                tp = round(cur.close - 2.0 * risk, 2)
                return "ENGULFING", cur.close, sl, tp, cur.ts_ms

            # 2. Bearish Pinbar
            upper_wick = cur.high - max(cur.open, cur.close)
            lower_wick = min(cur.open, cur.close) - cur.low
            is_pinbar = (
                upper_wick >= 2.0 * max(body, rng * 0.08)
                and lower_wick <= 0.35 * rng
                and (cur.high - cur.close) >= 0.6 * rng
            )
            if is_pinbar:
                sl = round(max(cur.high, zone_high), 2)
                risk = max(sl - cur.close, cur.close * 0.002)
                tp = round(cur.close - 2.0 * risk, 2)
                return "PINBAR", cur.close, sl, tp, cur.ts_ms

            # 3. Bearish Inside Bar Break
            is_inside_prev = prev.high <= mother.high and prev.low >= mother.low
            near_mother = max(mother.high, prev.high) >= zone_low * 0.992
            if is_inside_prev and near_mother and cur.close < mother.low and cur.close < cur.open:
                sl = round(max(prev.high, mother.high, zone_high), 2)
                risk = max(sl - cur.close, cur.close * 0.002)
                tp = round(cur.close - 2.0 * risk, 2)
                return "INSIDE_BAR_BREAK", cur.close, sl, tp, cur.ts_ms

    return None, None, None, None, None


def scan_stock(symbol: str, tf: str, candles: list[Candle]) -> StockSetup | None:
    """Evaluate Phase 1 Potential Setup rules on a stock's candles."""
    if len(candles) < 70:
        return None

    closes = [c.close for c in candles]
    ema10_arr = compute_ema(closes, 10)
    ema20_arr = compute_ema(closes, 20)
    ema50_arr = compute_ema(closes, 50)
    adx14_val = round(compute_adx(candles, 14, 14)[-1], 2)

    last = candles[-1]
    prev = candles[-2]
    e10 = round(ema10_arr[-1], 2)
    e20 = round(ema20_arr[-1], 2)
    e50 = round(ema50_arr[-1], 2)
    change_pct = round(((last.close - prev.close) / prev.close) * 100.0, 2) if prev.close else 0.0

    is_bull_ema = last.close > e10 and last.close > e20 and last.close > e50
    is_bear_ema = last.close < e10 and last.close < e20 and last.close < e50

    if not is_bull_ema and not is_bear_ema:
        return None

    n = len(candles)
    lookback_start = max(50, n - 90)
    recent_window = candles[lookback_start:]
    offset = lookback_start
    m = len(recent_window)

    if is_bull_ema:
        pivots = _find_swing_highs(recent_window, left=5, right=4)
        best: StockSetup | None = None
        for p_idx in reversed(pivots):
            if p_idx >= m - 5:
                continue
            p_candle = recent_window[p_idx]
            zone_high = round(p_candle.high, 2)
            body_top = round(max(p_candle.open, p_candle.close), 2)
            min_band = round(zone_high * 0.0018, 2)
            zone_low = round(min(body_top, zone_high - min_band), 2)

            # Price must currently be holding at or above the MS zone
            if last.close < zone_low * 0.996:
                continue

            # Find first candle after pivot that broke and closed above zone_high
            break_idx = None
            for k in range(p_idx + 1, m):
                if recent_window[k].close > zone_high:
                    break_idx = k
                    break
            if break_idx is None or break_idx >= m - 1:
                continue

            # Must have moved away from Prev MS after the break (>= 0.5% displacement)
            after_break = recent_window[break_idx:]
            peak_idx_rel = max(range(len(after_break)), key=lambda idx: after_break[idx].high)
            peak_high = after_break[peak_idx_rel].high
            move_away_pct = ((peak_high - zone_high) / zone_high) * 100.0
            if move_away_pct < 0.5:
                continue

            bars_since_break = (m - 1) - break_idx
            dist_pct = round(((last.close - zone_high) / zone_high) * 100.0, 2)

            # Pullback to Prev MS after moving away (peak occurred before the recent pullback)
            recent_low = min(c.low for c in recent_window[-3:])
            pulled_back = (
                (peak_idx_rel < len(after_break) - 1)
                and (recent_low <= zone_high * 1.006)
                and (last.close >= zone_low * 0.996)
                and (dist_pct <= 1.6)
            )

            # Or recently moved away and ready for pullback
            moved_away = (bars_since_break <= 20) and (0.5 <= dist_pct <= 3.5)

            if not (pulled_back or moved_away):
                continue

            stage = "AT_ZONE" if pulled_back else "BREAKOUT"
            stacked = e10 > e20 > e50
            sig, ep, esl, etp, ets = _detect_entry_signal(recent_window, "Bullish", zone_low, zone_high)
            status = (
                f"ENTRY: {sig.replace('_', ' ')} at Prev MS ({zone_low}–{zone_high})"
                if sig
                else (
                    f"Moved +{move_away_pct:.1f}% & pulling back to Prev MS ({zone_low}–{zone_high})"
                    if stage == "AT_ZONE"
                    else f"Moved +{move_away_pct:.1f}% above Prev MS ({zone_high}) · Watch for pullback"
                )
            )
            best = StockSetup(
                symbol=symbol,
                display_name=display_symbol(symbol),
                timeframe=tf,
                direction="Bullish",
                setup_stage=stage,
                ms_low=zone_low,
                ms_high=zone_high,
                ms_ts=p_candle.ts_ms,
                break_ts=recent_window[break_idx].ts_ms,
                bars_since_break=bars_since_break,
                ema10=e10,
                ema20=e20,
                ema50=e50,
                ema_stacked=stacked,
                last_price=last.close,
                change_pct=change_pct,
                distance_pct=dist_pct,
                status=status,
                adx14=adx14_val,
                entry_signal=sig,
                entry_price=ep,
                entry_sl=esl,
                entry_tp=etp,
                entry_ts=ets,
            )
            break
        return best

    if is_bear_ema:
        pivots = _find_swing_lows(recent_window, left=5, right=4)
        best = None
        for p_idx in reversed(pivots):
            if p_idx >= m - 5:
                continue
            p_candle = recent_window[p_idx]
            zone_low = round(p_candle.low, 2)
            body_bot = round(min(p_candle.open, p_candle.close), 2)
            min_band = round(zone_low * 0.0018, 2)
            zone_high = round(max(body_bot, zone_low + min_band), 2)

            if last.close > zone_high * 1.004:
                continue

            break_idx = None
            for k in range(p_idx + 1, m):
                if recent_window[k].close < zone_low:
                    break_idx = k
                    break
            if break_idx is None or break_idx >= m - 1:
                continue

            # Must have moved away below Prev MS after the break (>= 0.5% displacement)
            after_break = recent_window[break_idx:]
            trough_idx_rel = min(range(len(after_break)), key=lambda idx: after_break[idx].low)
            trough_low = after_break[trough_idx_rel].low
            move_away_pct = ((zone_low - trough_low) / zone_low) * 100.0
            if move_away_pct < 0.5:
                continue

            bars_since_break = (m - 1) - break_idx
            dist_pct = round(((zone_low - last.close) / zone_low) * 100.0, 2)

            recent_high = max(c.high for c in recent_window[-3:])
            pulled_back = (
                (trough_idx_rel < len(after_break) - 1)
                and (recent_high >= zone_low * 0.994)
                and (last.close <= zone_high * 1.004)
                and (dist_pct <= 1.6)
            )
            moved_away = (bars_since_break <= 20) and (0.5 <= dist_pct <= 3.5)

            if not (pulled_back or moved_away):
                continue

            stage = "AT_ZONE" if pulled_back else "BREAKOUT"
            stacked = e10 < e20 < e50
            sig, ep, esl, etp, ets = _detect_entry_signal(recent_window, "Bearish", zone_low, zone_high)
            status = (
                f"ENTRY: {sig.replace('_', ' ')} at Prev MS ({zone_low}–{zone_high})"
                if sig
                else (
                    f"Moved -{move_away_pct:.1f}% & pulling back to Prev MS ({zone_low}–{zone_high})"
                    if stage == "AT_ZONE"
                    else f"Moved -{move_away_pct:.1f}% below Prev MS ({zone_low}) · Watch for pullback"
                )
            )
            best = StockSetup(
                symbol=symbol,
                display_name=display_symbol(symbol),
                timeframe=tf,
                direction="Bearish",
                setup_stage=stage,
                ms_low=zone_low,
                ms_high=zone_high,
                ms_ts=p_candle.ts_ms,
                break_ts=recent_window[break_idx].ts_ms,
                bars_since_break=bars_since_break,
                ema10=e10,
                ema20=e20,
                ema50=e50,
                ema_stacked=stacked,
                last_price=last.close,
                change_pct=change_pct,
                distance_pct=dist_pct,
                status=status,
                adx14=adx14_val,
                entry_signal=sig,
                entry_price=ep,
                entry_sl=esl,
                entry_tp=etp,
                entry_ts=ets,
            )
            break
        return best

    return None


def scan_all_nifty50(tf: str = "1h") -> dict:
    """Scan all 50 NIFTY 50 stocks in parallel and return setups + summary + errors."""
    setups: list[StockSetup] = []
    snapshots: list[dict] = []
    errors: list[str] = []

    def _worker(sym: str):
        candles = fetch_candles(sym, tf, max_bars=420)
        closes = [c.close for c in candles]
        e10 = round(compute_ema(closes, 10)[-1], 2) if closes else 0.0
        e20 = round(compute_ema(closes, 20)[-1], 2) if closes else 0.0
        e50 = round(compute_ema(closes, 50)[-1], 2) if closes else 0.0
        adx_val = round(compute_adx(candles, 14, 14)[-1], 2) if candles else 0.0
        last = candles[-1]
        prev = candles[-2] if len(candles) >= 2 else last
        chg = round(((last.close - prev.close) / prev.close) * 100.0, 2) if prev.close else 0.0
        if last.close > e10 and last.close > e20 and last.close > e50:
            ema_bias = "ABOVE_3EMA"
        elif last.close < e10 and last.close < e20 and last.close < e50:
            ema_bias = "BELOW_3EMA"
        else:
            ema_bias = "MIXED"
        snap = {
            "symbol": sym,
            "display_name": display_symbol(sym),
            "sector": SYMBOL_SECTOR.get(sym, "OTHER"),
            "is_index": sym in SECTOR_INDEX_NAMES,
            "last_price": last.close,
            "change_pct": chg,
            "ema10": e10,
            "ema20": e20,
            "ema50": e50,
            "adx14": adx_val,
            "ema_bias": ema_bias,
            "bars": len(candles),
        }
        setup = None if sym in SECTOR_INDEX_NAMES else scan_stock(sym, tf, candles)
        return snap, setup

    all_targets = NIFTY_50_SYMBOLS + list(SECTOR_INDEX_NAMES.keys())
    index_snapshots: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = {pool.submit(_worker, sym): sym for sym in all_targets}
        for fut in as_completed(futs):
            sym = futs[fut]
            try:
                snap, setup = fut.result()
                if sym in SECTOR_INDEX_NAMES:
                    index_snapshots[sym] = snap
                else:
                    snapshots.append(snap)
                    if setup:
                        setups.append(setup)
            except Exception as exc:
                errors.append(f"{sym}: {exc}")

    # Sort setups: ADX > 20, then ADX > 18, then Active Entry Signal, then AT_ZONE
    setups.sort(
        key=lambda s: (
            0 if s.adx14 > 20.0 else (1 if s.adx14 > 18.0 else 2),
            0 if s.entry_signal else 1,
            0 if s.setup_stage == "AT_ZONE" else 1,
            abs(s.distance_pct),
            s.bars_since_break,
        )
    )
    snapshots.sort(key=lambda s: s["display_name"])

    sectors_meta = [
        {
            "name": sec_name,
            "index_symbol": idx_sym,
            "index_name": idx_name,
            "index_snap": index_snapshots.get(idx_sym),
            "symbols": syms,
        }
        for sec_name, idx_sym, idx_name, syms in SECTOR_GROUPS
    ]

    return {
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "timeframe": tf,
        "total_stocks": len(NIFTY_50_SYMBOLS),
        "setup_count": len(setups),
        "entry_count": sum(1 for s in setups if s.entry_signal),
        "setups": [asdict(s) for s in setups],
        "stocks": snapshots,
        "sectors": sectors_meta,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Nifty 50 Phase 1 Potential Setup Scanner")
    parser.add_argument("--tf", default="1h", choices=CHART_TIMEFRAMES)
    parser.add_argument("--out", default="stock_scan_shortlist.json")
    args = parser.parse_args()

    res = scan_all_nifty50(args.tf)
    Path(args.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"Scanned {res['total_stocks']} Nifty 50 stocks on {args.tf}: {res['setup_count']} potential setups, {len(res['errors'])} errors.")
    for s in res["setups"]:
        print(f"  {s['display_name']:<12} {s['direction']:<7} {s['setup_stage']:<8} Price={s['last_price']} MS=[{s['ms_low']}-{s['ms_high']}] Dist={s['distance_pct']}%")
    if res["errors"]:
        print("Errors:", res["errors"])


if __name__ == "__main__":
    main()
