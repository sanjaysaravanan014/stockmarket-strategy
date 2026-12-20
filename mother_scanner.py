"""Independent Nifty mother-candle scan. Does not create trading signals."""

from datetime import datetime, timedelta, timezone

from stock_scanner import Candle

IST = timezone(timedelta(hours=5, minutes=30))
MOTHER_TF = "1h"
MIN_BABIES = 3


def active_mother(candles: list[Candle], tf: str, now: datetime) -> dict | None:
    """Return the longest still-contained sequence ending at the latest closed bar.

    A forming candle can invalidate a range but cannot count toward the minimum.
    Yahoo sometimes appends a quote at 15:30, outside the NSE intraday grid.
    """
    if tf != MOTHER_TF:
        return None
    return _contained(list(_hourly_bars(candles, now)))


def _hourly_bars(candles, now):
    """Newest first, excluding non-candle closing quotes."""
    by_time = {c.ts_ms // 1000: c for c in candles}
    for ts in sorted(by_time, reverse=True):
        start = datetime.fromtimestamp(ts, IST)
        if start > now:
            continue
        end = start.replace(hour=15, minute=30, second=0, microsecond=0)
        if start.hour < 9 or start >= end or start.minute != 15 or start.second:
            continue
        end = min(end, start + timedelta(hours=1))
        yield ts, by_time[ts], end <= now


def _contained(bars):
    high, low = float("-inf"), float("inf")
    closed = 0
    match = None
    last_closed = None
    for ts, bar, complete in bars:
        if complete:
            if last_closed is None:
                last_closed = ts
            if closed >= MIN_BABIES and bar.high > high and bar.low < low:
                match = {"time": ts, "high": bar.high, "low": bar.low,
                         "count": closed, "last_time": last_closed}
            closed += 1
        high = max(high, bar.high)
        low = min(low, bar.low)
    return match

def mother_snapshot(candles: list[Candle], now: datetime) -> tuple[dict | None, list[dict]]:
    """Rebuild recent first breaks, even after a restart or missed refresh.

    Check the range *before* each potential breakout bar. Once it breaks,
    the mother is no longer in the active scan. High/low retain intrabar
    excursions even if the price returns inside between polls.
    """
    bars = list(_hourly_bars(candles, now))
    events = []
    # Seven hourly bars per regular session, including the short final bar.
    for i, (ts, bar, _) in enumerate(bars[:14]):
        mother = _contained(bars[i + 1:])
        if not mother:
            continue
        for side, price in (("high", bar.high), ("low", bar.low)):
            level = mother[side]
            crossed = price > level if side == "high" else price < level
            if crossed:
                events.append({"mother_time": mother["time"], "bar_time": ts,
                               "side": side, "level": level, "price": price,
                               "count": mother["count"]})
    return _contained(bars), events
