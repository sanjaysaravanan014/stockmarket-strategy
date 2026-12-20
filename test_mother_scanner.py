import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import stock_terminal_server as server
from mother_scanner import active_mother, IST, mother_snapshot
from stock_scanner import Candle


START = datetime(2026, 12, 18, 9, 15, tzinfo=IST)
CLOSE = START.replace(hour=15, minute=30)


def bar(i, low=101, high=109, step=60):
    ts = START + timedelta(minutes=step * i)
    return Candle(int(ts.timestamp() * 1000), 104, high, low, 106)


def sample(n):
    return [bar(0, 100, 110)] + [bar(i) for i in range(1, n + 1)]


class MotherTests(unittest.TestCase):
    def test_minimum_and_longer_sequences(self):
        for n in range(3):
            self.assertIsNone(active_mother(sample(n), "1h", CLOSE))
        for n in (3, 4, 5, 6):
            m = active_mother(sample(n), "1h", CLOSE)
            self.assertEqual((m["low"], m["high"], m["count"]), (100, 110, n))

    def test_all_wicks_must_stay_strictly_inside(self):
        for low, high in ((99, 109), (100, 109), (101, 110), (101, 111)):
            candles = sample(4)
            candles[2] = bar(2, low, high)
            self.assertIsNone(active_mother(candles, "1h", CLOSE))
        self.assertIsNone(active_mother(sample(4) + [bar(5, 98, 112)], "1h", CLOSE))

    def test_same_mother_not_a_chain(self):
        candles = sample(5)
        candles[1] = bar(1, 102, 108)
        self.assertEqual(active_mother(candles, "1h", CLOSE)["count"], 5)
        candles[1] = bar(1, 99, 111)
        self.assertEqual(active_mother(candles, "1h", CLOSE)["count"], 4)

    def test_incomplete_bar_and_live_breakout(self):
        now = START + timedelta(minutes=239)
        self.assertIsNone(active_mother(sample(3), "1h", now))
        now += timedelta(minutes=2)
        self.assertEqual(active_mother(sample(4), "1h", now)["count"], 3)
        self.assertIsNone(active_mother(sample(3) + [bar(4, 99, 111)], "1h", now))

    def test_duplicate_bars_and_session_close_quote(self):
        candles = sample(2)
        self.assertIsNone(active_mother(candles[::-1] + [bar(2), bar(25, step=15)], "1h", CLOSE))
        candles = [bar(3, 100, 110, 60)] + [bar(i, step=60) for i in range(4, 7)]
        self.assertIsNone(active_mother(candles, "1h", CLOSE - timedelta(minutes=1)))
        self.assertEqual(active_mother(candles, "1h", CLOSE)["count"], 3)

    def test_non_hourly_timeframes_are_excluded(self):
        for tf in ("15m", "30m", "1d"):
            self.assertIsNone(active_mother(sample(5), tf, CLOSE))
            with self.assertRaises(ValueError):
                server.scan_mothers(tf)

    def test_breaks_before_close_even_after_price_returns_inside(self):
        now = START + timedelta(hours=4, minutes=5)
        for lo, hi, side, level, price in [(101, 111, "high", 110, 111),
                                         (99, 109, "low", 100, 99)]:
            pattern, events = mother_snapshot(sample(3) + [bar(4, lo, hi)], now)
            self.assertIsNone(pattern)
            self.assertEqual(events, [{"mother_time": int(START.timestamp()),
                                       "bar_time": int(bar(4).ts_ms / 1000),
                                       "side": side, "level": level, "price": price, "count": 3}])

    def test_ignore_touches_unqualified_and_future_breaks(self):
        for candles in [sample(3), sample(3) + [bar(4, 100, 110)],
                        sample(2) + [bar(3, 95, 112)],
                        sample(3) + [bar(25, 98, 115, 15)]]:
            self.assertEqual(mother_snapshot(candles, CLOSE)[1], [])
        self.assertEqual(mother_snapshot(sample(3) + [bar(4, 99, 111)],
                                         START + timedelta(hours=3, minutes=59))[1], [])

    def test_no_repeat_and_both_extremes(self):
        candles = sample(3) + [bar(4, 99, 111), bar(5, 98, 112)]
        _, events = mother_snapshot(candles, CLOSE)
        self.assertEqual([e["side"] for e in events], ["high", "low"])
        self.assertTrue(all(e["bar_time"] == bar(4).ts_ms // 1000 for e in events))

    def test_isolated_scan_and_partial_failure(self):
        def fetch(symbol, tf):
            if symbol == "C.NS":
                raise TimeoutError
            return sample(4 if symbol == "A.NS" else 6)

        with patch.object(server.ss, "NIFTY_50_SYMBOLS", ["A.NS", "B.NS", "C.NS"]), \
             patch.object(server, "_refresh_candles", side_effect=fetch), \
             patch.object(server, "_MOTHER_CACHE", {}), \
             patch.object(server.ss, "scan_all_nifty50") as original, \
             patch.object(server, "datetime") as clock:
            clock.now.return_value = CLOSE
            result = server.scan_mothers("1h", True)
            self.assertEqual([r["count"] for r in result["matches"]], [6, 4])
            self.assertEqual(result["unavailable"], ["C.NS"])
            original.assert_not_called()


if __name__ == "__main__":
    unittest.main()
