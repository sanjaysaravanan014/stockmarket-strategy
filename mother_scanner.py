"""Independent Nifty mother-candle scan. Does not create trading signals."""

from datetime import datetime, timedelta, timezone

from stock_scanner import Candle

IST = timezone(timedelta(hours=5, minutes=30))
INTERVALS = {"15m": 15, "30m": 30, "1h": 60, "1d": 1440}
MIN_BABIES = 4


def active_mother(candles: list[Candle], tf: str, now: datetime) -> dict | None:
    """Return the longest still-contained sequence ending at the latest closed bar.

    A forming candle can invalidate a range but cannot count toward the minimum.
    Yahoo sometimes appends a quote at 15:30, outside the NSE intraday grid.
    """
    minutes = INTERVALS[tf]
    by_time = {c.ts_ms // 1000: c for c in candles}
    high, low = float("-inf"), float("inf")
    closed = 0
    match = None
    last_closed = None
    for ts in sorted(by_time, reverse=True):
        start = datetime.fromtimestamp(ts, IST)
        if start > now:
            continue
        end = start.replace(hour=15, minute=30, second=0, microsecond=0)
        if tf != "1d":
            elapsed = start.hour * 60 + start.minute - (9 * 60 + 15)
            if elapsed < 0 or start >= end or elapsed % minutes or start.second:
                continue
            end = min(end, start + timedelta(minutes=minutes))
        bar = by_time[ts]
        if end <= now:
            if last_closed is None:
                last_closed = ts
            if closed >= MIN_BABIES and bar.high > high and bar.low < low:
                match = {"time": ts, "high": bar.high, "low": bar.low,
                         "count": closed, "last_time": last_closed}
            closed += 1
        high = max(high, bar.high)
        low = min(low, bar.low)
    return match
